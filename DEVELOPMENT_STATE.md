# 当前状态与接续点

稳定基线为 v1.0.0，改革前对照为 PR #4 的 `b1be61d`。当前庭院版开发分支为 `codex/day2-court`，沿用 `codex/day2-intelligence` 与 `codex/windows-cabinet` 的现有功能。V1.1 科研能力开发暂缓，桌面正式发布需单独批准。桌面入口、接续与回滚见[使用手册](docs/desktop/guide.md)。

- 在继续调查前核实本机真实账本、项目配置和加密备份。部署验收的历史配额已耗尽，示例配置不能充作新的真实额度。
- 新会话先核对版本、数据库迁移和审议事件，再读取项目的私有状态。运行 `plan`、`audit` 和只读评估不会调用模型。
- 持续付费调度未启用。历史研究数据和密钥不随源码分发。跨月稳定性、盲评质量和真实场景外推仍需长期观察。

技术事实、发布验收及回退操作分别见 [架构](ARCHITECTURE.md)、[发布记录](CHANGELOG.md) 与 [接续手册](docs/research-handoff.md)。

桌面 RC2 已完成 Windows 云端连接修复和一次计账推理。实测范围、账本增量及交付校验见[RC2 验收记录](docs/desktop/rc2-validation.md)。

Day 2.0 第一阶段已在本机完成 Windows 便携版、公开检索和计划任务验收。见[验收记录](docs/desktop/day2-validation.md)。云端旨意解读只经过协议及预算回归，等待独立的真实调用授权。

Day 2.0.1 修复藏书阁遗漏原采集目录的问题。默认从当前项目的论文库和私人方向收录记录合并展示，检索旧文献无须创建旨意或迁移数据。周报仍只读取方向收录记录。回退到 cb6aede 无须回滚数据库。

Day 2.1 庭院版在本地分支 `codex/day2-court`，起点为 bfbf4e4。继续维护时先核对[庭院使用说明](docs/desktop/guide.md)、[状态存储](docs/desktop/architecture.md)及[Windows 验收与回退](docs/desktop/court-validation.md)。未发布到远程，未调整定时付费科研、实验授权或额度。

Day 2.2 书房版以 e906a0d 为回退基线。界面与预览改动见[书房使用说明](docs/desktop/guide.md)和[验收记录](docs/desktop/rooms-validation.md)。继续使用同一 Windows 客户端路径和本地档案，无数据库迁移。
