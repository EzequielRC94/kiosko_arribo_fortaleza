@echo off
title Auto-Empaquetador Renombrador de Remisiones (Oficial - Sin Consola)
pushd "%~dp0.."
echo ===================================================
echo   Compilando GUI Renombrador de Remisiones (Oficial)
echo   Modo: --onedir (carpeta) + --noconsole
echo ===================================================
echo.
echo Limpiando compilaciones anteriores...
if exist build rmdir /s /q build
if exist dist\gui_renombrador_remisiones rmdir /s /q dist\gui_renombrador_remisiones
if exist dist\gui_renombrador_remisiones.exe del /q dist\gui_renombrador_remisiones.exe
if exist __pycache__ rmdir /s /q __pycache__
if exist gui_renombrador_remisiones.spec del /q gui_renombrador_remisiones.spec
if exist .spec\gui_renombrador_remisiones.spec del /q .spec\gui_renombrador_remisiones.spec
if not exist .spec mkdir .spec

echo.
echo Verificando entorno Python y empaquetando con PyInstaller...
if exist venv\Scripts\pyinstaller.exe (
    call venv\Scripts\activate.bat
    pyinstaller --specpath ./.spec --noconsole --onedir --noconfirm --add-data "../images;images" --collect-all rapidocr_onnxruntime --collect-all onnxruntime --collect-all pymupdf --icon="../images/logo_short_ico.ico" gui_renombrador_remisiones.py
) else (
    echo [INFO] Usando PyInstaller del entorno global de Python...
    pyinstaller --specpath ./.spec --noconsole --onedir --noconfirm --add-data "../images;images" --collect-all rapidocr_onnxruntime --collect-all onnxruntime --collect-all pymupdf --icon="../images/logo_short_ico.ico" gui_renombrador_remisiones.py
)

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] La compilacion fallo con codigo %errorlevel%.
    pause
    popd
    exit /b %errorlevel%
)

echo.
echo Verificando generacion de dist\gui_renombrador_remisiones\gui_renombrador_remisiones.exe...
timeout /t 2 /nobreak >nul
if not exist "dist\gui_renombrador_remisiones\gui_renombrador_remisiones.exe" (
    echo [ALERTA] PyInstaller termino, pero NO existe dist\gui_renombrador_remisiones\gui_renombrador_remisiones.exe!
    echo          Verifica si el antivirus lo puso en cuarentena.
    pause
    popd
    exit /b 1
)

echo.
echo ===================================================
echo   Proceso terminado con exito!
echo   Carpeta generada: dist\gui_renombrador_remisiones\
echo   Archivo .spec alojado en: .spec\gui_renombrador_remisiones.spec
echo ===================================================
popd
pause
