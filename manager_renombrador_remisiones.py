# manager_renombrador_remisiones.py
"""
Lógica de negocio de ZQL SafeFlow para el renombrado automático de remisiones PDF escaneadas.

Recorre los archivos PDF de una carpeta local, recorta exclusivamente la esquina superior derecha
de la primera página, aplica preprocesamiento de imagen y OCR local (RapidOCR ONNX / EasyOCR),
valida estrictamente los formatos oficiales de remisión (^753\\d{7}$ y ^83\\d{6}$) y renombra
de forma segura con manejo de colisiones (_2, _3, ...) y modo simulación.
"""
import importlib
import math
import os
import re
import threading
import time
import unicodedata
from datetime import datetime
from typing import Callable, Optional

import numpy as np

try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz  # Respaldo para versiones anteriores de PyMuPDF
    except ImportError:
        fitz = None

try:
    import cv2
except ImportError:
    cv2 = None

try:
    from PIL import Image, ImageEnhance, ImageOps
except ImportError:
    Image = None
    ImageEnhance = None
    ImageOps = None

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError:
    RapidOCR = None

# Respaldo opcional: EasyOCR no se requiere cuando rapidocr-onnxruntime está instalado
try:
    easyocr = importlib.import_module("easyocr")
except ImportError:
    easyocr = None


# ==============================================================================
# CONSTANTES DE CONFIGURACIÓN — RENOMBRADOR DE REMISIONES ZQL SAFEFLOW
# ==============================================================================
ESTATUS_RENOMBRADO = "Renombrado"
ESTATUS_DUPLICADO_AJUSTADO = "Duplicado ajustado"
ESTATUS_SIN_CAMBIOS = "Sin cambios"
ESTATUS_SIMULACION_OK = "Simulación: Renombrable"
ESTATUS_SIMULACION_DUPLICADO = "Simulación: Duplicado"
ESTATUS_NO_DETECTADO = "No detectado"
ESTATUS_ERROR = "Error"

PORCENTAJE_ANCHO_ROI_DEFECTO = 0.45
PORCENTAJE_ALTO_ROI_DEFECTO = 0.35
MARGEN_TOLERANCIA_ROI_DEFECTO = 0.05
DPI_RENDER_DEFECTO = 250
DPI_RENDER_RESPALDO = 300

PATRON_REMISION_FORMATO_A = re.compile(r"^753\d{7}$")
PATRON_REMISION_FORMATO_B = re.compile(r"^83\d{6}$")
PATRON_REMISION_OFICIAL = re.compile(r"^(?:753\d{7}|83\d{6})$")

PATRON_CARACTERES_INVALIDOS_WINDOWS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
PATRON_ETIQUETA_REMISION = re.compile(
    r"(?:^|[\s\W])remis(?:i[o0]n|1[o0]n|ion|i)?(?:[\.\:\#\s°º]|$)",
    re.IGNORECASE,
)
PATRON_SEPARADORES_INTERNOS_NUMERO = re.compile(r"[\s\-\._–—]+")
PATRON_SECUENCIA_DIGITOS_PURA = re.compile(
    r"(?<!\d)(?:7[\s\-\.]?5[\s\-\.]?3(?:[\s\-\.]?\d){7}|8[\s\-\.]?3(?:[\s\-\.]?\d){6})(?!\d)"
)
PATRON_SECUENCIA_CONFUNDIBLE_OFICIAL = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:"
    r"7[\s\-\.]?[5Ss][\s\-\.]?3(?:[\s\-\.]?[0-9OoIl|SsB]){7}"
    r"|"
    r"[8B][\s\-\.]?3(?:[\s\-\.]?[0-9OoIl|SsB]){6}"
    r")"
    r"(?![A-Za-z0-9])"
)

MAPA_CORRECCION_OCR_DIGITOS = {
    "O": "0",
    "o": "0",
    "I": "1",
    "l": "1",
    "|": "1",
    "S": "5",
    "s": "5",
    "B": "8",
}

MAX_CORRECCIONES_CONFUNDIBLES = 3
PROPORCION_MINIMA_DIGITOS_REALES = 0.60

_CANDADO_MOTOR_OCR = threading.Lock()
_CACHE_MOTOR_OCR = {
    "instancia": None,
    "nombre": "",
}


# ==============================================================================
# CONTRATO BAPIRET2 Y TRAZABILIDAD DE LOGS
# ==============================================================================
def construir_respuesta_renombrador(
    tipo: str,
    exito: bool,
    mensaje: str,
    datos=None,
) -> dict:
    """
    Construye un diccionario estándar estilo BAPIRET2 obligatorio en ZQL SafeFlow.

    Recibe:
        tipo (str): 'S' (éxito), 'W' (advertencia) o 'E' (error crítico).
        exito (bool): Booleano directo para validación rápida en la UI.
        mensaje (str): Mensaje breve y claro listo para mostrarse al usuario.
        datos (dict | list | None): Carga estructurada con la información resultante.

    Devuelve:
        dict: Diccionario uniforme con llaves 'type', 'success', 'message' y 'data'.
    """
    tipo_normalizado = tipo if tipo in ("S", "W", "E") else ("S" if exito else "E")
    return {
        "type": tipo_normalizado,
        "success": bool(exito),
        "message": str(mensaje or ""),
        "data": datos,
    }


def registrar_log_renombrador(
    emoji: str,
    contexto: str,
    mensaje: str,
    callback_log: Optional[Callable[[str], None]] = None,
) -> str:
    """
    Imprime un evento con marca de hora y emoji según el estándar de trazabilidad ZQL SafeFlow
    y lo reenvía opcionalmente a la bitácora de la interfaz gráfica.

    Recibe:
        emoji (str): Emoji descriptivo del catálogo de trazabilidad.
        contexto (str): Etiqueta breve del módulo o etapa del proceso.
        mensaje (str): Texto descriptivo del evento registrado.
        callback_log (Callable | None): Función opcional para reenviar la línea a la UI.

    Devuelve:
        str: Línea de log formateada e impresa en consola.
    """
    hora_actual = datetime.now().strftime("%H:%M:%S")
    linea_log = f"{emoji} [{hora_actual}] [{contexto}] {mensaje}"
    print(linea_log)
    if callback_log is not None:
        try:
            callback_log(linea_log)
        except Exception:
            pass
    return linea_log


# ==============================================================================
# DEPENDENCIAS Y MOTOR OCR LOCAL
# ==============================================================================
def verificar_dependencias_ocr() -> dict:
    """
    Comprueba que estén disponibles las librerías locales para renderizado PDF y OCR neuronal.

    Recibe:
        Ninguno.

    Devuelve:
        dict: Contrato BAPIRET2 con detalle de librerías instaladas y motor OCR disponible.
    """
    motor_disponible = None
    if RapidOCR is not None:
        motor_disponible = "rapidocr_onnxruntime"
    elif easyocr is not None:
        motor_disponible = "easyocr"

    detalle_dependencias = {
        "pymupdf": fitz is not None,
        "opencv": cv2 is not None,
        "pillow": Image is not None,
        "rapidocr_onnxruntime": RapidOCR is not None,
        "easyocr": easyocr is not None,
        "motor_ocr": motor_disponible,
    }

    faltantes = []
    if fitz is None:
        faltantes.append("PyMuPDF (fitz)")
    if motor_disponible is None:
        faltantes.append("rapidocr-onnxruntime o easyocr")
    if cv2 is None and Image is None:
        faltantes.append("opencv-python / Pillow")

    if faltantes:
        texto_faltantes = ", ".join(faltantes)
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje=f"Faltan dependencias requeridas para leer remisiones: {texto_faltantes}.",
            datos=detalle_dependencias,
        )

    return construir_respuesta_renombrador(
        tipo="S",
        exito=True,
        mensaje=f"Entorno OCR listo (PyMuPDF + {motor_disponible}).",
        datos=detalle_dependencias,
    )


def inicializar_motor_ocr(
    callback_log: Optional[Callable[[str], None]] = None,
) -> dict:
    """
    Inicializa y mantiene en caché una instancia única del motor OCR local (RapidOCR o EasyOCR)
    para evitar recargar modelos neuronales en cada archivo PDF del lote.

    Recibe:
        callback_log (Callable | None): Función opcional para reportar eventos en la bitácora.

    Devuelve:
        dict: Contrato BAPIRET2 con {'instancia': objeto_ocr, 'nombre_motor': str}.
    """
    with _CANDADO_MOTOR_OCR:
        if _CACHE_MOTOR_OCR["instancia"] is not None:
            return construir_respuesta_renombrador(
                tipo="S",
                exito=True,
                mensaje=f"Motor OCR reutilizado desde memoria ({_CACHE_MOTOR_OCR['nombre']}).",
                datos={
                    "instancia": _CACHE_MOTOR_OCR["instancia"],
                    "nombre_motor": _CACHE_MOTOR_OCR["nombre"],
                },
            )

        if RapidOCR is not None:
            try:
                registrar_log_renombrador(
                    "⏳",
                    "OCR",
                    "Inicializando motor neuronal RapidOCR (ONNX Runtime local)...",
                    callback_log,
                )
                instancia_rapid = RapidOCR()
                _CACHE_MOTOR_OCR["instancia"] = instancia_rapid
                _CACHE_MOTOR_OCR["nombre"] = "rapidocr_onnxruntime"
                registrar_log_renombrador(
                    "✅",
                    "OCR",
                    "Motor RapidOCR inicializado correctamente.",
                    callback_log,
                )
                return construir_respuesta_renombrador(
                    tipo="S",
                    exito=True,
                    mensaje="Motor RapidOCR inicializado correctamente.",
                    datos={
                        "instancia": instancia_rapid,
                        "nombre_motor": "rapidocr_onnxruntime",
                    },
                )
            except Exception as error_rapid:
                registrar_log_renombrador(
                    "⚠️",
                    "OCR",
                    f"No fue posible iniciar RapidOCR ({error_rapid}); intentando respaldo...",
                    callback_log,
                )

        if easyocr is not None:
            try:
                registrar_log_renombrador(
                    "⏳",
                    "OCR",
                    "Inicializando motor neuronal EasyOCR en CPU local...",
                    callback_log,
                )
                instancia_easy = easyocr.Reader(["es", "en"], gpu=False, verbose=False)
                _CACHE_MOTOR_OCR["instancia"] = instancia_easy
                _CACHE_MOTOR_OCR["nombre"] = "easyocr"
                registrar_log_renombrador(
                    "✅",
                    "OCR",
                    "Motor EasyOCR inicializado correctamente.",
                    callback_log,
                )
                return construir_respuesta_renombrador(
                    tipo="S",
                    exito=True,
                    mensaje="Motor EasyOCR inicializado correctamente.",
                    datos={
                        "instancia": instancia_easy,
                        "nombre_motor": "easyocr",
                    },
                )
            except Exception as error_easy:
                return construir_respuesta_renombrador(
                    tipo="E",
                    exito=False,
                    mensaje=f"No fue posible inicializar el motor OCR local: {error_easy}",
                    datos=None,
                )

        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje="No hay un motor OCR instalado (instale rapidocr-onnxruntime o easyocr).",
            datos=None,
        )


