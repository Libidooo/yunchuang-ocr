@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.14 -m venv .venv
if errorlevel 1 goto fail
if exist .venv\backend.txt goto run
echo Select acceleration: 1 NVIDIA CUDA / 2 Intel XPU / 3 CPU
choice /C 123 /N /M "Select 1, 2 or 3: "
if errorlevel 1 set BACKEND=cu128
if errorlevel 2 set BACKEND=xpu
if errorlevel 3 set BACKEND=cpu
.venv\Scripts\python -m pip install --upgrade --timeout 180 torch==2.10.0+%BACKEND% torchvision==0.25.0+%BACKEND% --index-url https://download.pytorch.org/whl/%BACKEND%
if errorlevel 1 goto fail
.venv\Scripts\python -m pip install --timeout 120 -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
if errorlevel 1 goto fail
echo %BACKEND% > .venv\backend.txt
:run
.venv\Scripts\python -c "import fontTools.subset" 2>nul
if errorlevel 1 .venv\Scripts\python -m pip install --timeout 120 -i https://pypi.tuna.tsinghua.edu.cn/simple "fonttools>=4.60,<5"
if errorlevel 1 goto fail
.venv\Scripts\python launch.py
if not errorlevel 1 exit /b 0
:fail
echo Please install Python 3.14 x64 with Python Launcher and check the network.
pause
