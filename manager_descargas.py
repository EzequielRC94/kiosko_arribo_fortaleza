# manager_descargas.py
import os
import time
import unicodedata
from datetime import datetime, timedelta
from typing import Callable, Optional

from manager_sap import SAPManager
from parquets import (
    actualizar_parquets_operativos as ejecutar_parquets_operativos,
    actualizar_todos_catalogos_parquet,
    obtener_rutas_transaccion,
)


CATALOGOS_ESTATICOS = (
    "catalogo_centros",
    "catalogo_materiales",
    "catalogo_fechas",
    "catalogo_lineas_transporte",
)


def construir_respuesta_descargas(
    tipo: str,
    exito: bool,
    mensaje: str,
    datos=None,
) -> dict:
    """
    Construye un diccionario estándar estilo BAPIRET2 para ZQL SafeFlow.

    Recibe:
        tipo (str): 'S' (éxito), 'W' (advertencia) o 'E' (error crítico).
        exito (bool): Resultado booleano directo.
        mensaje (str): Mensaje claro y listo para la UI.
        datos (dict | list | None): Payload estructurado de datos.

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


def registrar_log_descargas(
    emoji: str,
    contexto: str,
    mensaje: str,
    callback_log: Optional[Callable[[str], None]] = None,
) -> str:
    """
    Imprime un mensaje trazable en consola con formato 'emoji [HH:MM:SS] [contexto] mensaje'
    y opcionalmente lo reenvía a un callback de interfaz gráfica.

    Recibe:
        emoji (str): Emoji descriptivo del catálogo de trazabilidad.
        contexto (str): Etiqueta del módulo o transacción.
        mensaje (str): Descripción concisa del evento.
        callback_log (Callable | None): Función opcional para emitir el log a la UI.

    Devuelve:
        str: Línea formateada que se imprimió en consola.
    """
    hora_actual = datetime.now().strftime("%H:%M:%S")
    linea = f"{emoji} [{hora_actual}] [{contexto}] {mensaje}"
    print(linea)
    if callback_log is not None:
        try:
            callback_log(linea)
        except Exception:
            pass
    return linea


def normalizar_texto_sin_acentos(texto: str) -> str:
    """
    Convierte un texto a minúsculas y elimina acentos para comparaciones tolerantes.

    Recibe:
        texto (str): Cadena de texto a normalizar.

    Devuelve:
        str: Texto limpio en minúsculas sin diacríticos.
    """
    texto_limpio = str(texto or "").strip().lower()
    forma_nfkd = unicodedata.normalize("NFKD", texto_limpio)
    return "".join(c for c in forma_nfkd if not unicodedata.combining(c))


def es_error_falta_autorizacion_sap(mensaje: str) -> bool:
    """
    Determina si un mensaje de SAP corresponde a falta de autorización para la transacción.

    Recibe:
        mensaje (str): Texto retornado por SAP GUI Scripting.

    Devuelve:
        bool: True si indica falta de autorización para la transacción.
    """
    texto_norm = normalizar_texto_sin_acentos(mensaje)
    return "falta autorizacion para transaccion" in texto_norm


def obtener_ruta_base_drive_por_anio(anio: Optional[int] = None) -> str:
    """
    Calcula la ruta base operativa en OneDrive para el año especificado.

    Recibe:
        anio (int | None): Año numérico (por defecto, el año en curso).

    Devuelve:
        str: Ruta absoluta hacia la carpeta del año en OneDrive.
    """
    perfil_usuario = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    anio_objetivo = str(anio if anio is not None else datetime.now().year)
    return os.path.join(
        perfil_usuario,
        "Elementia S. A",
        "kiosko logistica cem - Documentos",
        anio_objetivo,
    )


def calcular_ultimo_dia_mes(anio: int, mes: int) -> datetime:
    """
    Obtiene el último día calendario del año y mes indicados.

    Recibe:
        anio (int): Año de 4 dígitos.
        mes (int): Número de mes (1 a 12).

    Devuelve:
        datetime: Fecha correspondiente al último día del mes.
    """
    primer_dia = datetime(anio, mes, 1)
    primer_dia_siguiente = (primer_dia + timedelta(days=32)).replace(day=1)
    return primer_dia_siguiente - timedelta(days=1)


def generar_rango_fechas_descarga(
    dias_atras: int = 3,
    fecha_inicio: Optional[datetime] = None,
    fecha_fin: Optional[datetime] = None,
) -> list:
    """
    Construye la lista de fechas a descargar para reportes diarios (ZSDMX249 / ZSDMX267).
    Si se especifican 'fecha_inicio' y 'fecha_fin', genera el rango cronológico inclusivo;
    de lo contrario, genera desde hoy hasta '-dias_atras'.

    Recibe:
        dias_atras (int): Días hacia atrás respecto a hoy cuando no se pasa rango explícito.
        fecha_inicio (datetime | str | None): Fecha inicial del rango ('YYYY-MM-DD' o datetime).
        fecha_fin (datetime | str | None): Fecha final del rango ('YYYY-MM-DD' o datetime).

    Devuelve:
        list: Lista de objetos datetime correspondientes a cada día a procesar.
    """
    if fecha_inicio is None and fecha_fin is None:
        hoy = datetime.now()
        return [hoy - timedelta(days=offset_dia) for offset_dia in range(dias_atras + 1)]

    def _convertir_fecha(valor) -> datetime:
        if isinstance(valor, datetime):
            return valor.replace(hour=0, minute=0, second=0, microsecond=0)
        if hasattr(valor, "year") and hasattr(valor, "month") and hasattr(valor, "day"):
            return datetime(valor.year, valor.month, valor.day)
        return datetime.strptime(str(valor).strip(), "%Y-%m-%d")

    dt_inicio = _convertir_fecha(fecha_inicio) if fecha_inicio is not None else _convertir_fecha(fecha_fin)
    dt_fin = _convertir_fecha(fecha_fin) if fecha_fin is not None else datetime.now().replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    if dt_inicio > dt_fin:
        raise ValueError(
            f"La fecha de inicio ({dt_inicio.strftime('%Y-%m-%d')}) no puede ser mayor "
            f"que la fecha fin ({dt_fin.strftime('%Y-%m-%d')})."
        )

    total_dias = (dt_fin - dt_inicio).days
    return [dt_inicio + timedelta(days=offset) for offset in range(total_dias + 1)]


def calcular_meses_operativos(
    fecha_referencia: Optional[datetime] = None,
    dias_atras: int = 5,
) -> list:
    """
    Determina los periodos mensuales (año, mes, es_mes_actual) que deben evaluarse
    para descargas mensuales (VT16 y FBL4N), soportando cambio de año en enero.

    Recibe:
        fecha_referencia (datetime | None): Fecha actual de referencia.
        dias_atras (int): Días al inicio de mes durante los cuales se incluye el mes previo.

    Devuelve:
        list: Lista de diccionarios con 'anio', 'mes', 'es_mes_actual' y 'etiqueta'.
    """
    hoy = fecha_referencia or datetime.now()
    periodos = [
        {
            "anio": hoy.year,
            "mes": hoy.month,
            "es_mes_actual": True,
            "etiqueta": f"{hoy.year}-{hoy.month:02d} (en curso)",
        }
    ]
    if hoy.day <= max(1, int(dias_atras)):
        fecha_mes_anterior = hoy.replace(day=1) - timedelta(days=1)
        periodos.append(
            {
                "anio": fecha_mes_anterior.year,
                "mes": fecha_mes_anterior.month,
                "es_mes_actual": False,
                "etiqueta": f"{fecha_mes_anterior.year}-{fecha_mes_anterior.month:02d} (mes anterior)",
            }
        )
    return periodos


# ==============================================================================
# VALIDACIONES DE VIGENCIA Y REGLAS DE DESCARGA (CONTRATO BAPIRET2)
# ==============================================================================

def evaluar_descarga_diaria(
    ruta_archivo: str,
    limite_minutos: float = 10.0,
    fecha_archivo_str: Optional[str] = None,
    dias_gracia_posterior: Optional[int] = None,
    forzar: bool = False,
) -> dict:
    """
    Evalúa si un archivo diario (ZSDMX389, ZSDMX249, ZSDMX267 o parquets diarios)
    requiere descarga o actualización según existencia, antigüedad y regla de cierre
    automático por fecha de modificación.

    Reglas automáticas (todas anulables cuando forzar=True):
      - 389 (dias_gracia_posterior=None): descarga cada 'limite_minutos'.
      - 249 (dias_gracia_posterior=0): descarga cada 'limite_minutos', pero omite
        automáticamente si fecha_mod > fecha_archivo.
      - 267 (dias_gracia_posterior=4): descarga cada 'limite_minutos', pero omite
        automáticamente si fecha_mod > fecha_archivo + 4 días (o X días configurados).

    Recibe:
        ruta_archivo (str): Ruta absoluta del archivo a evaluar.
        limite_minutos (float): Antigüedad mínima en minutos para refrescar.
        fecha_archivo_str (str | None): Fecha del archivo en formato 'YYYYMMDD' (opcional).
        dias_gracia_posterior (int | None): Días posteriores a fecha_archivo durante los
                                            cuales se permite seguir actualizando
                                            (None=sin cierre, 0=mismo día [249], 4=4 días [267]).
        forzar (bool): Si es True, obliga la descarga ignorando toda regla de vigencia.

    Devuelve:
        dict: Respuesta BAPIRET2 con data={
            'existe': bool,
            'ultima_actualizacion': str | None,
            'antiguedad_min': float | None,
            'requiere_descarga': bool,
            'motivo': str,
        }.
    """
    existe = bool(ruta_archivo and os.path.exists(ruta_archivo))

    if forzar:
        ultima_act = (
            datetime.fromtimestamp(os.path.getmtime(ruta_archivo)).strftime("%d/%m/%Y %H:%M:%S")
            if existe
            else None
        )
        antiguedad = max(0.0, (time.time() - os.path.getmtime(ruta_archivo)) / 60.0) if existe else None
        motivo = "Descarga forzada manualmente"
        return construir_respuesta_descargas(
            "S", True, motivo,
            {
                "existe": existe,
                "ultima_actualizacion": ultima_act,
                "antiguedad_min": antiguedad,
                "requiere_descarga": True,
                "motivo": motivo,
            },
        )

    if not existe:
        motivo = "No existe el archivo"
        return construir_respuesta_descargas(
            "S", True, "Archivo inexistente (requiere descarga).",
            {
                "existe": False,
                "ultima_actualizacion": None,
                "antiguedad_min": None,
                "requiere_descarga": True,
                "motivo": motivo,
            },
        )

    tiempo_modificacion = os.path.getmtime(ruta_archivo)
    fecha_mod_dt = datetime.fromtimestamp(tiempo_modificacion)
    ultima_act = fecha_mod_dt.strftime("%d/%m/%Y %H:%M:%S")
    antiguedad_min = max(0.0, (time.time() - tiempo_modificacion) / 60.0)

    if dias_gracia_posterior is not None and fecha_archivo_str:
        fecha_archivo_dt = datetime.strptime(str(fecha_archivo_str).strip(), "%Y%m%d").date()
        fecha_cierre = fecha_archivo_dt + timedelta(days=max(0, int(dias_gracia_posterior)))
        if fecha_mod_dt.date() > fecha_cierre:
            motivo = "Actualizado anteriormente"
            return construir_respuesta_descargas(
                "S", True, motivo,
                {
                    "existe": True,
                    "ultima_actualizacion": ultima_act,
                    "antiguedad_min": antiguedad_min,
                    "requiere_descarga": False,
                    "motivo": motivo,
                },
            )

    if antiguedad_min >= float(limite_minutos):
        motivo = f"Antigüedad {antiguedad_min:.1f} min >= {float(limite_minutos):.1f} min"
        return construir_respuesta_descargas(
            "S", True, motivo,
            {
                "existe": True,
                "ultima_actualizacion": ultima_act,
                "antiguedad_min": antiguedad_min,
                "requiere_descarga": True,
                "motivo": motivo,
            },
        )

    motivo = f"Archivo reciente ({antiguedad_min:.1f} min < {float(limite_minutos):.1f} min)"
    return construir_respuesta_descargas(
        "S", True, motivo,
        {
            "existe": True,
            "ultima_actualizacion": ultima_act,
            "antiguedad_min": antiguedad_min,
            "requiere_descarga": False,
            "motivo": motivo,
        },
    )


def evaluar_descarga_mensual(
    ruta_archivo: str,
    anio: int,
    mes: int,
    limite_minutos: float = 10.0,
    dias_gracia_mes_anterior: int = 0,
    fecha_actual: Optional[datetime] = None,
    forzar: bool = False,
) -> dict:
    """
    Evalúa si un archivo mensual (VT16 o FBL4N) requiere descarga.

    Reglas:
      - Mes en curso: descarga cada 'limite_minutos'.
      - Mes anterior:
        * VT16 (dias_gracia_mes_anterior=4): si hoy está dentro de los primeros 4 días
          del mes, descarga normalmente cada 'limite_minutos'; a partir del día 5, omite
          si la fecha de modificación es posterior al mes del archivo.
        * FBL4N (dias_gracia_mes_anterior=0): omite si la fecha de modificación es
          posterior al mes del archivo, sin importar el día del mes corriente.

    Recibe:
        ruta_archivo (str): Ruta absoluta del archivo mensual (VT16_YYYYMM o FBL4N_YYYYMM).
        anio (int): Año del archivo.
        mes (int): Mes del archivo (1 a 12).
        limite_minutos (float): Antigüedad mínima en minutos para refrescar.
        dias_gracia_mes_anterior (int): Días al inicio del mes actual permitidos para seguir
                                        actualizando el mes previo (4 para VT16, 0 para FBL4N).
        fecha_actual (datetime | None): Fecha actual de referencia.
        forzar (bool): Si es True, obliga la descarga sin evaluar vigencia.

    Devuelve:
        dict: Respuesta BAPIRET2 con data={
            'existe': bool,
            'ultima_actualizacion': str | None,
            'antiguedad_min': float | None,
            'requiere_descarga': bool,
            'motivo': str,
        }.
    """
    existe = bool(ruta_archivo and os.path.exists(ruta_archivo))

    if forzar:
        ultima_act = (
            datetime.fromtimestamp(os.path.getmtime(ruta_archivo)).strftime("%d/%m/%Y %H:%M:%S")
            if existe
            else None
        )
        antiguedad = max(0.0, (time.time() - os.path.getmtime(ruta_archivo)) / 60.0) if existe else None
        motivo = "Descarga forzada manualmente"
        return construir_respuesta_descargas(
            "S", True, motivo,
            {
                "existe": existe,
                "ultima_actualizacion": ultima_act,
                "antiguedad_min": antiguedad,
                "requiere_descarga": True,
                "motivo": motivo,
            },
        )

    if not existe:
        motivo = "No existe el archivo"
        return construir_respuesta_descargas(
            "S", True, "Archivo inexistente (requiere descarga).",
            {
                "existe": False,
                "ultima_actualizacion": None,
                "antiguedad_min": None,
                "requiere_descarga": True,
                "motivo": motivo,
            },
        )

    hoy = fecha_actual or datetime.now()
    es_mes_actual = (anio == hoy.year and mes == hoy.month)
    fecha_mes_anterior = hoy.replace(day=1) - timedelta(days=1)
    es_mes_anterior = (anio == fecha_mes_anterior.year and mes == fecha_mes_anterior.month)
    en_ventana_gracia_mes_anterior = (
        es_mes_anterior and hoy.day <= max(0, int(dias_gracia_mes_anterior))
    )

    tiempo_modificacion = os.path.getmtime(ruta_archivo)
    fecha_mod_dt = datetime.fromtimestamp(tiempo_modificacion)
    ultima_act = fecha_mod_dt.strftime("%d/%m/%Y %H:%M:%S")
    antiguedad_min = max(0.0, (time.time() - tiempo_modificacion) / 60.0)

    if not es_mes_actual and not en_ventana_gracia_mes_anterior:
        ultimo_dia_mes = calcular_ultimo_dia_mes(anio, mes).date()
        if fecha_mod_dt.date() > ultimo_dia_mes:
            motivo = "Actualizado anteriormente"
            return construir_respuesta_descargas(
                "S", True, motivo,
                {
                    "existe": True,
                    "ultima_actualizacion": ultima_act,
                    "antiguedad_min": antiguedad_min,
                    "requiere_descarga": False,
                    "motivo": motivo,
                },
            )

    if antiguedad_min >= float(limite_minutos):
        motivo = f"Antigüedad {antiguedad_min:.1f} min >= {float(limite_minutos):.1f} min"
        return construir_respuesta_descargas(
            "S", True, motivo,
            {
                "existe": True,
                "ultima_actualizacion": ultima_act,
                "antiguedad_min": antiguedad_min,
                "requiere_descarga": True,
                "motivo": motivo,
            },
        )

    motivo = f"Archivo reciente ({antiguedad_min:.1f} min < {float(limite_minutos):.1f} min)"
    return construir_respuesta_descargas(
        "S", True, motivo,
        {
            "existe": True,
            "ultima_actualizacion": ultima_act,
            "antiguedad_min": antiguedad_min,
            "requiere_descarga": False,
            "motivo": motivo,
        },
    )


def evaluar_actualizacion_catalogos_diaria(
    directorio_parquet: Optional[str] = None,
    fecha_actual: Optional[datetime] = None,
) -> dict:
    """
    Verifica si los Parquets estáticos de catálogos deben regenerarse hoy (1 vez/día).

    Recibe:
        directorio_parquet (str | None): Carpeta opcional destino de los parquets.
        fecha_actual (datetime | None): Fecha actual de referencia.

    Devuelve:
        dict: Respuesta BAPIRET2 con data={'requiere': bool, 'motivo': str, 'faltantes': list}.
    """
    hoy_date = (fecha_actual or datetime.now()).date()
    faltantes = []
    desactualizados = []

    for nombre_catalogo in CATALOGOS_ESTATICOS:
        if directorio_parquet:
            ruta_archivo = os.path.join(directorio_parquet, f"{nombre_catalogo}.parquet")
        else:
            rutas = obtener_rutas_transaccion(nombre_catalogo)
            ruta_archivo = rutas["archivo_parquet"]

        if not os.path.exists(ruta_archivo):
            faltantes.append(nombre_catalogo)
        else:
            fecha_mod = datetime.fromtimestamp(os.path.getmtime(ruta_archivo)).date()
            if fecha_mod < hoy_date:
                desactualizados.append(nombre_catalogo)

    if faltantes:
        motivo = f"Catálogos faltantes: {', '.join(faltantes)}"
        return construir_respuesta_descargas(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo, "faltantes": faltantes},
        )

    if desactualizados:
        motivo = f"Primera actualización del día ({hoy_date.strftime('%Y-%m-%d')})"
        return construir_respuesta_descargas(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo, "faltantes": []},
        )

    motivo = "Actualizado anteriormente"
    return construir_respuesta_descargas(
        "S", True, motivo,
        {"requiere": False, "motivo": motivo, "faltantes": []},
    )


# ==============================================================================
# GESTOR CENTRAL DE DESCARGAS SAP Y COORDINACIÓN DE PARQUETS (BAPIRET2)
# ==============================================================================

class DescargasManager:
    """
    Capa central de descargas de archivos desde SAP y disparo de actualización de Parquets.
    Todos sus métodos retornan el contrato estándar BAPIRET2.
    """

    def __init__(self, sap_manager: Optional[SAPManager] = None):
        """Inicializa el gestor compartiendo la instancia de SAPManager."""
        self.sap_manager = sap_manager if sap_manager is not None else SAPManager()

    def descargar_zsdmx389(
        self,
        ruta_base_drive: Optional[str] = None,
        tipo_descarga: str = "ambos",
        limite_minutos: float = 10,
        forzar: bool = False,
        callback_log: Optional[Callable[[str], None]] = None,
        verificar_detencion: Optional[Callable[[], bool]] = None,
    ) -> dict:
        """
        Descarga los reportes ZSDMX389 ('pendientes', 'en_proceso' o 'ambos') en formato CSV.

        Recibe:
            ruta_base_drive (str | None): Carpeta base del año en OneDrive.
            tipo_descarga (str): 'pendientes', 'en_proceso' o 'ambos'.
            limite_minutos (float): Antigüedad mínima en minutos para volver a descargar.
            forzar (bool): Si es True, descarga ignorando vigencia.
            callback_log (Callable | None): Callback opcional de trazabilidad para UI.
            verificar_detencion (Callable | None): Función que indica si se solicitó detener.

        Devuelve:
            dict: Respuesta BAPIRET2 con data={'descargados', 'omitidos', 'rutas', 'errores'}.
        """
        try:
            ruta_activa = ruta_base_drive or obtener_ruta_base_drive_por_anio()
            ruta_zsdmx = os.path.join(ruta_activa, "zsdmx389")
            ruta_pendientes = os.path.join(ruta_zsdmx, "pendientes")
            ruta_en_proceso = os.path.join(ruta_zsdmx, "en_proceso")
            os.makedirs(ruta_pendientes, exist_ok=True)
            os.makedirs(ruta_en_proceso, exist_ok=True)

            hoy = datetime.now()
            fecha_str = hoy.strftime("%Y%m%d")
            fch_in = f"01.01.{hoy.year}"
            fch_fn = f"31.12.{hoy.year}"

            objetivos = []
            if tipo_descarga in ("pendientes", "ambos"):
                objetivos.append(("pendientes", ruta_pendientes, f"ZSDMX389_pendientes_{fecha_str}.csv", ""))
            if tipo_descarga in ("en_proceso", "ambos"):
                objetivos.append(("en_proceso", ruta_en_proceso, f"ZSDMX389_en_proceso_{fecha_str}.csv", "IGUAL_C"))

            rutas_generadas = {}
            descargados = 0
            omitidos = 0
            errores = []

            for clave_tipo, carpeta, nombre_archivo, filtro_transporte in objetivos:
                if verificar_detencion is not None and verificar_detencion():
                    break

                ruta_archivo = os.path.join(carpeta, nombre_archivo)
                rutas_generadas[clave_tipo] = {"ruta": ruta_archivo, "actualizado": False}

                validacion = evaluar_descarga_diaria(
                    ruta_archivo=ruta_archivo,
                    limite_minutos=limite_minutos,
                    dias_gracia_posterior=None,
                    forzar=forzar,
                )
                requiere = validacion["data"]["requiere_descarga"]
                motivo = validacion["data"]["motivo"]

                if requiere:
                    registrar_log_descargas("⏳", "ZSDMX389", f"Descargando {nombre_archivo} ({motivo})...", callback_log)
                    respuesta_sap = self.sap_manager.zsdmx389(
                        path_descarga=carpeta,
                        nom_archivo=nombre_archivo,
                        extencion="csv",
                        fch_in=fch_in,
                        fch_fn=fch_fn,
                        filtro_transporte=filtro_transporte,
                    )
                    if respuesta_sap.get("estatus", False):
                        descargados += 1
                        rutas_generadas[clave_tipo]["actualizado"] = True
                        registrar_log_descargas("✅", "ZSDMX389", f"{nombre_archivo} descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error en SAP al descargar {nombre_archivo}")
                        errores.append(f"{clave_tipo}: {msg_err}")
                        registrar_log_descargas("❌", "ZSDMX389", msg_err, callback_log)
                else:
                    omitidos += 1
                    antiguedad = validacion["data"]["antiguedad_min"] or 0.0
                    registrar_log_descargas(
                        "ℹ️", "ZSDMX389",
                        f"Omitido {nombre_archivo} (reciente: {antiguedad:.1f} min).",
                        callback_log,
                    )

            datos = {
                "descargados": descargados,
                "omitidos": omitidos,
                "rutas": rutas_generadas,
                "errores": errores,
            }
            if errores:
                return construir_respuesta_descargas(
                    "E", False, f"ZSDMX389 con errores: {'; '.join(errores)}", datos
                )

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            return construir_respuesta_descargas("S", True, resumen, datos)

        except Exception as exc:
            mensaje_err = f"Falla crítica en evaluación/descarga ZSDMX389: {exc}"
            registrar_log_descargas("❌", "ZSDMX389", mensaje_err, callback_log)
            return construir_respuesta_descargas("E", False, mensaje_err, None)

    def descargar_zsdmx249(
        self,
        ruta_base_drive: Optional[str] = None,
        dias_atras: int = 3,
        extension: str = "xls",
        limite_minutos: float = 10,
        forzar: bool = False,
        callback_log: Optional[Callable[[str], None]] = None,
        verificar_detencion: Optional[Callable[[], bool]] = None,
        fecha_inicio: Optional[datetime] = None,
        fecha_fin: Optional[datetime] = None,
    ) -> dict:
        """
        Descarga los archivos diarios de ZSDMX249 desde hoy hasta '-dias_atras', o bien
        para un rango explícito ['fecha_inicio', 'fecha_fin'] inclusivo.
        Omite archivos cuya fecha de modificación sea posterior al día del archivo.

        Recibe:
            ruta_base_drive (str | None): Carpeta base del año en OneDrive.
            dias_atras (int): Cantidad de días hacia atrás a evaluar (si no hay rango explícito).
            extension (str): Extensión de descarga (por defecto 'xls').
            limite_minutos (float): Antigüedad mínima en minutos para refrescar.
            forzar (bool): Si es True, fuerza la descarga de todo el rango.
            callback_log (Callable | None): Callback opcional de trazabilidad para UI.
            verificar_detencion (Callable | None): Función que indica si se solicitó detener.
            fecha_inicio (datetime | str | None): Fecha inicial opcional del rango.
            fecha_fin (datetime | str | None): Fecha final opcional del rango.

        Devuelve:
            dict: Respuesta BAPIRET2 con data={'descargados', 'omitidos', 'rutas', 'errores'}.
        """
        try:
            fechas_objetivo = generar_rango_fechas_descarga(
                dias_atras=dias_atras,
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
            )
            anio_ruta = fechas_objetivo[0].year if fechas_objetivo else None
            ruta_activa = ruta_base_drive or obtener_ruta_base_drive_por_anio(anio_ruta)
            path_249 = os.path.join(ruta_activa, "zsdmx249")
            os.makedirs(path_249, exist_ok=True)

            ext_limpia = extension.strip().lower().replace(".", "")

            rutas_generadas = {}
            descargados = 0
            omitidos = 0
            errores = []

            for fecha_loop in fechas_objetivo:
                if verificar_detencion is not None and verificar_detencion():
                    break

                fecha_str = fecha_loop.strftime("%Y%m%d")
                fch_sap = fecha_loop.strftime("%d.%m.%Y")
                nom_249 = f"zsdmx249_{fecha_str}"
                ruta_archivo = os.path.join(path_249, f"{nom_249}.{ext_limpia}")
                rutas_generadas[fecha_str] = {"ruta": ruta_archivo, "actualizado": False}

                evaluacion = evaluar_descarga_diaria(
                    ruta_archivo=ruta_archivo,
                    limite_minutos=limite_minutos,
                    fecha_archivo_str=fecha_str,
                    dias_gracia_posterior=0,
                    forzar=forzar,
                )
                requiere = evaluacion["data"]["requiere_descarga"]
                motivo = evaluacion["data"]["motivo"]

                if requiere:
                    registrar_log_descargas("⏳", "ZSDMX249", f"Descargando {nom_249}.{ext_limpia} ({motivo})...", callback_log)
                    respuesta_sap = self.sap_manager.zsdmx249(
                        path_descarga=path_249,
                        nom_archivo=nom_249,
                        extension=ext_limpia,
                        fch_in_sm_real=fch_sap,
                        fch_fn_sm_real=fch_sap,
                        lay_out="/$ZQL_ROBOT",
                        org_vta="0152",
                        c_exp="*",
                        descargar=True,
                    )
                    if respuesta_sap.get("estatus", False):
                        descargados += 1
                        rutas_generadas[fecha_str]["actualizado"] = True
                        registrar_log_descargas("✅", "ZSDMX249", f"{nom_249}.{ext_limpia} descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error en SAP al descargar {nom_249}")
                        errores.append(f"{fecha_str}: {msg_err}")
                        registrar_log_descargas("❌", "ZSDMX249", f"{fch_sap}: {msg_err}", callback_log)
                    time.sleep(1)
                else:
                    omitidos += 1
                    registrar_log_descargas("ℹ️", "ZSDMX249", f"Omitido {nom_249}.{ext_limpia} ({motivo}).", callback_log)

            datos = {
                "descargados": descargados,
                "omitidos": omitidos,
                "rutas": rutas_generadas,
                "errores": errores,
            }
            if errores:
                return construir_respuesta_descargas(
                    "E", False, f"ZSDMX249 con {len(errores)} error(es).", datos
                )

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            return construir_respuesta_descargas("S", True, resumen, datos)

        except Exception as exc:
            mensaje_err = f"Falla crítica en evaluación/descarga ZSDMX249: {exc}"
            registrar_log_descargas("❌", "ZSDMX249", mensaje_err, callback_log)
            return construir_respuesta_descargas("E", False, mensaje_err, None)

    def descargar_zsdmx267(
        self,
        ruta_base_drive: Optional[str] = None,
        dias_atras: int = 3,
        extension: str = "xls",
        limite_minutos: float = 10,
        forzar: bool = False,
        callback_log: Optional[Callable[[str], None]] = None,
        verificar_detencion: Optional[Callable[[], bool]] = None,
        fecha_inicio: Optional[datetime] = None,
        fecha_fin: Optional[datetime] = None,
        dias_gracia_posterior: int = 4,
    ) -> dict:
        """
        Descarga los archivos diarios de ZSDMX267 desde hoy hasta '-dias_atras', o bien
        para un rango explícito ['fecha_inicio', 'fecha_fin'] inclusivo.
        Omite automáticamente archivos cuya fecha de modificación sea posterior a
        fecha_archivo + 'dias_gracia_posterior' (por defecto 4 días), salvo forzar=True.

        Recibe:
            ruta_base_drive (str | None): Carpeta base del año en OneDrive.
            dias_atras (int): Cantidad de días hacia atrás a evaluar (si no hay rango explícito).
            extension (str): Extensión de descarga (por defecto 'xls').
            limite_minutos (float): Antigüedad mínima en minutos para refrescar.
            forzar (bool): Si es True, fuerza la descarga ignorando vigencia y cierre.
            callback_log (Callable | None): Callback opcional de trazabilidad para UI.
            verificar_detencion (Callable | None): Función que indica si se solicitó detener.
            fecha_inicio (datetime | str | None): Fecha inicial opcional del rango.
            fecha_fin (datetime | str | None): Fecha final opcional del rango.
            dias_gracia_posterior (int): Días posteriores al día del archivo durante los cuales
                                         sigue permitiéndose su actualización (por defecto 4).

        Devuelve:
            dict: Respuesta BAPIRET2 con data={'descargados', 'omitidos', 'rutas', 'errores'}.
        """
        try:
            fechas_objetivo = generar_rango_fechas_descarga(
                dias_atras=dias_atras,
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
            )
            anio_ruta = fechas_objetivo[0].year if fechas_objetivo else None
            ruta_activa = ruta_base_drive or obtener_ruta_base_drive_por_anio(anio_ruta)
            path_267 = os.path.join(ruta_activa, "zsdmx267")
            os.makedirs(path_267, exist_ok=True)

            ext_limpia = extension.strip().lower().replace(".", "")

            rutas_generadas = {}
            descargados = 0
            omitidos = 0
            errores = []

            for fecha_loop in fechas_objetivo:
                if verificar_detencion is not None and verificar_detencion():
                    break

                fecha_str = fecha_loop.strftime("%Y%m%d")
                fch_sap = fecha_loop.strftime("%d.%m.%Y")
                nom_267 = f"zsdmx267_{fecha_str}"
                ruta_archivo = os.path.join(path_267, f"{nom_267}.{ext_limpia}")
                rutas_generadas[fecha_str] = {"ruta": ruta_archivo, "actualizado": False}

                evaluacion = evaluar_descarga_diaria(
                    ruta_archivo=ruta_archivo,
                    limite_minutos=limite_minutos,
                    fecha_archivo_str=fecha_str,
                    dias_gracia_posterior=dias_gracia_posterior,
                    forzar=forzar,
                )
                requiere = evaluacion["data"]["requiere_descarga"]
                motivo = evaluacion["data"]["motivo"]

                if requiere:
                    registrar_log_descargas("⏳", "ZSDMX267", f"Descargando {nom_267}.{ext_limpia} ({motivo})...", callback_log)
                    respuesta_sap = self.sap_manager.zsdmx267(
                        path_descarga=path_267,
                        nom_archivo=nom_267,
                        extension=ext_limpia,
                        fch_in=fch_sap,
                        fch_fn=fch_sap,
                        descargar=True,
                    )
                    if respuesta_sap.get("estatus", False):
                        descargados += 1
                        rutas_generadas[fecha_str]["actualizado"] = True
                        registrar_log_descargas("✅", "ZSDMX267", f"{nom_267}.{ext_limpia} descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error en SAP al descargar {nom_267}")
                        errores.append(f"{fecha_str}: {msg_err}")
                        registrar_log_descargas("❌", "ZSDMX267", f"{fch_sap}: {msg_err}", callback_log)
                    time.sleep(1)
                else:
                    omitidos += 1
                    registrar_log_descargas("ℹ️", "ZSDMX267", f"Omitido {nom_267}.{ext_limpia} ({motivo}).", callback_log)

            datos = {
                "descargados": descargados,
                "omitidos": omitidos,
                "rutas": rutas_generadas,
                "errores": errores,
            }
            if errores:
                return construir_respuesta_descargas(
                    "E", False, f"ZSDMX267 con {len(errores)} error(es).", datos
                )

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            return construir_respuesta_descargas("S", True, resumen, datos)

        except Exception as exc:
            mensaje_err = f"Falla crítica en evaluación/descarga ZSDMX267: {exc}"
            registrar_log_descargas("❌", "ZSDMX267", mensaje_err, callback_log)
            return construir_respuesta_descargas("E", False, mensaje_err, None)

    def descargar_vt16(
        self,
        ruta_base_drive: Optional[str] = None,
        centro_exp: str = "",
        mes: str = "",
        anio: Optional[int] = None,
        extension: str = "xls",
        limite_minutos: float = 10,
        dia_cierre_mes_anterior: int = 4,
        forzar: bool = False,
        callback_log: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """
        Descarga el reporte mensual de la transacción VT16 aplicando la regla de cierre
        del mes anterior (por defecto día 4).

        Recibe:
            ruta_base_drive (str | None): Carpeta base del año en OneDrive.
            centro_exp (str): Filtro opcional de centro de expedición.
            mes (str | int): Número de mes (1-12) o vacío para mes en curso.
            anio (int | None): Año del periodo (por defecto año en curso).
            extension (str): Extensión del archivo (por defecto 'xls').
            limite_minutos (float): Antigüedad mínima en minutos para refrescar.
            dia_cierre_mes_anterior (int): Día de corte del mes actual para cerrar mes previo.
            forzar (bool): Si es True, descarga ignorando vigencia.
            callback_log (Callable | None): Callback opcional de trazabilidad para UI.

        Devuelve:
            dict: Respuesta BAPIRET2 con data={'descargados', 'omitidos', 'rutas', 'errores'}.
        """
        try:
            hoy = datetime.now()
            if not str(mes or "").strip():
                anio_objetivo = anio if anio is not None else hoy.year
                mes_num = hoy.month
            else:
                mes_num = int(mes)
                if not 1 <= mes_num <= 12:
                    return construir_respuesta_descargas(
                        "E", False, "El parámetro 'mes' debe ser un número entre 1 y 12.", None
                    )
                anio_objetivo = anio if anio is not None else hoy.year

            es_mes_actual = (anio_objetivo == hoy.year and mes_num == hoy.month)
            fecha_str = f"{anio_objetivo}{mes_num:02d}"
            primer_dia = datetime(anio_objetivo, mes_num, 1)
            fch_in_mes = primer_dia.strftime("%d.%m.%Y")
            fch_fin_mes = (
                hoy.strftime("%d.%m.%Y")
                if es_mes_actual
                else calcular_ultimo_dia_mes(anio_objetivo, mes_num).strftime("%d.%m.%Y")
            )

            ruta_activa = (
                ruta_base_drive
                if (ruta_base_drive and anio_objetivo == hoy.year)
                else obtener_ruta_base_drive_por_anio(anio_objetivo)
            )
            path_vt16 = os.path.join(ruta_activa, "vt16")
            os.makedirs(path_vt16, exist_ok=True)

            ext_limpia = extension.strip().lower().replace(".", "")
            nom_vt16 = f"VT16_{fecha_str}"
            ruta_archivo = os.path.join(path_vt16, f"{nom_vt16}.{ext_limpia}")
            rutas_generadas = {fecha_str: {"ruta": ruta_archivo, "actualizado": False}}

            evaluacion = evaluar_descarga_mensual(
                ruta_archivo=ruta_archivo,
                anio=anio_objetivo,
                mes=mes_num,
                limite_minutos=limite_minutos,
                dias_gracia_mes_anterior=dia_cierre_mes_anterior,
                fecha_actual=hoy,
                forzar=forzar,
            )
            requiere = evaluacion["data"]["requiere_descarga"]
            motivo = evaluacion["data"]["motivo"]

            descargados = 0
            omitidos = 0
            errores = []

            if requiere:
                registrar_log_descargas("⏳", "VT16", f"Descargando {nom_vt16}.{ext_limpia} ({motivo})...", callback_log)
                respuesta_sap = self.sap_manager.vt16(
                    path_descarga=path_vt16,
                    nom_archivo=nom_vt16,
                    extension=ext_limpia,
                    fch_in=fch_in_mes,
                    fch_fn=fch_fin_mes,
                    centro_exp=centro_exp,
                    status_global_in="1",
                    status_global_fn="7",
                    lay_out="/$ZQL_ROBOT",
                    descargar=True,
                )
                if respuesta_sap.get("estatus", False):
                    descargados = 1
                    rutas_generadas[fecha_str]["actualizado"] = True
                    registrar_log_descargas("✅", "VT16", f"{nom_vt16}.{ext_limpia} descargado.", callback_log)
                else:
                    msg_err = respuesta_sap.get("msg", f"Error en SAP al descargar {nom_vt16}")
                    errores.append(f"{fecha_str}: {msg_err}")
                    registrar_log_descargas("❌", "VT16", f"{fecha_str}: {msg_err}", callback_log)
            else:
                omitidos = 1
                registrar_log_descargas("ℹ️", "VT16", f"Omitido {nom_vt16}.{ext_limpia} ({motivo}).", callback_log)

            datos = {
                "descargados": descargados,
                "omitidos": omitidos,
                "rutas": rutas_generadas,
                "errores": errores,
            }
            if errores:
                return construir_respuesta_descargas("E", False, errores[0], datos)

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            return construir_respuesta_descargas("S", True, resumen, datos)

        except Exception as exc:
            mensaje_err = f"Falla crítica en evaluación/descarga VT16: {exc}"
            registrar_log_descargas("❌", "VT16", mensaje_err, callback_log)
            return construir_respuesta_descargas("E", False, mensaje_err, None)

    def descargar_fbl4n(
        self,
        ruta_base_drive: Optional[str] = None,
        mes: str = "",
        anio: Optional[int] = None,
        extension: str = "xls",
        limite_minutos: float = 10,
        forzar: bool = False,
        callback_log: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """
        Descarga el reporte mensual de la transacción FBL4N en formato XLS.
        Excepción operativa: si SAP responde 'falta autorización para transacción',
        se omite sin marcarlo como error (type='W', success=True, sin_autorizacion=True).

        Recibe:
            ruta_base_drive (str | None): Carpeta base del año en OneDrive.
            mes (str | int): Número de mes (1-12) o vacío para mes en curso.
            anio (int | None): Año del periodo (por defecto año en curso).
            extension (str): Extensión del archivo (por defecto 'xls').
            limite_minutos (float): Antigüedad mínima en minutos para refrescar.
            forzar (bool): Si es True, descarga ignorando vigencia.
            callback_log (Callable | None): Callback opcional de trazabilidad para UI.

        Devuelve:
            dict: Respuesta BAPIRET2 con data={'descargados', 'omitidos', 'sin_autorizacion', 'rutas', 'errores'}.
        """
        try:
            hoy = datetime.now()
            if not str(mes or "").strip():
                anio_objetivo = anio if anio is not None else hoy.year
                mes_num = hoy.month
            else:
                mes_num = int(mes)
                if not 1 <= mes_num <= 12:
                    return construir_respuesta_descargas(
                        "E", False, "El parámetro 'mes' debe ser un número entre 1 y 12.", None
                    )
                anio_objetivo = anio if anio is not None else hoy.year

            es_mes_actual = (anio_objetivo == hoy.year and mes_num == hoy.month)
            fecha_str = f"{anio_objetivo}{mes_num:02d}"
            primer_dia = datetime(anio_objetivo, mes_num, 1)
            fch_in_mes = primer_dia.strftime("%d.%m.%Y")
            fch_fin_mes = (
                hoy.strftime("%d.%m.%Y")
                if es_mes_actual
                else calcular_ultimo_dia_mes(anio_objetivo, mes_num).strftime("%d.%m.%Y")
            )

            ruta_activa = (
                ruta_base_drive
                if (ruta_base_drive and anio_objetivo == hoy.year)
                else obtener_ruta_base_drive_por_anio(anio_objetivo)
            )
            path_fbl4n = os.path.join(ruta_activa, "fbl4n")
            os.makedirs(path_fbl4n, exist_ok=True)

            ext_limpia = extension.strip().lower().replace(".", "")
            nom_fbl4n = f"FBL4N_{fecha_str}"
            ruta_archivo = os.path.join(path_fbl4n, f"{nom_fbl4n}.{ext_limpia}")
            rutas_generadas = {fecha_str: {"ruta": ruta_archivo, "actualizado": False}}

            evaluacion = evaluar_descarga_mensual(
                ruta_archivo=ruta_archivo,
                anio=anio_objetivo,
                mes=mes_num,
                limite_minutos=limite_minutos,
                dias_gracia_mes_anterior=0,
                fecha_actual=hoy,
                forzar=forzar,
            )
            requiere = evaluacion["data"]["requiere_descarga"]
            motivo = evaluacion["data"]["motivo"]

            descargados = 0
            omitidos = 0
            sin_autorizacion = False
            errores = []

            if requiere:
                registrar_log_descargas("⏳", "FBL4N", f"Descargando {nom_fbl4n}.{ext_limpia} ({motivo})...", callback_log)
                respuesta_sap = self.sap_manager.fbl4n(
                    path_descarga=path_fbl4n,
                    nom_archivo=nom_fbl4n,
                    extension=ext_limpia,
                    fch_in=fch_in_mes,
                    fch_fn=fch_fin_mes,
                    cta_mayor="641211091",
                    sociedad="3022",
                    lay_out="/ZQL_FLETES",
                    descargar=True,
                )
                if respuesta_sap.get("estatus", False):
                    descargados = 1
                    rutas_generadas[fecha_str]["actualizado"] = True
                    registrar_log_descargas("✅", "FBL4N", f"{nom_fbl4n}.{ext_limpia} descargado.", callback_log)
                else:
                    msg_sap = respuesta_sap.get("msg", f"Error en SAP al descargar {nom_fbl4n}")
                    if es_error_falta_autorizacion_sap(msg_sap):
                        omitidos = 1
                        sin_autorizacion = True
                        registrar_log_descargas(
                            "ℹ️", "FBL4N",
                            f"Omitido {nom_fbl4n}.{ext_limpia} (usuario SAP sin autorización para transacción FBL4N).",
                            callback_log,
                        )
                    else:
                        errores.append(f"{fecha_str}: {msg_sap}")
                        registrar_log_descargas("❌", "FBL4N", f"{fecha_str}: {msg_sap}", callback_log)
            else:
                omitidos = 1
                registrar_log_descargas("ℹ️", "FBL4N", f"Omitido {nom_fbl4n}.{ext_limpia} ({motivo}).", callback_log)

            datos = {
                "descargados": descargados,
                "omitidos": omitidos,
                "sin_autorizacion": sin_autorizacion,
                "rutas": rutas_generadas,
                "errores": errores,
            }
            if sin_autorizacion:
                return construir_respuesta_descargas(
                    "W", True, "Omitido (sin autorización SAP para FBL4N).", datos
                )
            if errores:
                return construir_respuesta_descargas("E", False, errores[0], datos)

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            return construir_respuesta_descargas("S", True, resumen, datos)

        except Exception as exc:
            if es_error_falta_autorizacion_sap(str(exc)):
                registrar_log_descargas(
                    "ℹ️", "FBL4N",
                    "Omitido (usuario SAP sin autorización para transacción FBL4N).",
                    callback_log,
                )
                return construir_respuesta_descargas(
                    "W",
                    True,
                    "Omitido (sin autorización SAP para FBL4N).",
                    {"descargados": 0, "omitidos": 1, "sin_autorizacion": True, "rutas": {}, "errores": []},
                )
            mensaje_err = f"Falla crítica en evaluación/descarga FBL4N: {exc}"
            registrar_log_descargas("❌", "FBL4N", mensaje_err, callback_log)
            return construir_respuesta_descargas("E", False, mensaje_err, None)

    def actualizar_parquets_operativos(
        self,
        ruta_base_drive: Optional[str] = None,
        callback_log: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """
        Orquesta hacia parquets.py la consolidación de todos los Parquets operativos
        (vt16, 389, 249, 267 y fbl4n).

        Recibe:
            ruta_base_drive (str | None): Carpeta base del año en OneDrive.
            callback_log (Callable | None): Callback opcional de trazabilidad para UI.

        Devuelve:
            dict: Respuesta estándar BAPIRET2.
        """
        try:
            ruta_activa = ruta_base_drive or obtener_ruta_base_drive_por_anio()
            registrar_log_descargas("💾", "PARQUETS", "Actualizando Parquets operativos...", callback_log)
            resultado_pq = ejecutar_parquets_operativos(ruta_base_drive=ruta_activa)

            if resultado_pq.get("estatus", False):
                mensaje_ok = "Parquets operativos actualizados (vt16, 389, 249, 267, fbl4n)."
                registrar_log_descargas("✅", "PARQUETS", mensaje_ok, callback_log)
                return construir_respuesta_descargas("S", True, mensaje_ok, resultado_pq.get("detalles", {}))

            mensaje_warn = resultado_pq.get("msg", "Algunos Parquets operativos reportaron avisos.")
            registrar_log_descargas("⚠️", "PARQUETS", mensaje_warn, callback_log)
            return construir_respuesta_descargas("W", False, mensaje_warn, resultado_pq.get("detalles", {}))
        except Exception as exc:
            mensaje_err = f"Error actualizando Parquets operativos: {exc}"
            registrar_log_descargas("❌", "PARQUETS", mensaje_err, callback_log)
            return construir_respuesta_descargas("E", False, mensaje_err, None)

    def actualizar_parquets_catalogos(
        self,
        forzar: bool = False,
        directorio_parquet: Optional[str] = None,
        callback_log: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """
        Orquesta hacia parquets.py la actualización diaria de los 4 Parquets estáticos
        de catálogos (centros, materiales, fechas y líneas de transporte).

        Recibe:
            forzar (bool): Si es True, regenera aunque ya se hayan actualizado hoy.
            directorio_parquet (str | None): Carpeta opcional de destino.
            callback_log (Callable | None): Callback opcional de trazabilidad para UI.

        Devuelve:
            dict: Respuesta estándar BAPIRET2.
        """
        try:
            evaluacion = evaluar_actualizacion_catalogos_diaria(directorio_parquet=directorio_parquet)
            requiere = forzar or bool(evaluacion["data"]["requiere"])
            motivo = "Actualización manual forzada" if forzar else evaluacion["message"]

            if not requiere:
                registrar_log_descargas("ℹ️", "CATÁLOGOS", f"Omitido ({motivo}).", callback_log)
                return construir_respuesta_descargas(
                    "S", True, motivo,
                    {"actualizado": False, "motivo": motivo},
                )

            registrar_log_descargas("⏳", "CATÁLOGOS", f"Generando Parquets estáticos ({motivo})...", callback_log)
            resultado_cat = actualizar_todos_catalogos_parquet(directorio_parquet=directorio_parquet)

            if resultado_cat.get("estatus", False):
                mensaje_ok = "4 catálogos actualizados (centros, materiales, fechas, líneas)."
                registrar_log_descargas("✅", "CATÁLOGOS", mensaje_ok, callback_log)
                return construir_respuesta_descargas(
                    "S", True, mensaje_ok,
                    {"actualizado": True, "detalles": resultado_cat.get("detalles", {})},
                )

            mensaje_warn = resultado_cat.get("msg", "Algunos catálogos reportaron error.")
            registrar_log_descargas("⚠️", "CATÁLOGOS", mensaje_warn, callback_log)
            return construir_respuesta_descargas(
                "W", False, mensaje_warn,
                {"actualizado": False, "detalles": resultado_cat.get("detalles", {})},
            )
        except Exception as exc:
            mensaje_err = f"Error actualizando catálogos: {exc}"
            registrar_log_descargas("❌", "CATÁLOGOS", mensaje_err, callback_log)
            return construir_respuesta_descargas("E", False, mensaje_err, None)
