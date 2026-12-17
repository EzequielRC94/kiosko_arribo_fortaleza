# gui_auditoria_remisiones.py
"""
Interfaz gráfica PyQt5 de ZQL SafeFlow para la auditoría incremental de remisiones PDF
alojadas en OneDrive / Google Drive Stream sin descarga de archivos, con buscador rápido
(máximo 10 coincidencias) y vista de bitácora desplegable a pantalla completa.
"""
import os
import sys
import threading
from typing import Optional

from PyQt5.QtCore import QPointF, QSize, Qt, QThread, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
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
    QLineEdit,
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

from manager_auditoria_remisiones import (
    ESTATUS_ACTUALIZADO,
    ESTATUS_NUEVO,
    LIMITE_RESULTADOS_BUSQUEDA,
    NOMBRE_ARCHIVO_INVENTARIO,
    abrir_archivo_pdf_sistema,
    buscar_remisiones_en_inventario,
    cargar_indice_busqueda_remisiones,
    ejecutar_auditoria_remisiones,
    obtener_ruta_carpeta_descargas,
    registrar_log_auditoria,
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

MAX_LINEAS_BITACORA = 500
INDICE_VISTA_PRINCIPAL = 0
INDICE_VISTA_BITACORA = 1


def construir_icono_abrir_externo(color_hex: str = COLOR_PRIMARIO_TEAL) -> QIcon:
    """
    Dibuja un ícono vectorial minimalista de un cuadro con una flecha en la esquina
    superior derecha para abrir archivos PDF en el visor predeterminado.

    Recibe:
        color_hex (str): Color hexadecimal del trazo (Teal Institucional por defecto).

    Devuelve:
        QIcon: Ícono nítido listo para asignarse a botones de acción.
    """
    lienzo = QPixmap(32, 32)
    lienzo.fill(Qt.transparent)

    pintor = QPainter(lienzo)
    pintor.setRenderHint(QPainter.Antialiasing, True)

    pluma = QPen(QColor(color_hex))
    pluma.setWidthF(2.5)
    pluma.setCapStyle(Qt.RoundCap)
    pluma.setJoinStyle(Qt.RoundJoin)
    pintor.setPen(pluma)

    # Cuadro abierto en la esquina superior derecha
    trazo_cuadro = QPainterPath()
    trazo_cuadro.moveTo(16.0, 6.5)
    trazo_cuadro.lineTo(7.5, 6.5)
    trazo_cuadro.quadTo(6.0, 6.5, 6.0, 8.0)
    trazo_cuadro.lineTo(6.0, 24.5)
    trazo_cuadro.quadTo(6.0, 26.0, 7.5, 26.0)
    trazo_cuadro.lineTo(24.0, 26.0)
    trazo_cuadro.quadTo(25.5, 26.0, 25.5, 24.5)
    trazo_cuadro.lineTo(25.5, 16.0)
    pintor.drawPath(trazo_cuadro)

    # Flecha saliendo hacia la esquina superior derecha
    pintor.drawLine(QPointF(15.0, 17.0), QPointF(25.5, 6.5))
    pintor.drawLine(QPointF(19.5, 6.5), QPointF(25.5, 6.5))
    pintor.drawLine(QPointF(25.5, 6.5), QPointF(25.5, 12.5))

    pintor.end()
    return QIcon(lienzo)


class HiloAuditoriaRemisiones(QThread):
    """
    Hilo en segundo plano (QThread) que ejecuta el escaneo con os.scandir() y la escritura
    del Excel maestro sin bloquear la interfaz gráfica durante volúmenes de +160,000 PDFs.
    """

    senal_progreso = pyqtSignal(dict)
    senal_log = pyqtSignal(str)
    senal_finalizado = pyqtSignal(dict)

    def __init__(
        self,
        ruta_raiz: str,
        eliminar_carpetas_vacias: bool = False,
        ruta_carpeta_destino: Optional[str] = None,
        parent=None,
    ):
        """
        Inicializa los parámetros de ejecución del hilo de auditoría.

        Recibe:
            ruta_raiz (str): Ruta absoluta de la carpeta raíz seleccionada.
            eliminar_carpetas_vacias (bool): True si el usuario habilitó borrar carpetas vacías.
            ruta_carpeta_destino (str | None): Carpeta destino para el Excel (por defecto Descargas).
            parent (QObject | None): Objeto padre de Qt.
        """
        super().__init__(parent)
        self.ruta_raiz = ruta_raiz
        self.eliminar_carpetas_vacias = bool(eliminar_carpetas_vacias)
        self.ruta_carpeta_destino = ruta_carpeta_destino
        self.evento_cancelar = threading.Event()

    def solicitar_cancelacion(self):
        """
        Activa la bandera cooperativa para detener el escaneo o guardado de forma segura.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        self.evento_cancelar.set()

    def run(self):
        """
        Ejecuta la auditoría completa dentro del hilo secundario y emite el resultado BAPIRET2.

        Recibe:
            Ninguno.

        Devuelve:
            None (emite senal_finalizado con el diccionario BAPIRET2).
        """
        try:
            respuesta = ejecutar_auditoria_remisiones(
                ruta_raiz=self.ruta_raiz,
                eliminar_carpetas_vacias=self.eliminar_carpetas_vacias,
                ruta_carpeta_destino=self.ruta_carpeta_destino,
                callback_progreso=self.senal_progreso.emit,
                callback_log=self.senal_log.emit,
                evento_cancelar=self.evento_cancelar,
            )
            self.senal_finalizado.emit(respuesta)
        except Exception as exc:
            respuesta_error = {
                "type": "E",
                "success": False,
                "message": f"Error inesperado en el hilo de auditoría: {exc}",
                "data": None,
            }
            self.senal_finalizado.emit(respuesta_error)


class HiloBusquedaRemisiones(QThread):
    """
    Hilo en segundo plano para precargar el índice Excel (+160,000 filas) o filtrar
    remisiones sin congelar la interfaz gráfica.
    """

    senal_log = pyqtSignal(str)
    senal_finalizado = pyqtSignal(str, dict)

    def __init__(
        self,
        modo: str,
        ruta_archivo_excel: str,
        termino_busqueda: str = "",
        limite_resultados: int = LIMITE_RESULTADOS_BUSQUEDA,
        parent=None,
    ):
        """
        Configura la operación del hilo de búsqueda ('precargar' o 'buscar').

        Recibe:
            modo (str): 'precargar' para indexar el Excel o 'buscar' para consultar coincidencias.
            ruta_archivo_excel (str): Ruta al archivo inventario_remisiones_escaneadas.xlsx.
            termino_busqueda (str): Número o texto de remisión cuando modo='buscar'.
            limite_resultados (int): Límite máximo de coincidencias devueltas (10 por defecto).
            parent (QObject | None): Objeto padre de Qt.
        """
        super().__init__(parent)
        self.modo = modo
        self.ruta_archivo_excel = ruta_archivo_excel
        self.termino_busqueda = termino_busqueda
        self.limite_resultados = limite_resultados
        self.evento_cancelar = threading.Event()

    def solicitar_cancelacion(self):
        """
        Activa la bandera cooperativa para detener la precarga del índice de forma segura.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        self.evento_cancelar.set()

    def run(self):
        """
        Ejecuta la precarga o búsqueda del inventario y emite el diccionario BAPIRET2 resultante.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        try:
            if self.modo == "precargar":
                respuesta = cargar_indice_busqueda_remisiones(
                    ruta_archivo_excel=self.ruta_archivo_excel,
                    forzar_recarga=False,
                    callback_log=self.senal_log.emit,
                    evento_cancelar=self.evento_cancelar,
                )
            else:
                respuesta = buscar_remisiones_en_inventario(
                    termino_busqueda=self.termino_busqueda,
                    ruta_archivo_excel=self.ruta_archivo_excel,
                    limite_resultados=self.limite_resultados,
                    callback_log=self.senal_log.emit,
                )
            self.senal_finalizado.emit(self.modo, respuesta)
        except Exception as exc:
            respuesta_error = {
                "type": "E",
                "success": False,
                "message": f"Error inesperado en el buscador de remisiones: {exc}",
                "data": None,
            }
            self.senal_finalizado.emit(self.modo, respuesta_error)


class VentanaAuditoriaRemisiones(QMainWindow):
    """
    Ventana principal de ZQL SafeFlow — Auditoría Incremental y Buscador de Remisiones PDF.
    Solo gestiona presentación, eventos de usuario y visualización de estados en tiempo real.
    """

    def __init__(self):
        """
        Inicializa la ventana principal, estado inicial, vistas apiladas y hoja de estilos.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        super().__init__()
        self.hilo_auditoria: Optional[HiloAuditoriaRemisiones] = None
        self.hilo_busqueda: Optional[HiloBusquedaRemisiones] = None
        self.ultima_ruta_raiz: str = ""
        self.ruta_carpeta_destino: str = obtener_ruta_carpeta_descargas()
        self.ultima_ruta_excel: str = os.path.join(
            self.ruta_carpeta_destino,
            NOMBRE_ARCHIVO_INVENTARIO,
        )
        self.modo_eliminacion_en_curso: bool = False
        self.keep_alive_activo: bool = False
        self.busqueda_en_curso: bool = False
        self.icono_abrir_pdf: QIcon = construir_icono_abrir_externo(COLOR_PRIMARIO_TEAL)

        self.setWindowTitle("ZQL SafeFlow — Auditoría de Remisiones PDF")
        self.setMinimumSize(980, 740)
        self.resize(1060, 800)

        self._construir_interfaz()
        self._aplicar_estilos()
        self._configurar_icono_ventana()

        self._agregar_linea_bitacora(
            registrar_log_auditoria(
                "ℹ️",
                "UI",
                "Auditoría de Remisiones lista. Seleccione una carpeta raíz para iniciar.",
            )
        )

        # Si ya existe un inventario previo en Descargas, precargar índice en segundo plano
        self._sincronizar_disponibilidad_buscador(precargar_en_segundo_plano=True)

    def _obtener_ruta_recurso(self, ruta_relativa: str) -> str:
        """
        Resuelve rutas de recursos gráficos compatibles con ejecución directa y PyInstaller.

        Recibe:
            ruta_relativa (str): Ruta relativa desde la raíz del proyecto (ej. 'images/logo_short.png').

        Devuelve:
            str: Ruta absoluta hacia el recurso.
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

    def _construir_interfaz(self):
        """
        Construye el encabezado y el QStackedWidget que alterna entre la vista principal
        (auditoría + buscador) y la vista de bitácora a pantalla completa.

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

        # 1. Encabezado institucional con botón de menú para mostrar/ocultar bitácora
        layout_principal.addWidget(self._crear_encabezado())

        # 2. Contenedor con QStackedWidget: Página 0 = Auditoría y Buscador | Página 1 = Bitácora completa
        contenedor_cuerpo = QWidget()
        layout_cuerpo = QVBoxLayout(contenedor_cuerpo)
        layout_cuerpo.setContentsMargins(20, 14, 20, 16)
        layout_cuerpo.setSpacing(0)

        self.stack_vistas = QStackedWidget()

        # Página 0: Vista principal de auditoría + buscador
        self.vista_principal = QWidget()
        layout_vista_principal = QVBoxLayout(self.vista_principal)
        layout_vista_principal.setContentsMargins(0, 0, 0, 0)
        layout_vista_principal.setSpacing(12)

        layout_vista_principal.addWidget(self._crear_panel_acciones())
        layout_vista_principal.addWidget(self._crear_panel_progreso_y_resultados())
        layout_vista_principal.addWidget(self._crear_panel_buscador(), stretch=1)

        # Página 1: Vista dedicada de bitácora (oculta por defecto; al activarse llena toda la ventana)
        self.marco_bitacora = self._crear_panel_bitacora()

        self.stack_vistas.addWidget(self.vista_principal)
        self.stack_vistas.addWidget(self.marco_bitacora)
        self.stack_vistas.setCurrentIndex(INDICE_VISTA_PRINCIPAL)

        layout_cuerpo.addWidget(self.stack_vistas, stretch=1)
        layout_principal.addWidget(contenedor_cuerpo, stretch=1)

    def _crear_encabezado(self) -> QFrame:
        """
        Crea la barra superior en Teal Institucional con logotipo, título, botón de bitácora e insignia.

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

        lbl_titulo = QLabel("ZQL SafeFlow — Auditoría de Remisiones PDF")
        lbl_titulo.setObjectName("header_title")
        bloque_titulo.addWidget(lbl_titulo)

        lbl_subtitulo = QLabel(
            "Escaneo incremental de metadatos sin descarga en la nube y buscador rápido de remisiones"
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

    def _crear_panel_acciones(self) -> QFrame:
        """
        Crea la tarjeta superior con el botón principal, botón de cancelación y selector de limpieza.

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Contenedor de controles de ejecución.
        """
        marco_acciones = QFrame()
        marco_acciones.setObjectName("card_panel")

        layout_acciones = QVBoxLayout(marco_acciones)
        layout_acciones.setContentsMargins(16, 12, 16, 12)
        layout_acciones.setSpacing(10)

        # Fila 1: Botones principales
        fila_botones = QHBoxLayout()
        fila_botones.setSpacing(10)

        self.btn_iniciar_revision = QPushButton("Iniciar Revisión de Archivos")
        self.btn_iniciar_revision.setObjectName("btn_primary")
        self.btn_iniciar_revision.setCursor(Qt.PointingHandCursor)
        self.btn_iniciar_revision.setMinimumHeight(38)
        self.btn_iniciar_revision.clicked.connect(self.iniciar_revision_archivos)
        fila_botones.addWidget(self.btn_iniciar_revision)

        self.btn_cancelar = QPushButton("Cancelar")
        self.btn_cancelar.setObjectName("btn_danger")
        self.btn_cancelar.setCursor(Qt.PointingHandCursor)
        self.btn_cancelar.setMinimumHeight(38)
        self.btn_cancelar.setEnabled(False)
        self.btn_cancelar.clicked.connect(self.cancelar_revision_en_curso)
        fila_botones.addWidget(self.btn_cancelar)

        fila_botones.addStretch(1)

        self.btn_abrir_excel = QPushButton("Abrir Excel")
        self.btn_abrir_excel.setObjectName("btn_secondary")
        self.btn_abrir_excel.setCursor(Qt.PointingHandCursor)
        self.btn_abrir_excel.setMinimumHeight(34)
        self.btn_abrir_excel.setEnabled(os.path.exists(self.ultima_ruta_excel))
        self.btn_abrir_excel.clicked.connect(self.abrir_excel_generado)
        fila_botones.addWidget(self.btn_abrir_excel)

        self.btn_abrir_carpeta = QPushButton("Abrir Descargas")
        self.btn_abrir_carpeta.setObjectName("btn_secondary")
        self.btn_abrir_carpeta.setCursor(Qt.PointingHandCursor)
        self.btn_abrir_carpeta.setMinimumHeight(34)
        self.btn_abrir_carpeta.setEnabled(os.path.isdir(self.ruta_carpeta_destino))
        self.btn_abrir_carpeta.clicked.connect(self.abrir_carpeta_destino)
        fila_botones.addWidget(self.btn_abrir_carpeta)

        layout_acciones.addLayout(fila_botones)

        # Separador visual
        divisor = QFrame()
        divisor.setFrameShape(QFrame.HLine)
        divisor.setObjectName("divider_line")
        layout_acciones.addWidget(divisor)

        # Fila 2: Checkbox de limpieza de carpetas vacías (siempre False por defecto)
        fila_limpieza = QHBoxLayout()
        fila_limpieza.setSpacing(12)

        self.chk_eliminar_carpetas_vacias = QCheckBox(
            "Eliminar carpetas vacías encontradas durante el recorrido"
        )
        self.chk_eliminar_carpetas_vacias.setObjectName("chk_limpieza")
        self.chk_eliminar_carpetas_vacias.setChecked(False)
        self.chk_eliminar_carpetas_vacias.setCursor(Qt.PointingHandCursor)
        self.chk_eliminar_carpetas_vacias.toggled.connect(self._actualizar_aviso_limpieza)
        fila_limpieza.addWidget(self.chk_eliminar_carpetas_vacias)

        fila_limpieza.addStretch(1)

        self.lbl_aviso_limpieza = QLabel(
            "Modo seguro: solo reporta carpetas vacías sin eliminar."
        )
        self.lbl_aviso_limpieza.setObjectName("lbl_info_neutro")
        fila_limpieza.addWidget(self.lbl_aviso_limpieza)

        layout_acciones.addLayout(fila_limpieza)
        return marco_acciones

    def _crear_tarjeta_kpi(
        self,
        titulo: str,
        valor_inicial: str = "0",
        detalle_inicial: str = "",
        destacado: bool = False,
    ) -> tuple:
        """
        Crea una tarjeta métrica minimalista para mostrar contadores en tiempo real.

        Recibe:
            titulo (str): Etiqueta superior del indicador.
            valor_inicial (str): Valor numérico inicial mostrado.
            detalle_inicial (str): Texto auxiliar opcional debajo del valor.
            destacado (bool): Si es True, resalta el valor con Teal Institucional.

        Devuelve:
            tuple: (QFrame contenedor, QLabel de valor, QLabel de detalle).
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
        lbl_valor.setObjectName("kpi_value_primary" if destacado else "kpi_value")
        layout_tarjeta.addWidget(lbl_valor)

        lbl_detalle = QLabel(detalle_inicial)
        lbl_detalle.setObjectName("kpi_detail")
        layout_tarjeta.addWidget(lbl_detalle)

        return tarjeta, lbl_valor, lbl_detalle

    def _crear_panel_progreso_y_resultados(self) -> QFrame:
        """
        Crea el panel de barra de progreso, rutas y contadores en tiempo real.

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Contenedor de progreso y métricas de auditoría.
        """
        marco_resultados = QFrame()
        marco_resultados.setObjectName("card_panel")

        layout_resultados = QVBoxLayout(marco_resultados)
        layout_resultados.setContentsMargins(16, 12, 16, 12)
        layout_resultados.setSpacing(10)

        # Ruta raíz seleccionada
        fila_ruta_raiz = QHBoxLayout()
        fila_ruta_raiz.setSpacing(8)

        lbl_etiqueta_raiz = QLabel("Carpeta raíz:")
        lbl_etiqueta_raiz.setObjectName("field_label")
        lbl_etiqueta_raiz.setFixedWidth(108)
        fila_ruta_raiz.addWidget(lbl_etiqueta_raiz)

        self.lbl_ruta_raiz = QLabel("Sin carpeta seleccionada")
        self.lbl_ruta_raiz.setObjectName("path_value")
        self.lbl_ruta_raiz.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_ruta_raiz.setWordWrap(False)
        fila_ruta_raiz.addWidget(self.lbl_ruta_raiz, stretch=1)

        layout_resultados.addLayout(fila_ruta_raiz)

        # Barra de progreso + estado actual
        bloque_progreso = QVBoxLayout()
        bloque_progreso.setSpacing(4)

        fila_estado_progreso = QHBoxLayout()
        self.lbl_estado_operacion = QLabel("En espera de iniciar revisión.")
        self.lbl_estado_operacion.setObjectName("status_operation")
        fila_estado_progreso.addWidget(self.lbl_estado_operacion, stretch=1)

        self.lbl_carpeta_actual = QLabel("")
        self.lbl_carpeta_actual.setObjectName("lbl_info_neutro")
        self.lbl_carpeta_actual.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        fila_estado_progreso.addWidget(self.lbl_carpeta_actual, stretch=1)

        bloque_progreso.addLayout(fila_estado_progreso)

        self.barra_progreso = QProgressBar()
        self.barra_progreso.setRange(0, 100)
        self.barra_progreso.setValue(0)
        self.barra_progreso.setTextVisible(True)
        self.barra_progreso.setFixedHeight(20)
        bloque_progreso.addWidget(self.barra_progreso)

        layout_resultados.addLayout(bloque_progreso)

        # Cuadrícula de KPIs en tiempo real
        grid_kpis = QGridLayout()
        grid_kpis.setSpacing(10)

        tarjeta_total, self.lbl_kpi_total_pdfs, self.lbl_kpi_total_detalle = self._crear_tarjeta_kpi(
            "Total PDFs Encontrados",
            "0",
            "Metadatos locales leídos",
            destacado=True,
        )
        tarjeta_nuevos, self.lbl_kpi_nuevos, self.lbl_kpi_nuevos_detalle = self._crear_tarjeta_kpi(
            "PDFs Nuevos / Actualizados",
            "0",
            "Nuevos: 0  |  Actualizados: 0",
        )
        tarjeta_sin_cambios, self.lbl_kpi_sin_cambios, self.lbl_kpi_sin_cambios_detalle = self._crear_tarjeta_kpi(
            "Sin Cambios (Deduplicados)",
            "0",
            "Conservados sin duplicar",
        )
        tarjeta_vacias, self.lbl_kpi_carpetas_vacias, self.lbl_kpi_vacias_detalle = self._crear_tarjeta_kpi(
            "Carpetas Vacías",
            "0",
            "Eliminadas: 0",
        )

        grid_kpis.addWidget(tarjeta_total, 0, 0)
        grid_kpis.addWidget(tarjeta_nuevos, 0, 1)
        grid_kpis.addWidget(tarjeta_sin_cambios, 0, 2)
        grid_kpis.addWidget(tarjeta_vacias, 0, 3)

        layout_resultados.addLayout(grid_kpis)

        # Ruta del Excel generado / actualizado (Descargas por defecto)
        fila_excel = QHBoxLayout()
        fila_excel.setSpacing(8)

        lbl_etiqueta_excel = QLabel("Archivo Excel:")
        lbl_etiqueta_excel.setObjectName("field_label")
        lbl_etiqueta_excel.setFixedWidth(108)
        fila_excel.addWidget(lbl_etiqueta_excel)

        self.lbl_ruta_excel = QLabel(self.ultima_ruta_excel)
        self.lbl_ruta_excel.setObjectName("path_value_accent")
        self.lbl_ruta_excel.setToolTip(self.ultima_ruta_excel)
        self.lbl_ruta_excel.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fila_excel.addWidget(self.lbl_ruta_excel, stretch=1)

        self.btn_cambiar_destino = QPushButton("Cambiar Destino")
        self.btn_cambiar_destino.setObjectName("btn_ghost")
        self.btn_cambiar_destino.setCursor(Qt.PointingHandCursor)
        self.btn_cambiar_destino.clicked.connect(self.seleccionar_carpeta_destino_excel)
        fila_excel.addWidget(self.btn_cambiar_destino)

        layout_resultados.addLayout(fila_excel)
        return marco_resultados

    def _crear_panel_buscador(self) -> QFrame:
        """
        Crea el módulo de búsqueda rápida de remisiones acotado a un máximo de 10 resultados,
        con botón vectorial de cuadro + flecha superior derecha para abrir cada PDF.

        Recibe:
            Ninguno.

        Devuelve:
            QFrame: Contenedor del buscador y tabla de resultados.
        """
        marco_buscador = QFrame()
        marco_buscador.setObjectName("card_panel")

        layout_buscador = QVBoxLayout(marco_buscador)
        layout_buscador.setContentsMargins(16, 12, 16, 12)
        layout_buscador.setSpacing(10)

        # Encabezado del buscador
        fila_encabezado = QHBoxLayout()
        fila_encabezado.setSpacing(10)

        lbl_titulo_buscador = QLabel(
            f"Buscador de Remisiones (máx. {LIMITE_RESULTADOS_BUSQUEDA} coincidencias)"
        )
        lbl_titulo_buscador.setObjectName("section_title")
        fila_encabezado.addWidget(lbl_titulo_buscador)

        fila_encabezado.addStretch(1)

        self.lbl_estado_busqueda = QLabel(
            "Ejecute primero una revisión para habilitar la búsqueda."
        )
        self.lbl_estado_busqueda.setObjectName("lbl_info_neutro")
        fila_encabezado.addWidget(self.lbl_estado_busqueda)

        layout_buscador.addLayout(fila_encabezado)

        # Barra de captura y botón Buscar
        fila_captura = QHBoxLayout()
        fila_captura.setSpacing(8)

        self.txt_buscar_remision = QLineEdit()
        self.txt_buscar_remision.setObjectName("search_input")
        self.txt_buscar_remision.setPlaceholderText(
            "Ingrese número de remisión (ej. 753112345) y presione Enter o Buscar..."
        )
        self.txt_buscar_remision.setClearButtonEnabled(True)
        self.txt_buscar_remision.setMinimumHeight(34)
        self.txt_buscar_remision.returnPressed.connect(self.ejecutar_busqueda_remision)
        fila_captura.addWidget(self.txt_buscar_remision, stretch=1)

        self.btn_buscar_remision = QPushButton("Buscar")
        self.btn_buscar_remision.setObjectName("btn_primary")
        self.btn_buscar_remision.setCursor(Qt.PointingHandCursor)
        self.btn_buscar_remision.setMinimumHeight(34)
        self.btn_buscar_remision.setFixedWidth(110)
        self.btn_buscar_remision.clicked.connect(self.ejecutar_busqueda_remision)
        fila_captura.addWidget(self.btn_buscar_remision)

        self.btn_limpiar_busqueda = QPushButton("Limpiar")
        self.btn_limpiar_busqueda.setObjectName("btn_ghost")
        self.btn_limpiar_busqueda.setCursor(Qt.PointingHandCursor)
        self.btn_limpiar_busqueda.setMinimumHeight(34)
        self.btn_limpiar_busqueda.clicked.connect(self.limpiar_resultados_busqueda)
        fila_captura.addWidget(self.btn_limpiar_busqueda)

        layout_buscador.addLayout(fila_captura)

        # Tabla de coincidencias (hasta 10 filas)
        self.tabla_resultados_busqueda = QTableWidget(0, 5)
        self.tabla_resultados_busqueda.setHorizontalHeaderLabels(
            ["Remisión", "Fecha Modificación", "Ubicación del Archivo", "Estatus", "Abrir"]
        )
        self.tabla_resultados_busqueda.verticalHeader().setVisible(False)
        self.tabla_resultados_busqueda.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabla_resultados_busqueda.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabla_resultados_busqueda.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tabla_resultados_busqueda.setAlternatingRowColors(False)
        self.tabla_resultados_busqueda.setFocusPolicy(Qt.NoFocus)

        encabezado_tabla = self.tabla_resultados_busqueda.horizontalHeader()
        encabezado_tabla.setSectionResizeMode(0, QHeaderView.Interactive)
        encabezado_tabla.setSectionResizeMode(1, QHeaderView.Fixed)
        encabezado_tabla.setSectionResizeMode(2, QHeaderView.Stretch)
        encabezado_tabla.setSectionResizeMode(3, QHeaderView.Fixed)
        encabezado_tabla.setSectionResizeMode(4, QHeaderView.Fixed)

        self.tabla_resultados_busqueda.setColumnWidth(0, 195)
        self.tabla_resultados_busqueda.setColumnWidth(1, 150)
        self.tabla_resultados_busqueda.setColumnWidth(3, 105)
        self.tabla_resultados_busqueda.setColumnWidth(4, 62)

        layout_buscador.addWidget(self.tabla_resultados_busqueda, stretch=1)
        return marco_buscador

    def _crear_panel_bitacora(self) -> QFrame:
        """
        Crea la vista de bitácora a pantalla completa (oculta por defecto),
        preservando el identificador 'card_panel' y controles para limpiar o volver.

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

        lbl_titulo_bitacora = QLabel("Bitácora de Auditoría en Tiempo Real")
        lbl_titulo_bitacora.setObjectName("section_title")
        fila_titulo.addWidget(lbl_titulo_bitacora)

        fila_titulo.addStretch(1)

        btn_limpiar_bitacora = QPushButton("Limpiar Bitácora")
        btn_limpiar_bitacora.setObjectName("btn_ghost")
        btn_limpiar_bitacora.setCursor(Qt.PointingHandCursor)
        btn_limpiar_bitacora.clicked.connect(self.limpiar_bitacora)
        fila_titulo.addWidget(btn_limpiar_bitacora)

        btn_ocultar_bitacora = QPushButton("← Volver a Auditoría")
        btn_ocultar_bitacora.setObjectName("btn_secondary")
        btn_ocultar_bitacora.setCursor(Qt.PointingHandCursor)
        btn_ocultar_bitacora.clicked.connect(self.alternar_vista_bitacora)
        fila_titulo.addWidget(btn_ocultar_bitacora)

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
        Aplica la paleta institucional obligatoria de ZQL SafeFlow (#008080, #FFFFFF, #4A4E54, #6C757D, #8B1E24).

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
                min-width: 115px;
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
            QLabel#field_label {{
                color: {COLOR_GRIS_MEDIO};
                font-weight: 700;
            }}
            QLabel#path_value {{
                color: {COLOR_GRIS_OSCURO};
                background-color: {COLOR_FONDO_SUAVE};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 4px 10px;
                font-weight: 600;
            }}
            QLabel#path_value_accent {{
                color: {COLOR_PRIMARIO_TEAL};
                background-color: {COLOR_FONDO_SUAVE};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 4px 10px;
                font-weight: 600;
            }}
            QLabel#status_operation {{
                color: {COLOR_GRIS_OSCURO};
                font-weight: 700;
            }}
            QLabel#lbl_info_neutro {{
                color: {COLOR_GRIS_MEDIO};
                font-size: 12px;
            }}
            QLabel#lbl_alerta_limpieza {{
                color: {COLOR_ALERTA_ROJO};
                font-size: 12px;
                font-weight: 700;
            }}
            QLabel#kpi_title {{
                color: {COLOR_GRIS_MEDIO};
                background-color: transparent;
                font-size: 11px;
                font-weight: 700;
            }}
            QLabel#kpi_value_primary {{
                color: {COLOR_PRIMARIO_TEAL};
                background-color: transparent;
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#kpi_value {{
                color: {COLOR_GRIS_OSCURO};
                background-color: transparent;
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#kpi_detail {{
                color: {COLOR_GRIS_MEDIO};
                background-color: transparent;
                font-size: 11px;
            }}
            QCheckBox#chk_limpieza {{
                color: {COLOR_GRIS_OSCURO};
                font-weight: 600;
                spacing: 8px;
            }}
            QCheckBox#chk_limpieza::indicator {{
                width: 18px;
                height: 18px;
            }}
            QLineEdit#search_input {{
                background-color: {COLOR_FONDO_BLANCO};
                color: {COLOR_GRIS_OSCURO};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 5px;
                padding: 5px 10px;
                font-size: 13px;
                font-weight: 600;
            }}
            QLineEdit#search_input:focus {{
                border: 1px solid {COLOR_PRIMARIO_TEAL};
            }}
            QLineEdit#search_input:disabled {{
                background-color: {COLOR_FONDO_SUAVE};
                color: {COLOR_GRIS_MEDIO};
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
            QPushButton#btn_abrir_pdf {{
                background-color: {COLOR_FONDO_BLANCO};
                border: 1px solid {COLOR_BORDE_SUAVE};
                border-radius: 4px;
                padding: 2px;
            }}
            QPushButton#btn_abrir_pdf:hover {{
                background-color: #E0F2F2;
                border: 1px solid {COLOR_PRIMARIO_TEAL};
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

    def alternar_vista_bitacora(self):
        """
        Muestra la bitácora ocupando toda la ventana (ocultando los demás paneles)
        o regresa a la vista principal de auditoría y buscador.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.stack_vistas.currentIndex() == INDICE_VISTA_PRINCIPAL:
            self.stack_vistas.setCurrentIndex(INDICE_VISTA_BITACORA)
            self.btn_alternar_bitacora.setText("← Volver a Auditoría")
        else:
            self.stack_vistas.setCurrentIndex(INDICE_VISTA_PRINCIPAL)
            self.btn_alternar_bitacora.setText("☰ Mostrar Bitácora")

    def _actualizar_insignia_estado(self, texto: str, nombre_estilo: str):
        """
        Actualiza el texto y estilo visual de la insignia de estado del encabezado.

        Recibe:
            texto (str): Etiqueta corta de estado (ej. 'ESCANEANDO', 'COMPLETADO').
            nombre_estilo (str): Identificador QSS de la insignia.

        Devuelve:
            None.
        """
        self.lbl_insignia_estado.setText(texto)
        self.lbl_insignia_estado.setObjectName(nombre_estilo)
        self.lbl_insignia_estado.style().unpolish(self.lbl_insignia_estado)
        self.lbl_insignia_estado.style().polish(self.lbl_insignia_estado)

    def _actualizar_aviso_limpieza(self, esta_marcado: bool):
        """
        Actualiza el indicador visual preventivo cuando el usuario activa la eliminación de carpetas vacías.

        Recibe:
            esta_marcado (bool): Estado actual del checkbox de limpieza.

        Devuelve:
            None.
        """
        if esta_marcado:
            self.lbl_aviso_limpieza.setText(
                "Atención: eliminará subcarpetas completamente vacías (bottom-up)."
            )
            self.lbl_aviso_limpieza.setObjectName("lbl_alerta_limpieza")
        else:
            self.lbl_aviso_limpieza.setText(
                "Modo seguro: solo reporta carpetas vacías sin eliminar."
            )
            self.lbl_aviso_limpieza.setObjectName("lbl_info_neutro")
        self.lbl_aviso_limpieza.style().unpolish(self.lbl_aviso_limpieza)
        self.lbl_aviso_limpieza.style().polish(self.lbl_aviso_limpieza)

    def _establecer_estado_controles_ejecucion(self, en_ejecucion: bool):
        """
        Habilita o bloquea controles interactivos según si hay un escaneo activo.

        Recibe:
            en_ejecucion (bool): True mientras el QThread de auditoría está corriendo.

        Devuelve:
            None.
        """
        existe_excel = bool(self.ultima_ruta_excel) and os.path.exists(self.ultima_ruta_excel)
        busqueda_activa = self.busqueda_en_curso

        self.btn_iniciar_revision.setEnabled(not en_ejecucion)
        self.chk_eliminar_carpetas_vacias.setEnabled(not en_ejecucion)
        self.btn_cambiar_destino.setEnabled(not en_ejecucion)
        self.btn_cancelar.setEnabled(en_ejecucion)
        self.btn_abrir_excel.setEnabled((not en_ejecucion) and existe_excel)
        self.btn_abrir_carpeta.setEnabled(
            (not en_ejecucion) and bool(self.ruta_carpeta_destino) and os.path.isdir(self.ruta_carpeta_destino)
        )

        habilitar_buscador = (not en_ejecucion) and existe_excel and (not busqueda_activa)
        self.txt_buscar_remision.setEnabled((not en_ejecucion) and existe_excel)
        self.btn_buscar_remision.setEnabled(habilitar_buscador)
        self.btn_limpiar_busqueda.setEnabled((not en_ejecucion) and existe_excel)

    def _sincronizar_disponibilidad_buscador(self, precargar_en_segundo_plano: bool = False):
        """
        Habilita el buscador si ya existe el Excel de inventario y opcionalmente precarga
        el índice en segundo plano para lograr búsquedas instantáneas.

        Recibe:
            precargar_en_segundo_plano (bool): True para indexar el Excel en un QThread silencioso.

        Devuelve:
            None.
        """
        existe_excel = bool(self.ultima_ruta_excel) and os.path.exists(self.ultima_ruta_excel)
        if not existe_excel:
            self.lbl_estado_busqueda.setText(
                "Sin inventario aún — ejecute una revisión para habilitar la búsqueda."
            )
            self._limpiar_tarjetas_sin_inventario()
            self._establecer_estado_controles_ejecucion(False)
            return

        if precargar_en_segundo_plano:
            if self.busqueda_en_curso:
                return
            self.lbl_estado_busqueda.setText("Cargando índice de inventario en memoria...")
            self.lbl_estado_operacion.setText("Cargando inventario previo desde archivo Excel...")
            self.barra_progreso.setRange(0, 0)
            self.barra_progreso.setFormat("")
            self._lanzar_hilo_busqueda(modo="precargar")
        else:
            self._establecer_estado_controles_ejecucion(False)

    def _lanzar_hilo_busqueda(self, modo: str, termino_busqueda: str = ""):
        """
        Inicia el QThread de precarga o filtrado de remisiones contra el Excel maestro.

        Recibe:
            modo (str): 'precargar' o 'buscar'.
            termino_busqueda (str): Texto a filtrar cuando modo='buscar'.

        Devuelve:
            None.
        """
        self.busqueda_en_curso = True
        self.hilo_busqueda = HiloBusquedaRemisiones(
            modo=modo,
            ruta_archivo_excel=self.ultima_ruta_excel,
            termino_busqueda=termino_busqueda,
            limite_resultados=LIMITE_RESULTADOS_BUSQUEDA,
            parent=self,
        )
        self.hilo_busqueda.senal_log.connect(self._agregar_linea_bitacora)
        self.hilo_busqueda.senal_finalizado.connect(self._procesar_resultado_busqueda)
        self._establecer_estado_controles_ejecucion(False)
        self.hilo_busqueda.start()

    def ejecutar_busqueda_remision(self):
        """
        Valida el término capturado por el usuario y lanza la búsqueda acotada a 10 resultados.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.hilo_auditoria is not None and self.hilo_auditoria.isRunning():
            return
        if self.busqueda_en_curso:
            return

        if not self.ultima_ruta_excel or not os.path.exists(self.ultima_ruta_excel):
            self.lbl_estado_busqueda.setText(
                "Aún no existe inventario generado. Ejecute una revisión primero."
            )
            return

        termino_ingresado = self.txt_buscar_remision.text().strip()
        if not termino_ingresado:
            self.lbl_estado_busqueda.setText("Ingrese un número de remisión para buscar.")
            self.txt_buscar_remision.setFocus()
            return

        self.lbl_estado_busqueda.setText(f"Buscando coincidencias para '{termino_ingresado}'...")
        self._lanzar_hilo_busqueda(modo="buscar", termino_busqueda=termino_ingresado)

    def limpiar_resultados_busqueda(self):
        """
        Limpia el campo de texto y vacía la tabla de coincidencias del buscador.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        self.txt_buscar_remision.clear()
        self.tabla_resultados_busqueda.setRowCount(0)
        if os.path.exists(self.ultima_ruta_excel):
            self.lbl_estado_busqueda.setText(
                f"Listo para buscar (máx. {LIMITE_RESULTADOS_BUSQUEDA} resultados)."
            )
        self.txt_buscar_remision.setFocus()

    def _procesar_resultado_busqueda(self, modo: str, respuesta: dict):
        """
        Renderiza en la tabla las coincidencias devueltas por el hilo de búsqueda (máx. 10)
        o actualiza el estado al concluir la precarga del índice.

        Recibe:
            modo (str): 'precargar' o 'buscar'.
            respuesta (dict): Diccionario estándar BAPIRET2.

        Devuelve:
            None.
        """
        self.busqueda_en_curso = False
        exito = bool(respuesta.get("success", False))
        mensaje = respuesta.get("message", "")
        datos = respuesta.get("data") or {}

        if modo == "precargar":
            if exito:
                total_registros = datos.get("total_registros", 0)
                self.lbl_estado_busqueda.setText(
                    f"Inventario listo para búsqueda: {total_registros:,} remisiones."
                )
                self.cargar_tarjetas_desde_inventario(datos)
            elif not datos.get("cancelado"):
                self.lbl_estado_busqueda.setText(mensaje)
                self._limpiar_tarjetas_sin_inventario()
            self._establecer_estado_controles_ejecucion(False)
            return

        if not exito:
            self.tabla_resultados_busqueda.setRowCount(0)
            self.lbl_estado_busqueda.setText(mensaje)
            if respuesta.get("type") == "E":
                QMessageBox.critical(self, "Error en Buscador", mensaje)
            self._establecer_estado_controles_ejecucion(False)
            return

        resultados = datos.get("resultados") or []
        self.lbl_estado_busqueda.setText(mensaje)
        self._poblar_tabla_resultados(resultados)
        self._establecer_estado_controles_ejecucion(False)

    def _limpiar_tarjetas_sin_inventario(self):
        """
        Restablece las tarjetas KPI a su estado inicial cuando el destino no contiene un Excel previo.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        self.lbl_kpi_total_pdfs.setText("0")
        self.lbl_kpi_total_detalle.setText("Metadatos locales leídos")
        self.lbl_kpi_nuevos.setText("0")
        self.lbl_kpi_nuevos_detalle.setText("Nuevos: 0  |  Actualizados: 0")
        self.lbl_kpi_sin_cambios.setText("0")
        self.lbl_kpi_sin_cambios_detalle.setText("Conservados sin duplicar")
        self.lbl_kpi_carpetas_vacias.setText("0")
        self.lbl_kpi_vacias_detalle.setText("Eliminadas: 0")
        self.lbl_estado_operacion.setText("En espera de iniciar revisión.")
        self.barra_progreso.setRange(0, 100)
        self.barra_progreso.setValue(0)
        self.barra_progreso.setFormat("%p%")

    def cargar_tarjetas_desde_inventario(self, datos_inventario: dict):
        """
        Puebla las tarjetas KPI (tarjeta_total, tarjeta_nuevos, tarjeta_sin_cambios y tarjeta_vacias)
        y la ruta de referencia usando la información precargada desde el Excel existente en Descargas.

        Recibe:
            datos_inventario (dict): Diccionario 'data' devuelto por cargar_indice_busqueda_remisiones.

        Devuelve:
            None.
        """
        total_pdfs = datos_inventario.get("total_pdfs", datos_inventario.get("total_registros", 0))
        total_nuevos = datos_inventario.get("total_nuevos", 0)
        total_actualizados = datos_inventario.get("total_actualizados", 0)
        total_sin_cambios = datos_inventario.get("total_sin_cambios", 0)
        total_carpetas_con_pdf = datos_inventario.get("total_carpetas_con_pdf", 0)
        ruta_raiz_inferida = datos_inventario.get("ruta_raiz_inferida", "")
        fecha_excel = datos_inventario.get("fecha_actualizacion_excel", "")

        self.lbl_kpi_total_pdfs.setText(f"{total_pdfs:,}")
        if fecha_excel:
            self.lbl_kpi_total_detalle.setText(
                f"Carpetas: {total_carpetas_con_pdf:,}  |  Excel: {fecha_excel}"
            )
        else:
            self.lbl_kpi_total_detalle.setText(f"Carpetas con PDF: {total_carpetas_con_pdf:,}")

        self.lbl_kpi_nuevos.setText(f"{(total_nuevos + total_actualizados):,}")
        self.lbl_kpi_nuevos_detalle.setText(
            f"Nuevos: {total_nuevos:,}  |  Actualizados: {total_actualizados:,}"
        )

        self.lbl_kpi_sin_cambios.setText(f"{total_sin_cambios:,}")
        self.lbl_kpi_sin_cambios_detalle.setText("En inventario precargado")

        self.lbl_kpi_carpetas_vacias.setText("—")
        self.lbl_kpi_vacias_detalle.setText("Sin escaneo en esta sesión")

        if ruta_raiz_inferida:
            self.lbl_ruta_raiz.setText(ruta_raiz_inferida)
            self.lbl_ruta_raiz.setToolTip(ruta_raiz_inferida)
            if os.path.isdir(ruta_raiz_inferida):
                self.ultima_ruta_raiz = ruta_raiz_inferida

        self.lbl_estado_operacion.setText(
            f"Inventario previo cargado desde Excel ({total_pdfs:,} PDFs disponibles)."
        )
        self.barra_progreso.setRange(0, 100)
        self.barra_progreso.setValue(100)
        self.barra_progreso.setFormat("Inventario cargado")

    def _poblar_tabla_resultados(self, resultados: list):
        """
        Llena la tabla del buscador con las coincidencias encontradas y coloca en cada fila
        el botón compacto de cuadro con flecha superior derecha y tooltip de ruta completa.

        Recibe:
            resultados (list[dict]): Lista de hasta 10 coincidencias con remision, ruta_ubicacion,
                fecha_modificacion y estatus_escaneo.

        Devuelve:
            None.
        """
        self.tabla_resultados_busqueda.setRowCount(len(resultados))

        for indice_fila, registro in enumerate(resultados):
            self.tabla_resultados_busqueda.setRowHeight(indice_fila, 36)

            remision = registro.get("remision", "")
            ruta_completa = registro.get("ruta_ubicacion", "")
            fecha_modificacion = registro.get("fecha_modificacion", "")
            estatus_escaneo = registro.get("estatus_escaneo", "")

            item_remision = QTableWidgetItem(remision)
            item_remision.setFont(QFont("Segoe UI", 9, QFont.Bold))
            item_remision.setForeground(QBrush(QColor(COLOR_GRIS_OSCURO)))
            item_remision.setToolTip(ruta_completa)
            self.tabla_resultados_busqueda.setItem(indice_fila, 0, item_remision)

            item_fecha = QTableWidgetItem(fecha_modificacion)
            item_fecha.setTextAlignment(Qt.AlignCenter)
            item_fecha.setForeground(QBrush(QColor(COLOR_GRIS_OSCURO)))
            self.tabla_resultados_busqueda.setItem(indice_fila, 1, item_fecha)

            item_ruta = QTableWidgetItem(ruta_completa)
            item_ruta.setToolTip(ruta_completa)
            item_ruta.setForeground(QBrush(QColor(COLOR_GRIS_MEDIO)))
            self.tabla_resultados_busqueda.setItem(indice_fila, 2, item_ruta)

            item_estatus = QTableWidgetItem(estatus_escaneo)
            item_estatus.setTextAlignment(Qt.AlignCenter)
            item_estatus.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
            if estatus_escaneo in (ESTATUS_NUEVO, ESTATUS_ACTUALIZADO):
                item_estatus.setForeground(QBrush(QColor(COLOR_PRIMARIO_TEAL)))
            else:
                item_estatus.setForeground(QBrush(QColor(COLOR_GRIS_MEDIO)))
            self.tabla_resultados_busqueda.setItem(indice_fila, 3, item_estatus)

            # Botón minimalista: cuadro simple con flecha superior derecha + tooltip con toda la ruta
            contenedor_boton = QWidget()
            contenedor_boton.setStyleSheet("background-color: transparent;")
            layout_boton = QHBoxLayout(contenedor_boton)
            layout_boton.setContentsMargins(0, 0, 0, 0)
            layout_boton.setAlignment(Qt.AlignCenter)

            btn_abrir_pdf = QPushButton()
            btn_abrir_pdf.setObjectName("btn_abrir_pdf")
            btn_abrir_pdf.setIcon(self.icono_abrir_pdf)
            btn_abrir_pdf.setIconSize(QSize(16, 16))
            btn_abrir_pdf.setFixedSize(28, 28)
            btn_abrir_pdf.setCursor(Qt.PointingHandCursor)
            btn_abrir_pdf.setToolTip(ruta_completa)
            btn_abrir_pdf.clicked.connect(
                lambda _marcado=False, ruta_destino=ruta_completa: self._abrir_pdf_desde_buscador(ruta_destino)
            )
            layout_boton.addWidget(btn_abrir_pdf)

            self.tabla_resultados_busqueda.setCellWidget(indice_fila, 4, contenedor_boton)

    def _abrir_pdf_desde_buscador(self, ruta_pdf: str):
        """
        Solicita al manager abrir el PDF seleccionado en el visor predeterminado de Windows.

        Recibe:
            ruta_pdf (str): Ruta completa del archivo PDF a abrir.

        Devuelve:
            None.
        """
        respuesta = abrir_archivo_pdf_sistema(
            ruta_pdf=ruta_pdf,
            callback_log=self._agregar_linea_bitacora,
        )
        if not respuesta["success"]:
            QMessageBox.warning(
                self,
                "No se pudo abrir el PDF",
                respuesta["message"],
            )

    def _reiniciar_metricas_pantalla(self, ruta_raiz: str, eliminar_vacias: bool):
        """
        Reinicia los indicadores y textos de progreso al iniciar una nueva auditoría.

        Recibe:
            ruta_raiz (str): Carpeta raíz elegida por el usuario.
            eliminar_vacias (bool): Indica si se eliminarán carpetas vacías.

        Devuelve:
            None.
        """
        ruta_excel_objetivo = os.path.join(
            self.ruta_carpeta_destino,
            NOMBRE_ARCHIVO_INVENTARIO,
        )
        self.lbl_ruta_raiz.setText(ruta_raiz)
        self.lbl_ruta_raiz.setToolTip(ruta_raiz)
        self.lbl_ruta_excel.setText(ruta_excel_objetivo)
        self.lbl_ruta_excel.setToolTip(ruta_excel_objetivo)
        self.lbl_carpeta_actual.setText("")
        self.lbl_estado_operacion.setText("Preparando auditoría de archivos...")

        self.lbl_kpi_total_pdfs.setText("0")
        self.lbl_kpi_total_detalle.setText("Carpetas recorridas: 0")
        self.lbl_kpi_nuevos.setText("0")
        self.lbl_kpi_nuevos_detalle.setText("Nuevos: 0  |  Actualizados: 0")
        self.lbl_kpi_sin_cambios.setText("0")
        self.lbl_kpi_sin_cambios_detalle.setText("Conservados sin duplicar")
        self.lbl_kpi_carpetas_vacias.setText("0")
        self.lbl_kpi_vacias_detalle.setText(
            "Eliminadas: 0" if eliminar_vacias else "Solo reporte (0 eliminadas)"
        )

        # Barra indeterminada mientras se lee Excel previo y se recorre os.scandir()
        self.barra_progreso.setRange(0, 0)
        self.barra_progreso.setFormat("")

    def _acortar_ruta_visual(self, ruta_completa: str, longitud_maxima: int = 62) -> str:
        """
        Recorta rutas muy largas preservando el tramo final para mantener legibilidad en la UI.

        Recibe:
            ruta_completa (str): Ruta de carpeta actual.
            longitud_maxima (int): Máximo de caracteres visibles.

        Devuelve:
            str: Ruta recortada con elipsis inicial si excede el límite.
        """
        if len(ruta_completa) <= longitud_maxima:
            return ruta_completa
        return "..." + ruta_completa[-(longitud_maxima - 3):]

    def iniciar_revision_archivos(self):
        """
        Despliega el selector nativo de carpetas de Windows y lanza la auditoría en segundo plano.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.hilo_auditoria is not None and self.hilo_auditoria.isRunning():
            return
        if self.hilo_busqueda is not None and self.hilo_busqueda.isRunning():
            self.hilo_busqueda.solicitar_cancelacion()
            self.hilo_busqueda.wait(3000)
            self.busqueda_en_curso = False

        directorio_inicial = (
            self.ultima_ruta_raiz if os.path.isdir(self.ultima_ruta_raiz) else os.path.expanduser("~")
        )
        ruta_seleccionada = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta raíz de remisiones a auditar",
            directorio_inicial,
            QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks,
        )
        if not ruta_seleccionada:
            return

        ruta_normalizada = os.path.normpath(ruta_seleccionada)
        eliminar_carpetas_vacias = self.chk_eliminar_carpetas_vacias.isChecked()

        if eliminar_carpetas_vacias:
            confirmacion = QMessageBox.question(
                self,
                "Confirmar eliminación de carpetas vacías",
                (
                    "Activó la opción para eliminar subcarpetas completamente vacías "
                    "(recorrido bottom-up) dentro de:\n\n"
                    f"{ruta_normalizada}\n\n"
                    "No se eliminará ningún archivo ni carpeta con contenido.\n"
                    "¿Desea continuar?"
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if confirmacion != QMessageBox.Yes:
                return

        self.ultima_ruta_raiz = ruta_normalizada
        self.ultima_ruta_excel = os.path.join(
            self.ruta_carpeta_destino,
            NOMBRE_ARCHIVO_INVENTARIO,
        )
        self.modo_eliminacion_en_curso = eliminar_carpetas_vacias

        self._reiniciar_metricas_pantalla(ruta_normalizada, eliminar_carpetas_vacias)
        self._actualizar_insignia_estado("ESCANEANDO", "badge_activo")
        self._establecer_estado_controles_ejecucion(True)

        if evitar_bloqueo_windows is not None:
            evitar_bloqueo_windows()
            self.keep_alive_activo = True

        self.hilo_auditoria = HiloAuditoriaRemisiones(
            ruta_raiz=ruta_normalizada,
            eliminar_carpetas_vacias=eliminar_carpetas_vacias,
            ruta_carpeta_destino=self.ruta_carpeta_destino,
            parent=self,
        )
        self.hilo_auditoria.senal_progreso.connect(self._procesar_progreso_auditoria)
        self.hilo_auditoria.senal_log.connect(self._agregar_linea_bitacora)
        self.hilo_auditoria.senal_finalizado.connect(self._procesar_fin_auditoria)
        self.hilo_auditoria.start()

    def cancelar_revision_en_curso(self):
        """
        Solicita la cancelación segura del hilo de auditoría en ejecución.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.hilo_auditoria is not None and self.hilo_auditoria.isRunning():
            self.btn_cancelar.setEnabled(False)
            self.lbl_estado_operacion.setText("Cancelando auditoría de forma segura...")
            self._agregar_linea_bitacora(
                registrar_log_auditoria(
                    "⚠️",
                    "UI",
                    "Cancelación solicitada por el usuario; deteniendo proceso...",
                )
            )
            self.hilo_auditoria.solicitar_cancelacion()

    def _procesar_progreso_auditoria(self, avance: dict):
        """
        Actualiza etiquetas de métricas, carpeta actual y barra de progreso desde señales del hilo.

        Recibe:
            avance (dict): Diccionario de progreso emitido por manager_auditoria_remisiones.

        Devuelve:
            None.
        """
        fase = avance.get("fase", "")
        mensaje_estado = avance.get("mensaje_estado")
        if mensaje_estado:
            self.lbl_estado_operacion.setText(mensaje_estado)

        carpeta_actual = avance.get("carpeta_actual")
        if carpeta_actual:
            self.lbl_carpeta_actual.setText(self._acortar_ruta_visual(carpeta_actual))
            self.lbl_carpeta_actual.setToolTip(carpeta_actual)

        if fase == "cargando_previo":
            self._actualizar_insignia_estado("LEYENDO EXCEL", "badge_activo")
            if self.barra_progreso.maximum() != 0:
                self.barra_progreso.setRange(0, 0)
        elif fase == "escaneando":
            self._actualizar_insignia_estado("ESCANEANDO", "badge_activo")
            if self.barra_progreso.maximum() != 0:
                self.barra_progreso.setRange(0, 0)

            total_pdfs = avance.get("total_pdfs", 0)
            total_nuevos = avance.get("total_nuevos", 0)
            total_actualizados = avance.get("total_actualizados", 0)
            total_sin_cambios = avance.get("total_sin_cambios", 0)
            total_carpetas = avance.get("total_carpetas_recorridas", 0)
            vacias_detectadas = avance.get("total_carpetas_vacias_detectadas", 0)
            vacias_eliminadas = avance.get("total_carpetas_vacias_eliminadas", 0)

            self.lbl_kpi_total_pdfs.setText(f"{total_pdfs:,}")
            self.lbl_kpi_total_detalle.setText(f"Carpetas recorridas: {total_carpetas:,}")
            self.lbl_kpi_nuevos.setText(f"{(total_nuevos + total_actualizados):,}")
            self.lbl_kpi_nuevos_detalle.setText(
                f"Nuevos: {total_nuevos:,}  |  Actualizados: {total_actualizados:,}"
            )
            self.lbl_kpi_sin_cambios.setText(f"{total_sin_cambios:,}")
            self.lbl_kpi_carpetas_vacias.setText(f"{vacias_detectadas:,}")
            if self.modo_eliminacion_en_curso:
                self.lbl_kpi_vacias_detalle.setText(f"Eliminadas: {vacias_eliminadas:,}")
            else:
                self.lbl_kpi_vacias_detalle.setText("Solo reporte (0 eliminadas)")
        elif fase == "guardando_excel":
            self._actualizar_insignia_estado("GUARDANDO EXCEL", "badge_activo")
            porcentaje = int(avance.get("porcentaje_guardado", 0))
            if self.barra_progreso.maximum() == 0:
                self.barra_progreso.setRange(0, 100)
                self.barra_progreso.setFormat("%p%")
            self.barra_progreso.setValue(porcentaje)

    def _procesar_fin_auditoria(self, respuesta: dict):
        """
        Procesa el diccionario BAPIRET2 final del hilo, actualiza resultados y habilita el buscador.

        Recibe:
            respuesta (dict): Diccionario estándar {'type', 'success', 'message', 'data'}.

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

        self.barra_progreso.setRange(0, 100)
        self.lbl_carpeta_actual.setText("")

        if exito:
            self.barra_progreso.setValue(100)
            self.barra_progreso.setFormat("100%")
            self.lbl_estado_operacion.setText(mensaje)

            ruta_excel = datos.get("ruta_excel", "")
            self.ultima_ruta_excel = ruta_excel
            self.lbl_ruta_excel.setText(ruta_excel or "Generado")
            self.lbl_ruta_excel.setToolTip(ruta_excel)

            total_pdfs = datos.get("total_pdfs", 0)
            total_nuevos = datos.get("total_nuevos", 0)
            total_actualizados = datos.get("total_actualizados", 0)
            total_sin_cambios = datos.get("total_sin_cambios", 0)
            total_retirados = datos.get("total_retirados", 0)
            total_otras_carpetas = datos.get("total_conservados_otras_carpetas", 0)
            total_registros_excel = datos.get("total_registros_excel", total_pdfs)
            total_carpetas = datos.get("total_carpetas_recorridas", 0)
            vacias_detectadas = datos.get("total_carpetas_vacias_detectadas", 0)
            vacias_eliminadas = datos.get("total_carpetas_vacias_eliminadas", 0)
            duracion_total = datos.get("duracion_total_segundos", 0.0)

            self.lbl_kpi_total_pdfs.setText(f"{total_pdfs:,}")
            self.lbl_kpi_total_detalle.setText(
                f"Carpetas: {total_carpetas:,}  |  Tiempo: {duracion_total:.2f}s"
            )
            self.lbl_kpi_nuevos.setText(f"{(total_nuevos + total_actualizados):,}")
            self.lbl_kpi_nuevos_detalle.setText(
                f"Nuevos: {total_nuevos:,}  |  Actualizados: {total_actualizados:,}"
            )
            self.lbl_kpi_sin_cambios.setText(f"{total_sin_cambios:,}")
            if total_otras_carpetas > 0:
                self.lbl_kpi_sin_cambios_detalle.setText(
                    f"Otras carpetas: {total_otras_carpetas:,}  |  Total Excel: {total_registros_excel:,}"
                )
            elif total_retirados > 0:
                self.lbl_kpi_sin_cambios_detalle.setText(
                    f"Conservados  |  Ya no en disco: {total_retirados:,}"
                )
            else:
                self.lbl_kpi_sin_cambios_detalle.setText("Conservados sin duplicar")

            self.lbl_kpi_carpetas_vacias.setText(f"{vacias_detectadas:,}")
            if datos.get("eliminar_carpetas_vacias_aplicado", False):
                self.lbl_kpi_vacias_detalle.setText(f"Eliminadas: {vacias_eliminadas:,}")
            else:
                self.lbl_kpi_vacias_detalle.setText("Solo reporte (0 eliminadas)")

            # El índice en caché ya fue actualizado por ejecutar_auditoria_remisiones
            self.lbl_estado_busqueda.setText(
                f"Inventario listo para búsqueda: {total_registros_excel:,} remisiones."
            )

            if tipo_respuesta == "W":
                self._actualizar_insignia_estado("CON AVISOS", "badge_listo")
            else:
                self._actualizar_insignia_estado("COMPLETADO", "badge_completado")
        elif datos.get("cancelado"):
            self.barra_progreso.setValue(0)
            self.barra_progreso.setFormat("Cancelado")
            self.lbl_estado_operacion.setText(mensaje)
            self._actualizar_insignia_estado("CANCELADO", "badge_listo")
        else:
            self.barra_progreso.setValue(0)
            self.barra_progreso.setFormat("Error")
            self.lbl_estado_operacion.setText(mensaje)
            self._actualizar_insignia_estado("ERROR", "badge_error")
            QMessageBox.critical(
                self,
                "Error en Auditoría de Remisiones",
                mensaje,
            )

        self._establecer_estado_controles_ejecucion(False)

    def _agregar_linea_bitacora(self, linea_texto: str):
        """
        Inserta una línea cronológica al final del visor de bitácora.

        Recibe:
            linea_texto (str): Texto formateado con emoji y marca de hora.

        Devuelve:
            None.
        """
        self.consola_bitacora.appendPlainText(linea_texto)

    def limpiar_bitacora(self):
        """
        Limpia las entradas visibles en el panel de bitácora.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        self.consola_bitacora.clear()

    def abrir_excel_generado(self):
        """
        Abre el archivo Excel generado usando la aplicación predeterminada de Windows.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if not self.ultima_ruta_excel or not os.path.exists(self.ultima_ruta_excel):
            QMessageBox.warning(
                self,
                "Archivo no disponible",
                "Aún no existe un archivo Excel generado para abrir.",
            )
            return
        try:
            os.startfile(self.ultima_ruta_excel)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Error al abrir Excel",
                f"No fue posible abrir el archivo Excel:\n{exc}",
            )

    def seleccionar_carpeta_destino_excel(self):
        """
        Permite al usuario elegir otra carpeta destino para el Excel maestro si no desea usar Descargas.

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if self.hilo_auditoria is not None and self.hilo_auditoria.isRunning():
            return

        if self.hilo_busqueda is not None and self.hilo_busqueda.isRunning():
            self.hilo_busqueda.solicitar_cancelacion()
            self.hilo_busqueda.wait(3000)
            self.busqueda_en_curso = False

        carpeta_elegida = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta destino para el archivo Excel",
            self.ruta_carpeta_destino,
            QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks,
        )
        if not carpeta_elegida:
            return

        self.ruta_carpeta_destino = os.path.normpath(carpeta_elegida)
        self.ultima_ruta_excel = os.path.join(
            self.ruta_carpeta_destino,
            NOMBRE_ARCHIVO_INVENTARIO,
        )
        self.lbl_ruta_excel.setText(self.ultima_ruta_excel)
        self.lbl_ruta_excel.setToolTip(self.ultima_ruta_excel)
        self.btn_abrir_carpeta.setText("Abrir Destino")
        self.tabla_resultados_busqueda.setRowCount(0)
        self._agregar_linea_bitacora(
            registrar_log_auditoria(
                "ℹ️",
                "UI",
                f"Carpeta destino del Excel actualizada a: {self.ruta_carpeta_destino}",
            )
        )
        self._sincronizar_disponibilidad_buscador(precargar_en_segundo_plano=True)

    def abrir_carpeta_destino(self):
        """
        Abre en el Explorador de Windows la carpeta donde se guarda el Excel (Descargas por defecto).

        Recibe:
            Ninguno.

        Devuelve:
            None.
        """
        if not self.ruta_carpeta_destino or not os.path.isdir(self.ruta_carpeta_destino):
            return
        try:
            os.startfile(self.ruta_carpeta_destino)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Error al abrir carpeta destino",
                f"No fue posible abrir la carpeta destino:\n{exc}",
            )

    def closeEvent(self, evento):
        """
        Solicita cancelación cooperativa del hilo activo y restaura energía de Windows antes de cerrar.

        Recibe:
            evento (QCloseEvent): Evento de cierre emitido por Qt.

        Devuelve:
            None.
        """
        if self.hilo_auditoria is not None and self.hilo_auditoria.isRunning():
            self.hilo_auditoria.solicitar_cancelacion()
            self.hilo_auditoria.wait(3000)
        if self.hilo_busqueda is not None and self.hilo_busqueda.isRunning():
            self.hilo_busqueda.solicitar_cancelacion()
            self.hilo_busqueda.wait(3000)
        if self.keep_alive_activo and restaurar_energia_windows is not None:
            restaurar_energia_windows()
            self.keep_alive_activo = False
        evento.accept()


def iniciar_aplicacion_auditoria():
    """
    Punto de entrada principal de la aplicación PyQt5 ZQL SafeFlow — Auditoría de Remisiones PDF.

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

    ventana_principal = VentanaAuditoriaRemisiones()
    ventana_principal.show()
    sys.exit(aplicacion.exec_())


if __name__ == "__main__":
    iniciar_aplicacion_auditoria()
