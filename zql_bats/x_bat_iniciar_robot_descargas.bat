@echo off
title Lanzador Universal Robot SAP y Parquets

:: 1. Obtenemos la carpeta donde vive este archivo .bat (dentro de gui_robot_descargas)
set "ORIGEN=%~dp0"
if "%ORIGEN:~-1%"=="\" set "ORIGEN=%ORIGEN:~0,-1%"

:: Respaldo por si el .bat se ejecuta un nivel arriba (carpeta "app")
if not exist "%ORIGEN%\gui_robot_descargas.exe" (
    if exist "%ORIGEN%\gui_robot_descargas\gui_robot_descargas.exe" (
        set "ORIGEN=%ORIGEN%\gui_robot_descargas"
    )
)

set "DESTINO=C:\kiosko_local\gui_robot_descargas"

echo ===================================================
echo   Iniciando y actualizando Robot SAP y Parquets
echo ===================================================
echo Origen nube:  %ORIGEN%
echo Destino PC:   %DESTINO%
echo.

:: 2. Validar que gui_robot_descargas.exe exista en la carpeta origen
if not exist "%ORIGEN%\gui_robot_descargas.exe" (
    echo [ERROR] No se encontro la aplicacion en:
    echo         %ORIGEN%\gui_robot_descargas.exe
    echo Verifica que este .bat viva dentro de la carpeta "gui_robot_descargas" junto al .exe.
    pause
    exit /b 1
)

:: 3. Cerrar cualquier instancia previa abierta
taskkill /F /IM gui_robot_descargas.exe >nul 2>&1

:: 4. Sincronizar hacia local (solo si origen y destino son distintos)
if /I not "%ORIGEN%"=="%DESTINO%" (
    if not exist "%DESTINO%" mkdir "%DESTINO%"

    echo Sincronizando ultima version a local...
    robocopy "%ORIGEN%" "%DESTINO%" /MIR /XF "%~nx0" /R:2 /W:2 /NFL /NDL /NJH /NJS /NC /NS

    if %errorlevel% GEQ 8 (
        echo.
        echo [ADVERTENCIA] Hubo un problema al sincronizar desde la nube ^(codigo %errorlevel%^).
        if exist "%DESTINO%\gui_robot_descargas.exe" (
            echo Se intentara iniciar la copia local existente...
        ) else (
            echo No existe una copia local disponible para iniciar.
            pause
            exit /b 1
        )
    ) else (
        echo Sincronizacion completada correctamente.
    )
)

:: 5. Ejecutar desde la carpeta local con --auto para iniciar la rutina de 5 min automaticamente
echo Iniciando ejecucion local en modo automatico...
start "" /D "%DESTINO%" "%DESTINO%\gui_robot_descargas.exe" --auto
