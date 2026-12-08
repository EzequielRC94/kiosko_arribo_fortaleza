# gui_tablero.py
import os
import re
import sys
from datetime import datetime

from PyQt5.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QFrame,
    QSizePolicy,
)
from PyQt5.QtGui import QFont, QColor, QBrush, QPainter, QPen
from PyQt5.QtCore import Qt, QTimer, QRectF, pyqtSignal

from catalogos import CATALOGO_PLANTAS, CATALOGO_ESTATUS_BASCULA
from gui_selector_planta import (
    configurar_icono_app,
    obtener_configuracion_inicial,
)
from gui_control_ingresos import calcular_unidades_por_hora_249
from parquets import (
    normalizar_estatus_bascula_tablero,
    obtener_rutas_transaccion,
    obtener_tablero_389_en_proceso,
)
from prevent_sleep import evitar_bloqueo_windows, restaurar_energia_windows


COLOR_ACENTO_ACTIVO = "#4C8991"
COLOR_FONDO_PRINCIPAL = "#F1F5F9"
COLOR_ENCABEZADO_BG = "#0F172A"
COLOR_ENCABEZADO_FG = "#FFFFFF"


def construir_titulo_planta_estatico(nombre_planta: str) -> str:
    """Construye el título superior estático del tablero (ej. 'PLANTA TULA | CEMENTOS FORTALEZA')."""
    nombre_limpio = str(nombre_planta or "").strip().upper()
    if not nombre_limpio:
        return "PLANTA | CEMENTOS FORTALEZA"
    if nombre_limpio.startswith("PLANTA") or nombre_limpio.startswith("CEDIS"):
        return f"{nombre_limpio} | CEMENTOS FORTALEZA"
    return f"PLANTA {nombre_limpio} | CEMENTOS FORTALEZA"


def obtener_lineas_activas_planta(nombre_planta: str, codigos_planta: list = None) -> list:
    """
    Obtiene la lista de líneas de carga activas de la planta desde CATALOGO_PLANTAS
    (llave 'capacidades_lineas' o respaldo 'capacidad_lineas').
    """
    planta_normalizada = str(nombre_planta or "").strip().upper()
    codigos_normalizados = [
        str(codigo).strip().upper()
        for codigo in (codigos_planta or [])
        if str(codigo).strip()
    ]

    info_planta_encontrada = None
    for nombre_catalogo, informacion_catalogo in CATALOGO_PLANTAS.items():
        nombre_centro = str(informacion_catalogo.get("nombre_centro", "")).strip().upper()
        if (
            planta_normalizada == nombre_catalogo.upper()
            or (nombre_centro and nombre_centro in planta_normalizada)
            or nombre_catalogo.upper() in planta_normalizada
        ):
            info_planta_encontrada = informacion_catalogo
            break

    lineas_catalogo = []
    if info_planta_encontrada is not None:
        lineas_catalogo = (
            info_planta_encontrada.get("capacidades_lineas")
            or info_planta_encontrada.get("capacidad_lineas")
            or []
        )

    if lineas_catalogo:
        return [dict(linea) for linea in lineas_catalogo]

    # Respaldo para centros operativos sin 'capacidades_lineas' explícito (ej. CEDIS)
    codigo_default = codigos_normalizados[0] if codigos_normalizados else ""
    return [
        {
            "id_linea": f"{codigo_default or 'PLANTA'}_GRANEL",
            "nombre": f"Granel ({codigo_default})" if codigo_default else "Granel",
            "gpo": "granel",
            "ce": codigo_default,
        },
        {
            "id_linea": f"{codigo_default or 'PLANTA'}_ENVASADO",
            "nombre": f"Envasado ({codigo_default})" if codigo_default else "Envasado",
            "gpo": "envasado",
            "ce": codigo_default,
        },
    ]


def construir_catalogo_visual_estatus() -> dict:
    """
    Construye el mapa visual de estilos y orden de progresión operativa a partir
    de CATALOGO_ESTATUS_BASCULA en catalogos.py.
    """
    mapa_visual = {}
    for configuracion_estatus in CATALOGO_ESTATUS_BASCULA.values():
        etiqueta_tablero = configuracion_estatus.get("texto_tablero")
        if not etiqueta_tablero:
            continue
        mapa_visual[etiqueta_tablero] = {
            "texto_tablero": etiqueta_tablero,
            "bg": configuracion_estatus.get("bg_tablero", configuracion_estatus.get("bg", "#FFFFFF")),
            "fg": configuracion_estatus.get("fg_tablero", configuracion_estatus.get("fg", "#0F172A")),
            "orden": int(configuracion_estatus.get("orden_tablero", 99)),
        }
    return mapa_visual


