@echo off
REM 윈도우에서 KoPatch.exe 만들기 (Python 3.10+ 필요)
python -m pip install --upgrade pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name KoPatch ^
  --add-data "kopatch\engines\renpy_hook.rpy;kopatch\engines" run_kopatch.py
echo.
echo 완료: dist\KoPatch.exe
pause