# ==============================================================================
# EXPLORACIÓN DE CARPETA Y LIMPIEZA DE NOMBRES
# ==============================================================================
def listar_archivos_pdf_en_carpeta(ruta_carpeta: str) -> dict:
    """
    Lista de forma ordenada todos los archivos .pdf ubicados directamente dentro de la carpeta local.

    Recibe:
        ruta_carpeta (str): Ruta absoluta de la carpeta de escaneos seleccionada por el usuario.

    Devuelve:
        dict: Contrato BAPIRET2 con la lista de rutas absolutas en data['archivos_pdf'].
    """
    ruta_limpia = str(ruta_carpeta or "").strip()
    if not ruta_limpia or not os.path.isdir(ruta_limpia):
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje="La carpeta seleccionada no existe o no es accesible.",
            datos=None,
        )

    ruta_normalizada = os.path.normpath(ruta_limpia)
    archivos_pdf = []

    try:
        with os.scandir(ruta_normalizada) as entradas_carpeta:
            for entrada in entradas_carpeta:
                try:
                    if not entrada.is_file():
                        continue
                except OSError:
                    continue
                nombre_archivo = entrada.name
                if nombre_archivo.startswith(("~", ".")):
                    continue
                if nombre_archivo.lower().endswith(".pdf"):
                    archivos_pdf.append(os.path.normpath(entrada.path))
    except OSError as error_lectura:
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje=f"Error al explorar la carpeta de escaneos: {error_lectura}",
            datos=None,
        )

    archivos_pdf.sort(key=lambda ruta_item: os.path.basename(ruta_item).lower())

    if not archivos_pdf:
        return construir_respuesta_renombrador(
            tipo="W",
            exito=True,
            mensaje="No se encontraron archivos PDF en la carpeta seleccionada.",
            datos={
                "ruta_carpeta": ruta_normalizada,
                "archivos_pdf": [],
                "total_archivos": 0,
            },
        )

    return construir_respuesta_renombrador(
        tipo="S",
        exito=True,
        mensaje=f"Se encontraron {len(archivos_pdf)} archivos PDF listos para procesar.",
        datos={
            "ruta_carpeta": ruta_normalizada,
            "archivos_pdf": archivos_pdf,
            "total_archivos": len(archivos_pdf),
        },
    )


def limpiar_nombre_archivo_windows(texto_nombre: str) -> dict:
    """
    Depura un nombre de archivo eliminando caracteres prohibidos en Windows (\\ / : * ? \" < > |).

    Recibe:
        texto_nombre (str): Nombre base propuesto para el archivo (sin extensión o con ella).

    Devuelve:
        dict: Contrato BAPIRET2 con data={'nombre_limpio': str}.
    """
    cadena_original = str(texto_nombre or "").strip()
    nombre_depurado = PATRON_CARACTERES_INVALIDOS_WINDOWS.sub("", cadena_original)
    nombre_depurado = re.sub(r"\s+", "_", nombre_depurado).strip(" .")

    if not nombre_depurado:
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje="El texto proporcionado no produce un nombre de archivo válido en Windows.",
            datos={"nombre_limpio": ""},
        )

    return construir_respuesta_renombrador(
        tipo="S",
        exito=True,
        mensaje="Nombre de archivo depurado correctamente.",
        datos={"nombre_limpio": nombre_depurado},
    )


# ==============================================================================
# NORMALIZACIÓN, VALIDACIÓN ESTRICTA Y SELECCIÓN ESPACIAL DE REMISIÓN
# ==============================================================================
def _quitar_acentos_preservando_mayusculas(texto_crudo: str) -> str:
    """
    Elimina acentos/diacríticos conservando mayúsculas y minúsculas originales.

    Recibe:
        texto_crudo (str): Cadena de texto leída desde PDF nativo u OCR.

    Devuelve:
        str: Texto sin acentos preservando el formato de letras original.
    """
    texto_nfd = unicodedata.normalize("NFD", str(texto_crudo or ""))
    return "".join(
        caracter for caracter in texto_nfd if unicodedata.category(caracter) != "Mn"
    ).strip()


def _normalizar_texto_sin_acentos(texto_crudo: str) -> str:
    """
    Elimina acentos/diacríticos y convierte el texto a minúsculas para comparaciones tolerantes.

    Recibe:
        texto_crudo (str): Cadena de texto leída desde PDF nativo u OCR.

    Devuelve:
        str: Texto normalizado en minúsculas sin acentos.
    """
    return _quitar_acentos_preservando_mayusculas(texto_crudo).lower()


def _contiene_etiqueta_remision(texto_bloque: str) -> bool:
    """
    Determina si un bloque de texto corresponde a la etiqueta 'Remisión' o variantes OCR cercanas.

    Recibe:
        texto_bloque (str): Texto detectado en una caja de texto del recorte superior derecho.

    Devuelve:
        bool: True si contiene la palabra clave de remisión.
    """
    texto_normalizado = _normalizar_texto_sin_acentos(texto_bloque)
    if not texto_normalizado:
        return False
    if "remis" in texto_normalizado:
        return True
    if PATRON_ETIQUETA_REMISION.search(texto_normalizado):
        return True
    # Tolerancia a errores leves del OCR en 'remision' (ej. 'rernision', 'rem1sion')
    if re.search(r"re[mn]i[s5][i1l][o0]n", texto_normalizado):
        return True
    return False


def _aplicar_correccion_digitos_ocr(cadena_candidata: str) -> tuple:
    """
    Convierte caracteres confundibles de OCR (O/o->0, I/l/|->1, S/s->5, B->8) a dígitos
    y cuenta cuántas sustituciones reales fueron necesarias.

    Recibe:
        cadena_candidata (str): Bloque ya sin separadores internos a convertir.

    Devuelve:
        tuple: (cadena_corregida, cantidad_sustituciones, cantidad_digitos_originales).
    """
    caracteres_salida = []
    cantidad_sustituciones = 0
    cantidad_digitos_originales = 0

    for caracter in cadena_candidata:
        if caracter.isdigit():
            caracteres_salida.append(caracter)
            cantidad_digitos_originales += 1
        elif caracter in MAPA_CORRECCION_OCR_DIGITOS:
            caracteres_salida.append(MAPA_CORRECCION_OCR_DIGITOS[caracter])
            cantidad_sustituciones += 1
        else:
            return "", -1, 0

    return "".join(caracteres_salida), cantidad_sustituciones, cantidad_digitos_originales


def validar_numero_remision_oficial(
    texto_candidato: str,
    permitir_correccion_ocr: bool = False,
) -> dict:
    """
    Valida un candidato contra los patrones oficiales de remisión:
    Formato A (^753\\d{7}$, 10 dígitos) o Formato B (^83\\d{6}$, 8 dígitos).

    Recibe:
        texto_candidato (str): Cadena cruda extraída por OCR o texto nativo.
        permitir_correccion_ocr (bool): Si es True, aplica reemplazo controlado de caracteres
                                        confundibles (O/o->0, I/l->1, S->5, B->8).

    Devuelve:
        dict: Contrato BAPIRET2 con data={'numero_remision', 'formato', 'correcciones_ocr'}.
    """
    cadena_cruda = str(texto_candidato or "").strip()
    if not cadena_cruda:
        return construir_respuesta_renombrador(
            tipo="W",
            exito=False,
            mensaje="El candidato de remisión está vacío.",
            datos=None,
        )

    cadena_compacta = PATRON_SEPARADORES_INTERNOS_NUMERO.sub("", cadena_cruda)
    cadena_compacta = cadena_compacta.strip(":#°º,;()[]")

    if PATRON_REMISION_FORMATO_A.match(cadena_compacta):
        return construir_respuesta_renombrador(
            tipo="S",
            exito=True,
            mensaje=f"Remisión válida (Formato A - 10 dígitos): {cadena_compacta}",
            datos={
                "numero_remision": cadena_compacta,
                "formato": "A_753_10_DIGITOS",
                "correcciones_ocr": 0,
            },
        )

    if PATRON_REMISION_FORMATO_B.match(cadena_compacta):
        return construir_respuesta_renombrador(
            tipo="S",
            exito=True,
            mensaje=f"Remisión válida (Formato B - 8 dígitos): {cadena_compacta}",
            datos={
                "numero_remision": cadena_compacta,
                "formato": "B_83_8_DIGITOS",
                "correcciones_ocr": 0,
            },
        )

    if permitir_correccion_ocr and len(cadena_compacta) in (8, 10):
        corregida, sustituciones, digitos_reales = _aplicar_correccion_digitos_ocr(cadena_compacta)
        if (
            sustituciones > 0
            and sustituciones <= MAX_CORRECCIONES_CONFUNDIBLES
            and (digitos_reales / len(cadena_compacta)) >= PROPORCION_MINIMA_DIGITOS_REALES
        ):
            if PATRON_REMISION_FORMATO_A.match(corregida):
                return construir_respuesta_renombrador(
                    tipo="S",
                    exito=True,
                    mensaje=f"Remisión válida con corrección OCR (Formato A): {corregida}",
                    datos={
                        "numero_remision": corregida,
                        "formato": "A_753_10_DIGITOS",
                        "correcciones_ocr": sustituciones,
                    },
                )
            if PATRON_REMISION_FORMATO_B.match(corregida):
                return construir_respuesta_renombrador(
                    tipo="S",
                    exito=True,
                    mensaje=f"Remisión válida con corrección OCR (Formato B): {corregida}",
                    datos={
                        "numero_remision": corregida,
                        "formato": "B_83_8_DIGITOS",
                        "correcciones_ocr": sustituciones,
                    },
                )

    return construir_respuesta_renombrador(
        tipo="W",
        exito=False,
        mensaje=f"El texto '{cadena_cruda}' no cumple los formatos oficiales (753 + 7 dígitos o 83 + 6 dígitos).",
        datos=None,
    )


