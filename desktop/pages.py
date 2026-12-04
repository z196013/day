"""Read-only departmental workspaces backed by the V1 archives."""

import json
import os
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
)

from scripts.research_dashboard import RESOURCE_LABELS
from scripts.research_reports import MODE_LABELS, OUTCOME_LABELS

from .archive import papers, stamp
from .settings import backup, edit, observation, project, rollback
from .widgets import ArtPanel, bar, button, card, label, table

GROUPS = {
    "中枢": [("home", "内阁总览"), ("orders", "奏报审批"), ("diagnose", "运行诊断")],
    "三院": [
        ("strategy", "战略决策院"),
        ("science", "科学审议院"),
        ("execute", "执行管理院"),
    ],
    "六部": [
        ("investigate", "调查部"),
        ("research", "科研部"),
        ("practice", "实践部"),
        ("resource", "资源部"),
        ("knowledge", "知识部"),
        ("engineering", "工程部"),
    ],
    "两署": [("audit", "监督审计署"), ("reform", "发展改革署")],
}
NAMES = {key: name for entries in GROUPS.values() for key, name in entries}


def display_path(value):
    if not value:
        return "未配置"
    p = Path(value)
    for root, name in (
        (tempfile.gettempdir(), "%TEMP%"),
        (os.environ.get("LOCALAPPDATA"), "%LOCALAPPDATA%"),
        (str(Path.home()), "%USERPROFILE%"),
    ):
        if root and p.is_relative_to(Path(root)):
            return str(Path(name) / p.relative_to(Path(root)))
    return str(p)


DESCRIPTIONS = {
    "orders": "审阅预算、权限及持续运行事项，查阅历次授权。",
    "diagnose": "查看阻塞任务的条件，以及负责处理的部门。",
    "strategy": "管理研究身份，追溯当前问题与历次战略选择。",
    "science": "核对论文引文、证据角色、竞争性解释及审议决定。",
    "execute": "安排科研周期，跟踪真实回执与恢复状态。",
    "investigate": "查阅公开文献、每日采集记录和项目检索轨迹。",
    "research": "检视待检验的研究主张、适用范围及实验设计。",
    "practice": "管理受控实验许可，核对独立复算，登记外部测量。",
    "resource": "按整套账本的月度与累计额度核对资源。",
    "knowledge": "追溯研究记忆、历次假设及认识更新。",
    "engineering": "维护模型、数据位置、客户端环境及加密检查点。",
    "audit": "核查正式周期的治理事件，以及桌面端设置与授权记录。",
    "reform": "审阅科研收益、能力瓶颈和独立对照。",
}


def readable(x):
    names = {
        "project": "项目",
        "mode": "模式",
        "goal": "研究目标",
        "issue": "研究问题",
        "claim": "假设主张",
        "scope": "适用范围",
        "alternative": "竞争解释",
        "test": "验证设计",
        "dataset": "数据集",
        "baseline": "对照",
        "intervention": "干预",
        "protocol": "实验步骤",
        "metric": "指标",
        "threshold": "阈值",
        "direction": "判据方向",
        "quote": "核验原文",
        "paper": "文献",
        "role": "证据角色",
        "parent": "前序版本",
        "status": "状态",
        "proposal": "登记方案",
        "before": "原认识",
        "after": "更新后认识",
        "detail": "详情",
        "proof": "核验回执",
        "kind": "事项",
        "actor": "负责机构",
        "created_at": "记录时间",
        "hypothesis": "登记假设",
        "plan": "计划",
        "reason": "依据",
        "outcome": "调查结果",
    }

    def render(v, depth=0):
        if isinstance(v, str) and v.startswith(("{", "[")):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        prefix = "  " * depth
        if isinstance(v, dict):
            return "\n".join(
                prefix
                + names.get(k, k)
                + "  "
                + (
                    "\n" + render(val, depth + 1)
                    if isinstance(val, (dict, list))
                    else render(val)
                )
                for k, val in v.items()
            )
        if isinstance(v, list):
            return "\n".join(prefix + "• " + render(i, depth + 1).lstrip() for i in v)
        return str(v if v is not None else "—")

    if isinstance(x, (list, dict)):
        return render(x)
    return str(x if x is not None else "—")


