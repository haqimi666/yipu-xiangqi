from pathlib import Path
from PyInstaller.utils.hooks import collect_delvewheel_libs_directory

root = Path(SPECPATH)
datas, binaries = collect_delvewheel_libs_directory("pyffish")
app = Analysis(
    [str(root / "preview.py")],
    pathex=[str(root / "vendor")],
    binaries=binaries,
    datas=datas,
    hiddenimports=["pyffish._pyffish"],
    excludes=["PIL"],
)
archive = PYZ(app.pure)
release = EXE(
    archive,
    app.scripts,
    app.binaries,
    app.datas,
    [],
    name="Yipu",
    console=False,
    upx=False,
)
