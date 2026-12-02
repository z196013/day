# 主动科研探索

探索模式面向水下图像增强研究。它读取每日采集器的论文库，用可核对的摘要证据形成待检验假设，并根据人工复核与实验记录选择下一轮调查方向。

## 配置与运行

在项目根目录使用 Python 3.11 或更新版本。探索模块使用 Python 标准库。现有日报继续通过 `python scripts/collect_cv_papers.py` 运行。

配置支持 Chat Completions 协议的云端服务。PowerShell 示例中的地址和模型名替换为服务商提供的值。

```powershell
$env:RESEARCH_LLM_BASE_URL = 'https://your-provider.example/v1'
$env:RESEARCH_LLM_MODEL = 'your-cloud-model'
$env:RESEARCH_LLM_API_KEY = Read-Host 'Cloud API key' -MaskInput
```

`RESEARCH_LLM_BASE_URL` 接受 HTTPS API 前缀或完整的 `/chat/completions` 地址。默认发送 `max_tokens`。如果服务商要求 `max_completion_tokens`，把 `RESEARCH_LLM_TOKEN_FIELD` 设为 `max_completion_tokens`。模型需要能在消息正文中返回 JSON。研究目标、已有认识、引用摘录和登记的反馈可能发送给该云端服务。

```powershell
python -m scripts.research_explore run --mode method --project uie --goal "跨水体条件下，什么因素限制水下图像色偏校正？" --prior "已有方法在训练水体上有效，跨水体证据有限。"
python -m scripts.research_explore status --project uie
```

首次创建项目时可给出 `--goal` 和 `--prior`。以后用同一项目名继续，省略这两个参数。更换研究目标时使用新的项目名。省略 `--project` 时使用 `underwater` 和内置研究目标。

本地状态默认在 `exploration.db`。每次运行在 `.cache/research/reports/` 输出一份 Markdown 和对应 JSON。报告包括各轮候选问题的排序、走过的检索路线、来源失败或降级、停查原因、证据和实验方案。JSON 还保存每项查询、去重标识及预算消耗。可在子命令前传入 `--memory-db PATH`，在 `run` 或 `compare` 后传入 `--papers-db PATH`、`--reports-dir PATH`。探索以只读方式打开论文库。

## 四篇文章怎样影响程序决策