def _extraer_candidatos_desde_texto_bloque(
    texto_bloque: str,
    permitir_correccion_ocr: bool,
) -> list:
    """
    Extrae todos los números de remisión oficiales válidos contenidos en un bloque o línea de texto.

    Recibe:
        texto_bloque (str): Texto de una caja OCR o de una línea agrupada.
        permitir_correccion_ocr (bool): Habilita la corrección controlada de caracteres confundibles.

    Devuelve:
        list: Lista de diccionarios {'numero_remision', 'formato', 'correcciones_ocr', 'texto_origen'}.
    """
    texto_limpio = str(texto_bloque or "").strip()
    if not texto_limpio:
        return []

    hallazgos = []
    numeros_vistos = set()

    def _registrar_si_valido(fragmento: str, usar_correccion: bool):
        """
        Valida un fragmento candidato y lo agrega a hallazgos si cumple formato oficial.

        Recibe:
            fragmento (str): Subcadena candidata a evaluar.
            usar_correccion (bool): Habilita reemplazo controlado de caracteres confundibles.

        Devuelve:
            None.
        """
        respuesta_validacion = validar_numero_remision_oficial(
            fragmento,
            permitir_correccion_ocr=usar_correccion,
        )
        if respuesta_validacion["success"]:
            datos_val = respuesta_validacion["data"]
            clave_dedup = (datos_val["numero_remision"], datos_val["correcciones_ocr"])
            if clave_dedup not in numeros_vistos:
                numeros_vistos.add(clave_dedup)
                hallazgos.append(
                    {
                        "numero_remision": datos_val["numero_remision"],
                        "formato": datos_val["formato"],
                        "correcciones_ocr": datos_val["correcciones_ocr"],
                        "texto_origen": fragmento.strip(),
                    }
                )

    # 1. Validar el bloque completo directamente (ej. "753 1234567" o "83-123456")
    _registrar_si_valido(texto_limpio, permitir_correccion_ocr)

    # 2. Si el bloque incluye la etiqueta "Remisión" en la misma línea, evaluar la parte posterior
    if _contiene_etiqueta_remision(texto_limpio):
        texto_sin_acentos = _quitar_acentos_preservando_mayusculas(texto_limpio)
        coincidencia_etiqueta = re.search(
            r"re[mn]i[s5](?:[i1l][o0]n|ion|i)?",
            texto_sin_acentos,
            flags=re.IGNORECASE,
        )
        if coincidencia_etiqueta:
            parte_posterior = texto_sin_acentos[coincidencia_etiqueta.end():]
            parte_posterior = re.sub(
                r"^[\s\:\#\-\.\,°º]*(?:no\.?|num\.?|numero|folio)?[\s\:\#\-\.\,°º]*",
                "",
                parte_posterior,
                flags=re.IGNORECASE,
            ).strip()
            if parte_posterior:
                _registrar_si_valido(parte_posterior, True)
                for coincidencia in PATRON_SECUENCIA_CONFUNDIBLE_OFICIAL.finditer(parte_posterior):
                    _registrar_si_valido(coincidencia.group(0), True)

    # 3. Extraer secuencias numéricas puras respetando límites exactos (evita recortar números largos)
    for coincidencia in PATRON_SECUENCIA_DIGITOS_PURA.finditer(texto_limpio):
        _registrar_si_valido(coincidencia.group(0), False)

    # 4. Si se permite corrección OCR, evaluar secuencias confundibles con formato oficial
    if permitir_correccion_ocr:
        for coincidencia in PATRON_SECUENCIA_CONFUNDIBLE_OFICIAL.finditer(texto_limpio):
            _registrar_si_valido(coincidencia.group(0), True)

    return hallazgos


def _normalizar_bloque_geometria(bloque: dict) -> dict:
    """
    Asegura que un bloque de texto tenga coordenadas estandarizadas (x_min, y_min, x_max, y_max,
    x_centro, y_centro, ancho, alto, texto, confianza).

    Recibe:
        bloque (dict): Bloque crudo proveniente de PyMuPDF o de un motor OCR.

    Devuelve:
        dict: Bloque geométrico estandarizado.
    """
    x_min = float(bloque.get("x_min", 0.0))
    y_min = float(bloque.get("y_min", 0.0))
    x_max = float(bloque.get("x_max", x_min))
    y_max = float(bloque.get("y_max", y_min))
    ancho = max(1.0, x_max - x_min)
    alto = max(1.0, y_max - y_min)
    return {
        "texto": str(bloque.get("texto", "")).strip(),
        "x_min": x_min,
        "y_min": y_min,
        "x_max": x_max,
        "y_max": y_max,
        "x_centro": (x_min + x_max) / 2.0,
        "y_centro": (y_min + y_max) / 2.0,
        "ancho": ancho,
        "alto": alto,
        "confianza": float(bloque.get("confianza", 1.0)),
    }


def _agrupar_bloques_en_lineas(bloques_estandar: list) -> list:
    """
    Agrupa cajas de texto ubicadas sobre la misma línea horizontal para recomponer números
    divididos en múltiples tokens (ej. '753' + '1234567' o 'Remisión:' + '83123456').

    Recibe:
        bloques_estandar (list): Lista de bloques geométricos normalizados.

    Devuelve:
        list: Lista adicional de bloques compuestos (pares/tríos adyacentes y líneas completas).
    """
    if len(bloques_estandar) < 2:
        return []

    bloques_ordenados = sorted(bloques_estandar, key=lambda item: (item["y_centro"], item["x_min"]))
    lineas_agrupadas = []

    for bloque in bloques_ordenados:
        asignado = False
        for linea in lineas_agrupadas:
            altura_referencia = max(linea["alto_promedio"], bloque["alto"])
            tolerancia_vertical = max(altura_referencia * 0.65, 10.0)
            if abs(bloque["y_centro"] - linea["y_centro_promedio"]) <= tolerancia_vertical:
                linea["items"].append(bloque)
                total_items = len(linea["items"])
                linea["y_centro_promedio"] = (
                    sum(elem["y_centro"] for elem in linea["items"]) / total_items
                )
                linea["alto_promedio"] = (
                    sum(elem["alto"] for elem in linea["items"]) / total_items
                )
                asignado = True
                break
        if not asignado:
            lineas_agrupadas.append(
                {
                    "items": [bloque],
                    "y_centro_promedio": bloque["y_centro"],
                    "alto_promedio": bloque["alto"],
                }
            )

    bloques_compuestos = []
    for linea in lineas_agrupadas:
        items_linea = sorted(linea["items"], key=lambda item: item["x_min"])
        if len(items_linea) < 2:
            continue

        # Combinar ventanas adyacentes de 2 y 3 bloques cercanos horizontalmente
        for tamano_ventana in (2, 3):
            if len(items_linea) < tamano_ventana:
                continue
            for indice_inicio in range(len(items_linea) - tamano_ventana + 1):
                subgrupo = items_linea[indice_inicio : indice_inicio + tamano_ventana]
                es_cercano = True
                for pos in range(len(subgrupo) - 1):
                    brecha_x = subgrupo[pos + 1]["x_min"] - subgrupo[pos]["x_max"]
                    limite_brecha = max(linea["alto_promedio"] * 3.0, 75.0)
                    if brecha_x > limite_brecha:
                        es_cercano = False
                        break
                if not es_cercano:
                    continue

                bloques_compuestos.append(
                    _normalizar_bloque_geometria(
                        {
                            "texto": " ".join(elem["texto"] for elem in subgrupo),
                            "x_min": min(elem["x_min"] for elem in subgrupo),
                            "y_min": min(elem["y_min"] for elem in subgrupo),
                            "x_max": max(elem["x_max"] for elem in subgrupo),
                            "y_max": max(elem["y_max"] for elem in subgrupo),
                            "confianza": min(elem["confianza"] for elem in subgrupo),
                        }
                    )
                )

    return bloques_compuestos