class TarjetonKpiLinea(QFrame):
    """Tarjetón KPI interactivo estilo Power BI para mostrar Unidades / Hora de una línea de carga."""

    linea_seleccionada = pyqtSignal(str)

    def __init__(self, configuracion_linea: dict, parent=None):
        super().__init__(parent)
        self.configuracion_linea = dict(configuracion_linea)
        self.id_linea = str(
            configuracion_linea.get("id_linea") or configuracion_linea.get("nombre") or ""
        ).strip()
        self.nombre_linea = str(configuracion_linea.get("nombre", self.id_linea)).strip()
        self.esta_activo = False

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(104)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout_tarjeta = QVBoxLayout(self)
        layout_tarjeta.setContentsMargins(14, 10, 14, 10)
        layout_tarjeta.setSpacing(4)

        self.etiqueta_titulo_linea = QLabel(f"{self.nombre_linea} (Unidades / Hora)")
        self.etiqueta_titulo_linea.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.etiqueta_titulo_linea.setWordWrap(True)
        self.etiqueta_titulo_linea.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        self.etiqueta_titulo_linea.setCursor(Qt.CursorShape.PointingHandCursor)

        self.etiqueta_valor_kpi = QLabel("0.0")
        self.etiqueta_valor_kpi.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.etiqueta_valor_kpi.setFont(QFont("Segoe UI", 34, QFont.Weight.Bold))
        self.etiqueta_valor_kpi.setCursor(Qt.CursorShape.PointingHandCursor)

        layout_tarjeta.addWidget(self.etiqueta_titulo_linea)
        layout_tarjeta.addWidget(self.etiqueta_valor_kpi, stretch=1)

        self.establecer_estado_activo(False)

    def mousePressEvent(self, evento_mouse):
        """Permite cambiar manualmente la vista del tablero al hacer clic en el tarjetón o sus etiquetas."""
        if evento_mouse.button() == Qt.MouseButton.LeftButton:
            self.linea_seleccionada.emit(self.id_linea)
            evento_mouse.accept()
            return
        super().mousePressEvent(evento_mouse)

    def actualizar_valor_unidades_hora(self, valor_unidades_hora: float):
        """Actualiza el número grande del tarjetón con el cálculo de 249.parquet."""
        self.etiqueta_valor_kpi.setText(f"{float(valor_unidades_hora):.1f}")

    def establecer_estado_activo(self, activo: bool):
        """Aplica o retira el resaltado visual estilo Power BI para la línea activa en pantalla."""
        self.esta_activo = bool(activo)
        if self.esta_activo:
            self.setStyleSheet(
                f"""
                TarjetonKpiLinea {{
                    background-color: #EBF6F7;
                    border: 3px solid {COLOR_ACENTO_ACTIVO};
                    border-radius: 12px;
                }}
                QLabel {{
                    border: none;
                    background: transparent;
                }}
                """
            )
            self.etiqueta_titulo_linea.setStyleSheet("color: #1F4E54; font-weight: bold;")
            self.etiqueta_valor_kpi.setStyleSheet(f"color: {COLOR_ACENTO_ACTIVO}; font-weight: bold;")
        else:
            self.setStyleSheet(
                """
                TarjetonKpiLinea {
                    background-color: #FFFFFF;
                    border: 1px solid #CBD5E1;
                    border-radius: 12px;
                }
                QLabel {
                    border: none;
                    background: transparent;
                }
                """
            )
            self.etiqueta_titulo_linea.setStyleSheet("color: #475569; font-weight: bold;")
            self.etiqueta_valor_kpi.setStyleSheet("color: #0F172A; font-weight: bold;")


