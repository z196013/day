"""Render a stand-alone local view of the research record without a web server."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path

from .research_explore import OUTCOME_LABELS
from .research_policy import Program
from .research_runtime import Runtime


STYLE = """
:root {font-family:system-ui,sans-serif;color:#172d35;background:#f2f6f5;color-scheme:light}
body {margin:0} main {max-width:1050px;margin:auto;padding:2rem clamp(1rem,5vw,3rem) 4rem}
header {border-bottom:2px solid #234e55;padding:0 0 1rem} h1 {margin:.35rem 0;font-size:clamp(1.7rem,4vw,2.55rem)}
h2 {font-size:1.2rem;margin:0 0 .8rem} p {line-height:1.55;margin:.4rem 0}
section {background:#fff;border:1px solid #cbd9d6;border-radius:12px;margin:1.25rem 0;padding:1.2rem}
.table {overflow:auto} table {width:100%;border-collapse:collapse;text-align:left} td,th {padding:.55rem .45rem;
border-bottom:1px solid #dce5e3;vertical-align:top} th {color:#294f57} code {font-size:.88rem;overflow-wrap:anywhere}
summary {cursor:pointer;font-weight:600} details {border-top:1px solid #dce5e3;padding:.65rem 0}
dt {font-weight:650} dd {margin:0 0 .4rem} .sub {color:#455e63;font-size:.92rem}
blockquote {margin:.5rem 0;padding-left:.8rem;border-left:3px solid #80a4a4}
"""
PHASES = {"survey": "调查", "repair": "修复检索", "challenge": "挑战既有解释", "verify": "核验", "diversify": "开拓",
          "replicate": "独立复验", "monitor": "观察"}
RESOURCE_LABELS = {"model_calls": "模型请求", "output_tokens": "模型预留输出 tokens",
                   "search_attempts": "检索操作", "pdf_requests": "PDF 请求",
                   "experiment_attempts": "试验进程启动", "experiment_seconds": "试验预留墙钟秒数"}
TRIAL_STATES = {"verified": "已核验", "external": "交由外部", "unverified": "核验未通过", "registered": "已登记"}


def escape(value: object) -> str:
    return html.escape(str(value))


def table(headers: tuple[str, ...], rows: list[tuple]) -> str:
    heads = "".join(f"<th scope='col'>{escape(title)}</th>" for title in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(value)}</td>" for value in row) + "</tr>" for row in rows)
    return f"<div class='table'><table><thead><tr>{heads}</tr></thead><tbody>{body}</tbody></table></div>"


def write_dashboard(runtime: Runtime, program: Program, output: Path) -> None:
    status = runtime.store.status(program.project, "method")
    history = runtime.history(program.project)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    budget = runtime.usage(month)
    parts = ["<!doctype html><html lang='zh-Hans'><head><meta charset='utf-8'>",
             "<meta name='viewport' content='width=device-width, initial-scale=1'>",
             f"<title>{escape(program.project)} · 科研探索</title><style>{STYLE}</style></head><body><main>",
             f"<header><p class='sub'>{escape(program.project)}</p><h1>科研探索</h1><p>{escape(program.goal)}</p></header>",
             "<section><h2>资源使用</h2>", table(("资源", f"本月（{month} UTC）", "累计"), [
                 (label, f"{budget['month'][key]} / {program.monthly[key]}",
                  f"{budget['lifetime'][key]} / {program.lifetime[key]}") for key, label in RESOURCE_LABELS.items()
             ]), "</section><section><h2>调查周期</h2>"]
    if history:
        parts.append(table(("周期起点（UTC）", "阶段", "状态", "结果", "恢复", "实验"), [
            (datetime.fromtimestamp(row["slot"], timezone.utc).strftime("%Y-%m-%d %H:%M"),
             PHASES.get(row["plan"]["phase"], row["plan"]["phase"]), row["state"],
             OUTCOME_LABELS.get(row.get("outcome"), row.get("outcome") or "进行中"), row["resumes"],
             TRIAL_STATES.get(row.get("experiment_status"), "—"))
            for row in history
        ]))
        parts.append(f"<p class='sub'>最近阶段依据 <code>{escape(history[0]['plan']['reason'])}</code></p>")
    else:
        parts.append("<p>尚无调查周期。</p>")
    last = next((row["run_id"] for row in history if row["run_id"]), None)
    if last:
        row = runtime.conn.execute("SELECT result FROM research_runs WHERE id=?", (last,)).fetchone()
        result = json.loads(row["result"])
        parts.append(f"<p class='sub'>最近运行 <code>{escape(last)}</code></p>")
        for warning in result["warnings"]:
            parts.append(f"<p class='sub'>{escape(warning)}</p>")
        if result.get("model_attempts"):
            parts.append("<details><summary>模型传输与恢复</summary>")
            parts.append(table(("阶段", "结果", "秒", "输入字节", "复用"), [
                (item["phase"], item["status"], item.get("duration_seconds"), item.get("request_bytes"),
                 "是" if item.get("replayed") else "否") for item in result["model_attempts"]
            ]))
            parts.append("</details>")
    parts.append("</section><section><h2>假设与验证方案</h2>")
    if not status["hypotheses"]:
        parts.append("<p>尚无可登记的假设。</p>")
    for item in status["hypotheses"]:
        draft = item["proposal"]
        test = draft["test"]
        direction = "≥" if test["direction"] == "at_least" else "≤"
        parts.append(f"<details><summary>{escape(item['status'])} · {escape(draft['claim'])}</summary>"
                     f"<p class='sub'><code>{escape(item['id'])}</code></p><dl>")
        for key, value in {"条件": draft["scope"], "竞争解释": draft["alternative"], "数据": test["dataset"],
                           "对照": test["baseline"], "干预": test["intervention"], "步骤": test["protocol"],
                           "判据": f"{test['metric']} {direction} {test['threshold']}"}.items():
            parts.append(f"<dt>{key}</dt><dd>{escape(value)}</dd>")
        parts.append("</dl></details>")
    knowledge = runtime.store.snapshot(program.project, "method", long_term=True)
    parts.append("</section><section><h2>受控实验</h2>")
    if program.experiments.enabled:
        parts.append(f"<p>当前授权 {escape('、'.join(program.experiments.recipes))} · 单进程 {program.experiments.wall_seconds} 秒</p>")
    else:
        parts.append("<p>本配置的受控实验已停用。</p>")
    trial_rows = runtime.conn.execute("""SELECT hypothesis,proof FROM research_executed_trials WHERE project=?
                                         ORDER BY hypothesis DESC LIMIT 12""", (program.project,)).fetchall()
    if not trial_rows:
        parts.append("<p>还没有通过双进程复算的实验。</p>")
    for row in trial_rows:
        proof = json.loads(row["proof"])
        measurement = proof["artifact"]["measurement"]
        parts.append(f"<details><summary>{escape(measurement['metric'])} · {escape(measurement['value'])}</summary>"
                     f"<p>合成条件 · {len(measurement['replicates'])} 次重复 · "
                     f"{escape(proof['feedback']['after'])}</p>"
                     f"<p>假设 <code>{escape(row['hypothesis'])}</code></p>"
                     f"<p>结果 SHA-256 <code>{escape(proof['artifact_sha256'])}</code></p></details>")
    parts.append("</section><section><h2>可追溯证据</h2>")
    for source in knowledge.findings:
        parts.append(f"<details><summary>{escape(source['role'])} · {escape(source['paper'])}</summary>"
                     f"<blockquote>{escape(source['quote'])}</blockquote>"
                     f"<p class='sub'>{escape(source['url'])}</p></details>")
    if not knowledge.findings:
        parts.append("<p>尚无已核对的引文。</p>")
    parts.append("</section><section><h2>认识更新</h2>")
    parts.append(table(("记录时间（UTC）", "类型", "假设", "更新后状态"), [
        (update["created_at"], update["kind"], update["hypothesis"], update["detail"]["after"])
        for update in status["updates"]
    ]))
    parts.append("</section></main></body></html>")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text("\n".join(parts), encoding="utf-8")
    temporary.replace(output)