def _evaluar_relacion_con_ancla(bloque_candidato: dict, bloque_ancla: dict) -> tuple:
    """
    Calcula la prioridad espacial entre un bloque candidato y la etiqueta 'Remisión'.

    Prioridades (menor número = mejor prioridad):
        1 -> Inmediatamente debajo de 'Remisión' y alineado horizontalmente.
        2 -> En la misma línea a la derecha de 'Remisión' (o dentro del mismo bloque).
        3 -> Cercano a 'Remisión' dentro de la esquina superior derecha.

    Recibe:
        bloque_candidato (dict): Bloque geométrico del candidato numérico.
        bloque_ancla (dict): Bloque geométrico donde se detectó 'Remisión'.

    Devuelve:
        tuple: (nivel_prioridad, distancia_ponderada, es_cercano_a_remision).
    """
    alto_ancla = max(bloque_ancla["alto"], 12.0)
    ancho_ancla = max(bloque_ancla["ancho"], 40.0)

    solapamiento_x = min(bloque_candidato["x_max"], bloque_ancla["x_max"]) - max(
        bloque_candidato["x_min"], bloque_ancla["x_min"]
    )
    brecha_x = 0.0 if solapamiento_x >= 0 else abs(solapamiento_x)
    delta_y_debajo = bloque_candidato["y_min"] - bloque_ancla["y_max"]
    delta_y_centros = bloque_candidato["y_centro"] - bloque_ancla["y_centro"]
    delta_x_centros = bloque_candidato["x_centro"] - bloque_ancla["x_centro"]

    # Nivel 1: Ubicado debajo de la etiqueta "Remisión"
    if (
        delta_y_centros > (alto_ancla * 0.35)
        and delta_y_debajo <= max(alto_ancla * 6.5, 240.0)
        and brecha_x <= max(ancho_ancla * 1.6, 180.0)
    ):
        distancia_ponderada = max(0.0, delta_y_debajo) * 1.4 + abs(delta_x_centros) * 0.7
        return 1, distancia_ponderada, True

    # Nivel 2: En la misma línea (mismo bloque o inmediatamente a la derecha)
    if (
        abs(delta_y_centros) <= max(alto_ancla * 0.85, 18.0)
        and bloque_candidato["x_max"] >= bloque_ancla["x_min"]
    ):
        brecha_derecha = max(0.0, bloque_candidato["x_min"] - bloque_ancla["x_max"])
        if brecha_derecha <= max(ancho_ancla * 3.0, 260.0):
            return 2, brecha_derecha + abs(delta_y_centros) * 2.0, True

    # Nivel 3: Cualquier otra posición cercana a la etiqueta dentro del ROI
    distancia_euclidiana = math.hypot(delta_x_centros, delta_y_centros)
    es_cercano = distancia_euclidiana <= max(ancho_ancla * 4.5, alto_ancla * 10.0, 350.0)
    return 3, distancia_euclidiana, es_cercano


def extraer_remision_de_texto_y_bloques(
    bloques_texto: list,
    texto_plano: str = "",
) -> dict:
    """
    Analiza bloques de texto con coordenadas y texto plano del recorte superior derecho para
    extraer únicamente el número de remisión oficial (^753\\d{7}$ o ^83\\d{6}$), priorizando
    el valor ubicado inmediatamente debajo de 'Remisión' y descartando falsos positivos.

    Recibe:
        bloques_texto (list): Lista de dicts con llaves texto, x_min, y_min, x_max, y_max, confianza.
        texto_plano (str): Texto completo opcional como respaldo secuencial cuando no hay cajas.

    Devuelve:
        dict: Contrato BAPIRET2 con data={'numero_remision', 'formato', 'etiqueta_detectada',
              'nivel_prioridad', 'correcciones_ocr', 'confianza'} o data=None si no se detectó.
    """
    bloques_estandar = [
        _normalizar_bloque_geometria(bloque)
        for bloque in (bloques_texto or [])
        if str(bloque.get("texto", "")).strip()
    ]
    bloques_compuestos = _agrupar_bloques_en_lineas(bloques_estandar)
    todos_los_bloques = bloques_estandar + bloques_compuestos

    bloques_ancla = [
        bloque for bloque in bloques_estandar if _contiene_etiqueta_remision(bloque["texto"])
    ]
    if not bloques_ancla:
        bloques_ancla = [
            bloque for bloque in bloques_compuestos if _contiene_etiqueta_remision(bloque["texto"])
        ]

    candidatos_evaluados = []

    for bloque in todos_los_bloques:
        mejor_nivel = 4
        mejor_distancia = 99999.0
        es_cercano_a_etiqueta = False

        if bloques_ancla:
            for ancla in bloques_ancla:
                nivel, distancia, cercano = _evaluar_relacion_con_ancla(bloque, ancla)
                if (nivel, distancia) < (mejor_nivel, mejor_distancia):
                    mejor_nivel = nivel
                    mejor_distancia = distancia
                    es_cercano_a_etiqueta = cercano

        # Regla estricta: aplicar corrección de caracteres confundibles únicamente
        # en bloques cercanos a la etiqueta "Remisión".
        permitir_correccion = bool(
            bloques_ancla and (es_cercano_a_etiqueta or _contiene_etiqueta_remision(bloque["texto"]))
        )

        hallazgos_bloque = _extraer_candidatos_desde_texto_bloque(
            bloque["texto"],
            permitir_correccion_ocr=permitir_correccion,
        )
        for hallazgo in hallazgos_bloque:
            candidatos_evaluados.append(
                {
                    "numero_remision": hallazgo["numero_remision"],
                    "formato": hallazgo["formato"],
                    "correcciones_ocr": hallazgo["correcciones_ocr"],
                    "nivel_prioridad": mejor_nivel,
                    "distancia_ancla": round(mejor_distancia, 2),
                    "confianza": round(bloque["confianza"], 4),
                    "etiqueta_detectada": bool(bloques_ancla),
                    "texto_origen": hallazgo["texto_origen"],
                }
            )

    # Respaldo sobre texto plano si no hubo bloques geométricos útiles
    if not candidatos_evaluados and texto_plano:
        lineas_planas = [linea.strip() for linea in str(texto_plano).splitlines() if linea.strip()]
        indices_etiqueta = [
            idx for idx, linea in enumerate(lineas_planas) if _contiene_etiqueta_remision(linea)
        ]

        for idx, linea in enumerate(lineas_planas):
            distancia_linea = 99
            nivel_linea = 4
            permitir_correccion_linea = False

            if indices_etiqueta:
                distancias_debajo = [idx - idx_ancla for idx_ancla in indices_etiqueta if idx > idx_ancla]
                if idx in indices_etiqueta:
                    nivel_linea = 2
                    distancia_linea = 0
                    permitir_correccion_linea = True
                elif distancias_debajo and min(distancias_debajo) <= 2:
                    nivel_linea = 1
                    distancia_linea = min(distancias_debajo)
                    permitir_correccion_linea = True
                else:
                    distancia_minima = min(abs(idx - idx_ancla) for idx_ancla in indices_etiqueta)
                    nivel_linea = 3
                    distancia_linea = distancia_minima
                    permitir_correccion_linea = distancia_minima <= 3

            hallazgos_linea = _extraer_candidatos_desde_texto_bloque(
                linea,
                permitir_correccion_ocr=permitir_correccion_linea,
            )
            for hallazgo in hallazgos_linea:
                candidatos_evaluados.append(
                    {
                        "numero_remision": hallazgo["numero_remision"],
                        "formato": hallazgo["formato"],
                        "correcciones_ocr": hallazgo["correcciones_ocr"],
                        "nivel_prioridad": nivel_linea,
                        "distancia_ancla": float(distancia_linea),
                        "confianza": 1.0,
                        "etiqueta_detectada": bool(indices_etiqueta),
                        "texto_origen": hallazgo["texto_origen"],
                    }
                )

    if not candidatos_evaluados:
        return construir_respuesta_renombrador(
            tipo="W",
            exito=False,
            mensaje="No se detectó un número de remisión válido (753 + 7 dígitos u 83 + 6 dígitos).",
            datos=None,
        )

    # Ordenar por: prioridad espacial (1 mejor), menor cantidad de correcciones OCR,
    # menor distancia a la etiqueta 'Remisión' y mayor confianza OCR.
    candidatos_evaluados.sort(
        key=lambda item: (
            item["nivel_prioridad"],
            item["correcciones_ocr"],
            item["distancia_ancla"],
            -item["confianza"],
        )
    )
    ganador = candidatos_evaluados[0]

    return construir_respuesta_renombrador(
        tipo="S",
        exito=True,
        mensaje=f"Remisión detectada correctamente: {ganador['numero_remision']}",
        datos=ganador,
    )


# ==============================================================================
# RENDERIZADO DE ROI, PREPROCESAMIENTO DE IMAGEN Y EJECUCIÓN OCR
# ==============================================================================
def _calcular_rectangulo_roi(
    rectangulo_pagina,
    porcentaje_ancho: float = PORCENTAJE_ANCHO_ROI_DEFECTO,
    porcentaje_alto: float = PORCENTAJE_ALTO_ROI_DEFECTO,
    margen_tolerancia: float = MARGEN_TOLERANCIA_ROI_DEFECTO,
):
    """
    Calcula el rectángulo de recorte de la esquina superior derecha con margen de tolerancia.

    Recibe:
        rectangulo_pagina (fitz.Rect): Dimensiones de la página 1 del PDF.
        porcentaje_ancho (float): Fracción derecha del ancho a recortar (defecto 0.45).
        porcentaje_alto (float): Fracción superior del alto a recortar (defecto 0.35).
        margen_tolerancia (float): Margen adicional para compensar escaneos movidos (defecto 0.05).

    Devuelve:
        fitz.Rect: Rectángulo acotado dentro de los límites de la página.
    """
    ancho_pagina = rectangulo_pagina.width
    alto_pagina = rectangulo_pagina.height

    fraccion_ancho_efectiva = min(1.0, max(0.15, float(porcentaje_ancho) + float(margen_tolerancia)))
    fraccion_alto_efectiva = min(1.0, max(0.15, float(porcentaje_alto) + float(margen_tolerancia)))

    x0 = rectangulo_pagina.x0 + ancho_pagina * (1.0 - fraccion_ancho_efectiva)
    y0 = rectangulo_pagina.y0
    x1 = rectangulo_pagina.x1
    y1 = rectangulo_pagina.y0 + alto_pagina * fraccion_alto_efectiva

    return fitz.Rect(x0, y0, x1, y1)


