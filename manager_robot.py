# manager_robot.py
import os
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

from manager_descargas import DescargasManager
from manager_sap import SAPManager
from parquets import (
    actualizar_parquets_operativos,
    actualizar_todos_catalogos_parquet,
    obtener_rutas_transaccion,
)


CATALOGOS_ESTATICOS = (
    "catalogo_centros",
    "catalogo_materiales",
    "catalogo_fechas",
    "catalogo_lineas_transporte",
)


def construir_respuesta_robot(
    tipo: str,
    exito: bool,
    mensaje: str,
    datos=None,
) -> dict:
    """
    Construye un diccionario uniforme con el contrato BAPIRET2 de ZQL SafeFlow.

    Recibe:
        tipo (str): 'S' (éxito), 'W' (advertencia) o 'E' (error crítico).
        exito (bool): Indicador booleano de resultado.
        mensaje (str): Mensaje claro orientado al usuario final.
        datos (dict | list | None): Payload estructurado de resultados.

    Devuelve:
        dict: Respuesta con llaves 'type', 'success', 'message' y 'data'.
    """
    tipo_normalizado = tipo if tipo in ("S", "W", "E") else ("S" if exito else "E")
    return {
        "type": tipo_normalizado,
        "success": bool(exito),
        "message": str(mensaje or ""),
        "data": datos,
    }


