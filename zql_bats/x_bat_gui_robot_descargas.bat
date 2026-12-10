@echo off
title Auto-Empaquetador Robot SAP y Parquets (Oficial - Sin Consola)
pushd "%~dp0.."
echo ===================================================
echo   Compilando GUI Robot SAP y Parquets (Oficial)
echo   Modo: --onedir (carpeta) + --noconsole
echo ===================================================
echo.
echo Limpiando compilaciones anteriores...
if exist build rmdir /s /q build
if exist dist\gui_robot_descargas rmdir /s /q dist\gui_robot_descargas
if exist dist\gui_robot_descargas.exe del /q dist\gui_robot_descargas.exe
if exist __pycache__ rmdir /s /q __pycache__
if exist gui_robot_descargas.spec del /q gui_robot_descargas.spec
if exist .spec\gui_robot_descargas.spec del /q .spec\gui_robot_descargas.spec
if not exist .spec mkdir .spec

echo.
echo Verificando entorno Python y empaquetando con PyInstaller...
if exist venv\Scripts\pyinstaller.exe (
    call venv\Scripts\activate.bat
    pyinstaller --specpath ./.spec --noconsole --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --collect-all fastparquet --collect-all cramjam --icon="../images/logo_short_ico.ico" gui_robot_descargas.py
) else (
    echo [INFO] Usando PyInstaller del entorno global de Python...
    pyinstaller --specpath ./.spec --noconsole --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --collect-all fastparquet --collect-all cramjam --icon="../images/logo_short_ico.ico" gui_robot_descargas.py
)

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] La compilacion fallo con codigo %errorlevel%.
    pause
    popd
    exit /b %errorlevel%
)

echo.
echo Verificando generacion de dist\gui_robot_descargas\gui_robot_descargas.exe...
timeout /t 2 /nobreak >nul
if not exist "dist\gui_robot_descargas\gui_robot_descargas.exe" (
    echo [ALERTA] PyInstaller termino, pero NO existe dist\gui_robot_descargas\gui_robot_descargas.exe!
    echo          Verifica si el antivirus lo puso en cuarentena.
    pause
    popd
    exit /b 1
)

echo.
echo ===================================================
echo   Proceso terminado con exito!
echo   Carpeta generada: dist\gui_robot_descargas\
echo   Modo: OFICIAL ^(sin consola^)
echo.
echo   Siguiente paso:
echo   Copia la carpeta "dist\gui_robot_descargas" completa a:
echo   ...\kiosko logistica cem - Documentos\app\
echo ===================================================
popd
pause