def page(w, key, layout):
    data, info = w.data, w.info
    cfg = data.get("config", {})
    runs = info["runs"]
    latest = runs[0] if runs else {}

    def box(title, aside=""):
        frame, col = card(title, aside)
        layout.addWidget(frame)
        return col

    def text(col, s, style=""):
        col.addWidget(label(s, style))

    def btn(name, fn, primary=False):
        return button(name, lambda: w.guard(fn), primary)

    def buttons(col, *pairs):
        # Wrap actions at narrow widths.
        g = QGridLayout()
        g.setAlignment(Qt.AlignLeft)
        for i, (name, fn) in enumerate(pairs):
            g.addWidget(btn(name, fn), i // 3, i % 3)
        col.addLayout(g)

    def records(title, rs, columns):
        c = box(title, f"{len(rs)} 条")
        listing(c, rs, columns)

    def listing(c, rs, columns):
        if not rs:
            return text(c, "当前档案暂无此类记录。", "sub")
        rows = [[r.get(k, "—") for k, _ in columns] for r in rs]
        c.addWidget(
            table([h for _, h in columns], rows, lambda i: w.detail("案卷详情", rs[i]))
        )

    def configs(kind):
        return lambda: edit(w, kind)

    def go(k):
        return lambda: w.navigate(k)

    def hypotheses():
        return [{**r, **r["proposal"]} for r in info["hypotheses"]]

    def entries(key):
        return [x for r in runs for x in (r.get(key) or []) if isinstance(x, dict)][:80]

    def outcomes():
        return [
            {
                "outcome": OUTCOME_LABELS.get(r.get("outcome"), r.get("outcome")),
                "mode": MODE_LABELS.get(r.get("mode")),
                "issue": r.get("issue"),
                "record": r,
            }
            for r in runs
        ]

    def show_report():
        if not latest:
            return w.detail("科研报告", "当前项目尚无完成的调查周期。")
        w.report(latest)

    def runcontrols(c):
        buttons(
            c,
            ("启动 / 继续科研", w.start_cycle),
            ("暂停新任务", w.pause),
            ("查看科研报告", show_report),
            ("历次研究报告", w.archived_reports),
        )

    if key != "home":
        text(layout, NAMES[key], "heading")
        text(layout, DESCRIPTIONS[key], "sub")
    if key == "home":
        art = ArtPanel(Path(__file__).parent / "assets/pavilion.png")
        col = QVBoxLayout(art)
        col.setContentsMargins(24, 16, 16, 15)
        text(col, "科研内阁  /  中枢", "accent")
        text(col, "内阁总览", "heroTitle")
        text(col, "从调查出发，在实践中检验认识。", "sub")
        col.addWidget(
            bar(
                btn(
                    "启动 / 继续科研" if data else "接续科研档案",
                    w.start_cycle if data else lambda: project(w, "bind"),
                    True,
                ),
                btn("查看报告", show_report)
                if data
                else btn("建立项目", lambda: project(w, "new")),
            )
        )
        layout.addWidget(art)
        strip = QHBoxLayout()
        for name, value in (
            ("馆藏论文", info["papers"]),
            ("登记假设", info["counts"].get("hypotheses", 0)),
            ("归档引文", info["counts"].get("findings", 0)),
            ("待审奏报", sum(o["status"] == "待审批" for o in w.orders)),
        ):
            tile, c = card()
            text(c, name, "sub")
            text(c, f"{value:,}", "num")
            strip.addWidget(tile)
        layout.addLayout(strip)
        c = box("内阁工作简报", info["phase"])
        text(
            c,
            cfg.get("goal")
            or f"已发现 {len(w.candidates)} 套可接续档案。选择状态库以载入研究记忆、预算和报告。",
        )
        text(
            c, "主要问题  ·  " + (info["issue"] or "待调查产生并排序研究问题。"), "sub"
        )
        if latest:
            text(
                c, "最新结果  ·  " + OUTCOME_LABELS.get(latest.get("outcome"), "已登记")
            )
            claim = (latest.get("proposal") or {}).get("claim")
            if claim:
                text(c, claim)
        if data:
            text(
                c,
                f"累计模型额度  {info['spent']['model_calls']} / {cfg['lifetime']['model_calls']}     ·     {w.services.status}",
                "sub",
            )
            buttons(
                c,
                ("暂停新任务", w.pause),
                ("查看诊断", go("diagnose")),
                ("审阅奏报", go("orders")),
            )
        c = box("部门动向")
        brief = [
            (
                "调查部",
                f"本轮取得 {latest.get('metrics', {}).get('unique_papers', 0)} 篇去重文献"
                if latest
                else f"公开目录 {info['papers']} 篇",
            ),
            ("科研部", f"登记假设 {info['counts'].get('hypotheses', 0)} 项"),
            ("实践部", f"最近核验档案 {len(info['trials'])} 件"),
            (
                "资源部",
                next(
                    (i[0] for i in w.problems if i[2] == "resource"), "预算见资源账册"
                ),
            ),
            ("知识部", f"归档 {info['counts'].get('runs', 0)} 次调查"),
            (
                "工程部",
                "云端配置已登记" if data.get("credential") else "待接续云端配置",
            ),
        ]
        activity = QGridLayout()
        for i, (name, value) in enumerate(brief):
            activity.addWidget(label(name, "cardTitle"), (i // 3) * 2, i % 3)
            activity.addWidget(label(value, "sub"), (i // 3) * 2 + 1, i % 3)
        c.addLayout(activity)
    elif key == "orders":
        pending = [o for o in w.orders if o["status"] == "待审批"]
        if not pending:
            text(
                box("待审事项"),
                "目前没有待审奏报。预算提高、实验扩权及自动运行申请将在此出现。",
                "sub",
            )
        for o in pending:
            c = box(o["title"], f"奏字 {o['id']}")
            text(c, o["details"])
            desired = json.loads(o["payload"])
            texts = []
            if any(
                desired["config"][scope] != cfg.get(scope)
                for scope in ("monthly", "lifetime", "cycle")
            ):
                texts.append(
                    "资源部建议核对可承担的最高消耗。提高额度可支持更多调查，也可能增加 API 费用或 CPU 时间。"
                )
            if desired["config"]["experiments"] != cfg.get("experiments"):
                texts.append(
                    "实践部建议核对算子及执行秒数。准奏后，核验通过的方案可使用这些本地资源。"
                )
            if desired["prefs"].get("automatic") and not data.get("prefs", {}).get(
                "automatic"
            ):
                texts.append(
                    "执行管理院建议核对累计上限。客户端运行期间可自主启动到期周期并发生费用。"
                )
            if desired["prefs"].get("login") and not data.get("prefs", {}).get("login"):
                texts.append(
                    "登录启动会在当前 Windows 账户注册工作台。自动科研另由其运行开关控制。"
                )
            text(
                c,
                "\n".join(texts)
                or "请核对执行条件与授权范围，准奏将应用本次设置版本。",
                "sub",
            )
            buttons(
                c,
                *[
                    (a, lambda a=a, n=o["id"]: w.decide(n, a))
                    for a in ("准奏", "再议", "驳回")
                ],
            )
        records(
            "历次奏报",
            [
                {k: o[k] for k in ("title", "status", "created", "decided", "details")}
                for o in w.orders
            ],
            [("title", "事项"), ("status", "批复"), ("created", "提出时间")],
        )
    elif key == "diagnose":
        if not w.problems:
            text(
                box("本地预检"),
                "当前未发现本地阻塞。云端模型可用性可在工程部单独测试。",
            )
        for title, detail, target, block in w.problems:
            c = box(title, "阻塞" if block else "提示")
            text(c, detail)
            c.addWidget(bar(btn("前往" + NAMES[target], go(target))))
        c = box("托管状态")
        text(c, w.remote_status, "sub")
        buttons(c, ("检查远程检查点", w.remote), ("托管配置", w.hosted))
    elif key == "strategy":
        c = box(cfg.get("project", "选择项目"), info["phase"])
        text(c, cfg.get("goal", "接续本机已有项目，或以零额度建立首个工作区。"))
        if cfg:
            text(c, "初始认识  ·  " + (cfg.get("prior") or "未登记"), "sub")
        buttons(
            c,
            ("接续已有档案", lambda: project(w, "bind")),
            ("建立项目", lambda: project(w, "new")),
            ("切换项目", lambda: project(w, "switch")),
            ("导入配置", lambda: project(w, "import")),
            ("导出配置", lambda: project(w, "export")),
            ("调查范围", configs("sources")),
        )
        records(
            "问题与竞争解释",
            entries("issues"),
            [("question", "研究问题"), ("claim_a", "解释 A"), ("claim_b", "解释 B")],
        )
        records(
            "决策轨迹",
            entries("decisions"),
            [("focus", "主要问题"), ("round", "轮次"), ("stages", "调查阶段")],
        )
    elif key == "science":
        records(
            "科学审议",
            [r for r in info["audit"] if r["kind"] == "science.reviewed"],
            [("actor", "权责"), ("kind", "审议事件"), ("detail", "决定及理由")],
        )
        records(
            "证据引文与审议来源",
            info["findings"],
            [
                ("quote", "证据原文"),
                ("role", "证据角色"),
                ("admission", "分类依据"),
                ("paper", "文献"),
            ],
        )
        records(
            "竞争性解释",
            hypotheses(),
            [("alternative", "竞争解释"), ("claim", "主张"), ("scope", "适用范围")],
        )
        records(
            "调查判定",
            outcomes(),
            [("outcome", "结果"), ("issue", "问题"), ("mode", "模式")],
        )
    elif key == "execute":
        c = box("周期控制", w.services.status)
        runcontrols(c)
        text(
            c,
            (
                "本地自动科研已授权"
                if data.get("prefs", {}).get("automatic")
                else "手动运行"
            )
            + "  ·  关机后本地任务暂停。",
            "sub",
        )
        buttons(
            c,
            ("周期及调度", configs("run")),
            ("运行诊断", go("diagnose")),
            ("托管配置", w.hosted),
        )
        records(
            "科研周期",
            [
                {
                    **r,
                    "time": stamp(r["slot"]),
                    "outcome": OUTCOME_LABELS.get(r["summary"].get("outcome"), "—"),
                }
                for r in info["ticks"]
            ],
            [
                ("time", "窗口"),
                ("state", "状态"),
                ("attempt", "尝试"),
                ("outcome", "结果"),
            ],
        )
    elif key == "investigate":
        c = box("文献目录", f"{info['papers']} 篇")
        q = QLineEdit()
        q.setPlaceholderText("检索题名或摘要")
        grade = QComboBox()
        grade.addItems(["所有评级", "S", "A", "B", "C"])
        source = QLineEdit()
        source.setPlaceholderText("采集来源（可选）")
        c.addWidget(bar(q, grade, source))
        holder = QVBoxLayout()
        c.addLayout(holder)

        offset = 0

        def query(start=0):
            nonlocal offset
            if not data:
                return
            if "检索本地目录" in w.busy:
                return
            offset = start
            args = (
                data["papers"],
                q.text(),
                "" if not grade.currentIndex() else grade.currentText(),
                source.text(),
                offset,
                151,
            )
            generation = w.generation

            def present(rs):
                if generation != w.generation:
                    return
                w.paper_results(holder, rs[:150])
                back.setEnabled(start > 0)
                forward.setEnabled(len(rs) > 150)
                position.setText(
                    f"{start + 1}–{start + min(150, len(rs))}" if rs else "0 篇"
                )

            w.job(
                lambda: papers(*args),
                present,
                "检索本地目录",
                token=key,
            )

        c.addWidget(
            bar(
                btn("检索目录", query, True),
                btn("历史日报", w.dailies),
                btn("调查来源", configs("sources")),
            )
        )
        back = btn("上一页", lambda: query(max(0, offset - 150)))
        forward = btn("下一页", lambda: query(offset + 150))
        position = label("", "sub")
        back.setEnabled(False)
        forward.setEnabled(False)
        c.addWidget(bar(back, position, forward))
        q.returnPressed.connect(query)
        if data:
            w.defer(query, key)
        records(
            "主动调查轨迹",
            [
                {**s, "query": " · ".join(s.get("terms", [])) or s.get("query", "—")}
                for s in entries("searches")
            ],
            [("query", "查询"), ("provider", "来源"), ("outcome", "结果")],
        )
    elif key == "research":
        records(
            "假设与验证方案",
            hypotheses(),
            [("claim", "待检验主张"), ("scope", "范围"), ("status", "状态")],
        )
        records(
            "跨学科迁移证据",
            [r for r in info["findings"] if r.get("role") == "transfer"],
            [
                ("paper", "文献"),
                ("mapping", "迁移关系"),
                ("admission", "分类依据"),
                ("issue", "问题"),
            ],
        )
    elif key == "practice":
        c = box("实验许可")
        e = cfg.get("experiments", {})
        text(
            c,
            ("已授权  ·  " + "、".join(e.get("recipes", [])))
            if e.get("enabled")
            else "本地合成实验关闭。",
        )
        buttons(
            c,
            ("实验许可", configs("trial")),
            ("资源额度", configs("budget")),
            ("导入外部测量", lambda: observation(w)),
        )
        records(
            "独立复算档案",
            info["trials"],
            [
                ("hypothesis", "登记假设"),
                ("design", "设计指纹"),
                ("proof", "测量与核验"),
            ],
        )
        records(
            "实践反馈",
            [r for r in info["updates"] if r["kind"] == "experiment"],
            [
                ("hypothesis", "假设"),
                ("created_at", "反馈时间"),
                ("detail", "认识更新"),
            ],
        )
    elif key == "resource":
        c = box("资源账册", "UTC 月度结算")
        if cfg:
            rows = [
                [
                    n,
                    info["monthly"][k],
                    cfg["monthly"][k],
                    info["spent"][k],
                    info["reserved"][k],
                    cfg["lifetime"][k],
                    max(
                        0,
                        min(
                            cfg["monthly"][k] - info["monthly"][k],
                            cfg["lifetime"][k] - info["spent"][k],
                        ),
                    ),
                ]
                for k, n in RESOURCE_LABELS.items()
            ]
            c.addWidget(
                table(
                    [
                        "资源",
                        "本月计账",
                        "月上限",
                        "累计计账",
                        "在途预留",
                        "累计上限",
                        "可用",
                    ],
                    rows,
                )
            )
        buttons(c, ("调整额度与单价", configs("budget")), ("审阅奏报", go("orders")))
        c = box("服务商报告用量")
        a, b = info["tokens"]
        p = data.get("prefs", {})
        text(c, f"本项目科研周期及已确认推理测试合计   输入 {a:,} Token   /   输出 {b:,} Token")
        priced = bool(p.get("input_price") or p.get("output_price"))
        text(
            c,
            (
                f"估算 {p['currency']} {(a * p['input_price'] + b * p['output_price']) / 1_000_000:.6f}"
                if priced
                else "尚未配置 Token 单价"
            )
            + "。无 usage 的请求、缓存折扣及失败计费以服务商账单为准。",
            "sub",
        )
        records(
            "最近预扣事件",
            info["events"],
            [("charges", "计账资源"), ("created_at", "时间"), ("detail", "原因")],
        )
    elif key == "knowledge":
        records(
            "认识更新",
            info["updates"],
            [("detail", "认识变化"), ("kind", "依据"), ("created_at", "时间")],
        )
        records(
            "假设谱系",
            hypotheses(),
            [
                ("claim", "主张"),
                ("id", "版本"),
                ("parent", "前序假设"),
                ("status", "状态"),
            ],
        )
        records(
            "证据档案",
            info["findings"],
            [("quote", "核对引文"), ("paper", "文献"), ("role", "角色")],
        )
    elif key == "engineering":
        c = box("云端模型", "Chat Completions")
        text(c, w.model_label, "sub")
        buttons(
            c,
            ("新增服务商", configs("new_provider")),
            ("切换服务商", configs("profile")),
            ("高级传输设置", configs("api")),
        )
        buttons(c, ("网络连通性", lambda: w.connection("network")), ("模型目录", lambda: w.connection("catalog")),
                ("真实推理（计费）", lambda: w.connection("inference")))
        buttons(
            c,
            ("路径与显示", configs("system")),
            ("托管配置", w.hosted),
        )
        c = box("档案与恢复")
        text(c, "桌面档案  ·  " + display_path(w.cabinet.home), "sub")
        for k, title in (
            ("state", "科研账本"),
            ("papers", "论文库"),
            ("reports", "报告"),
            ("config_file", "生效配置"),
            ("credential", "凭据"),
        ):
            if data:
                text(c, title + "  ·  " + display_path(data.get(k)), "sub")
        buttons(
            c,
            ("加密备份", lambda: backup(w, "backup")),
            ("恢复到副本", lambda: backup(w, "restore")),
            ("接续完整副本", lambda: backup(w, "move")),
            ("迁移到新位置", lambda: backup(w, "copy")),
            ("恢复先前设置", lambda: rollback(w)),
            ("生成备份密钥", w.make_key),
            ("打开运行日志", go("audit")),
            ("使用手册", w.manual),
        )
        c.addWidget(bar(btn("恢复托管分块目录", lambda: backup(w, "unpack"))))
    elif key == "audit":
        records(
            "治理审计",
            info["audit"],
            [("actor", "责任机构"), ("kind", "决定"), ("detail", "核验内容")],
        )
        records(
            "客户端授权与操作",
            w.journal,
            [("action", "事项"), ("at", "时间"), ("details", "详情")],
        )
    elif key == "reform":
        c = box("独立评价")
        text(
            c,
            "比较正式研究记录中的证据、假设及认识修正。归档回放与当期云端调查分开解释。",
        )
        buttons(
            c,
            ("评估本项目", w.evaluate),
            ("查看发展路线", w.roadmap),
            ("历次制度决议", w.decisions),
        )
        records(
            "已归档对照与调查",
            outcomes(),
            [("outcome", "实际结果"), ("mode", "检索模式"), ("issue", "主要问题")],
        )
        text(
            box("改革权限"),
            "新制度与策略替换须经独立评价和授权。当前桌面端提供只读评估。",
            "sub",
        )
    layout.addStretch()
