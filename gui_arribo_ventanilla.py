# gui_arribo_ventanilla.py
"""
Punto de Entrada Operativo Ventanilla — Auto-Arribo con 3 Planes de Trabajo (PyQt5).

Reemplaza/renombra al antiguo `gui_arribo.py`.
Instancia la misma vista compartida `GuiArriboFront` conectada a `ArribosManager`
en modo `"ventanilla"`:
  - Plan A: CloudFort Web Services JSON (cuando hay conexión con cada WS).
  - Plan B: SAP GUI (`SAPManager`) si algún WS pierde comunicación.
  - Plan C: Contingencia local (`389_pendientes` vía `parquets.obtener_df_389` y `arribos.xlsx`)
            cuando no hay SAP disponible o no hay internet.
"""
import os
import sys
import time
from datetime import datetime
from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QTimer

from session_data import SessionData
from manager_sap import SAPManager
from manager_cloudfort import CloudFortManager
from manager_logs import LogManager
from manager_descargas import DescargasManager, evaluar_descarga_diaria
from mailer import EmailManager
from manager_arribos import ArribosManager, MODO_VENTANILLA
from gui_arribo_front import GuiArriboFront
from gui_selector_planta import obtener_configuracion_inicial


class GuiArriboVentanilla(GuiArriboFront):
    """
    Ventanilla de Arribos (Plan A: CloudFort WS -> Plan B: SAP GUI -> Plan C: Contingencia Local):
    - Hereda 100% de la interfaz compartida `GuiArriboFront` (sin duplicidad visual).
    - `validar_placa` consulta siempre el WS productivo en línea (`getDataArriveStatus`).
    - Mantiene servicios de fondo de ventanilla (SAP Keep-Alive, descarga periódica
      de respaldo ZSDMX389 y sincronización de contingencias al recuperar red).
    - Compatible con apertura en modo satélite desde `gui_bascula.py` (`modo_bascula=True`).
    """

    def __init__(
        self,
        session_config: SessionData = None,
        modo_bascula: bool = False,
        duracion_autoreset_seg: int = 60,
        usar_mocks_ws: bool = False,
    ):
        self.sap_manager = SAPManager()
        self.cloudfort_manager = CloudFortManager(usar_mocks=usar_mocks_ws)
        self.logger = LogManager()
        self.email_manager = EmailManager()
        self.manager_descargas = DescargasManager(sap_manager=self.sap_manager)

        arribos_manager = ArribosManager(
            modo=MODO_VENTANILLA,
            cloudfort_manager=self.cloudfort_manager,
            sap_manager=self.sap_manager,
            logger=self.logger,
            email_manager=self.email_manager,
        )

        super().__init__(
            arribos_manager=arribos_manager,
            session_config=session_config,
            modo=MODO_VENTANILLA,
            modo_bascula=modo_bascula,
            duracion_autoreset_seg=duracion_autoreset_seg,
            titulo_prefijo="VENTANILLA ARRIBO",
        )

    def _iniciar_servicios_fondo(self):
        """Extiende servicios de fondo con Keep-Alive SAP y Robot ZSDMX389."""
        super()._iniciar_servicios_fondo()

        # Keep-Alive SAP cada 13 minutos
        self.sap_manager.iniciar_keep_alive(intervalo_minutos=13)
        self.sap_manager.emitter.keep_alive_signal.connect(
            lambda msg, color: self.mostrar_mensaje_estado(msg=msg, var_color=color)
        )

        # Robot periódico ZSDMX389 (contingencia local solo pendientes cada 10 min)
        self.intervalo_robot_minutos = 10
        self.timer_robot_sap = QTimer(self)
        self.timer_robot_sap.timeout.connect(self._ejecutar_robot_zsdmx)
        print(f"ℹ️ [{time.strftime('%H:%M:%S')}] [SAP] Robot ZSDMX389 iniciado. Intervalo: {self.intervalo_robot_minutos} min")
        self.timer_robot_sap.start(self.intervalo_robot_minutos * 60 * 1000)

    def _detener_servicios_fondo(self):
        self.sap_manager.detener_keep_alive()
        super()._detener_servicios_fondo()

    def _al_recuperar_internet(self):
        """Al recuperar conectividad, encola la sincronización de contingencias en el Túnel SAP."""
        self.sap_manager.ejecutar_o_encolar(
            "Sincronización de Contingencias SAP",
            self.arribos_manager.procesar_contingencias_pendientes,
            on_status=lambda msg, ok: self.mostrar_mensaje_estado(msg, es_correcto=ok),
        )

    def _ejecutar_robot_zsdmx(self):
        """
        Dispara periódicamente la descarga de contingencia local ZSDMX389 (solo pendientes)
        dentro de la Fila Virtual en Modo Túnel para no interrumpir arribos activos.
        Valida primero mediante validar_requiere_descarga si el archivo ya está vigente (< 10 min).
        """
        if not self.hay_internet:
            print(f"⚠️ [{time.strftime('%H:%M:%S')}] [ROBOT] Descarga de contingencia omitida (Sin internet).")
            return

        limite_min = getattr(self, "intervalo_robot_minutos", 10)
        fecha_hoy = datetime.now().strftime("%Y%m%d")
        ruta_389_pendientes = os.path.join(
            self.session_data.ruta_base_drive,
            "zsdmx389",
            "pendientes",
            f"ZSDMX389_pendientes_{fecha_hoy}.csv",
        )
        validacion_389 = evaluar_descarga_diaria(
            ruta_archivo=ruta_389_pendientes,
            limite_minutos=limite_min,
        )
        datos_validacion = validacion_389.get("data") or {}
        if not datos_validacion.get("requiere_descarga", True):
            antiguedad_txt = (
                f"{datos_validacion['antiguedad_min']:.1f} min"
                if datos_validacion.get("antiguedad_min") is not None
                else f"< {limite_min} min"
            )
            print(
                f"ℹ️ [{time.strftime('%H:%M:%S')}] [ROBOT VENTANILLA] "
                f"ZSDMX389 (Pendientes) vigente ({antiguedad_txt} < {limite_min} min). Se omite descarga SAP."
            )
            return

        def _tarea_robot_ventanilla():
            revalidacion_389 = evaluar_descarga_diaria(
                ruta_archivo=ruta_389_pendientes,
                limite_minutos=limite_min,
            )
            if not (revalidacion_389.get("data") or {}).get("requiere_descarga", True):
                print(
                    f"ℹ️ [{time.strftime('%H:%M:%S')}] [ROBOT VENTANILLA] "
                    f"ZSDMX389 (Pendientes) ya actualizado recientemente (< {limite_min} min). Se omite descarga SAP."
                )
                return

            if not self.sap_manager.validar_conexion():
                print(f"⚠️ [{time.strftime('%H:%M:%S')}] [ROBOT] Descarga de contingencia omitida (Sin SAP).")
                return

            print(f"⏳ [{time.strftime('%H:%M:%S')}] [ROBOT] Iniciando actualización programada de ZSDMX389 (Pendientes)...")
            try:
                resultado = self.manager_descargas.descargar_zsdmx389(
                    self.session_data.ruta_base_drive,
                    tipo_descarga="pendientes",
                    limite_minutos=limite_min,
                )
                estatus_descarga = resultado.get("success", False)
                if estatus_descarga:
                    msg = resultado.get("message", "")
                    self.mostrar_mensaje_estado(msg=msg, es_correcto=True)
                    print(f"✅ [{time.strftime('%H:%M:%S')}] Descarga exitosa: {msg}")
                else:
                    msg_error = resultado.get("message", "Error desconocido")
                    print(f"⚠️ [{time.strftime('%H:%M:%S')}] El robot reportó un fallo: {msg_error}")
                    self.mostrar_mensaje_estado(msg=msg_error, es_correcto=False)
            except Exception as e:
                msg_critico = f"Error crítico en orquestador ZSDMX389: {e}"
                print(f"⚠️ [{time.strftime('%H:%M:%S')}] {msg_critico}")
                self.mostrar_mensaje_estado(msg=msg_critico, es_correcto=False)

        self.sap_manager.ejecutar_o_encolar(
            "Robot Ventanilla: ZSDMX389 (Pendientes)",
            _tarea_robot_ventanilla,
        )


# Alias de compatibilidad (utilizado por gui_bascula.py en modo satélite)
AppWindow = GuiArriboVentanilla


if __name__ == "__main__":
    app = QApplication(sys.argv)

    session_config = obtener_configuracion_inicial()
    if session_config:
        ventana = GuiArriboVentanilla(session_config=session_config)
        print(
            f"🏢 [VENTANILLA] Iniciado en {ventana.session_data.planta_gui_nombre} "
            f"{ventana.session_data.planta_gui_codigos}"
        )
        ventana.show()
        sys.exit(app.exec_())
    else:
        sys.exit(0)
