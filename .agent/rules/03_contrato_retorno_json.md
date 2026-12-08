---
trigger: always_on
description: Contrato estándar de retorno JSON/dict estilo BAPIRET2 obligatorio para lógica de negocio e integraciones en ZQL SafeFlow.
---

# Contrato de Retorno Estándar (JSON / `BAPIRET2`) — ZQL SafeFlow

Todas las funciones de lógica de negocio (`manager_*.py`), consultas a archivos `.parquet`, integraciones con SAP y llamadas a Web Services deben retornar siempre un diccionario uniforme con estructura estilo `BAPIRET2`.

## Estructura Obligatoria

```python
{
    "type": "S",       # "S" = Success (Éxito), "W" = Warning (Advertencia), "E" = Error crítico
    "success": True,   # Booleano directo para validación rápida
    "message": "",     # Mensaje claro y listo para mostrarse al usuario en la UI
    "data": {}         # Payload estructurado con los datos resultantes (dict, list o None)
}
```

## Reglas de Uso y Consistencia

* **`type`:** Debe ser estrictamente uno de estos tres valores:
  * `"S"` — Operación exitosa (`"success": True`).
  * `"W"` — Advertencia operativa (indicar en `"message"` la condición detectada y definir `"success"` según si el flujo puede continuar).
  * `"E"` — Error crítico o fallo de validación (`"success": False`).
* **`success`:** Booleano explícito (`True` o `False`) para evaluación rápida en las vistas (`gui_*.py`) y flujos llamadores.
* **`message`:** Texto claro, breve y orientado al usuario final, listo para mostrarse directamente en la UI (nunca exponer tracebacks técnicos crudos como mensaje de usuario).
* **`data`:** Payload estructurado (`dict`, `list` o `None` cuando no existan datos que devolver o ocurra un error crítico).
* **Sin retornos inconsistentes:** Evitar devolver tuplas sueltas, strings crudos o `None` silenciosos en funciones de negocio o integración; capturar excepciones controladas y encapsularlas siempre dentro de este contrato.
