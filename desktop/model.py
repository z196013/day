"""Local cabinet configuration, durable approvals and compatible Windows DPAPI storage."""

from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import time
import tomllib
from contextlib import closing, contextmanager
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from scripts.research_cloud import ModelConfig
from scripts.research_memory import ResearchStore
from scripts.research_policy import RESOURCES, ROOT, Program


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def write_file(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def config_text(data):
    """The V1 schema has scalars, arrays of strings and one level of tables."""

    def literal(v):
        if (
            type(v) not in (bool, str, int, list)
            or isinstance(v, list)
            and not all(isinstance(x, str) for x in v)
        ):
            raise ValueError("配置含不支持的字段类型")
        return json.dumps(v, ensure_ascii=False)

    lines = [f"{k} = {literal(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for key, section in data.items():
        if isinstance(section, dict):
            lines += [
                "",
                f"[{key}]",
                *(f"{k} = {literal(v)}" for k, v in section.items()),
            ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def editable(program):
    return {
        "project": program.project,
        "goal": program.goal,
        "prior": program.prior,
        "external_scope": "public",
        "providers": list(program.providers),
        "home_category": program.home_category,
        "schedule": {
            "interval_hours": program.interval_hours,
            "retry_limit": program.retry_limit,
        },
        "cycle": {
            "queries": program.limits.queries,
            "hits": program.limits.hits,
            "rounds": program.limits.rounds,
            "api_calls": program.limits.api_calls,
            "api_output_tokens": program.limits.api_tokens,
            "pdf_requests": program.pdf_requests,
            "model_timeout": program.model_timeout,
            "planning_tokens": program.planning_tokens,
            "synthesis_tokens": program.synthesis_tokens,
            "model_retries": program.model_retries,
            "retry_wait": program.retry_wait,
        },
        "experiments": {
            "enabled": program.experiments.enabled,
            "recipes": list(program.experiments.recipes),
            "wall_seconds": program.experiments.wall_seconds,
        },
        "monthly": dict(program.monthly),
        "lifetime": dict(program.lifetime),
    }


def dpapi(data, encrypt):
    if os.name != "nt":
        raise ValueError("云端凭据需要当前 Windows 用户的 DPAPI")

    class Blob(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("buffer", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    buf = ctypes.create_string_buffer(data)
    src, dst = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), Blob()
    fn = getattr(
        ctypes.windll.crypt32, "CryptProtectData" if encrypt else "CryptUnprotectData"
    )
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ValueError("Windows 无法解密或保存凭据，请在当前账户重新配置")
    try:
        return ctypes.string_at(dst.buffer, dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.buffer)


def provider(path):
    if not path or not Path(path).is_file():
        raise ValueError("尚未配置云端 API 凭据")
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    key = dpapi(bytes.fromhex(raw["protected_key"]), False).decode("utf-16-le")
    return ModelConfig(
        raw["base_url"], key, raw["model"], raw.get("token_field", "max_tokens"), raw.get("json_mode", False)
    )


def credential_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if path else ""


def selected_provider(data):
    if (
        data.get("credential_digest")
        and credential_hash(data["credential"]) != data["credential_digest"]
    ):
        raise ValueError("凭据文件已更改。请在工程部核对服务商并重新选择配置。")
    return provider(data["credential"])


def save_provider(folder, label, base, model, token_field, key, json_mode=False):
    ModelConfig(base.strip().rstrip("/"), key, model.strip(), token_field, json_mode)
    name = hashlib.sha256(os.urandom(32)).hexdigest()[:20]
    path = Path(folder) / "providers" / (name + ".dpapi.json")
    result = {
        "label": label.strip(),
        "base_url": base.strip().rstrip("/"),
        "model": model.strip(),
        "token_field": token_field,
        "json_mode": json_mode,
        "protected_key": dpapi(key.encode("utf-16-le"), True).hex(),
    }
    if path.exists():
        write_file(path.with_suffix(".bak"), path.read_bytes())
    write_file(path, encoded(result).encode())
    return str(path)


def readonly(path):
    db = sqlite3.connect(
        Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def active_program(data):
    path = Path(data["config_file"])
    prog = Program.load(path)
    if prog.fingerprint != path.stem:
        raise ValueError("配置文件与已登记的版本指纹不符。请从备份还原原配置快照。")
    return prog


def validate_preferences(data):
    p = data["prefs"]
    timeout = p.get("directory_timeout", 30)
    if type(timeout) is not int or not 1 <= timeout <= 180:
        raise ValueError("网络及目录测试时限须为 1–180 秒")
    proxy = urlsplit(p["proxy"])
    if p["proxy"] and (
        proxy.scheme not in ("https", "http")
        or not proxy.hostname
        or proxy.username
        or proxy.password
        or proxy.query
        or proxy.fragment
        or proxy.path not in ("", "/")
    ):
        raise ValueError("代理必须是无凭据的 HTTP(S) 地址")
    if (
        not re.fullmatch(r"[\w.-]+/[\w.-]+", p["remote_repo"], re.ASCII)
        or ".." in p["remote_repo"]
    ):
        raise ValueError("请使用有效的 GitHub 所有者和仓库名")
    if any(
        type(p[k]) not in (float, int)
        or not math.isfinite(p[k])
        or not 0 <= p[k] <= 1_000_000
        for k in ("input_price", "output_price")
    ):
        raise ValueError("Token 单价必须为有效非负金额")
    if not (1 <= p["timeout_minutes"] <= 240 and 9 <= p["font_size"] <= 16):
        raise ValueError("显示或运行时限超出范围")
    if not data["reports"].strip() or not Path(data["reports"]).is_absolute():
        raise ValueError("请选择绝对报告目录")
    with closing(readonly(data["papers"])) as db:
        db.execute("SELECT title,score,recommendation FROM papers LIMIT 0")


def protect_session(old, new):
    if not old or all(
        old.get(k) == new.get(k)
        for k in ("config_file", "credential", "state", "papers")
    ):
        return
    p = active_program(old)
    window = p.interval_hours * 3600
    timestamp = int(time.time())
    with closing(readonly(old["state"])) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='research_ticks'"
        ).fetchone():
            return
        pending = db.execute(
            """SELECT 1 FROM research_ticks t LEFT JOIN research_sessions s ON t.id=s.tick
            WHERE project=? AND state IN ('running','reserved') AND (lease_until>? OR
            (slot>=? AND config_digest=? AND attempt+coalesce(resumes,0)<? AND month=?))""",
            (
                p.project,
                timestamp,
                timestamp // window * window - window,
                p.fingerprint,
                p.retry_limit,
                datetime.now(UTC).strftime("%Y-%m"),
            ),
        ).fetchone()
        if pending:
            raise ValueError(
                "该项目仍有在途或可恢复的周期。请先按原配置完成周期，再变更执行配置。"
            )


PREFS = {
    "automatic": False,
    "login": False,
    "timeout_minutes": 40,
    "directory_timeout": 30,
    "proxy": "",
    "font_size": 10,
    "theme": "宣纸",
    "input_price": 0.0,
    "output_price": 0.0,
    "currency": "CNY",
    "remote_repo": "z196013/day",
}


class Cabinet:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.index = self.home / "cabinet.sqlite3"
        with self.tx() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS cabinet(id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER, payload TEXT);
            CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, created TEXT, base INTEGER, title TEXT, details TEXT, payload TEXT, status TEXT, decided TEXT);
            CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY, at TEXT, action TEXT, details TEXT);
            CREATE TABLE IF NOT EXISTS versions(version INTEGER PRIMARY KEY, at TEXT, action TEXT, payload TEXT);
            """)
            db.execute("INSERT OR IGNORE INTO cabinet VALUES(1,0,'{}')")

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.index, timeout=6)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def current(self):
        with closing(readonly(self.index)) as db:
            row = db.execute("SELECT version,payload FROM cabinet").fetchone()
            return row["version"], json.loads(row["payload"])

    def write_state(self, db, version, payload, action, detail):
        row = db.execute(
            "SELECT payload FROM cabinet WHERE id=1 AND version=?", (version,)
        ).fetchone()
        if not row:
            raise ValueError("设置版本已变化，请重新提出奏报")
        protect_session(json.loads(row[0]), payload)
        if version:
            db.execute(
                "INSERT OR IGNORE INTO versions VALUES(?,?,?,?)",
                (version, now(), action, row[0]),
            )
        if (
            db.execute(
                "UPDATE cabinet SET version=version+1,payload=? WHERE id=1 AND version=?",
                (encoded(payload), version),
            ).rowcount
            != 1
        ):
            raise ValueError("设置已由另一操作更新，请重新打开此页")
        db.execute(
            "INSERT INTO journal(at,action,details) VALUES(?,?,?)",
            (now(), action, detail),
        )

    def materialize(self, cfg):
        data = config_text(cfg)
        path = self.home / "configs" / (hashlib.sha256(data).hexdigest() + ".toml")
        if not path.is_file():
            write_file(path, data)
        if path.read_bytes() != data:
            raise ValueError("配置快照校验失败")
        return Program.load(path), path

    def bind(self, config, state, papers, reports, credential=""):
        prog = Program.load(Path(config))
        cfg = editable(prog)
        with closing(readonly(state)) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("研究库完整性检查失败")
            row = db.execute(
                "SELECT goal,prior FROM research_projects WHERE id=?", (prog.project,)
            ).fetchone()
            if not row or tuple(row) != (prog.goal, prog.prior):
                raise ValueError("配置身份与历史项目不一致")
        with closing(readonly(papers)) as db:
            db.execute("SELECT id,title FROM papers LIMIT 1").fetchone()
        version, old = self.current()
        if old:
            raise ValueError(
                "已绑定累计账本。切换项目请使用项目设置，迁移账本请使用工程部"
            )
        content = Path(config).read_bytes()
        saved = self.home / "configs" / (hashlib.sha256(content).hexdigest() + ".toml")
        write_file(saved, content)
        data = {
            "state": str(Path(state).resolve()),
            "papers": self.catalog_path(papers),
            "reports": str(Path(reports).resolve()),
            "credential": str(credential or ""),
            "prefs": dict(PREFS),
            "config": cfg,
            "original_config": str(Path(config).resolve()),
            "credential_digest": credential_hash(credential),
            "config_file": str(saved),
            "projects": {prog.project: cfg},
        }
        with self.tx() as db:
            self.write_state(db, version, data, "接续账本", prog.project)

    def catalog_path(self, papers):
        import sys

        path = Path(papers).resolve()
        if getattr(sys, "frozen", False) and path == (ROOT / "papers.db").resolve():
            target = self.home / "catalog" / "papers.db"
            if not target.exists():
                write_file(target, path.read_bytes())
            return str(target)
        return str(path)

    def create(self, project, goal, prior="", papers=None):
        version, old = self.current()
        if old:
            payload = json.loads(encoded(old))
            if project in payload["projects"]:
                raise ValueError("项目标识已经存在，请切换至原项目")
            cfg = json.loads(encoded(old["config"]))
            cfg["experiments"] = {**cfg["experiments"], "enabled": False, "recipes": []}
            payload["prefs"]["automatic"] = False
        else:
            cfg = tomllib.loads(
                (ROOT / "examples/research-program.toml").read_text(encoding="utf-8")
            )
            for scope in ("monthly", "lifetime"):
                cfg[scope] = dict.fromkeys(RESOURCES, 0)
            if not papers or not Path(papers).is_file():
                raise ValueError("请选择论文库")
            with closing(readonly(papers)) as db:
                db.execute("SELECT id,title FROM papers LIMIT 1")
            state = self.home / "research.sqlite3"
            if state.exists():
                raise ValueError("该目录已有研究库，请先接续")
            payload = {
                "state": str(state),
                "papers": self.catalog_path(papers),
                "reports": str(self.home / "reports"),
                "credential": "",
                "prefs": dict(PREFS),
                "projects": {},
                "original_config": "",
            }
        cfg.update(project=project, goal=goal, prior=prior)
        _, path = self.materialize(cfg)
        payload.update(config_file=str(path), config=cfg)
        payload["projects"][project] = cfg
        with self.tx() as db:
            self.write_state(db, version, payload, "新建项目", project)
            with ResearchStore(Path(payload["state"])) as store:
                store.project(project, goal, prior, create=True)

    def propose(self, version, new, title):
        actual, old = self.current()
        if actual != version or not old:
            raise ValueError("当前设置已经变化")
        if new["state"] != old["state"]:
            raise ValueError("变更账本必须走完整性迁移")
        cfg = new["config"]
        prog, path = self.materialize(cfg)
        allowed = active_program(old)
        validate_preferences(new)
        with closing(readonly(old["state"])) as db:
            row = db.execute(
                "SELECT goal,prior FROM research_projects WHERE id=?", (prog.project,)
            ).fetchone()
            if not row or tuple(row) != (prog.goal, prog.prior):
                raise ValueError("不可覆盖既有项目身份；请新建项目")
        changes = []
        prior = old["config"]
        periods = {
            "monthly": "本月",
            "lifetime": "累计",
            "cycle": "单周期",
            "schedule": "调度",
            "experiments": "实验许可",
        }
        from scripts.research_dashboard import RESOURCE_LABELS

        labels = {
            **RESOURCE_LABELS,
            "api_calls": "模型请求",
            "api_output_tokens": "输出 Token",
            "enabled": "允许执行",
            "recipes": "算子范围",
            "wall_seconds": "进程时限",
            "interval_hours": "间隔小时",
            "model_retries": "模型重试",
            "queries": "搜索次数",
            "rounds": "调查轮数",
            "hits": "每次证据数",
            "pdf_requests": "PDF 请求",
        }
        for section in ("monthly", "lifetime", "cycle", "experiments", "schedule"):
            for k, val in cfg.get(section, {}).items():
                before = prior.get(section, {}).get(k, 0)
                if before != val:
                    changes.append(
                        f"{periods[section]} · {labels.get(k, k)}  {before} → {val}"
                    )
        if cfg["project"] != prior["project"]:
            changes.append("切换项目；继续使用同一累计账本")
        for k in ("home_category", "providers"):
            if cfg.get(k) != prior.get(k):
                changes.append(f"{k}  {prior.get(k)} → {cfg.get(k)}")
        for k in ("papers", "reports", "credential"):
            if old.get(k) != new.get(k):
                changes.append(f"{k}  {old.get(k)} → {new.get(k)}")
        for k, v in new["prefs"].items():
            if old["prefs"].get(k) != v:
                changes.append(f"{k}  {old['prefs'].get(k)} → {v}")
        new["config_file"] = str(path) if cfg != prior else old["config_file"]
        new["projects"][prog.project] = cfg
        # Budget or permission increases and new continuous spending require an explicit decision.
        major = any(
            cfg.get(sec, {}).get(k, 0) > v
            for sec in ("monthly", "lifetime", "cycle")
            for k, v in prior.get(sec, {}).items()
            if type(v) is int
        )
        a, b = prior["experiments"], cfg["experiments"]
        if prog.project != allowed.project and (
            b["enabled"] or new["prefs"]["automatic"]
        ):
            major = True
        major |= bool(
            (b["enabled"] and not a["enabled"])
            or set(b["recipes"]) - set(a["recipes"])
            or b["wall_seconds"] > a["wall_seconds"]
        )
        major |= any(
            new["prefs"].get(k) and not old["prefs"].get(k)
            for k in ("automatic", "login")
        )
        major |= (
            prog.model_retries > allowed.model_retries
            or prog.planning_tokens > allowed.planning_tokens
            or prog.synthesis_tokens > allowed.synthesis_tokens
        )
        if (
            new.get("credential_digest") != old.get("credential_digest")
            or new["credential"] != old["credential"]
        ):
            selected_provider(new)
            if new["prefs"]["automatic"]:
                major = True
        if new["prefs"]["automatic"] and prog.interval_hours < allowed.interval_hours:
            major = True
        detail = "\n".join(changes) or title
        with self.tx() as db:
            if db.execute("SELECT version FROM cabinet").fetchone()[0] != version:
                raise ValueError("配置已变化")
            if major:
                cur = db.execute(
                    "INSERT INTO orders(created,base,title,details,payload,status) VALUES(?,?,?,?,?,'待审批')",
                    (now(), version, title, detail, encoded(new)),
                )
                return cur.lastrowid
            self.write_state(db, version, new, title, detail)
        return None

    def decide(self, order, action):
        if action not in ("准奏", "再议", "驳回"):
            raise ValueError("未知审批决定")
        with self.tx() as db:
            row = db.execute(
                "SELECT * FROM orders WHERE id=? AND status='待审批'", (order,)
            ).fetchone()
            if not row:
                raise ValueError("奏报已处理")
            if action == "准奏":
                self.write_state(
                    db, row["base"], json.loads(row["payload"]), action, row["details"]
                )
            else:
                db.execute(
                    "INSERT INTO journal(at,action,details) VALUES(?,?,?)",
                    (now(), action, row["details"]),
                )
            db.execute(
                "UPDATE orders SET status=?,decided=? WHERE id=?",
                (action, now(), order),
            )

    def rows(self, table):
        if table not in ("orders", "journal"):
            raise ValueError("未知档案")
        with closing(readonly(self.index)) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM " + table + " ORDER BY id DESC LIMIT 100"
                )
            ]

    def versions(self):
        with closing(readonly(self.index)) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM versions ORDER BY version DESC LIMIT 80"
                )
            ]
