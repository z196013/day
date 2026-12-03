"""Human-readable investigation results and machine-readable comparison reports."""
from __future__ import annotations

import urllib.parse
from pathlib import Path

from . import collect_cv_papers as watch
from .research_domain import identifier

MODE_LABELS = {"fixed": "传统固定检索", "dynamic": "普通 LLM 动态检索", "method": "方法论驱动检索"}
STOP_LABELS = {
    "balanced_search": "主要问题已取得不同检索方向的材料，进入假设与实验设计",
    "saturated": "独立检索反复命中合格证据，交叉研判后达到本轮饱和判据",
    "evidence_review": "出现重复命中，研判未达到饱和所需的证据门槛",
    "round_limit": "达到调查轮数上限",
    "search_budget": "达到检索次数上限",
    "aggregate_budget": "达到研究计划的累计预算上限",
    "api_budget": "保留研判额度后，已无足够的模型规划额度",
    "model_stop": "模型判断可结束检索",
    "model_error": "模型调用失败，保留已完成的调查记录",
    "no_distinct_queries": "没有可执行的新查询",
}
OUTCOME_LABELS = {
    "proposal_ready": "获得可执行的待检验方案",
    "saturated": "达到本轮证据饱和判据",
    "monitoring": "该周期暂停付费调查并观察",
    "insufficient_evidence": "证据不足",
    "zero_hits": "检索零命中",
    "retrieval_failed": "来源检索失败",
    "query_format_error": "查询格式错误且无法修复",
    "no_executable_query": "没有可执行的新查询",
    "model_error": "模型规划或研判失败",
    "budget_exhausted": "累计预算耗尽",
}


def md(value: object) -> str:
    """Keep source or model text inert inside Markdown reports."""
    text = str(value).replace("\n", " ").replace("\r", " ").replace("&", "&amp;")
    for old, new in [("<", "&lt;"), (">", "&gt;"), ("|", "&#124;"), ("[", "&#91;"), ("]", "&#93;")]:
        text = text.replace(old, new)
    return text