def _renderizar_pagina_roi_a_rgb(pagina_pdf, rectangulo_roi, dpi: int) -> np.ndarray:
    """
    Renderiza en memoria la región superior derecha de una página PDF a un arreglo RGB de NumPy.

    Recibe:
        pagina_pdf (fitz.Page): Primera página abierta con PyMuPDF.
        rectangulo_roi (fitz.Rect): Rectángulo de interés a renderizar.
        dpi (int): Resolución de renderizado (200 a 300 DPI).

    Devuelve:
        np.ndarray: Imagen RGB en formato (alto, ancho, 3) uint8.
    """
    mapa_pixeles = pagina_pdf.get_pixmap(clip=rectangulo_roi, dpi=int(dpi), alpha=False)
    imagen_rgb = np.frombuffer(mapa_pixeles.samples, dtype=np.uint8).reshape(
        mapa_pixeles.height,
        mapa_pixeles.width,
        mapa_pixeles.n,
    )
    if mapa_pixeles.n == 1:
        imagen_rgb = np.stack([imagen_rgb[:, :, 0]] * 3, axis=-1)
    elif mapa_pixeles.n > 3:
        imagen_rgb = imagen_rgb[:, :, :3]
    return imagen_rgb.copy()


def recortar_esquina_superior_derecha_pdf(
    ruta_pdf: str,
    porcentaje_ancho: float = PORCENTAJE_ANCHO_ROI_DEFECTO,
    porcentaje_alto: float = PORCENTAJE_ALTO_ROI_DEFECTO,
    margen_tolerancia: float = MARGEN_TOLERANCIA_ROI_DEFECTO,
    dpi: int = DPI_RENDER_DEFECTO,
) -> dict:
    """
    Abre un PDF en memoria, extrae texto nativo del recorte superior derecho de la página 1
    y renderiza esa misma esquina a imagen de alta resolución lista para OCR.

    Recibe:
        ruta_pdf (str): Ruta absoluta del archivo PDF.
        porcentaje_ancho (float): Porcentaje derecho del ancho de la página (0.45 por defecto).
        porcentaje_alto (float): Porcentaje superior del alto de la página (0.35 por defecto).
        margen_tolerancia (float): Margen adicional configurable para escaneos movidos.
        dpi (int): Resolución en DPI para renderizado (250 por defecto).

    Devuelve:
        dict: Contrato BAPIRET2 con data={'imagen_rgb', 'bloques_nativos', 'texto_nativo', 'dpi'}.
    """
    if fitz is None:
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje="PyMuPDF (fitz) no está instalado en el entorno Python.",
            datos=None,
        )

    if not ruta_pdf or not os.path.isfile(ruta_pdf):
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje="El archivo PDF no existe o no es accesible.",
            datos=None,
        )

    try:
        with fitz.open(ruta_pdf) as documento_pdf:
            if documento_pdf.page_count == 0:
                return construir_respuesta_renombrador(
                    tipo="E",
                    exito=False,
                    mensaje="El archivo PDF no contiene páginas legibles.",
                    datos=None,
                )

            primera_pagina = documento_pdf[0]
            rectangulo_roi = _calcular_rectangulo_roi(
                primera_pagina.rect,
                porcentaje_ancho=porcentaje_ancho,
                porcentaje_alto=porcentaje_alto,
                margen_tolerancia=margen_tolerancia,
            )

            palabras_nativas = primera_pagina.get_text("words", clip=rectangulo_roi) or []
            bloques_nativos = [
                {
                    "texto": str(palabra[4]).strip(),
                    "x_min": float(palabra[0]),
                    "y_min": float(palabra[1]),
                    "x_max": float(palabra[2]),
                    "y_max": float(palabra[3]),
                    "confianza": 1.0,
                }
                for palabra in palabras_nativas
                if len(palabra) >= 5 and str(palabra[4]).strip()
            ]
            texto_nativo = str(primera_pagina.get_text("text", clip=rectangulo_roi) or "").strip()

            imagen_rgb = _renderizar_pagina_roi_a_rgb(primera_pagina, rectangulo_roi, dpi=dpi)

            return construir_respuesta_renombrador(
                tipo="S",
                exito=True,
                mensaje="Esquina superior derecha recortada correctamente.",
                datos={
                    "imagen_rgb": imagen_rgb,
                    "bloques_nativos": bloques_nativos,
                    "texto_nativo": texto_nativo,
                    "dpi": int(dpi),
                },
            )
    except Exception as error_pdf:
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje=f"No fue posible abrir o renderizar el PDF: {error_pdf}",
            datos=None,
        )


def _generar_variantes_preprocesadas_roi(
    imagen_rgb: np.ndarray,
    incluir_otsu: bool = False,
) -> list:
    """
    Genera variantes de preprocesamiento orientadas a impresiones láser, térmicas y matriciales
    para maximizar la precisión del motor OCR sobre el recorte superior derecho sin sobrecargar CPU.

    Recibe:
        imagen_rgb (np.ndarray): Imagen RGB del recorte superior derecho.
        incluir_otsu (bool): Si es True, genera únicamente la variante Otsu de respaldo.

    Devuelve:
        list: Lista de tuplas (nombre_variante, imagen_bgr_o_rgb) ordenadas por prioridad.
    """
    variantes = []

    if cv2 is not None:
        imagen_gris = cv2.cvtColor(imagen_rgb, cv2.COLOR_RGB2GRAY)
        alto_img, ancho_img = imagen_gris.shape[:2]
        lado_mayor = max(alto_img, ancho_img)

        # Normalizar tamaño óptimo: ampliar solo si es muy pequeña; acotar si es gigantesca
        if lado_mayor < 750:
            imagen_gris = cv2.resize(
                imagen_gris,
                None,
                fx=1.5,
                fy=1.5,
                interpolation=cv2.INTER_CUBIC,
            )
        elif lado_mayor > 1350:
            escala_reduccion = 1200.0 / float(lado_mayor)
            imagen_gris = cv2.resize(
                imagen_gris,
                None,
                fx=escala_reduccion,
                fy=escala_reduccion,
                interpolation=cv2.INTER_AREA,
            )

        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gris_contrastada = clahe.apply(imagen_gris)

        if incluir_otsu:
            normalizada = cv2.normalize(gris_contrastada, None, 0, 255, cv2.NORM_MINMAX)
            _, binarizada_otsu = cv2.threshold(
                normalizada,
                0,
                255,
                cv2.THRESH_BINARY + cv2.THRESH_OTSU,
            )
            variantes.append(("binarizado_otsu", cv2.cvtColor(binarizada_otsu, cv2.COLOR_GRAY2BGR)))
            return variantes

        # Variante 1: Escala de grises + CLAHE + enfoque suave (rápida y óptima en escaneos nítidos)
        desenfoque_suave = cv2.GaussianBlur(gris_contrastada, (0, 0), 1.0)
        gris_nitida = cv2.addWeighted(gris_contrastada, 1.35, desenfoque_suave, -0.35, 0)
        variantes.append(("gris_clahe", cv2.cvtColor(gris_nitida, cv2.COLOR_GRAY2BGR)))

        # Variante 2: Eliminación de ruido + binarización adaptativa + cierre matricial/térmico
        sin_ruido = cv2.medianBlur(gris_contrastada, 3)
        binarizada_adaptativa = cv2.adaptiveThreshold(
            sin_ruido,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            31,
            12,
        )
        nucleo_cierre = np.ones((2, 2), np.uint8)
        binarizada_conectada = cv2.morphologyEx(
            binarizada_adaptativa,
            cv2.MORPH_CLOSE,
            nucleo_cierre,
        )
        variantes.append(("binarizado_adaptativo", cv2.cvtColor(binarizada_conectada, cv2.COLOR_GRAY2BGR)))
    elif Image is not None:
        imagen_pil = Image.fromarray(imagen_rgb).convert("L")
        imagen_autocontraste = ImageOps.autocontrast(imagen_pil, cutoff=1)
        imagen_contrastada = ImageEnhance.Contrast(imagen_autocontraste).enhance(1.6)
        if not incluir_otsu:
            variantes.append(("pil_gris_contraste", np.array(imagen_contrastada.convert("RGB"))))

        imagen_binaria = imagen_contrastada.point(lambda pixel: 255 if pixel > 165 else 0, mode="1")
        variantes.append(("pil_binaria", np.array(imagen_binaria.convert("RGB"))))
    else:
        variantes.append(("original", imagen_rgb))

    return variantes


def _ejecutar_ocr_sobre_imagen(
    imagen_entrada: np.ndarray,
    motor_ocr_instancia,
    nombre_motor_ocr: str,
) -> list:
    """
    Ejecuta inferencia OCR sobre una imagen recortada y devuelve bloques con coordenadas estandarizadas.

    Recibe:
        imagen_entrada (np.ndarray): Imagen preprocesada en arreglo NumPy.
        motor_ocr_instancia: Instancia cargada de RapidOCR o EasyOCR.
        nombre_motor_ocr (str): Identificador del motor ('rapidocr_onnxruntime' o 'easyocr').

    Devuelve:
        list: Lista de bloques dict con llaves texto, x_min, y_min, x_max, y_max, confianza.
    """
    bloques_ocr = []

    if nombre_motor_ocr == "rapidocr_onnxruntime":
        try:
            resultado_rapid, _ = motor_ocr_instancia(imagen_entrada, use_cls=False)
        except TypeError:
            resultado_rapid, _ = motor_ocr_instancia(imagen_entrada)
        if not resultado_rapid:
            return []
        for elemento in resultado_rapid:
            if not elemento or len(elemento) < 3:
                continue
            poligono, texto_detectado, puntaje = elemento[0], elemento[1], elemento[2]
            texto_limpio = str(texto_detectado or "").strip()
            if not texto_limpio:
                continue
            coords_x = [float(punto[0]) for punto in poligono]
            coords_y = [float(punto[1]) for punto in poligono]
            bloques_ocr.append(
                {
                    "texto": texto_limpio,
                    "x_min": min(coords_x),
                    "y_min": min(coords_y),
                    "x_max": max(coords_x),
                    "y_max": max(coords_y),
                    "confianza": float(puntaje),
                }
            )
    elif nombre_motor_ocr == "easyocr":
        resultado_easy = motor_ocr_instancia.readtext(imagen_entrada)
        for elemento in resultado_easy or []:
            if not elemento or len(elemento) < 3:
                continue
            poligono, texto_detectado, puntaje = elemento[0], elemento[1], elemento[2]
            texto_limpio = str(texto_detectado or "").strip()
            if not texto_limpio:
                continue
            coords_x = [float(punto[0]) for punto in poligono]
            coords_y = [float(punto[1]) for punto in poligono]
            bloques_ocr.append(
                {
                    "texto": texto_limpio,
                    "x_min": min(coords_x),
                    "y_min": min(coords_y),
                    "x_max": max(coords_x),
                    "y_max": max(coords_y),
                    "confianza": float(puntaje),
                }
            )

    return bloques_ocr