class IndicadorCircularCambioVista(QWidget):
    """
    Indicador circular con contador en reversa que muestra los segundos restantes
    para el siguiente cambio automático de vista en el carrusel.
    """

    def __init__(self, segundos_totales: int = 60, parent=None):
        super().__init__(parent)
        self.segundos_totales = max(1, int(segundos_totales))
        self.segundos_restantes = self.segundos_totales
        self.setFixedSize(56, 56)
        self.setToolTip("Tiempo restante para cambiar automáticamente a la siguiente línea")

    def actualizar_tiempo(self, segundos_restantes: int, segundos_totales: int = None):
        """Actualiza el valor del contador regresivo y redibuja el arco circular."""
        if segundos_totales is not None:
            self.segundos_totales = max(1, int(segundos_totales))
        self.segundos_restantes = max(0, int(segundos_restantes))
        self.update()

    def paintEvent(self, evento_pintado):
        """Dibuja el fondo circular, el anillo de progreso y los segundos restantes al centro."""
        del evento_pintado
        pintor = QPainter(self)
        pintor.setRenderHint(QPainter.RenderHint.Antialiasing)

        grosor_anillo = 5.0
        margen = grosor_anillo / 2.0 + 2.0
        rectangulo_anillo = QRectF(
            margen,
            margen,
            self.width() - (2.0 * margen),
            self.height() - (2.0 * margen),
        )

        # Fondo blanco del círculo
        pintor.setPen(Qt.PenStyle.NoPen)
        pintor.setBrush(QBrush(QColor("#FFFFFF")))
        pintor.drawEllipse(rectangulo_anillo)

        # Pista circular gris claro
        pluma_pista = QPen(QColor("#CBD5E1"), grosor_anillo)
        pluma_pista.setCapStyle(Qt.PenCapStyle.RoundCap)
        pintor.setPen(pluma_pista)
        pintor.setBrush(Qt.BrushStyle.NoBrush)
        pintor.drawEllipse(rectangulo_anillo)

        # Arco de progreso regresivo en color acento
        proporcion_restante = min(1.0, max(0.0, self.segundos_restantes / float(self.segundos_totales)))
        angulo_barrido = int(round(-360.0 * proporcion_restante * 16.0))
        pluma_progreso = QPen(QColor(COLOR_ACENTO_ACTIVO), grosor_anillo)
        pluma_progreso.setCapStyle(Qt.PenCapStyle.RoundCap)
        pintor.setPen(pluma_progreso)
        pintor.drawArc(rectangulo_anillo, 90 * 16, angulo_barrido)

        # Número regresivo al centro
        pintor.setPen(QColor("#0F172A"))
        pintor.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        pintor.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignCenter,
            f"{self.segundos_restantes}s",
        )
        pintor.end()


