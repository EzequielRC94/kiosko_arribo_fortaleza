@echo off
title Lanzador Universal Control de Ingresos

:: 1. Obtenemos la carpeta donde vive este archivo .bat (dentro de gui_control_ingresos)
set "ORIGEN=%~dp0"
if "%ORIGEN:~-1%"=="\" set "ORIGEN=%ORIGEN:~0,-1%"

:: Respaldo por si el .bat se ejecuta un nivel arriba (carpeta "app")
if not exist "%ORIGEN%\gui_control_ingresos.exe" (
    if exist "%ORIGEN%\gui_control_ingresos\gui_control_ingresos.exe" (
        set "ORIGEN=%ORIGEN%\gui_control_ingresos"
    )
)

set "DESTINO=C:\kiosko_local\gui_control_ingresos"

echo ===================================================
echo   Iniciando y actualizando GUI Control de Ingresos
echo ===================================================
echo Origen nube:  %ORIGEN%
echo Destino PC:   %DESTINO%
echo.

:: 2. Validar que gui_control_ingresos.exe exista en la carpeta origen
if not exist "%ORIGEN%\gui_control_ingresos.exe" (
    echo [ERROR] No se encontro la aplicacion en:
    echo         %ORIGEN%\gui_control_ingresos.exe
    echo Verifica que este .bat viva dentro de la carpeta "gui_control_ingresos" junto al .exe.
    pause
    exit /b 1
)

:: 3. Cerrar cualquier instancia previa abierta para evitar bloqueo de archivos al actualizar
taskkill /F /IM gui_control_ingresos.exe >nul 2>&1

:: 4. Sincronizar hacia local (solo si origen y destino son distintos)
if /I not "%ORIGEN%"=="%DESTINO%" (
    if not exist "%DESTINO%" mkdir "%DESTINO%"

    echo Sincronizando ultima version a local...
    robocopy "%ORIGEN%" "%DESTINO%" /MIR /XF "%~nx0" /R:2 /W:2 /NFL /NDL /NJH /NJS /NC /NS

    if %errorlevel% GEQ 8 (
        echo.
        echo [ADVERTENCIA] Hubo un problema al sincronizar desde la nube ^(codigo %errorlevel%^).
        if exist "%DESTINO%\gui_control_ingresos.exe" (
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

:: 5. Ejecutar desde la carpeta local estableciendo su directorio de trabajo (/D)
echo Iniciando ejecucion local...
start "" /D "%DESTINO%" "%DESTINO%\gui_control_ingresos.exe"
