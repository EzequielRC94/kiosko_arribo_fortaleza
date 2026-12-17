# manager_auditoria_remisiones.py
"""
Lógica de negocio para la auditoría incremental ultrarrápida de remisiones PDF
alojadas en carpetas locales o sincronizadas en la nube (OneDrive / Google Drive Stream).

Lee exclusivamente metadatos locales mediante os.scandir() sin abrir ni descargar archivos.
"""
import ctypes
import os
import re
import threading
import time
import zipfile
from datetime import datetime
from typing import Callable, Optional

if os.name == "nt":
    import winreg
else:
    winreg = None

import openpyxl
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException


# ==============================================================================
# CONSTANTES DE CONFIGURACIÓN — AUDITORÍA DE REMISIONES ZQL SAFEFLOW
# ==============================================================================
NOMBRE_ARCHIVO_INVENTARIO = "inventario_remisiones_escaneadas.xlsx"
PREFIJO_TEMPORAL_INVENTARIO = "~tmp_zql_"
NOMBRE_HOJA_INVENTARIO = "Inventario_Remisiones"

COLUMNAS_INVENTARIO = (
    "remision",
    "ruta_ubicacion",
    "fecha_modificacion",
    "estatus_escaneo",
)

ESTATUS_NUEVO = "Nuevo"
ESTATUS_ACTUALIZADO = "Actualizado"
ESTATUS_SIN_CAMBIOS = "Sin cambios"

PRIORIDAD_ORDEN_ESTATUS = {
    ESTATUS_NUEVO: 0,
    ESTATUS_ACTUALIZADO: 1,
    ESTATUS_SIN_CAMBIOS: 2,
}

MAX_FILAS_POR_HOJA_EXCEL = 1_048_500
LIMITE_RESULTADOS_BUSQUEDA = 10
INTERVALO_PROGRESO_SEGUNDOS = 0.12
UMBRAL_RUTA_LARGA_WINDOWS = 240

_CANDADO_CACHE_BUSQUEDA = threading.Lock()
_CACHE_INDICE_BUSQUEDA = {
    "ruta_clave": "",
    "firma_archivo": None,
    "registros": [],
    "resumen": {},
}

PATRON_CARACTERES_ILEGALES_XML = re.compile(
    r"[\x00-\x08\x0B-\x0C\x0E-\x1F]"
)

COLOR_ENCABEZADO_TEAL = "008080"
COLOR_TEXTO_ENCABEZADO_BLANCO = "FFFFFF"


def construir_respuesta_auditoria(
    tipo: str,
    exito: bool,
    mensaje: str,
    datos=None,
) -> dict:
    """
    Construye un diccionario de respuesta uniforme estilo BAPIRET2 para ZQL SafeFlow.

    Recibe:
        tipo (str): 'S' (éxito), 'W' (advertencia) o 'E' (error crítico).
        exito (bool): Indicador booleano directo del resultado.
        mensaje (str): Mensaje claro y orientado al usuario final.
        datos (dict | list | None): Carga estructurada con métricas o resultados.

    Devuelve:
        dict: Diccionario con llaves 'type', 'success', 'message' y 'data'.
    """
    tipo_normalizado = tipo if tipo in ("S", "W", "E") else ("S" if exito else "E")
    return {
        "type": tipo_normalizado,
        "success": bool(exito),
        "message": str(mensaje or ""),
        "data": datos,
    }


