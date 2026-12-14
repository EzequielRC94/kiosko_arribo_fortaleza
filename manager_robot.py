# manager_robot.py
import time
from typing import Callable, Optional

from manager_descargas import (
    DescargasManager,
    calcular_meses_operativos,
    construir_respuesta_descargas,
    obtener_ruta_base_drive_por_anio,
    registrar_log_descargas,
)


construir_respuesta_robot = construir_respuesta_descargas
registrar_log_consola = registrar_log_descargas


class RobotDescargasManager:
    """
    Orquestador de backend para ZQL SafeFlow — Robot SAP & Parquets.
    Delega todas las descargas SAP y actualizaciones de Parquets a DescargasManager
    siguiendo el flujo de capas:
      gui_robot_descargas -> manager_robot -> manager_descargas -> manager_sap / parquets
    """

    def __init__(self, descargas_manager: Optional[DescargasManager] = None):
        """Inicializa el gestor de descargas y la bandera de detención segura."""
        self.descargas_manager = (
            descargas_manager if descargas_manager is not None else DescargasManager()
        )
        self.detener_solicitado = False

    def solicitar_detencion(self):
        """Marca una bandera para detener el ciclo actual de forma segura entre pasos."""
        self.detener_solicitado = True

    def reiniciar_detencion(self):
        """Limpia la bandera de detención antes de iniciar un nuevo ciclo."""
        self.detener_solicitado = False

    def _esta_detenido(self) -> bool:
        """Indica si el usuario solicitó detener el ciclo en curso."""
        return bool(self.detener_solicitado)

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
        Orquesta la actualización diaria (o manual forzada) de los Parquets estáticos
        de catálogos a través de DescargasManager.

        Recibe:
            forzar (bool): Si es True, regenera aunque ya se hayan actualizado hoy.
            directorio_parquet (str | None): Carpeta opcional de destino.
            callback_log (Callable | None): Callback para mensajes de bitácora.
            callback_estado (Callable | None): Callback para estado en tabla UI.

        Devuelve:
            dict: Respuesta estándar BAPIRET2.
        """
        clave = "catalogos"
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Evaluando catálogos...")
        respuesta = self.descargas_manager.actualizar_parquets_catalogos(
            forzar=forzar,
            directorio_parquet=directorio_parquet,
            callback_log=callback_log,
        )
        datos = respuesta.get("data") or {}
        if respuesta.get("type") == "E":
            self._emitir_estado(callback_estado, clave, "ERROR", respuesta.get("message", ""))
        elif respuesta.get("type") == "W":
            self._emitir_estado(callback_estado, clave, "AVISO", respuesta.get("message", ""))
        elif datos.get("actualizado", False):
            self._emitir_estado(callback_estado, clave, "OK", respuesta.get("message", ""))
        else:
            self._emitir_estado(callback_estado, clave, "OMITIDO", respuesta.get("message", ""))
        return respuesta

    def _orquestar_descarga_simple(
        self,
        clave: str,
        funcion_descarga: Callable[[], dict],
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Ejecuta una tarea de DescargasManager y traduce su BAPIRET2 al estado de UI."""
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Procesando...")
        respuesta = funcion_descarga()
        datos = respuesta.get("data") or {}
        if respuesta.get("type") == "E":
            self._emitir_estado(callback_estado, clave, "ERROR", respuesta.get("message", ""))
        elif datos.get("descargados", 0) > 0:
            self._emitir_estado(callback_estado, clave, "OK", respuesta.get("message", ""))
        else:
            self._emitir_estado(callback_estado, clave, "OMITIDO", respuesta.get("message", ""))
        return respuesta

    def _orquestar_descarga_mensual(
        self,
        clave: str,
        periodos_mensuales: list,
        ejecutar_periodo: Callable[[dict], dict],
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """
        Ejecuta una descarga mensual (VT16 o FBL4N) para todos los periodos operativos
        y consolida el resultado en una única respuesta BAPIRET2.
        Si SAP responde falta de autorización (FBL4N), lo marca como OMITIDO sin error.
        """
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Evaluando periodos mensuales...")
        total_descargados = 0
        total_omitidos = 0
        hubo_sin_autorizacion = False
        errores = []

        for periodo in periodos_mensuales:
            if self._esta_detenido():
                break
            resp_periodo = ejecutar_periodo(periodo)
            datos_p = resp_periodo.get("data") or {}
            total_descargados += int(datos_p.get("descargados", 0))
            total_omitidos += int(datos_p.get("omitidos", 0))

            if datos_p.get("sin_autorizacion", False):
                hubo_sin_autorizacion = True
                break

            if resp_periodo.get("type") == "E":
                errores.append(resp_periodo.get("message", "Error en descarga mensual"))

        datos_finales = {
            "descargados": total_descargados,
            "omitidos": total_omitidos,
            "sin_autorizacion": hubo_sin_autorizacion,
            "errores": errores,
        }

        if errores:
            mensaje_err = f"Errores en {clave.upper()}: {'; '.join(errores)}"
            self._emitir_estado(callback_estado, clave, "ERROR", mensaje_err)
            return construir_respuesta_robot("E", False, mensaje_err, datos_finales)

        if hubo_sin_autorizacion:
            mensaje_omitido = "Omitido (sin autorización SAP para la transacción)."
            self._emitir_estado(callback_estado, clave, "OMITIDO", mensaje_omitido)
            return construir_respuesta_robot("S", True, mensaje_omitido, datos_finales)

        resumen = f"Descargados: {total_descargados} | Omitidos: {total_omitidos}"
        estado_ui = "OK" if total_descargados > 0 else "OMITIDO"
        self._emitir_estado(callback_estado, clave, estado_ui, resumen)
        return construir_respuesta_robot("S", True, resumen, datos_finales)

    def _orquestar_parquets_operativos(
        self,
        ruta_base_drive: str,
        callback_log: Optional[Callable[[str], None]] = None,
        callback_estado: Optional[Callable[[str, str, str], None]] = None,
    ) -> dict:
        """Dispara la actualización de Parquets operativos a través de DescargasManager."""
        clave = "parquets_operativos"
        self._emitir_estado(callback_estado, clave, "EN CURSO", "Consolidando Parquets...")
        respuesta = self.descargas_manager.actualizar_parquets_operativos(
            ruta_base_drive=ruta_base_drive,
            callback_log=callback_log,
        )
        if respuesta.get("type") == "E":
            self._emitir_estado(callback_estado, clave, "ERROR", respuesta.get("message", ""))
        elif respuesta.get("type") == "W":
            self._emitir_estado(callback_estado, clave, "AVISO", respuesta.get("message", ""))
        else:
            self._emitir_estado(callback_estado, clave, "OK", respuesta.get("message", ""))
        return respuesta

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
        Ejecuta un ciclo completo de la rutina operativa del robot delegando
        todas las operaciones a DescargasManager:
          1. Catálogos estáticos (solo 1 vez al día).
          2. Descargas SAP: ZSDMX389, ZSDMX249, ZSDMX267, VT16 y FBL4N.
          3. Actualización de Parquets operativos.

        Recibe:
            intervalo_minutos (int): Intervalo configurado entre ciclos (por defecto 9 min).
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
                lambda: self._orquestar_descarga_simple(
                    clave="zsdmx389",
                    funcion_descarga=lambda: self.descargas_manager.descargar_zsdmx389(
                        ruta_base_drive=ruta_activa,
                        tipo_descarga="ambos",
                        limite_minutos=limite_efectivo,
                        forzar=forzar_descargas,
                        callback_log=callback_log,
                        verificar_detencion=self._esta_detenido,
                    ),
                    callback_estado=callback_estado,
                ),
            ),
            (
                "zsdmx249",
                45,
                lambda: self._orquestar_descarga_simple(
                    clave="zsdmx249",
                    funcion_descarga=lambda: self.descargas_manager.descargar_zsdmx249(
                        ruta_base_drive=ruta_activa,
                        dias_atras=dias_atras,
                        extension="xls",
                        limite_minutos=limite_efectivo,
                        forzar=forzar_descargas,
                        callback_log=callback_log,
                        verificar_detencion=self._esta_detenido,
                    ),
                    callback_estado=callback_estado,
                ),
            ),
            (
                "zsdmx267",
                60,
                lambda: self._orquestar_descarga_simple(
                    clave="zsdmx267",
                    funcion_descarga=lambda: self.descargas_manager.descargar_zsdmx267(
                        ruta_base_drive=ruta_activa,
                        dias_atras=dias_atras,
                        extension="xls",
                        limite_minutos=limite_efectivo,
                        forzar=forzar_descargas,
                        callback_log=callback_log,
                        verificar_detencion=self._esta_detenido,
                    ),
                    callback_estado=callback_estado,
                ),
            ),
            (
                "vt16",
                75,
                lambda: self._orquestar_descarga_mensual(
                    clave="vt16",
                    periodos_mensuales=periodos_mensuales,
                    ejecutar_periodo=lambda periodo: self.descargas_manager.descargar_vt16(
                        ruta_base_drive=ruta_base_drive,
                        mes=str(periodo["mes"]),
                        anio=periodo["anio"],
                        extension="xls",
                        limite_minutos=limite_efectivo,
                        dia_cierre_mes_anterior=dia_cierre_vt16,
                        forzar=forzar_descargas,
                        callback_log=callback_log,
                    ),
                    callback_estado=callback_estado,
                ),
            ),
            (
                "fbl4n",
                88,
                lambda: self._orquestar_descarga_mensual(
                    clave="fbl4n",
                    periodos_mensuales=periodos_mensuales,
                    ejecutar_periodo=lambda periodo: self.descargas_manager.descargar_fbl4n(
                        ruta_base_drive=ruta_base_drive,
                        mes=str(periodo["mes"]),
                        anio=periodo["anio"],
                        extension="xls",
                        limite_minutos=limite_efectivo,
                        forzar=forzar_descargas,
                        callback_log=callback_log,
                    ),
                    callback_estado=callback_estado,
                ),
            ),
            (
                "parquets_operativos",
                100,
                lambda: self._orquestar_parquets_operativos(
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
            if self._esta_detenido():
                registrar_log_consola(
                    "⚠️", "ROBOT",
                    f"Ciclo detenido por el usuario antes de '{nombre_paso}'.",
                    callback_log,
                )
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
