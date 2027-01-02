"""Fixed dispatch table used by the isolated portable helper and desktop subprocesses."""

import json
import sys
import time
from pathlib import Path


class StopBetweenEffects(Exception):
    pass


def run_cycle(home):
    from scripts.research_memory import ResearchStore
    from scripts.research_program import execute
    from scripts.research_runtime import Runtime

    from .model import Cabinet, active_program, selected_provider

    cabinet = Cabinet(home)
    revision, data = cabinet.current()
    supplied = int(sys.argv[-1])
    if revision != supplied:
        raise ValueError("配置已变化，请重新启动")
    config = active_program(data)
    if not Path(data["state"]).is_file():
        raise ValueError("历史账本丢失；请先恢复")
    key = selected_provider(data)
    from .probes import apply_proxy

    apply_proxy(data)
    limit = time.monotonic() + data["prefs"]["timeout_minutes"] * 60

    def gate():
        if (cabinet.home / "pause.request").exists() or time.monotonic() > limit:
            raise StopBetweenEffects()

    with ResearchStore(Path(data["state"])) as store:
        runtime = Runtime(store)
        runtime.before_dispatch = gate
        try:
            gate()
        except StopBetweenEffects:
            return "paused"
        pending = runtime.reserve(config)
        if pending["status"] != "reserved":
            return pending["status"]
        try:
            completed = execute(
                runtime,
                config,
                pending["ticket"],
                Path(data["papers"]),
                Path(data["reports"]),
                key,
            )
            return (
                "model_error"
                if completed.get("outcome") == "model_error"
                else completed["status"]
            )
        except StopBetweenEffects:
            runtime.relinquish(pending["ticket"])
            return "paused"


def main(args):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not args:
        raise ValueError("需要工作类型")
    if args == ["transport"]:
        from scripts.research_transport import worker

        worker()
    elif args == ["cpu"]:
        from .winlimits import limit_worker

        limit_worker(192)
        from scripts.research_experiments import worker

        worker()
    elif args == ["pdf"]:
        from .winlimits import limit_worker

        limit_worker(512)
        from scripts.research_pdf_worker import worker

        worker()
    elif len(args) == 3 and args[0] == "cloud-action":
        from .cloud_actions import execute
        from .model import Cabinet

        revision, data = Cabinet(Path(args[1])).current()
        if revision != int(args[2]):
            raise ValueError("配置已变化")
        payload = json.loads(sys.stdin.buffer.read(150000))
        print(json.dumps(execute(data, payload)))
    elif len(args) == 2 and args[0] == "collect-private":
        from .intel_schedule import run_daily

        print(json.dumps(run_daily(Path(args[1]))))
    elif len(args) == 4 and args[0] == "probe":
        from .model import Cabinet
        from .probes import run_probe

        revision, data = Cabinet(Path(args[1])).current()
        if revision != int(args[2]):
            raise ValueError("配置已变化，请重新确认")
        consent = json.loads(sys.stdin.buffer.read(2048))
        print(
            json.dumps(
                run_probe(
                    data, args[3], consent.get("operation"), consent.get("confirmed")
                )
            )
        )
    elif len(args) == 3 and args[0] == "cycle":
        print(json.dumps({"status": run_cycle(Path(args[1]))}))
    elif len(args) == 3 and args[0] in ("backup", "restore", "unpack"):
        from scripts.research_checkpoint import restore, seal, unpack

        {"backup": seal, "restore": restore, "unpack": unpack}[args[0]](
            Path(args[1]), Path(args[2])
        )
    else:
        raise ValueError("不支持该工作类型")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as e:  # noqa: BLE001 -- the parent receives a credential-free error category
        print(json.dumps({"status": "failed", "type": type(e).__name__}))
        sys.exit(1)
