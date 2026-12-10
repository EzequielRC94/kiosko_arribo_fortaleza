---
trigger: always_on
description: Reglas obligatorias de compilación con PyInstaller, carpeta .spec/ y limpieza de la raíz del workspace para ZQL SafeFlow.
---

# Compilación Limpia y Orden del Workspace — ZQL SafeFlow

Toda compilación con `pyinstaller` y creación o mantenimiento de scripts de empaquetado (`.bat`) debe cumplir estrictamente con estas directrices para mantener ordenada la raíz del proyecto.

## 1. Carpeta Dedicada para Archivos `.spec`

* **Nunca** generar ni dejar archivos `.spec` sueltos en la raíz del proyecto.
* Todos los archivos `.spec` vigentes deben alojarse exclusivamente dentro de la carpeta `.spec/` en la raíz del workspace.
* Al renombrar o retirar un módulo `.py`, eliminar su archivo `.spec` obsoleto correspondiente.

## 2. Uso Obligatorio de `--specpath`

* Todo comando o archivo `.bat` que ejecute `pyinstaller` a partir de un script `.py` debe incluir explícitamente la bandera:
  ```bat
  --specpath ./.spec
  ```
* Asegurar que la carpeta `.spec` exista antes de compilar (por ejemplo, `if not exist ".spec" mkdir ".spec"`).
* **Rutas relativas en `--add-data` y `--icon`:** Al usar `--specpath ./.spec`, PyInstaller resuelve las rutas relativas de recursos (`--add-data`, `--icon`) desde la carpeta `.spec/`, no desde la raíz. Por ello, los recursos ubicados en la raíz deben referenciarse con `../` (por ejemplo, `--add-data "../images;images"` y `--icon="../images/logo_short_ico.ico"`).
* Si un script `.bat` invoca directamente un archivo `.spec`, debe referenciarlo dentro de la carpeta dedicada (por ejemplo, `pyinstaller .spec\<nombre>.spec`).

## 3. Carpeta Dedicada para Scripts `.bat` (`zql_bats/`)

* Todos los scripts `.bat` del proyecto (`x_bat_*.bat`) deben alojarse dentro de la carpeta `zql_bats/` en la raíz del workspace.
* Todo script `.bat` de compilación ubicado en `zql_bats/` debe iniciar posicionándose automáticamente en la raíz del proyecto (un nivel atrás respecto a su propia ubicación) mediante `pushd "%~dp0.."` y restaurar el directorio con `popd` al finalizar, de modo que funcione sin importar desde qué carpeta se ejecute.

## 4. Limpieza de la Raíz del Workspace

* La raíz del proyecto debe contener únicamente los módulos activos principales (`gui_*.py`, `manager_*.py`, `catalogo.py` / `catalogos.py`) y carpetas de estructura (`.agent/`, `.spec/`, `zql_bats/`, `images/`, etc.).
* Evitar acumular residuos de compilación, scripts `.bat` sueltos, archivos `.spec` o temporales en la raíz.