| 启发 | 已实现的行为 |
| --- | --- |
| 矛盾的主次随条件变化 [《矛盾论》](https://www.marxists.org/chinese/maozedong/marxist.org-chinese-mao-193708.htm) | 模型提出有相反预期的候选问题。程序按影响 × 3、未知程度 × 2、可检验性评分，再按人工判断、实验状态、本轮重复度和调查连续性调整，排序决定检索资源投向。 |
| 针对实际情况调查 [《反对本本主义》](https://www.marxists.org/chinese/maozedong/marxist.org-chinese-mao-193005.htm) | 每一轮用新证据和反馈生成查询。程序限制来源与检索语法，为反证和跨学科检索保留额度，拦截本轮重复查询。跨领域类别由模型结合具体可迁移机制决定。 |
| 认识回到实践检验 [《实践论》](https://www.marxists.org/chinese/maozedong/marxist.org-chinese-mao-193707.htm) | 证据 ID 必须来自这一轮实际检索，引用片段必须能在交给模型的标题或摘要中找到。只有带可度量指标、阈值、划分和对照的假设才入库。人工记录实验后，程序据预设阈值更新认识，新假设保留旧版本链接。 |
| 根据发展阶段调整资源 [《论持久战》](https://www.marxists.org/chinese/maozedong/marxist.org-chinese-mao-193805b.htm) | 方法组从摸底、挑战推进到综合。覆盖到位可提前研判。只有两轮独立查询反复取得合格证据、没有新增且研判满足反证及适用的迁移门槛时，结果才标为本轮饱和。硬预算始终有效。 |

这是将四篇作品中的调查、判断与验证思想转用于科研的工程设计。阅读材料亦可见用户提供的[毛泽东著作资料库](https://github.com/M0rtzz/Selected-Works-of-MaoTseTung)。

方法组将直接证据、反证和跨学科检索放在同一个主要问题下。涉及失败、竞争解释和适用边界的检索可以返回空结果。即使搜到结果，摘要也可能不足以否定假设。程序核验引文出处，证据角色和推论由模型提出，需研究者核对全文。日报评级只作为原系统的参考分，其他学科的记录即使日报评级较低仍可进入证据集。

默认检索本地日常论文库和 arXiv。三种策略共用执行层。第一个短语作为必要概念，其余短语提供约束。零命中时可放宽修饰语、应用规范化和有出处的缩写变体、放宽类别或更换来源。arXiv 查询不可用时，按类别尝试每日 Atom 公告。报告保存输入、编译结果、逐步路线、相关性判定和预算消耗。`--providers catalog` 可只查询本地论文库。[arXiv 公告源说明](https://info.arxiv.org/help/rss.html)

## 录入复核和实验

从报告或 `status` 复制假设 ID。人工复核可登记 `prioritize`、`deprioritize` 或 `revise`。其中 `revise` 和未达到阈值的实验会提升相关问题的复查优先级，并优先考虑反证。

```powershell
python -m scripts.research_explore review --hypothesis ID --judgment revise --note "需改用未见水体作为外部测试集"
python -m scripts.research_explore experiment --hypothesis ID --value 0.4 --note "在报告指定的划分和对照上运行，登记预定指标的测量值"
python -m scripts.research_explore run --mode method --project uie
```

`0.4` 仅用于说明参数。实际按报告指标定义录入测量值，包括单位所对应的计算方式和差值方向。可用 `--reference` 附上实验记录地址或编号。方案有偏差或结果不可比较时用 `--inconclusive` 代替 `--value`，注明原因。同一假设有同时达标和未达标的实验时显示 `mixed`。人工复核、实验记录和新假设分别写入更新日志。完全相同的假设和验证方案沿用已有登记。实验由研究者执行。

## 三组对照

```powershell
python -m scripts.research_explore compare --project uie --queries 6 --api-calls 5 --api-output-tokens 12400
```

| 模式 | 查询决策 |
| --- | --- |
| `fixed` | 复用采集器的水下视觉固定关键词，按列表顺序检索。 |
| `dynamic` | 云端模型读取研究目标、记忆和本轮材料，自行提出下一批查询和停止建议。 |
| `method` | 云端模型提出问题和候选查询，程序执行优先级排序、反证与跨领域额度分配及停止规则。 |

三组共用既有方法组记忆的快照、只读论文库、来源、模型和研判模板，每组使用相同的预算上限。固定组同样使用云端模型做研究假设研判，模型不参与其检索决策。各策略实际用量可以不同。相同查询在一次对照内共享结果，比较报告保留三组轨迹，运行结果不会加入任何策略的记忆。新项目可用来做无历史反馈的对照。

对照表记录编译通过数、有效检索数、零命中恢复、反证及迁移引文、验证方案与模型用量。反证需要可核对的不利或无效结果、比较条件与明确的竞争关系。迁移需要可核对的原学科、机制映射和适用假定。出处检查通过后仍需核查实质推论。近期记忆范围为同一策略最近 12 次调查。评估方法论价值时，可在多个目标下做匿名评分。受控测试用于检查程序行为。

| 默认单组上限 | 参数 |
| --- | --- |
| 3 轮调查，6 次检索操作，每次最多返回 5 条。首次、重试、降级、缓存均计一次 | `--rounds`、`--queries`、`--hits` |
| 5 次云端请求，包含重试 | `--api-calls` |
| 12,400 个累计预留输出 token | `--api-output-tokens` |

每次模型请求之前扣除额度，规划时保留一次研判请求和所需输出额度。暂时错误、超时和不完整 JSON 最多重试一次，前提是额度和等待上限允许。程序记录服务商返回的用量，以及请求数和预留量。金额取决于服务商的输入、输出及其他计费，需另外在服务商账户上控制。三组对照的默认总上限为 15 次模型请求，累计预留 37,200 输出 token。公开文献请求另走采集器的间隔、超时及重试策略。

## GitHub Actions

在仓库 **Settings → Secrets and variables → Actions** 配置以下值。

- Secret `RESEARCH_LLM_API_KEY`。
- Variable 或 Secret `RESEARCH_LLM_BASE_URL`。
- Variable `RESEARCH_LLM_MODEL`，以及按需设置的 `RESEARCH_LLM_TOKEN_FIELD`。

私有仓库可以在 **Actions → Daily CV Paper Watch → Run workflow** 选择 `fixed`、`dynamic`、`method` 或 `compare`。探索报告作为 `research-exploration` artifact 保存 14 天。`collect` 继续用于每日论文采集。公开仓库可以本地运行对照，或配置加密状态的长期运行工作流。[正式运行手册](research-program.md)

私有仓库勾选 `persist_memory` 后，成功的单策略运行会把 `research-memory.sqlite3` 提交到选定分支，后续运行可读取。可在本地检出该分支，使用 `python -m scripts.research_explore --memory-db research-memory.sqlite3 review ...` 或 `experiment ...` 录入结果，再提交数据库到同一分支。

## 测试

```powershell
python -m unittest discover -s tests -v
```

探索测试通过预设模型响应运行真实 CLI、预算扣减、SQLite、证据检查与报告代码。测试无需 API Key。实际云端服务的模型质量和收费按所选服务验证。
