# gui_arribo_kiosco.py
"""
Punto de Entrada Autoservicio — Kiosco de Auto-Arribo (PyQt5).

Instancia la vista compartida `GuiArriboFront` conectada a `ArribosManager` en
modo `"kiosco"`:
  - Plan A: Web Services JSON mediante `CloudFortManager`.
  - Plan B: N/A (el Kiosco NO utiliza ni depende de SAP GUI).
  - Plan C: Contingencia local leyendo el DataFrame `389_pendientes` vía `parquets.obtener_df_389`
            y registrando el arribo en `arribos.xlsx` con estatus pendiente.
"""
import sys
from PyQt5.QtWidgets import QApplication

from session_data import SessionData
from manager_cloudfort import CloudFortManager
from manager_logs import LogManager
from mailer import EmailManager
from manager_arribos import ArribosManager, MODO_KIOSCO
from gui_arribo_front import GuiArriboFront
from gui_selector_planta import obtener_configuracion_inicial


class GuiArriboKiosco(GuiArriboFront):
    """
    Kiosco de Auto-Arribo:
    - Hereda 100% de la interfaz compartida `GuiArriboFront`.
    - Opera mediante `ArribosManager(modo="kiosco")` (Plan A: CloudFort WS | Plan B: N/A | Plan C: 389_pendientes).
    - `validar_placa` consulta siempre el WS productivo real (`getDataArriveStatus`).
    - Consulta de remisión, folio de báscula y transporte usan los mocks estructurados
      de `CloudFortManager(usar_mocks=True)` hasta su liberación en PRD.
    """

    def __init__(
        self,
        session_config: SessionData = None,
        usar_mocks_ws: bool = True,
        duracion_autoreset_seg: int = 60,
    ):
        self.cloudfort_manager = CloudFortManager(usar_mocks=usar_mocks_ws)
        self.logger = LogManager()
        self.email_manager = EmailManager()

        arribos_manager = ArribosManager(
            modo=MODO_KIOSCO,
            cloudfort_manager=self.cloudfort_manager,
            sap_manager=None,
            logger=self.logger,
            email_manager=self.email_manager,
        )

        super().__init__(
            arribos_manager=arribos_manager,
            session_config=session_config,
            modo=MODO_KIOSCO,
            modo_bascula=False,
            duracion_autoreset_seg=duracion_autoreset_seg,
            titulo_prefijo="KIOSCO AUTO-ARRIBO",
        )

    def _al_recuperar_internet(self):
        """Al recuperar red en Kiosco, sincroniza arribos guardados en Plan C vía Web Services."""
        self.arribos_manager.procesar_contingencias_pendientes(
            on_status=lambda msg, ok: self.mostrar_mensaje_estado(msg, es_correcto=ok),
        )


# Alias de conveniencia
AppWindow = GuiArriboKiosco


if __name__ == "__main__":
    app = QApplication(sys.argv)

    session_config = obtener_configuracion_inicial()
    if session_config:
        ventana = GuiArriboKiosco(session_config=session_config)
        print(
            f"🏢 [KIOSCO] Iniciado en {ventana.session_data.planta_gui_nombre} "
            f"{ventana.session_data.planta_gui_codigos}"
        )
        ventana.show()
        sys.exit(app.exec_())
    else:
        sys.exit(0)
