# 桌面交互层与维护

科研内阁沿用 V1.0.0 的方法论、决策策略、科学审议、执行编排及数据库所有权。GUI 和固定入口工作进程共享同一套随包运行时。界面的本地投影通过只读 SQLite 事务读取研究状态。科研写入继续经过 ResearchStore、Runtime、Journal 和实践反馈服务。

|模块|所有权与约束|
|---|---|
|desktop/window.py、pages.py、widgets.py、settings.py|导航、部门工作区、表单与授权交互；耗时工作使用 Qt 线程池或定界子进程|
|desktop/model.py|桌面索引、受保护的提供方、版本快照、审批、乐观并发控制。绑定历史项目时保留原配置精确字节与项目身份|
|desktop/archive.py|查找已知工作区、归档检索与部门投影，仅打开已存在的只读数据库|
|desktop/services.py|统一预检、起停、账本迁移、检查点、外部观测及探测工作进程派发|
|desktop/worker.py、winlimits.py|工作类型固定分派。研究子进程使用正式预扣、运行、回执及审批路径。PDF 与 CPU 子进程限制 Windows 内存和进程数|
|desktop/Cabinet.spec|原生 Windows x64 双 EXE 共享库。明确列出资源，校验 V1 公开文献库 SHA-256，随包保留方法论及迁移文件|
|desktop/probes.py、scripts/research_transport.py|网络、目录和推理使用正式科研的代理、TLS 和限时子进程。一次性推理调用由 Runtime 在原账本中先行扣款|
|desktop/verify_package.py、desktop/verify_tls.py|对已构建目录启动真实窗口，检查部门页面、二进制子进程、恢复、公开输入清单|

### Day 2.0 情报运行边界

- 首辅日常入口为 `科研内阁.exe --daily`，由当前用户任务或客户端定时器派发固定工作进程 `collect-private`。它只能执行本地筛选、限定的公开论文检索和周报归档。正式科研、CPU 实验、付费模型没有日常派发入口。手动周期仍走执行管理院。
- `intel_store.py` 管理本机独立的 intelligence.sqlite3。topics 与 revisions 记录当前旨意和历史，articles 与 aliases 保存论文和身份，shelf 保存每个方向的推荐依据，collections 按方向、版本、日期记录采集状态及来源，weeks 固化周报。唯一约束、短写事务、限时占用和提交前版本复核避免重复收录和过期写入。
- `intel_strategy.py` 编译一次性计划。按近期使用次数和新增量轮换词组，在低收益或失败后换源。跨领域线索必须有两项非包含关系的命中且一项在题名中出现。缺年份不满足指定年份。复核与汇总在本机完成。共享论文重新按每份有效旨意核验。
- `cloud_actions.py` 的解读入口要求操作者逐次确认，在现有共享账本中按确认号预扣；回执只保存状态和消耗。服务商目录经同一工作进程读取。客户端每日任务和 Windows 后台任务以同一份 SQLite 执行记录协调。首次回溯记录的收录日期与论文发表日期分别保留。
- `briefings.py` 按本地周一分界汇总上一周，延迟启动时按周补齐。来源不完整与已查无新增分别呈报。方向内排名和全局去重是两个独立口径，跨方向数字不可直接相加。

### 状态与恢复

桌面索引位于当前账户的 DayResearchCabinet/cabinet.sqlite3。cabinet 保存生效版本，orders 保存授权提案，journal 保存操作回执，versions 保存先前设置。审批通过、版本变更和日志在同一事务中提交。新项目共享已有研究库的月度与累计支出。配置快照目录使用内容哈希，选择或恢复仍有在途会话的配置会受到恢复身份约束。

手动暂停使用持久停止标记。进程在每个外部操作预扣前检查标记和时限。已派发工作先返回，暂停时保留已知回执并交回租约。V1 的租约、恢复次数和不确定支出规则继续生效。界面崩溃时固定工作进程可能先结束在途周期，重开后以持久账本为准。完整账本迁移必须通过旧记录包含性与完整性检查。科研数据库格式继续使用 V1 迁移。

### 维护和构建

在 Windows x64 安装 Python 3.13，以独立虚拟环境执行以下命令。最终用户直接运行便携包。

```powershell
python -m pip install -r requirements-desktop.txt
python -m unittest discover -s tests -v
python -m PyInstaller --noconfirm --workpath .cache/build --distpath .cache/portable desktop/Cabinet.spec
python -m desktop.verify_package ".cache/portable/科研内阁" .cache/screens
```

应从干净且固定的源码版本构建。CI 在一次性构建检出中单独取用 v1.0.0 提交的公开 papers.db，并由打包规范校验 SHA-256。手工构建同样使用独立检出准备这份快照，日常采集库继续保存最新数据。发布目录中新建子版本，完整解压后启动。以 GitHub Windows 构建工作流检查跨机器打包。该工作流无需研究密钥或付费 API；托管科研调度保留 V1 自己的授权开关。

### 庭院与阅读进度

Window 负责在庭院、书房和政务台间切换。Court 与 Landscape 分离操作和绘制，实际任务沿用 intel_ui、intel_schedule。Holdings 合并所接论文目录与方向收录，为同一论文提供一致的阅读标识。ReadingLog 在 intelligence.sqlite3 已有 settings 表中使用 reading:v1: 前缀保存论文标识对应的已读日期和收藏日期。标识优先使用 DOI 或 arXiv 编号，缺失时用规范化完整题名。命中同一馆藏时各方向共享标记。若无持久标识且题名变更，进度可能无法自动关联。

court: 前缀仅用于动效开关、书签及当日辨文题目和首答。未增加后台服务或数据库版本。回退旧版时这些键会被忽略。进度与答题结果不传入检索、评级、推理或周报。客户端使用程序内的画布和原生控件，无需在线加载素材。界面验收入口为 desktop.verify_package。

### 视觉资产

书房版用 desktop/folios.py 绘制房间横卷和印鉴，使用 Qt 原生文字、表单和键盘焦点。scrolls.png 纵向分三幅，relics.png 是三列两行图集。desktop/shelves.py 负责藏书阁预览与周报排版，所选行只保留在界面中。收藏继续使用 ReadingLog。周报正文只渲染经过转义的文字，禁止自动跟随链接。按方向预览取自当周 compose 的分节，归档期次继续读取 weeks 表。未建方向时显示的近期馆藏来自每日目录，和周报统计隔离。

首页图片为离线原创素材。生成使用 ImageGen，以右侧工笔亭阁和左侧宣纸留白作为约束，原始描述如下。

> Original restrained Chinese architectural ink handscroll illustration for the right half of a professional research administration desktop dashboard. Wide panoramic horizontal 3:2 image, antique warm ivory xuan paper #f4efdf, luminous blank negative space and mist on the LEFT half; on the right a meticulously drawn traditional Chinese scholar's pavilion with deep tiled eaves, nested timber colonnades, cypress and jagged garden rocks, quiet distant mountains fading to parchment, tiny dry brush accents, dark warm charcoal ink with subtle ochre wash, Song dynasty inspired ink line engraving, atmospheric subtle ink-wash yet excellent delicate eave detail, no text no labels no stamps no border no people no modern objects. Keep all dark forms to the right half, paper reaches all edges.

图标为项目绘制的屋顶与柱廊印章。资源与依赖权利说明见 [随包声明](notices.md)。