def registrar_log_consola(
    emoji: str,
    contexto: str,
    mensaje: str,
    callback_log: Optional[Callable[[str], None]] = None,
) -> str:
    """
    Imprime un mensaje trazable en consola con emoji y marca de hora [HH:MM:SS],
    y opcionalmente lo envía a un callback de la interfaz gráfica.

    Recibe:
        emoji (str): Emoji descriptivo del catálogo de trazabilidad.
        contexto (str): Módulo o tarea que origina el evento.
        mensaje (str): Descripción breve del evento.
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


def calcular_antiguedad_minutos(ruta_archivo: str) -> Optional[float]:
    """
    Calcula los minutos transcurridos desde la última modificación de un archivo.

    Recibe:
        ruta_archivo (str): Ruta absoluta del archivo a evaluar.

    Devuelve:
        float | None: Antigüedad en minutos o None si el archivo no existe.
    """
    if not os.path.exists(ruta_archivo):
        return None
    tiempo_modificacion = os.path.getmtime(ruta_archivo)
    return max(0.0, (time.time() - tiempo_modificacion) / 60.0)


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


def evaluar_descarga_diaria(
    ruta_archivo: str,
    fecha_archivo_str: str,
    limite_minutos: float = 5.0,
    forzar: bool = False,
) -> dict:
    """
    Evalúa si un archivo diario (ZSDMX249 o ZSDMX267) requiere descarga.
    Regla: si la fecha de modificación del Excel es mayor a la fecha del archivo,
    ya no es necesario volver a descargarlo.

    Recibe:
        ruta_archivo (str): Ruta absoluta del archivo diario.
        fecha_archivo_str (str): Fecha del archivo en formato 'YYYYMMDD'.
        limite_minutos (float): Antigüedad mínima en minutos para refrescar.
        forzar (bool): Si es True, obliga la descarga sin evaluar antigüedad.

    Devuelve:
        dict: Respuesta BAPIRET2 con data={'requiere': bool, 'motivo': str}.
    """
    if forzar:
        return construir_respuesta_robot(
            "S", True, "Descarga forzada manualmente.",
            {"requiere": True, "motivo": "Descarga forzada manualmente"},
        )

    if not os.path.exists(ruta_archivo):
        return construir_respuesta_robot(
            "S", True, "Archivo inexistente, se requiere descarga.",
            {"requiere": True, "motivo": "No existe el archivo"},
        )

    fecha_mod_str = datetime.fromtimestamp(os.path.getmtime(ruta_archivo)).strftime("%Y%m%d")
    if fecha_mod_str > fecha_archivo_str:
        motivo = "Actualizado anteriormente"
        return construir_respuesta_robot(
            "S", True, motivo,
            {"requiere": False, "motivo": motivo},
        )

    antiguedad_min = calcular_antiguedad_minutos(ruta_archivo)
    if antiguedad_min is not None and antiguedad_min >= limite_minutos:
        motivo = f"Antigüedad {antiguedad_min:.1f} min >= {limite_minutos:.1f} min"
        return construir_respuesta_robot(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo},
        )

    motivo = f"Archivo reciente ({antiguedad_min:.1f} min < {limite_minutos:.1f} min)"
    return construir_respuesta_robot(
        "S", True, motivo,
        {"requiere": False, "motivo": motivo},
    )


def evaluar_descarga_mensual_fbl4n(
    ruta_archivo: str,
    anio: int,
    mes: int,
    es_mes_actual: bool,
    limite_minutos: float = 5.0,
    forzar: bool = False,
) -> dict:
    """
    Evalúa si el archivo mensual de FBL4N requiere descarga.
    Regla: para el mes anterior, si la fecha de actualización del Excel es mayor
    al último día de ese mes, ya no es necesario volver a descargarlo.

    Recibe:
        ruta_archivo (str): Ruta absoluta del archivo FBL4N_YYYYMM.xls.
        anio (int): Año del archivo.
        mes (int): Mes del archivo (1 a 12).
        es_mes_actual (bool): Indica si corresponde al mes en curso.
        limite_minutos (float): Antigüedad mínima en minutos para el mes en curso.
        forzar (bool): Si es True, obliga la descarga.

    Devuelve:
        dict: Respuesta BAPIRET2 con data={'requiere': bool, 'motivo': str}.
    """
    if forzar:
        return construir_respuesta_robot(
            "S", True, "Descarga forzada manualmente.",
            {"requiere": True, "motivo": "Descarga forzada manualmente"},
        )

    if not os.path.exists(ruta_archivo):
        return construir_respuesta_robot(
            "S", True, "Archivo inexistente, se requiere descarga.",
            {"requiere": True, "motivo": "No existe el archivo"},
        )

    fecha_mod = datetime.fromtimestamp(os.path.getmtime(ruta_archivo)).date()

    if not es_mes_actual:
        ultimo_dia_mes = calcular_ultimo_dia_mes(anio, mes).date()
        if fecha_mod > ultimo_dia_mes:
            motivo = "Actualizado anteriormente"
            return construir_respuesta_robot(
                "S", True, motivo,
                {"requiere": False, "motivo": motivo},
            )
        motivo = f"Mes anterior con modificación ({fecha_mod.strftime('%Y-%m-%d')}) <= cierre ({ultimo_dia_mes.strftime('%Y-%m-%d')})"
        return construir_respuesta_robot(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo},
        )

    antiguedad_min = calcular_antiguedad_minutos(ruta_archivo)
    if antiguedad_min is not None and antiguedad_min >= limite_minutos:
        motivo = f"Antigüedad {antiguedad_min:.1f} min >= {limite_minutos:.1f} min"
        return construir_respuesta_robot(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo},
        )

    motivo = f"Archivo reciente ({antiguedad_min:.1f} min < {limite_minutos:.1f} min)"
    return construir_respuesta_robot(
        "S", True, motivo,
        {"requiere": False, "motivo": motivo},
    )


def evaluar_descarga_mensual_vt16(
    ruta_archivo: str,
    es_mes_actual: bool,
    fecha_actual: Optional[datetime] = None,
    dia_cierre_mes_anterior: int = 4,
    limite_minutos: float = 5.0,
    forzar: bool = False,
) -> dict:
    """
    Evalúa si el archivo mensual de VT16 requiere descarga.
    Regla:
      - Mes en curso: descargar si no existe o si su antigüedad >= limite_minutos.
      - Mes anterior: durante los primeros 'dia_cierre_mes_anterior' días del mes se
        actualiza normalmente; a partir del día siguiente (ej. día 5), si ya fue
        modificado el día 4 o posterior, se omite definitivamente. Si su última
        modificación fue anterior al día 4, se actualiza una última vez para cerrar el mes.

    Recibe:
        ruta_archivo (str): Ruta absoluta del archivo VT16_YYYYMM.xls.
        es_mes_actual (bool): Indica si corresponde al mes en curso.
        fecha_actual (datetime | None): Fecha y hora de evaluación.
        dia_cierre_mes_anterior (int): Día de corte del mes actual (por defecto 4).
        limite_minutos (float): Antigüedad mínima en minutos para refrescar.
        forzar (bool): Si es True, obliga la descarga.

    Devuelve:
        dict: Respuesta BAPIRET2 con data={'requiere': bool, 'motivo': str}.
    """
    if forzar:
        return construir_respuesta_robot(
            "S", True, "Descarga forzada manualmente.",
            {"requiere": True, "motivo": "Descarga forzada manualmente"},
        )

    if not os.path.exists(ruta_archivo):
        return construir_respuesta_robot(
            "S", True, "Archivo inexistente, se requiere descarga.",
            {"requiere": True, "motivo": "No existe el archivo"},
        )

    hoy = fecha_actual or datetime.now()
    fecha_mod = datetime.fromtimestamp(os.path.getmtime(ruta_archivo)).date()

    if not es_mes_actual:
        dia_corte_seguro = max(1, min(int(dia_cierre_mes_anterior), 28))
        fecha_corte = datetime(hoy.year, hoy.month, dia_corte_seguro).date()

        if hoy.day > dia_corte_seguro:
            if fecha_mod >= fecha_corte:
                motivo = (
                    f"Mes anterior cerrado (modificado {fecha_mod.strftime('%Y-%m-%d')} "
                    f">= corte día {dia_corte_seguro})"
                )
                return construir_respuesta_robot(
                    "S", True, motivo,
                    {"requiere": False, "motivo": motivo},
                )
            motivo = (
                f"Cierre pendiente de mes anterior (modificado {fecha_mod.strftime('%Y-%m-%d')} "
                f"< corte día {dia_corte_seguro})"
            )
            return construir_respuesta_robot(
                "S", True, motivo,
                {"requiere": True, "motivo": motivo},
            )

    antiguedad_min = calcular_antiguedad_minutos(ruta_archivo)
    if antiguedad_min is not None and antiguedad_min >= limite_minutos:
        motivo = f"Antigüedad {antiguedad_min:.1f} min >= {limite_minutos:.1f} min"
        return construir_respuesta_robot(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo},
        )

    motivo = f"Archivo reciente ({antiguedad_min:.1f} min < {limite_minutos:.1f} min)"
    return construir_respuesta_robot(
        "S", True, motivo,
        {"requiere": False, "motivo": motivo},
    )


def evaluar_actualizacion_catalogos_diaria(
    directorio_parquet: Optional[str] = None,
    fecha_actual: Optional[datetime] = None,
) -> dict:
    """
    Verifica si los Parquets estáticos de catálogos deben regenerarse hoy.
    Se ejecutan una sola vez al día o si falta alguno de los 4 archivos.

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
        return construir_respuesta_robot(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo, "faltantes": faltantes},
        )

    if desactualizados:
        motivo = f"Primera actualización del día ({hoy_date.strftime('%Y-%m-%d')})"
        return construir_respuesta_robot(
            "S", True, motivo,
            {"requiere": True, "motivo": motivo, "faltantes": []},
        )

    motivo = f"Ya actualizados hoy ({hoy_date.strftime('%Y-%m-%d')})"
    return construir_respuesta_robot(
        "S", True, motivo,
        {"requiere": False, "motivo": motivo, "faltantes": []},
    )


