@echo off
chcp 65001 >nul
REM ============================================================
REM  KoPatch.exe 만들기 - 이 파일을 더블클릭하세요.
REM  파이썬이 없으면 winget 으로 자동 설치합니다. (처음 1회만)
REM ============================================================
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [1/3] 파이썬이 없어 설치합니다...
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"
)

echo [2/3] 빌드 도구 준비...
python -m pip install --upgrade --quiet pyinstaller || goto :fail

echo [3/3] KoPatch.exe 빌드 중... (1~2분)
python -m PyInstaller --noconfirm --onefile --windowed --name KoPatch ^
  --add-data "kopatch\engines\renpy_hook.rpy;kopatch\engines" ^
  --add-data "kopatch\engines\electron_hook.js;kopatch\engines" run_kopatch.py || goto :fail
dist\KoPatch.exe selfcheck || goto :fail

echo.
echo 완료! dist\KoPatch.exe 를 원하는 곳에 복사해서 쓰면 됩니다.
explorer dist
pause
exit /b 0

:fail
echo.
echo 빌드에 실패했습니다. 위 오류 메시지를 확인하세요.
pause
exit /b 1
