# 主动科研探索使用手册

正式运行入口为 `python -m scripts.research_program`。一次周期从项目记忆和研究条件出发，选择调查阶段，检索论文并核查原文，再登记可证伪的假设与实验方案。之后的实际观测通过收件目录进入 SQLite，新的阶段和调查方向会使用对应的认识更新。原每日采集命令以及 `run`、`compare`、`review`、`experiment` 继续可用。

## 配置和运行

在仓库根目录使用 Python 3.11 或更新版本。安装研究依赖，创建需要编辑的项目配置。

```powershell
python -m pip install -r requirements-research.txt
python -m scripts.research_program init
```

配置位于 `.cache/research/program.toml`。设置 `project`、公开研究目标 `goal`、初始认识 `prior`、所属学科 `home_category`、来源 `providers` 和各项上限。使用同一 `project` 延续既有认识。要更换研究目标或初始认识，建立新项目。`external_scope = "public"` 表示项目材料可发给已配置的模型及文献服务。应用该配置前确保目标、先验和待导入观测均可发送。

设置四个现有环境变量 `RESEARCH_LLM_BASE_URL`、`RESEARCH_LLM_API_KEY`、`RESEARCH_LLM_MODEL`、`RESEARCH_LLM_TOKEN_FIELD`。最后一项默认 `max_tokens`。Windows 可使用当前帐户的 DPAPI 凭据文件。已经配置的文件可直接复用。初次配置时，支持安全输入和读取已复制的完整密钥。

```powershell
.\scripts\Set-ResearchProvider.ps1 -BaseUrl 'https://你的服务地址/v1' -Model '你的模型名' -FromClipboard -ClearClipboard
.\scripts\Invoke-ResearchProgram.ps1 -Operation doctor -Config .cache/research/program.toml
.\scripts\Invoke-ResearchProgram.ps1 -Operation tick -Config .cache/research/program.toml
.\scripts\Invoke-ResearchProgram.ps1 -Operation dashboard -Config .cache/research/program.toml
```

Windows 包装器默认把状态、报告和网页放在 `%LOCALAPPDATA%/DayResearchProgram`。用 `-State` 指向自己的 SQLite 文件。通用 CLI 默认使用 `.cache/research/state.sqlite3`。`doctor` 检查本地输入。`tick` 在到期时执行一个周期，并防止同一窗口重复消费。`status` 显示周期、预算和最新认识。`dashboard` 生成可在浏览器离线打开的单文件界面。

```bash
python -m scripts.research_program doctor
python -m scripts.research_program tick --inbox .cache/research/inbox
python -m scripts.research_program status
python -m scripts.research_program dashboard .cache/research/dashboard.html
python -m scripts.research_program export
```

若要延续旧版记忆，在停写后为旧 `exploration.db` 做一份备份。把备份传给 `--state` 并配置相同项目 ID、目标和先验。现有表和数据继续可读，新调查会写入新增的长期索引。报告目录保存每次 Markdown 和 JSON，可用 `--reports` 指定私有位置。

## 数据源、证据和预算

来源可选 `catalog`、`arxiv` 和 `crossref`。本地论文库以只读方式打开。Crossref 用于发现论文和识别 DOI，个别条目只有标题。arXiv 搜索遇到来源限制时可改用对应门类的官方每日 Atom 批次，报告会记录该范围。跨学科证据需要核查原始门类或可核对的学科来源。当前自动核验使用 arXiv 主门类信息。同行评议或论据是否足以支持因果结论仍需依据原研究设计判断。

全文核验对可公开访问的 arXiv、CVF 和 OpenReview PDF 生效。单次下载有字节和时限，抽取进程检查至多前 16 页并限制时间，挑选与调查相关的短片段。报告中的 `page` 可定位原文，`document_sha256` 可核对具体版本。摘要及有效的全文片段都可用于研判。不可读取和来源拒绝会保留轨迹。

