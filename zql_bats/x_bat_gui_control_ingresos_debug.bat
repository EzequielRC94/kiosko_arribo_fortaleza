@echo off
title Auto-Empaquetador Control de Ingresos (Con Consola / Debug)
pushd "%~dp0.."
echo ===================================================
echo   Compilando GUI Control de Ingresos (Debug)
echo   Modo: --onedir (carpeta) + --console
echo ===================================================
echo.
echo Limpiando compilaciones anteriores...
if exist build rmdir /s /q build
if exist dist\gui_control_ingresos rmdir /s /q dist\gui_control_ingresos
if exist dist\gui_control_ingresos.exe del /q dist\gui_control_ingresos.exe
if exist __pycache__ rmdir /s /q __pycache__
if exist gui_control_ingresos.spec del /q gui_control_ingresos.spec
if exist .spec\gui_control_ingresos.spec del /q .spec\gui_control_ingresos.spec
if not exist .spec mkdir .spec

echo.
echo Verificando entorno Python y empaquetando con PyInstaller...
if exist venv\Scripts\pyinstaller.exe (
    call venv\Scripts\activate.bat
    pyinstaller --specpath ./.spec --console --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --collect-all fastparquet --collect-all cramjam --icon="../images/logo_short_ico.ico" gui_control_ingresos.py
) else (
    echo [INFO] Usando PyInstaller del entorno global de Python...
    pyinstaller --specpath ./.spec --console --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --collect-all fastparquet --collect-all cramjam --icon="../images/logo_short_ico.ico" gui_control_ingresos.py
)

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] La compilacion fallo con codigo %errorlevel%.
    pause
    popd
    exit /b %errorlevel%
)

echo.
echo Verificando generacion de dist\gui_control_ingresos\gui_control_ingresos.exe...
timeout /t 2 /nobreak >nul
if not exist "dist\gui_control_ingresos\gui_control_ingresos.exe" (
    echo [ALERTA] PyInstaller termino, pero NO existe dist\gui_control_ingresos\gui_control_ingresos.exe!
    echo          Verifica si el antivirus lo puso en cuarentena.
    pause
    popd
    exit /b 1
)

echo.
echo ===================================================
echo   Proceso terminado con exito!
echo   Carpeta generada: dist\gui_control_ingresos\
echo   Modo: DEBUG ^(con consola / pantalla negra^)
echo.
echo   Siguiente paso:
echo   Copia la carpeta "dist\gui_control_ingresos" completa a:
echo   ...\kiosko logistica cem - Documentos\app\
echo ===================================================
popd
pause