def detectar_remision_en_pdf(
    ruta_pdf: str,
    porcentaje_ancho: float = PORCENTAJE_ANCHO_ROI_DEFECTO,
    porcentaje_alto: float = PORCENTAJE_ALTO_ROI_DEFECTO,
    margen_tolerancia: float = MARGEN_TOLERANCIA_ROI_DEFECTO,
    dpi: int = DPI_RENDER_DEFECTO,
    motor_ocr_instancia=None,
    nombre_motor_ocr: str = "",
    callback_log: Optional[Callable[[str], None]] = None,
) -> dict:
    """
    Detecta el número de remisión oficial (^753\\d{7}$ o ^83\\d{6}$) en la esquina superior derecha
    de la página 1 de un PDF. Intenta primero lectura de texto nativo y, si no obtiene coincidencia
    válida, ejecuta OCR neuronal sobre variantes preprocesadas del recorte.

    Recibe:
        ruta_pdf (str): Ruta absoluta del archivo PDF a analizar.
        porcentaje_ancho (float): Fracción derecha del ancho de página (0.45 por defecto).
        porcentaje_alto (float): Fracción superior del alto de página (0.35 por defecto).
        margen_tolerancia (float): Margen adicional configurable para escaneos movidos.
        dpi (int): Resolución inicial de renderizado en DPI (250 por defecto).
        motor_ocr_instancia: Instancia reutilizable de RapidOCR/EasyOCR (opcional).
        nombre_motor_ocr (str): Nombre del motor reutilizado (opcional).
        callback_log (Callable | None): Función opcional para bitácora.

    Devuelve:
        dict: Contrato BAPIRET2 con data={'numero_remision', 'formato', 'metodo_deteccion', ...}.
    """
    respuesta_recorte = recortar_esquina_superior_derecha_pdf(
        ruta_pdf=ruta_pdf,
        porcentaje_ancho=porcentaje_ancho,
        porcentaje_alto=porcentaje_alto,
        margen_tolerancia=margen_tolerancia,
        dpi=dpi,
    )
    if not respuesta_recorte["success"]:
        return respuesta_recorte

    datos_recorte = respuesta_recorte["data"]
    bloques_nativos = datos_recorte["bloques_nativos"]
    texto_nativo = datos_recorte["texto_nativo"]
    imagen_roi_rgb = datos_recorte["imagen_rgb"]

    # Paso 1: Evaluar texto nativo en la esquina superior derecha (ultrarrápido)
    if bloques_nativos or texto_nativo:
        respuesta_nativa = extraer_remision_de_texto_y_bloques(
            bloques_texto=bloques_nativos,
            texto_plano=texto_nativo,
        )
        if respuesta_nativa["success"]:
            datos_ganador = dict(respuesta_nativa["data"])
            datos_ganador["metodo_deteccion"] = "texto_nativo"
            return construir_respuesta_renombrador(
                tipo="S",
                exito=True,
                mensaje=f"Remisión {datos_ganador['numero_remision']} detectada vía texto nativo.",
                datos=datos_ganador,
            )

    # Paso 2: Asegurar motor OCR inicializado
    if motor_ocr_instancia is None or not nombre_motor_ocr:
        respuesta_motor = inicializar_motor_ocr(callback_log=callback_log)
        if not respuesta_motor["success"]:
            return respuesta_motor
        motor_ocr_instancia = respuesta_motor["data"]["instancia"]
        nombre_motor_ocr = respuesta_motor["data"]["nombre_motor"]

    # Paso 3: Ejecutar OCR sobre variantes preprocesadas (250 DPI)
    variantes_imagen = _generar_variantes_preprocesadas_roi(imagen_roi_rgb, incluir_otsu=False)
    total_bloques_leidos = 0
    se_detecto_etiqueta = False

    for nombre_variante, imagen_variante in variantes_imagen:
        try:
            bloques_ocr = _ejecutar_ocr_sobre_imagen(
                imagen_variante,
                motor_ocr_instancia=motor_ocr_instancia,
                nombre_motor_ocr=nombre_motor_ocr,
            )
        except Exception as error_inferencia:
            registrar_log_renombrador(
                "⚠️",
                "OCR",
                f"Fallo parcial en variante '{nombre_variante}': {error_inferencia}",
                callback_log,
            )
            continue

        if not bloques_ocr:
            continue

        total_bloques_leidos += len(bloques_ocr)
        if any(_contiene_etiqueta_remision(bloque["texto"]) for bloque in bloques_ocr):
            se_detecto_etiqueta = True

        texto_concatenado = "\n".join(bloque["texto"] for bloque in bloques_ocr)
        respuesta_extraccion = extraer_remision_de_texto_y_bloques(
            bloques_texto=bloques_ocr,
            texto_plano=texto_concatenado,
        )
        if respuesta_extraccion["success"]:
            datos_ganador = dict(respuesta_extraccion["data"])
            datos_ganador["metodo_deteccion"] = f"{nombre_motor_ocr}:{nombre_variante}"
            return construir_respuesta_renombrador(
                tipo="S",
                exito=True,
                mensaje=(
                    f"Remisión {datos_ganador['numero_remision']} detectada por OCR "
                    f"({nombre_variante})."
                ),
                datos=datos_ganador,
            )

    # Paso 4: Respaldo Otsu a 300 DPI solo si no se leyó texto o sí existía etiqueta 'Remisión'
    if int(dpi) < DPI_RENDER_RESPALDO and (total_bloques_leidos == 0 or se_detecto_etiqueta):
        respuesta_recorte_hd = recortar_esquina_superior_derecha_pdf(
            ruta_pdf=ruta_pdf,
            porcentaje_ancho=porcentaje_ancho,
            porcentaje_alto=porcentaje_alto,
            margen_tolerancia=margen_tolerancia + 0.03,
            dpi=DPI_RENDER_RESPALDO,
        )
        if respuesta_recorte_hd["success"]:
            variantes_hd = _generar_variantes_preprocesadas_roi(
                respuesta_recorte_hd["data"]["imagen_rgb"],
                incluir_otsu=True,
            )
            for nombre_variante, imagen_variante in variantes_hd:
                try:
                    bloques_ocr = _ejecutar_ocr_sobre_imagen(
                        imagen_variante,
                        motor_ocr_instancia=motor_ocr_instancia,
                        nombre_motor_ocr=nombre_motor_ocr,
                    )
                except Exception:
                    continue

                if not bloques_ocr:
                    continue

                texto_concatenado = "\n".join(bloque["texto"] for bloque in bloques_ocr)
                respuesta_extraccion = extraer_remision_de_texto_y_bloques(
                    bloques_texto=bloques_ocr,
                    texto_plano=texto_concatenado,
                )
                if respuesta_extraccion["success"]:
                    datos_ganador = dict(respuesta_extraccion["data"])
                    datos_ganador["metodo_deteccion"] = (
                        f"{nombre_motor_ocr}:{nombre_variante}_300dpi"
                    )
                    return construir_respuesta_renombrador(
                        tipo="S",
                        exito=True,
                        mensaje=(
                            f"Remisión {datos_ganador['numero_remision']} detectada por OCR "
                            f"en alta resolución (300 DPI)."
                        ),
                        datos=datos_ganador,
                    )

    return construir_respuesta_renombrador(
        tipo="W",
        exito=False,
        mensaje="No se detectó número de remisión oficial en la esquina superior derecha.",
        datos=None,
    )