class TableroSalaEsperaWindow(QMainWindow):
    """
    Tablero de Sala de Espera de Cementos Fortaleza (PyQt5 32-bit):
      - Barra superior estática con nombre de la planta activa y empresa.
      - Fila superior de tarjetones KPI interactivos estilo Power BI (Unidades / Hora desde 249.parquet).
      - Etiqueta de última actualización debajo del bloque de tarjetones y antes de la tabla.
      - Tabla rotativa tipo carrusel cada 1 minuto con selección manual por clic, contador circular
        regresivo en esquina inferior derecha y monitor de cambios sobre 389_en_proceso.parquet cada 5 minutos.
    """

    COLUMNAS_TABLA = [
        "Estatus",
        "Turno",
        "Remisión",
        "Transporte",
        "Placas",
        "Operador",
    ]

    def __init__(self, session_data):
        super().__init__()
        self.session_data = session_data
        self.nombre_planta = str(getattr(session_data, "planta_gui_nombre", "") or "").strip()
        self.codigos_planta = list(getattr(session_data, "planta_gui_codigos", []) or [])
        self.ruta_base_drive = getattr(session_data, "ruta_base_drive", None)

        rutas_parquet_389 = obtener_rutas_transaccion("389_en_proceso")
        self.ruta_archivo_parquet_389 = rutas_parquet_389.get("archivo_parquet", "")
        self.ultima_modificacion_parquet_389 = None
        self.texto_ultima_actualizacion = "Última actualización de datos: --"

        self.lineas_activas = obtener_lineas_activas_planta(
            nombre_planta=self.nombre_planta,
            codigos_planta=self.codigos_planta,
        )
        self.indice_linea_actual = 0
        self.tarjetones_por_id_linea = {}
        self.registros_389_en_proceso = []
        self.metricas_249_por_linea = {}
        self.catalogo_visual_estatus = construir_catalogo_visual_estatus()

        intervalo_rotacion_minutos = 1
        self.segundos_rotacion_total = intervalo_rotacion_minutos * 60
        self.tiempo_rotacion_ms = self.segundos_rotacion_total * 1000
        self.segundos_restantes_cambio_vista = self.segundos_rotacion_total

        self._configurar_ventana()
        self._construir_interfaz()

        # ======================================================================
        # POLÍTICA DE CONTINUIDAD VISUAL (CONTROL DE ENERGÍA WINDOWS)
        # ----------------------------------------------------------------------
        # Propósito operativo:
        #   Esta aplicación opera como tablero informativo de exhibición continua
        #   en sala de espera de planta sin interacción constante de teclado ni
        #   ratón por parte del usuario.
        #
        # Justificación técnica:
        #   Se invoca evitar_bloqueo_windows() (API Win32 SetThreadExecutionState
        #   con ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED desde
        #   prevent_sleep.py) para impedir que Windows active el apagado de
        #   monitor, protector de pantalla o suspensión automática por inactividad,
        #   garantizando visibilidad ininterrumpida de turnos y llamados a los
        #   operadores. Al cerrar la aplicación, closeEvent() ejecuta
        #   restaurar_energia_windows() para restablecer la política estándar de
        #   energía del equipo.
        # ======================================================================
        evitar_bloqueo_windows()

        self._configurar_temporizadores()

        # Carga inicial inmediata al arrancar
        self.recargar_datos_y_renderizar()

    def _configurar_ventana(self):
        """Configura título, geometría base segura e ícono (el maximizado se aplica tras show() en main)."""
        titulo_estatico = construir_titulo_planta_estatico(self.nombre_planta)
        self.setWindowTitle(titulo_estatico)
        self.setGeometry(100, 100, 1200, 700)
        self.setMinimumSize(1024, 700)
        self.setStyleSheet(f"background-color: {COLOR_FONDO_PRINCIPAL};")
        configurar_icono_app(self)

    def _construir_interfaz(self):
        """
        Construye el layout principal en proporción 1:5 entre tarjetones KPI y tabla rotativa,
        con etiqueta de última actualización entre ambos bloques y contador circular inferior derecho.
        """
        widget_central = QWidget()
        self.setCentralWidget(widget_central)

        layout_principal = QVBoxLayout(widget_central)
        layout_principal.setContentsMargins(18, 14, 18, 12)
        layout_principal.setSpacing(10)

        # ------------------------------------------------------------------
        # A. BARRA DE TÍTULO SUPERIOR (ESTÁTICA)
        # ------------------------------------------------------------------
        marco_titulo_superior = QFrame()
        marco_titulo_superior.setFixedHeight(64)
        marco_titulo_superior.setStyleSheet(
            f"""
            QFrame {{
                background-color: {COLOR_ENCABEZADO_BG};
                border-radius: 10px;
            }}
            """
        )
        layout_titulo_superior = QHBoxLayout(marco_titulo_superior)
        layout_titulo_superior.setContentsMargins(24, 8, 24, 8)

        self.etiqueta_titulo_estatico = QLabel(
            construir_titulo_planta_estatico(self.nombre_planta)
        )
        self.etiqueta_titulo_estatico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.etiqueta_titulo_estatico.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        self.etiqueta_titulo_estatico.setStyleSheet(
            f"color: {COLOR_ENCABEZADO_FG}; background: transparent; border: none; letter-spacing: 1px;"
        )
        layout_titulo_superior.addWidget(self.etiqueta_titulo_estatico)
        layout_principal.addWidget(marco_titulo_superior)

        # ------------------------------------------------------------------
        # B. TARJETONES KPI ESTILO POWER BI (PROPORCIÓN 1 DE 1:5)
        # ------------------------------------------------------------------
        contenedor_tarjetones = QWidget()
        contenedor_tarjetones.setStyleSheet("background: transparent;")
        layout_tarjetones = QHBoxLayout(contenedor_tarjetones)
        layout_tarjetones.setContentsMargins(0, 0, 0, 0)
        layout_tarjetones.setSpacing(14)

        for configuracion_linea in self.lineas_activas:
            tarjeton_linea = TarjetonKpiLinea(configuracion_linea, parent=contenedor_tarjetones)
            tarjeton_linea.linea_seleccionada.connect(self.seleccionar_linea_manual)
            self.tarjetones_por_id_linea[tarjeton_linea.id_linea] = tarjeton_linea
            layout_tarjetones.addWidget(tarjeton_linea, stretch=1)

        layout_principal.addWidget(contenedor_tarjetones, stretch=1)

        # ------------------------------------------------------------------
        # B.2 ETIQUETA DE ÚLTIMA ACTUALIZACIÓN (DEBAJO DE TARJETONES, ANTES DE LA TABLA)
        # ------------------------------------------------------------------
        fuente_ultima_actualizacion = QFont("Segoe UI", 9)
        fuente_ultima_actualizacion.setItalic(True)
        self.lbl_ultima_actualizacion = QLabel(self.texto_ultima_actualizacion)
        self.lbl_ultima_actualizacion.setFont(fuente_ultima_actualizacion)
        self.lbl_ultima_actualizacion.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_ultima_actualizacion.setStyleSheet(
            "color: #475569; font-size: 12px; font-style: italic; background: transparent; padding-right: 4px;"
        )
        layout_principal.addWidget(self.lbl_ultima_actualizacion)

        # ------------------------------------------------------------------
        # C. TABLA PRINCIPAL DE TURNOS (PROPORCIÓN 5 DE 1:5)
        # ------------------------------------------------------------------
        marco_tabla = QFrame()
        marco_tabla.setStyleSheet(
            """
            QFrame {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 12px;
            }
            """
        )
        layout_marco_tabla = QVBoxLayout(marco_tabla)
        layout_marco_tabla.setContentsMargins(16, 12, 16, 14)
        layout_marco_tabla.setSpacing(10)

        layout_encabezado_tabla = QHBoxLayout()
        layout_encabezado_tabla.setContentsMargins(0, 0, 0, 0)
        layout_encabezado_tabla.setSpacing(12)

        self.etiqueta_titulo_linea_tabla = QLabel("")
        self.etiqueta_titulo_linea_tabla.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
        self.etiqueta_titulo_linea_tabla.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.etiqueta_titulo_linea_tabla.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.etiqueta_titulo_linea_tabla.setStyleSheet(
            f"color: {COLOR_ACENTO_ACTIVO}; background: transparent; border: none; padding-left: 4px;"
        )

        self.lbl_unidades_pendientes = QLabel("Unidades pendientes por ingresar: 0")
        self.lbl_unidades_pendientes.setFont(QFont("Segoe UI", 15, QFont.Weight.DemiBold))
        self.lbl_unidades_pendientes.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_unidades_pendientes.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred
        )
        self.lbl_unidades_pendientes.setStyleSheet(
            """
            QLabel {
                color: #9A3412;
                background-color: #FFEDD5;
                border: 1px solid #FDBA74;
                border-radius: 8px;
                padding: 4px 12px;
            }
            """
        )

        layout_encabezado_tabla.addWidget(self.etiqueta_titulo_linea_tabla, stretch=1)
        layout_encabezado_tabla.addWidget(self.lbl_unidades_pendientes, stretch=0)
        layout_marco_tabla.addLayout(layout_encabezado_tabla)

        self.tabla_turnos = QTableWidget()
        self._configurar_tabla_turnos()
        layout_marco_tabla.addWidget(self.tabla_turnos, stretch=1)

        layout_principal.addWidget(marco_tabla, stretch=5)

        # ------------------------------------------------------------------
        # D. PIE INFERIOR DERECHO: CÍRCULO CON CONTADOR EN REVERSA
        # ------------------------------------------------------------------
        layout_pie_inferior = QHBoxLayout()
        layout_pie_inferior.setContentsMargins(0, 0, 4, 0)
        layout_pie_inferior.addStretch(1)

        self.indicador_cuenta_regresiva = IndicadorCircularCambioVista(
            segundos_totales=self.segundos_rotacion_total,
            parent=widget_central,
        )
        layout_pie_inferior.addWidget(self.indicador_cuenta_regresiva)
        layout_principal.addLayout(layout_pie_inferior)

    def _configurar_tabla_turnos(self):
        """Configura columnas, encabezados y estilo visual legible de la tabla principal."""
        self.tabla_turnos.setColumnCount(len(self.COLUMNAS_TABLA))
        self.tabla_turnos.setHorizontalHeaderLabels(self.COLUMNAS_TABLA)
        self.tabla_turnos.verticalHeader().setVisible(False)
        self.tabla_turnos.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tabla_turnos.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.tabla_turnos.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tabla_turnos.setAlternatingRowColors(True)
        self.tabla_turnos.setShowGrid(True)

        encabezado_horizontal = self.tabla_turnos.horizontalHeader()
        indice_ultima_columna = len(self.COLUMNAS_TABLA) - 1
        for indice_columna in range(indice_ultima_columna):
            encabezado_horizontal.setSectionResizeMode(
                indice_columna, QHeaderView.ResizeMode.ResizeToContents
            )
        encabezado_horizontal.setSectionResizeMode(
            indice_ultima_columna, QHeaderView.ResizeMode.Stretch
        )

        self.tabla_turnos.setStyleSheet(
            """
            QTableWidget {
                background-color: #FFFFFF;
                alternate-background-color: #F8FAFC;
                gridline-color: #E2E8F0;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                font-family: 'Segoe UI', Arial;
                font-size: 16px;
                color: #0F172A;
            }
            QHeaderView::section {
                background-color: #1E293B;
                color: #FFFFFF;
                font-family: 'Segoe UI', Arial;
                font-size: 15px;
                font-weight: bold;
                padding: 10px 14px;
                border: none;
                border-right: 1px solid #334155;
            }
            QTableWidget::item {
                padding: 8px 12px;
            }
            """
        )

    def _configurar_temporizadores(self):
        """
        Configura los temporizadores independientes:
          - Cuenta regresiva sincronizada (tick de 1 segundo) que rota la vista al llegar a 0 (cada 1 minuto).
          - Monitor de última actualización de 389_en_proceso.parquet: cada 5 minutos.
        """
        # 1. Temporizador de cuenta regresiva y carrusel de vistas (1 segundo -> rotación cada 1 minuto)
        self.timer_cuenta_regresiva = QTimer(self)
        self.timer_cuenta_regresiva.timeout.connect(self._tick_cuenta_regresiva)
        self.timer_cuenta_regresiva.start(1000)

        # 2. Revisión de cambios en 389_en_proceso.parquet (5 minutos)
        self.timer_revision_parquet_389 = QTimer(self)
        self.timer_revision_parquet_389.timeout.connect(self.revisar_actualizacion_parquet_389)
        intervalo_revision_minutos = 5
        self.tiempo_revision_parquet_ms = intervalo_revision_minutos * 60 * 1000
        self.timer_revision_parquet_389.start(self.tiempo_revision_parquet_ms)

    def _reiniciar_cuenta_regresiva(self):
        """Reinicia el contador regresivo al total configurado y actualiza el indicador circular."""
        self.segundos_restantes_cambio_vista = self.segundos_rotacion_total
        self.indicador_cuenta_regresiva.actualizar_tiempo(
            self.segundos_restantes_cambio_vista,
            self.segundos_rotacion_total,
        )

    def _tick_cuenta_regresiva(self):
        """Descuenta 1 segundo del indicador circular y cambia de línea al completar el minuto."""
        self.segundos_restantes_cambio_vista -= 1
        if self.segundos_restantes_cambio_vista <= 0:
            self.rotar_a_siguiente_linea()
        else:
            self.indicador_cuenta_regresiva.actualizar_tiempo(
                self.segundos_restantes_cambio_vista,
                self.segundos_rotacion_total,
            )

    def _obtener_fecha_modificacion_parquet_389(self):
        """Devuelve la fecha de modificación (mtime) del archivo 389_en_proceso.parquet o None si no existe."""
        if self.ruta_archivo_parquet_389 and os.path.exists(self.ruta_archivo_parquet_389):
            try:
                return os.path.getmtime(self.ruta_archivo_parquet_389)
            except OSError as error_stat:
                print(
                    f"⚠️ No se pudo consultar la última actualización de 389_en_proceso.parquet: {error_stat}"
                )
        return None

    def revisar_actualizacion_parquet_389(self):
        """
        Compara la última modificación actual de 389_en_proceso.parquet contra la guardada en memoria.
        Solo cuando el archivo cambia dispara recargar_datos_y_renderizar().
        """
        modificacion_actual_389 = self._obtener_fecha_modificacion_parquet_389()
        if modificacion_actual_389 is None:
            return

        if modificacion_actual_389 != self.ultima_modificacion_parquet_389:
            print("🔄 [TABLERO] Cambio detectado en 389_en_proceso.parquet. Recargando datos...")
            self.recargar_datos_y_renderizar()

    def rotar_a_siguiente_linea(self):
        """Avanza el carrusel a la siguiente línea de carga utilizando los datos vigentes en memoria."""
        if not self.lineas_activas:
            return
        self.indice_linea_actual = (self.indice_linea_actual + 1) % len(self.lineas_activas)
        self._reiniciar_cuenta_regresiva()
        self._renderizar_vista_actual()

    def seleccionar_linea_manual(self, id_linea_seleccionada: str):
        """Cambia manualmente la vista a la línea pulsada y reinicia el contador regresivo."""
        id_objetivo = str(id_linea_seleccionada or "").strip()
        for indice_linea, configuracion_linea in enumerate(self.lineas_activas):
            id_linea_iteracion = str(
                configuracion_linea.get("id_linea") or configuracion_linea.get("nombre") or ""
            ).strip()
            if id_linea_iteracion == id_objetivo:
                self.indice_linea_actual = indice_linea
                self._reiniciar_cuenta_regresiva()
                self.timer_cuenta_regresiva.start(1000)
                self._renderizar_vista_actual()
                return

    def recargar_datos_y_renderizar(self):
        """Recarga datos desde 389_en_proceso.parquet y 249.parquet, actualiza timestamp y renderiza."""
        self.registros_389_en_proceso = self._cargar_registros_389()
        self.metricas_249_por_linea = self._cargar_metricas_249()

        self.ultima_modificacion_parquet_389 = self._obtener_fecha_modificacion_parquet_389()
        if self.ultima_modificacion_parquet_389 is not None:
            fecha_actualizacion = datetime.fromtimestamp(self.ultima_modificacion_parquet_389)
        else:
            fecha_actualizacion = datetime.now()
        self.texto_ultima_actualizacion = (
            f"Última actualización de datos: {fecha_actualizacion.strftime('%d/%m/%Y %H:%M')}"
        )

        self._renderizar_vista_actual()

    def _renderizar_vista_actual(self):
        """Actualiza tarjetones KPI, etiqueta de última actualización, encabezado y tabla de la línea visible."""
        self.lbl_ultima_actualizacion.setText(self.texto_ultima_actualizacion)
        self._actualizar_tarjetones_kpi()
        self._actualizar_tabla_linea_activa()

    def _cargar_registros_389(self) -> list:
        """Consulta 389_en_proceso.parquet mediante parquets.py de forma segura."""
        try:
            return obtener_tablero_389_en_proceso(
                codigos_planta=self.codigos_planta,
                ruta_base_drive=self.ruta_base_drive,
            )
        except Exception as error_lectura_389:
            print(f"⚠️ Error al cargar 389_en_proceso.parquet en tablero: {error_lectura_389}")
            return []

    def _cargar_metricas_249(self) -> dict:
        """Calcula Unidades / Hora por línea desde 249.parquet mediante parquets.py."""
        try:
            return calcular_unidades_por_hora_249(
                codigos_planta=self.codigos_planta,
                capacidades_lineas=self.lineas_activas,
                ahora=datetime.now(),
            )
        except Exception as error_lectura_249:
            print(f"⚠️ Error al calcular unidades/hora desde 249.parquet: {error_lectura_249}")
            return {}

    def _obtener_configuracion_linea_actual(self) -> dict:
        """Devuelve el diccionario de configuración de la línea actualmente visible."""
        if not self.lineas_activas:
            return {}
        return self.lineas_activas[self.indice_linea_actual]

    def _actualizar_tarjetones_kpi(self):
        """Actualiza los valores numéricos de todos los tarjetones y resalta el de la línea activa."""
        linea_activa = self._obtener_configuracion_linea_actual()
        id_linea_activa = str(
            linea_activa.get("id_linea") or linea_activa.get("nombre") or ""
        ).strip()

        for id_linea, tarjeton_widget in self.tarjetones_por_id_linea.items():
            metrica_linea = self.metricas_249_por_linea.get(id_linea, {})
            unidades_por_hora = float(metrica_linea.get("unidades_por_hora", 0.0))
            tarjeton_widget.actualizar_valor_unidades_hora(unidades_por_hora)
            tarjeton_widget.establecer_estado_activo(id_linea == id_linea_activa)

    @staticmethod
    def _contar_unidades_pendientes_por_ingresar(registros_linea: list) -> int:
        """
        Cuenta las unidades únicas (por transporte o respaldo por remisión) que faltan por ingresar
        a la línea de carga ('01_En Espera' y '01_02_Llamado').
        """
        estatus_pendientes_ingreso = {
            CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto_tablero"],
            CATALOGO_ESTATUS_BASCULA["estatus_1_2"]["texto_tablero"],
        }
        claves_unidades_pendientes = set()

        for registro_unidad in registros_linea:
            estatus_unidad = str(registro_unidad.get("estatus_bascula", "")).strip()
            if estatus_unidad not in estatus_pendientes_ingreso:
                continue

            transporte_limpio = str(registro_unidad.get("transporte", "") or "").strip()
            if transporte_limpio and transporte_limpio not in ("---", "PENDIENTE", "None"):
                clave_unidad = transporte_limpio
            else:
                clave_unidad = f"REM_{str(registro_unidad.get('remision', '') or '').strip()}"

            claves_unidades_pendientes.add(clave_unidad)

        return len(claves_unidades_pendientes)

    @staticmethod
    def _clave_ordenamiento_registro(registro: dict, catalogo_visual_estatus: dict) -> tuple:
        """
        Ordena primero por progresión operativa ('04_Cargado' -> '01_En Espera')
        y después por número de turno natural y transporte/remisión.
        """
        estatus_normalizado = registro.get("estatus_bascula", "01_En Espera")
        info_estatus = catalogo_visual_estatus.get(estatus_normalizado, {})
        prioridad_estatus = int(info_estatus.get("orden", 99))

        turno_texto = str(registro.get("turno", "") or "").strip()
        sin_turno = 0 if turno_texto and turno_texto != "---" else 1
        coincidencia_numero = re.search(r"\d+", turno_texto)
        numero_turno = int(coincidencia_numero.group()) if coincidencia_numero else 0

        transporte_texto = str(registro.get("transporte", "") or "").strip()
        remision_texto = str(registro.get("remision", "") or "").strip()

        return (
            prioridad_estatus,
            sin_turno,
            numero_turno,
            turno_texto.upper(),
            transporte_texto,
            remision_texto,
        )

    def _filtrar_y_ordenar_registros_linea(self, configuracion_linea: dict) -> list:
        """Filtra los registros de 389_en_proceso pertenecientes a la línea activa y los ordena por estatus."""
        grupo_linea = str(configuracion_linea.get("gpo", "")).strip().lower()
        centro_linea = str(configuracion_linea.get("ce", "")).strip().upper()
        etiqueta_despachado = CATALOGO_ESTATUS_BASCULA["estatus_5"]["texto_tablero"]

        registros_filtrados = []
        for registro_unidad in self.registros_389_en_proceso:
            grupo_registro = str(registro_unidad.get("gpo_material", "")).strip().lower()
            centro_registro = str(registro_unidad.get("c_exp", "")).strip().upper()

            if grupo_linea and grupo_registro != grupo_linea:
                continue
            if centro_linea and centro_registro != centro_linea:
                continue

            estatus_tablero = normalizar_estatus_bascula_tablero(
                texto_estatus=(
                    registro_unidad.get("estatus_bascula")
                    or registro_unidad.get("estatus")
                    or ""
                ),
                aux_eg=0,
            )
            if estatus_tablero == etiqueta_despachado:
                continue

            registro_normalizado = dict(registro_unidad)
            registro_normalizado["estatus_bascula"] = estatus_tablero
            registros_filtrados.append(registro_normalizado)

        registros_filtrados.sort(
            key=lambda registro_item: self._clave_ordenamiento_registro(
                registro_item, self.catalogo_visual_estatus
            )
        )
        return registros_filtrados

    def _actualizar_tabla_linea_activa(self):
        """Actualiza título de la línea, contador de unidades pendientes por ingresar y tabla de turnos."""
        configuracion_linea = self._obtener_configuracion_linea_actual()
        nombre_linea_actual = str(configuracion_linea.get("nombre", "Línea de Carga")).strip()
        self.etiqueta_titulo_linea_tabla.setText(nombre_linea_actual)

        registros_linea = self._filtrar_y_ordenar_registros_linea(configuracion_linea)
        unidades_pendientes = self._contar_unidades_pendientes_por_ingresar(registros_linea)
        self.lbl_unidades_pendientes.setText(
            f"Unidades pendientes por ingresar: {unidades_pendientes}"
        )

        self._poblar_tabla_turnos(registros_linea)

    def _poblar_tabla_turnos(self, registros_linea: list):
        """Puebla la tabla con las 6 columnas solicitadas y colores progresivos en la columna Estatus."""
        self.tabla_turnos.setRowCount(0)

        fuente_estatus = QFont("Segoe UI", 15, QFont.Weight.Bold)
        fuente_celda = QFont("Segoe UI", 15)
        fuente_remision_transporte = QFont("Segoe UI", 15, QFont.Weight.DemiBold)

        for registro_unidad in registros_linea:
            indice_fila = self.tabla_turnos.rowCount()
            self.tabla_turnos.insertRow(indice_fila)
            self.tabla_turnos.setRowHeight(indice_fila, 44)

            estatus_texto = str(registro_unidad.get("estatus_bascula", "01_En Espera")).strip()
            turno_texto = str(registro_unidad.get("turno", "") or "").strip() or "---"
            remision_texto = str(registro_unidad.get("remision", "") or "").strip()
            transporte_texto = str(registro_unidad.get("transporte", "") or "").strip() or "---"
            placas_texto = str(registro_unidad.get("placas", "") or "").strip() or "---"
            operador_texto = str(registro_unidad.get("operador", "") or "").strip() or "POR ASIGNAR"

            valores_fila = [
                estatus_texto,
                turno_texto,
                remision_texto,
                transporte_texto,
                placas_texto,
                operador_texto,
            ]

            estilo_estatus = self.catalogo_visual_estatus.get(
                estatus_texto,
                self.catalogo_visual_estatus.get("01_En Espera", {"bg": "#FB923C", "fg": "#431407"}),
            )

            for indice_columna, valor_texto in enumerate(valores_fila):
                item_celda = QTableWidgetItem(valor_texto)
                if indice_columna == 5:
                    item_celda.setTextAlignment(
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                    )
                else:
                    item_celda.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                if indice_columna == 0:
                    item_celda.setBackground(QBrush(QColor(estilo_estatus["bg"])))
                    item_celda.setForeground(QBrush(QColor(estilo_estatus["fg"])))
                    item_celda.setFont(fuente_estatus)
                elif indice_columna in (1, 2, 3):
                    item_celda.setFont(fuente_remision_transporte)
                else:
                    item_celda.setFont(fuente_celda)

                self.tabla_turnos.setItem(indice_fila, indice_columna, item_celda)

    def closeEvent(self, evento_cierre):
        """
        Detiene temporizadores activos y restaura la política normal de energía de Windows
        al cerrar la ventana del tablero.
        """
        if hasattr(self, "timer_cuenta_regresiva"):
            self.timer_cuenta_regresiva.stop()
        if hasattr(self, "timer_revision_parquet_389"):
            self.timer_revision_parquet_389.stop()
        restaurar_energia_windows()
        super().closeEvent(evento_cierre)


def main():
    """Punto de entrada principal del Tablero de Sala de Espera en PyQt5."""
    aplicacion = QApplication(sys.argv)
    session_configurada = obtener_configuracion_inicial()
    if session_configurada is None:
        sys.exit(0)

    ventana_tablero = TableroSalaEsperaWindow(session_configurada)
    ventana_tablero.show()
    ventana_tablero.showMaximized()
    sys.exit(aplicacion.exec_())


if __name__ == "__main__":
    main()
