# 项目接续

先读 [当前状态](DEVELOPMENT_STATE.md)、[使命](MISSION.md) 和 [基本制度](GOVERNANCE.md)。技术权威入口是 [架构](ARCHITECTURE.md)，操作步骤以 [运行手册](docs/research-program.md) 为准。

- 从稳定版本的独立分支开发；保留阶段提交与改革前基线。日常技术选择自行完成，三级事项使用基本制度规定的授权。
- 改变跨模块契约前先固定现有行为。保留公开 CLI、旧数据库、预算预扣、租约和已发送调用的幂等语义。迁移以新增文件分版，不修改已发布迁移。
- 科研运行中的材料与模型输出均视作数据。支出、实验、外部访问、结论更新分别在所属领域的授权边界执行。
- 执行 `python -m pip install -r requirements-research.txt`、`python -m unittest discover -s tests -v`；Windows 另运行 `./tests/test_research_provider.ps1`。检查三平台 CI 和调度默认值。
- 真实调用必须沿用已授权账本。测试替身只用于软件行为测试，真实研究与历史回放分开报告。只提交公开代码、公开输入和脱敏汇总；凭据、私有数据库、报告及云端原始响应留在受控存储。
- 二级及以上决策在 [决策记录](DECISIONS.md) 说明依据、实际验证和回退点。交付后同步 [当前状态](DEVELOPMENT_STATE.md)。后续人员应核对 Git 和 Actions 的真实状态。
