@echo off
setlocal
cd /d "%~dp0"
title KO Farm Takip - exe olusturma
set "PY="
for %%V in (3.12 3.13 3.11) do if not defined PY (
  py -%%V -c "import struct,sys;sys.exit(struct.calcsize('P')!=8)" >nul 2>&1 && set "PY=py -%%V"
)
if not defined PY if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY="%LocalAppData%\Programs\Python\Python312\python.exe""
if not defined PY (
  echo Python bulunamadi. Python 3.12 kuruluyor, bir onay penceresi cikabilir...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY="%LocalAppData%\Programs\Python\Python312\python.exe""
)
if not defined PY (
  echo.
  echo HATA: Python kurulamadi. https://www.python.org/downloads/ adresinden
  echo Python 3.12 64-bit kurup bu dosyayi yeniden calistirin.
  goto son
)
echo [1/3] Calisma ortami hazirlaniyor...
%PY% -m venv ortam || goto hata
echo [2/3] Paketler indiriliyor (internet gerekir, birkac dakika surebilir)...
ortam\Scripts\python -m pip install --disable-pip-version-check -q -r requirements.txt || goto hata
echo [3/3] Exe olusturuluyor...
ortam\Scripts\python -m PyInstaller --noconfirm --clean KO-Envanter.spec || goto hata
copy /y dist\KO-Envanter.exe KO-Envanter.exe >nul || goto hata
echo.
echo TAMAM: KO-Envanter.exe bu klasorde hazir.
goto son
:hata
echo.
echo HATA: Islem tamamlanamadi. Yukaridaki yazinin ekran goruntusunu gonderin.
echo KO-Envanter aciksa kapatip yeniden deneyin.
:son
echo.
pause
