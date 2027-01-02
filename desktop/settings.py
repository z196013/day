"""Native settings and approval entry points. The cabinet service enforces every mutation."""

import copy
import json
import os
import sys
from contextlib import closing
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QInputDialog, QVBoxLayout

from scripts.research_dashboard import RESOURCE_LABELS
from scripts.research_experiments import RECIPES
from scripts.research_policy import ROOT, Program
from scripts.research_runtime import PROBE_ACCOUNT

from .model import credential_hash, editable, provider, save_provider, write_file
from .widgets import Form, bar, button, label, table

CYCLE = {
    "queries": ("检索尝试", 1, 18),
    "hits": ("每次检索文献数", 1, 8),
    "rounds": ("调查轮数", 1, 4),
    "api_calls": ("模型请求次数", 2, 8),
    "api_output_tokens": ("周期输出 Token", 4900, 40000),
    "pdf_requests": ("全文请求", 0, 4),
    "model_timeout": ("单次请求时限（秒）", 1, 180),
    "model_retries": ("每次模型操作重试", 0, 2),
    "retry_wait": ("重试基础等待（秒）", 0, 30),
    "planning_tokens": ("单次规划输出 Token 上限", 256, 32768),
    "synthesis_tokens": ("单次研判输出 Token 上限", 256, 32768),
}
TITLES = {
    "budget": "调整资源额度",
    "run": "手动科研与登录设置",
    "api": "模型传输设置",
    "sources": "调查范围",
    "trial": "受控实验权限",
    "system": "路径与显示",
    "new_provider": "新增云端配置",
    "profile": "切换云端配置",
}


def require(w):
    if not w.data:
        raise ValueError("请先在战略决策院选择档案或创建项目")


def choose(w, title, items):
    if not items:
        raise ValueError("暂无可选记录")
    v, ok = QInputDialog.getItem(w, title, "选择一项", items, 0, False)
    return v if ok else None


def local_file(w, title, save=False):
    return (QFileDialog.getSaveFileName if save else QFileDialog.getOpenFileName)(
        w, title
    )[0]


