# Day · 科研内阁

用一句话告诉首辅你在研究什么。Day 会按方向收集、筛选和整理公开论文，每周一汇总值得读的文章。你可以从周报回到原文，也可以随时打开藏书阁，查阅以前收藏的论文。

**[下载 Windows 便携版（ZIP，约 65 MiB）](https://github.com/z196013/day/releases/download/desktop-v2.2.0-rc.1/Day-2.2-RC1-Windows-x64.zip)**　·　[版本说明](https://github.com/z196013/day/releases/tag/desktop-v2.2.0-rc.1)　·　[使用手册](https://github.com/z196013/day/blob/desktop-v2.2.0-rc.1/docs/desktop/guide.md)　·　[查看桌面源码](https://github.com/z196013/day/tree/desktop-v2.2.0-rc.1)

**Day 2.2 书房版 · Windows 10/11 x64 · 预览版**　完整解压后双击 `科研内阁.exe`。无需安装 Python，本地阅读无需 API Key。

![科研内阁庭院。正殿下达旨意，左侧是藏书阁和阅卷亭，右侧是首辅值房和周报。](docs/preview/day-2.2/court.png)

## 第一次使用

1. **建阁或接续**　将 [`Day-2.2-RC1-Windows-x64.zip`](https://github.com/z196013/day/releases/download/desktop-v2.2.0-rc.1/Day-2.2-RC1-Windows-x64.zip) 解压到独立文件夹，保留 `CabinetWorker.exe` 和 `_internal`。首次进入时点「初入内阁 → 建阁并使用公开论文库」。如果已使用旧版，请先备份档案，选择「接续已有档案」。
2. **下达旨意**　在正殿输入一个方向，例如「关注水下图像增强，尤其是无监督学习方法」。选择「本地解读」，检查首辅拟定的范围，确认后开始筛选。每个方向都能单独修改、暂停或恢复。
3. **开启自动采集**　在「首辅值房」启用。Windows 会在登录时及每天本机时间 09:00、15:30、20:30 检查任务。关闭窗口后仍可运行，电脑需开机且当前账户已登录。
4. **查阅周报**　周一打开「首辅周报」查看上周各方向的新收论文、推荐理由和采集缺口。平时也可预览本周进度，或在藏书阁按日期回看。

> **检索范围由你控制。** 默认只筛选本机目录。要跟踪公开新论文，请在确认策略时勾选「同时检索公开文献源」，检索词和年份会发送给 arXiv 和 Crossref。日常采集不调用付费模型，不自动启动实验。选择云端解读时，需要逐次确认向服务商发送该条旨意。

## 走进庭院

| 藏书阁 | 印鉴册 |
| --- | --- |
| [![藏书阁中的检索、收藏与论文预览](docs/preview/day-2.2/library.png)](docs/preview/day-2.2/library.png) | [![随阅卷与收藏进度点亮的六件藏品](docs/preview/day-2.2/seals.png)](docs/preview/day-2.2/seals.png) |
| 按 `Ctrl+F` 搜索题名、作者或摘要。单击预览，双击阅卷。选择「全部馆藏」可找回历史论文。 | 下旨、收藏和阅读会点亮六件藏品。只有手动标为已读才计入阅读进度，随时可以撤销。 |

**阅卷亭**会优先展示未读的方向收录和高评级论文。按左右方向键翻篇，点「原文」查看来源。想换个方式读论文，可以在「辨文」里根据摘要猜题名，答题结果不会改变论文评级。

截图使用随包的公开文献快照。实际馆藏取决于你接续的论文库。私人旨意、收藏、阅读标记和周报保存在本机。备份与升级步骤见[桌面使用手册](https://github.com/z196013/day/blob/desktop-v2.2.0-rc.1/docs/desktop/guide.md)，下载后可用 [SHA-256 文件](https://github.com/z196013/day/releases/download/desktop-v2.2.0-rc.1/Day-2.2-RC1-Windows-x64.zip.sha256) 校验 ZIP。

## 命令行与主动科研

当前仓库保留 [V1.0.0 稳定基线](https://github.com/z196013/day/releases/tag/v1.0.0) 的命令行工具和科研流程。Windows 桌面预览版可从上方单独下载。

- **每日论文采集器**面向水下图像增强研究，从 arXiv `cs.CV`、CVF Open Access 和 OpenReview 采集文献，写入 SQLite，生成[中文日报与 JSON 数据](reports/)。
- **主动科研探索**使用独立账本，支持主动调查、证据审议、可证伪假设、受控实践和认识更新。启动前请阅读[研究程序手册](docs/research-program.md)和[基本制度](GOVERNANCE.md)。另见[接续手册](docs/research-handoff.md)和[发布记录](CHANGELOG.md)。

### 采集与筛选

- **请求恢复**：对限流、超时和临时服务错误进行指数退避重试；支持 `Retry-After` 秒数与 HTTP 日期。不会重试 404 等永久错误，也不会在服务要求长时间等待时提前重试。
- **arXiv 降级**：API 不可用时尝试官方每日 cs.CV Atom 源，并在日报中明确标记。备用源仅覆盖当前公告批次，不能补齐搜索历史；两者都失败时记录来源失败。
- **CVF 增量采集**：成功解析的详情默认缓存 7 天；所有已发现会场的水下相关标题优先处理。缓存命中不占详情请求预算；失败请求也计入预算，连续失败 3 次后停止本次详情抓取。
- **OpenReview v2 + v1**：优先查询 v2，v2 搜索全部失败时回退 v1，兼容两种内容格式，过滤回复和已删除条目。请求统一使用可配置的超时、限速和重试，无需账号或 SDK。
- **任务优先筛选**：先判断增强、复原、颜色、低照度或成像物理任务，再考虑 Diffusion、Mamba、Transformer、会议与代码加分。仅有架构词、会议名、低照度场景或代码链接的论文不入选。
- **可解释推荐**：报告展示加分项；缺少摘要时限制推荐等级。OpenReview 中仅“投稿至某会议”不获接收状态加分。推荐是规则筛选结果，方法线索与论文创新需要阅读全文核对。
- **稳定去重**：优先匹配来源标识，arXiv 版本号不再产生新论文；兼容原库带版本的标识。合并多来源元数据后重新评分，旧分数允许降低，更新时间取较新值。
- **运行健康状态**：日报列出各来源的正常、降级或失败状态，原始/通过筛选条数和耗时。所有来源失败时退出码为 `1`，保留已有日报，并留下诊断文件。
- **每日新增模式**：定时任务仅展示今日新增；同日再次运行仍保留当天此前采集的新增论文。历史论文继续保存在数据库中。

## 运行

需要 Python **3.11 或更新版本**。Linux/macOS 使用标准库即可；Windows 的时区数据由 `requirements.txt` 安装。

```bash
python -m pip install -r requirements.txt
python scripts/collect_cv_papers.py --new-only
```

完整示例：

```bash
python scripts/collect_cv_papers.py \
  --db papers.db \
  --reports-dir reports \
  --sources arxiv,cvf,openreview \
  --max-per-source 80 \
  --openreview-limit-per-term 8 \
  --max-cvf-venues 8 \
  --max-cvf-detail-pages 90 \
  --http-timeout 30 \
  --http-retries 2 \
  --min-score 12 \
  --timezone Asia/Hong_Kong \
  --new-only
```

Windows PowerShell 请把上述命令写成一行，或使用 PowerShell 的续行语法。

### 常用选项

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--sources` | `arxiv,cvf,openreview` | 逗号分隔的来源，名称错误会直接报错 |
| `--max-per-source` | `80` | arXiv 最大返回量；备用源先筛选再截断 |
| `--openreview-limit-per-term` | `8` | 每个关键词的最大条数 |
| `--max-cvf-venues` | `8` | 最多发现的 CVF 会场入口 |
| `--max-cvf-detail-pages` | `90` | CVF 详情请求次数预算，缓存命中不占用 |
| `--http-timeout` | `30` | 每次 HTTP 尝试的超时秒数 |
| `--http-retries` | `2` | 初次尝试之后的重试次数，最大 `5` |
| `--arxiv-delay` | `3.2` | arXiv 每次请求间隔；实际至少为 3.2 秒 |
| `--request-delay` | `0.8` | OpenReview 同一主机请求间隔秒数 |
| `--cache-dir` | `.cache/paper-watch` | CVF 缓存与最近一次诊断的目录 |
| `--cvf-cache-hours` | `168` | CVF 缓存有效小时数；`0` 强制重新请求 |
| `--min-score` | `12` | 最低收录分数；无任务证据的论文始终排除 |
| `--new-only` | 关闭 | 仅展示报告日期当天首次入库的论文；定时任务开启 |
| `--report-date` | 当前本地日期 | 日报日期，格式 `YYYY-MM-DD` |

不传 `--new-only` 可查看本次匹配到的全部论文。新/旧以首次入库时间区分，不等同于论文发表日期。`--report-date` 只改变报告日期，不进行历史补抓。

可设置 `PAPER_BOT_USER_AGENT` 提供项目地址和联系方式。`OPENREVIEW_API_BASEURL` 可将 OpenReview 查询限制到一个自定义 API 地址；不设置时使用官方 v2，并在搜索全部失败时回退 v1。

## 输出

```text
papers.db                           去重后的论文、来源、运行记录
reports/YYYY-MM-DD.md                中文日报
reports/YYYY-MM-DD.json              同一日报的结构化数据和来源状态
.cache/paper-watch/cvf-details.json  CVF 详情缓存（不提交 Git）
.cache/paper-watch/last-run.json     最近运行的来源诊断（包括全失败）
```

日报包含作者、来源、论文/PDF/代码链接、日期、关键词、评分依据、摘要、方法线索、与水下增强的关系及 `S/A/B/C` 推荐等级。JSON 包含相同的论文数据，适合后续分析或接入阅读工具。

来源返回成功但没有匹配结果属于正常运行；全部来源不可用属于失败。部分来源不可用时仍生成日报，附上警告。无新增论文不等同于采集失败。

### 去重与已有数据

直接沿用原有 `papers.db`，无需重建数据库。匹配顺序为来源标识、标准化 DOI、标准化标题，最后使用同第一作者姓氏下标题 Jaccard 相似度 `>= 0.90` 的回退匹配。

合并时优先保留 CVF，其次 OpenReview，再次 arXiv 的主来源信息，同时补充其他来源的摘要或代码。首次升级运行会用新规则重算旧库的推荐，保留论文标识、元数据和首次/最近发现时间；不相关条目保留在库中，但分数降为 0。再次采集时使用合并后的元数据评分。升级不会删除历史条目，也不会改写以前的日报。

## GitHub Actions

[每日采集工作流](.github/workflows/collect-cv-papers.yml) 每天 **07:30（Asia/Hong_Kong）** 运行，也可在 Actions 页面手动启动。

工作流先运行离线回归测试，再恢复 CVF 缓存并采集，成功后将数据库与日报提交回运行分支。来源状态显示在 Actions 摘要中；诊断文件作为 artifact 保存 14 天。全部来源失败会让任务失败，并跳过数据库和日报提交。

[测试工作流](.github/workflows/tests.yml) 在代码变更和 PR 时运行，覆盖 Linux 的 Python 3.11/3.13 与 Windows 的 Python 3.11。测试不调用真实外部接口。

```bash
python -m unittest discover -s tests -v
```

## 上游接口

- [arXiv API 手册](https://info.arxiv.org/help/api/user-manual.html)
- [arXiv 官方每日 RSS / Atom 源](https://info.arxiv.org/help/rss.html)
- [CVF Open Access](https://openaccess.thecvf.com/menu)
- [OpenReview API v1 / v2](https://docs.openreview.net/getting-started/using-the-api/installing-and-instantiating-the-python-client)
- [OpenReview 官方搜索接口实现](https://github.com/openreview/openreview-py/blob/master/openreview/api/client.py)

## 主动科研探索

正式运行模式支持跨周期自主调查、PDF 原文核查、预注册的受控 CPU 实验、观测反馈与状态恢复。可从[使用手册](docs/research-program.md)启动本地周期或配置加密的 GitHub Actions 调度，并打开离线研究界面。[系统架构](docs/research-architecture.md)说明规则、数据库和恢复边界。[项目接续文档](docs/research-handoff.md)列出迁移和部署验收步骤。

研究模式复用现有论文库、arXiv 采集、评级和 Actions，使用独立 SQLite 记录检索决策、假设和实验反馈。支持固定关键词、普通 LLM 动态检索和方法论驱动检索三种策略。

从[主动科研探索使用指南](docs/research-exploration.md)配置云端 API、运行三组对照和登记实验结果。
