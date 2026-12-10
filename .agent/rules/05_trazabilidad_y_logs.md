---
trigger: always_on
description: Formato obligatorio para mensajes de consola (print) con emoji descriptivo y marca de hora [HH:MM:SS] para trazabilidad en ZQL SafeFlow.
---

# Trazabilidad en Consola (`print`) — ZQL SafeFlow

Todo mensaje enviado a consola mediante `print()` en cualquier módulo Python del proyecto (`gui_*.py`, `manager_*.py`, `_zql_robot.py`, etc.) debe seguir estrictamente este formato para garantizar trazabilidad cronológica en caso de errores.

## Estructura Obligatoria

```python
from datetime import datetime

hora_actual = datetime.now().strftime("%H:%M:%S")
print(f"{emoji} [{hora_actual}] {mensaje}")
```

Cuando el mensaje pertenezca a un proceso en segundo plano, robot o módulo específico, se puede incluir una etiqueta de contexto inmediatamente después de la hora:

```python
print(f"{emoji} [{hora_actual}] [{contexto}] {mensaje}")
```

## Catálogo de Emojis Descriptivos Recomendados

| Emoji | Uso |
| :--- | :--- |
| `✅` | Operación completada con éxito. |
| `⏳` | Inicio de proceso, carga o espera en curso. |
| `🔄` | Sincronización, recarga de datos o reintento. |
| `ℹ️` | Evento informativo o estado operativo normal. |
| `⚠️` | Advertencia operativa o condición recuperable. |
| `❌` | Error crítico o fallo en ejecución. |
| `💾` | Guardado o lectura de archivos (`.parquet`, reportes, etc.). |

## Ejemplos

### Correcto
* `✅ [10:22:42] Tabla actualizada`
* `✅ [10:22:43] Parquet 389_en_proceso.parquet actualizado con éxito`
* `⏳ [10:42:42] [ROBOT BÁSCULA - AUTOMÁTICO] Iniciando actualización (ZSDMX389 + ZSDMX249 + VT16)...`
* `❌ [10:43:05] [SAP] Error al consultar remisión: Tiempo de espera agotado`

### Incorrecto (Evitar)
* `print("Tabla actualizada")` *(sin emoji ni hora)*
* `print("✅ Parquet 389_en_proceso.parquet actualizado con éxito")` *(sin marca de hora `[HH:MM:SS]`)*