def edit(w, kind):
    require(w)
    rev, data = w.cabinet.current()
    d = copy.deepcopy(data)
    cfg = d["config"]
    prefs = d["prefs"]
    title = TITLES[kind]
    form = Form(
        w,
        title,
        {
            "budget": "本月按 UTC 结算。提高额度会生成奏报，准奏后生效。累计历史保留。",
            "run": "手动科研周期可产生云端费用。每日情报采集由内阁总览管理。",
            "trial": "仅开放已实现的合成 CPU 算子。每次验证包含执行与独立复算。",
            "new_provider": "OpenAI 兼容 Chat Completions · HTTPS。密钥仅使用当前 Windows 账户的 DPAPI 保存。",
            "api": "推理模型的输出额度可能含内部推理。规划和研判共用周期、月度及累计额度，提高上限需按原制度准奏。",
            "system": "报告路径供后续输出使用。科研状态库迁移需经工程部单独校验。",
        }.get(kind, "设置将保存为新的配置版本。"),
    )
    prog = Program.load(Path(data["config_file"]))

    def ints(section, keys, defs):
        for k in keys:
            title, lo, hi = defs[k]
            form.field(
                section + "." + k,
                title,
                cfg[section].get(k, editable(prog)[section][k]),
                "int",
                (lo, hi),
            )

    if kind == "budget":
        ints(
            "cycle",
            ("api_calls", "api_output_tokens", "queries", "pdf_requests"),
            CYCLE,
        )
        for section, title, hi in (
            ("monthly", "月", 2_000_000),
            ("lifetime", "累计", 20_000_000),
        ):
            for k, name in RESOURCE_LABELS.items():
                form.field(
                    section + "." + k,
                    title + " · " + name,
                    cfg[section][k],
                    "int",
                    (0, hi),
                )
        for k, name in (
            ("input_price", "输入单价 / 百万 Token"),
            ("output_price", "输出单价 / 百万 Token"),
        ):
            form.field("prefs." + k, name, prefs[k], "float", (0, 1000000))
        form.field(
            "prefs.currency",
            "计价币种",
            prefs["currency"],
            "choice",
            ["CNY", "USD", "EUR"],
        )
    elif kind == "run":
        ints(
            "schedule",
            ("interval_hours", "retry_limit"),
            {
                "interval_hours": ("周期间隔（小时）", 4, 168),
                "retry_limit": ("窗口尝试上限（含恢复）", 1, 3),
            },
        )
        ints("cycle", ("rounds", "queries", "hits", "pdf_requests"), CYCLE)
        form.field(
            "prefs.timeout_minutes",
            "周期时限（分钟）",
            prefs["timeout_minutes"],
            "int",
            (1, 240),
        )
        form.field("prefs.login", "登录 Windows 时打开客户端", prefs["login"], "bool")
    elif kind == "api":
        form.field(
            "prefs.directory_timeout",
            "网络及目录测试时限（秒）",
            prefs.get("directory_timeout", 30),
            "int",
            (1, 180),
        )
        ints(
            "cycle",
            (
                "model_timeout",
                "model_retries",
                "retry_wait",
                "planning_tokens",
                "synthesis_tokens",
            ),
            CYCLE,
        )
    elif kind == "sources":
        form.field("home_category", "主学科（arXiv 类目）", cfg["home_category"])
        for k in ("catalog", "crossref", "arxiv"):
            form.field(
                k,
                {"catalog": "本地论文库", "arxiv": "arXiv", "crossref": "Crossref"}[k],
                k in cfg["providers"],
                "bool",
            )
    elif kind == "trial":
        form.field("enabled", "允许本地受控实验", cfg["experiments"]["enabled"], "bool")
        form.field(
            "wall_seconds",
            "每个进程时限（秒）",
            cfg["experiments"]["wall_seconds"],
            "int",
            (1, 10),
        )
        for k, name in zip(RECIPES, ("配对估计量", "图像色偏", "图像稳健位置")):
            form.field(k, name, k in cfg["experiments"]["recipes"], "bool")
    elif kind == "system":
        form.field("papers", "论文数据库", d["papers"], "file")
        form.field("reports", "报告目录", d["reports"], "dir")
        form.field("prefs.proxy", "HTTPS 请求代理", prefs["proxy"])
        form.field(
            "prefs.remote_repo", "GitHub 仓库（所有者/仓库）", prefs["remote_repo"]
        )
        form.field("prefs.font_size", "正文字号", prefs["font_size"], "int", (9, 16))
        form.field("prefs.theme", "纸色", prefs["theme"], "choice", ["宣纸", "青灰"])
    elif kind == "new_provider":
        form.field("label", "配置名称")
        base = form.field("base", "API Base URL")
        secret = form.field("key", "API Key", "", "secret")
        model = form.field("model", "模型名称（可手填）")

        def get_models():
            if not base.text().strip() or not secret.text().strip():
                raise ValueError("请先填写地址和 API Key。")
            address, key = base.text(), secret.text()

            def apply(result):
                if form.isVisible() and address == base.text() and key == secret.text():
                    name = choose(form, "选择服务商模型", result["models"])
                    if name:
                        model.setText(name)

            from .cloud_actions import request_action

            w.job(
                lambda: request_action(w.cabinet, rev, "models", base=address, key=key),
                apply,
                "获取模型列表",
            )

        form.form.addRow("", button("获取并选择模型", lambda: w.guard(get_models)))
        form.field("json_mode", "服务商支持并要求 JSON 对象模式", False, "bool")
        form.field(
            "token",
            "Token 字段",
            "max_tokens",
            "choice",
            ["max_tokens", "max_completion_tokens"],
        )
    elif kind == "profile":
        paths = set((w.cabinet.home / "providers").glob("*.dpapi.json"))
        if d["credential"]:
            paths.add(Path(d["credential"]))
        options = {}
        for p in sorted(paths):
            if p.is_file():
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                options[f"{raw.get('label') or raw.get('model')} · {p.name}"] = str(p)
        form.field(
            "known",
            "已保存服务商",
            "选择其他凭据文件",
            "choice",
            ["选择其他凭据文件", *options],
        )
        form.field("file", "或选择 DPAPI 配置", "", "file")
    values = form.values()
    if values is None:
        return
    if kind == "sources":
        cfg.update(
            home_category=values["home_category"].strip(),
            providers=[k for k in ("catalog", "arxiv", "crossref") if values[k]],
        )
    elif kind == "trial":
        cfg["experiments"] = {
            "enabled": values["enabled"],
            "recipes": [k for k in RECIPES if values[k]],
            "wall_seconds": values["wall_seconds"],
        }
    elif kind == "new_provider":
        d["credential"] = save_provider(
            w.cabinet.home,
            values["label"],
            values["base"],
            values["model"],
            values["token"],
            values["key"],
            values["json_mode"],
        )
    elif kind == "profile":
        path = options.get(values["known"], values["file"])
        provider(path)
        d["credential"] = str(Path(path).resolve())
    else:
        for key, v in values.items():
            if "." in key:
                section, k = key.split(".")
                (prefs if section == "prefs" else cfg[section])[k] = v
            else:
                d[key] = v
    if kind in ("new_provider", "profile"):
        d["credential_digest"] = credential_hash(d["credential"])
    w.save(rev, d, title)


