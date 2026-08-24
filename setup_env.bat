@echo off
echo.
echo  =============================================
echo   RTX Video Super Resolution - Environment Setup
echo   Author: Leonardo Paolini
echo  =============================================
echo.

cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python not found in PATH.
    echo  Install Python 3.10+ from python.org and add to PATH.
    pause & exit /b 1
)

echo  [1/5] Creating virtual environment ...
if not exist _venv python -m venv _venv

echo  [2/5] Upgrading pip ...
_venv\Scripts\python.exe -m pip install --upgrade pip --quiet

echo  [3/5] Installing PyTorch 2.8.0 with CUDA ...
echo        (v2.9+ has a DLL conflict with Qt apps like Nuke)
echo        This downloads ~2.5GB — be patient.
echo.
_venv\Scripts\pip.exe install torch==2.8.0 --index-url https://download.pytorch.org/whl/cu128 --quiet
if errorlevel 1 (
    echo  [INFO] cu128 not available for 2.8.0, trying cu124...
    _venv\Scripts\pip.exe install torch==2.8.0 --index-url https://download.pytorch.org/whl/cu124 --quiet
    if errorlevel 1 (
        echo  [ERROR] PyTorch install failed.
        echo  Visit https://pytorch.org/get-started/locally/
        pause & exit /b 1
    )
)

echo  [4/5] Installing nvidia-vfx, opencv, numpy ...
REM opencv pinned to 4.x: the 5.x wheels are built without the OpenEXR codec
_venv\Scripts\pip.exe install nvidia-vfx opencv-python-headless==4.12.0.88 numpy --quiet
if errorlevel 1 (
    echo.
    echo  [ERROR] nvidia-vfx install failed.
    echo  You may need to install the MAXINE VFX SDK first:
    echo  https://developer.nvidia.com/maxine-getting-started#vfx-sdk
    pause & exit /b 1
)

echo  [5/5] Verifying ...
echo.
_venv\Scripts\python.exe -c "import torch; print(f'  torch {torch.__version__}  CUDA: {torch.cuda.is_available()}  GPU: {torch.cuda.get_device_name(0) if torch.cuda.is_available() else \"N/A\"}')"
_venv\Scripts\python.exe -c "from nvvfx import VideoSuperRes; print('  nvvfx OK')"
_venv\Scripts\python.exe -c "import cv2; print(f'  opencv {cv2.__version__}')"

echo.
_venv\Scripts\python.exe -c "import torch; exit(0 if torch.cuda.is_available() else 1)"
if errorlevel 1 (
    echo  [WARNING] CUDA is NOT available. RTX VSR requires an RTX GPU.
    echo  Check your NVIDIA drivers (560+) and GPU.
) else (
    echo  [OK] CUDA available. RTX VSR ready to use.
)

echo.
echo  =============================================
echo   Setup complete!
echo   You can now use RTX_Upscaler in Nuke.
echo  =============================================
echo.
pause
