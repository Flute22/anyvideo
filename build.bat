@echo off
echo ============================================================
echo   AnyVideo — Build Desktop App
echo ============================================================
echo.

REM Activate virtual environment if it exists
if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
)

echo [1/2] Installing dependencies...
.venv\Scripts\pip install -r requirements.txt
echo.

echo [2/2] Building AnyVideo.exe with PyInstaller...
.venv\Scripts\pyinstaller ^
    --noconfirm ^
    --onefile ^
    --windowed ^
    --name "AnyVideo" ^
    --icon NONE ^
    --add-data "downloads;downloads" ^
    --add-binary "ffmpeg.exe;." ^
    --add-binary "ffprobe.exe;." ^
    --hidden-import "customtkinter" ^
    --hidden-import "PIL" ^
    --hidden-import "yt_dlp" ^
    --hidden-import "instaloader" ^
    --hidden-import "yt_dlp.compat._legacy" ^
    --hidden-import "yt_dlp.compat._deprecated" ^
    --hidden-import "yt_dlp.utils._legacy" ^
    --hidden-import "yt_dlp.utils._deprecated" ^
    --collect-all "customtkinter" ^
    desktop_app.py

echo.
echo ============================================================
if exist "dist\AnyVideo.exe" (
    echo   BUILD SUCCESSFUL!
    echo   Executable: dist\AnyVideo.exe
) else (
    echo   BUILD FAILED — check the output above for errors.
)
echo ============================================================
pause