# ==============================================================================
# RENOMBRADO SEGURO, MANEJO DE COLISIONES Y PROCESAMIENTO POR LOTE
# ==============================================================================
def resolver_nombre_destino_seguro(
    ruta_archivo_actual: str,
    numero_remision: str,
    nombres_reservados: Optional[set] = None,
) -> dict:
    """
    Calcula la ruta destino segura (<remision>.pdf) sin sobrescribir archivos existentes.
    Si ya existe otro archivo con el mismo nombre, asigna sufijo incremental (_2, _3, ...).

    Recibe:
        ruta_archivo_actual (str): Ruta absoluta del PDF original.
        numero_remision (str): Número de remisión validado.
        nombres_reservados (set | None): Conjunto de nombres (en minúsculas) ya asignados
                                         durante una ejecución en modo simulación.

    Devuelve:
        dict: Contrato BAPIRET2 con data={'ruta_destino', 'nombre_destino', 'es_duplicado',
              'ya_tenia_nombre_correcto'}.
    """
    respuesta_limpieza = limpiar_nombre_archivo_windows(numero_remision)
    if not respuesta_limpieza["success"]:
        return respuesta_limpieza

    nombre_base_limpio = respuesta_limpieza["data"]["nombre_limpio"]
    carpeta_contenedor = os.path.dirname(os.path.normpath(ruta_archivo_actual))
    nombre_actual = os.path.basename(ruta_archivo_actual)
    clave_actual = os.path.normcase(nombre_actual)
    reservados = nombres_reservados if nombres_reservados is not None else set()

    nombre_preferido = f"{nombre_base_limpio}.pdf"
    ruta_preferida = os.path.join(carpeta_contenedor, nombre_preferido)
    clave_preferida = os.path.normcase(nombre_preferido)

    # Si el archivo ya lleva exactamente el nombre de su remisión y no está duplicado en simulación
    if clave_actual == clave_preferida and clave_preferida not in reservados:
        return construir_respuesta_renombrador(
            tipo="S",
            exito=True,
            mensaje=f"El archivo ya cuenta con el nombre oficial {nombre_preferido}.",
            datos={
                "ruta_destino": ruta_preferida,
                "nombre_destino": nombre_preferido,
                "es_duplicado": False,
                "ya_tenia_nombre_correcto": True,
            },
        )

    if not os.path.exists(ruta_preferida) and clave_preferida not in reservados:
        return construir_respuesta_renombrador(
            tipo="S",
            exito=True,
            mensaje=f"Nombre destino disponible: {nombre_preferido}.",
            datos={
                "ruta_destino": ruta_preferida,
                "nombre_destino": nombre_preferido,
                "es_duplicado": False,
                "ya_tenia_nombre_correcto": False,
            },
        )

    # Colisión detectada: generar sufijo incremental _2, _3, ... sin sobrescribir
    indice_sufijo = 2
    while True:
        nombre_con_sufijo = f"{nombre_base_limpio}_{indice_sufijo}.pdf"
        ruta_con_sufijo = os.path.join(carpeta_contenedor, nombre_con_sufijo)
        clave_con_sufijo = os.path.normcase(nombre_con_sufijo)

        if clave_actual == clave_con_sufijo and clave_con_sufijo not in reservados:
            return construir_respuesta_renombrador(
                tipo="W",
                exito=True,
                mensaje=f"El archivo ya conserva sufijo de duplicado: {nombre_con_sufijo}.",
                datos={
                    "ruta_destino": ruta_con_sufijo,
                    "nombre_destino": nombre_con_sufijo,
                    "es_duplicado": True,
                    "ya_tenia_nombre_correcto": True,
                },
            )

        if not os.path.exists(ruta_con_sufijo) and clave_con_sufijo not in reservados:
            return construir_respuesta_renombrador(
                tipo="W",
                exito=True,
                mensaje=f"Duplicado detectado; se asignó nombre alternativo {nombre_con_sufijo}.",
                datos={
                    "ruta_destino": ruta_con_sufijo,
                    "nombre_destino": nombre_con_sufijo,
                    "es_duplicado": True,
                    "ya_tenia_nombre_correcto": False,
                },
            )
        indice_sufijo += 1


def procesar_archivo_pdf_remision(
    ruta_pdf: str,
    modo_simulacion: bool = False,
    nombres_reservados: Optional[set] = None,
    motor_ocr_instancia=None,
    nombre_motor_ocr: str = "",
    callback_log: Optional[Callable[[str], None]] = None,
) -> dict:
    """
    Ejecuta el flujo completo para un archivo PDF individual: detección de remisión en esquina
    superior derecha, validación estricta y renombrado seguro (o vista previa en modo simulación).

    Recibe:
        ruta_pdf (str): Ruta absoluta del archivo PDF a procesar.
        modo_simulacion (bool): True para previsualizar el cambio sin renombrar en disco.
        nombres_reservados (set | None): Nombres reservados durante simulación por lote.
        motor_ocr_instancia: Instancia reutilizable de OCR (opcional).
        nombre_motor_ocr (str): Nombre del motor OCR activo (opcional).
        callback_log (Callable | None): Callback para bitácora en tiempo real.

    Devuelve:
        dict: Contrato BAPIRET2 con el registro completo del archivo en data.
    """
    ruta_normalizada = os.path.normpath(str(ruta_pdf or ""))
    nombre_original = os.path.basename(ruta_normalizada)

    respuesta_deteccion = detectar_remision_en_pdf(
        ruta_pdf=ruta_normalizada,
        motor_ocr_instancia=motor_ocr_instancia,
        nombre_motor_ocr=nombre_motor_ocr,
        callback_log=callback_log,
    )

    if not respuesta_deteccion["success"]:
        tipo_fallo = respuesta_deteccion["type"]
        estatus_fallo = ESTATUS_NO_DETECTADO if tipo_fallo == "W" else ESTATUS_ERROR
        registro_no_detectado = {
            "nombre_original": nombre_original,
            "remision_detectada": "—",
            "nuevo_nombre": nombre_original,
            "estatus": estatus_fallo,
            "categoria": "revision_manual",
            "ruta_actual": ruta_normalizada,
            "metodo_deteccion": "",
            "detalle": respuesta_deteccion["message"],
        }
        return construir_respuesta_renombrador(
            tipo="W" if estatus_fallo == ESTATUS_NO_DETECTADO else "E",
            exito=False,
            mensaje=f"{nombre_original}: {respuesta_deteccion['message']}",
            datos=registro_no_detectado,
        )

    datos_deteccion = respuesta_deteccion["data"]
    numero_remision = datos_deteccion["numero_remision"]
    metodo_deteccion = datos_deteccion.get("metodo_deteccion", "")

    respuesta_destino = resolver_nombre_destino_seguro(
        ruta_archivo_actual=ruta_normalizada,
        numero_remision=numero_remision,
        nombres_reservados=nombres_reservados,
    )
    if not respuesta_destino["success"]:
        registro_error_nombre = {
            "nombre_original": nombre_original,
            "remision_detectada": numero_remision,
            "nuevo_nombre": nombre_original,
            "estatus": ESTATUS_ERROR,
            "categoria": "revision_manual",
            "ruta_actual": ruta_normalizada,
            "metodo_deteccion": metodo_deteccion,
            "detalle": respuesta_destino["message"],
        }
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje=f"{nombre_original}: {respuesta_destino['message']}",
            datos=registro_error_nombre,
        )

    datos_destino = respuesta_destino["data"]
    ruta_destino = datos_destino["ruta_destino"]
    nombre_destino = datos_destino["nombre_destino"]
    es_duplicado = bool(datos_destino["es_duplicado"])
    ya_tenia_nombre_correcto = bool(datos_destino["ya_tenia_nombre_correcto"])

    if nombres_reservados is not None:
        nombres_reservados.add(os.path.normcase(nombre_destino))

    if ya_tenia_nombre_correcto:
        estatus_sin_cambios = ESTATUS_DUPLICADO_AJUSTADO if es_duplicado else ESTATUS_SIN_CAMBIOS
        categoria_sin_cambios = "duplicado" if es_duplicado else "exitoso"
        registro_igual = {
            "nombre_original": nombre_original,
            "remision_detectada": numero_remision,
            "nuevo_nombre": nombre_destino,
            "estatus": estatus_sin_cambios,
            "categoria": categoria_sin_cambios,
            "ruta_actual": ruta_normalizada,
            "metodo_deteccion": metodo_deteccion,
            "detalle": datos_destino["nombre_destino"],
        }
        return construir_respuesta_renombrador(
            tipo="W" if es_duplicado else "S",
            exito=True,
            mensaje=f"{nombre_original} ya tiene el nombre correcto ({nombre_destino}).",
            datos=registro_igual,
        )

    if modo_simulacion:
        estatus_sim = ESTATUS_SIMULACION_DUPLICADO if es_duplicado else ESTATUS_SIMULACION_OK
        categoria_sim = "duplicado" if es_duplicado else "exitoso"
        registro_simulacion = {
            "nombre_original": nombre_original,
            "remision_detectada": numero_remision,
            "nuevo_nombre": nombre_destino,
            "estatus": estatus_sim,
            "categoria": categoria_sim,
            "ruta_actual": ruta_normalizada,
            "metodo_deteccion": metodo_deteccion,
            "detalle": "Simulación activa (sin cambios en disco).",
        }
        return construir_respuesta_renombrador(
            tipo="W" if es_duplicado else "S",
            exito=True,
            mensaje=f"[Simulación] {nombre_original} -> {nombre_destino}",
            datos=registro_simulacion,
        )

    # Renombrado real en disco con validación atómica previa contra colisiones inesperadas
    try:
        if os.path.exists(ruta_destino) and os.path.normcase(ruta_destino) != os.path.normcase(ruta_normalizada):
            respuesta_recalculo = resolver_nombre_destino_seguro(
                ruta_archivo_actual=ruta_normalizada,
                numero_remision=numero_remision,
                nombres_reservados=nombres_reservados,
            )
            if not respuesta_recalculo["success"]:
                raise OSError(respuesta_recalculo["message"])
            ruta_destino = respuesta_recalculo["data"]["ruta_destino"]
            nombre_destino = respuesta_recalculo["data"]["nombre_destino"]
            es_duplicado = bool(respuesta_recalculo["data"]["es_duplicado"])

        os.rename(ruta_normalizada, ruta_destino)
    except OSError as error_renombrado:
        registro_error_disco = {
            "nombre_original": nombre_original,
            "remision_detectada": numero_remision,
            "nuevo_nombre": nombre_original,
            "estatus": ESTATUS_ERROR,
            "categoria": "revision_manual",
            "ruta_actual": ruta_normalizada,
            "metodo_deteccion": metodo_deteccion,
            "detalle": f"No se pudo renombrar (¿archivo abierto?): {error_renombrado}",
        }
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje=f"No se pudo renombrar {nombre_original}: {error_renombrado}",
            datos=registro_error_disco,
        )

    estatus_final = ESTATUS_DUPLICADO_AJUSTADO if es_duplicado else ESTATUS_RENOMBRADO
    categoria_final = "duplicado" if es_duplicado else "exitoso"
    registro_renombrado = {
        "nombre_original": nombre_original,
        "remision_detectada": numero_remision,
        "nuevo_nombre": nombre_destino,
        "estatus": estatus_final,
        "categoria": categoria_final,
        "ruta_actual": ruta_destino,
        "metodo_deteccion": metodo_deteccion,
        "detalle": f"Renombrado correctamente ({metodo_deteccion}).",
    }
    return construir_respuesta_renombrador(
        tipo="W" if es_duplicado else "S",
        exito=True,
        mensaje=f"{nombre_original} renombrado a {nombre_destino}.",
        datos=registro_renombrado,
    )


