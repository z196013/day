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
python -m scripts.research_program plan
python -m scripts.research_program tick --inbox .cache/research/inbox
python -m scripts.research_program status
python -m scripts.research_program audit
python -m scripts.research_program dashboard .cache/research/dashboard.html
python -m scripts.research_program export
```

`plan` 预览下一阶段、理由、可用来源和额度。它不领取周期，也不请求模型。Windows 包装器同样支持 `-Operation plan`。界面可查看模型调用时延和回执复用、实验状态、测量值以及累计开销。

若要延续旧版记忆，在停写后为旧 `exploration.db` 做一份备份。把备份传给 `--state` 并配置相同项目 ID、目标和先验。现有表和数据继续可读，新调查会写入新增的长期索引。报告目录保存每次 Markdown 和 JSON，可用 `--reports` 指定私有位置。

## 数据源、证据和预算

来源可选 `catalog`、`arxiv` 和 `crossref`。本地论文库以只读方式打开。Crossref 用于发现论文和识别 DOI，个别条目只有标题。arXiv 搜索遇到来源限制时可改用对应门类的官方每日 Atom 批次，报告会记录该范围。跨学科证据需要核查原始门类或可核对的学科来源。当前自动核验使用 arXiv 主门类信息。同行评议或论据是否足以支持因果结论仍需依据原研究设计判断。

全文核验对可公开访问的 arXiv、CVF 和 OpenReview PDF 生效。单次下载有字节和时限，抽取进程检查至多前 16 页并限制时间，挑选与调查相关的短片段。报告中的 `page` 可定位原文，`document_sha256` 可核对具体版本。摘要及有效的全文片段都可用于研判。不可读取和来源拒绝会保留轨迹。

每个 `tick` 同时受单周期、本 UTC 月及状态库累计预算限制。一个状态库内各项目共用计费台账。每次检索，包括重试、缓存、放宽和降级，各占一项 `search_attempts`。每次模型调用包括失败均占 `model_calls` 并预留对应的 `output_tokens`。PDF 按请求计数。模型返回的实际输入输出用量另记。服务商以其自身账单为准。

`model_timeout` 是正式周期中整个子进程请求的墙钟时限，默认 150 秒。规划和研判各预留 1,800 输出 tokens。正式周期把研判材料压缩为带出处的短引文，并为较长或失败的请求准备较短的版本。每次实际重试分别记账。调度重启时可复用已保存的响应。超时且没有响应回执的请求仍占额度，只有额度允许才发起下一次。`export` 可恢复报告及已取得的原始模型响应。应把这些 JSON 保存在受控位置。

## 受控自主实验

项目样例默认关闭实验。运行者可在已有授权范围内选择预注册算子，并为初次计算和独立复算都留出额度。每周期最多一个设计。以下仅为配置格式示例，需把各额度键并入现有对应段。

```toml
[experiments]
enabled = true
recipes = ["channel_shift"]
wall_seconds = 4

[monthly]
# 保留本段已有的模型、检索和全文额度
experiment_attempts = 6
experiment_seconds = 24

