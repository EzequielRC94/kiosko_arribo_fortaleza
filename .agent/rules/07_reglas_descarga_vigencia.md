# Reglas de Vigencia y Descarga SAP — ZQL SafeFlow

Toda evaluación de vigencia y decisión de descarga de reportes SAP reside exclusivamente en `manager_descargas.py` mediante dos funciones únicas:

* `evaluar_descarga_diaria` — para reportes diarios (`ZSDMX389`, `ZSDMX249`, `ZSDMX267`) y validaciones diarias de Parquets.
* `evaluar_descarga_mensual` — función única para reportes mensuales (`VT16` y `FBL4N`), parametrizada por `dias_gracia_mes_anterior`.

## Regla Universal de Anulación (`forzar`)

* Todas las reglas de omisión automática aplican por defecto cuando `forzar=False`.
* Si se pasa `forzar=True`, se **ignoran** tanto el intervalo en minutos (`limite_minutos`) como la regla de cierre/gracia posterior y se ejecuta la descarga obligatoriamente.
* **No usar banderas redundantes** como `omitir_si_actualizado_posterior`: el cierre posterior es automático según la transacción y solo se omite con `forzar=True`.

## Matriz de Reglas por Transacción

| Transacción | Tipo | Función de Evaluación | Frecuencia Normal | Regla Automática de Cierre / Omisión (`forzar=False`) |
| :--- | :--- | :--- | :--- | :--- |
| **ZSDMX389** | Diaria (en vivo) | `evaluar_descarga_diaria` | Cada `X` minutos (`limite_minutos`) | **Sin cierre posterior** (`dias_gracia_posterior=None`). Siempre actualiza si pasaron `>= limite_minutos` o no existe el archivo. |
| **ZSDMX249** | Diaria (`YYYYMMDD`) | `evaluar_descarga_diaria` | Cada `X` minutos (`limite_minutos`) | **Cierre al día siguiente** (`dias_gracia_posterior=0`). Omite automáticamente si `fecha_mod > fecha_archivo`. |
| **ZSDMX267** | Diaria (`YYYYMMDD`) | `evaluar_descarga_diaria` | Cada `X` minutos (`limite_minutos`) | **Ventana de gracia de 4 días** (`dias_gracia_posterior=4`, configurable). Omite automáticamente si `fecha_mod > fecha_archivo + 4 días`. |
| **VT16** | Mensual (`YYYYMM`) | `evaluar_descarga_mensual` | Cada `X` minutos (`limite_minutos`) | **Mes en curso:** actualiza cada `X` min. **Mes inmediatamente anterior:** si hoy está dentro de los primeros `4` días del mes (`dias_gracia_mes_anterior=4`), actualiza normalmente; a partir del día `5` (o para meses aún más antiguos), omite si `fecha_mod > ultimo_dia_mes`. |
| **FBL4N** | Mensual (`YYYYMM`) | `evaluar_descarga_mensual` | Cada `X` minutos (`limite_minutos`) | **Mes en curso:** actualiza cada `X` min. **Cualquier mes pasado (`dias_gracia_mes_anterior=0`):** omite automáticamente si `fecha_mod > ultimo_dia_mes`, sin importar el día del mes corriente. |

## Ejemplos Operativos

* **ZSDMX267 (`dias_gracia_posterior=4`):**
  * Archivo `zsdmx267_20261210.xls` modificado el `2026-12-13` (`<= 2026-12-14`): **se actualiza** cada `X` minutos.
  * Archivo `zsdmx267_20261210.xls` modificado el `2026-12-15` (`> 2026-12-14`): **se omite** automáticamente salvo `forzar=True`.
  * Archivo histórico `zsdmx267_20260115.xls` descargado hoy: en la segunda corrida `fecha_mod > 2026-01-19`, por lo que **se omite** automáticamente salvo `forzar=True`.
* **VT16 (`dias_gracia_mes_anterior=4`):**
  * Hoy es `2 de diciembre` y se evalúa `Noviembre`: está dentro de los primeros 4 días → **se actualiza**.
  * Hoy es `6 de diciembre` y se evalúa `Noviembre` modificado el `2 de diciembre` (`> 30 de noviembre`): ya pasó el día 4 → **se omite** salvo `forzar=True`.
* **FBL4N (`dias_gracia_mes_anterior=0`):**
  * Hoy es `2 de diciembre` y se evalúa `Noviembre` modificado el `1 de diciembre` (`> 30 de noviembre`): **se omite** sin importar que sea día 2, salvo `forzar=True`.