def ejecutar_lote_renombrado_remisiones(
    ruta_carpeta: str,
    modo_simulacion: bool = False,
    callback_progreso: Optional[Callable[[dict], None]] = None,
    callback_archivo: Optional[Callable[[dict], None]] = None,
    callback_log: Optional[Callable[[str], None]] = None,
    evento_cancelar: Optional[threading.Event] = None,
) -> dict:
    """
    Procesa cíclicamente todos los PDFs escaneados de una carpeta local, emitiendo avances
    archivo por archivo para mantener la interfaz PyQt5 reactiva en tiempo real.

    Recibe:
        ruta_carpeta (str): Carpeta local que contiene los archivos PDF escaneados.
        modo_simulacion (bool): True para ejecutar solo vista previa sin renombrar archivos.
        callback_progreso (Callable | None): Recibe dict con métricas y progreso actual.
        callback_archivo (Callable | None): Recibe dict de cada fila procesada para la tabla.
        callback_log (Callable | None): Recibe líneas de trazabilidad formateadas.
        evento_cancelar (threading.Event | None): Bandera cooperativa para detener el lote.

    Devuelve:
        dict: Contrato BAPIRET2 con resumen total y listado completo de resultados en data.
    """
    tiempo_inicio = time.perf_counter()

    respuesta_dependencias = verificar_dependencias_ocr()
    if not respuesta_dependencias["success"]:
        registrar_log_renombrador("❌", "SISTEMA", respuesta_dependencias["message"], callback_log)
        return respuesta_dependencias

    respuesta_listado = listar_archivos_pdf_en_carpeta(ruta_carpeta)
    if not respuesta_listado["success"]:
        registrar_log_renombrador("❌", "CARPETA", respuesta_listado["message"], callback_log)
        return respuesta_listado

    archivos_pdf = respuesta_listado["data"]["archivos_pdf"]
    total_archivos = len(archivos_pdf)

    if total_archivos == 0:
        registrar_log_renombrador(
            "⚠️",
            "CARPETA",
            f"No se encontraron archivos PDF en: {ruta_carpeta}",
            callback_log,
        )
        return construir_respuesta_renombrador(
            tipo="W",
            exito=True,
            mensaje="La carpeta seleccionada no contiene archivos PDF para procesar.",
            datos={
                "ruta_carpeta": respuesta_listado["data"]["ruta_carpeta"],
                "modo_simulacion": bool(modo_simulacion),
                "total_archivos": 0,
                "total_procesados": 0,
                "total_renombrados_exito": 0,
                "total_duplicados_ajustados": 0,
                "total_revision_manual": 0,
                "cancelado": False,
                "duracion_segundos": 0.0,
                "resultados": [],
            },
        )

    etiqueta_modo = "SIMULACIÓN" if modo_simulacion else "RENOMBRADO REAL"
    registrar_log_renombrador(
        "⏳",
        "LOTE",
        f"Iniciando proceso ({etiqueta_modo}) sobre {total_archivos} PDFs en: {ruta_carpeta}",
        callback_log,
    )

    if callback_progreso is not None:
        callback_progreso(
            {
                "fase": "inicializando_ocr",
                "procesados": 0,
                "total": total_archivos,
                "renombrados_exito": 0,
                "duplicados_ajustados": 0,
                "revision_manual": 0,
                "archivo_actual": "",
                "mensaje_estado": "Cargando motor OCR local en memoria...",
            }
        )

    respuesta_motor = inicializar_motor_ocr(callback_log=callback_log)
    if not respuesta_motor["success"]:
        registrar_log_renombrador("❌", "OCR", respuesta_motor["message"], callback_log)
        return respuesta_motor

    motor_ocr_instancia = respuesta_motor["data"]["instancia"]
    nombre_motor_ocr = respuesta_motor["data"]["nombre_motor"]

    # En simulación reservamos los nombres que se van asignando para reflejar colisiones reales
    nombres_reservados = set() if modo_simulacion else None
    resultados_lote = []
    total_procesados = 0
    total_renombrados_exito = 0
    total_duplicados_ajustados = 0
    total_revision_manual = 0
    cancelado = False

    for indice, ruta_archivo in enumerate(archivos_pdf, start=1):
        if evento_cancelar is not None and evento_cancelar.is_set():
            cancelado = True
            registrar_log_renombrador(
                "⚠️",
                "LOTE",
                f"Proceso detenido por el usuario tras procesar {total_procesados} de {total_archivos} PDFs.",
                callback_log,
            )
            break

        nombre_archivo_actual = os.path.basename(ruta_archivo)
        if callback_progreso is not None:
            callback_progreso(
                {
                    "fase": "procesando",
                    "procesados": total_procesados,
                    "total": total_archivos,
                    "renombrados_exito": total_renombrados_exito,
                    "duplicados_ajustados": total_duplicados_ajustados,
                    "revision_manual": total_revision_manual,
                    "archivo_actual": nombre_archivo_actual,
                    "mensaje_estado": (
                        f"Analizando ({indice}/{total_archivos}): {nombre_archivo_actual}"
                    ),
                }
            )

        respuesta_archivo = procesar_archivo_pdf_remision(
            ruta_pdf=ruta_archivo,
            modo_simulacion=modo_simulacion,
            nombres_reservados=nombres_reservados,
            motor_ocr_instancia=motor_ocr_instancia,
            nombre_motor_ocr=nombre_motor_ocr,
            callback_log=callback_log,
        )

        registro_fila = respuesta_archivo["data"]
        resultados_lote.append(registro_fila)
        total_procesados += 1

        categoria = registro_fila.get("categoria", "revision_manual")
        if categoria == "exitoso":
            total_renombrados_exito += 1
            registrar_log_renombrador(
                "✅",
                "PDF",
                (
                    f"[{indice}/{total_archivos}] {registro_fila['nombre_original']} -> "
                    f"{registro_fila['nuevo_nombre']} ({registro_fila['estatus']})"
                ),
                callback_log,
            )
        elif categoria == "duplicado":
            total_duplicados_ajustados += 1
            registrar_log_renombrador(
                "⚠️",
                "DUPLICADO",
                (
                    f"[{indice}/{total_archivos}] {registro_fila['nombre_original']} -> "
                    f"{registro_fila['nuevo_nombre']} ({registro_fila['estatus']})"
                ),
                callback_log,
            )
        else:
            total_revision_manual += 1
            registrar_log_renombrador(
                "❌",
                "REVISION",
                (
                    f"[{indice}/{total_archivos}] {registro_fila['nombre_original']} — "
                    f"{registro_fila['estatus']}: {registro_fila.get('detalle', '')}"
                ),
                callback_log,
            )

        if callback_archivo is not None:
            callback_archivo(registro_fila)

        if callback_progreso is not None:
            callback_progreso(
                {
                    "fase": "procesando",
                    "procesados": total_procesados,
                    "total": total_archivos,
                    "renombrados_exito": total_renombrados_exito,
                    "duplicados_ajustados": total_duplicados_ajustados,
                    "revision_manual": total_revision_manual,
                    "archivo_actual": nombre_archivo_actual,
                    "mensaje_estado": (
                        f"Procesados {total_procesados} de {total_archivos} archivos..."
                    ),
                }
            )

    duracion_segundos = round(time.perf_counter() - tiempo_inicio, 2)
    datos_resumen = {
        "ruta_carpeta": respuesta_listado["data"]["ruta_carpeta"],
        "modo_simulacion": bool(modo_simulacion),
        "total_archivos": total_archivos,
        "total_procesados": total_procesados,
        "total_renombrados_exito": total_renombrados_exito,
        "total_duplicados_ajustados": total_duplicados_ajustados,
        "total_revision_manual": total_revision_manual,
        "cancelado": cancelado,
        "duracion_segundos": duracion_segundos,
        "resultados": resultados_lote,
    }

    if cancelado:
        return construir_respuesta_renombrador(
            tipo="W",
            exito=False,
            mensaje=(
                f"Proceso cancelado: {total_procesados}/{total_archivos} procesados en "
                f"{duracion_segundos:.2f}s."
            ),
            datos=datos_resumen,
        )

    prefijo_resumen = "Simulación completada" if modo_simulacion else "Renombrado completado"
    mensaje_final = (
        f"{prefijo_resumen}: {total_procesados} procesados | "
        f"{total_renombrados_exito} exitosos | "
        f"{total_duplicados_ajustados} duplicados | "
        f"{total_revision_manual} revisión manual ({duracion_segundos:.2f}s)."
    )
    tipo_final = "W" if (total_duplicados_ajustados > 0 or total_revision_manual > 0) else "S"
    registrar_log_renombrador(
        "✅" if tipo_final == "S" else "⚠️",
        "LOTE",
        mensaje_final,
        callback_log,
    )

    return construir_respuesta_renombrador(
        tipo=tipo_final,
        exito=True,
        mensaje=mensaje_final,
        datos=datos_resumen,
    )


def abrir_archivo_o_carpeta_sistema(ruta_objetivo: str) -> dict:
    """
    Abre un archivo PDF o carpeta en el visor o explorador predeterminado de Windows.

    Recibe:
        ruta_objetivo (str): Ruta absoluta del archivo PDF o carpeta local.

    Devuelve:
        dict: Contrato BAPIRET2 indicando si el recurso pudo abrirse correctamente.
    """
    ruta_limpia = os.path.normpath(str(ruta_objetivo or "").strip())
    if not ruta_limpia or not os.path.exists(ruta_limpia):
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje="La ruta solicitada no existe o fue movida.",
            datos=None,
        )
    try:
        os.startfile(ruta_limpia)
        return construir_respuesta_renombrador(
            tipo="S",
            exito=True,
            mensaje=f"Recurso abierto: {ruta_limpia}",
            datos={"ruta": ruta_limpia},
        )
    except OSError as error_apertura:
        return construir_respuesta_renombrador(
            tipo="E",
            exito=False,
            mensaje=f"No fue posible abrir el recurso en Windows: {error_apertura}",
            datos=None,
        )