def registrar_log_auditoria(
    emoji: str,
    contexto: str,
    mensaje: str,
    callback_log: Optional[Callable[[str], None]] = None,
) -> str:
    """
    Imprime un evento cronológico en consola con el formato oficial de ZQL SafeFlow
    y opcionalmente lo reenvía a un callback de la interfaz gráfica.

    Recibe:
        emoji (str): Emoji descriptivo del catálogo de trazabilidad.
        contexto (str): Etiqueta del módulo o etapa del proceso.
        mensaje (str): Descripción breve del evento ocurrido.
        callback_log (Callable | None): Función opcional para mostrar la línea en la UI.

    Devuelve:
        str: Línea de log formateada que fue enviada a consola.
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


def obtener_ruta_carpeta_descargas() -> str:
    """
    Obtiene la ruta oficial de la carpeta Descargas del usuario actual en Windows,
    con respaldo automático a '~/Downloads' o al perfil del usuario.

    Recibe:
        Ninguno.

    Devuelve:
        str: Ruta absoluta normalizada de la carpeta de Descargas.
    """
    if winreg is not None:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
            ) as clave_registro:
                ruta_descargas, _ = winreg.QueryValueEx(
                    clave_registro,
                    "{374DE290-123F-4565-9164-39C4925E467B}",
                )
                if ruta_descargas and os.path.isdir(ruta_descargas):
                    return os.path.normpath(ruta_descargas)
        except OSError:
            pass

    ruta_respaldo = os.path.join(os.path.expanduser("~"), "Downloads")
    if os.path.isdir(ruta_respaldo):
        return os.path.normpath(ruta_respaldo)

    return os.path.normpath(os.path.expanduser("~"))


def ruta_pertenece_a_carpeta_raiz(ruta_archivo_clave: str, ruta_raiz_clave: str) -> bool:
    """
    Determina si la ruta normalizada de un archivo pertenece a la carpeta raíz auditada.

    Recibe:
        ruta_archivo_clave (str): Ruta de archivo normalizada en minúsculas.
        ruta_raiz_clave (str): Ruta de la carpeta raíz normalizada en minúsculas.

    Devuelve:
        bool: True si el archivo reside dentro de la carpeta raíz indicada.
    """
    if not ruta_archivo_clave or not ruta_raiz_clave:
        return False
    prefijo_raiz = ruta_raiz_clave.rstrip("\\/") + os.sep
    return ruta_archivo_clave.startswith(prefijo_raiz) or ruta_archivo_clave == ruta_raiz_clave


def aplicar_prefijo_ruta_larga_windows(ruta_sistema: str) -> str:
    """
    Agrega el prefijo extendido de Windows cuando la ruta se aproxima al límite MAX_PATH,
    evitando fallos de os.scandir u os.rmdir en árboles profundos de OneDrive.

    Recibe:
        ruta_sistema (str): Ruta absoluta normalizada en el sistema de archivos.

    Devuelve:
        str: Ruta lista para llamadas de bajo nivel del sistema operativo.
    """
    if os.name != "nt":
        return ruta_sistema
    if ruta_sistema.startswith("\\\\?\\"):
        return ruta_sistema
    if len(ruta_sistema) < UMBRAL_RUTA_LARGA_WINDOWS:
        return ruta_sistema
    if ruta_sistema.startswith("\\\\"):
        return "\\\\?\\UNC\\" + ruta_sistema[2:]
    return "\\\\?\\" + ruta_sistema


def limpiar_prefijo_ruta_larga_windows(ruta_sistema: str) -> str:
    """
    Elimina el prefijo extendido de Windows para presentar y almacenar rutas limpias.

    Recibe:
        ruta_sistema (str): Ruta que puede incluir prefijo '\\\\?\\' o '\\\\?\\UNC\\'.

    Devuelve:
        str: Ruta estándar legible por el usuario y por Excel.
    """
    if ruta_sistema.startswith("\\\\?\\UNC\\"):
        return "\\\\" + ruta_sistema[8:]
    if ruta_sistema.startswith("\\\\?\\"):
        return ruta_sistema[4:]
    return ruta_sistema


def normalizar_ruta_clave(ruta_archivo: str) -> str:
    """
    Genera una llave de comparación consistente para rutas de archivo en Windows.

    Recibe:
        ruta_archivo (str): Ruta completa del archivo PDF.

    Devuelve:
        str: Ruta normalizada en minúsculas sin espacios sobrantes ni prefijo largo.
    """
    ruta_limpia = limpiar_prefijo_ruta_larga_windows(str(ruta_archivo or "").strip())
    if not ruta_limpia:
        return ""
    return os.path.normpath(ruta_limpia).lower()


def formatear_fecha_modificacion_timestamp(marca_tiempo: float) -> str:
    """
    Convierte un timestamp POSIX (st_mtime) al formato estándar 'YYYY-MM-DD HH:MM:SS'.

    Recibe:
        marca_tiempo (float): Fecha de última modificación obtenida desde entry.stat().

    Devuelve:
        str: Fecha formateada 'YYYY-MM-DD HH:MM:SS' o cadena vacía si el valor es inválido.
    """
    try:
        return datetime.fromtimestamp(marca_tiempo).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError, TypeError):
        return ""


def normalizar_valor_fecha_celda(valor_celda) -> str:
    """
    Homologa el valor leído de una celda de Excel de fecha de modificación a texto estándar.

    Recibe:
        valor_celda (Any): Valor crudo retornado por openpyxl (datetime, str o None).

    Devuelve:
        str: Cadena formateada 'YYYY-MM-DD HH:MM:SS' o texto limpio equivalente.
    """
    if valor_celda is None:
        return ""
    if isinstance(valor_celda, datetime):
        return valor_celda.strftime("%Y-%m-%d %H:%M:%S")
    return str(valor_celda).strip()


def sanear_texto_excel(texto_original: str) -> str:
    """
    Elimina caracteres de control no permitidos por el estándar OpenXML en celdas Excel.

    Recibe:
        texto_original (str): Cadena a escribir en una celda de openpyxl.

    Devuelve:
        str: Cadena segura compatible con archivos .xlsx.
    """
    if not texto_original:
        return ""
    return PATRON_CARACTERES_ILEGALES_XML.sub("", texto_original)


def extraer_nombre_remision(nombre_archivo: str) -> str:
    """
    Obtiene el identificador limpio de remisión removiendo la extensión del archivo PDF.

    Recibe:
        nombre_archivo (str): Nombre base del archivo (ej. '80123456.pdf').

    Devuelve:
        str: Nombre del archivo sin extensión, listo para cruces operativos.
    """
    nombre_sin_extension, _ = os.path.splitext(nombre_archivo)
    nombre_limpio = nombre_sin_extension.strip()
    return nombre_limpio if nombre_limpio else nombre_archivo.strip()


def verificar_archivo_excel_disponible(ruta_archivo_excel: str) -> dict:
    """
    Verifica antes del escaneo masivo que el Excel maestro existente no esté bloqueado
    por otro programa (por ejemplo, abierto en Microsoft Excel).

    Recibe:
        ruta_archivo_excel (str): Ruta completa al archivo inventario_remisiones_escaneadas.xlsx.

    Devuelve:
        dict: Respuesta BAPIRET2 indicando si es seguro leer y actualizar el archivo.
    """
    ruta_acceso_so = aplicar_prefijo_ruta_larga_windows(ruta_archivo_excel)
    if not os.path.exists(ruta_acceso_so):
        return construir_respuesta_auditoria(
            "S",
            True,
            "Archivo maestro aún no existe; disponible para creación.",
            {"existe_archivo": False},
        )

    try:
        with open(ruta_acceso_so, "r+b"):
            pass
        return construir_respuesta_auditoria(
            "S",
            True,
            "Archivo maestro disponible para lectura y actualización.",
            {"existe_archivo": True},
        )
    except PermissionError:
        return construir_respuesta_auditoria(
            "E",
            False,
            (
                f"El archivo '{NOMBRE_ARCHIVO_INVENTARIO}' está abierto o bloqueado por otro programa "
                "(ej. Microsoft Excel). Ciérrelo antes de iniciar la auditoría."
            ),
            {"ruta_excel": ruta_archivo_excel},
        )
    except OSError as exc:
        return construir_respuesta_auditoria(
            "E",
            False,
            f"No fue posible acceder al archivo Excel existente: {exc}",
            {"ruta_excel": ruta_archivo_excel},
        )


def cargar_inventario_previo_excel(
    ruta_archivo_excel: str,
    callback_log: Optional[Callable[[str], None]] = None,
    callback_progreso: Optional[Callable[[dict], None]] = None,
    evento_cancelar: Optional[threading.Event] = None,
) -> dict:
    """
    Carga en modo lectura por flujo (read_only=True) los registros del Excel maestro previo
    para habilitar deduplicación incremental O(1) por ruta y fecha de modificación.

    Recibe:
        ruta_archivo_excel (str): Ruta completa del archivo Excel de control.
        callback_log (Callable | None): Función opcional para emitir logs trazables.
        callback_progreso (Callable | None): Función opcional para reportar progreso a la UI.
        evento_cancelar (threading.Event | None): Bandera opcional de cancelación cooperativa.

    Devuelve:
        dict: Respuesta BAPIRET2 con 'data' conteniendo:
            - existe_previo (bool)
            - registros_previos (dict[str, tuple]): Mapa {ruta_normalizada: (remision, ruta_original, fecha_modificacion)}
            - total_registros_previos (int)
    """
    ruta_acceso_so = aplicar_prefijo_ruta_larga_windows(ruta_archivo_excel)
    if not os.path.exists(ruta_acceso_so):
        registrar_log_auditoria(
            "ℹ️",
            "INVENTARIO",
            f"No se encontró '{NOMBRE_ARCHIVO_INVENTARIO}' previo en '{os.path.dirname(ruta_archivo_excel)}'. Se ejecutará inventario inicial.",
            callback_log,
        )
        return construir_respuesta_auditoria(
            "S",
            True,
            "No existe inventario previo; se generará uno nuevo.",
            {
                "existe_previo": False,
                "registros_previos": {},
                "total_registros_previos": 0,
            },
        )

    registrar_log_auditoria(
        "🔄",
        "INVENTARIO",
        f"Cargando inventario previo desde '{ruta_archivo_excel}' (modo lectura rápida)...",
        callback_log,
    )

    if callback_progreso is not None:
        callback_progreso(
            {
                "fase": "cargando_previo",
                "carpeta_actual": ruta_archivo_excel,
                "mensaje_estado": "Leyendo inventario Excel previo para deduplicación...",
            }
        )

    registros_previos = {}
    filas_leidas = 0
    libro_trabajo = None
    instante_ultimo_reporte = time.monotonic()

    try:
        libro_trabajo = openpyxl.load_workbook(
            ruta_acceso_so,
            read_only=True,
            data_only=True,
        )

        for nombre_hoja in libro_trabajo.sheetnames:
            hoja_actual = libro_trabajo[nombre_hoja]
            iterador_filas = hoja_actual.iter_rows(values_only=True)

            encabezado = next(iterador_filas, None)
            if not encabezado:
                continue

            mapa_columnas = {
                str(celda or "").strip().lower(): indice
                for indice, celda in enumerate(encabezado)
            }

            indice_remision = mapa_columnas.get("remision")
            indice_ruta = mapa_columnas.get("ruta_ubicacion")
            indice_fecha = mapa_columnas.get("fecha_modificacion")

            if indice_ruta is None or indice_fecha is None:
                continue

            indice_maximo = max(indice_ruta, indice_fecha)

            for fila in iterador_filas:
                if evento_cancelar is not None and evento_cancelar.is_set():
                    return construir_respuesta_auditoria(
                        "W",
                        False,
                        "Carga de inventario previo cancelada por el usuario.",
                        {"cancelado": True},
                    )

                filas_leidas += 1
                if fila is None or len(fila) <= indice_maximo:
                    continue

                ruta_original = limpiar_prefijo_ruta_larga_windows(str(fila[indice_ruta] or "").strip())
                ruta_clave = normalizar_ruta_clave(ruta_original)
                if not ruta_clave:
                    continue

                fecha_texto = normalizar_valor_fecha_celda(fila[indice_fecha])
                if indice_remision is not None and len(fila) > indice_remision and fila[indice_remision] is not None:
                    remision_previa = str(fila[indice_remision]).strip()
                else:
                    remision_previa = extraer_nombre_remision(os.path.basename(ruta_original))

                registros_previos[ruta_clave] = (remision_previa, ruta_original, fecha_texto)

                ahora = time.monotonic()
                if callback_progreso is not None and (ahora - instante_ultimo_reporte) >= INTERVALO_PROGRESO_SEGUNDOS:
                    instante_ultimo_reporte = ahora
                    callback_progreso(
                        {
                            "fase": "cargando_previo",
                            "mensaje_estado": (
                                f"Leyendo inventario previo: {filas_leidas:,} registros cargados..."
                            ),
                        }
                    )

        total_unicos = len(registros_previos)
        registrar_log_auditoria(
            "✅",
            "INVENTARIO",
            f"Inventario previo cargado: {total_unicos:,} remisiones únicas indexadas.",
            callback_log,
        )
        return construir_respuesta_auditoria(
            "S",
            True,
            f"Inventario previo cargado correctamente ({total_unicos:,} registros).",
            {
                "existe_previo": True,
                "registros_previos": registros_previos,
                "total_registros_previos": total_unicos,
            },
        )
    except PermissionError:
        mensaje_error = (
            f"No se pudo leer '{NOMBRE_ARCHIVO_INVENTARIO}' porque está abierto en otro programa."
        )
        registrar_log_auditoria("❌", "INVENTARIO", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    except (zipfile.BadZipFile, InvalidFileException) as exc:
        mensaje_error = (
            f"El archivo '{NOMBRE_ARCHIVO_INVENTARIO}' está dañado o no es un Excel válido: {exc}"
        )
        registrar_log_auditoria("❌", "INVENTARIO", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    except Exception as exc:
        mensaje_error = f"Error inesperado al leer el inventario previo: {exc}"
        registrar_log_auditoria("❌", "INVENTARIO", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    finally:
        if libro_trabajo is not None:
            try:
                libro_trabajo.close()
            except Exception:
                pass


def escanear_directorio_remisiones(
    ruta_raiz: str,
    registros_previos: dict,
    eliminar_carpetas_vacias: bool = False,
    callback_progreso: Optional[Callable[[dict], None]] = None,
    callback_log: Optional[Callable[[str], None]] = None,
    evento_cancelar: Optional[threading.Event] = None,
) -> dict:
    """
    Recorre recursivamente todas las subcarpetas usando únicamente os.scandir()
    (cero lectura de contenido y cero descarga de archivos en nube), clasifica cada PDF
    contra el inventario previo y realiza detección/limpieza bottom-up de carpetas vacías.

    Recibe:
        ruta_raiz (str): Carpeta raíz seleccionada por el usuario.
        registros_previos (dict): Mapa {ruta_normalizada: fecha_modificacion} del Excel previo.
        eliminar_carpetas_vacias (bool): Si es True, elimina subcarpetas vacías (bottom-up).
        callback_progreso (Callable | None): Callback para actualizar la UI en tiempo real.
        callback_log (Callable | None): Callback para enviar logs trazables a la UI.
        evento_cancelar (threading.Event | None): Señal opcional para abortar el recorrido.

    Devuelve:
        dict: Respuesta BAPIRET2 con 'data' conteniendo:
            - registros_pdfs (list[tuple]): Tuplas (remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo)
            - total_pdfs (int)
            - total_nuevos (int)
            - total_actualizados (int)
            - total_sin_cambios (int)
            - total_retirados (int)
            - total_carpetas_recorridas (int)
            - total_carpetas_vacias_detectadas (int)
            - total_carpetas_vacias_eliminadas (int)
            - total_errores_acceso (int)
            - errores_muestra (list[str])
            - duracion_escaneo_segundos (float)
    """
    ruta_raiz_normalizada = os.path.normpath(os.path.abspath(ruta_raiz))
    if not os.path.isdir(aplicar_prefijo_ruta_larga_windows(ruta_raiz_normalizada)):
        mensaje_error = f"La carpeta raíz seleccionada no existe o no es válida: {ruta_raiz}"
        registrar_log_auditoria("❌", "ESCANEO", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)

    accion_carpetas = (
        "ELIMINAR subcarpetas vacías (bottom-up)"
        if eliminar_carpetas_vacias
        else "SOLO REPORTAR carpetas vacías (sin borrar)"
    )
    registrar_log_auditoria(
        "⏳",
        "ESCANEO",
        f"Iniciando recorrido con os.scandir() en '{ruta_raiz_normalizada}' | Modo carpetas vacías: {accion_carpetas}.",
        callback_log,
    )

    tiempo_inicio = time.monotonic()
    instante_ultimo_reporte = 0.0

    registros_pdfs = []
    rutas_encontradas = set()
    errores_muestra = []
    max_muestra_errores = 50

    contadores = {
        "total_pdfs": 0,
        "total_nuevos": 0,
        "total_actualizados": 0,
        "total_sin_cambios": 0,
        "total_carpetas_recorridas": 0,
        "total_carpetas_vacias_detectadas": 0,
        "total_carpetas_vacias_eliminadas": 0,
        "total_errores_acceso": 0,
    }

    def emitir_avance(carpeta_visible: str, forzar: bool = False):
        """Emite métricas de progreso limitadas por intervalo de tiempo hacia la interfaz gráfica."""
        nonlocal instante_ultimo_reporte
        if callback_progreso is None:
            return
        ahora = time.monotonic()
        if not forzar and (ahora - instante_ultimo_reporte) < INTERVALO_PROGRESO_SEGUNDOS:
            return
        instante_ultimo_reporte = ahora
        callback_progreso(
            {
                "fase": "escaneando",
                "carpeta_actual": carpeta_visible,
                "total_pdfs": contadores["total_pdfs"],
                "total_nuevos": contadores["total_nuevos"],
                "total_actualizados": contadores["total_actualizados"],
                "total_sin_cambios": contadores["total_sin_cambios"],
                "total_carpetas_recorridas": contadores["total_carpetas_recorridas"],
                "total_carpetas_vacias_detectadas": contadores["total_carpetas_vacias_detectadas"],
                "total_carpetas_vacias_eliminadas": contadores["total_carpetas_vacias_eliminadas"],
                "mensaje_estado": (
                    f"Escaneando metadatos... {contadores['total_pdfs']:,} PDFs detectados"
                ),
            }
        )

    def registrar_error_acceso(detalle_error: str):
        """Contabiliza un aviso de acceso o permiso y lo registra en la bitácora sin detener el escaneo."""
        contadores["total_errores_acceso"] += 1
        if len(errores_muestra) < max_muestra_errores:
            errores_muestra.append(detalle_error)
        registrar_log_auditoria("⚠️", "ESCANEO", detalle_error, callback_log)

    def recorrer_directorio_recursivo(ruta_directorio_limpia: str, es_raiz: bool) -> bool:
        """
        Recorre un directorio en post-orden (bottom-up) usando os.scandir().
        Devuelve True solo si el directorio quedó lógicamente vacío (sin archivos ni subcarpetas con contenido).
        """
        if evento_cancelar is not None and evento_cancelar.is_set():
            return False

        contadores["total_carpetas_recorridas"] += 1
        emitir_avance(ruta_directorio_limpia)

        tiene_contenido_no_vacio = False
        subcarpetas_hijas = []
        ruta_acceso_so = aplicar_prefijo_ruta_larga_windows(ruta_directorio_limpia)

        try:
            with os.scandir(ruta_acceso_so) as iterador_entradas:
                for entrada in iterador_entradas:
                    if evento_cancelar is not None and evento_cancelar.is_set():
                        return False

                    try:
                        # follow_symlinks=False lee WIN32_FIND_DATA en caché sin abrir ni descargar archivos de nube
                        if entrada.is_dir(follow_symlinks=False):
                            ruta_subcarpeta_limpia = limpiar_prefijo_ruta_larga_windows(entrada.path)
                            subcarpetas_hijas.append(ruta_subcarpeta_limpia)
                        else:
                            # Cualquier archivo (PDF o de otro tipo) o enlace evita que la carpeta sea vacía
                            tiene_contenido_no_vacio = True
                            nombre_entrada = entrada.name

                            if nombre_entrada.lower().endswith(".pdf") and entrada.is_file(follow_symlinks=False):
                                estadistica_local = entrada.stat(follow_symlinks=False)
                                fecha_modificacion = formatear_fecha_modificacion_timestamp(
                                    estadistica_local.st_mtime
                                )
                                ruta_pdf_limpia = os.path.normpath(
                                    limpiar_prefijo_ruta_larga_windows(entrada.path)
                                )
                                ruta_clave = ruta_pdf_limpia.lower()
                                nombre_remision = extraer_nombre_remision(nombre_entrada)

                                registro_previo = registros_previos.get(ruta_clave)
                                if registro_previo is None:
                                    fecha_previa = None
                                elif isinstance(registro_previo, tuple):
                                    fecha_previa = registro_previo[2]
                                else:
                                    fecha_previa = str(registro_previo)

                                if fecha_previa is None:
                                    estatus_escaneo = ESTATUS_NUEVO
                                    contadores["total_nuevos"] += 1
                                elif fecha_previa == fecha_modificacion:
                                    estatus_escaneo = ESTATUS_SIN_CAMBIOS
                                    contadores["total_sin_cambios"] += 1
                                else:
                                    estatus_escaneo = ESTATUS_ACTUALIZADO
                                    contadores["total_actualizados"] += 1

                                contadores["total_pdfs"] += 1
                                rutas_encontradas.add(ruta_clave)
                                registros_pdfs.append(
                                    (
                                        nombre_remision,
                                        ruta_pdf_limpia,
                                        fecha_modificacion,
                                        estatus_escaneo,
                                    )
                                )
                                emitir_avance(ruta_directorio_limpia)
                    except OSError as exc_entrada:
                        tiene_contenido_no_vacio = True
                        registrar_error_acceso(
                            f"No se pudo leer metadato de '{entrada.name}' en '{ruta_directorio_limpia}': {exc_entrada}"
                        )
        except OSError as exc_dir:
            registrar_error_acceso(
                f"Sin acceso a la carpeta '{ruta_directorio_limpia}': {exc_dir}"
            )
            return False

        # El manejador de os.scandir() ya está cerrado antes de bajar recursivamente (bottom-up seguro en Windows)
        for ruta_subcarpeta in subcarpetas_hijas:
            if evento_cancelar is not None and evento_cancelar.is_set():
                return False
            subcarpeta_quedo_vacia = recorrer_directorio_recursivo(
                ruta_subcarpeta,
                es_raiz=False,
            )
            if not subcarpeta_quedo_vacia:
                tiene_contenido_no_vacio = True

        if evento_cancelar is not None and evento_cancelar.is_set():
            return False

        if not es_raiz and not tiene_contenido_no_vacio:
            contadores["total_carpetas_vacias_detectadas"] += 1
            if eliminar_carpetas_vacias:
                try:
                    os.rmdir(ruta_acceso_so)
                    contadores["total_carpetas_vacias_eliminadas"] += 1
                    emitir_avance(ruta_directorio_limpia)
                    return True
                except OSError as exc_rmdir:
                    registrar_error_acceso(
                        f"No se pudo eliminar carpeta vacía '{ruta_directorio_limpia}': {exc_rmdir}"
                    )
                    return False
            emitir_avance(ruta_directorio_limpia)
            return True

        return False

    try:
        recorrer_directorio_recursivo(ruta_raiz_normalizada, es_raiz=True)
    except RecursionError:
        registrar_error_acceso(
            "Se alcanzó la profundidad máxima de anidamiento de carpetas permitida por Python."
        )

    if evento_cancelar is not None and evento_cancelar.is_set():
        registrar_log_auditoria(
            "⚠️",
            "ESCANEO",
            "Recorrido cancelado por el usuario antes de finalizar.",
            callback_log,
        )
        return construir_respuesta_auditoria(
            "W",
            False,
            "Auditoría cancelada por el usuario. No se sobrescribió el archivo Excel.",
            {"cancelado": True},
        )

    duracion_escaneo = round(time.monotonic() - tiempo_inicio, 2)
    ruta_raiz_clave = normalizar_ruta_clave(ruta_raiz_normalizada)
    total_retirados = 0
    total_conservados_otras_carpetas = 0

    for clave_previa, registro_previo in registros_previos.items():
        if clave_previa in rutas_encontradas:
            continue
        if ruta_pertenece_a_carpeta_raiz(clave_previa, ruta_raiz_clave):
            total_retirados += 1
        elif isinstance(registro_previo, tuple):
            remision_previa, ruta_previa_original, fecha_previa_texto = registro_previo
            registros_pdfs.append(
                (
                    remision_previa,
                    ruta_previa_original,
                    fecha_previa_texto,
                    ESTATUS_SIN_CAMBIOS,
                )
            )
            total_conservados_otras_carpetas += 1

    emitir_avance(ruta_raiz_normalizada, forzar=True)

    detalle_otras = (
        f" | Conservados de otras carpetas: {total_conservados_otras_carpetas:,}"
        if total_conservados_otras_carpetas > 0
        else ""
    )
    registrar_log_auditoria(
        "✅",
        "ESCANEO",
        (
            f"Escaneo finalizado en {duracion_escaneo:.2f}s | PDFs: {contadores['total_pdfs']:,} "
            f"(Nuevos: {contadores['total_nuevos']:,}, Actualizados: {contadores['total_actualizados']:,}, "
            f"Sin cambios: {contadores['total_sin_cambios']:,}){detalle_otras} | "
            f"Carpetas vacías detectadas: {contadores['total_carpetas_vacias_detectadas']:,} "
            f"(Eliminadas: {contadores['total_carpetas_vacias_eliminadas']:,})."
        ),
        callback_log,
    )

    return construir_respuesta_auditoria(
        "S",
        True,
        f"Escaneo completado: {contadores['total_pdfs']:,} archivos PDF procesados.",
        {
            "registros_pdfs": registros_pdfs,
            "total_pdfs": contadores["total_pdfs"],
            "total_nuevos": contadores["total_nuevos"],
            "total_actualizados": contadores["total_actualizados"],
            "total_sin_cambios": contadores["total_sin_cambios"],
            "total_retirados": total_retirados,
            "total_conservados_otras_carpetas": total_conservados_otras_carpetas,
            "total_registros_excel": len(registros_pdfs),
            "total_carpetas_recorridas": contadores["total_carpetas_recorridas"],
            "total_carpetas_vacias_detectadas": contadores["total_carpetas_vacias_detectadas"],
            "total_carpetas_vacias_eliminadas": contadores["total_carpetas_vacias_eliminadas"],
            "total_errores_acceso": contadores["total_errores_acceso"],
            "errores_muestra": errores_muestra,
            "duracion_escaneo_segundos": duracion_escaneo,
        },
    )


def _crear_hoja_inventario_estilizada(
    libro_trabajo: openpyxl.Workbook,
    nombre_hoja: str,
):
    """
    Crea una hoja write_only configurada con encabezados institucionales ZQL SafeFlow,
    anchos de columna óptimos e inmovilización de fila superior.

    Recibe:
        libro_trabajo (openpyxl.Workbook): Libro en modo write_only=True.
        nombre_hoja (str): Nombre asignado a la hoja de cálculo.

    Devuelve:
        Worksheet: Hoja lista para recibir tuplas de datos vía append().
    """
    hoja = libro_trabajo.create_sheet(title=nombre_hoja)
    hoja.freeze_panes = "A2"
    hoja.column_dimensions["A"].width = 30
    hoja.column_dimensions["B"].width = 88
    hoja.column_dimensions["C"].width = 22
    hoja.column_dimensions["D"].width = 18

    relleno_encabezado = PatternFill(
        fill_type="solid",
        fgColor=COLOR_ENCABEZADO_TEAL,
    )
    fuente_encabezado = Font(
        name="Segoe UI",
        size=10,
        bold=True,
        color=COLOR_TEXTO_ENCABEZADO_BLANCO,
    )
    alineacion_encabezado = Alignment(horizontal="left", vertical="center")

    fila_encabezado = []
    for nombre_columna in COLUMNAS_INVENTARIO:
        celda_titulo = WriteOnlyCell(hoja, value=nombre_columna)
        celda_titulo.fill = relleno_encabezado
        celda_titulo.font = fuente_encabezado
        celda_titulo.alignment = alineacion_encabezado
        fila_encabezado.append(celda_titulo)

    hoja.append(fila_encabezado)
    return hoja


def guardar_inventario_remisiones_excel(
    ruta_archivo_excel: str,
    registros_pdfs: list,
    callback_progreso: Optional[Callable[[dict], None]] = None,
    callback_log: Optional[Callable[[str], None]] = None,
    evento_cancelar: Optional[threading.Event] = None,
) -> dict:
    """
    Escribe el archivo Excel maestro de forma atómica y optimizada para +160,000 filas
    mediante openpyxl en modo streaming (write_only=True) para minimizar RAM y tiempo.

    Recibe:
        ruta_archivo_excel (str): Ruta final del archivo inventario_remisiones_escaneadas.xlsx.
        registros_pdfs (list[tuple]): Tuplas (remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo).
        callback_progreso (Callable | None): Callback opcional de avance para la UI.
        callback_log (Callable | None): Callback opcional de trazabilidad.
        evento_cancelar (threading.Event | None): Bandera opcional de cancelación cooperativa.

    Devuelve:
        dict: Respuesta BAPIRET2 con la ruta generada, total de filas escritas y duración.
    """
    tiempo_inicio = time.monotonic()
    total_registros = len(registros_pdfs)

    registrar_log_auditoria(
        "💾",
        "EXCEL",
        f"Generando '{NOMBRE_ARCHIVO_INVENTARIO}' con {total_registros:,} registros (modo streaming)...",
        callback_log,
    )

    if callback_progreso is not None:
        callback_progreso(
            {
                "fase": "guardando_excel",
                "porcentaje_guardado": 0,
                "mensaje_estado": f"Escribiendo Excel ({total_registros:,} filas)...",
            }
        )

    # Ordenar colocando primero Nuevo y Actualizado para facilitar cruce operativo inmediato
    registros_pdfs.sort(
        key=lambda registro: (
            PRIORIDAD_ORDEN_ESTATUS.get(registro[3], 9),
            registro[1].lower(),
        )
    )

    directorio_destino = os.path.dirname(ruta_archivo_excel)
    ruta_temporal_excel = os.path.join(
        directorio_destino,
        f"{PREFIJO_TEMPORAL_INVENTARIO}{os.getpid()}_{time.time_ns()}.xlsx",
    )
    ruta_destino_dir_so = aplicar_prefijo_ruta_larga_windows(directorio_destino)
    ruta_temporal_so = aplicar_prefijo_ruta_larga_windows(ruta_temporal_excel)
    ruta_final_so = aplicar_prefijo_ruta_larga_windows(ruta_archivo_excel)

    instante_ultimo_reporte = time.monotonic()

    try:
        if directorio_destino and not os.path.exists(ruta_destino_dir_so):
            os.makedirs(ruta_destino_dir_so, exist_ok=True)

        libro_salida = openpyxl.Workbook(write_only=True)
        numero_hoja = 1
        filas_en_hoja_actual = 0
        hoja_activa = _crear_hoja_inventario_estilizada(libro_salida, NOMBRE_HOJA_INVENTARIO)

        for indice_fila, (remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo) in enumerate(
            registros_pdfs,
            start=1,
        ):
            if evento_cancelar is not None and evento_cancelar.is_set():
                return construir_respuesta_auditoria(
                    "W",
                    False,
                    "Escritura del archivo Excel cancelada por el usuario. El inventario previo se conservó intacto.",
                    {"cancelado": True},
                )

            if filas_en_hoja_actual >= MAX_FILAS_POR_HOJA_EXCEL:
                hoja_activa.auto_filter.ref = f"A1:D{filas_en_hoja_actual + 1}"
                numero_hoja += 1
                filas_en_hoja_actual = 0
                hoja_activa = _crear_hoja_inventario_estilizada(
                    libro_salida,
                    f"{NOMBRE_HOJA_INVENTARIO}_{numero_hoja}",
                )

            hoja_activa.append(
                (
                    sanear_texto_excel(remision),
                    sanear_texto_excel(ruta_ubicacion),
                    fecha_modificacion,
                    estatus_escaneo,
                )
            )
            filas_en_hoja_actual += 1

            ahora = time.monotonic()
            if (
                callback_progreso is not None
                and total_registros > 0
                and (ahora - instante_ultimo_reporte) >= INTERVALO_PROGRESO_SEGUNDOS
            ):
                instante_ultimo_reporte = ahora
                porcentaje = min(99, int((indice_fila * 100) / total_registros))
                callback_progreso(
                    {
                        "fase": "guardando_excel",
                        "porcentaje_guardado": porcentaje,
                        "mensaje_estado": (
                            f"Escribiendo Excel: {indice_fila:,} / {total_registros:,} filas ({porcentaje}%)..."
                        ),
                    }
                )

        hoja_activa.auto_filter.ref = f"A1:D{filas_en_hoja_actual + 1}"

        if callback_progreso is not None:
            callback_progreso(
                {
                    "fase": "guardando_excel",
                    "porcentaje_guardado": 99,
                    "mensaje_estado": "Finalizando compresión y guardado en disco...",
                }
            )

        libro_salida.save(ruta_temporal_so)

        # Reintentos breves ante bloqueos transitorios del indexador o antivirus en Windows
        ultimo_error_permiso = None
        for intento in range(5):
            try:
                os.replace(ruta_temporal_so, ruta_final_so)
                ultimo_error_permiso = None
                break
            except PermissionError as exc_permiso:
                ultimo_error_permiso = exc_permiso
                if intento < 4:
                    time.sleep(0.25)

        if ultimo_error_permiso is not None:
            raise ultimo_error_permiso

        duracion_guardado = round(time.monotonic() - tiempo_inicio, 2)
        registrar_log_auditoria(
            "✅",
            "EXCEL",
            f"Archivo guardado correctamente en {duracion_guardado:.2f}s: {ruta_archivo_excel}",
            callback_log,
        )

        return construir_respuesta_auditoria(
            "S",
            True,
            f"Inventario guardado exitosamente con {total_registros:,} registros.",
            {
                "ruta_excel": ruta_archivo_excel,
                "total_filas_escritas": total_registros,
                "duracion_guardado_segundos": duracion_guardado,
            },
        )
    except PermissionError:
        mensaje_error = (
            f"No se pudo reemplazar '{NOMBRE_ARCHIVO_INVENTARIO}' porque está abierto en Microsoft Excel "
            "o sin permisos de escritura."
        )
        registrar_log_auditoria("❌", "EXCEL", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    except OSError as exc:
        mensaje_error = f"Error de escritura en disco al guardar el Excel: {exc}"
        registrar_log_auditoria("❌", "EXCEL", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    except Exception as exc:
        mensaje_error = f"Error inesperado al generar el archivo Excel: {exc}"
        registrar_log_auditoria("❌", "EXCEL", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    finally:
        if os.path.exists(ruta_temporal_so):
            try:
                os.remove(ruta_temporal_so)
            except OSError:
                pass


def ejecutar_auditoria_remisiones(
    ruta_raiz: str,
    eliminar_carpetas_vacias: bool = False,
    ruta_carpeta_destino: Optional[str] = None,
    callback_progreso: Optional[Callable[[dict], None]] = None,
    callback_log: Optional[Callable[[str], None]] = None,
    evento_cancelar: Optional[threading.Event] = None,
) -> dict:
    """
    Orquesta el flujo completo de auditoría incremental de remisiones PDF:
    1. Valida carpeta raíz, carpeta destino (Descargas por defecto) y disponibilidad del Excel maestro.
    2. Carga el inventario previo (si existe) para deduplicación por ruta y fecha de modificación.
    3. Escanea recursivamente con os.scandir() sin descargar archivos de la nube.
    4. Detecta y opcionalmente elimina subcarpetas vacías (bottom-up).
    5. Genera o actualiza inventario_remisiones_escaneadas.xlsx en la carpeta destino (Descargas por defecto).

    Recibe:
        ruta_raiz (str): Carpeta raíz seleccionada para auditar.
        eliminar_carpetas_vacias (bool): True para borrar carpetas vacías; False (por defecto) solo reporta.
        ruta_carpeta_destino (str | None): Carpeta donde guardar el Excel maestro (por defecto Descargas).
        callback_progreso (Callable | None): Callback para reportar avance a la interfaz gráfica.
        callback_log (Callable | None): Callback para enviar bitácora a la interfaz gráfica.
        evento_cancelar (threading.Event | None): Señal opcional para cancelar la ejecución.

    Devuelve:
        dict: Respuesta estándar BAPIRET2 con todas las métricas del proceso en 'data'.
    """
    tiempo_inicio_total = time.monotonic()

    if not ruta_raiz or not os.path.isdir(aplicar_prefijo_ruta_larga_windows(os.path.abspath(ruta_raiz))):
        mensaje_error = "Debe seleccionar una carpeta raíz válida y accesible."
        registrar_log_auditoria("❌", "AUDITORÍA", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)

    ruta_raiz_absoluta = os.path.normpath(os.path.abspath(ruta_raiz))
    carpeta_destino_objetivo = (
        os.path.normpath(os.path.abspath(ruta_carpeta_destino))
        if ruta_carpeta_destino
        else obtener_ruta_carpeta_descargas()
    )
    ruta_archivo_excel = os.path.join(carpeta_destino_objetivo, NOMBRE_ARCHIVO_INVENTARIO)

    # 1. Validar que el Excel maestro (si existe) no esté bloqueado por Excel abierto
    validacion_archivo = verificar_archivo_excel_disponible(ruta_archivo_excel)
    if not validacion_archivo["success"]:
        registrar_log_auditoria("❌", "AUDITORÍA", validacion_archivo["message"], callback_log)
        return validacion_archivo

    # 2. Cargar inventario previo si existe
    resultado_previo = cargar_inventario_previo_excel(
        ruta_archivo_excel=ruta_archivo_excel,
        callback_log=callback_log,
        callback_progreso=callback_progreso,
        evento_cancelar=evento_cancelar,
    )
    if not resultado_previo["success"]:
        return resultado_previo

    datos_previos = resultado_previo["data"]
    registros_previos = datos_previos["registros_previos"]
    existe_previo = datos_previos["existe_previo"]
    total_registros_previos = datos_previos["total_registros_previos"]

    # 3. Escanear árbol de carpetas sin descargar archivos de la nube
    resultado_escaneo = escanear_directorio_remisiones(
        ruta_raiz=ruta_raiz_absoluta,
        registros_previos=registros_previos,
        eliminar_carpetas_vacias=eliminar_carpetas_vacias,
        callback_progreso=callback_progreso,
        callback_log=callback_log,
        evento_cancelar=evento_cancelar,
    )

    # Liberar índice previo inmediatamente para mantener bajo consumo de memoria
    registros_previos.clear()
    del registros_previos

    if not resultado_escaneo["success"]:
        return resultado_escaneo

    datos_escaneo = resultado_escaneo["data"]
    registros_pdfs = datos_escaneo["registros_pdfs"]

    # 4. Guardar Excel maestro en modo streaming y escritura atómica
    resultado_excel = guardar_inventario_remisiones_excel(
        ruta_archivo_excel=ruta_archivo_excel,
        registros_pdfs=registros_pdfs,
        callback_progreso=callback_progreso,
        callback_log=callback_log,
        evento_cancelar=evento_cancelar,
    )

    if resultado_excel["success"]:
        _actualizar_cache_indice_busqueda(ruta_archivo_excel, registros_pdfs)

    # Liberar lista de registros tras guardar y actualizar caché de búsqueda
    registros_pdfs.clear()
    del registros_pdfs

    if not resultado_excel["success"]:
        return resultado_excel

    datos_excel = resultado_excel["data"]
    duracion_total = round(time.monotonic() - tiempo_inicio_total, 2)

    resumen_final = {
        "ruta_raiz": ruta_raiz_absoluta,
        "ruta_carpeta_destino": carpeta_destino_objetivo,
        "ruta_excel": datos_excel["ruta_excel"],
        "existe_inventario_previo": existe_previo,
        "total_registros_previos": total_registros_previos,
        "total_pdfs": datos_escaneo["total_pdfs"],
        "total_nuevos": datos_escaneo["total_nuevos"],
        "total_actualizados": datos_escaneo["total_actualizados"],
        "total_sin_cambios": datos_escaneo["total_sin_cambios"],
        "total_retirados": datos_escaneo["total_retirados"],
        "total_conservados_otras_carpetas": datos_escaneo["total_conservados_otras_carpetas"],
        "total_registros_excel": datos_escaneo["total_registros_excel"],
        "total_carpetas_recorridas": datos_escaneo["total_carpetas_recorridas"],
        "total_carpetas_vacias_detectadas": datos_escaneo["total_carpetas_vacias_detectadas"],
        "total_carpetas_vacias_eliminadas": datos_escaneo["total_carpetas_vacias_eliminadas"],
        "eliminar_carpetas_vacias_aplicado": bool(eliminar_carpetas_vacias),
        "total_errores_acceso": datos_escaneo["total_errores_acceso"],
        "errores_muestra": datos_escaneo["errores_muestra"],
        "duracion_escaneo_segundos": datos_escaneo["duracion_escaneo_segundos"],
        "duracion_guardado_segundos": datos_excel["duracion_guardado_segundos"],
        "duracion_total_segundos": duracion_total,
    }

    if datos_escaneo["total_errores_acceso"] > 0:
        tipo_final = "W"
        mensaje_final = (
            f"Auditoría finalizada con {datos_escaneo['total_errores_acceso']:,} aviso(s) de acceso. "
            f"PDFs procesados: {datos_escaneo['total_pdfs']:,}."
        )
    else:
        tipo_final = "S"
        mensaje_final = (
            f"Auditoría completada exitosamente en {duracion_total:.2f}s. "
            f"PDFs procesados: {datos_escaneo['total_pdfs']:,}."
        )

    registrar_log_auditoria("✅", "AUDITORÍA", mensaje_final, callback_log)
    return construir_respuesta_auditoria(tipo_final, True, mensaje_final, resumen_final)


def _obtener_firma_archivo_excel(ruta_archivo_excel: str) -> Optional[tuple]:
    """
    Obtiene una firma ligera (st_mtime_ns, st_size) del archivo Excel para validar la vigencia del caché.

    Recibe:
        ruta_archivo_excel (str): Ruta completa del archivo Excel maestro.

    Devuelve:
        tuple | None: Tupla (st_mtime_ns, st_size) o None si el archivo no existe.
    """
    ruta_acceso_so = aplicar_prefijo_ruta_larga_windows(ruta_archivo_excel)
    try:
        estadistica = os.stat(ruta_acceso_so)
        return (estadistica.st_mtime_ns, estadistica.st_size)
    except OSError:
        return None


def calcular_resumen_indice_remisiones(
    registros_indexados: list,
    ruta_archivo_excel: str,
) -> dict:
    """
    Calcula métricas resumidas (totales por estatus, carpetas únicas y raíz común inferida)
    a partir de los registros indexados en memoria del archivo Excel maestro.

    Recibe:
        registros_indexados (list[tuple]): Tuplas (remision_lower, remision, ruta_ubicacion,
            fecha_modificacion, estatus_escaneo).
        ruta_archivo_excel (str): Ruta al archivo Excel maestro en disco.

    Devuelve:
        dict: Diccionario con total_pdfs, total_nuevos, total_actualizados, total_sin_cambios,
            total_carpetas_con_pdf, ruta_raiz_inferida y fecha_actualizacion_excel.
    """
    total_nuevos = 0
    total_actualizados = 0
    total_sin_cambios = 0
    carpetas_unicas = set()

    for _, _, ruta_ubicacion, _, estatus_escaneo in registros_indexados:
        if estatus_escaneo == ESTATUS_NUEVO:
            total_nuevos += 1
        elif estatus_escaneo == ESTATUS_ACTUALIZADO:
            total_actualizados += 1
        else:
            total_sin_cambios += 1

        carpeta_padre = os.path.dirname(ruta_ubicacion)
        if carpeta_padre:
            carpetas_unicas.add(carpeta_padre)

    ruta_raiz_inferida = ""
    if carpetas_unicas:
        try:
            ruta_raiz_inferida = os.path.commonpath(list(carpetas_unicas))
        except ValueError:
            ruta_raiz_inferida = ""

    fecha_actualizacion_excel = ""
    try:
        ruta_so = aplicar_prefijo_ruta_larga_windows(ruta_archivo_excel)
        fecha_actualizacion_excel = datetime.fromtimestamp(
            os.stat(ruta_so).st_mtime
        ).strftime("%Y-%m-%d %H:%M")
    except OSError:
        fecha_actualizacion_excel = ""

    return {
        "total_pdfs": len(registros_indexados),
        "total_nuevos": total_nuevos,
        "total_actualizados": total_actualizados,
        "total_sin_cambios": total_sin_cambios,
        "total_carpetas_con_pdf": len(carpetas_unicas),
        "ruta_raiz_inferida": ruta_raiz_inferida,
        "fecha_actualizacion_excel": fecha_actualizacion_excel,
    }


def _actualizar_cache_indice_busqueda(ruta_archivo_excel: str, registros_crudos: list):
    """
    Actualiza en memoria el índice ordenado de búsqueda y su resumen de métricas
    a partir de tuplas de inventario.

    Recibe:
        ruta_archivo_excel (str): Ruta del archivo Excel maestro al que pertenece el índice.
        registros_crudos (list[tuple]): Tuplas (remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo).

    Devuelve:
        None.
    """
    firma_actual = _obtener_firma_archivo_excel(ruta_archivo_excel)
    ruta_clave_excel = normalizar_ruta_clave(ruta_archivo_excel)

    indice_ordenado = [
        (
            str(remision or "").strip().lower(),
            str(remision or "").strip(),
            str(ruta_ubicacion or "").strip(),
            str(fecha_modificacion or "").strip(),
            str(estatus_escaneo or "").strip(),
        )
        for remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo in registros_crudos
    ]
    indice_ordenado.sort(key=lambda registro: (registro[0], registro[2].lower()))
    resumen_estadisticas = calcular_resumen_indice_remisiones(
        indice_ordenado,
        ruta_archivo_excel,
    )

    with _CANDADO_CACHE_BUSQUEDA:
        _CACHE_INDICE_BUSQUEDA["ruta_clave"] = ruta_clave_excel
        _CACHE_INDICE_BUSQUEDA["firma_archivo"] = firma_actual
        _CACHE_INDICE_BUSQUEDA["registros"] = indice_ordenado
        _CACHE_INDICE_BUSQUEDA["resumen"] = resumen_estadisticas


def invalidar_cache_busqueda_remisiones():
    """
    Limpia el índice en memoria del buscador de remisiones para forzar una recarga limpia.

    Recibe:
        Ninguno.

    Devuelve:
        None.
    """
    with _CANDADO_CACHE_BUSQUEDA:
        _CACHE_INDICE_BUSQUEDA["ruta_clave"] = ""
        _CACHE_INDICE_BUSQUEDA["firma_archivo"] = None
        _CACHE_INDICE_BUSQUEDA["registros"] = []
        _CACHE_INDICE_BUSQUEDA["resumen"] = {}


def cargar_indice_busqueda_remisiones(
    ruta_archivo_excel: str,
    forzar_recarga: bool = False,
    callback_log: Optional[Callable[[str], None]] = None,
    evento_cancelar: Optional[threading.Event] = None,
) -> dict:
    """
    Carga en memoria (en modo read_only) el índice ordenado de remisiones desde el Excel maestro
    para ejecutar búsquedas instantáneas sobre +160,000 registros sin releer el archivo en cada consulta.

    Recibe:
        ruta_archivo_excel (str): Ruta completa a inventario_remisiones_escaneadas.xlsx.
        forzar_recarga (bool): Si es True, ignora el caché y vuelve a leer el archivo Excel.
        callback_log (Callable | None): Función opcional para emitir logs trazables.
        evento_cancelar (threading.Event | None): Bandera opcional para cancelar la carga limpiamente.

    Devuelve:
        dict: Respuesta BAPIRET2 con total_registros, desde_cache, ruta_excel y métricas KPI en 'data'.
    """
    ruta_limpia = os.path.normpath(os.path.abspath(ruta_archivo_excel))
    firma_actual = _obtener_firma_archivo_excel(ruta_limpia)
    if firma_actual is None:
        return construir_respuesta_auditoria(
            "W",
            False,
            "Aún no existe un inventario generado. Ejecute primero una revisión de archivos.",
            {
                "existe_inventario": False,
                "ruta_excel": ruta_limpia,
                "total_registros": 0,
            },
        )

    ruta_clave_excel = normalizar_ruta_clave(ruta_limpia)
    with _CANDADO_CACHE_BUSQUEDA:
        if (
            not forzar_recarga
            and _CACHE_INDICE_BUSQUEDA["ruta_clave"] == ruta_clave_excel
            and _CACHE_INDICE_BUSQUEDA["firma_archivo"] == firma_actual
            and _CACHE_INDICE_BUSQUEDA["registros"] is not None
        ):
            total_en_cache = len(_CACHE_INDICE_BUSQUEDA["registros"])
            resumen_cache = dict(_CACHE_INDICE_BUSQUEDA.get("resumen") or {})
            return construir_respuesta_auditoria(
                "S",
                True,
                f"Índice de búsqueda listo ({total_en_cache:,} remisiones).",
                {
                    "existe_inventario": True,
                    "desde_cache": True,
                    "ruta_excel": ruta_limpia,
                    "total_registros": total_en_cache,
                    "duracion_segundos": 0.0,
                    **resumen_cache,
                },
            )

    tiempo_inicio = time.monotonic()
    registrar_log_auditoria(
        "🔄",
        "BUSCADOR",
        f"Indexando inventario de remisiones desde '{ruta_limpia}'...",
        callback_log,
    )

    ruta_acceso_so = aplicar_prefijo_ruta_larga_windows(ruta_limpia)
    libro_trabajo = None
    registros_indexados = []

    try:
        libro_trabajo = openpyxl.load_workbook(
            ruta_acceso_so,
            read_only=True,
            data_only=True,
        )

        for nombre_hoja in libro_trabajo.sheetnames:
            hoja_actual = libro_trabajo[nombre_hoja]
            iterador_filas = hoja_actual.iter_rows(values_only=True)

            encabezado = next(iterador_filas, None)
            if not encabezado:
                continue

            mapa_columnas = {
                str(celda or "").strip().lower(): indice
                for indice, celda in enumerate(encabezado)
            }

            indice_remision = mapa_columnas.get("remision")
            indice_ruta = mapa_columnas.get("ruta_ubicacion")
            indice_fecha = mapa_columnas.get("fecha_modificacion")
            indice_estatus = mapa_columnas.get("estatus_escaneo")

            if indice_remision is None or indice_ruta is None:
                continue

            indice_obligatorio_max = max(indice_remision, indice_ruta)

            for fila in iterador_filas:
                if evento_cancelar is not None and evento_cancelar.is_set():
                    return construir_respuesta_auditoria(
                        "W",
                        False,
                        "Precarga del inventario cancelada.",
                        {"cancelado": True},
                    )
                if fila is None or len(fila) <= indice_obligatorio_max:
                    continue

                remision_texto = str(fila[indice_remision] or "").strip()
                ruta_texto = limpiar_prefijo_ruta_larga_windows(str(fila[indice_ruta] or "").strip())
                if not remision_texto or not ruta_texto:
                    continue

                fecha_texto = (
                    normalizar_valor_fecha_celda(fila[indice_fecha])
                    if indice_fecha is not None and len(fila) > indice_fecha
                    else ""
                )
                estatus_texto = (
                    str(fila[indice_estatus] or "").strip()
                    if indice_estatus is not None and len(fila) > indice_estatus
                    else ""
                )

                registros_indexados.append(
                    (
                        remision_texto.lower(),
                        remision_texto,
                        ruta_texto,
                        fecha_texto,
                        estatus_texto,
                    )
                )

        registros_indexados.sort(key=lambda registro: (registro[0], registro[2].lower()))
        resumen_estadisticas = calcular_resumen_indice_remisiones(
            registros_indexados,
            ruta_limpia,
        )

        with _CANDADO_CACHE_BUSQUEDA:
            _CACHE_INDICE_BUSQUEDA["ruta_clave"] = ruta_clave_excel
            _CACHE_INDICE_BUSQUEDA["firma_archivo"] = firma_actual
            _CACHE_INDICE_BUSQUEDA["registros"] = registros_indexados
            _CACHE_INDICE_BUSQUEDA["resumen"] = resumen_estadisticas

        duracion = round(time.monotonic() - tiempo_inicio, 2)
        total_indexados = len(registros_indexados)
        registrar_log_auditoria(
            "✅",
            "BUSCADOR",
            f"Índice cargado en {duracion:.2f}s: {total_indexados:,} remisiones disponibles para búsqueda.",
            callback_log,
        )
        return construir_respuesta_auditoria(
            "S",
            True,
            f"Índice cargado correctamente ({total_indexados:,} remisiones).",
            {
                "existe_inventario": True,
                "desde_cache": False,
                "ruta_excel": ruta_limpia,
                "total_registros": total_indexados,
                "duracion_segundos": duracion,
                **resumen_estadisticas,
            },
        )
    except PermissionError:
        mensaje_error = (
            f"No se pudo leer '{NOMBRE_ARCHIVO_INVENTARIO}' para buscar porque está bloqueado por otro programa."
        )
        registrar_log_auditoria("❌", "BUSCADOR", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    except (zipfile.BadZipFile, InvalidFileException) as exc:
        mensaje_error = f"El archivo de inventario no es un Excel válido: {exc}"
        registrar_log_auditoria("❌", "BUSCADOR", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    except Exception as exc:
        mensaje_error = f"Error inesperado al cargar el índice de búsqueda: {exc}"
        registrar_log_auditoria("❌", "BUSCADOR", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, None)
    finally:
        if libro_trabajo is not None:
            try:
                libro_trabajo.close()
            except Exception:
                pass


def buscar_remisiones_en_inventario(
    termino_busqueda: str,
    ruta_archivo_excel: str,
    limite_resultados: int = LIMITE_RESULTADOS_BUSQUEDA,
    callback_log: Optional[Callable[[str], None]] = None,
) -> dict:
    """
    Filtra la columna 'remision' del inventario cargado devolviendo como máximo 'limite_resultados'
    coincidencias (10 por defecto), priorizando coincidencia exacta, prefijo y subcadena.

    Recibe:
        termino_busqueda (str): Número o fragmento de remisión ingresado por el usuario.
        ruta_archivo_excel (str): Ruta al archivo inventario_remisiones_escaneadas.xlsx.
        limite_resultados (int): Cantidad máxima de coincidencias devueltas (10 por defecto).
        callback_log (Callable | None): Función opcional para registrar trazabilidad.

    Devuelve:
        dict: Respuesta BAPIRET2 con 'data' conteniendo:
            - termino_busqueda (str)
            - resultados (list[dict]): Hasta limite_resultados registros coincidentes
            - total_mostrados (int)
            - total_coincidencias (int)
            - total_inventario (int)
            - limite_resultados (int)
            - duracion_ms (float)
    """
    termino_limpio = str(termino_busqueda or "").strip()
    if not termino_limpio:
        return construir_respuesta_auditoria(
            "W",
            False,
            "Ingrese un número de remisión para realizar la búsqueda.",
            None,
        )

    limite_seguro = max(1, int(limite_resultados))

    resultado_indice = cargar_indice_busqueda_remisiones(
        ruta_archivo_excel=ruta_archivo_excel,
        forzar_recarga=False,
        callback_log=callback_log,
    )
    if not resultado_indice["success"]:
        return resultado_indice

    tiempo_inicio = time.perf_counter()
    termino_minusculas = termino_limpio.lower()
    if termino_minusculas.endswith(".pdf") and len(termino_minusculas) > 4:
        termino_minusculas = termino_minusculas[:-4].strip()

    with _CANDADO_CACHE_BUSQUEDA:
        registros_en_memoria = list(_CACHE_INDICE_BUSQUEDA["registros"])

    coincidencias_exactas = []
    coincidencias_prefijo = []
    coincidencias_contenidas = []
    total_coincidencias = 0

    for remision_lower, remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo in registros_en_memoria:
        if termino_minusculas not in remision_lower:
            continue

        total_coincidencias += 1

        if remision_lower == termino_minusculas:
            if len(coincidencias_exactas) < limite_seguro:
                coincidencias_exactas.append(
                    (remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo)
                )
        elif remision_lower.startswith(termino_minusculas):
            if len(coincidencias_prefijo) < limite_seguro:
                coincidencias_prefijo.append(
                    (remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo)
                )
        else:
            if len(coincidencias_contenidas) < limite_seguro:
                coincidencias_contenidas.append(
                    (remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo)
                )

    seleccion_priorizada = (
        coincidencias_exactas + coincidencias_prefijo + coincidencias_contenidas
    )[:limite_seguro]

    resultados_formateados = [
        {
            "remision": remision,
            "ruta_ubicacion": ruta_ubicacion,
            "fecha_modificacion": fecha_modificacion,
            "estatus_escaneo": estatus_escaneo,
        }
        for remision, ruta_ubicacion, fecha_modificacion, estatus_escaneo in seleccion_priorizada
    ]

    duracion_ms = round((time.perf_counter() - tiempo_inicio) * 1000.0, 2)
    total_mostrados = len(resultados_formateados)
    total_inventario = len(registros_en_memoria)

    if total_coincidencias == 0:
        mensaje_resultado = f"No se encontraron remisiones coincidentes con '{termino_limpio}'."
        tipo_resultado = "W"
    elif total_coincidencias > total_mostrados:
        mensaje_resultado = (
            f"Mostrando las primeras {total_mostrados} de {total_coincidencias:,} coincidencias "
            f"para '{termino_limpio}' ({duracion_ms:.1f} ms)."
        )
        tipo_resultado = "S"
    else:
        mensaje_resultado = (
            f"Se encontraron {total_mostrados} coincidencia(s) para '{termino_limpio}' "
            f"({duracion_ms:.1f} ms)."
        )
        tipo_resultado = "S"

    registrar_log_auditoria(
        "ℹ️",
        "BUSCADOR",
        f"Búsqueda '{termino_limpio}': {total_mostrados} mostradas de {total_coincidencias:,} total ({duracion_ms:.1f} ms).",
        callback_log,
    )

    return construir_respuesta_auditoria(
        tipo_resultado,
        True,
        mensaje_resultado,
        {
            "termino_busqueda": termino_limpio,
            "resultados": resultados_formateados,
            "total_mostrados": total_mostrados,
            "total_coincidencias": total_coincidencias,
            "total_inventario": total_inventario,
            "limite_resultados": limite_seguro,
            "duracion_ms": duracion_ms,
        },
    )


def obtener_ruta_corta_windows(ruta_archivo: str) -> str:
    """
    Convierte una ruta extensa de Windows a formato corto 8.3 cuando existe,
    permitiendo que visores externos como Adobe o Edge abran archivos en rutas > 260 caracteres.

    Recibe:
        ruta_archivo (str): Ruta completa del archivo PDF.

    Devuelve:
        str: Ruta corta 8.3 si Windows pudo resolverla, o la ruta limpia original.
    """
    if os.name != "nt":
        return ruta_archivo
    try:
        ruta_extendida = aplicar_prefijo_ruta_larga_windows(os.path.abspath(ruta_archivo))
        longitud_requerida = ctypes.windll.kernel32.GetShortPathNameW(ruta_extendida, None, 0)
        if longitud_requerida > 0:
            buffer_ruta = ctypes.create_unicode_buffer(longitud_requerida)
            ctypes.windll.kernel32.GetShortPathNameW(
                ruta_extendida,
                buffer_ruta,
                longitud_requerida,
            )
            ruta_corta = limpiar_prefijo_ruta_larga_windows(buffer_ruta.value)
            if ruta_corta:
                return ruta_corta
    except Exception:
        pass
    return ruta_archivo


def abrir_archivo_pdf_sistema(
    ruta_pdf: str,
    callback_log: Optional[Callable[[str], None]] = None,
) -> dict:
    """
    Abre el archivo PDF indicado utilizando el programa predeterminado de Windows
    con soporte de respaldo para rutas largas (> 260 caracteres).

    Recibe:
        ruta_pdf (str): Ruta completa del archivo PDF a abrir.
        callback_log (Callable | None): Función opcional para registrar el evento en bitácora.

    Devuelve:
        dict: Respuesta estándar BAPIRET2 indicando si el PDF fue enviado al visor del sistema.
    """
    ruta_limpia = limpiar_prefijo_ruta_larga_windows(str(ruta_pdf or "").strip())
    if not ruta_limpia:
        return construir_respuesta_auditoria(
            "E",
            False,
            "La ruta del archivo PDF está vacía.",
            None,
        )

    ruta_verificacion_so = aplicar_prefijo_ruta_larga_windows(ruta_limpia)
    if not os.path.isfile(ruta_verificacion_so):
        mensaje_error = f"El archivo PDF ya no existe en la ubicación registrada:\n{ruta_limpia}"
        registrar_log_auditoria("⚠️", "VISOR PDF", mensaje_error.replace("\n", " "), callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, {"ruta_pdf": ruta_limpia})

    try:
        os.startfile(ruta_limpia)
        registrar_log_auditoria("ℹ️", "VISOR PDF", f"Abriendo PDF: {ruta_limpia}", callback_log)
        return construir_respuesta_auditoria(
            "S",
            True,
            "Archivo PDF enviado al visor predeterminado.",
            {"ruta_pdf": ruta_limpia},
        )
    except OSError as exc_inicial:
        # Respaldo con ruta corta 8.3 para archivos en rutas profundas de OneDrive (>260 chars)
        ruta_corta = obtener_ruta_corta_windows(ruta_limpia)
        if ruta_corta and ruta_corta != ruta_limpia:
            try:
                os.startfile(ruta_corta)
                registrar_log_auditoria(
                    "ℹ️",
                    "VISOR PDF",
                    f"Abriendo PDF (ruta corta): {ruta_limpia}",
                    callback_log,
                )
                return construir_respuesta_auditoria(
                    "S",
                    True,
                    "Archivo PDF enviado al visor predeterminado.",
                    {"ruta_pdf": ruta_limpia},
                )
            except OSError as exc_respaldo:
                mensaje_error = f"No fue posible abrir el archivo PDF: {exc_respaldo}"
                registrar_log_auditoria("❌", "VISOR PDF", mensaje_error, callback_log)
                return construir_respuesta_auditoria("E", False, mensaje_error, {"ruta_pdf": ruta_limpia})

        mensaje_error = f"No fue posible abrir el archivo PDF: {exc_inicial}"
        registrar_log_auditoria("❌", "VISOR PDF", mensaje_error, callback_log)
        return construir_respuesta_auditoria("E", False, mensaje_error, {"ruta_pdf": ruta_limpia})
