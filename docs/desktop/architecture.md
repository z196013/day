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

### 视觉资产

首页图片为离线原创素材。生成使用 ImageGen，以右侧工笔亭阁和左侧宣纸留白作为约束，原始描述如下。

> Original restrained Chinese architectural ink handscroll illustration for the right half of a professional research administration desktop dashboard. Wide panoramic horizontal 3:2 image, antique warm ivory xuan paper #f4efdf, luminous blank negative space and mist on the LEFT half; on the right a meticulously drawn traditional Chinese scholar's pavilion with deep tiled eaves, nested timber colonnades, cypress and jagged garden rocks, quiet distant mountains fading to parchment, tiny dry brush accents, dark warm charcoal ink with subtle ochre wash, Song dynasty inspired ink line engraving, atmospheric subtle ink-wash yet excellent delicate eave detail, no text no labels no stamps no border no people no modern objects. Keep all dark forms to the right half, paper reaches all edges.

图标为项目绘制的屋顶与柱廊印章。资源与依赖权利说明见 [随包声明](notices.md)。
