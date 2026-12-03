"""Desktop application service for diagnosis, run control, receipts, backups and observations."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

from scripts.research_memory import ResearchStore
from scripts.research_practice import import_observation
from scripts.research_transport import NoRedirect

from .archive import stamp, tables
from .model import active_program, encoded, now, readonly, selected_provider, write_file


class Services:
    def __init__(self, cabinet):
        self.cabinet = cabinet
        self.child = None
        self.status = "空闲"
        self.last = ""
        self.failure = ""
        self.directory_check = None
        self.start_lock = threading.Lock()

    def diagnostics(self, data, info):
        found = []

        def item(title, detail, page, block=True):
            found.append((title, detail, page, block))

        if not data:
            item(
                "尚未接续科研项目",
                "请在战略决策院选择已有账本，或明确创建零额度项目。",
                "strategy",
            )
            return found
        try:
            p = active_program(data)
            if not Path(data["state"]).is_file():
                raise ValueError("找不到累计账本")
            if not Path(data["papers"]).is_file():
                raise ValueError("找不到论文库")
        except (OSError, ValueError) as e:
            item("科研数据或配置不可用", str(e), "engineering")
            return found
        if not data["credential"] or not Path(data["credential"]).is_file():
            item(
                "云端凭据缺失",
                "工程部需要当前 Windows 账户的受保护凭据。",
                "engineering",
            )
        else:
            try:
                selected_provider(data)
            except (OSError, ValueError, KeyError):
                item(
                    "云端配置无法使用",
                    "当前 Windows 账户无法验证配置。请重新选择受保护的凭据或保存服务商设置。",
                    "engineering",
                )
        current = int(time.time())
        window = p.interval_hours * 3600
        slot = current // window * window
        resume = next(
            (
                r
                for r in info["ticks"]
                if r["state"] in ("running", "reserved")
                and r["lease_until"] <= current
                and r["config_digest"] == p.fingerprint
                and r["slot"] >= slot - window
                and r.get("resumes") is not None
                and r["attempt"] + r["resumes"] < p.retry_limit
                and r["month"] == now()[:7]
            ),
            None,
        )
        for key, minimum, label in (
            ("model_calls", 2, "模型请求"),
            ("output_tokens", p.planning_tokens + p.synthesis_tokens, "预留输出 Token"),
            ("search_attempts", 1, "检索尝试"),
        ):
            rem = min(
                p.monthly[key] - info["monthly"][key],
                p.lifetime[key] - info["spent"][key],
            )
            if rem < minimum and not resume:
                item(
                    f"{label}剩余额度不足",
                    f"剩余 {rem:,}，完整周期至少需要 {minimum:,}。提高额度需准奏，历史支出继续计入。",
                    "resource",
                )
        if p.planning_tokens + p.synthesis_tokens > p.limits.api_tokens:
            item(
                "单周期预留额度不足",
                f"当前 {p.limits.api_tokens}，规划与研判共需 {p.planning_tokens + p.synthesis_tokens}。",
                "resource",
            )
        previous = (info["ticks"] or [None])[0]
        if previous:
            current = int(time.time())
            slot = current // (p.interval_hours * 3600) * p.interval_hours * 3600
            if (
                previous["state"] in ("running", "reserved")
                and previous["lease_until"] > current
            ):
                item(
                    "执行租约有效",
                    f"当前周期占用至 {stamp(previous['lease_until'])}。等待现有执行返回。",
                    "execute",
                )
            elif previous["slot"] == slot and previous["state"] == "done":
                item(
                    "本窗口已结束",
                    f"下一窗口 {stamp(slot + p.interval_hours * 3600)}；调整预算不会重复执行已经结束的周期。",
                    "execute",
                )
            elif (
                previous["slot"] == slot
                and previous["attempt"] + (previous.get("resumes") or 0)
                >= p.retry_limit
            ):
                item(
                    "本窗口重试次数已用尽",
                    f"本窗口最多 {p.retry_limit} 次。下一窗口起点 {stamp(slot + window)}。",
                    "execute",
                )
        if info["runs"] and info["runs"][0].get("outcome") == "model_error":
            status = next(
                (
                    str(a.get("status"))
                    for a in reversed(info["runs"][0].get("model_attempts", []))
                    if a.get("status") != "ok"
                ),
                "模型规划或研判失败",
            )
            item(
                "上次云端研判失败",
                f"最近归档状态为 {status}。请测试模型目录并核查超时、模型名与权限。",
                "engineering",
                False,
            )
        if (
            self.directory_check
            and self.directory_check[0] == data.get("credential_digest")
            and not self.directory_check[1]
        ):
            item("模型目录核验需处理", self.directory_check[2], "engineering", False)
        if self.failure:
            item(
                "执行回执中断",
                self.failure + "。请核对执行环境与租约，按原模型和配置恢复。",
                "execute",
                False,
            )
        if not p.experiments.enabled:
            item(
                "本地实验未授权",
                "调查可继续。启用受控算子需单独批准；外部测量可从实践部导入。",
                "practice",
                False,
            )
        return found

    def start(self):
        with self.start_lock:
            self._start()

    def _start(self):
        from .archive import snapshot

        version, data = self.cabinet.current()
        if self.child and self.child.poll() is None:
            raise ValueError("已有周期正在执行")
        problems = self.diagnostics(data, snapshot(data))
        blocked = [x for x in problems if x[3]]
        if blocked:
            raise ValueError(blocked[0][0] + "。" + blocked[0][1])
        selected_provider(data)  # Test DPAPI locally before reserving a ticket.
        if (self.cabinet.home / "pause.request").exists():
            raise ValueError("已暂停派发新任务")
        command = (
            [str(Path(sys.executable).with_name("CabinetWorker.exe"))]
            if getattr(sys, "frozen", False)
            else [sys.executable, "-m", "desktop.worker"]
        )
        self.child = subprocess.Popen(
            [*command, "cycle", str(self.cabinet.home), str(version)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.status = "正在执行"
        self.record("启动科研", "等待实际周期回执")

    def record(self, action, detail):
        with self.cabinet.tx() as db:
            db.execute(
                "INSERT INTO journal(at,action,details) VALUES(?,?,?)",
                (now(), action, detail),
            )

    def stop(self):
        write_file(self.cabinet.home / "pause.request", b"paused")
        self.status = (
            "等待安全停止"
            if self.child and self.child.poll() is None
            else "已暂停新任务"
        )
        self.record("暂停新任务", self.status)

    def poll(self):
        if self.child and self.child.poll() is not None:
            out, _ = self.child.communicate()
            try:
                receipt = json.loads(out.decode("utf-8").splitlines()[-1])
                self.last = receipt["status"]
                self.failure = (
                    {
                        "RecoveryError": "恢复身份或回执一致性检查中止",
                        "AuthorityError": "治理或租约校验中止",
                        "OperationalError": "数据库不可写或被占用",
                        "ValueError": "配置、项目或执行参数校验未通过",
                    }.get(receipt.get("type"), "执行进程未成功返回")
                    if self.last == "failed"
                    else ""
                )
            except (ValueError, IndexError, KeyError):
                self.last = "interrupted"
                self.failure = "进程退出前未返回有效回执"
            self.status = {
                "completed": "本周期完成",
                "paused": "已安全停止，等待恢复",
                "budget_exhausted": "额度不足",
                "busy": "其他执行持有租约",
                "already_completed": "本窗口已完成",
                "monitoring": "观察期",
                "retry_limit": "重试次数用尽",
                "model_error": "周期归档，云端研判失败",
            }.get(self.last, "中断，检查诊断与租约")
            self.child = None
            self.record(
                "周期回执", " · ".join(filter(None, (self.status, self.failure)))
            )
        elif (
            not self.child
            and (self.cabinet.home / "pause.request").exists()
            and self.status == "空闲"
        ):
            self.status = "已暂停新任务"
        return self.status

    def connection(self, data):
        cfg = selected_provider(data)
        url = cfg.base_url.rstrip("/").removesuffix("/chat/completions") + "/models"
        handlers = [NoRedirect()]
        if data["prefs"].get("proxy"):
            handlers.append(
                urllib.request.ProxyHandler({"https": data["prefs"]["proxy"]})
            )
        req = urllib.request.Request(
            url, headers={"Authorization": "Bearer " + cfg.api_key}
        )
        try:
            with urllib.request.build_opener(*handlers).open(
                req, timeout=10
            ) as response:
                entries = json.loads(response.read(500000)).get("data", [])
                if not isinstance(entries, list):
                    raise TypeError("invalid model directory")
        except urllib.error.HTTPError as e:
            message = f"服务商模型目录返回 HTTP {e.code}，请核对前缀、凭据与目录权限。"
            self.directory_check = (data.get("credential_digest"), False, message)
            self.record("模型目录连接", message)
            return message
        except (OSError, ValueError, TypeError, AttributeError):
            message = "模型目录无法连接或响应格式无效。请核对代理、网络、API 前缀与服务商目录权限。"
            self.directory_check = (data.get("credential_digest"), False, message)
            self.record("模型目录连接", message)
            return message
        found = any(isinstance(r, dict) and r.get("id") == cfg.model for r in entries)
        message = (
            "目录已连接，模型名称匹配。尚未发起推理。"
            if found
            else "目录可达，未列出所选模型；请核对名称或提供方目录权限。"
        )
        self.directory_check = (data.get("credential_digest"), found, message)
        self.record("模型目录连接", message)
        return message

    def feedback(self, data, hypothesis, note, artifact, source):
        with ResearchStore(Path(data["state"])) as store:
            saved = store.registration(data["config"]["project"], hypothesis)
            if not saved:
                raise ValueError("请选择属于本项目的假设")
            with tempfile.TemporaryDirectory(dir=self.cabinet.home) as tmp:
                incoming = Path(artifact)
                if (
                    incoming.suffix.lower() not in (".json", ".csv")
                    or incoming.stat().st_size > 5_000_000
                ):
                    raise ValueError("请选择不超过 5 MB 的 JSON 或 CSV 测量")
                target = Path(tmp) / ("measurement" + incoming.suffix.lower())
                shutil.copyfile(incoming, target)
                manifest = Path(tmp) / "feedback.observation.json"
                manifest.write_text(
                    encoded(
                        {
                            "version": 1,
                            "hypothesis": hypothesis,
                            "metric": saved["test"]["metric"],
                            "note": note,
                            "artifact": target.name,
                            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                            "source": source,
                        }
                    ),
                    encoding="utf-8",
                )
                return import_observation(store, manifest, data["config"]["project"])

    def checkpoint(self, op, data, path, key, context="local"):
        # A separate process confines key and context to the particular operation.
        if op not in ("backup", "restore", "unpack"):
            raise ValueError("无效的备份操作")
        command = (
            [str(Path(sys.executable).with_name("CabinetWorker.exe"))]
            if getattr(sys, "frozen", False)
            else [sys.executable, "-m", "desktop.worker"]
        )
        output = (
            Path(path)
            if op == "backup"
            else self.cabinet.home / "recovery" / (str(time.time_ns()) + ".sqlite3")
        )
        if output.exists():
            raise ValueError("目标已存在，请选择新文件")
        output.parent.mkdir(parents=True, exist_ok=True)
        args = (
            [str(data["state"]), str(output)]
            if op == "backup"
            else [str(path), str(output)]
        )
        env = dict(os.environ, RESEARCH_STATE_KEY=key, RESEARCH_STATE_CONTEXT=context)
        run = subprocess.run(
            [*command, op, *args],
            check=False,
            env=env,
            capture_output=True,
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if run.returncode:
            raise ValueError(
                "加密操作失败。核对 32 字节 Base64 密钥、上下文、文件权限和磁盘空间。"
            )
        if op != "backup":
            with closing(readonly(output)) as db:
                if (
                    db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or db.execute("PRAGMA foreign_key_check").fetchone()
                ):
                    raise ValueError("恢复副本的数据库完整性检查失败")
        self.record("加密备份" if op == "backup" else "解密恢复到独立副本", str(output))
        return str(output)

    def copy_and_relocate(self, target):
        from scripts.research_checkpoint import sqlite_snapshot

        _, data = self.cabinet.current()
        snapshot = sqlite_snapshot(Path(data["state"]))
        with Path(target).open("xb") as handle:
            handle.write(snapshot)
        self.relocate(target)

    def relocate(self, target):
        """Point the desktop at a copy only when it contains every preexisting business row."""
        from scripts.research_checkpoint import sqlite_snapshot

        version, data = self.cabinet.current()
        current = Path(data["state"])
        target = Path(target)
        if current.samefile(target):
            raise ValueError("当前已使用此账本")
        with (
            closing(
                sqlite3.connect(current.resolve().as_uri() + "?mode=rw", uri=True)
            ) as old,
            closing(
                sqlite3.connect(target.resolve().as_uri() + "?mode=rw", uri=True)
            ) as new,
        ):
            for db in (old, new):
                db.execute("BEGIN IMMEDIATE")
            if (
                "research_ticks" in tables(old)
                and old.execute(
                    "SELECT 1 FROM research_ticks WHERE state IN ('running','reserved')"
                ).fetchone()
            ):
                raise ValueError("请待活跃周期完成后迁移")
            if (
                new.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or new.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("目标账本损坏")
            for table in tables(old):
                if (
                    not table.startswith("research_")
                    or not table.replace("_", "").isalnum()
                ):
                    continue
                cols = [
                    r[1]
                    for r in old.execute("SELECT * FROM pragma_table_info(?)", (table,))
                ]
                if any(not k.replace("_", "").isalnum() for k in cols):
                    raise ValueError("异常字段名")
                query = "SELECT " + ",".join(cols) + " FROM " + table
                if not set(map(tuple, old.execute(query))) <= set(
                    map(tuple, new.execute(query))
                ):
                    raise ValueError(
                        "目标缺少现有历史；拒绝回退累计账本。可独立查看恢复副本。"
                    )
            backup = self.cabinet.home / "backups" / (str(time.time_ns()) + ".sqlite3")
            write_file(backup, sqlite_snapshot(current))
            data["state"] = str(target.resolve())
            with self.cabinet.tx() as db:
                self.cabinet.write_state(db, version, data, "迁移完整账本", str(backup))
