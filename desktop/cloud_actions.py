"""Explicit operator actions only. Neither the timer nor the daily worker calls inference."""

import json
import subprocess
import uuid
from pathlib import Path
from urllib.error import HTTPError

from scripts.research_cloud import CloudModel, ModelConfig
from scripts.research_memory import ResearchStore
from scripts.research_ports import ApiBudget, BudgetExhausted, ModelError
from scripts.research_runtime import PROBE_TOKENS, Runtime
from scripts.research_transport import (
    post_with_deadline,
    request_with_deadline,
    worker_command,
)

from .intel_strategy import PROMPT, check_plan
from .model import active_program, selected_provider
from .probes import apply_proxy, describe, model_ids


def execute(data, request):
    apply_proxy(data)
    if request["action"] == "models":
        if request.get("base"):
            config = ModelConfig(
                request["base"].strip(), request["key"].strip(), "catalog"
            )
        else:
            config = selected_provider(data)
        try:
            _, payload = request_with_deadline(
                "GET",
                config.models_endpoint,
                config.api_key,
                None,
                data["prefs"].get("directory_timeout", 30),
            )
            names = [
                name
                for name in model_ids(payload)
                if len(name) <= 160
                and name.isprintable()
                and config.api_key not in name
            ]
            return {"models": names[:3000]}
        except HTTPError as exc:
            return {
                "error": describe(
                    {"status": "http_error", "http_status": exc.code, "kind": "catalog"}
                )
            }
        except (ValueError, TypeError, ModelError, RecursionError):
            return {"error": describe({"status": "catalog_format"})}
        except OSError as exc:
            return {
                "error": describe(
                    {
                        "status": getattr(
                            exc,
                            "category",
                            "timeout"
                            if isinstance(exc, TimeoutError)
                            else "connection",
                        )
                    }
                )
            }
    if request["action"] != "interpret" or request.get("confirmed") is not True:
        raise ValueError("缺少本次解读授权")
    instruction = request["instruction"]
    if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 1500:
        raise ValueError("无效的旨意长度")
    config = selected_provider(data)
    program = active_program(data)
    if not Path(data["state"]).is_file():
        raise ValueError("未找到原账本")
    operation = request["operation"]
    with ResearchStore(Path(data["state"])) as store:
        runtime = Runtime(store)
        try:
            if (
                runtime.charge_probe(program, operation, purpose="directive")
                is not None
            ):
                return {"error": "本次已记账，请勿重复发出同一旨意。"}
        except BudgetExhausted:
            return {"error": describe({"status": "budget"})}
        model = CloudModel(
            config,
            ApiBudget(1, PROBE_TOKENS),
            program.model_timeout,
            transport=post_with_deadline,
        )
        model.retries = 0
        try:
            response = model.complete(PROMPT, {"interest": instruction}, PROBE_TOKENS)
            plan = check_plan(response)
            title = response.get("title")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 64:
                title = plan["roots"][0][:64]
            answer = {"plan": plan, "title": title}
        except (ModelError, BudgetExhausted, ValueError, TypeError):
            attempt = model.attempts[-1] if model.attempts else {}
            answer = {
                "error": describe(attempt)
                if attempt.get("status") != "ok"
                else "返回的检索方案未通过格式校验，已按确认额度记账。"
            }
        record = model.attempts[-1] if model.attempts else {}
        receipt = {
            k: record[k]
            for k in ("reported_usage", "duration_seconds", "http_status", "detail")
            if k in record
        }
        receipt.update(
            charged=True,
            status="ok" if "plan" in answer else "failed",
            kind="directive",
        )
        runtime.finish_probe(operation, receipt)
        return answer


def request_action(cabinet, version, action, **fields):
    current, data = cabinet.current()
    if current != version:
        raise ValueError("服务商配置已变化，请重新确认")
    timeout = (
        active_program(data).model_timeout
        if action == "interpret"
        else data["prefs"].get("directory_timeout", 30)
    )
    command = [*worker_command(), "cloud-action", str(cabinet.home), str(version)]
    payload = dict(action=action, operation=uuid.uuid4().hex, **fields)
    try:
        child = subprocess.run(
            command,
            input=json.dumps(payload).encode(),
            timeout=timeout + 25,
            capture_output=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise ValueError("工作进程超时，请核对账本和服务商状态。") from None
    if child.returncode:
        raise ValueError("无法办理。请核对服务商、凭据和当前配置版本。")
    result = json.loads(child.stdout)
    if result.get("error"):
        raise ValueError(result["error"])
    return result
