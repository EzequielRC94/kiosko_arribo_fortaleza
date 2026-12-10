# gui_robot_descargas.py
import os
import sys
from datetime import datetime
from typing import Optional

import pythoncom
from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gui_selector_planta import configurar_icono_app
from manager_robot import RobotDescargasManager, registrar_log_consola
from prevent_sleep import evitar_bloqueo_windows, restaurar_energia_windows


# ==============================================================================
# IDENTIDAD VISUAL ZQL SAFEFLOW (01_identidad_y_colores.md)
# ==============================================================================
COLOR_PRIMARIO_TEAL = "#008080"
COLOR_PRIMARIO_TEAL_HOVER = "#006666"
COLOR_FONDO_BLANCO = "#FFFFFF"
COLOR_GRIS_OSCURO = "#4A4E54"
COLOR_GRIS_MEDIO = "#6C757D"
COLOR_BORDE_SUAVE = "#D9DEE3"
COLOR_FONDO_SUAVE = "#F5F7F8"
COLOR_ALERTA_ROJO = "#8B1E24"
COLOR_ALERTA_ROJO_HOVER = "#6E161B"

MAX_LINEAS_CONSOLA = 500

DEFINICION_TAREAS_UI = [
    ("catalogos", "Catálogos Estáticos (Centros, Materiales, Fechas, Líneas)"),
    ("zsdmx389", "ZSDMX389 — Pull Remisiones"),
    ("zsdmx249", "ZSDMX249 — Salidas Diarias"),
    ("zsdmx267", "ZSDMX267 — Gastos y Facturas"),
    ("vt16", "VT16 — Transportes"),
    ("fbl4n", "FBL4N — Fletes"),
    ("parquets_operativos", "Parquets Operativos (vt16, 389, 249, 267, fbl4n)"),
]


class HiloEjecucionRobot(QThread):
    """
    Hilo secundario para ejecutar ciclos de descarga SAP y Parquets sin bloquear la UI.
    Inicializa y libera COM (pythoncom) para compatibilidad con SAP GUI Scripting.
    """

    senal_log = pyqtSignal(str)
    senal_estado_tarea = pyqtSignal(str, str, str)
    senal_progreso = pyqtSignal(int)
    senal_finalizado = pyqtSignal(dict)

    def __init__(
        self,
        gestor_robot: RobotDescargasManager,
        modo: str = "ciclo",
        intervalo_minutos: int = 9,
        dias_atras: int = 5,
        dia_cierre_vt16: int = 4,
        forzar_descargas: bool = False,
        parent=None,
    ):
        """Configura los parámetros de ejecución del hilo de trabajo."""
        super().__init__(parent)
        self.gestor_robot = gestor_robot
        self.modo = modo
        self.intervalo_minutos = intervalo_minutos
        self.dias_atras = dias_atras
        self.dia_cierre_vt16 = dia_cierre_vt16
        self.forzar_descargas = forzar_descargas

    def run(self):
        """Ejecuta la rutina solicitada dentro de un contexto COM inicializado."""
        pythoncom.CoInitialize()
        try:
            if self.modo == "catalogos":
                respuesta = self.gestor_robot.ejecutar_actualizacion_catalogos(
                    forzar=True,
                    callback_log=self.senal_log.emit,
                    callback_estado=self.senal_estado_tarea.emit,
                )
                self.senal_progreso.emit(100)
            else:
                respuesta = self.gestor_robot.ejecutar_ciclo_operativo(
                    intervalo_minutos=self.intervalo_minutos,
                    dias_atras=self.dias_atras,
                    dia_cierre_vt16=self.dia_cierre_vt16,
                    forzar_descargas=self.forzar_descargas,
                    callback_log=self.senal_log.emit,
                    callback_estado=self.senal_estado_tarea.emit,
                    callback_progreso=self.senal_progreso.emit,
                )
            self.senal_finalizado.emit(respuesta)
        except Exception as exc:
            respuesta_error = {
                "type": "E",
                "success": False,
                "message": f"Error inesperado en hilo del robot: {exc}",
                "data": None,
            }
            self.senal_finalizado.emit(respuesta_error)
        finally:
            pythoncom.CoUninitialize()