def select_model(w):
    from .cloud_actions import request_action
    from .model import selected_provider

    require(w)
    rev, data = w.cabinet.current()
    config = selected_provider(data)

    def apply(result):
        name = choose(w, "选择当前服务商的模型", result["models"])
        if not name or name == config.model:
            return
        data["credential"] = save_provider(
            w.cabinet.home,
            name,
            config.base_url,
            name,
            config.token_field,
            config.api_key,
            config.json_mode,
        )
        data["credential_digest"] = credential_hash(data["credential"])
        w.save(rev, data, "切换云端模型")

    w.job(lambda: request_action(w.cabinet, rev, "models"), apply, "获取模型列表")


def connect_archive(w):
    if w.data:
        raise ValueError("当前已绑定科研账本；请使用同账本项目切换或完整性迁移。")

    def pick(candidates):
        args = None
        if candidates:
            dialog = QDialog(w)
            dialog.resize(880, 590)
            dialog.setWindowTitle("选择科研档案")
            body = QVBoxLayout(dialog)
            body.addWidget(label("接续已有研究", "heading"))
            body.addWidget(
                label(
                    "请核对项目身份、最近活动、累计支出与论文快照。选择现役账本可以保留全部消费与研究记忆。",
                    "sub",
                )
            )
            grid = table(
                ["状态库", "项目", "最近活动", "累计模型请求"],
                [
                    [Path(r["state"]).name, r["project"], r["last"], r["calls"]]
                    for r in candidates
                ],
            )
            body.addWidget(grid)
            detail = label("", "sub")
            body.addWidget(detail)
            body.addWidget(label("用于今后调查的论文库", "cardTitle"))
            catalogs = QComboBox()
            body.addWidget(catalogs)

            def show(i):
                r = candidates[i]
                detail.setText(
                    "账本  "
                    + r["state"]
                    + "\n配置  "
                    + r["config"]
                    + "\n报告  "
                    + r["reports"]
                )
                catalogs.clear()
                local = (
                    Path(os.environ.get("LOCALAPPDATA", Path.home()))
                    / "DayResearchValidation"
                )
                paths = dict.fromkeys(
                    [Path(r["papers"]), *sorted(local.glob("*/papers.db"))]
                )
                for p in paths:
                    title = "随包公开目录" if p == ROOT / "papers.db" else p.parent.name
                    catalogs.addItem(title + "   ·   " + str(p), str(p))

            def other():
                path = local_file(w, "选择论文数据库")
                if path:
                    catalogs.addItem(path, path)
                    catalogs.setCurrentIndex(catalogs.count() - 1)

            grid.currentCellChanged.connect(
                lambda r, *unused: show(r) if r >= 0 else None
            )
            grid.selectRow(0)
            show(0)
            manual = 2
            body.addWidget(
                bar(
                    button("接续选中账本", dialog.accept, True),
                    button("选择其他论文库", other),
                    button("手动选择档案", lambda: dialog.done(manual)),
                    button("稍后", dialog.reject),
                )
            )
            result = dialog.exec()
            if result == QDialog.Rejected:
                return
            if result == QDialog.Accepted:
                r = candidates[grid.currentRow()]
                args = [
                    r["config"],
                    r["state"],
                    catalogs.currentData(),
                    r["reports"],
                    r["credential"],
                ]
        if args is None:
            form = Form(
                w, "选择已有研究档案", "项目标识、目标及初始认识必须与所选状态库一致。"
            )
            for k, title, v, typ in (
                ("config", "项目配置", "", "file"),
                ("state", "科研状态库", "", "file"),
                ("papers", "论文库", str(ROOT / "papers.db"), "file"),
                ("reports", "报告目录", str(w.cabinet.home / "reports"), "dir"),
                ("credential", "DPAPI 凭据（可选）", "", "file"),
            ):
                form.field(k, title, v, typ)
            values = form.values()
            if not values:
                return
            args = list(values.values())
        w.job(lambda: w.cabinet.bind(*args), lambda _: w.refresh(), "接续科研记忆")

    from .archive import discover

    w.job(discover, pick, "查找已有档案")


