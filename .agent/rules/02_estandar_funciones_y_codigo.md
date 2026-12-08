---
trigger: always_on
description: Estándares de código limpio, nomenclatura snake_case, arquitectura desacoplada y documentación para ZQL SafeFlow.
---

# Estándar de Funciones y Código — ZQL SafeFlow

Todo código Python escrito o modificado en el proyecto debe cumplir con las siguientes reglas de limpieza, legibilidad y arquitectura.

## 1. Nomenclatura Estricta en `snake_case`

* Utilizar **`snake_case`** sin excepciones para:
  * Funciones y métodos.
  * Variables y parámetros.
  * Nombres de archivos y módulos Python.

## 2. Nombres Explícitos y Claros (Cero Ambigüedad)

* **Prohibido** usar nombres genéricos o abreviaturas crípticas como `data1`, `temp`, `res`, `x`, `proc`, `val`, `obj`, `aux`.
* Toda función debe iniciar con un **verbo claro** que describa exactamente su acción y dominio.
  * **Correcto:** `consultar_remision_cloudfort`, `calcular_disponibilidad_linea`, `validar_capacidad_fisica`.
  * **Incorrecto:** `get_data`, `proc_patio`, `check`, `hacer_calc`.

## 3. Separación de Responsabilidades

Mantener estrictamente desacopladas las capas del proyecto:

* **Vistas / Interfaz Gráfica (`gui_*.py`):** Solo presentación, eventos de usuario y renderizado de estados. No debe contener lógica de negocio compleja ni acceso directo a fuentes de datos.
* **Lógica de Negocio (`manager_*.py`):** Reglas operativas, validaciones, cálculos e integraciones (`.parquet`, SAP, Web Services).
* **Catálogos y Reglas (`catalogo.py`):** Definiciones centrales, constantes, parámetros operativos y catálogos compartidos.

## 4. Comentarios y Docstrings Breves

* Cada función debe incluir un **docstring conciso** que explique:
  1. Qué hace la función.
  2. Qué recibe (parámetros principales).
  3. Qué devuelve (estructura de retorno esperada).
* El objetivo es que cualquier desarrollador comprenda la intención y el contrato de la función en la primera lectura.