class VentanaRobotDescargas(QMainWindow):
    """
    Ventana principal de ZQL SafeFlow — Robot de Descargas SAP y Parquets.
    Orquesta el temporizador automático cada 5-10 minutos y muestra el estado en vivo.
    """

    def __init__(self, inicio_automatico: bool = True):
        """Inicializa la interfaz gráfica, temporizadores y arranca en modo automático en espera."""
        super().__init__()
        self.gestor_robot = RobotDescargasManager()
        self.hilo_activo: Optional[HiloEjecucionRobot] = None
        self.robot_activo = False
        self.segundos_restantes = 0
        self.total_ciclos_completados = 0
        self.mapa_filas_tareas = {}

        self.setWindowTitle("ZQL SafeFlow — Robot SAP & Parquets")
        self.setMinimumSize(960, 660)
        self.resize(1060, 720)

        self._construir_interfaz()
        self._aplicar_estilos()
        self._configurar_temporizadores()

        # Mantener Windows despierto por defecto en el equipo robot
        evitar_bloqueo_windows()

        # Iniciar siempre en modo automático esperando el primer intervalo (sin descarga inmediata)
        if inicio_automatico:
            self._activar_modo_automatico_en_espera()
        else:
            self._agregar_linea_consola(
                registrar_log_consola(
                    "ℹ️", "UI",
                    f"ZQL SafeFlow Robot listo. Intervalo por defecto: {self.spin_intervalo.value()} min.",
                )
            )

    def _obtener_ruta_recurso(self, ruta_relativa: str) -> str:
        """Resuelve la ruta de recursos compatible con ejecución directa y PyInstaller."""
        directorio_base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(directorio_base, ruta_relativa)

    def _construir_interfaz(self):
        """Construye todos los contenedores y controles de la ventana principal."""
        widget_central = QWidget(self)
        self.setCentralWidget(widget_central)

        layout_principal = QVBoxLayout(widget_central)
        layout_principal.setContentsMargins(0, 0, 0, 0)
        layout_principal.setSpacing(0)

        # 1. Encabezado institucional
        layout_principal.addWidget(self._crear_encabezado())

        # 2. Contenedor de contenido con márgenes limpios
        contenedor_cuerpo = QWidget()
        layout_cuerpo = QVBoxLayout(contenedor_cuerpo)
        layout_cuerpo.setContentsMargins(20, 16, 20, 16)
        layout_cuerpo.setSpacing(14)

        layout_cuerpo.addWidget(self._crear_panel_controles())
        layout_cuerpo.addWidget(self._crear_panel_tareas(), stretch=3)
        layout_cuerpo.addWidget(self._crear_panel_consola(), stretch=2)

        layout_principal.addWidget(contenedor_cuerpo, stretch=1)

    def _crear_encabezado(self) -> QFrame:
        """Crea la barra superior en Teal Institucional con título, estado y cuenta regresiva."""
        marco_header = QFrame()
        marco_header.setObjectName("header_bar")
        marco_header.setFixedHeight(68)

        layout_header = QHBoxLayout(marco_header)
        layout_header.setContentsMargins(20, 8, 20, 8)
        layout_header.setSpacing(14)

        # Logo corto si existe
        ruta_logo = self._obtener_ruta_recurso(os.path.join("images", "logo_short.png"))
        if os.path.exists(ruta_logo):
            etiqueta_logo = QLabel()
            pixmap = QPixmap(ruta_logo).scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            etiqueta_logo.setPixmap(pixmap)
            layout_header.addWidget(etiqueta_logo)

        # Título y subtítulo
        bloque_titulo = QVBoxLayout()
        bloque_titulo.setSpacing(2)

        lbl_titulo = QLabel("ZQL SafeFlow — Robot SAP & Parquets")
        lbl_titulo.setObjectName("header_title")
        bloque_titulo.addWidget(lbl_titulo)

        lbl_subtitulo = QLabel("Descarga automática de reportes operativos y consolidación de Parquets")
        lbl_subtitulo.setObjectName("header_subtitle")
        bloque_titulo.addWidget(lbl_subtitulo)

        layout_header.addLayout(bloque_titulo)
        layout_header.addStretch(1)

        # Contador de ciclos y próxima ejecución
        bloque_estado = QVBoxLayout()
        bloque_estado.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bloque_estado.setSpacing(2)

        self.lbl_estado_global = QLabel("DETENIDO")
        self.lbl_estado_global.setObjectName("badge_detenido")
        self.lbl_estado_global.setAlignment(Qt.AlignCenter)
        bloque_estado.addWidget(self.lbl_estado_global, alignment=Qt.AlignRight)

        self.lbl_proximo_ciclo = QLabel("Próximo ciclo: --:--  |  Ciclos hoy: 0")
        self.lbl_proximo_ciclo.setObjectName("header_counter")
        bloque_estado.addWidget(self.lbl_proximo_ciclo, alignment=Qt.AlignRight)

        layout_header.addLayout(bloque_estado)
        return marco_header

    def _crear_panel_controles(self) -> QFrame:
        """Crea la barra de acciones y parámetros configurables del robot."""
        marco_controles = QFrame()
        marco_controles.setObjectName("card_panel")

        layout_principal = QVBoxLayout(marco_controles)
        layout_principal.setContentsMargins(14, 12, 14, 12)
        layout_principal.setSpacing(10)

        # Fila 1: Botones de acción
        fila_botones = QHBoxLayout()
        fila_botones.setSpacing(10)

        self.btn_iniciar_detener = QPushButton("▶ Iniciar Robot")
        self.btn_iniciar_detener.setObjectName("btn_primary")
        self.btn_iniciar_detener.setCursor(Qt.PointingHandCursor)
        self.btn_iniciar_detener.clicked.connect(self.alternar_estado_robot)
        fila_botones.addWidget(self.btn_iniciar_detener)

        self.btn_ejecutar_ahora = QPushButton("🔄 Ejecutar Ciclo Ahora")
        self.btn_ejecutar_ahora.setObjectName("btn_secondary")
        self.btn_ejecutar_ahora.setCursor(Qt.PointingHandCursor)
        self.btn_ejecutar_ahora.clicked.connect(self.ejecutar_ciclo_manual)
        fila_botones.addWidget(self.btn_ejecutar_ahora)

        self.btn_actualizar_catalogos = QPushButton("💾 Actualizar Catálogos")
        self.btn_actualizar_catalogos.setObjectName("btn_secondary")
        self.btn_actualizar_catalogos.setCursor(Qt.PointingHandCursor)
        self.btn_actualizar_catalogos.clicked.connect(self.ejecutar_catalogos_manual)
        fila_botones.addWidget(self.btn_actualizar_catalogos)

        fila_botones.addStretch(1)

        self.chk_mantener_activo = QCheckBox("Evitar suspensión de Windows")
        self.chk_mantener_activo.setChecked(True)
        self.chk_mantener_activo.stateChanged.connect(self.alternar_keep_alive_windows)
        fila_botones.addWidget(self.chk_mantener_activo)

        layout_principal.addLayout(fila_botones)

        # Separador horizontal
        divisor = QFrame()
        divisor.setFrameShape(QFrame.HLine)
        divisor.setObjectName("divider_line")
        layout_principal.addWidget(divisor)

        # Fila 2: Parámetros operativos
        fila_params = QHBoxLayout()
        fila_params.setSpacing(18)

        fila_params.addWidget(QLabel("Intervalo operativo (min):"))
        self.spin_intervalo = QSpinBox()
        self.spin_intervalo.setRange(1, 15)
        self.spin_intervalo.setValue(9)
        self.spin_intervalo.setSuffix(" min")
        self.spin_intervalo.setFixedWidth(90)
        self.spin_intervalo.valueChanged.connect(self._al_cambiar_intervalo)
        fila_params.addWidget(self.spin_intervalo)

        fila_params.addWidget(QLabel("Días atrás (249 / 267):"))
        self.spin_dias_atras = QSpinBox()
        self.spin_dias_atras.setRange(1, 15)
        self.spin_dias_atras.setValue(5)
        self.spin_dias_atras.setSuffix(" días")
        self.spin_dias_atras.setFixedWidth(95)
        fila_params.addWidget(self.spin_dias_atras)

        fila_params.addWidget(QLabel("Día cierre VT16 mes anterior:"))
        self.spin_dia_cierre_vt16 = QSpinBox()
        self.spin_dia_cierre_vt16.setRange(1, 10)
        self.spin_dia_cierre_vt16.setValue(4)
        self.spin_dia_cierre_vt16.setPrefix("Día ")
        self.spin_dia_cierre_vt16.setFixedWidth(90)
        fila_params.addWidget(self.spin_dia_cierre_vt16)

        fila_params.addStretch(1)

        self.barra_progreso = QProgressBar()
        self.barra_progreso.setRange(0, 100)
        self.barra_progreso.setValue(0)
        self.barra_progreso.setTextVisible(True)
        self.barra_progreso.setFixedWidth(210)
        self.barra_progreso.setFixedHeight(22)
        fila_params.addWidget(self.barra_progreso)

        layout_principal.addLayout(fila_params)
        return marco_controles

    def _crear_panel_tareas(self) -> QFrame:
        """Crea la tabla con el estado en tiempo real de las 7 tareas del robot."""
        marco_tabla = QFrame()
        marco_tabla.setObjectName("card_panel")

        layout_tabla = QVBoxLayout(marco_tabla)
        layout_tabla.setContentsMargins(14, 10, 14, 12)
        layout_tabla.setSpacing(8)

        lbl_seccion = QLabel("Estado de Tareas Programadas")
        lbl_seccion.setObjectName("section_title")
        layout_tabla.addWidget(lbl_seccion)

        self.tabla_tareas = QTableWidget(len(DEFINICION_TAREAS_UI), 3)
        self.tabla_tareas.setHorizontalHeaderLabels(
            ["Tarea", "Estado", "Última Actualización"]
        )
        self.tabla_tareas.verticalHeader().setVisible(False)
        self.tabla_tareas.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tabla_tareas.setSelectionMode(QTableWidget.NoSelection)
        self.tabla_tareas.setAlternatingRowColors(False)
        self.tabla_tareas.setFocusPolicy(Qt.NoFocus)

        header = self.tabla_tareas.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        self.tabla_tareas.setColumnWidth(1, 130)
        self.tabla_tareas.setColumnWidth(2, 175)

        for indice, (clave, nombre) in enumerate(DEFINICION_TAREAS_UI):
            self.mapa_filas_tareas[clave] = indice
            self.tabla_tareas.setRowHeight(indice, 34)

            item_nombre = QTableWidgetItem(nombre)
            item_nombre.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
            self.tabla_tareas.setItem(indice, 0, item_nombre)

            item_estado = QTableWidgetItem("EN ESPERA")
            item_estado.setTextAlignment(Qt.AlignCenter)
            item_estado.setForeground(QBrush(QColor(COLOR_GRIS_MEDIO)))
            item_estado.setFont(QFont("Segoe UI", 9, QFont.Bold))
            self.tabla_tareas.setItem(indice, 1, item_estado)

            item_fecha_hora = QTableWidgetItem("--/--/---- --:--:--")
            item_fecha_hora.setTextAlignment(Qt.AlignCenter)
            item_fecha_hora.setForeground(QBrush(QColor(COLOR_GRIS_MEDIO)))
            self.tabla_tareas.setItem(indice, 2, item_fecha_hora)

        layout_tabla.addWidget(self.tabla_tareas)
        return marco_tabla

    def _crear_panel_consola(self) -> QFrame:
        """Crea el visor de trazabilidad en vivo con botón para limpiar registros."""
        marco_consola = QFrame()
        marco_consola.setObjectName("card_panel")

        layout_consola = QVBoxLayout(marco_consola)
        layout_consola.setContentsMargins(14, 10, 14, 12)
        layout_consola.setSpacing(6)

        fila_titulo = QHBoxLayout()
        lbl_log = QLabel("Bitácora de Ejecución en Tiempo Real")
        lbl_log.setObjectName("section_title")
        fila_titulo.addWidget(lbl_log)
        fila_titulo.addStretch(1)

        btn_limpiar = QPushButton("Limpiar Bitácora")
        btn_limpiar.setObjectName("btn_ghost")
        btn_limpiar.setCursor(Qt.PointingHandCursor)
        btn_limpiar.clicked.connect(self.limpiar_bitacora)
        fila_titulo.addWidget(btn_limpiar)

        layout_consola.addLayout(fila_titulo)

        self.consola_log = QPlainTextEdit()
        self.consola_log.setReadOnly(True)
        self.consola_log.setMaximumBlockCount(MAX_LINEAS_CONSOLA)
        self.consola_log.setFont(QFont("Consolas", 9))
        self.consola_log.setObjectName("console_output")
        layout_consola.addWidget(self.consola_log)

        return marco_consola

    def _aplicar_estilos(self):
        """Aplica la hoja de estilos institucional ZQL SafeFlow."""
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget {{
                background-color: {COLOR_FONDO_BLANCO};
                color: {COLOR_GRIS_OSCURO};
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 13px;
            }}
            QFrame#header_bar {{
                background-color: {COLOR_PRIMARIO_TEAL};
                border: none;
            }}
            QLabel#header_title {{
                color: {COLOR_FONDO_BLANCO};
                background-color: transparent;
                font-size: 18px;
                font-weight: 700;
            }}
            QLabel#header_subtitle {{
                color: #E0F2F2;
                background-color: transparent;
                font-size: 12px;
            }}
            QLabel#header_counter {{
                color: {COLOR_FONDO_BLANCO};
                background-color: transparent;
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#badge_detenido, QLabel#badge_espera, QLabel#badge_ejecutando, QLabel#badge_error {{
                padding: 3px 12px;
                border-radius: 10px;
                font-size: 11px;
                font-weight: 700;
                min-width: 110px;
            }}
            QLabel#badge_detenido {{
                background-color: {COLOR_GRIS_OSCURO};
                color: {COLOR_FONDO_BLANCO};
            }}
            QLabel#badge_espera {{
                background-color: {COLOR_FONDO_BLANCO};
                color: {COLOR_PRIMARIO_TEAL};
            }}
            QLabel#badge_ejecutando {{
                background-color: #E0F2F2;
                color: {COLOR_PRIMARIO_TEAL};
            }}
            QLabel#badge_error {{
                background-color: {COLOR_ALERTA_ROJO};
                color: {COLOR_FONDO_BLANCO};
            }}
            QFrame#card_panel {{
                background-color: {COLOR_FONDO_BLANCO};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 6px;
            }}
            QFrame#divider_line {{
                color: {COLOR_BORDE_SUAVE};
                background-color: {COLOR_BORDE_SUAVE};
                max-height: 1px;
            }}
            QLabel#section_title {{
                color: {COLOR_GRIS_OSCURO};
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#btn_primary {{
                background-color: {COLOR_PRIMARIO_TEAL};
                color: {COLOR_FONDO_BLANCO};
                border: none;
                border-radius: 5px;
                padding: 8px 18px;
                font-weight: 700;
            }}
            QPushButton#btn_primary:hover {{
                background-color: {COLOR_PRIMARIO_TEAL_HOVER};
            }}
            QPushButton#btn_danger {{
                background-color: {COLOR_ALERTA_ROJO};
                color: {COLOR_FONDO_BLANCO};
                border: none;
                border-radius: 5px;
                padding: 8px 18px;
                font-weight: 700;
            }}
            QPushButton#btn_danger:hover {{
                background-color: {COLOR_ALERTA_ROJO_HOVER};
            }}
            QPushButton#btn_secondary {{
                background-color: {COLOR_FONDO_BLANCO};
                color: {COLOR_GRIS_OSCURO};
                border: 1px solid {COLOR_GRIS_MEDIO};
                border-radius: 5px;
                padding: 8px 14px;
                font-weight: 600;
            }}
            QPushButton#btn_secondary:hover {{
                background-color: {COLOR_FONDO_SUAVE};
                border-color: {COLOR_PRIMARIO_TEAL};
                color: {COLOR_PRIMARIO_TEAL};
            }}
            QPushButton#btn_secondary:disabled, QPushButton#btn_primary:disabled {{
                background-color: #E9ECEF;
                color: {COLOR_GRIS_MEDIO};
                border-color: {COLOR_BORDE_SUAVE};
            }}
            QPushButton#btn_ghost {{
                background-color: transparent;
                color: {COLOR_GRIS_MEDIO};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            QPushButton#btn_ghost:hover {{
                color: {COLOR_GRIS_OSCURO};
                border-color: {COLOR_GRIS_MEDIO};
            }}
            QSpinBox {{
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 4px 6px;
                background-color: {COLOR_FONDO_BLANCO};
                color: {COLOR_GRIS_OSCURO};
                font-weight: 600;
            }}
            QProgressBar {{
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                background-color: {COLOR_FONDO_SUAVE};
                text-align: center;
                color: {COLOR_GRIS_OSCURO};
                font-weight: 600;
                font-size: 11px;
            }}
            QProgressBar::chunk {{
                background-color: {COLOR_PRIMARIO_TEAL};
                border-radius: 3px;
            }}
            QTableWidget {{
                border: 1px solid {COLOR_BORDE_SUAVE};
                gridline-color: {COLOR_BORDE_SUAVE};
                background-color: {COLOR_FONDO_BLANCO};
            }}
            QHeaderView::section {{
                background-color: {COLOR_FONDO_SUAVE};
                color: {COLOR_GRIS_OSCURO};
                font-weight: 700;
                border: none;
                border-bottom: 1px solid {COLOR_BORDE_SUAVE};
                padding: 6px;
            }}
            QPlainTextEdit#console_output {{
                background-color: {COLOR_FONDO_SUAVE};
                color: {COLOR_GRIS_OSCURO};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 6px;
            }}
            """
        )

    def _configurar_temporizadores(self):
        """Configura el temporizador de 1 segundo para la cuenta regresiva del robot."""
        self.timer_cuenta_regresiva = QTimer(self)
        self.timer_cuenta_regresiva.setInterval(1000)
        self.timer_cuenta_regresiva.timeout.connect(self._tick_cuenta_regresiva)

    def _actualizar_insignia_estado(self, texto: str, nombre_objeto: str):
        """Actualiza el texto y estilo visual de la insignia de estado del encabezado."""
        self.lbl_estado_global.setText(texto)
        self.lbl_estado_global.setObjectName(nombre_objeto)
        self.lbl_estado_global.style().unpolish(self.lbl_estado_global)
        self.lbl_estado_global.style().polish(self.lbl_estado_global)

    def _actualizar_etiqueta_contador(self):
        """Actualiza la etiqueta de tiempo restante y total de ciclos completados."""
        if not self.robot_activo:
            texto_tiempo = "--:--"
        elif self.hilo_activo is not None and self.hilo_activo.isRunning():
            texto_tiempo = "En curso..."
        else:
            minutos, segundos = divmod(max(0, self.segundos_restantes), 60)
            texto_tiempo = f"{minutos:02d}:{segundos:02d}"

        self.lbl_proximo_ciclo.setText(
            f"Próximo ciclo: {texto_tiempo}  |  Ciclos completados: {self.total_ciclos_completados}"
        )

    def _bloquear_controles_ejecucion(self, en_ejecucion: bool):
        """Habilita o deshabilita botones secundarios y parámetros durante un ciclo activo."""
        self.btn_ejecutar_ahora.setEnabled(not en_ejecucion)
        self.btn_actualizar_catalogos.setEnabled(not en_ejecucion)
        self.spin_intervalo.setEnabled(not en_ejecucion)
        self.spin_dias_atras.setEnabled(not en_ejecucion)
        self.spin_dia_cierre_vt16.setEnabled(not en_ejecucion)

    def _activar_modo_automatico_en_espera(self):
        """Activa el modo automático iniciando la cuenta regresiva sin descarga inmediata."""
        self.robot_activo = True
        self.segundos_restantes = self.spin_intervalo.value() * 60

        self.btn_iniciar_detener.setText("⏹ Detener Robot")
        self.btn_iniciar_detener.setObjectName("btn_danger")
        self.btn_iniciar_detener.style().unpolish(self.btn_iniciar_detener)
        self.btn_iniciar_detener.style().polish(self.btn_iniciar_detener)

        self._actualizar_insignia_estado("EN ESPERA", "badge_espera")
        self._bloquear_controles_ejecucion(False)
        self._actualizar_etiqueta_contador()
        self.timer_cuenta_regresiva.start()

        self._agregar_linea_consola(
            registrar_log_consola(
                "ℹ️", "ROBOT",
                f"Modo automático activo. Primera descarga en {self.spin_intervalo.value()} min (o ejecutar manualmente).",
            )
        )

    def _al_cambiar_intervalo(self, nuevo_intervalo: int):
        """Ajusta la cuenta regresiva activa si el usuario modifica el intervalo en espera."""
        if self.robot_activo and (self.hilo_activo is None or not self.hilo_activo.isRunning()):
            self.segundos_restantes = nuevo_intervalo * 60
            self._actualizar_etiqueta_contador()
            self._agregar_linea_consola(
                registrar_log_consola(
                    "ℹ️", "ROBOT",
                    f"Intervalo actualizado a {nuevo_intervalo} min. Cuenta regresiva reiniciada.",
                )
            )

    def _agregar_linea_consola(self, linea: str):
        """Agrega una línea a la bitácora visual manteniendo el scroll al final."""
        self.consola_log.appendPlainText(linea)

    def limpiar_bitacora(self):
        """Limpia las líneas mostradas en el visor de bitácora."""
        self.consola_log.clear()

    def alternar_keep_alive_windows(self, estado_check: int):
        """Activa o desactiva el Keep-Alive de Windows según el checkbox de la UI."""
        if estado_check == Qt.Checked:
            evitar_bloqueo_windows()
            self._agregar_linea_consola(
                registrar_log_consola("ℹ️", "ENERGÍA", "Keep-Alive de Windows activado.")
            )
        else:
            restaurar_energia_windows()
            self._agregar_linea_consola(
                registrar_log_consola("⚠️", "ENERGÍA", "Keep-Alive de Windows desactivado.")
            )

    def alternar_estado_robot(self):
        """Inicia o detiene el modo automático periódico del robot."""
        if not self.robot_activo:
            self._activar_modo_automatico_en_espera()
        else:
            self.robot_activo = False
            self.timer_cuenta_regresiva.stop()
            self.gestor_robot.solicitar_detencion()

            self.btn_iniciar_detener.setText("▶ Iniciar Robot")
            self.btn_iniciar_detener.setObjectName("btn_primary")
            self.btn_iniciar_detener.style().unpolish(self.btn_iniciar_detener)
            self.btn_iniciar_detener.style().polish(self.btn_iniciar_detener)

            if self.hilo_activo is None or not self.hilo_activo.isRunning():
                self._actualizar_insignia_estado("DETENIDO", "badge_detenido")
                self._bloquear_controles_ejecucion(False)

            self._actualizar_etiqueta_contador()
            self._agregar_linea_consola(
                registrar_log_consola("⚠️", "ROBOT", "Modo automático detenido por el usuario.")
            )

    def ejecutar_ciclo_manual(self):
        """Lanza un ciclo operativo inmediato respetando las reglas de actualización."""
        if self.hilo_activo is not None and self.hilo_activo.isRunning():
            return
        self._lanzar_hilo_robot(modo="ciclo", forzar_descargas=False)

    def ejecutar_catalogos_manual(self):
        """Lanza la regeneración manual de los 4 Parquets estáticos de catálogos."""
        if self.hilo_activo is not None and self.hilo_activo.isRunning():
            return
        self._lanzar_hilo_robot(modo="catalogos", forzar_descargas=False)

    def _lanzar_hilo_robot(self, modo: str, forzar_descargas: bool = False):
        """Instancia y arranca el QThread de trabajo conectando sus señales a la UI."""
        if self.hilo_activo is not None and self.hilo_activo.isRunning():
            return

        self.barra_progreso.setValue(0)
        self._actualizar_insignia_estado("EJECUTANDO", "badge_ejecutando")
        self._bloquear_controles_ejecucion(True)
        self._actualizar_etiqueta_contador()

        self.hilo_activo = HiloEjecucionRobot(
            gestor_robot=self.gestor_robot,
            modo=modo,
            intervalo_minutos=self.spin_intervalo.value(),
            dias_atras=self.spin_dias_atras.value(),
            dia_cierre_vt16=self.spin_dia_cierre_vt16.value(),
            forzar_descargas=forzar_descargas,
            parent=self,
        )
        self.hilo_activo.senal_log.connect(self._agregar_linea_consola)
        self.hilo_activo.senal_estado_tarea.connect(self._actualizar_fila_tarea)
        self.hilo_activo.senal_progreso.connect(self.barra_progreso.setValue)
        self.hilo_activo.senal_finalizado.connect(self._al_finalizar_hilo)
        self.hilo_activo.start()

    def _actualizar_fila_tarea(self, clave_tarea: str, estado: str, detalle: str):
        """Actualiza el estado y la fecha/hora de última actualización en la tabla."""
        fila = self.mapa_filas_tareas.get(clave_tarea)
        if fila is None:
            return

        fecha_hora_actual = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        item_estado = self.tabla_tareas.item(fila, 1)
        item_fecha_hora = self.tabla_tareas.item(fila, 2)

        item_estado.setText(estado)
        item_fecha_hora.setText(fecha_hora_actual)
        item_fecha_hora.setForeground(QBrush(QColor(COLOR_GRIS_OSCURO)))

        if estado in ("OK", "EN CURSO"):
            item_estado.setForeground(QBrush(QColor(COLOR_PRIMARIO_TEAL)))
        elif estado == "ERROR":
            item_estado.setForeground(QBrush(QColor(COLOR_ALERTA_ROJO)))
        elif estado == "AVISO":
            item_estado.setForeground(QBrush(QColor(COLOR_GRIS_OSCURO)))
        else:
            item_estado.setForeground(QBrush(QColor(COLOR_GRIS_MEDIO)))

    def _al_finalizar_hilo(self, respuesta: dict):
        """Procesa el resultado BAPIRET2 al terminar el hilo y programa la siguiente cuenta regresiva."""
        tipo_respuesta = respuesta.get("type", "E")
        if self.hilo_activo is not None and self.hilo_activo.modo == "ciclo" and tipo_respuesta in ("S", "W"):
            self.total_ciclos_completados += 1

        if tipo_respuesta == "E":
            self._actualizar_insignia_estado("CON ERRORES", "badge_error")
        elif self.robot_activo:
            self._actualizar_insignia_estado("EN ESPERA", "badge_espera")
        else:
            self._actualizar_insignia_estado("DETENIDO", "badge_detenido")

        if self.robot_activo:
            self.segundos_restantes = self.spin_intervalo.value() * 60
        else:
            self.segundos_restantes = 0

        self._bloquear_controles_ejecucion(False)
        self._actualizar_etiqueta_contador()

    def _tick_cuenta_regresiva(self):
        """Decrementa el contador de segundos y dispara el siguiente ciclo al llegar a cero."""
        if not self.robot_activo:
            return
        if self.hilo_activo is not None and self.hilo_activo.isRunning():
            return

        if self.segundos_restantes > 0:
            self.segundos_restantes -= 1
            self._actualizar_etiqueta_contador()
        else:
            self._lanzar_hilo_robot(modo="ciclo", forzar_descargas=False)

    def closeEvent(self, evento):
        """Detiene temporizadores, solicita cierre seguro del hilo y restaura energía de Windows."""
        self.robot_activo = False
        self.timer_cuenta_regresiva.stop()
        self.gestor_robot.solicitar_detencion()
        restaurar_energia_windows()
        if self.hilo_activo is not None and self.hilo_activo.isRunning():
            self.hilo_activo.wait(3000)
        evento.accept()


def iniciar_aplicacion_robot():
    """Punto de entrada principal de la aplicación PyQt5 ZQL SafeFlow Robot."""
    app = QApplication(sys.argv)
    configurar_icono_app(app)

    ventana = VentanaRobotDescargas(inicio_automatico=True)
    ventana.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    iniciar_aplicacion_robot()
