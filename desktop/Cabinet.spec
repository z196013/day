# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from importlib.metadata import distribution
import sys
import hashlib
from PyInstaller.utils.hooks import copy_metadata, collect_data_files

root=Path(SPECPATH).parent
public_digest="cbfbef315581e039a4e1c63f23e3a711501bdf4cbb2c0d1b18d266df861b1e0a"
if hashlib.sha256((root/"papers.db").read_bytes()).hexdigest()!=public_digest:
    raise SystemExit("Build requires the reviewed public v1.0.0 paper catalog")
data=[(str(root/path),dest) for path,dest in [
    ("scripts/*.py","scripts"),("resources","resources"),("desktop/assets","desktop/assets"),
    ("examples/research-program.toml","examples"),("papers.db","."),("ROADMAP.md","."),
    ("DECISIONS.md","."),
    ("docs/desktop/guide.md","docs/desktop"),("docs/desktop/limits.md","docs/desktop"),
    ("docs/desktop/notices.md","docs/desktop"),("desktop/licenses","notices/Qt")]]
data+=copy_metadata("pypdf")+collect_data_files("tzdata")
for name in ("PySide6-Essentials","shiboken6","cryptography","pypdf","tzdata","PyInstaller","cffi","pycparser"):
    dist=distribution(name)
    for file in dist.files or ():
        if any(x.lower().startswith(("license","copying","copyright","notice")) for x in file.parts):
            source=dist.locate_file(file)
            if source.is_file():data.append((str(source),"notices/"+name+"/"+str(file.parent)))
for file in Path(sys.base_prefix).glob("LICENSE*"):
    if file.is_file():data.append((str(file),"notices/CPython"))
for file in distribution("PySide6-Essentials").files or ():
    if "sboms" in file.parts and str(file).endswith(".spdx"):
        data.append((str(distribution("PySide6-Essentials").locate_file(file)),"notices/Qt/sboms"))
a=Analysis([str(root/"desktop_launcher.py")],pathex=[str(root)],binaries=[],datas=data,
    hiddenimports=[],excludes=["tkinter","numpy","matplotlib","IPython","pytest","PIL"])
pyz=PYZ(a.pure)
common=dict(exclude_binaries=True,strip=False,upx=False)
gui=EXE(pyz,a.scripts,[],name="科研内阁",console=False,icon=str(root/"desktop/assets/cabinet.ico"),**common)
worker=EXE(pyz,a.scripts,[],name="CabinetWorker",console=True,**common)
coll=COLLECT(gui,worker,a.binaries,a.datas,strip=False,upx=False,name="科研内阁")