def source_link(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
            return watch.md_link(urllib.parse.quote(url, safe=":/?&=#%+._~-"))
    except ValueError:
        pass
    return "无"


def report_text(result: dict) -> str:
    metrics, api = result["metrics"], result["api"]
    focus = next((issue for issue in result["issues"] if issue["id"] == result["issue"]), None)
    lines = [
        "# 主动科研探索", "", f"- 模式：{MODE_LABELS[result['mode']]}",
        f"- 项目：{md(result['project'])}", f"- 研究目标：{md(result['goal'])}",
        f"- 停止原因：{STOP_LABELS[result['stop']]}",
        f"- 本轮结果：{OUTCOME_LABELS[result['outcome']]}",
        f"- 检索：{metrics['effective_queries']} / {metrics['searches']} 个调查意图取得相关材料，"
        f"{metrics['unique_papers']} 篇去重文献，{metrics['new_to_memory']} 篇近期记忆中未见",
        f"- 共享检索预算：{metrics['retrieval_attempts']} / {result['retrieval']['maximum']}，"
        f"缓存 {metrics['retrieval_cache_hits']} 次，来源失败 {metrics['retrieval_failures']} 次",
        f"- 模型预算：{api['calls']} / {api['max_calls']} 次请求，"
        f"{api['reserved_output_tokens']} / {api['max_output_tokens']} 输出 token 已预留", "",
    ]
    if result["stop_reason"]:
        lines += [f"- 停止细节：{md(result['stop_reason'])}", ""]
    if focus:
        lines += ["## 主要研究问题", "", md(focus["question"]), "",
                  f"- 解释 A：{md(focus['claim_a'])}", f"- 解释 B：{md(focus['claim_b'])}",
                  f"- 优先级依据：{md(focus['reason'])}", ""]
    if result["warnings"]:
        lines += ["## 证据缺口与运行提示", ""] + [f"- {md(warning)}" for warning in result["warnings"]] + [""]
    lines += ["## 调查轨迹", ""]
    for decision in result["decisions"]:
        rankings = "、".join(f"{row['issue']}={row['priority']}" for row in decision["ranking"])
        stages = " → ".join(decision["stages"])
        details = " / ".join(filter(None, [md(decision["focus"]), rankings, stages]))
        lines.append(f"- 第 {decision['round']} 轮 {details}".rstrip())
        for index in decision["searches"]:
            search = result["searches"][index - 1]
            label = f"{search['provider']} {search['category']}".strip()
            hits = "、".join(search["evidence"]) or "0 篇"
            outcome = f"{search['outcome']}（{hits}）"
            if search.get("error"):
                outcome += f" {md(search['error'])}"
            if search.get("detail"):
                outcome += f"（{md(search['detail'])}）"
            query = " + ".join(search["terms"])
            lines.append(f"  - {search['lane']} / {label} / {md(query)} → {outcome}。{md(search['reason'])}")
            for attempt_id in search["attempt_ids"]:
                attempt = result["retrieval"]["attempts"][attempt_id - 1]
                category = attempt["category"] or "any"
                lines.append(f"    - {attempt['step']} / {attempt['source']} {md(category)} / {attempt['status']} / "
                             f"保留 {len(attempt['accepted'])} / {attempt['raw_hits']}，缓存 {attempt['cached']}")
    lines += ["", "## 证据", ""]
    for paper in result["evidence"]:
        lines.append(f"- {paper['id']} {md(paper['title'])} · {md(paper['source'])} · "
                     f"日报评级 {paper['rating']} · {source_link(paper['url'])}")
    if not result["evidence"]:
        lines.append("没有可用条目。")
    lines += ["", "## 待检验假设", ""]
    proposal = result["proposal"]
    if not proposal:
        lines.append("本轮未登记假设。")
        return "\n".join(lines) + "\n"
    lines += [md(proposal["claim"]), "",
              f"- 适用条件：{md(proposal['scope'])}", f"- 竞争解释：{md(proposal['alternative'])}",
              f"- 认识更新理由：{md(proposal['update_reason'])}"]
    if proposal.get("evidence_basis") == "context_only":
        lines.append("- 文献提供研究背景。假设的方向和效果有待独立检验。")
    if proposal.get("id"):
        lines.append(f"- 假设 ID：{proposal['id']}")
    if proposal.get("parent"):
        lines.append(f"- 先前版本：{proposal['parent']}")
    lines.append("")
    for cite in proposal["citations"]:
        lines.append(f"- {cite['id']} ({cite['relation']}) “{md(cite['quote'])}” — {md(cite['interpretation'])}")
        for key in ("condition_quote", "comparison", "outside_category", "mapping", "assumption", "role_rejection", "origin_run"):
            if cite.get(key):
                lines.append(f"  - {key} {md(cite[key])}")
        if cite.get("page"):
            lines.append(f"  - 全文第 {cite['page']} 页 · {source_link(cite['document_url'])} · SHA-256 `{cite['document_sha256']}`")
    test = proposal["test"]
    condition = "≥" if test["direction"] == "at_least" else "≤"
    labels = {"dataset": "数据集", "split": "数据划分", "baseline": "对照", "intervention": "干预",
              "protocol": "步骤", "confound_check": "混杂因素检查"}
    lines += ["", "### 验证方案", ""]
    lines += [f"- {label}：{md(test[key])}" for key, label in labels.items()]
    lines.append(f"- 预设判据：{md(test['metric'])} {condition} {test['threshold']}")
    trial = result.get("experiment")
    if trial:
        lines.extend(["", "## 受控实验", ""])
        if trial["status"] == "verified":
            value = trial["artifact"]["measurement"]
            lines.append(f"- 实际测量 {md(value['metric'])} = {md(value['value'])} · 合成条件 · 两个独立进程复算一致")
            lines.append(f"- 认识状态 {md(trial['feedback']['before'])} → {md(trial['feedback']['after'])}")
            lines.append(f"- 结果 SHA-256 `{md(trial['artifact_sha256'])}`")
        else:
            lines.append(f"- {md(trial['status'])} · {md(trial.get('reason'))}")
    return "\n".join(lines) + "\n"


def write_reports(directory: Path, results: list[dict], comparison: bool = False) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for result in results:
        path = directory / f"{result['id']}-{result['mode']}.md"
        temp = path.with_suffix(".md.tmp")
        temp.write_text(report_text(result), encoding="utf-8")
        temp.replace(path)
        watch.atomic_json(path.with_suffix(".json"), result)
    if not comparison:
        return path
    path = directory / f"{identifier()}-comparison.md"
    lines = [
        "# 三种检索策略对照", "", f"- 研究目标：{md(results[0]['goal'])}",
        "- 三组共用启动记忆、论文库快照、检索执行层、模型研判规则与单组预算。缓存调用仍占本组检索额度。",
        "- 有效查询至少保留一篇相关文献。恢复率以首次实际返回零篇的查询为分母。证据解释和方案价值仍需人工核对。", "",
        "| 策略 | 编译通过/候选 | 有效/已执行意图 | 零命中恢复/首次零命中 | 检索操作 | 反证/迁移引文 | 结果 | 模型请求 | 预留输出 tokens |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for result in results:
        metrics = result["metrics"]
        link = f"{result['id']}-{result['mode']}.md"
        lines.append(f"| [{MODE_LABELS[result['mode']]}]({link}) | {metrics['compiled_queries']}/{metrics['query_candidates']} | "
                     f"{metrics['effective_queries']}/{metrics['searches']} | "
                     f"{metrics['zero_hits_recovered']}/{metrics['initial_zero_hits']} | {metrics['retrieval_attempts']} | "
                     f"{metrics['challenging_papers_cited']}/{metrics['transfer_papers_cited']} | {OUTCOME_LABELS[result['outcome']]} | "
                     f"{metrics['api_calls']} | {metrics['reserved_output_tokens']} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    watch.atomic_json(path.with_suffix(".json"), {
        "goal": results[0]["goal"], "per_mode_limits": results[0]["limits"],
        "model": results[0]["model"], "providers": results[0]["providers"],
        "modes": {result["mode"]: {"id": result["id"], "metrics": result["metrics"], "stop": result["stop"],
                                  "outcome": result["outcome"], "ok": result["ok"]} for result in results},
    })
    return path