class RobotDescargasManager:
    """
    Orquestador de negocio para el Robot de Descargas SAP y Generación de Parquets.
    Ejecuta las tareas operativas cada 5-10 minutos y los catálogos estáticos 1 vez al día.
    Omite explícitamente analizar_fbl4n y reprocesar_zsdmx249_rango.
    """

    def __init__(
        self,
        sap_manager: Optional[SAPManager] = None,
        descargas_manager: Optional[DescargasManager] = None,
    ):
        """Inicializa el gestor de SAP y el estado de control de detención."""
        self.sap_manager = sap_manager if sap_manager is not None else SAPManager()
        self.descargas_manager = (
            descargas_manager
            if descargas_manager is not None
            else DescargasManager(sap_manager=self.sap_manager)
        )
        self.detener_solicitado = False

    def solicitar_detencion(self):
        """Marca una bandera para detener el ciclo actual de forma segura entre pasos."""
        self.detener_solicitado = True

    def reiniciar_detencion(self):
        """Limpia la bandera de detención antes de iniciar un nuevo ciclo."""
        self.detener_solicitado = False

    def _emitir_estado(
        self,
        callback_estado: Optional[Callable[[str, str, str], None]],
        clave_tarea: str,
        estado: str,
        detalle: str,
    ):
        """Notifica a la interfaz gráfica el estado actual de una tarea."""
        if callback_estado is not None:
            try:
                callback_estado(clave_tarea, estado, detalle)
            except Exception:
                pass

    def ejecutar_actualizacion_catalogos(
        self,
        forzar: bool = False,
        directorio_parquet: Optional[str] = None,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """
        Ejecuta la generación de Parquets estáticos de catálogos (una vez al día o forzado).

        Recibe:
            forzar (bool): Si es True, regenera aunque ya se hayan actualizado hoy.
            directorio_parquet (str | None): Carpeta opcional de destino.
            callback_log (Callable | None): Callback para mensajes de consola/UI.
            callback_estado (Callable | None): Callback para actualizar estado en tabla UI.

        Devuelve:
            dict: Respuesta estándar BAPIRET2.
        """
        clave = "catalogos"
        try:
            evaluacion = evaluar_actualizacion_catalogos_diaria(directorio_parquet=directorio_parquet)
            requiere = forzar or bool(evaluacion.get("data", {}).get("requiere", True))
            motivo = "Actualización manual forzada" if forzar else evaluacion.get("message", "")

            if not requiere:
                registrar_log_consola("ℹ️", "CATÁLOGOS", f"Omitido: {motivo}", callback_log)
                self._emitir_estado(callback_estado, clave, "OMITIDO", motivo)
                return construir_respuesta_robot(
                    "S", True, motivo,
                    {"actualizado": False, "motivo": motivo},
                )

            self._emitir_estado(callback_estado, clave, "EN CURSO", motivo)
            registrar_log_consola("⏳", "CATÁLOGOS", f"Generando Parquets estáticos ({motivo})...", callback_log)
            resultado_cat = actualizar_todos_catalogos_parquet(directorio_parquet=directorio_parquet)

            if resultado_cat.get("estatus", False):
                mensaje_ok = "4 catálogos actualizados (centros, materiales, fechas, líneas)"
                registrar_log_consola("✅", "CATÁLOGOS", mensaje_ok, callback_log)
                self._emitir_estado(callback_estado, clave, "OK", mensaje_ok)
                return construir_respuesta_robot(
                    "S", True, mensaje_ok,
                    {"actualizado": True, "detalles": resultado_cat.get("detalles", {})},
                )

            mensaje_warn = resultado_cat.get("msg", "Algunos catálogos reportaron error.")
            registrar_log_consola("⚠️", "CATÁLOGOS", mensaje_warn, callback_log)
            self._emitir_estado(callback_estado, clave, "AVISO", mensaje_warn)
            return construir_respuesta_robot(
                "W", False, mensaje_warn,
                {"actualizado": False, "detalles": resultado_cat.get("detalles", {})},
            )
        except Exception as exc:
            mensaje_err = f"Error actualizando catálogos: {exc}"
            registrar_log_consola("❌", "CATÁLOGOS", mensaje_err, callback_log)
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, None)

    def _descargar_zsdmx389(
        self,
        ruta_base_drive: str,
        limite_minutos: float,
        forzar: bool,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Descarga ZSDMX389 (pendientes y en_proceso) respetando el límite de minutos."""
        clave = "zsdmx389"
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Evaluando pendientes y en proceso...")
        try:
            ruta_pendientes = os.path.join(ruta_base_drive, "zsdmx389", "pendientes")
            ruta_en_proceso = os.path.join(ruta_base_drive, "zsdmx389", "en_proceso")
            os.makedirs(ruta_pendientes, exist_ok=True)
            os.makedirs(ruta_en_proceso, exist_ok=True)

            hoy = datetime.now()
            fecha_str = hoy.strftime("%Y%m%d")
            fch_in = f"01.01.{hoy.year}"
            fch_fn = f"31.12.{hoy.year}"

            objetivos = [
                ("pendientes", ruta_pendientes, f"ZSDMX389_pendientes_{fecha_str}.csv", ""),
                ("en_proceso", ruta_en_proceso, f"ZSDMX389_en_proceso_{fecha_str}.csv", "IGUAL_C"),
            ]

            descargados = 0
            omitidos = 0
            errores = []

            for tipo_archivo, carpeta, nombre_archivo, filtro_transporte in objetivos:
                if self.detener_solicitado:
                    break
                ruta_archivo = os.path.join(carpeta, nombre_archivo)
                antiguedad = calcular_antiguedad_minutos(ruta_archivo)
                debe_descargar = forzar or (antiguedad is None) or (antiguedad >= limite_minutos)

                if debe_descargar:
                    registrar_log_consola("⏳", "ZSDMX389", f"Descargando {nombre_archivo}...", callback_log)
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
                        registrar_log_consola("✅", "ZSDMX389", f"{nombre_archivo} descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error descargando {nombre_archivo}")
                        errores.append(f"{tipo_archivo}: {msg_err}")
                        registrar_log_consola("❌", "ZSDMX389", msg_err, callback_log)
                else:
                    omitidos += 1
                    registrar_log_consola(
                        "ℹ️", "ZSDMX389",
                        f"Omitido {nombre_archivo} (reciente: {antiguedad:.1f} min).",
                        callback_log,
                    )

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            if errores:
                mensaje_err = f"{resumen} | Errores: {'; '.join(errores)}"
                self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
                return construir_respuesta_robot(
                    "E", False, mensaje_err,
                    {"descargados": descargados, "omitidos": omitidos, "errores": errores},
                )

            estado_ui = "OK" if descargados > 0 else "OMITIDO"
            self._emitir_estado(callback_estado, clave, estado_ui, resumen)
            return construir_respuesta_robot(
                "S", True, resumen,
                {"descargados": descargados, "omitidos": omitidos, "errores": []},
            )
        except Exception as exc:
            mensaje_err = f"Falla crítica en ZSDMX389: {exc}"
            registrar_log_consola("❌", "ZSDMX389", mensaje_err, callback_log)
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, None)

    def _descargar_zsdmx249(
        self,
        ruta_base_drive: str,
        dias_atras: int,
        limite_minutos: float,
        forzar: bool,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Descarga ZSDMX249 de los últimos 'dias_atras' días aplicando regla de fecha de actualización."""
        clave = "zsdmx249"
        self._emitir_estado(callback_estado, clave, "EN CURSO", f"Evaluando últimos {dias_atras} días...")
        try:
            carpeta_249 = os.path.join(ruta_base_drive, "zsdmx249")
            os.makedirs(carpeta_249, exist_ok=True)
            hoy = datetime.now()

            descargados = 0
            omitidos = 0
            errores = []

            for offset_dia in range(dias_atras + 1):
                if self.detener_solicitado:
                    break
                fecha_dia = hoy - timedelta(days=offset_dia)
                fecha_str = fecha_dia.strftime("%Y%m%d")
                fecha_sap = fecha_dia.strftime("%d.%m.%Y")
                nombre_base = f"zsdmx249_{fecha_str}"
                ruta_archivo = os.path.join(carpeta_249, f"{nombre_base}.xls")

                evaluacion = evaluar_descarga_diaria(
                    ruta_archivo=ruta_archivo,
                    fecha_archivo_str=fecha_str,
                    limite_minutos=limite_minutos,
                    forzar=forzar,
                )
                requiere = evaluacion["data"]["requiere"]
                motivo = evaluacion["data"]["motivo"]

                if requiere:
                    registrar_log_consola("⏳", "ZSDMX249", f"Descargando {nombre_base}.xls ({motivo})...", callback_log)
                    respuesta_sap = self.sap_manager.zsdmx249(
                        path_descarga=carpeta_249,
                        nom_archivo=nombre_base,
                        extension="xls",
                        fch_in_sm_real=fecha_sap,
                        fch_fn_sm_real=fecha_sap,
                        lay_out="/$ZQL_ROBOT",
                        org_vta="0152",
                        c_exp="*",
                        descargar=True,
                    )
                    if respuesta_sap.get("estatus", False):
                        descargados += 1
                        registrar_log_consola("✅", "ZSDMX249", f"{nombre_base}.xls descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error en SAP para {nombre_base}")
                        errores.append(f"{fecha_str}: {msg_err}")
                        registrar_log_consola("❌", "ZSDMX249", f"{fecha_sap}: {msg_err}", callback_log)
                    time.sleep(1)
                else:
                    omitidos += 1
                    registrar_log_consola("ℹ️", "ZSDMX249", f"Omitido {nombre_base}.xls ({motivo}).", callback_log)

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            if errores:
                mensaje_err = f"{resumen} | Errores: {len(errores)}"
                self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
                return construir_respuesta_robot(
                    "E", False, mensaje_err,
                    {"descargados": descargados, "omitidos": omitidos, "errores": errores},
                )

            estado_ui = "OK" if descargados > 0 else "OMITIDO"
            self._emitir_estado(callback_estado, clave, estado_ui, resumen)
            return construir_respuesta_robot(
                "S", True, resumen,
                {"descargados": descargados, "omitidos": omitidos, "errores": []},
            )
        except Exception as exc:
            mensaje_err = f"Falla crítica en ZSDMX249: {exc}"
            registrar_log_consola("❌", "ZSDMX249", mensaje_err, callback_log)
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, None)

    def _descargar_zsdmx267(
        self,
        ruta_base_drive: str,
        dias_atras: int,
        limite_minutos: float,
        forzar: bool,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Descarga ZSDMX267 de los últimos 'dias_atras' días aplicando regla de fecha de actualización."""
        clave = "zsdmx267"
        self._emitir_estado(callback_estado, clave, "EN CURSO", f"Evaluando últimos {dias_atras} días...")
        try:
            carpeta_267 = os.path.join(ruta_base_drive, "zsdmx267")
            os.makedirs(carpeta_267, exist_ok=True)
            hoy = datetime.now()

            descargados = 0
            omitidos = 0
            errores = []

            for offset_dia in range(dias_atras + 1):
                if self.detener_solicitado:
                    break
                fecha_dia = hoy - timedelta(days=offset_dia)
                fecha_str = fecha_dia.strftime("%Y%m%d")
                fecha_sap = fecha_dia.strftime("%d.%m.%Y")
                nombre_base = f"zsdmx267_{fecha_str}"
                ruta_archivo = os.path.join(carpeta_267, f"{nombre_base}.xls")

                evaluacion = evaluar_descarga_diaria(
                    ruta_archivo=ruta_archivo,
                    fecha_archivo_str=fecha_str,
                    limite_minutos=limite_minutos,
                    forzar=forzar,
                )
                requiere = evaluacion["data"]["requiere"]
                motivo = evaluacion["data"]["motivo"]

                if requiere:
                    registrar_log_consola("⏳", "ZSDMX267", f"Descargando {nombre_base}.xls ({motivo})...", callback_log)
                    respuesta_sap = self.sap_manager.zsdmx267(
                        path_descarga=carpeta_267,
                        nom_archivo=nombre_base,
                        extension="xls",
                        fch_in=fecha_sap,
                        fch_fn=fecha_sap,
                        descargar=True,
                    )
                    if respuesta_sap.get("estatus", False):
                        descargados += 1
                        registrar_log_consola("✅", "ZSDMX267", f"{nombre_base}.xls descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error en SAP para {nombre_base}")
                        errores.append(f"{fecha_str}: {msg_err}")
                        registrar_log_consola("❌", "ZSDMX267", f"{fecha_sap}: {msg_err}", callback_log)
                    time.sleep(1)
                else:
                    omitidos += 1
                    registrar_log_consola("ℹ️", "ZSDMX267", f"Omitido {nombre_base}.xls ({motivo}).", callback_log)

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            if errores:
                mensaje_err = f"{resumen} | Errores: {len(errores)}"
                self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
                return construir_respuesta_robot(
                    "E", False, mensaje_err,
                    {"descargados": descargados, "omitidos": omitidos, "errores": errores},
                )

            estado_ui = "OK" if descargados > 0 else "OMITIDO"
            self._emitir_estado(callback_estado, clave, estado_ui, resumen)
            return construir_respuesta_robot(
                "S", True, resumen,
                {"descargados": descargados, "omitidos": omitidos, "errores": []},
            )
        except Exception as exc:
            mensaje_err = f"Falla crítica en ZSDMX267: {exc}"
            registrar_log_consola("❌", "ZSDMX267", mensaje_err, callback_log)
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, None)

    def _descargar_vt16(
        self,
        periodos_mensuales: list,
        dia_cierre_mes_anterior: int,
        limite_minutos: float,
        forzar: bool,
        ruta_base_override: Optional[str] = None,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Descarga VT16 para los meses operativos aplicando la regla de cierre del día 4."""
        clave = "vt16"
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Evaluando periodos mensuales...")
        try:
            hoy = datetime.now()
            descargados = 0
            omitidos = 0
            errores = []

            for periodo in periodos_mensuales:
                if self.detener_solicitado:
                    break
                anio = periodo["anio"]
                mes = periodo["mes"]
                es_mes_actual = periodo["es_mes_actual"]
                fecha_str = f"{anio}{mes:02d}"

                ruta_anio = ruta_base_override if (ruta_base_override and anio == hoy.year) else obtener_ruta_base_drive_por_anio(anio)
                carpeta_vt16 = os.path.join(ruta_anio, "vt16")
                os.makedirs(carpeta_vt16, exist_ok=True)

                nombre_base = f"VT16_{fecha_str}"
                ruta_archivo = os.path.join(carpeta_vt16, f"{nombre_base}.xls")

                evaluacion = evaluar_descarga_mensual_vt16(
                    ruta_archivo=ruta_archivo,
                    es_mes_actual=es_mes_actual,
                    fecha_actual=hoy,
                    dia_cierre_mes_anterior=dia_cierre_mes_anterior,
                    limite_minutos=limite_minutos,
                    forzar=forzar,
                )
                requiere = evaluacion["data"]["requiere"]
                motivo = evaluacion["data"]["motivo"]

                if requiere:
                    primer_dia = datetime(anio, mes, 1)
                    fch_in = primer_dia.strftime("%d.%m.%Y")
                    fch_fn = hoy.strftime("%d.%m.%Y") if es_mes_actual else calcular_ultimo_dia_mes(anio, mes).strftime("%d.%m.%Y")

                    registrar_log_consola("⏳", "VT16", f"Descargando {nombre_base}.xls ({motivo})...", callback_log)
                    respuesta_sap = self.sap_manager.vt16(
                        path_descarga=carpeta_vt16,
                        nom_archivo=nombre_base,
                        extension="xls",
                        fch_in=fch_in,
                        fch_fn=fch_fn,
                        centro_exp="",
                        status_global_in="1",
                        status_global_fn="7",
                        lay_out="/$ZQL_ROBOT",
                        descargar=True,
                    )
                    if respuesta_sap.get("estatus", False):
                        descargados += 1
                        registrar_log_consola("✅", "VT16", f"{nombre_base}.xls descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error en SAP para {nombre_base}")
                        errores.append(f"{fecha_str}: {msg_err}")
                        registrar_log_consola("❌", "VT16", f"{fecha_str}: {msg_err}", callback_log)
                else:
                    omitidos += 1
                    registrar_log_consola("ℹ️", "VT16", f"Omitido {nombre_base}.xls ({motivo}).", callback_log)

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            if errores:
                mensaje_err = f"{resumen} | Errores: {len(errores)}"
                self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
                return construir_respuesta_robot(
                    "E", False, mensaje_err,
                    {"descargados": descargados, "omitidos": omitidos, "errores": errores},
                )

            estado_ui = "OK" if descargados > 0 else "OMITIDO"
            self._emitir_estado(callback_estado, clave, estado_ui, resumen)
            return construir_respuesta_robot(
                "S", True, resumen,
                {"descargados": descargados, "omitidos": omitidos, "errores": []},
            )
        except Exception as exc:
            mensaje_err = f"Falla crítica en VT16: {exc}"
            registrar_log_consola("❌", "VT16", mensaje_err, callback_log)
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, None)

    def _descargar_fbl4n(
        self,
        periodos_mensuales: list,
        limite_minutos: float,
        forzar: bool,
        ruta_base_override: Optional[str] = None,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Descarga FBL4N para los meses operativos omitiendo meses cerrados ya actualizados."""
        clave = "fbl4n"
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Evaluando periodos mensuales...")
        try:
            hoy = datetime.now()
            descargados = 0
            omitidos = 0
            errores = []

            for periodo in periodos_mensuales:
                if self.detener_solicitado:
                    break
                anio = periodo["anio"]
                mes = periodo["mes"]
                es_mes_actual = periodo["es_mes_actual"]
                fecha_str = f"{anio}{mes:02d}"

                ruta_anio = ruta_base_override if (ruta_base_override and anio == hoy.year) else obtener_ruta_base_drive_por_anio(anio)
                carpeta_fbl4n = os.path.join(ruta_anio, "fbl4n")
                os.makedirs(carpeta_fbl4n, exist_ok=True)

                nombre_base = f"FBL4N_{fecha_str}"
                ruta_archivo = os.path.join(carpeta_fbl4n, f"{nombre_base}.xls")

                evaluacion = evaluar_descarga_mensual_fbl4n(
                    ruta_archivo=ruta_archivo,
                    anio=anio,
                    mes=mes,
                    es_mes_actual=es_mes_actual,
                    limite_minutos=limite_minutos,
                    forzar=forzar,
                )
                requiere = evaluacion["data"]["requiere"]
                motivo = evaluacion["data"]["motivo"]

                if requiere:
                    primer_dia = datetime(anio, mes, 1)
                    fch_in = primer_dia.strftime("%d.%m.%Y")
                    fch_fn = hoy.strftime("%d.%m.%Y") if es_mes_actual else calcular_ultimo_dia_mes(anio, mes).strftime("%d.%m.%Y")

                    registrar_log_consola("⏳", "FBL4N", f"Descargando {nombre_base}.xls ({motivo})...", callback_log)
                    respuesta_sap = self.sap_manager.fbl4n(
                        path_descarga=carpeta_fbl4n,
                        nom_archivo=nombre_base,
                        extension="xls",
                        fch_in=fch_in,
                        fch_fn=fch_fn,
                        cta_mayor="641211091",
                        sociedad="3022",
                        lay_out="/ZQL_FLETES",
                        descargar=True,
                    )
                    if respuesta_sap.get("estatus", False):
                        descargados += 1
                        registrar_log_consola("✅", "FBL4N", f"{nombre_base}.xls descargado.", callback_log)
                    else:
                        msg_err = respuesta_sap.get("msg", f"Error en SAP para {nombre_base}")
                        errores.append(f"{fecha_str}: {msg_err}")
                        registrar_log_consola("❌", "FBL4N", f"{fecha_str}: {msg_err}", callback_log)
                else:
                    omitidos += 1
                    registrar_log_consola("ℹ️", "FBL4N", f"Omitido {nombre_base}.xls ({motivo}).", callback_log)

            resumen = f"Descargados: {descargados} | Omitidos: {omitidos}"
            if errores:
                mensaje_err = f"{resumen} | Errores: {len(errores)}"
                self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
                return construir_respuesta_robot(
                    "E", False, mensaje_err,
                    {"descargados": descargados, "omitidos": omitidos, "errores": errores},
                )

            estado_ui = "OK" if descargados > 0 else "OMITIDO"
            self._emitir_estado(callback_estado, clave, estado_ui, resumen)
            return construir_respuesta_robot(
                "S", True, resumen,
                {"descargados": descargados, "omitidos": omitidos, "errores": []},
            )
        except Exception as exc:
            mensaje_err = f"Falla crítica en FBL4N: {exc}"
            registrar_log_consola("❌", "FBL4N", mensaje_err, callback_log)
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, None)

    def _actualizar_parquets_operativos(
        self,
        ruta_base_drive: str,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Actualiza los Parquets operativos (vt16 -> 389 -> 249 -> 267 -> fbl4n)."""
        clave = "parquets_operativos"
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Consolidando vt16, 389, 249, 267 y fbl4n...")
        try:
            registrar_log_consola("💾", "PARQUETS", "Actualizando Parquets operativos...", callback_log)
            resultado_pq = actualizar_parquets_operativos(ruta_base_drive=ruta_base_drive)

            if resultado_pq.get("estatus", False):
                mensaje_ok = "Parquets operativos actualizados (vt16, 389, 249, 267, fbl4n)"
                registrar_log_consola("✅", "PARQUETS", mensaje_ok, callback_log)
                self._emitir_estado(callback_estado, clave, "OK", mensaje_ok)
                return construir_respuesta_robot("S", True, mensaje_ok, resultado_pq.get("detalles", {}))

            mensaje_warn = resultado_pq.get("msg", "Algunos Parquets operativos reportaron avisos.")
            registrar_log_consola("⚠️", "PARQUETS", mensaje_warn, callback_log)
            self._emitir_estado(callback_estado, clave, "AVISO", mensaje_warn)
            return construir_respuesta_robot("W", False, mensaje_warn, resultado_pq.get("detalles", {}))
        except Exception as exc:
            mensaje_err = f"Error actualizando Parquets operativos: {exc}"
            registrar_log_consola("❌", "PARQUETS", mensaje_err, callback_log)
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, None)

    def ejecutar_ciclo_operativo(
        self,
        intervalo_minutos: int = 9,
        dias_atras: int = 5,
        dia_cierre_vt16: int = 4,
        forzar_descargas: bool = False,
        ruta_base_drive: Optional[str] = None,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
        callback_progreso: Optional[Callable[[int], None]] = None,
    ) -> dict:
        """
        Ejecuta un ciclo completo de la rutina operativa del robot:
          1. Catálogos estáticos (solo 1 vez al día).
          2. Descargas SAP operativas: ZSDMX389, ZSDMX249, ZSDMX267, VT16 y FBL4N.
          3. Actualización de Parquets operativos.
        Omite explícitamente analizar_fbl4n y reprocesar_zsdmx249_rango.

        Recibe:
            intervalo_minutos (int): Intervalo configurado entre ciclos (5-10 min).
            dias_atras (int): Ventana de días hacia atrás para 249/267 y mes previo.
            dia_cierre_vt16 (int): Día de corte del mes actual para cerrar VT16 del mes previo.
            forzar_descargas (bool): Si es True, ignora antigüedad en el ciclo actual.
            ruta_base_drive (str | None): Ruta base opcional en OneDrive.
            callback_log (Callable | None): Callback de mensajes para UI.
            callback_estado (Callable | None): Callback de estado por tarea para UI.
            callback_progreso (Callable | None): Callback numérico (0-100) para barra de progreso.

        Devuelve:
            dict: Respuesta estándar BAPIRET2 con el resumen de todas las tareas.
        """
        self.reiniciar_detencion()
        inicio_ciclo = time.time()
        ruta_activa = ruta_base_drive or obtener_ruta_base_drive_por_anio()
        # Tolerancia de 0.5 min para evitar que un ciclo exacto de 5 min se omita por milisegundos
        limite_efectivo = max(1.0, float(intervalo_minutos) - 0.5)
        periodos_mensuales = calcular_meses_operativos(dias_atras=dias_atras)

        registrar_log_consola(
            "🔄", "ROBOT",
            f"Iniciando ciclo operativo (intervalo={intervalo_minutos}m, dias_atras={dias_atras}, corte_vt16=día {dia_cierre_vt16}).",
            callback_log,
        )

        pasos = [
            (
                "catalogos",
                15,
                lambda: self.ejecutar_actualizacion_catalogos(
                    forzar=False,
                    callback_log=callback_log,
                    callback_estado=callback_estado,
                ),
            ),
            (
                "zsdmx389",
                30,
                lambda: self._descargar_zsdmx389(
                    ruta_base_drive=ruta_activa,
                    limite_minutos=limite_efectivo,
                    forzar=forzar_descargas,
                    callback_log=callback_log,
                    callback_estado=callback_estado,
                ),
            ),
            (
                "zsdmx249",
                45,
                lambda: self._descargar_zsdmx249(
                    ruta_base_drive=ruta_activa,
                    dias_atras=dias_atras,
                    limite_minutos=limite_efectivo,
                    forzar=forzar_descargas,
                    callback_log=callback_log,
                    callback_estado=callback_estado,
                ),
            ),
            (
                "zsdmx267",
                60,
                lambda: self._descargar_zsdmx267(
                    ruta_base_drive=ruta_activa,
                    dias_atras=dias_atras,
                    limite_minutos=limite_efectivo,
                    forzar=forzar_descargas,
                    callback_log=callback_log,
                    callback_estado=callback_estado,
                ),
            ),
            (
                "vt16",
                75,
                lambda: self._descargar_vt16(
                    periodos_mensuales=periodos_mensuales,
                    dia_cierre_mes_anterior=dia_cierre_vt16,
                    limite_minutos=limite_efectivo,
                    forzar=forzar_descargas,
                    ruta_base_override=ruta_base_drive,
                    callback_log=callback_log,
                    callback_estado=callback_estado,
                ),
            ),
            (
                "fbl4n",
                88,
                lambda: self._descargar_fbl4n(
                    periodos_mensuales=periodos_mensuales,
                    limite_minutos=limite_efectivo,
                    forzar=forzar_descargas,
                    ruta_base_override=ruta_base_drive,
                    callback_log=callback_log,
                    callback_estado=callback_estado,
                ),
            ),
            (
                "parquets_operativos",
                100,
                lambda: self._actualizar_parquets_operativos(
                    ruta_base_drive=ruta_activa,
                    callback_log=callback_log,
                    callback_estado=callback_estado,
                ),
            ),
        ]

        resultados = {}
        hubo_error = False
        hubo_aviso = False

        for nombre_paso, porcentaje, funcion_paso in pasos:
            if self.detener_solicitado:
                registrar_log_consola("⚠️", "ROBOT", f"Ciclo detenido por el usuario antes de '{nombre_paso}'.", callback_log)
                return construir_respuesta_robot(
                    "W", False, "Ciclo detenido por el usuario.",
                    {"resultados": resultados, "duracion_seg": round(time.time() - inicio_ciclo, 1)},
                )

            respuesta_paso = funcion_paso()
            resultados[nombre_paso] = respuesta_paso

            if respuesta_paso.get("type") == "E":
                hubo_error = True
            elif respuesta_paso.get("type") == "W":
                hubo_aviso = True

            if callback_progreso is not None:
                try:
                    callback_progreso(porcentaje)
                except Exception:
                    pass

        duracion_seg = round(time.time() - inicio_ciclo, 1)
        if hubo_error:
            mensaje_final = f"Ciclo finalizado con errores en {duracion_seg}s."
            registrar_log_consola("❌", "ROBOT", mensaje_final, callback_log)
            return construir_respuesta_robot(
                "E", False, mensaje_final,
                {"resultados": resultados, "duracion_seg": duracion_seg},
            )

        if hubo_aviso:
            mensaje_final = f"Ciclo finalizado con avisos en {duracion_seg}s."
            registrar_log_consola("⚠️", "ROBOT", mensaje_final, callback_log)
            return construir_respuesta_robot(
                "W", True, mensaje_final,
                {"resultados": resultados, "duracion_seg": duracion_seg},
            )

        mensaje_final = f"Ciclo completado con éxito en {duracion_seg}s."
        registrar_log_consola("✅", "ROBOT", mensaje_final, callback_log)
        return construir_respuesta_robot(
            "S", True, mensaje_final,
            {"resultados": resultados, "duracion_seg": duracion_seg},
        )