[lifetime]
# 保留本段已有的模型、检索和全文额度
experiment_attempts = 20
experiment_seconds = 80
```

| 算子 | 真实 CPU 检验内容 |
| --- | --- |
| `paired_estimators` | 对同一组合成测量比较样本均值和向零收缩，计算均方误差的配对差 |
| `channel_shift` | 生成合成 RGB，给定场景颜色偏移与通道衰减的交叉条件，比较灰世界和已知增益反演，报告归一化 RGB 指标 |
| `image_robust_location` | 生成带脉冲噪声的灰度图，比较均值与中位数估计真实亮度的绝对误差 |

系统只展示本项目允许的具体配置编号。模型选一个编号、登记与该配置相同的标量指标和阈值。验证程序绑定原文证据编号，实验程序绑定经过类型和范围检验的配置。子进程使用固定入口、空工作目录、最小环境变量和固定数据通道，不接受模型提供的 Python、命令、路径或网络目标。各算子限制样本数和图大小，子进程有墙钟时限，Linux 另外限制 CPU、地址空间和核心转储。

每个进程先扣一次启动额度及其完整时限。父进程核对输入指纹、指标、样本数和数值范围，独立复算完全一致才生成测量指纹与更新事件。证据记为合成设置下的测量。它可以更新该条件下的假设状态，对真实数据的外推仍需独立证据。未知算子、权限外设计、已经做过的相同实验、额度不足或故障不会触发测量入库。需要真实数据、外部设备、非标准代码或较高成本的实验由外部执行。

```bash
python -m scripts.research_program export-trial HYPOTHESIS_ID .cache/research/trial-proof.json
```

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

工作流使用经认证的加密 SQLite 检查点。专用 `research-state` 分支包含 `state.manifest` 和加密分块，未修改的数据块会复用。各项调用或实验启动前先持久化扣款和发送标记，模型响应与实验复算回执收妥即提交。工作流同样能读取早期的单文件 `state.enc`。租约到期后，在同一配置和预算内续用回执，失联期间处于发送状态的操作继续占用额度。原始报告保留在加密状态中，常规日志只输出运行状态。采集工作流中的旧手动研究任务仍仅在私有仓库中开放。

本地恢复时，在进程中设置 `RESEARCH_STATE_KEY` 和 `RESEARCH_STATE_CONTEXT=所有者/仓库`，取出分支中的加密文件，并写到一个新的 SQLite 文件。已存在的目标文件会拒绝覆盖。

```bash
bash scripts/research-state.sh fetch .cache/research/remote-checkpoint
python -m scripts.research_program --state .cache/research/restored.sqlite3 unpack .cache/research/remote-checkpoint
python -m scripts.research_program --state .cache/research/restored.sqlite3 dashboard .cache/research/dashboard.html
```

`seal` 生成本地加密备份，`restore` 校验密钥和上下文。定期核对托管调度设置和 `research-state` 分支，保留历史检查点以及安全的密钥备份。修改运行窗口或额度使用同一份配置，保留状态库才能维持累计上限。

更多实现细节见 [系统架构](research-architecture.md) 和[三组检索对照](research-exploration.md)。

## 治理审计与改革评价

`audit` 输出最近 64 条治理事件，可追查策略选择、证据审议、实践许可与周期收尾。旧版本未采集的审议记录保留为空。Windows 包装器同样接受 `-Operation audit`。

发展改革署可在同一研究库与项目配置上比较候选和稳定版。只读评估器读取保留的真实响应与决策输入，记录可配对的案件、候选瓶颈与摘要。旧资料缺少原始呈现范围时标记为归档重建。把输出保存在私有目录。

```bash
python -m scripts.research_evaluation assess .cache/research/state.sqlite3 .cache/research/program.toml > .cache/research/candidate.json
python -m scripts.research_evaluation compare .cache/research/baseline.json .cache/research/candidate.json
```

制作基线时，使用同一评估器文件和同一冻结账本，在基线检出的项目环境运行。比如在 Bash 中运行 `PYTHONPATH=/path/to/trusted-baseline python /path/to/v1/scripts/research_evaluation.py assess STATE CONFIG`。两边的评价器摘要、案件输入及配对集合须一致。结果供制度审议，默认不会变更正式策略。

## 初次接入托管状态

托管付费任务默认关闭。已经获准启用时，须预先准备 `research-state` 加密分支。首次接入在私有目录中操作，使用同一项目状态与累计账本，将状态密钥及仓库上下文放入进程环境。首次上传前核对 `git remote get-url origin` 及 `git ls-remote --heads origin refs/heads/research-state`。已有远程状态先拉取、解密、比对最近回执和支出；以较旧状态覆盖会丢失预算历史。

```bash
# 仅适用于已经核实的首次接入，在仓库根目录运行
bash scripts/research-state.sh fetch .cache/research/bootstrap
test ! -s .cache/research/bootstrap/parent || exit 1
python -m scripts.research_program --state .cache/research/state.sqlite3 pack .cache/research/bootstrap
bash scripts/research-state.sh publish .cache/research/bootstrap
```

恢复应使用新的空目录。`unpack` 要求目标文件不存在，恢复文件系统需支持硬链接，例如 NTFS 或 ext4。远端丢失、认证失败或有并发冲突时，托管工作流停止于下一次外部调用前。只读查询和原有免费采集可以独立运行。
