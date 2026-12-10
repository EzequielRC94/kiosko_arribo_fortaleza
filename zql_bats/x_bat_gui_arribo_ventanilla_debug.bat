@echo off
title Auto-Empaquetador Ventanilla Arribos (Debug - Con Consola)
pushd "%~dp0.."
echo ===================================================
echo   Compilando GUI Arribo Ventanilla (Debug)
echo   Modo: --onedir (carpeta) + --console
echo ===================================================
echo.
echo Limpiando compilaciones anteriores...
if exist build rmdir /s /q build
if exist dist\gui_arribo_ventanilla rmdir /s /q dist\gui_arribo_ventanilla
if exist dist\gui_arribo_ventanilla.exe del /q dist\gui_arribo_ventanilla.exe
if exist __pycache__ rmdir /s /q __pycache__
if exist gui_arribo_ventanilla.spec del /q gui_arribo_ventanilla.spec
if exist .spec\gui_arribo_ventanilla.spec del /q .spec\gui_arribo_ventanilla.spec
if not exist .spec mkdir .spec

echo.
echo Verificando entorno Python y empaquetando con PyInstaller...
if exist venv\Scripts\pyinstaller.exe (
    call venv\Scripts\activate.bat
    pyinstaller --specpath ./.spec --console --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --icon="../images/logo_short_ico.ico" gui_arribo_ventanilla.py
) else (
    echo [INFO] Usando PyInstaller del entorno global de Python...
    pyinstaller --specpath ./.spec --console --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --icon="../images/logo_short_ico.ico" gui_arribo_ventanilla.py
)

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] La compilacion fallo con codigo %errorlevel%.
    pause
    popd
    exit /b %errorlevel%
)

echo.
echo Verificando generacion de dist\gui_arribo_ventanilla\gui_arribo_ventanilla.exe...
timeout /t 2 /nobreak >nul
if not exist "dist\gui_arribo_ventanilla\gui_arribo_ventanilla.exe" (
    echo [ALERTA] PyInstaller termino, pero NO existe dist\gui_arribo_ventanilla\gui_arribo_ventanilla.exe!
    echo          Verifica si el antivirus lo puso en cuarentena.
    pause
    popd
    exit /b 1
)

echo.
echo ===================================================
echo   Proceso terminado con exito!
echo   Carpeta generada: dist\gui_arribo_ventanilla\
echo   Modo: DEBUG ^(con consola / pantalla negra^)
echo.
echo   Siguiente paso:
echo   Copia la carpeta "dist\gui_arribo_ventanilla" completa a:
echo   ...\kiosko logistica cem - Documentos\app\
echo ===================================================
popd
pause
