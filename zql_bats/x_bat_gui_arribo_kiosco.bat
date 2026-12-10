@echo off
title Auto-Empaquetador Kiosco Arribos (Oficial - Ligero)
pushd "%~dp0.."
echo ===================================================
echo   Compilando Kiosco de Auto Arribo (Oficial Ligero)
echo   Modo: --onedir (carpeta) + --noconsole
echo ===================================================
echo.
echo Limpiando compilaciones anteriores...
if exist build rmdir /s /q build
if exist dist\gui_arribo_kiosco rmdir /s /q dist\gui_arribo_kiosco
if exist dist\gui_arribo_kiosco.exe del /q dist\gui_arribo_kiosco.exe
if exist __pycache__ rmdir /s /q __pycache__
if exist gui_arribo_kiosco.spec del /q gui_arribo_kiosco.spec
if exist .spec\gui_arribo_kiosco.spec del /q .spec\gui_arribo_kiosco.spec
if not exist .spec mkdir .spec

echo.
echo Verificando entorno Python y empaquetando con PyInstaller...
if exist venv\Scripts\pyinstaller.exe (
    call venv\Scripts\activate.bat
    pyinstaller --specpath ./.spec --noconsole --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --exclude-module fastparquet --exclude-module cramjam --exclude-module fsspec --exclude-module PyQt5.QtQml --exclude-module PyQt5.QtQuick --exclude-module PyQt5.QtWebSockets --exclude-module tkinter --icon="../images/logo_short_ico.ico" gui_arribo_kiosco.py
) else (
    echo [INFO] Usando PyInstaller del entorno global de Python...
    pyinstaller --specpath ./.spec --noconsole --onedir --noconfirm --add-data "../images;images" --hidden-import win32timezone --hidden-import openpyxl --exclude-module fastparquet --exclude-module cramjam --exclude-module fsspec --exclude-module PyQt5.QtQml --exclude-module PyQt5.QtQuick --exclude-module PyQt5.QtWebSockets --exclude-module tkinter --icon="../images/logo_short_ico.ico" gui_arribo_kiosco.py
)

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] La compilacion fallo con codigo %errorlevel%.
    pause
    popd
    exit /b %errorlevel%
)

echo.
echo Verificando generacion de dist\gui_arribo_kiosco\gui_arribo_kiosco.exe...
timeout /t 2 /nobreak >nul
if not exist "dist\gui_arribo_kiosco\gui_arribo_kiosco.exe" (
    echo [ALERTA] PyInstaller termino, pero NO existe dist\gui_arribo_kiosco\gui_arribo_kiosco.exe!
    echo          Verifica si el antivirus lo puso en cuarentena.
    pause
    popd
    exit /b 1
)

echo.
echo ===================================================
echo   Proceso terminado con exito!
echo   Carpeta generada: dist\gui_arribo_kiosco\
echo   Modo: OFICIAL ^(sin consola / version ligera^)
echo.
echo   Siguiente paso:
echo   Copia la carpeta "dist\gui_arribo_kiosco" completa a:
echo   ...\kiosko logistica cem - Documentos\app\
echo ===================================================
popd
pause
