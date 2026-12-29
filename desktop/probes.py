"""Credential-free receipts for three independent checks on the research transport."""

import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from scripts.research_cloud import CloudModel, checked_json
from scripts.research_memory import ResearchStore
from scripts.research_ports import ApiBudget, BudgetExhausted, ModelError
from scripts.research_runtime import PROBE_TOKENS, Runtime
from scripts.research_transport import (
    TransportError,
    post_with_deadline,
    request_with_deadline,
)

from .model import active_program, selected_provider

TITLES = {"network": "网络连通性", "catalog": "模型目录", "inference": "真实推理"}
GUIDANCE = {
    "ok": "所选模型已返回约定的 JSON 回显。",
    "reachable": "已通过 TLS 收到 HTTP 响应，推理需另行验证。",
    "listed": "目录列出了当前模型。推理需另行验证。",
    "unlisted": "目录未列出当前模型。核对模型 ID；部分服务商仅公开部分目录。",
    "catalog_format": "目录响应缺少有效模型列表。请核对 API 前缀与服务商的目录接口。",
    "directory_http": "目录接口可能受限或未提供，可单独验证推理。",
    "tls_runtime": "工作进程无法加载 TLS。请重新解压完整客户端，并核对随包 OpenSSL DLL。",
    "tls_certificate": "证书链或主机名校验失败。核对系统时间、Windows 受信根和 SSL_CERT_FILE。",
    "tls_handshake": "TLS 握手失败。核对代理、TLS 检查设备及服务商证书。",
    "dns": "域名解析失败。核对 API 主机和代理地址，检查 DNS。",
    "proxy": "代理隧道失败。核对工程部代理、HTTPS_PROXY、Windows 代理及认证要求。",
    "connection_refused": "连接被拒绝。核对 HTTPS 端口、代理及服务可用性。",
    "connection": "网络连接中断。核对代理、网络连通性以及服务商状态。",
    "timeout": "请求到达时限。可在高级传输设置调整对应时限，并核查服务商延迟。",
    "transport_error": "旧回执仅记录传输失败。请在工程部重新检测网络，查看网络或 TLS 分类。",
    "content_filter": "服务商停止了正文输出。请核对模型策略及获准发送的数据。",
    "tool_calls": "模型返回工具调用，需要支持直接输出 JSON 正文的模型。",
    "function_call": "模型返回函数调用，需要支持直接输出 JSON 正文的模型。",
    "worker_failure": "工作进程退出或回执损坏。核对 CabinetWorker.exe 与 _internal 是否来自同一安装包。",
    "length": "输出被截断。推理 Token 也可能计入上限。请核对单次规划、研判及周期总额度。",
    "reasoning_only": "仅收到推理过程。核对输出 Token 上限及模型是否返回最终 JSON。",
    "max_tokens": "服务商拒绝了 Token 参数。按模型规范在服务商配置选择 max_tokens 或 max_completion_tokens。",
    "max_completion_tokens": "核对服务商指定的 Token 字段，推理模型可能要求 max_completion_tokens。",
    "response_format": "服务商拒绝 JSON 输出参数。可在新服务商配置关闭显式 JSON 模式。",
    "invalid_json": "响应未通过 JSON 校验。核对 Chat Completions 接口、模型输出格式和单次 Token 上限。",
    "choices": "响应缺少唯一的 choices 项。核对接口是否提供 Chat Completions 非流式响应。",
    "envelope": "响应顶层格式无效。核对 Chat Completions 前缀与网关。",
    "missing_content": "缺少最终正文或模型拒答。核对模型能力和服务策略。",
    "content_parts": "正文含不支持的内容类型。请选择输出文本的模型。",
    "mismatch": "推理有响应，但 JSON 回显未通过约定校验。",
    "indeterminate": "已预扣，尚无完成回执。此确认不会重复派发。",
    "budget": "现有额度不足，请在资源部核对本月和累计余额。",
    "context_length": "服务商拒绝了上下文长度。核对模型上下文及单次输出上限。",
    "model_not_found": "核对配置的模型 ID 及其授权。",
}


def describe(result):
    status = result.get("status", "")
    hint = result.get("detail") or status
    code = result.get("http_status")
    if hint in GUIDANCE:
        advice = GUIDANCE[hint]
    elif code in (401, 403):
        advice = "请核对 API Key、模型授权和网关访问策略。"
    elif code == 407:
        advice = GUIDANCE["proxy"]
    elif code == 404:
        advice = "请核对 API 前缀、接口路径及模型 ID。"
    elif code == 429:
        advice = "请核对服务商限流和账户余额。"
    elif code and 300 <= code < 400:
        advice = "服务返回重定向。请配置最终 HTTPS 地址后重新测试。"
    elif code and code >= 500:
        advice = "网关或服务端报错。请核对提供方服务状态。"
    else:
        advice = "请核对服务商接口、非流式 JSON 正文及模型配置。"
    parts = [
        str(result.get("method", "")),
        result.get("endpoint", ""),
        f"HTTP {code}" if code else "未获得 HTTP 状态",
        f"{result['duration_seconds']:.3f} 秒" if "duration_seconds" in result else "",
        hint,
        advice,
    ]
    if result.get("kind") == "catalog" and status not in ("listed", "unlisted"):
        parts.append("目录失败不影响单独测试推理。")
    if "proxy" in result:
        parts.append("代理配置：" + result["proxy"])
    if result.get("charged"):
        parts.append("已记账 1 次 / 2,048 输出 Token。")
    if result.get("reported_usage"):
        usage = result["reported_usage"]
        parts.append("服务商用量：" + "，".join(f"{k}={v}" for k, v in usage.items()))
    return " · ".join(p for p in parts if p)


