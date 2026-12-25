# PyInstaller tarifi: hem EXE_YAP.bat hem GitHub bunu kullanır.
from PyInstaller.utils.hooks import collect_all, collect_submodules

d, b, h = collect_all("dxcam")
a = Analysis(["kaynak/program.py"], pathex=["kaynak"], binaries=b,
             datas=d + [("kaynak/sablon", "sablon"), ("kaynak/arayuz.html", "."), ("kaynak/logo.svg", ".")],
             hiddenimports=h + collect_submodules("comtypes"))
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, [], name="KO-Envanter", console=False, icon="logo.ico", upx=False)