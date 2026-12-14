# Arquitectura y Flujo de Capas — ZQL SafeFlow

Todo desarrollo, refactorización o mantenimiento del proyecto debe respetar estrictamente el flujo unidireccional de capas para evitar duplicidad de código y acoplamiento entre la interfaz y las fuentes de datos.

## Flujo Obligatorio de Capas

### 1. Flujo hacia SAP
`gui (front)` → `manager (backend)` → `manager_descargas.py` → `manager_sap.py`

### 2. Flujo hacia Base de Datos / Parquets
`gui (front)` → `manager (backend)` → `manager_descargas.py` → `parquets.py`

## Responsabilidad por Capa

| Capa | Módulos Ejemplo | Responsabilidad Exclusiva |
| :--- | :--- | :--- |
| **Front-End (GUI)** | `gui_robot_descargas.py`, `gui_control_ingresos.py`, `gui_arribo_ventanilla.py` | Presentación visual, eventos de usuario, temporizadores y renderizado de estados. Nunca llama a SAP ni a Parquets directamente para descargas/consolidaciones. |
| **Back-End (Orquestador)** | `manager_robot.py`, `manager_arribos.py` | Orquestación de rutinas, reglas de negocio del flujo, control de ciclo y comunicación con la GUI mediante contrato `BAPIRET2`. |
| **Gestor de Descargas** | `manager_descargas.py` | Punto único de verdad para validaciones de vigencia/fechas, descarga de archivos desde SAP (`descargar_zsdmx389`, `descargar_zsdmx249`, `descargar_zsdmx267`, `descargar_vt16`, `descargar_fbl4n`) y disparo de consolidación hacia `parquets.py`. |
| **Integración SAP** | `manager_sap.py` | Conexión SAP GUI Scripting, túnel FIFO y ejecución directa de transacciones SAP. |
| **Capa de Datos (Parquets)** | `parquets.py` | Creación, lectura, cruce, deduplicación y guardado de archivos `.parquet` operativos y de catálogos. |

## Reglas de Cumplimiento

* **Cero duplicación de descargas:** Toda lógica de descarga de reportes SAP (`descargar_zsdmx389`, `descargar_zsdmx249`, `descargar_zsdmx267`, `descargar_vt16`, `descargar_fbl4n`) debe residir exclusivamente en `manager_descargas.py`.
* **Contrato uniforme:** Todos los métodos de `manager_descargas.py` y los managers de backend deben devolver el contrato estándar `BAPIRET2` (`type`, `success`, `message`, `data`).
* **Actualización Incremental de Parquets con Memoria (`bi\memoria_txt`):**
  * Toda actualización de Parquets operativos en `parquets.py` (invocada desde `gui_robot_descargas.py`, `gui_control_ingresos.py` o cualquier otro módulo) debe operar **exclusivamente de forma incremental** apoyándose en los archivos de memoria ubicados en `...\kiosko logistica cem - Documentos\bi\memoria_txt\<tx>.txt` (`_cargar_memoria_modificacion` / `_guardar_memoria_modificacion`).
  * Antes de leer archivos origen (`.xls` / `.csv`), se compara su fecha de modificación contra la registrada en `memoria_txt`: solo se procesan archivos nuevos o modificados, se reemplazan sus registros previos en el Parquet maestro mediante `_archivo_origen` y se actualiza el `.txt` de memoria.
  * **Prohibido** recargar todos los archivos históricos si no presentaron cambios en su fecha de modificación.
