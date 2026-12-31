@echo off
chcp 65001 > nul
setlocal
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo ============================================================================
    echo   [안내] 아직 설치가 완료되지 않았습니다.
    echo   먼저 '설치하기.bat' 파일을 더블클릭하여 설치를 완료해 주세요!
    echo ============================================================================
    echo.
    pause
    exit /b 1
)

echo ============================================================================
echo   [잔나비 v1.2.2] 로컬 웹 컨트롤러를 시작합니다... (http://localhost:8001)
echo   * 이 검은 창을 닫으면 잔나비 서버가 종료됩니다. 사용 중에는 최소화해 두세요.
echo ============================================================================
echo.

start "" /min cmd /c "timeout /t 2 /nobreak >nul & start "" "http://localhost:8001""

"%~dp0.venv\Scripts\python.exe" -m uvicorn fzone_control_app:app --host 127.0.0.1 --port 8001
if %errorlevel% neq 0 (
    echo.
    echo [오류] 서버가 비정상 종료되었습니다.
    echo        이미 다른 창에서 잔나비가 실행 중^(포트 8001 사용 중^)인지 확인해 주세요.
    echo.
    pause
)
endlocal
