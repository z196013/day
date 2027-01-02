# 随包依赖与视觉素材

客户端使用可替换的动态 Qt 库。PySide6 Essentials、Shiboken6 与 Qt 采用其适用的 LGPLv3 等许可。许可证随包存放于 _internal/notices。用户可更换兼容共享库、检查并调试这些修改。相应源代码由上游公开发布。构建版本见 requirements-desktop.txt。Python 运行时按 PSF 许可分发，PyInstaller 启动器使用 GPL 及其发布例外。加密和 PDF 解析的原版权及许可照随包文件保留。

- [Qt 6.12.1 源码](https://download.qt.io/archive/qt/6.12/6.12.1/single/)
- [Qt for Python 源码](https://code.qt.io/cgit/pyside/pyside-setup.git/)
- [Qt 开源许可](https://www.qt.io/licensing/open-source-lgpl-obligations)
- [PyInstaller 许可](https://pyinstaller.org/en/stable/license.html)
- [CPython 源码](https://github.com/python/cpython)
- [pypdf](https://github.com/py-pdf/pypdf) · [cryptography](https://github.com/pyca/cryptography)

本项目使用 ImageGen 生成的原创素材存放于 desktop/assets。court.png 是庭院场景，minister.png 是虚构首辅立绘，study.png 是书房，pavilion.png 是值房亭阁插图。scrolls.png 是书卷、印玺和飞鹤三幅横卷，relics.png 是印鉴册的六件藏品。匾额、动效、印章与图标由客户端绘制。字体使用操作系统提供的中文字体，客户端不分发系统字体。公开论文目录来自 V1 的已提交 papers.db。私人研究状态和模型响应不属于客户端资源。
