# gui_renombrador_remisiones.py
"""
Interfaz gráfica independiente en PyQt5 de ZQL SafeFlow para el renombrado automático
de remisiones PDF escaneadas mediante recorte de esquina superior derecha y OCR local.

Mantiene separación estricta de responsabilidades: toda la lógica de PDF, OCR, validación
de formatos oficiales (^753\\d{7}$ y ^83\\d{6}$) y renombrado seguro reside en
manager_renombrador_remisiones.py.
"""
import os
import sys
import threading
from typing import Optional

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QIcon, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from manager_renombrador_remisiones import (
    abrir_archivo_o_carpeta_sistema,
    ejecutar_lote_renombrado_remisiones,
    listar_archivos_pdf_en_carpeta,
    registrar_log_renombrador,
    verificar_dependencias_ocr,
)

try:
    from gui_selector_planta import configurar_icono_app
except ImportError:
    configurar_icono_app = None

try:
    from prevent_sleep import evitar_bloqueo_windows, restaurar_energia_windows
except ImportError:
    evitar_bloqueo_windows = None
    restaurar_energia_windows = None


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

# Colores semánticos para filas de estado en la tabla de resultados
COLOR_EXITO_TEXTO = "#1E6F50"
COLOR_EXITO_FONDO = "#E9F7F1"
COLOR_DUPLICADO_TEXTO = "#9A5B00"
COLOR_DUPLICADO_FONDO = "#FFF6E0"
COLOR_NO_DETECTADO_FONDO = "#FDECEC"

MAX_LINEAS_BITACORA = 1000
INDICE_VISTA_PRINCIPAL = 0
INDICE_VISTA_BITACORA = 1


class HiloRenombradorRemisiones(QThread):
    """
    Hilo en segundo plano (QThread) que ejecuta el lote de detección OCR y renombrado
    de PDFs sin congelar la interfaz gráfica PyQt5.
    """

    senal_progreso = pyqtSignal(dict)
    senal_archivo_procesado = pyqtSignal(dict)
    senal_log = pyqtSignal(str)
    senal_finalizado = pyqtSignal(dict)

    def __init__(
        self,
        ruta_carpeta: str,
        modo_simulacion: bool = False,
        parent=None,
    ):
        """
        Inicializa los parámetros de ejecución del hilo de renombrado por lote.

        Recibe:
            ruta_carpeta (str): Ruta absoluta de la carpeta de escaneos PDF.
            modo_simulacion (bool): True para ejecutar solo vista previa sin renombrar.
            parent (QObject | None): Objeto padre de Qt.

        Devuelve:
            None.
        """
        super().__init__(parent)
        self.ruta_carpeta = ruta_carpeta
        self.modo_simulacion = bool(modo_simulacion)
        self.evento_cancelar = threading.Event()

    def solicitar_cancelacion(self):
        """
        Activa la bandera cooperativa para detener el procesamiento del lote de forma segura.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        self.evento_cancelar.set()

    def run(self):
        """
        Ejecuta el recorrido cíclico de archivos PDF dentro del hilo secundario y emite el
        resultado estándar BAPIRET2 al finalizar.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        try:
            respuesta = ejecutar_lote_renombrado_remisiones(
                ruta_carpeta=self.ruta_carpeta,
                modo_simulacion=self.modo_simulacion,
                callback_progreso=self.senal_progreso.emit,
                callback_archivo=self.senal_archivo_procesado.emit,
                callback_log=self.senal_log.emit,
                evento_cancelar=self.evento_cancelar,
            )
            self.senal_finalizado.emit(respuesta)
        except Exception as error_hilo:
            respuesta_error = {
                "type": "E",
                "success": False,
                "message": f"Error inesperado durante el procesamiento del lote: {error_hilo}",
                "data": None,
            }
            self.senal_finalizado.emit(respuesta_error)


