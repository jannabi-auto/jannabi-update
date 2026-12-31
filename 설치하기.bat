@echo off
chcp 65001 > nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ============================================================================
echo   [잔나비 v1.2.2] 원클릭 자동 설치 프로그램
echo ============================================================================
echo.
echo 설치 폴더: %~dp0
echo.

REM 1. Python 3.10 이상 설치 여부 자동 확인 (3.13+ 우선 탐색)
set "PY_CMD="
set "PY_VER="

for %%P in ("py -3.14" "py -3.13" "py -3.12" "py -3.11" "py -3.10" "py -3" "python") do (
    if not defined PY_CMD (
        %%~P -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if !errorlevel! equ 0 (
            set "PY_CMD=%%~P"
            for /f "delims=" %%V in ('%%~P -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"') do set "PY_VER=%%V"
        )
    )
)

if not defined PY_CMD (
    echo [오류] Python 3.10 이상이 설치되어 있지 않거나 PATH에 등록되지 않았습니다.
    echo.
    echo ----------------------------------------------------------------------------
    echo   [Python 설치 안내]
    echo   1. 아래 공식 홈페이지에서 Windows용 Python 최신 버전^(Python 3.13 이상 권장^)을 다운로드하세요:
    echo      https://www.python.org/downloads/
    echo   2. 설치 창 맨 아래의 [v] Add python.exe to PATH 항목을 반드시 체크한 뒤 설치하세요.
    echo   3. Python 설치 완료 후 이 파일^(설치하기.bat^)을 다시 더블클릭해 주세요.
    echo ----------------------------------------------------------------------------
    echo.
    set /p "OPEN_DL=지금 브라우저에서 Python 다운로드 페이지를 여시겠습니까? (Y/N): "
    if /i "!OPEN_DL!"=="Y" start "" "https://www.python.org/downloads/"
    echo.
    pause
    exit /b 1
)

echo [1/4] Python 확인 완료: !PY_CMD! ^(v!PY_VER!^)
echo.

REM 2. 독립 가상환경(.venv) 자동 생성
if exist "%~dp0.venv\Scripts\python.exe" (
    echo [2/4] 기존 .venv 가상환경을 발견했습니다. 패키지를 최신 상태로 점검합니다...
) else (
    echo [2/4] 현재 폴더에 독립 가상환경^(.venv^)을 생성하는 중입니다...
    !PY_CMD! -m venv "%~dp0.venv"
    if !errorlevel! neq 0 (
        echo [오류] .venv 가상환경 생성에 실패했습니다.
        pause
        exit /b 1
    )
    echo       .venv 가상환경 생성 완료!
)
echo.

REM 3. requirements.txt 패키지 자동 설치
echo [3/4] 필수 패키지^(FastAPI, Uvicorn, Pydantic, 키움 공식 kwcli^)를 설치하는 중입니다...
echo       ^(인터넷 속도에 따라 1~3분 정도 걸릴 수 있습니다. 창을 닫지 마세요.^)
echo.

"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if !errorlevel! neq 0 (
    echo.
    echo [오류] 필수 패키지 설치에 실패했습니다.
    echo        - 인터넷 연결 상태를 확인해 주세요.
    echo        - Python 3.13 이상 설치 후 .venv 폴더를 삭제하고 설치하기.bat을 다시 실행해 주세요.
    echo.
    pause
    exit /b 1
)

if not exist "%~dp0.venv\Scripts\kiwoomcli.exe" (
    echo [안내] kiwoomcli.exe 확인 중 kwcli 재설치를 시도합니다...
    "%~dp0.venv\Scripts\python.exe" -m pip install --force-reinstall kwcli
)
echo.
echo       필수 패키지 설치 완료!
echo.

REM 4. 바탕화면에 '🐵 잔나비' 바로가기 자동 생성
echo [4/4] 바탕화면에 '🐵 잔나비' 바로가기를 생성하는 중입니다...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$desktop = [Environment]::GetFolderPath('Desktop'); $monkey = [char]::ConvertFromUtf32(0x1F435); $lnkPath = Join-Path $desktop ($monkey + ' 잔나비.lnk'); $ws = New-Object -ComObject WScript.Shell; $sc = $ws.CreateShortcut($lnkPath); $sc.TargetPath = '%~dp0잔나비_실행.bat'; $sc.WorkingDirectory = '%~dp0'; $sc.Description = '잔나비 자동매매 웹 컨트롤러 (http://localhost:8001)'; $sc.IconLocation = '%SystemRoot%\System32\shell32.dll,220'; $sc.Save(); Write-Host ('      바로가기 생성 완료: ' + $lnkPath)"
if !errorlevel! neq 0 (
    echo [안내] 바탕화면 바로가기 자동 생성을 건너뛰었습니다. '잔나비_실행.bat'을 직접 실행해 주세요.
)

echo.
echo ============================================================================
echo   설치가 모두 완료되었습니다!
echo ============================================================================
echo   [다음 단계]
echo   1. 최초 1회 키움 REST API 로그인을 완료하세요:
echo      이 폴더에서 PowerShell을 열고 아래 명령을 실행하세요:
echo      .\.venv\Scripts\kiwoomcli.exe auth login --profile 실전계좌
echo   2. 바탕화면의 '🐵 잔나비' 아이콘^(또는 이 폴더의 잔나비_실행.bat^)을 더블클릭하세요.
echo   3. 향후 새 버전이 나오면 웹 화면 상단 [🆕 업데이트] 버튼 한 번으로 자동 업데이트됩니다!
echo ============================================================================
echo.
pause
endlocal