def project(w, action):
    if action == "bind":
        return connect_archive(w)
    if action == "new":

        def create(found):
            if not w.data and found:
                return connect_archive(w)
            f = Form(
                w,
                "建立科研项目",
                "目标及初始认识将成为固定项目身份。只填写允许发送给所选文献来源与模型的公开研究内容。",
            )
            f.field("project", "项目标识（小写英文）")
            f.field("goal", "长期目标", "", "long")
            f.field("prior", "初始认识", "", "long")
            if not w.data:
                f.field("papers", "论文库", str(ROOT / "papers.db"), "file")
            v = f.values()
            if v:
                w.job(lambda: w.cabinet.create(**v), lambda _: w.refresh(), "建立项目")

        from .archive import discover

        return w.job(discover, create, "检查历史账本") if not w.data else create([])
    require(w)
    rev, d = w.cabinet.current()
    if action == "export":
        dest = local_file(w, "导出项目配置", True)
        if dest:
            write_file(Path(dest), Path(d["config_file"]).read_bytes())
        return
    if action == "import":
        src = local_file(w, "导入同账本项目配置")
        if not src:
            return
        d["config"] = editable(Program.load(Path(src)))
    else:
        from .model import readonly

        with closing(readonly(d["state"])) as db:
            identities = {
                r[0]: (r[1], r[2])
                for r in db.execute(
                    "SELECT id,goal,prior FROM research_projects WHERE id <> ?",
                    (PROBE_ACCOUNT,),
                )
            }
        opt = choose(w, "切换项目", list(identities))
        if not opt:
            return
        current = d["config"]
        d["config"] = copy.deepcopy(d["projects"].get(opt, current))
        d["config"].update(
            project=opt, goal=identities[opt][0], prior=identities[opt][1]
        )
        for k in ("monthly", "lifetime"):
            d["config"][k] = current[k].copy()
        d["prefs"]["automatic"] = False
    w.save(rev, d, "导入项目设置" if action == "import" else "切换项目")