def display_endpoint(url, key):
    parsed = urllib.parse.urlsplit(url)
    segments = [
        part
        if part in {"api", "models", "openai", "chat", "completions"}
        or re.fullmatch(r"v\d+", part)
        else "…"
        for part in parsed.path.strip("/").split("/")
    ]
    return ("https://" + parsed.netloc + "/" + "/".join(segments)).replace(
        key, "[redacted]"
    )


def model_ids(payload):
    if len(payload) > 1_000_000:
        raise ValueError("size")
    rows = checked_json(payload.decode("utf-8-sig"))
    if isinstance(rows, dict):
        rows = rows.get("data", rows.get("models"))
    if not isinstance(rows, list):
        raise TypeError("catalog")
    names = [row.get("id") if isinstance(row, dict) else row for row in rows]
    if not all(isinstance(name, str) and name for name in names):
        raise ValueError("entry")
    return list(dict.fromkeys(names))


def listed(payload, model):
    return model in model_ids(payload)


def apply_proxy(data):
    configured = data["prefs"].get("proxy")
    if configured:
        os.environ.pop("https_proxy", None)
        os.environ["HTTPS_PROXY"] = configured
        return "桌面设置"
    if any(os.environ.get(name) for name in ("HTTPS_PROXY", "https_proxy")):
        return "HTTPS_PROXY"
    return "系统代理" if urllib.request.getproxies().get("https") else "直连"


def run_probe(data, kind, operation=None, confirmed=False):
    if kind not in TITLES or (
        kind == "inference" and (confirmed is not True or not operation)
    ):
        raise ValueError("需要确认本次计费推理")
    cfg = selected_provider(data)
    proxy = apply_proxy(data)
    url = cfg.models_endpoint if kind == "catalog" else cfg.endpoint
    method = {"network": "HEAD", "catalog": "GET", "inference": "POST"}[kind]
    report = {
        "kind": kind,
        "method": method,
        "endpoint": display_endpoint(url, cfg.api_key),
        "proxy": proxy,
    }
    if kind == "inference":
        program = active_program(data)
        if not Path(data["state"]).is_file():
            raise ValueError("原科研账本不可用")
        with ResearchStore(Path(data["state"])) as store:
            runtime = Runtime(store)
            try:
                previous = runtime.charge_probe(program, operation)
            except BudgetExhausted:
                return dict(report, status="budget")
            if previous is not None:
                return dict(
                    report,
                    **{k: v for k, v in previous.items() if k not in report},
                    replayed=True,
                )
            model = CloudModel(
                cfg,
                ApiBudget(1, PROBE_TOKENS),
                program.model_timeout,
                transport=post_with_deadline,
            )
            model.retries = 0
            try:
                result = model.complete(
                    "Return a single JSON object.",
                    {"instruction": 'Return exactly {"ok":true}.'},
                    PROBE_TOKENS,
                )
                status = (
                    "ok"
                    if set(result) == {"ok"} and result["ok"] is True
                    else "mismatch"
                )
            except (ModelError, BudgetExhausted):
                status = (
                    model.attempts[-1]["status"] if model.attempts else "indeterminate"
                )
            attempt = model.attempts[-1] if model.attempts else {}
            report.update(
                {
                    k: attempt[k]
                    for k in (
                        "http_status",
                        "detail",
                        "reported_usage",
                        "duration_seconds",
                    )
                    if k in attempt
                }
            )
            report.update(status=status, charged=True)
            runtime.finish_probe(operation, report)
        return report
    started = time.monotonic()
    try:
        status, payload = request_with_deadline(
            method,
            url,
            cfg.api_key if kind == "catalog" else "",
            None,
            data["prefs"].get("directory_timeout", 30),
        )
        report["http_status"] = status
        report["status"] = (
            "reachable"
            if kind == "network"
            else "listed"
            if listed(payload, cfg.model)
            else "unlisted"
        )
    except urllib.error.HTTPError as exc:
        report.update(
            http_status=exc.code,
            status="proxy"
            if exc.code == 407
            else "reachable"
            if kind == "network"
            else "http_error",
        )
        exc.close()
    except TransportError as exc:
        report["status"] = exc.category
    except TimeoutError:
        report["status"] = "timeout"
    except (TypeError, ValueError, ModelError, RecursionError):
        report["status"] = "catalog_format"
    report["duration_seconds"] = round(time.monotonic() - started, 3)
    return report
