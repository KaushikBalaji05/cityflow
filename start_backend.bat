@echo off
setlocal
echo ====================================================
echo Starting CityFlow Backend (FastAPI on Port 8000)...
echo ====================================================
if exist "%~dp0.env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%~dp0.env") do (
        if not "%%A"=="" set "%%A=%%B"
    )
)
cd /d %~dp0backend
set PYTHONPATH=%~dp0backend
set PYTHON_EXE=python
if exist "%~dp0backend\venv\Scripts\python.exe" set "PYTHON_EXE=%~dp0backend\venv\Scripts\python.exe"
"%PYTHON_EXE%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
pause