def observation(w):
    require(w)
    ids = [r["id"] for r in w.info["hypotheses"]]
    if not ids:
        raise ValueError("尚无已登记假设。先在科研部核对可证伪方案。")
    f = Form(w, "导入外部测量", "程序将重算指标、校验项目和文件指纹，并写入认识更新。")
    f.field("id", "登记的假设", ids[0], "choice", ids)
    f.field("artifact", "测量文件", "", "file")
    f.field("mode", "计算方式", "配对 CSV", "choice", ["配对 CSV", "JSON 数值"])
    for k, title in (
        ("unit", "样本 ID 列"),
        ("control", "对照列"),
        ("intervention", "干预列"),
        ("path", "JSON 层级（用 / 分隔）"),
    ):
        f.field(k, title)
    f.field(
        "sign", "配对差值方向", "对照减干预", "choice", ["对照减干预", "干预减对照"]
    )
    f.field("note", "观测条件及说明", "", "long")
    v = f.values()
    if not v:
        return
    s = (
        {
            "type": "paired_mean",
            **{k: v[k] for k in ("unit", "control", "intervention")},
            "difference": "control_minus_intervention"
            if v["sign"] == "对照减干预"
            else "intervention_minus_control",
        }
        if v["mode"] == "配对 CSV"
        else {
            "type": "json_number",
            "path": [
                int(p) if p.isdigit() else p for p in v["path"].strip("/").split("/")
            ],
        }
    )
    w.job(
        lambda: w.services.feedback(w.data, v["id"], v["note"], v["artifact"], s),
        lambda _: w.refresh(),
        "核验外部测量",
    )


def backup(w, op):
    require(w)
    if op == "copy":
        dest = local_file(w, "选择新账本位置", True)
        if dest:
            w.job(
                lambda: w.services.copy_and_relocate(Path(dest)),
                lambda _: w.refresh(),
                "备份并迁移",
            )
        return
    if op == "move":
        p = local_file(w, "选择已校验的完整账本副本")
        if p:
            w.job(
                lambda: w.services.relocate(p), lambda _: w.refresh(), "校验历史与迁移"
            )
        return
    f = Form(
        w,
        "加密备份" if op == "backup" else "恢复到独立副本",
        "请单独保管密钥和上下文。恢复成功后可核查副本，再通过完整性迁移启用。",
    )
    f.field(
        "path",
        "加密目录" if op == "unpack" else "加密文件",
        "",
        {"backup": "save", "unpack": "dir", "restore": "file"}[op],
    )
    f.field("key", "32 字节 Base64 密钥", "", "secret")
    f.field("context", "上下文（托管时为仓库全名）", "local")
    v = f.values()
    if v:
        w.job(
            lambda: w.services.checkpoint(op, w.data, **v),
            lambda p: w.detail("已完成", p),
            "校验加密检查点",
        )


def rollback(w):
    require(w)
    rev, current = w.cabinet.current()
    versions = {
        f"版本 {r['version']}  ·  {r['at']}  ·  在「{r['action']}」前": json.loads(
            r["payload"]
        )
        for r in w.cabinet.versions()
    }
    pick = choose(w, "恢复先前设置", list(versions))
    if not pick:
        return
    saved = versions[pick]
    for key in (
        "prefs",
        "credential",
        "credential_digest",
        "papers",
        "reports",
        "config",
    ):
        if key in saved:
            current[key] = saved[key]
    w.save(rev, current, "恢复设置版本")


def login_setting(cabinet):
    if os.name != "nt":
        return
    import winreg

    _, d = cabinet.current()
    if not d:
        return
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"
    ) as key:
        name = "DayResearchCabinet"
        if d["prefs"]["login"]:
            import subprocess

            cmd = (
                [sys.executable]
                if getattr(sys, "frozen", False)
                else [sys.executable, str(ROOT / "desktop_launcher.py")]
            )
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, subprocess.list2cmdline(cmd))
        else:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