class VentanaRenombradorRemisiones(QMainWindow):
    """
    Ventana principal de ZQL SafeFlow — Renombrador Automático de Remisiones PDF.
    Gestiona exclusivamente presentación, interacción del usuario y visualización en tiempo real.
    """

    def __init__(self):
        """
        Inicializa la ventana principal, estado operativo, componentes gráficos y estilos.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        super().__init__()
        self.hilo_renombrador: Optional[HiloRenombradorRemisiones] = None
        self.ruta_carpeta_escaneos: str = ""
        self.total_archivos_en_carpeta: int = 0
        self.keep_alive_activo: bool = False
        self.filtro_categoria_activo: str = "todos"

        self.setWindowTitle("ZQL SafeFlow — Renombrador Automático de Remisiones PDF")
        self.setMinimumSize(980, 720)
        self.resize(1080, 780)

        self._construir_interfaz()
        self._aplicar_estilos()
        self._configurar_icono_ventana()
        self._verificar_entorno_inicial()

    def _obtener_ruta_recurso(self, ruta_relativa: str) -> str:
        """
        Resuelve rutas de recursos gráficos compatibles con ejecución directa y PyInstaller.

        Recibe:
            ruta_relativa (str): Ruta relativa desde la raíz del proyecto (ej. 'images/logo_short.png').

        Devuelve:
            str: Ruta absoluta del recurso.
        """
        directorio_base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(directorio_base, ruta_relativa)

    def _configurar_icono_ventana(self):
        """
        Asigna el ícono institucional de ZQL SafeFlow a la ventana principal.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if configurar_icono_app is not None:
            try:
                configurar_icono_app(self)
                return
            except Exception:
                pass

        ruta_icono = self._obtener_ruta_recurso(os.path.join("images", "logo_short_ico.ico"))
        if os.path.exists(ruta_icono):
            self.setWindowIcon(QIcon(ruta_icono))

    def _verificar_entorno_inicial(self):
        """
        Valida las dependencias OCR locales al abrir la ventana y registra el estado en bitácora.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        respuesta_deps = verificar_dependencias_ocr()
        if respuesta_deps["success"]:
            self._agregar_linea_bitacora(
                registrar_log_renombrador(
                    "✅",
                    "UI",
                    f"{respuesta_deps['message']} Seleccione una carpeta de escaneos para iniciar.",
                )
            )
            self.lbl_estado_operacion.setText(
                "Listo. Seleccione la carpeta local con los PDFs escaneados."
            )
        else:
            self._actualizar_insignia_estado("SIN OCR", "badge_error")
            self._agregar_linea_bitacora(
                registrar_log_renombrador("❌", "UI", respuesta_deps["message"])
            )
            self.lbl_estado_operacion.setText(respuesta_deps["message"])

    def _construir_interfaz(self):
        """
        Construye el encabezado institucional y las vistas apiladas (Principal y Bitácora).

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        widget_central = QWidget(self)
        self.setCentralWidget(widget_central)

        layout_principal = QVBoxLayout(widget_central)
        layout_principal.setContentsMargins(0, 0, 0, 0)
        layout_principal.setSpacing(0)

        layout_principal.addWidget(self._crear_encabezado())

        contenedor_cuerpo = QWidget()
        layout_cuerpo = QVBoxLayout(contenedor_cuerpo)
        layout_cuerpo.setContentsMargins(20, 14, 20, 16)
        layout_cuerpo.setSpacing(0)

        self.stack_vistas = QStackedWidget()

        # Página 0: Vista principal operativa
        self.vista_principal = QWidget()
        layout_vista_principal = QVBoxLayout(self.vista_principal)
        layout_vista_principal.setContentsMargins(0, 0, 0, 0)
        layout_vista_principal.setSpacing(12)

        layout_vista_principal.addWidget(self._crear_panel_controles())
        layout_vista_principal.addWidget(self._crear_panel_progreso_y_resumen())
        layout_vista_principal.addWidget(self._crear_panel_tabla_resultados(), stretch=1)

        # Página 1: Vista de bitácora completa
        self.marco_bitacora = self._crear_panel_bitacora()

        self.stack_vistas.addWidget(self.vista_principal)
        self.stack_vistas.addWidget(self.marco_bitacora)
        self.stack_vistas.setCurrentIndex(INDICE_VISTA_PRINCIPAL)

        layout_cuerpo.addWidget(self.stack_vistas, stretch=1)
        layout_principal.addWidget(contenedor_cuerpo, stretch=1)

    def _crear_encabezado(self) -> QFrame:
        """
        Crea la barra superior en Teal Institucional (#008080) con logotipo, título, botón de
        bitácora e insignia de estado.

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Contenedor del encabezado institucional.
        """
        marco_encabezado = QFrame()
        marco_encabezado.setObjectName("header_bar")
        marco_encabezado.setFixedHeight(68)

        layout_encabezado = QHBoxLayout(marco_encabezado)
        layout_encabezado.setContentsMargins(20, 8, 20, 8)
        layout_encabezado.setSpacing(14)

        ruta_logo = self._obtener_ruta_recurso(os.path.join("images", "logo_short.png"))
        if os.path.exists(ruta_logo):
            etiqueta_logo = QLabel()
            pixmap_logo = QPixmap(ruta_logo).scaled(
                38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            etiqueta_logo.setPixmap(pixmap_logo)
            etiqueta_logo.setStyleSheet("background-color: transparent;")
            layout_encabezado.addWidget(etiqueta_logo)

        bloque_titulo = QVBoxLayout()
        bloque_titulo.setSpacing(2)

        lbl_titulo = QLabel("ZQL SafeFlow — Renombrador Automático de Remisiones")
        lbl_titulo.setObjectName("header_title")
        bloque_titulo.addWidget(lbl_titulo)

        lbl_subtitulo = QLabel(
            "Detección OCR local en esquina superior derecha (formatos 753 + 7 dígitos y 83 + 6 dígitos)"
        )
        lbl_subtitulo.setObjectName("header_subtitle")
        bloque_titulo.addWidget(lbl_subtitulo)

        layout_encabezado.addLayout(bloque_titulo)
        layout_encabezado.addStretch(1)

        self.btn_alternar_bitacora = QPushButton("☰ Mostrar Bitácora")
        self.btn_alternar_bitacora.setObjectName("btn_header_menu")
        self.btn_alternar_bitacora.setCursor(Qt.PointingHandCursor)
        self.btn_alternar_bitacora.setFixedHeight(32)
        self.btn_alternar_bitacora.clicked.connect(self.alternar_vista_bitacora)
        layout_encabezado.addWidget(
            self.btn_alternar_bitacora,
            alignment=Qt.AlignRight | Qt.AlignVCenter,
        )

        self.lbl_insignia_estado = QLabel("LISTO")
        self.lbl_insignia_estado.setObjectName("badge_listo")
        self.lbl_insignia_estado.setAlignment(Qt.AlignCenter)
        layout_encabezado.addWidget(
            self.lbl_insignia_estado,
            alignment=Qt.AlignRight | Qt.AlignVCenter,
        )

        return marco_encabezado

    def _crear_panel_controles(self) -> QFrame:
        """
        Crea la tarjeta de controles superiores: selección de carpeta, checkbox de simulación
        y botones de ejecución y cancelación.

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Panel superior de controles.
        """
        marco_controles = QFrame()
        marco_controles.setObjectName("card_panel")

        layout_controles = QVBoxLayout(marco_controles)
        layout_controles.setContentsMargins(16, 12, 16, 12)
        layout_controles.setSpacing(10)

        # Fila 1: Selección de carpeta local de escaneos
        fila_carpeta = QHBoxLayout()
        fila_carpeta.setSpacing(10)

        self.btn_seleccionar_carpeta = QPushButton("Seleccionar Carpeta de Escaneos")
        self.btn_seleccionar_carpeta.setObjectName("btn_secondary")
        self.btn_seleccionar_carpeta.setCursor(Qt.PointingHandCursor)
        self.btn_seleccionar_carpeta.setMinimumHeight(36)
        self.btn_seleccionar_carpeta.clicked.connect(self.seleccionar_carpeta_escaneos)
        fila_carpeta.addWidget(self.btn_seleccionar_carpeta)

        self.lbl_ruta_carpeta = QLabel("Sin carpeta seleccionada")
        self.lbl_ruta_carpeta.setObjectName("path_value")
        self.lbl_ruta_carpeta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fila_carpeta.addWidget(self.lbl_ruta_carpeta, stretch=1)

        self.lbl_conteo_pdfs = QLabel("0 PDFs")
        self.lbl_conteo_pdfs.setObjectName("pill_conteo")
        self.lbl_conteo_pdfs.setAlignment(Qt.AlignCenter)
        fila_carpeta.addWidget(self.lbl_conteo_pdfs)

        self.btn_abrir_carpeta = QPushButton("Abrir Carpeta")
        self.btn_abrir_carpeta.setObjectName("btn_ghost")
        self.btn_abrir_carpeta.setCursor(Qt.PointingHandCursor)
        self.btn_abrir_carpeta.setMinimumHeight(34)
        self.btn_abrir_carpeta.setEnabled(False)
        self.btn_abrir_carpeta.clicked.connect(self.abrir_carpeta_seleccionada)
        fila_carpeta.addWidget(self.btn_abrir_carpeta)

        layout_controles.addLayout(fila_carpeta)

        # Separador horizontal sutil
        divisor = QFrame()
        divisor.setFrameShape(QFrame.HLine)
        divisor.setObjectName("divider_line")
        layout_controles.addWidget(divisor)

        # Fila 2: Checkbox de modo simulación + botones de inicio y cancelación
        fila_ejecucion = QHBoxLayout()
        fila_ejecucion.setSpacing(12)

        bloque_checkbox = QVBoxLayout()
        bloque_checkbox.setSpacing(2)

        self.chk_modo_simulacion = QCheckBox("Modo simulación (probar lectura sin renombrar)")
        self.chk_modo_simulacion.setObjectName("chk_simulacion")
        self.chk_modo_simulacion.setChecked(False)
        self.chk_modo_simulacion.setCursor(Qt.PointingHandCursor)
        self.chk_modo_simulacion.toggled.connect(self._actualizar_aviso_modo_simulacion)
        bloque_checkbox.addWidget(self.chk_modo_simulacion)

        self.lbl_aviso_modo = QLabel(
            "Modo directo: renombrará cada PDF válido a <remisión>.pdf sin sobrescribir duplicados."
        )
        self.lbl_aviso_modo.setObjectName("lbl_info_neutro")
        bloque_checkbox.addWidget(self.lbl_aviso_modo)

        fila_ejecucion.addLayout(bloque_checkbox, stretch=1)

        self.btn_iniciar_renombrado = QPushButton("Iniciar Renombrado Automático")
        self.btn_iniciar_renombrado.setObjectName("btn_primary")
        self.btn_iniciar_renombrado.setCursor(Qt.PointingHandCursor)
        self.btn_iniciar_renombrado.setMinimumHeight(38)
        self.btn_iniciar_renombrado.setEnabled(False)
        self.btn_iniciar_renombrado.clicked.connect(self.iniciar_renombrado_automatico)
        fila_ejecucion.addWidget(self.btn_iniciar_renombrado)

        self.btn_cancelar = QPushButton("Cancelar")
        self.btn_cancelar.setObjectName("btn_danger")
        self.btn_cancelar.setCursor(Qt.PointingHandCursor)
        self.btn_cancelar.setMinimumHeight(38)
        self.btn_cancelar.setEnabled(False)
        self.btn_cancelar.clicked.connect(self.cancelar_proceso_en_curso)
        fila_ejecucion.addWidget(self.btn_cancelar)

        layout_controles.addLayout(fila_ejecucion)
        return marco_controles

    def _crear_tarjeta_kpi(
        self,
        titulo: str,
        valor_inicial: str = "0",
        detalle_inicial: str = "",
        estilo_valor: str = "kpi_value",
    ) -> tuple:
        """
        Crea una tarjeta métrica minimalista para el resumen en tiempo real del lote.

        Recibe:
            titulo (str): Etiqueta superior del indicador.
            valor_inicial (str): Valor inicial mostrado.
            detalle_inicial (str): Subtítulo auxiliar debajo del valor.
            estilo_valor (str): Nombre QSS para el número principal.

        Devuelve:
            tuple: (QFrame tarjeta, QLabel valor, QLabel detalle).
        """
        tarjeta = QFrame()
        tarjeta.setObjectName("kpi_card")
        tarjeta.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout_tarjeta = QVBoxLayout(tarjeta)
        layout_tarjeta.setContentsMargins(12, 8, 12, 8)
        layout_tarjeta.setSpacing(2)

        lbl_titulo = QLabel(titulo)
        lbl_titulo.setObjectName("kpi_title")
        layout_tarjeta.addWidget(lbl_titulo)

        lbl_valor = QLabel(valor_inicial)
        lbl_valor.setObjectName(estilo_valor)
        layout_tarjeta.addWidget(lbl_valor)

        lbl_detalle = QLabel(detalle_inicial)
        lbl_detalle.setObjectName("kpi_detail")
        layout_tarjeta.addWidget(lbl_detalle)

        return tarjeta, lbl_valor, lbl_detalle

    def _crear_panel_progreso_y_resumen(self) -> QFrame:
        """
        Crea el panel de barra de progreso (X / Total de archivos) y las 4 tarjetas resumen.

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Contenedor de barra de progreso y KPIs.
        """
        marco_progreso = QFrame()
        marco_progreso.setObjectName("card_panel")

        layout_progreso = QVBoxLayout(marco_progreso)
        layout_progreso.setContentsMargins(16, 12, 16, 12)
        layout_progreso.setSpacing(10)

        # Estado y contador de progreso
        bloque_barra = QVBoxLayout()
        bloque_barra.setSpacing(4)

        fila_estado = QHBoxLayout()
        self.lbl_estado_operacion = QLabel("En espera de carpeta de escaneos.")
        self.lbl_estado_operacion.setObjectName("status_operation")
        fila_estado.addWidget(self.lbl_estado_operacion, stretch=1)

        self.lbl_contador_progreso = QLabel("0 / 0 archivos")
        self.lbl_contador_progreso.setObjectName("lbl_info_neutro")
        self.lbl_contador_progreso.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        fila_estado.addWidget(self.lbl_contador_progreso)

        bloque_barra.addLayout(fila_estado)

        self.barra_progreso = QProgressBar()
        self.barra_progreso.setRange(0, 100)
        self.barra_progreso.setValue(0)
        self.barra_progreso.setFormat("0 / 0 archivos")
        self.barra_progreso.setTextVisible(True)
        self.barra_progreso.setFixedHeight(20)
        bloque_barra.addWidget(self.barra_progreso)

        layout_progreso.addLayout(bloque_barra)

        # Cuadrícula de 4 tarjetas resumen
        grid_kpis = QGridLayout()
        grid_kpis.setSpacing(10)

        tarjeta_proc, self.lbl_kpi_procesados, self.lbl_kpi_procesados_detalle = (
            self._crear_tarjeta_kpi(
                "Procesados",
                "0",
                "De 0 archivos en carpeta",
                estilo_valor="kpi_value",
            )
        )
        tarjeta_exito, self.lbl_kpi_exitosos, self.lbl_kpi_exitosos_detalle = (
            self._crear_tarjeta_kpi(
                "Renombrados con éxito",
                "0",
                "Formato oficial validado",
                estilo_valor="kpi_value_primary",
            )
        )
        tarjeta_dup, self.lbl_kpi_duplicados, self.lbl_kpi_duplicados_detalle = (
            self._crear_tarjeta_kpi(
                "Duplicados ajustados",
                "0",
                "Con sufijo _2, _3 sin sobrescribir",
                estilo_valor="kpi_value",
            )
        )
        tarjeta_rev, self.lbl_kpi_revision, self.lbl_kpi_revision_detalle = (
            self._crear_tarjeta_kpi(
                "Requieren revisión manual",
                "0",
                "Conservan nombre original",
                estilo_valor="kpi_value",
            )
        )

        grid_kpis.addWidget(tarjeta_proc, 0, 0)
        grid_kpis.addWidget(tarjeta_exito, 0, 1)
        grid_kpis.addWidget(tarjeta_dup, 0, 2)
        grid_kpis.addWidget(tarjeta_rev, 0, 3)

        layout_progreso.addLayout(grid_kpis)
        return marco_progreso

    def _crear_panel_tabla_resultados(self) -> QFrame:
        """
        Crea la tabla de resultados en tiempo real con columnas:
        Nombre Original | Remisión Detectada | Nuevo Nombre | Estatus.

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Contenedor de filtros rápidos y QTableWidget.
        """
        marco_tabla = QFrame()
        marco_tabla.setObjectName("card_panel")

        layout_tabla = QVBoxLayout(marco_tabla)
        layout_tabla.setContentsMargins(16, 12, 16, 12)
        layout_tabla.setSpacing(8)

        # Barra superior de tabla con filtros rápidos
        fila_encabezado = QHBoxLayout()
        fila_encabezado.setSpacing(8)

        lbl_titulo_tabla = QLabel("Resultados en Tiempo Real")
        lbl_titulo_tabla.setObjectName("section_title")
        fila_encabezado.addWidget(lbl_titulo_tabla)

        lbl_ayuda_doble_clic = QLabel("(Doble clic en una fila para abrir el PDF)")
        lbl_ayuda_doble_clic.setObjectName("lbl_info_neutro")
        fila_encabezado.addWidget(lbl_ayuda_doble_clic)

        fila_encabezado.addStretch(1)

        self.botones_filtro = {}
        definicion_filtros = [
            ("todos", "Todos"),
            ("exitoso", "Exitosos"),
            ("duplicado", "Duplicados"),
            ("revision_manual", "Revisión manual"),
        ]
        for clave_filtro, etiqueta_filtro in definicion_filtros:
            boton_filtro = QPushButton(etiqueta_filtro)
            boton_filtro.setCheckable(True)
            boton_filtro.setChecked(clave_filtro == "todos")
            boton_filtro.setObjectName("btn_filter")
            boton_filtro.setCursor(Qt.PointingHandCursor)
            boton_filtro.clicked.connect(
                lambda _, clave=clave_filtro: self.aplicar_filtro_tabla(clave)
            )
            self.botones_filtro[clave_filtro] = boton_filtro
            fila_encabezado.addWidget(boton_filtro)

        layout_tabla.addLayout(fila_encabezado)

        # Tabla principal de 4 columnas obligatorias
        self.tabla_resultados = QTableWidget(0, 4)
        self.tabla_resultados.setHorizontalHeaderLabels(
            ["Nombre Original", "Remisión Detectada", "Nuevo Nombre", "Estatus"]
        )
        self.tabla_resultados.verticalHeader().setVisible(False)
        self.tabla_resultados.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabla_resultados.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabla_resultados.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tabla_resultados.setAlternatingRowColors(False)
        self.tabla_resultados.setFocusPolicy(Qt.NoFocus)
        self.tabla_resultados.cellDoubleClicked.connect(self._abrir_pdf_de_fila)

        encabezado = self.tabla_resultados.horizontalHeader()
        encabezado.setSectionResizeMode(0, QHeaderView.Stretch)
        encabezado.setSectionResizeMode(1, QHeaderView.Fixed)
        encabezado.setSectionResizeMode(2, QHeaderView.Stretch)
        encabezado.setSectionResizeMode(3, QHeaderView.Fixed)

        self.tabla_resultados.setColumnWidth(1, 175)
        self.tabla_resultados.setColumnWidth(3, 195)

        layout_tabla.addWidget(self.tabla_resultados, stretch=1)
        return marco_tabla

    def _crear_panel_bitacora(self) -> QFrame:
        """
        Crea la vista de bitácora cronológica a pantalla completa (oculta por defecto).

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Contenedor completo de la bitácora.
        """
        marco_bitacora = QFrame()
        marco_bitacora.setObjectName("card_panel")

        layout_bitacora = QVBoxLayout(marco_bitacora)
        layout_bitacora.setContentsMargins(16, 14, 16, 14)
        layout_bitacora.setSpacing(10)

        fila_titulo = QHBoxLayout()
        fila_titulo.setSpacing(10)

        lbl_titulo_bitacora = QLabel("Bitácora de Renombrado OCR en Tiempo Real")
        lbl_titulo_bitacora.setObjectName("section_title")
        fila_titulo.addWidget(lbl_titulo_bitacora)

        fila_titulo.addStretch(1)

        btn_limpiar_bitacora = QPushButton("Limpiar Bitácora")
        btn_limpiar_bitacora.setObjectName("btn_ghost")
        btn_limpiar_bitacora.setCursor(Qt.PointingHandCursor)
        btn_limpiar_bitacora.clicked.connect(self.limpiar_bitacora)
        fila_titulo.addWidget(btn_limpiar_bitacora)

        btn_volver = QPushButton("← Volver al Renombrador")
        btn_volver.setObjectName("btn_secondary")
        btn_volver.setCursor(Qt.PointingHandCursor)
        btn_volver.clicked.connect(self.alternar_vista_bitacora)
        fila_titulo.addWidget(btn_volver)

        layout_bitacora.addLayout(fila_titulo)

        self.consola_bitacora = QPlainTextEdit()
        self.consola_bitacora.setReadOnly(True)
        self.consola_bitacora.setMaximumBlockCount(MAX_LINEAS_BITACORA)
        self.consola_bitacora.setFont(QFont("Consolas", 9))
        self.consola_bitacora.setObjectName("console_output")
        layout_bitacora.addWidget(self.consola_bitacora, stretch=1)

        return marco_bitacora

    def _aplicar_estilos(self):
        """
        Aplica la paleta institucional obligatoria de ZQL SafeFlow (#008080, #FFFFFF, #4A4E54,
        #6C757D y #8B1E24) con minimalismo funcional y alto contraste.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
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
            QPushButton#btn_header_menu {{
                background-color: rgba(255, 255, 255, 0.14);
                color: {COLOR_FONDO_BLANCO};
                border: 1px solid rgba(255, 255, 255, 0.65);
                border-radius: 5px;
                padding: 4px 12px;
                font-size: 12px;
                font-weight: 700;
            }}
            QPushButton#btn_header_menu:hover {{
                background-color: rgba(255, 255, 255, 0.26);
                border-color: {COLOR_FONDO_BLANCO};
            }}
            QLabel#badge_listo, QLabel#badge_activo, QLabel#badge_completado, QLabel#badge_error {{
                padding: 4px 14px;
                border-radius: 10px;
                font-size: 11px;
                font-weight: 700;
                min-width: 112px;
            }}
            QLabel#badge_listo {{
                background-color: {COLOR_GRIS_OSCURO};
                color: {COLOR_FONDO_BLANCO};
            }}
            QLabel#badge_activo {{
                background-color: #E0F2F2;
                color: {COLOR_PRIMARIO_TEAL};
            }}
            QLabel#badge_completado {{
                background-color: {COLOR_FONDO_BLANCO};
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
            QFrame#kpi_card {{
                background-color: {COLOR_FONDO_SUAVE};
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
            QLabel#path_value {{
                color: {COLOR_GRIS_OSCURO};
                background-color: {COLOR_FONDO_SUAVE};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 5px 10px;
                font-weight: 600;
            }}
            QLabel#pill_conteo {{
                color: {COLOR_PRIMARIO_TEAL};
                background-color: #E6F4F4;
                border: 1px solid #B7DFDF;
                border-radius: 4px;
                padding: 5px 10px;
                font-size: 12px;
                font-weight: 700;
                min-width: 78px;
            }}
            QLabel#status_operation {{
                color: {COLOR_GRIS_OSCURO};
                font-weight: 700;
            }}
            QLabel#lbl_info_neutro {{
                color: {COLOR_GRIS_MEDIO};
                font-size: 12px;
            }}
            QLabel#lbl_info_simulacion {{
                color: {COLOR_PRIMARIO_TEAL};
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#kpi_title {{
                color: {COLOR_GRIS_MEDIO};
                background-color: transparent;
                font-size: 11px;
                font-weight: 700;
            }}
            QLabel#kpi_value {{
                color: {COLOR_GRIS_OSCURO};
                background-color: transparent;
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#kpi_value_primary {{
                color: {COLOR_PRIMARIO_TEAL};
                background-color: transparent;
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#kpi_value_warning {{
                color: {COLOR_DUPLICADO_TEXTO};
                background-color: transparent;
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#kpi_value_alert {{
                color: {COLOR_ALERTA_ROJO};
                background-color: transparent;
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#kpi_detail {{
                color: {COLOR_GRIS_MEDIO};
                background-color: transparent;
                font-size: 11px;
            }}
            QCheckBox#chk_simulacion {{
                color: {COLOR_GRIS_OSCURO};
                font-weight: 600;
                spacing: 8px;
            }}
            QCheckBox#chk_simulacion::indicator {{
                width: 18px;
                height: 18px;
            }}
            QPushButton#btn_primary {{
                background-color: {COLOR_PRIMARIO_TEAL};
                color: {COLOR_FONDO_BLANCO};
                border: none;
                border-radius: 5px;
                padding: 6px 20px;
                font-size: 13px;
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
                padding: 6px 18px;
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
                padding: 5px 14px;
                font-weight: 600;
            }}
            QPushButton#btn_secondary:hover {{
                background-color: {COLOR_FONDO_SUAVE};
                border-color: {COLOR_PRIMARIO_TEAL};
                color: {COLOR_PRIMARIO_TEAL};
            }}
            QPushButton#btn_primary:disabled,
            QPushButton#btn_secondary:disabled,
            QPushButton#btn_danger:disabled {{
                background-color: #E9ECEF;
                color: {COLOR_GRIS_MEDIO};
                border: 1px solid {COLOR_BORDE_SUAVE};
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
            QPushButton#btn_filter {{
                background-color: {COLOR_FONDO_BLANCO};
                color: {COLOR_GRIS_MEDIO};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 3px 10px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#btn_filter:hover {{
                border-color: {COLOR_PRIMARIO_TEAL};
                color: {COLOR_PRIMARIO_TEAL};
            }}
            QPushButton#btn_filter:checked {{
                background-color: {COLOR_PRIMARIO_TEAL};
                color: {COLOR_FONDO_BLANCO};
                border-color: {COLOR_PRIMARIO_TEAL};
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
                border-radius: 4px;
                gridline-color: {COLOR_BORDE_SUAVE};
                background-color: {COLOR_FONDO_BLANCO};
                selection-background-color: #E0F2F2;
                selection-color: {COLOR_GRIS_OSCURO};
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
                padding: 8px;
            }}
            """
        )

    def _refrescar_estilo_widget(self, widget: QWidget, nombre_objeto: str):
        """
        Actualiza dinámicamente el objectName QSS de una etiqueta o tarjeta y fuerza su repintado.

        Recibe:
            widget (QWidget): Control de Qt cuyo estilo cambiará.
            nombre_objeto (str): Identificador definido en la hoja de estilos.

        Devuelve:
            None.
        """
        widget.setObjectName(nombre_objeto)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _actualizar_insignia_estado(self, texto: str, nombre_estilo: str):
        """
        Actualiza el texto y color de la insignia de estado en el encabezado.

        Recibe:
            texto (str): Etiqueta breve de estado (ej. 'LISTO', 'PROCESANDO', 'COMPLETADO').
            nombre_estilo (str): Nombre QSS de la insignia.

        Devuelve:
            None.
        """
        self.lbl_insignia_estado.setText(texto)
        self._refrescar_estilo_widget(self.lbl_insignia_estado, nombre_estilo)

    def _actualizar_aviso_modo_simulacion(self, esta_marcado: bool):
        """
        Actualiza el texto informativo según si el usuario activó el modo simulación.

        Recibe:
            esta_marcado (bool): True si el modo simulación está habilitado.

        Devuelve:
            None.
        """
        if esta_marcado:
            self.lbl_aviso_modo.setText(
                "Modo simulación activo: probará la lectura OCR y mostrará vista previa sin renombrar archivos."
            )
            self._refrescar_estilo_widget(self.lbl_aviso_modo, "lbl_info_simulacion")
        else:
            self.lbl_aviso_modo.setText(
                "Modo directo: renombrará cada PDF válido a <remisión>.pdf sin sobrescribir duplicados."
            )
            self._refrescar_estilo_widget(self.lbl_aviso_modo, "lbl_info_neutro")

    def _establecer_estado_controles_ejecucion(self, en_ejecucion: bool):
        """
        Habilita o bloquea los controles interactivos mientras corre el hilo de procesamiento.

        Recibe:
            en_ejecucion (bool): True si el QThread está activo.

        Devuelve:
            None.
        """
        tiene_carpeta_valida = bool(self.ruta_carpeta_escaneos) and os.path.isdir(
            self.ruta_carpeta_escaneos
        )
        puede_iniciar = (not en_ejecucion) and tiene_carpeta_valida and (self.total_archivos_en_carpeta > 0)

        self.btn_seleccionar_carpeta.setEnabled(not en_ejecucion)
        self.chk_modo_simulacion.setEnabled(not en_ejecucion)
        self.btn_abrir_carpeta.setEnabled((not en_ejecucion) and tiene_carpeta_valida)
        self.btn_iniciar_renombrado.setEnabled(puede_iniciar)
        self.btn_cancelar.setEnabled(en_ejecucion)

    def _reiniciar_metricas_y_tabla(self, total_esperado: int):
        """
        Limpia la tabla y restablece contadores y barra de progreso antes de iniciar un lote.

        Recibe:
            total_esperado (int): Total de archivos PDF detectados en la carpeta seleccionada.

        Devuelve:
            None.
        """
        self.tabla_resultados.setRowCount(0)
        self.aplicar_filtro_tabla("todos")

        self.barra_progreso.setRange(0, max(1, total_esperado))
        self.barra_progreso.setValue(0)
        self.barra_progreso.setFormat(f"0 / {total_esperado} archivos")
        self.lbl_contador_progreso.setText(f"0 / {total_esperado} archivos")

        self.lbl_kpi_procesados.setText("0")
        self.lbl_kpi_procesados_detalle.setText(f"De {total_esperado:,} archivos en carpeta")

        self.lbl_kpi_exitosos.setText("0")
        self.lbl_kpi_exitosos_detalle.setText(
            "Vista previa sin renombrar"
            if self.chk_modo_simulacion.isChecked()
            else "Renombrados en disco"
        )

        self.lbl_kpi_duplicados.setText("0")
        self._refrescar_estilo_widget(self.lbl_kpi_duplicados, "kpi_value")

        self.lbl_kpi_revision.setText("0")
        self._refrescar_estilo_widget(self.lbl_kpi_revision, "kpi_value")

    def alternar_vista_bitacora(self):
        """
        Alterna entre la vista operativa principal y la vista de bitácora a pantalla completa.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.stack_vistas.currentIndex() == INDICE_VISTA_PRINCIPAL:
            self.stack_vistas.setCurrentIndex(INDICE_VISTA_BITACORA)
            self.btn_alternar_bitacora.setText("← Volver al Renombrador")
        else:
            self.stack_vistas.setCurrentIndex(INDICE_VISTA_PRINCIPAL)
            self.btn_alternar_bitacora.setText("☰ Mostrar Bitácora")

    def seleccionar_carpeta_escaneos(self):
        """
        Abre el selector de carpetas de Windows, cuenta los PDFs locales y prepara el lote.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.hilo_renombrador is not None and self.hilo_renombrador.isRunning():
            return

        carpeta_inicial = self.ruta_carpeta_escaneos or os.path.expanduser("~")
        carpeta_elegida = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar Carpeta de Escaneos PDF",
            carpeta_inicial,
            QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks,
        )
        if not carpeta_elegida:
            return

        respuesta_listado = listar_archivos_pdf_en_carpeta(carpeta_elegida)
        if not respuesta_listado["success"]:
            QMessageBox.critical(
                self,
                "Carpeta no accesible",
                respuesta_listado["message"],
            )
            return

        datos_carpeta = respuesta_listado["data"]
        self.ruta_carpeta_escaneos = datos_carpeta["ruta_carpeta"]
        self.total_archivos_en_carpeta = datos_carpeta["total_archivos"]

        self.lbl_ruta_carpeta.setText(self.ruta_carpeta_escaneos)
        self.lbl_ruta_carpeta.setToolTip(self.ruta_carpeta_escaneos)
        self.lbl_conteo_pdfs.setText(f"{self.total_archivos_en_carpeta:,} PDFs")

        self._reiniciar_metricas_y_tabla(self.total_archivos_en_carpeta)
        self._establecer_estado_controles_ejecucion(False)

        if self.total_archivos_en_carpeta == 0:
            self._actualizar_insignia_estado("SIN PDFS", "badge_listo")
            self.lbl_estado_operacion.setText(
                "No se encontraron archivos PDF directamente dentro de la carpeta elegida."
            )
            self._agregar_linea_bitacora(
                registrar_log_renombrador(
                    "⚠️",
                    "UI",
                    f"Carpeta seleccionada sin PDFs: {self.ruta_carpeta_escaneos}",
                )
            )
        else:
            self._actualizar_insignia_estado("LISTO", "badge_listo")
            self.lbl_estado_operacion.setText(
                f"{self.total_archivos_en_carpeta:,} archivos PDF listos. "
                "Presione 'Iniciar Renombrado Automático'."
            )
            self._agregar_linea_bitacora(
                registrar_log_renombrador(
                    "ℹ️",
                    "UI",
                    (
                        f"Carpeta seleccionada ({self.total_archivos_en_carpeta:,} PDFs): "
                        f"{self.ruta_carpeta_escaneos}"
                    ),
                )
            )

    def iniciar_renombrado_automatico(self):
        """
        Valida la carpeta seleccionada y lanza el QThread de lectura OCR y renombrado.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.hilo_renombrador is not None and self.hilo_renombrador.isRunning():
            return

        if not self.ruta_carpeta_escaneos or not os.path.isdir(self.ruta_carpeta_escaneos):
            QMessageBox.warning(
                self,
                "Carpeta requerida",
                "Seleccione primero una carpeta local con archivos PDF escaneados.",
            )
            return

        respuesta_listado = listar_archivos_pdf_en_carpeta(self.ruta_carpeta_escaneos)
        if not respuesta_listado["success"]:
            QMessageBox.critical(self, "Error de carpeta", respuesta_listado["message"])
            return

        self.total_archivos_en_carpeta = respuesta_listado["data"]["total_archivos"]
        self.lbl_conteo_pdfs.setText(f"{self.total_archivos_en_carpeta:,} PDFs")
        if self.total_archivos_en_carpeta == 0:
            QMessageBox.information(
                self,
                "Sin archivos PDF",
                "No hay archivos PDF en la carpeta seleccionada para procesar.",
            )
            return

        modo_simulacion = self.chk_modo_simulacion.isChecked()
        self._reiniciar_metricas_y_tabla(self.total_archivos_en_carpeta)
        self._establecer_estado_controles_ejecucion(True)

        self._actualizar_insignia_estado(
            "SIMULANDO" if modo_simulacion else "PROCESANDO",
            "badge_activo",
        )
        self.lbl_estado_operacion.setText("Inicializando motor OCR y preparando lote...")

        if evitar_bloqueo_windows is not None and not self.keep_alive_activo:
            evitar_bloqueo_windows()
            self.keep_alive_activo = True

        self.hilo_renombrador = HiloRenombradorRemisiones(
            ruta_carpeta=self.ruta_carpeta_escaneos,
            modo_simulacion=modo_simulacion,
            parent=self,
        )
        self.hilo_renombrador.senal_progreso.connect(self._procesar_progreso_lote)
        self.hilo_renombrador.senal_archivo_procesado.connect(self._agregar_fila_resultado)
        self.hilo_renombrador.senal_log.connect(self._agregar_linea_bitacora)
        self.hilo_renombrador.senal_finalizado.connect(self._procesar_fin_lote)
        self.hilo_renombrador.start()

    def cancelar_proceso_en_curso(self):
        """
        Solicita la cancelación cooperativa del hilo de renombrado en ejecución.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.hilo_renombrador is not None and self.hilo_renombrador.isRunning():
            self.btn_cancelar.setEnabled(False)
            self.lbl_estado_operacion.setText(
                "Deteniendo procesamiento al concluir el archivo actual..."
            )
            self._agregar_linea_bitacora(
                registrar_log_renombrador(
                    "⚠️",
                    "UI",
                    "Cancelación solicitada por el usuario; deteniendo lote de forma segura...",
                )
            )
            self.hilo_renombrador.solicitar_cancelacion()

    def _procesar_progreso_lote(self, avance: dict):
        """
        Actualiza la barra de progreso y las tarjetas resumen en tiempo real con señales del hilo.

        Recibe:
            avance (dict): Métricas parciales emitidas por manager_renombrador_remisiones.

        Devuelve:
            None.
        """
        fase = avance.get("fase", "")
        procesados = int(avance.get("procesados", 0))
        total = int(avance.get("total", self.total_archivos_en_carpeta))
        exitosos = int(avance.get("renombrados_exito", 0))
        duplicados = int(avance.get("duplicados_ajustados", 0))
        revision_manual = int(avance.get("revision_manual", 0))
        mensaje_estado = avance.get("mensaje_estado", "")

        if mensaje_estado:
            self.lbl_estado_operacion.setText(mensaje_estado)

        if fase == "inicializando_ocr":
            self.barra_progreso.setRange(0, 0)
            self.barra_progreso.setFormat("Cargando motor OCR local...")
        else:
            if self.barra_progreso.maximum() == 0:
                self.barra_progreso.setRange(0, max(1, total))
            self.barra_progreso.setValue(procesados)
            porcentaje = int((procesados * 100) / total) if total > 0 else 0
            self.barra_progreso.setFormat(f"{procesados} / {total} archivos ({porcentaje}%)")

        self.lbl_contador_progreso.setText(f"{procesados:,} / {total:,} archivos")
        self.lbl_kpi_procesados.setText(f"{procesados:,}")
        self.lbl_kpi_procesados_detalle.setText(f"De {total:,} archivos en carpeta")
        self.lbl_kpi_exitosos.setText(f"{exitosos:,}")
        self.lbl_kpi_duplicados.setText(f"{duplicados:,}")
        self.lbl_kpi_revision.setText(f"{revision_manual:,}")

        self._refrescar_estilo_widget(
            self.lbl_kpi_duplicados,
            "kpi_value_warning" if duplicados > 0 else "kpi_value",
        )
        self._refrescar_estilo_widget(
            self.lbl_kpi_revision,
            "kpi_value_alert" if revision_manual > 0 else "kpi_value",
        )

    def _agregar_fila_resultado(self, registro: dict):
        """
        Inserta una fila en la tabla de resultados aplicando código visual por estatus:
        verde para éxito, amarillo/naranja para duplicado y rojo oscuro (#8B1E24) para no detectado.

        Recibe:
            registro (dict): Información del PDF procesado (nombre_original, remision_detectada,
                             nuevo_nombre, estatus, categoria, ruta_actual, detalle).

        Devuelve:
            None.
        """
        indice_fila = self.tabla_resultados.rowCount()
        self.tabla_resultados.insertRow(indice_fila)
        self.tabla_resultados.setRowHeight(indice_fila, 30)

        nombre_original = str(registro.get("nombre_original", ""))
        remision_detectada = str(registro.get("remision_detectada", "—"))
        nuevo_nombre = str(registro.get("nuevo_nombre", nombre_original))
        estatus = str(registro.get("estatus", ""))
        categoria = str(registro.get("categoria", "revision_manual"))
        ruta_actual = str(registro.get("ruta_actual", ""))
        detalle = str(registro.get("detalle", ""))

        item_original = QTableWidgetItem(nombre_original)
        item_original.setData(Qt.UserRole, ruta_actual)
        item_original.setData(Qt.UserRole + 1, categoria)
        item_original.setToolTip(ruta_actual)

        item_remision = QTableWidgetItem(remision_detectada)
        item_remision.setTextAlignment(Qt.AlignCenter)
        fuente_negrita = QFont("Segoe UI", 9, QFont.Bold)
        item_remision.setFont(fuente_negrita)

        item_nuevo = QTableWidgetItem(nuevo_nombre)
        item_nuevo.setToolTip(detalle or nuevo_nombre)

        item_estatus = QTableWidgetItem(estatus)
        item_estatus.setTextAlignment(Qt.AlignCenter)
        item_estatus.setFont(fuente_negrita)
        item_estatus.setToolTip(detalle)

        if categoria == "exitoso":
            color_texto = QColor(COLOR_EXITO_TEXTO)
            color_fondo = QColor(COLOR_EXITO_FONDO)
            item_remision.setForeground(QBrush(QColor(COLOR_PRIMARIO_TEAL)))
        elif categoria == "duplicado":
            color_texto = QColor(COLOR_DUPLICADO_TEXTO)
            color_fondo = QColor(COLOR_DUPLICADO_FONDO)
            item_remision.setForeground(QBrush(QColor(COLOR_DUPLICADO_TEXTO)))
        else:
            color_texto = QColor(COLOR_ALERTA_ROJO)
            color_fondo = QColor(COLOR_NO_DETECTADO_FONDO)
            item_remision.setForeground(QBrush(QColor(COLOR_GRIS_MEDIO)))

        item_estatus.setForeground(QBrush(color_texto))
        item_estatus.setBackground(QBrush(color_fondo))

        self.tabla_resultados.setItem(indice_fila, 0, item_original)
        self.tabla_resultados.setItem(indice_fila, 1, item_remision)
        self.tabla_resultados.setItem(indice_fila, 2, item_nuevo)
        self.tabla_resultados.setItem(indice_fila, 3, item_estatus)

        mostrar_fila = (
            self.filtro_categoria_activo == "todos"
            or self.filtro_categoria_activo == categoria
        )
        self.tabla_resultados.setRowHidden(indice_fila, not mostrar_fila)
        if mostrar_fila:
            self.tabla_resultados.scrollToBottom()

    def aplicar_filtro_tabla(self, categoria_filtro: str):
        """
        Filtra las filas visibles de la tabla por categoría (todos, exitoso, duplicado, revision_manual).

        Recibe:
            categoria_filtro (str): Clave de la categoría seleccionada.

        Devuelve:
            None.
        """
        self.filtro_categoria_activo = categoria_filtro
        for clave, boton in self.botones_filtro.items():
            boton.setChecked(clave == categoria_filtro)

        for indice_fila in range(self.tabla_resultados.rowCount()):
            item_origen = self.tabla_resultados.item(indice_fila, 0)
            categoria_fila = item_origen.data(Qt.UserRole + 1) if item_origen is not None else ""
            debe_mostrarse = (categoria_filtro == "todos") or (categoria_fila == categoria_filtro)
            self.tabla_resultados.setRowHidden(indice_fila, not debe_mostrarse)

    def _procesar_fin_lote(self, respuesta: dict):
        """
        Procesa el diccionario BAPIRET2 emitido al terminar el lote y actualiza el resumen final.

        Recibe:
            respuesta (dict): Contrato BAPIRET2 {'type', 'success', 'message', 'data'}.

        Devuelve:
            None.
        """
        if self.keep_alive_activo and restaurar_energia_windows is not None:
            restaurar_energia_windows()
            self.keep_alive_activo = False

        tipo_respuesta = respuesta.get("type", "E")
        exito = bool(respuesta.get("success", False))
        mensaje = respuesta.get("message", "")
        datos = respuesta.get("data") or {}

        total_archivos = int(datos.get("total_archivos", self.total_archivos_en_carpeta))
        total_procesados = int(datos.get("total_procesados", 0))
        total_exitosos = int(datos.get("total_renombrados_exito", 0))
        total_duplicados = int(datos.get("total_duplicados_ajustados", 0))
        total_revision = int(datos.get("total_revision_manual", 0))
        duracion = float(datos.get("duracion_segundos", 0.0))

        self.barra_progreso.setRange(0, max(1, total_archivos))
        self.barra_progreso.setValue(total_procesados)

        if exito:
            porcentaje_final = int((total_procesados * 100) / total_archivos) if total_archivos else 100
            self.barra_progreso.setFormat(
                f"{total_procesados} / {total_archivos} archivos ({porcentaje_final}%)"
            )
            self.lbl_estado_operacion.setText(mensaje)
            self.lbl_contador_progreso.setText(
                f"{total_procesados:,} / {total_archivos:,} archivos ({duracion:.2f}s)"
            )
            self.lbl_kpi_procesados.setText(f"{total_procesados:,}")
            self.lbl_kpi_procesados_detalle.setText(f"Tiempo total: {duracion:.2f}s")
            self.lbl_kpi_exitosos.setText(f"{total_exitosos:,}")
            self.lbl_kpi_duplicados.setText(f"{total_duplicados:,}")
            self.lbl_kpi_revision.setText(f"{total_revision:,}")

            self._refrescar_estilo_widget(
                self.lbl_kpi_duplicados,
                "kpi_value_warning" if total_duplicados > 0 else "kpi_value",
            )
            self._refrescar_estilo_widget(
                self.lbl_kpi_revision,
                "kpi_value_alert" if total_revision > 0 else "kpi_value",
            )

            if datos.get("modo_simulacion"):
                self._actualizar_insignia_estado("SIMULACIÓN OK", "badge_completado")
            elif tipo_respuesta == "W":
                self._actualizar_insignia_estado("CON REVISION", "badge_listo")
            else:
                self._actualizar_insignia_estado("COMPLETADO", "badge_completado")
        elif datos.get("cancelado"):
            self.barra_progreso.setFormat(
                f"Cancelado ({total_procesados} / {total_archivos})"
            )
            self.lbl_estado_operacion.setText(mensaje)
            self._actualizar_insignia_estado("CANCELADO", "badge_listo")
        else:
            self.barra_progreso.setValue(0)
            self.barra_progreso.setFormat("Error")
            self.lbl_estado_operacion.setText(mensaje)
            self._actualizar_insignia_estado("ERROR", "badge_error")
            QMessageBox.critical(
                self,
                "Error en Renombrador de Remisiones",
                mensaje,
            )

        self._establecer_estado_controles_ejecucion(False)

    def _abrir_pdf_de_fila(self, indice_fila: int, _indice_columna: int):
        """
        Abre el archivo PDF correspondiente a la fila seleccionada en el visor de Windows.

        Recibe:
            indice_fila (int): Fila de la tabla donde se hizo doble clic.
            _indice_columna (int): Columna del clic (sin uso).

        Devuelve:
            None.
        """
        item_origen = self.tabla_resultados.item(indice_fila, 0)
        if item_origen is None:
            return
        ruta_pdf = item_origen.data(Qt.UserRole)
        if not ruta_pdf:
            return

        respuesta_apertura = abrir_archivo_o_carpeta_sistema(ruta_pdf)
        if not respuesta_apertura["success"]:
            QMessageBox.warning(
                self,
                "No se pudo abrir el PDF",
                respuesta_apertura["message"],
            )

    def abrir_carpeta_seleccionada(self):
        """
        Abre en el Explorador de Windows la carpeta local de escaneos seleccionada.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if not self.ruta_carpeta_escaneos:
            return
        respuesta_apertura = abrir_archivo_o_carpeta_sistema(self.ruta_carpeta_escaneos)
        if not respuesta_apertura["success"]:
            QMessageBox.warning(
                self,
                "Error al abrir carpeta",
                respuesta_apertura["message"],
            )

    def _agregar_linea_bitacora(self, linea_texto: str):
        """
        Agrega una línea cronológica al visor de bitácora.

        Recibe:
            linea_texto (str): Línea formateada con emoji y marca de hora.

        Devuelve:
            None.
        """
        self.consola_bitacora.appendPlainText(linea_texto)

    def limpiar_bitacora(self):
        """
        Limpia las entradas visibles en la bitácora.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        self.consola_bitacora.clear()

    def closeEvent(self, evento):
        """
        Detiene el hilo activo de forma cooperativa y restaura energía de Windows al cerrar.

        Recibe:
            evento (QCloseEvent): Evento de cierre emitido por Qt.

        Devuelve:
            None.
        """
        if self.hilo_renombrador is not None and self.hilo_renombrador.isRunning():
            self.hilo_renombrador.solicitar_cancelacion()
            self.hilo_renombrador.wait(4000)
        if self.keep_alive_activo and restaurar_energia_windows is not None:
            restaurar_energia_windows()
            self.keep_alive_activo = False
        evento.accept()


def iniciar_aplicacion_renombrador():
    """
    Punto de entrada principal de la aplicación PyQt5 ZQL SafeFlow — Renombrador de Remisiones PDF.

    Recibe:
        Ninguno.

    Devuelve:
        None.
    """
    aplicacion = QApplication(sys.argv)
    if configurar_icono_app is not None:
        try:
            configurar_icono_app(aplicacion)
        except Exception:
            pass

    ventana_principal = VentanaRenombradorRemisiones()
    ventana_principal.show()
    sys.exit(aplicacion.exec_())


if __name__ == "__main__":
    iniciar_aplicacion_renombrador()