每个 `tick` 同时受单周期、本 UTC 月及状态库累计预算限制。一个状态库内各项目共用计费台账。每次检索，包括重试、缓存、放宽和降级，各占一项 `search_attempts`。每次模型调用包括失败均占 `model_calls` 并预留对应的 `output_tokens`。PDF 按请求计数。模型返回的实际输入输出用量另记。服务商以其自身账单为准。配置 `model_timeout` 控制每次云端调用的 socket 超时，研判重试会减少证据上下文并记账。`export` 可在恢复后从 SQLite 重新生成报告，JSON 包括模型恢复得到的响应内容，请保存在访问受控的位置。

## 让实验进入下一轮调查

把测量文件和同目录的 `*.observation.json` 放进受信的收件目录，或用 `ingest PATH` 导入单项。清单中的 `metric` 必须与已登记的数值指标完全一致，`sha256` 必须匹配实际测量文件。在 `note` 记录试验方案、样本条件和基线。导入器可读取 JSON 的特定数值位置，或计算 CSV 中每个单位的对照与干预配对平均差。

```json
{
  "version": 1,
  "hypothesis": "从 status 取得已登记的假设 ID",
  "metric": "与已登记指标完全一致的文本",
  "note": "记录样本选择、实验条件、对照和数据质量",
  "artifact": "measurements.csv",
  "sha256": "测量文件的 SHA-256",
  "source": {
    "type": "paired_mean",
    "unit": "sample_id",
    "control": "control_value",
    "intervention": "intervention_value",
    "difference": "control_minus_intervention"
  }
}
```

读取 JSON 时，使用 `"source": {"type": "json_number", "path": ["results", "metric"]}`。同一假设下相同文件和指标只计一次。系统依据原阈值登记支持、反驳或混合结果，保留前后状态、文件指纹、指标和原假设。现场采样、实验装置和任意代码执行由独立的实测流程提供，系统可以持续处理已取得的可信观测。

新的测量证据可以触发对既有引文的复核。本期搜索材料不足时，挑战阶段可重新核查同一问题下已经引用的原文，标出 `origin_run`。这些文献不会记入本期的新检索结果。

## GitHub Actions 调度与恢复

`Research program` 工作流在默认分支且 `RESEARCH_AUTORUN=1` 时启用。每四小时检查一次，各项目用 TOML 中的周期长短判定是否到期。配置 GitHub Actions secrets `RESEARCH_PROGRAM_TOML`、`RESEARCH_LLM_API_KEY` 和 `RESEARCH_STATE_KEY`，以及变量 `RESEARCH_LLM_MODEL`。API Base URL 可用同名 secret 或变量，`RESEARCH_LLM_TOKEN_FIELD` 为可选变量。`RESEARCH_STATE_KEY` 是与 API 凭据独立的 32 字节随机密钥的 Base64 编码，需保留一份安全备份。

工作流首先将预留额度写入经过认证的加密 SQLite 检查点，推送到专用 `research-state` 分支，然后开始联网。该分支只包含 `state.enc`。运行结束时再提交实耗和研究记录。中断后的下一次执行看到预留额度，租约过期后按次数限制重试。临时运行环境中的原始报告保留在加密状态中，可在本地恢复阅读。常规工作流日志仅呈现运行状态。原先在采集工作流里的手动研究任务仅在私有仓库运行，以避免把明文记忆或报告放进公开任务日志和产物。

本地恢复时，从 `research-state` 分支取出 `state.enc`，在进程中设置 `RESEARCH_STATE_KEY` 和 `RESEARCH_STATE_CONTEXT=所有者/仓库`，并写到一个新的文件。已存在的目标文件会拒绝覆盖。

```bash
python -m scripts.research_program --state .cache/research/restored.sqlite3 restore state.enc
python -m scripts.research_program --state .cache/research/restored.sqlite3 dashboard .cache/research/dashboard.html
```

`seal` 生成本地加密备份，`restore` 校验密钥和上下文。定期核对托管调度设置和 `research-state` 分支，保留历史检查点以及安全的密钥备份。修改运行窗口或额度使用同一份配置，保留状态库才能维持累计上限。

更多实现细节见 [系统架构](research-architecture.md) 和[三组检索对照](research-exploration.md)。
