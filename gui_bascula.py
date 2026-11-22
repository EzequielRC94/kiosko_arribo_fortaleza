#gui_bascula.py
import sys
import random
import re
import time
import os
import ctypes

from datetime import datetime, timedelta
import pandas as pd
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, 
    QFrame, QMessageBox, QCheckBox, QStackedWidget, QDateEdit, QProgressBar,
    QScrollArea, QSizePolicy, QShortcut, QGroupBox, QComboBox, QButtonGroup
)
from PyQt5.QtGui import QFont, QColor, QBrush, QIcon, QKeySequence, QPainter, QPen, QPainterPath
from PyQt5.QtCore import Qt, QTimer, QSize, QDate, QRectF
from manager_arribos import ArribosManager
from prevent_sleep import evitar_bloqueo_windows, restaurar_energia_windows
from manager_sap import SAPManager
from manager_descargas import DescargasManager
from gui_selector_planta import configurar_icono_app, obtener_configuracion_inicial
from session_data import SessionData
from catalogos import (
    CATALOGO_PLANTAS,
    CATALOGO_MATERIALES,
    CATALOGO_ESTATUS_BASCULA,
    CATALOGO_UNIDADES,
)
from parquets import (
    actualizar_parquet_vt16,
    actualizar_parquet_zsdmx249,
    actualizar_parquet_zsdmx389,
    obtener_df_249,
    obtener_oferta_plantas,
    obtener_rutas_transaccion,
    obtener_tablero_389_en_proceso,
)

# Configuración de las "Pestañas" o Vistas del Carrusel
# Clave: Nombre de la vista
# Valor: Lista de palabras clave para filtrar el material

# ==============================================================================
# WIDGET DASHBOARD MINIMALISTA DE SALIDAS (ZSDMX249 + VT16 + ZSDMX389)
# ==============================================================================
DIAS_SEMANA_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES_ES = [
    "", "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"
]


def formatear_fecha_larga_es(fecha_dt: datetime) -> str:
    dia_sem = DIAS_SEMANA_ES[fecha_dt.weekday()]
    mes_nom = MESES_ES[fecha_dt.month]
    return f"{dia_sem}, {fecha_dt.day} de {mes_nom} de {fecha_dt.year}"

def obtener_tipo_unidad(clase_expedicion: str) -> str:
    """
    Devuelve 'full' o 'sencilla' a partir de clase_expedicion (F1, F2, F3, F4, F5, F7)
    consultando CATALOGO_UNIDADES.
    """
    cl_exp = str(clase_expedicion or "").strip().upper()
    info = CATALOGO_UNIDADES.get(cl_exp, {})
    return str(info.get("tipo_unidad", "sencilla")).strip().lower()

def obtener_lineas_planta(nombre_planta: str, gpo: str = "", ce: str = "") -> list:
    """Retorna la lista de configuraciones de líneas de carga para la planta/vista desde CATALOGO_PLANTAS."""
    planta_normalizada = str(nombre_planta or "").strip().upper()
    gpo_mat_filtro = str(gpo or "").strip().lower()
    c_exp_filtro = str(ce or "").strip().upper()

    lineas_planta = []
    for nombre_catalogo_planta, datos_planta in CATALOGO_PLANTAS.items():
        nombre_centro_catalogo = str(datos_planta.get("nombre_centro", "")).strip().upper()
        if (
            planta_normalizada == nombre_catalogo_planta.upper()
            or (nombre_centro_catalogo and nombre_centro_catalogo in planta_normalizada)
            or nombre_catalogo_planta.upper() in planta_normalizada
        ):
            lineas_planta = datos_planta.get("capacidades_lineas", [])
            break

    lineas_filtradas = []
    for config_linea in lineas_planta:
        if gpo_mat_filtro and str(config_linea.get("gpo", "")).lower() != gpo_mat_filtro:
            continue
        if c_exp_filtro and str(config_linea.get("ce", "")).upper() != c_exp_filtro:
            continue
        lineas_filtradas.append(config_linea)
    return lineas_filtradas


class GraficoBarraSobrepuestaWidget(QWidget):
    """
    Gráfico de barras verticales 100% sobrepuestas estilo Power BI / Excel:
      - Barra externa (Oferta / Objetivo): gris pastel (#D9D9D9) con borde del mismo color.
      - Barra interna (Salidas / Cargado): verde pastel (#DCF0D5) sin borde, superpuesta al centro.
    """
    def __init__(self, titulo: str, parent=None):
        super().__init__(parent)
        self.titulo = titulo
        self.subtitulo = ""
        self.objetivo = 0.0
        self.salidas = 0.0
        self.tendencia = 0.0
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def actualizar_datos(self, objetivo: float, salidas: float, tendencia: float = 0.0, subtitulo: str = ""):
        self.objetivo = max(0.0, float(objetivo or 0.0))
        self.salidas = max(0.0, float(salidas or 0.0))
        self.tendencia = max(0.0, float(tendencia or 0.0))
        self.subtitulo = str(subtitulo or "")
        self.update()

    def _path_barra_top_redondeado(self, rect: QRectF, radio: float) -> QPainterPath:
        radio = min(radio, rect.width() / 2.0, rect.height())
        path = QPainterPath()
        if radio <= 0.5 or rect.height() <= 0:
            path.addRect(rect)
            return path
        path.moveTo(rect.left(), rect.bottom())
        path.lineTo(rect.left(), rect.top() + radio)
        path.quadTo(rect.left(), rect.top(), rect.left() + radio, rect.top())
        path.lineTo(rect.right() - radio, rect.top())
        path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + radio)
        path.lineTo(rect.right(), rect.bottom())
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        w = self.width()
        h = self.height()

        # Tarjeta contenedora limpia
        card_rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        painter.setPen(QPen(QColor("#CBD5E1"), 1.0))
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRoundedRect(card_rect, 10.0, 10.0)

        # Título y subtítulo
        painter.setPen(QColor("#334155"))
        painter.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        painter.drawText(QRectF(12, 8, w - 24, 24), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, self.titulo)

        top_area = 34.0
        if self.subtitulo:
            painter.setPen(QColor("#64748B"))
            painter.setFont(QFont("Segoe UI", 8))
            painter.drawText(QRectF(12, 30, w - 24, 16), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, self.subtitulo)
            top_area = 48.0

        footer_h = 34.0
        base_y = float(h) - footer_h
        max_bar_top = top_area + 24.0
        max_bar_h = max(30.0, base_y - max_bar_top)

        # Línea base horizontal
        painter.setPen(QPen(QColor("#CBD5E1"), 1.5))
        painter.drawLine(int(24), int(base_y), int(w - 24), int(base_y))

        # Ancho de barra proporcional y equilibrado
        bar_w = max(84.0, min(148.0, (w - 60.0) * 0.42))
        bar_x = (w - bar_w) / 2.0

        max_val = max(self.objetivo, self.salidas)
        if max_val <= 0:
            painter.setPen(QColor("#94A3B8"))
            painter.setFont(QFont("Segoe UI", 10))
            painter.drawText(
                QRectF(12, top_area, w - 24, base_y - top_area),
                Qt.AlignmentFlag.AlignCenter,
                "Sin datos para este filtro",
            )
        else:
            escala_max = max_val * 1.02
            h_obj = (self.objetivo / escala_max) * max_bar_h if self.objetivo > 0 else 0.0
            h_sal = (self.salidas / escala_max) * max_bar_h if self.salidas > 0 else 0.0
            if self.salidas > 0:
                h_sal = max(h_sal, 4.0)

            borde_px = 5.0
            y_obj = base_y - h_obj
            y_sal = base_y - h_sal

            # 1. Barra externa: oferta_planta (gris pastel con borde del mismo color)
            if h_obj > 0:
                rect_obj = QRectF(bar_x, y_obj, bar_w, h_obj)
                path_obj = self._path_barra_top_redondeado(rect_obj, 6.0)
                pen_obj = QPen(QColor("#D9D9D9"), borde_px)
                pen_obj.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen_obj)
                painter.setBrush(QBrush(QColor("#D9D9D9")))
                painter.drawPath(path_obj)

            # 2. Barra interna sobrepuesta: salidas (verde pastel sin borde, con el mismo redondeo superior)
            if h_sal > 0:
                inset = borde_px if h_obj > 0 else 0.0
                sal_x = bar_x + inset
                sal_w = max(12.0, bar_w - 2.0 * inset)
                rect_sal = QRectF(sal_x, y_sal, sal_w, h_sal)
                path_sal = self._path_barra_top_redondeado(rect_sal, 6.0)
                painter.setPen(Qt.PenStyle.NoPen)
                color_verde = QColor("#C6E8BC") if (self.objetivo > 0 and self.salidas >= self.objetivo) else QColor("#DCF0D5")
                painter.setBrush(QBrush(color_verde))
                painter.drawPath(path_sal)

            # 3. Etiquetas numéricas con control anti-empalme
            txt_obj = f"{self.objetivo:,.0f}"
            txt_sal = f"{self.salidas:,.0f}"

            label_w = max(bar_w + 40.0, 120.0)
            label_x = (w - label_w) / 2.0

            colision = (h_obj > 0 and h_sal > 0 and abs(y_sal - y_obj) < 22.0)

            if h_obj > 0:
                y_txt_obj = y_obj - 24.0
                if colision and self.salidas >= self.objetivo:
                    y_txt_obj = y_sal - 42.0 if h_sal < 28 else y_obj - 24.0
                painter.setPen(QColor("#334155"))
                painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                painter.drawText(
                    QRectF(label_x, max(top_area - 2.0, y_txt_obj), label_w, 20.0),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                    txt_obj,
                )

            if h_sal > 0:
                if colision and h_sal >= 26.0:
                    # Dibujar dentro de la parte superior de la barra verde para no empalmar con el objetivo
                    y_txt_sal = y_sal + 4.0
                    align_sal = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
                    painter.setPen(QColor("#14532D"))
                else:
                    y_txt_sal = y_sal - 22.0
                    align_sal = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom
                    painter.setPen(QColor("#1E293B"))
                painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                painter.drawText(
                    QRectF(label_x, max(top_area, y_txt_sal), label_w, 20.0),
                    align_sal,
                    txt_sal,
                )

        # 4. Pie con cumplimiento, tendencia y leyenda compacta
        cump = (self.salidas / self.objetivo * 100.0) if self.objetivo > 0 else None
        cump_txt = f"{cump:.0f}%" if cump is not None else "--"
        if cump is None:
            color_cump = "#475569"
        elif cump >= 80:
            color_cump = "#15803D"
        elif cump >= 55:
            color_cump = "#B45309"
        else:
            color_cump = "#DC2626"

        y_foot = base_y + 6.0
        # Leyenda izquierda + métricas derecha/centro
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        painter.setPen(QColor(color_cump))
        resumen_txt = f"Cump: {cump_txt}   |   Tend: {self.tendencia:,.0f} ton"
        painter.drawText(
            QRectF(12, y_foot, w - 24, 22),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            resumen_txt,
        )

        # Mini leyenda discreta en esquina superior derecha
        ley_y = 12.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#D9D9D9")))
        painter.drawRoundedRect(QRectF(w - 118, ley_y + 2, 9, 9), 2, 2)
        painter.setBrush(QBrush(QColor("#DCF0D5")))
        painter.drawRoundedRect(QRectF(w - 64, ley_y + 2, 9, 9), 2, 2)
        painter.setPen(QColor("#64748B"))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(QRectF(w - 106, ley_y - 1, 40, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Obj")
        painter.drawText(QRectF(w - 52, ley_y - 1, 46, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Salidas")


class DashboardSalidasWidget(QWidget):
    """
    Dashboard minimalista en PyQt5 para visualizar en tiempo real las salidas
    de la planta desde 249.parquet (cruzado con VT16 y pendientes Por Cargar de ZSDMX389).
    """
    def __init__(self, parent_window: "VentanaBasculaMain"):
        super().__init__(parent_window)
        self.parent_win = parent_window
        self.nombre_planta = parent_window.nombre_planta
        self.codigos_sap = list(parent_window.codigos_sap or [])
        self._init_ui()

    def _crear_frm_card(self, bg: str = "#FFFFFF", border: str = "#E2E8F0") -> QFrame:
        frm_card = QFrame()
        frm_card.setStyleSheet(
            f"QFrame {{ background-color: {bg}; border: 1px solid {border}; border-radius: 10px; }}"
            f"QLabel {{ border: none; background: transparent; }}"
        )
        return frm_card

    def _crear_tabla_compacta(self, headers: list, filas: int) -> QTableWidget:
        tbl = QTableWidget(filas, len(headers))
        tbl.setHorizontalHeaderLabels(headers)
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        tbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        tbl.setShowGrid(False)
        tbl.setAlternatingRowColors(False)
        tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col_i in range(1, len(headers)):
            tbl.horizontalHeader().setSectionResizeMode(col_i, QHeaderView.ResizeMode.ResizeToContents)
        tbl.setStyleSheet("""
            QTableWidget {
                background-color: transparent;
                border: none;
                font-family: 'Segoe UI', Arial;
                font-size: 12px;
                color: #1E293B;
            }
            QHeaderView::section {
                background-color: #F8FAFC;
                color: #475569;
                font-weight: bold;
                font-size: 11px;
                border: none;
                border-bottom: 1px solid #CBD5E1;
                padding: 4px 6px;
            }
            QTableWidget::item {
                padding: 2px 6px;
                border-bottom: 1px solid #F1F5F9;
            }
        """)
        return tbl

    def _init_ui(self):
        self.setStyleSheet("background-color: #F1F5F9;")
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 4, 6, 6)
        root_layout.setSpacing(8)

        # ------------------------------------------------------------------
        # 1. BARRA SUPERIOR MINIMALISTA DEL DASHBOARD (FILTRO FECHA + ESTADO)
        # ------------------------------------------------------------------
        frm_dash_header = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        frm_dash_header.setFixedHeight(54)
        header_layout = QHBoxLayout(frm_dash_header)
        header_layout.setContentsMargins(14, 6, 14, 6)
        header_layout.setSpacing(12)

        # nombre_corto = CATALOGO_PLANTAS.get(self.nombre_planta, {}).get("nombre_centro", self.nombre_planta)
        # cods_txt = ", ".join(self.codigos_sap) if self.codigos_sap else "Todos"
        # self.lbl_titulo_planta = QLabel(f"Planta {nombre_corto}") #Salidas {nombre_corto} ({cods_txt})")
        # self.lbl_titulo_planta.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        # self.lbl_titulo_planta.setStyleSheet("color: #0F172A;")

        self.cmb_planta_seleccionada = QComboBox()
        self.cmb_planta_seleccionada.setFixedWidth(185)
        self.cmb_planta_seleccionada.setStyleSheet("""
            QComboBox {
                background-color: #FFFFFF; color: #0F172A; border: 1px solid #94A3B8;
                border-radius: 6px; padding: 4px 8px; font-weight: bold; font-size: 18px;
            }
            QComboBox::drop-down { border: none; }
        """)
        cods_sesion_set = {
            str(c).strip().upper()
            for c in (getattr(self.parent_win.session_data, "planta_gui_codigos", []) or [])
            if str(c).strip()
        }
        idx_inicial_cmb = 0
        for nom_p, info_p in CATALOGO_PLANTAS.items():
            if not info_p.get("activo", False):
                continue
            cods_p = [str(c).strip().upper() for c in info_p.get("codigos", []) if str(c).strip()]
            nom_c = info_p.get("nombre_centro", nom_p)
            etiqueta_cmb = f"{nom_c} ({', '.join(cods_p)})" if cods_p else nom_c
            self.cmb_planta_seleccionada.addItem(etiqueta_cmb, {"nombre_planta": nom_p, "codigos": cods_p})
            if cods_sesion_set and set(cods_p) == cods_sesion_set:
                idx_inicial_cmb = self.cmb_planta_seleccionada.count() - 1
            elif not cods_sesion_set and nom_p == self.nombre_planta:
                idx_inicial_cmb = self.cmb_planta_seleccionada.count() - 1
        self.cmb_planta_seleccionada.setCurrentIndex(idx_inicial_cmb)
        self.cmb_planta_seleccionada.currentIndexChanged.connect(self._on_planta_dashboard_changed)

        self.lbl_fecha_larga = QLabel("")
        self.lbl_fecha_larga.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        self.lbl_fecha_larga.setStyleSheet(
            "color: #0F766E; background-color: #CCFBF1; padding: 4px 10px; border-radius: 6px;"
        )

        # Controles de Fecha
        btn_style = """
            QPushButton {
                background-color: #F8FAFC; color: #334155; border: 1px solid #CBD5E1;
                border-radius: 6px; padding: 4px 10px; font-weight: bold; font-size: 12px;
            }
            QPushButton:hover { background-color: #E2E8F0; }
        """
        self.btn_ayer = QPushButton("◀ Ayer")
        self.btn_ayer.setStyleSheet(btn_style)
        self.btn_ayer.clicked.connect(self._ir_ayer)

        self.btn_hoy = QPushButton("Hoy")
        self.btn_hoy.setStyleSheet(btn_style)
        self.btn_hoy.clicked.connect(self._ir_hoy)

        self.date_picker = QDateEdit(QDate.currentDate())
        self.date_picker.setCalendarPopup(True)
        self.date_picker.setDisplayFormat("yyyy-MM-dd")
        self.date_picker.setFixedWidth(115)
        self.date_picker.setStyleSheet("""
            QDateEdit {
                background-color: #FFFFFF; color: #0F172A; border: 1px solid #94A3B8;
                border-radius: 6px; padding: 4px 8px; font-weight: bold; font-size: 12px;
            }
        """)
        self.date_picker.dateChanged.connect(self._on_date_changed)

        self.lbl_ultima_act = QLabel("Última Actualización: --/--/---- --:--:--")
        self.lbl_ultima_act.setFont(QFont("Segoe UI", 10))
        self.lbl_ultima_act.setStyleSheet("color: #64748B;")

        self.btn_sync_sap = QPushButton("🔄 Actualizar SAP (249/VT16/389)")
        self.btn_sync_sap.setStyleSheet("""
            QPushButton {
                background-color: #0F766E; color: white; border: none;
                border-radius: 6px; padding: 6px 12px; font-weight: bold; font-size: 12px;
            }
            QPushButton:hover { background-color: #115E59; }
        """)
        self.btn_sync_sap.clicked.connect(lambda: self.parent_win._robot_bascula(forzar_descargas=True))

        #header_layout.addWidget(self.lbl_titulo_planta)
        header_layout.addWidget(self.cmb_planta_seleccionada)
        header_layout.addWidget(self.lbl_fecha_larga)
        header_layout.addStretch()
        header_layout.addWidget(self.lbl_ultima_act)
        header_layout.addWidget(self.btn_ayer)
        header_layout.addWidget(self.btn_hoy)
        header_layout.addWidget(self.date_picker)
        header_layout.addWidget(self.btn_sync_sap)


        root_layout.addWidget(frm_dash_header)

        # ------------------------------------------------------------------
        # 2. CUERPO PRINCIPAL EN 3 COLUMNAS PROPORCIONALES (ESTILO DASHBOARD)
        # ------------------------------------------------------------------
        body_layout = QHBoxLayout()
        body_layout.setSpacing(8)

        # ==================================================================
        # COLUMNA IZQUIERDA (stretch=2): KPIs GLOBALES, ARRIBOS Y MODALIDAD
        # ==================================================================
        col_izq = QVBoxLayout()
        col_izq.setSpacing(8)

        # Card A: KPI Principal Total Cargado vs Oferta Planta
        frm_kpi_carga = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        lay_kpi_carga = QVBoxLayout(frm_kpi_carga)
        lay_kpi_carga.setContentsMargins(12, 10, 12, 10)
        lay_kpi_carga.setSpacing(4)

        lbl_hdr_carga = QLabel("RESUMEN DE SALIDAS VS OFERTA PLANTA")
        lbl_hdr_carga.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        lbl_hdr_carga.setStyleSheet("color: #64748B; letter-spacing: 0.5px;")
        lay_kpi_carga.addWidget(lbl_hdr_carga)

        fila_big = QHBoxLayout()
        self.lbl_total_cargado = QLabel("0 ton")
        self.lbl_total_cargado.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        self.lbl_total_cargado.setStyleSheet("color: #0F766E;")

        self.lbl_pct_cumplimiento = QLabel("0%")
        self.lbl_pct_cumplimiento.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_pct_cumplimiento.setFixedWidth(75)
        self.lbl_pct_cumplimiento.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        self.lbl_pct_cumplimiento.setStyleSheet(
            "background-color: #DCFCE7; color: #166534; border-radius: 6px; padding: 4px;"
        )
        fila_big.addWidget(self.lbl_total_cargado)
        fila_big.addStretch()
        fila_big.addWidget(self.lbl_pct_cumplimiento)
        lay_kpi_carga.addLayout(fila_big)

        self.bar_cumplimiento = QProgressBar()
        self.bar_cumplimiento.setRange(0, 100)
        self.bar_cumplimiento.setValue(0)
        self.bar_cumplimiento.setTextVisible(False)
        self.bar_cumplimiento.setFixedHeight(8)
        self.bar_cumplimiento.setStyleSheet("""
            QProgressBar { background-color: #E2E8F0; border-radius: 4px; border: none; }
            QProgressBar::chunk { background-color: #0D9488; border-radius: 4px; }
        """)
        lay_kpi_carga.addWidget(self.bar_cumplimiento)

        grid_meta = QGridLayout()
        grid_meta.setVerticalSpacing(4)
        grid_meta.setHorizontalSpacing(8)
        self.lbl_oferta_planta = self._agregar_par_metrica(grid_meta, 0, "Oferta Planta:", "0.00", "#1E293B", bold=True)
        self.lbl_tendencia_dia = self._agregar_par_metrica(grid_meta, 1, "Tendencia Cierre:", "0.00", "#B91C1C", bold=True)
        self.lbl_turnos_op = self._agregar_par_metrica(grid_meta, 2, "Turnos Operativos:", "3", "#475569", bold=False)
        lay_kpi_carga.addLayout(grid_meta)

        col_izq.addWidget(frm_kpi_carga)

        # Card B: Estado de Arribos y Patio (ZSDMX389 + 249)
        frm_arribos = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        lay_arribos = QVBoxLayout(frm_arribos)
        lay_arribos.setContentsMargins(12, 10, 12, 10)
        lay_arribos.setSpacing(4)

        lbl_hdr_arr = QLabel("BALANCE DE ARRIBOS")
        lbl_hdr_arr.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        lbl_hdr_arr.setStyleSheet("color: #64748B;")
        lay_arribos.addWidget(lbl_hdr_arr)

        grid_arr = QGridLayout()
        grid_arr.setVerticalSpacing(4)
        self.lbl_arribo_mas_1d = self._agregar_par_metrica(grid_arr, 0, "Arribo Pend con más de 1 día:", "0", "#64748B")
        self.lbl_arribo_hoy = self._agregar_par_metrica(grid_arr, 1, "Arribo de hoy:", "0", "#64748B")
        self.lbl_total_arribado = self._agregar_par_metrica(grid_arr, 2, "Total Arribado:", "0", "#0F172A", bold=True)
        self.lbl_total_por_cargar = self._agregar_par_metrica(grid_arr, 3, "Total Por Cargar (Patio):", "0", "#DC2626", bold=True)
        lay_arribos.addLayout(grid_arr)

        col_izq.addWidget(frm_arribos)

        # Card C: Salidas Por Modalidad & Mix Prod Entregado
        frm_modalidad = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        lay_mod = QVBoxLayout(frm_modalidad)
        lay_mod.setContentsMargins(12, 10, 12, 10)
        lay_mod.setSpacing(6)

        lbl_hdr_mod = QLabel("SALIDAS POR MODALIDAD")
        lbl_hdr_mod.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_hdr_mod.setStyleSheet(
            "background-color: #334E68; color: white; padding: 4px 8px; border-radius: 4px;"
        )
        lay_mod.addWidget(lbl_hdr_mod)

        grid_mod = QGridLayout()
        grid_mod.setVerticalSpacing(4)
        self.lbl_mod_ent_txt, self.lbl_mod_ent_val = self._agregar_par_dinamico(grid_mod, 0, "Entregado (0%)", "0")
        self.lbl_mod_ret_txt, self.lbl_mod_ret_val = self._agregar_par_dinamico(grid_mod, 1, "Retirado (0%)", "0")
        self.lbl_mod_aut_txt, self.lbl_mod_aut_val = self._agregar_par_dinamico(grid_mod, 2, "Autoflete (0%)", "0")
        lay_mod.addLayout(grid_mod)

        lbl_hdr_mix_ent = QLabel("SALIDAS MIX PROD. ENTREGADO")
        lbl_hdr_mix_ent.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        lbl_hdr_mix_ent.setStyleSheet(
            "background-color: #D9E2EC; color: #102A43; padding: 4px 8px; border-radius: 4px;"
        )
        lay_mod.addWidget(lbl_hdr_mix_ent)

        grid_mix_ent = QGridLayout()
        grid_mix_ent.setVerticalSpacing(4)
        self.lbl_ent_gra_txt, self.lbl_ent_gra_val = self._agregar_par_dinamico(grid_mix_ent, 0, "granel (0%)", "0")
        self.lbl_ent_env_txt, self.lbl_ent_env_val = self._agregar_par_dinamico(grid_mix_ent, 1, "envasado (0%)", "0")
        lay_mod.addLayout(grid_mix_ent)
        lay_mod.addStretch()

        col_izq.addWidget(frm_modalidad, stretch=1)
        body_layout.addLayout(col_izq, stretch=2)

        # ==================================================================
        # COLUMNA CENTRAL Y DERECHA (stretch=6): SELECTORES + GRÁFICOS + PRODUCTOS
        # ==================================================================
        col_der = QVBoxLayout()
        col_der.setSpacing(8)

        # --- BARRA DE SELECTORES TIPO POWER BI (TIPO PRODUCTO + TURNO + CENTRO) ---
        frm_filtros_dash = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        frm_filtros_dash.setFixedHeight(48)
        lay_filtros = QHBoxLayout(frm_filtros_dash)
        lay_filtros.setContentsMargins(12, 6, 12, 6)
        lay_filtros.setSpacing(10)

        pill_style = """
            QPushButton {
                background-color: #F8FAFC; color: #334155; border: 1px solid #CBD5E1;
                border-radius: 6px; padding: 4px 10px; font-weight: bold; font-size: 11px;
            }
            QPushButton:hover { background-color: #E2E8F0; }
            QPushButton:checked {
                background-color: #0F766E; color: #FFFFFF; border: 1px solid #0F766E;
            }
        """

        # 1. Selector de Tipo de Producto (Ambos, Envasado, Granel)
        lbl_fil_tipo = QLabel("Producto:")
        lbl_fil_tipo.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_fil_tipo.setStyleSheet("color: #475569;")
        lay_filtros.addWidget(lbl_fil_tipo)

        self.grp_filtro_tipo = QButtonGroup(self)
        self.grp_filtro_tipo.setExclusive(True)
        for idx_btn, (etq, val) in enumerate([("Ambos", "ambos"), ("Envasado", "envasado"), ("Granel", "granel")]):
            btn = QPushButton(etq)
            btn.setCheckable(True)
            btn.setProperty("filtro_val", val)
            btn.setStyleSheet(pill_style)
            if idx_btn == 0:
                btn.setChecked(True)
            self.grp_filtro_tipo.addButton(btn)
            lay_filtros.addWidget(btn)
        self.grp_filtro_tipo.buttonClicked.connect(self._on_filtros_dashboard_changed)

        frm_sep_filtros = QFrame()
        frm_sep_filtros.setFrameShape(QFrame.Shape.VLine)
        frm_sep_filtros.setStyleSheet("color: #CBD5E1;")
        lay_filtros.addWidget(frm_sep_filtros)

        # 2. Selector de Turno (Todos, 1er turno, 2do turno, 3er turno)
        lbl_fil_turno = QLabel("Turno:")
        lbl_fil_turno.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_fil_turno.setStyleSheet("color: #475569;")
        lay_filtros.addWidget(lbl_fil_turno)

        self.grp_filtro_turno = QButtonGroup(self)
        self.grp_filtro_turno.setExclusive(True)
        opciones_turno = [
            ("Todos", "todos"),
            ("1er Turno", "1er turno"),
            ("2do Turno", "2do turno"),
            ("3er Turno", "3er turno"),
        ]
        for idx_btn, (etq, val) in enumerate(opciones_turno):
            btn = QPushButton(etq)
            btn.setCheckable(True)
            btn.setProperty("filtro_val", val)
            btn.setStyleSheet(pill_style)
            if idx_btn == 0:
                btn.setChecked(True)
            self.grp_filtro_turno.addButton(btn)
            lay_filtros.addWidget(btn)
        self.grp_filtro_turno.buttonClicked.connect(self._on_filtros_dashboard_changed)

        # 3. Selector de Centro (solo visible en plantas multicentro como Tula MX47/MX57)
        self.widget_filtro_centro = QWidget()
        self.widget_filtro_centro.setStyleSheet("background: transparent; border: none;")
        self.lay_filtro_centro = QHBoxLayout(self.widget_filtro_centro)
        self.lay_filtro_centro.setContentsMargins(0, 0, 0, 0)
        self.lay_filtro_centro.setSpacing(6)
        self._pill_style_filtros = pill_style
        self.grp_filtro_centro = QButtonGroup(self)
        self.grp_filtro_centro.setExclusive(True)
        self.grp_filtro_centro.buttonClicked.connect(self._on_filtros_dashboard_changed)
        lay_filtros.addWidget(self.widget_filtro_centro)
        lay_filtros.addStretch()

        self._reconstruir_selector_centros()
        col_der.addWidget(frm_filtros_dash)

        # --- MITAD SUPERIOR: GRÁFICOS DE BARRAS SOBREPUESTAS (ENVASADO Y GRANEL) ---
        charts_layout = QHBoxLayout()
        charts_layout.setSpacing(8)

        self.grafico_envasado = GraficoBarraSobrepuestaWidget("Salidas Envasado", self)
        self.grafico_granel = GraficoBarraSobrepuestaWidget("Salidas Granel", self)

        charts_layout.addWidget(self.grafico_envasado, stretch=1)
        charts_layout.addWidget(self.grafico_granel, stretch=1)
        col_der.addLayout(charts_layout, stretch=5)

        # --- MITAD INFERIOR: SALIDA POR PRODUCTO (envasado Y granel/BIG BAG) ---
        bot_tables_layout = QHBoxLayout()
        bot_tables_layout.setSpacing(8)

        self.frm_prod_env, self.tbl_prod_env = self._crear_frm_bloque_productos(
            bot_tables_layout,
            titulo="Salida Por Producto — envasado",
        )
        self.frm_prod_gra, self.tbl_prod_gra = self._crear_frm_bloque_productos(
            bot_tables_layout,
            titulo="Salida Por Producto — granel y Big Bag",
        )

        col_der.addLayout(bot_tables_layout, stretch=6)
        body_layout.addLayout(col_der, stretch=6)

        root_layout.addLayout(body_layout, stretch=1)

    def _agregar_par_metrica(self, grid: QGridLayout, fila: int, etiqueta: str, valor_ini: str, color_val: str, bold: bool = False) -> QLabel:
        lbl_k = QLabel(etiqueta)
        lbl_k.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold if bold else QFont.Weight.Normal))
        lbl_k.setStyleSheet("color: #475569;")

        lbl_v = QLabel(valor_ini)
        lbl_v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lbl_v.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold if bold else QFont.Weight.Normal))
        lbl_v.setStyleSheet(f"color: {color_val};")

        grid.addWidget(lbl_k, fila, 0)
        grid.addWidget(lbl_v, fila, 1)
        return lbl_v

    def _agregar_par_dinamico(self, grid: QGridLayout, fila: int, etiqueta: str, valor_ini: str):
        lbl_k = QLabel(etiqueta)
        lbl_k.setFont(QFont("Segoe UI", 10))
        lbl_k.setStyleSheet("color: #334155;")

        lbl_v = QLabel(valor_ini)
        lbl_v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lbl_v.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_v.setStyleSheet("color: #0F172A;")

        grid.addWidget(lbl_k, fila, 0)
        grid.addWidget(lbl_v, fila, 1)
        return lbl_k, lbl_v

    def _crear_frm_bloque_mix(self, parent_layout: QVBoxLayout, titulo: str, bg_header: str, fg_header: str) -> QTableWidget:
        frm_bloque_mix = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        lay = QVBoxLayout(frm_bloque_mix)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(2)

        lbl = QLabel(titulo)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl.setStyleSheet(
            f"background-color: {bg_header}; color: {fg_header}; padding: 4px; border-radius: 4px;"
        )
        lay.addWidget(lbl)

        tbl = self._crear_tabla_compacta(["Gpo Mat", "Salidas", "Objetivo", "Cump", "Tend"], 3)
        tbl.setFixedHeight(104)
        lay.addWidget(tbl)
        parent_layout.addWidget(frm_bloque_mix)
        return tbl

    def _crear_frm_bloque_productos(self, parent_layout: QHBoxLayout, titulo: str):
        frm_bloque_prod = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        lay = QVBoxLayout(frm_bloque_prod)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)

        lbl = QLabel(titulo)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl.setStyleSheet(
            "background-color: #336B78; color: #FFFFFF; padding: 5px; border-radius: 4px;"
        )
        lay.addWidget(lbl)

        tbl = self._crear_tabla_compacta(["Producto", "Cargado", "Obj", "% Cump", "Por Cargar"], 0)
        lay.addWidget(tbl)
        parent_layout.addWidget(frm_bloque_prod, stretch=1)
        return frm_bloque_prod, tbl

    def _ir_ayer(self):
        ayer = QDate.currentDate().addDays(-1)
        self.date_picker.setDate(ayer)

    def _ir_hoy(self):
        hoy = QDate.currentDate()
        self.date_picker.setDate(hoy)

    def _on_date_changed(self, qdate: QDate):
        fecha_str = qdate.toString("yyyy-MM-dd")
        self.parent_win.cargar_df_249(fecha_str=fecha_str)

    def _reconstruir_selector_centros(self):
        """Crea o esconde los botones de Centro según si la planta tiene más de un centro (ej. Tula MX47/MX57)."""
        for btn in list(self.grp_filtro_centro.buttons()):
            self.grp_filtro_centro.removeButton(btn)
        while self.lay_filtro_centro.count():
            item = self.lay_filtro_centro.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        if len(self.codigos_sap) > 1:
            frm_sep_centro = QFrame()
            frm_sep_centro.setFrameShape(QFrame.Shape.VLine)
            frm_sep_centro.setStyleSheet("color: #CBD5E1;")
            self.lay_filtro_centro.addWidget(frm_sep_centro)

            lbl_c = QLabel("Centro:")
            lbl_c.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            lbl_c.setStyleSheet("color: #475569;")
            self.lay_filtro_centro.addWidget(lbl_c)

            opciones_ce = [("Todos", "todos")] + [(str(c).strip().upper(), str(c).strip().upper()) for c in self.codigos_sap]
            for idx_btn, (etq, val) in enumerate(opciones_ce):
                btn = QPushButton(etq)
                btn.setCheckable(True)
                btn.setProperty("filtro_val", val)
                btn.setStyleSheet(self._pill_style_filtros)
                if idx_btn == 0:
                    btn.setChecked(True)
                self.grp_filtro_centro.addButton(btn)
                self.lay_filtro_centro.addWidget(btn)
            self.widget_filtro_centro.setVisible(True)
        else:
            self.widget_filtro_centro.setVisible(False)

    def obtener_filtros_activos(self) -> dict:
        btn_tipo = self.grp_filtro_tipo.checkedButton()
        btn_turno = self.grp_filtro_turno.checkedButton()
        btn_centro = self.grp_filtro_centro.checkedButton()
        return {
            "tipo_producto": str(btn_tipo.property("filtro_val")) if btn_tipo else "ambos",
            "turno": str(btn_turno.property("filtro_val")) if btn_turno else "todos",
            "centro": str(btn_centro.property("filtro_val")) if btn_centro else "todos",
        }

    def _on_filtros_dashboard_changed(self):
        """Aplica al instante los selectores (Producto / Turno / Centro) sobre los gráficos y tablas de producto."""
        self.parent_win.actualizar_metricas_dashboard_desde_filtros()

    def _on_planta_dashboard_changed(self):
        """Actualiza solo el Dashboard 249 al cambiar de planta en cmb_planta_seleccionada."""
        data = self.cmb_planta_seleccionada.currentData()
        if not isinstance(data, dict):
            return
        self.nombre_planta = data.get("nombre_planta", self.nombre_planta)
        self.codigos_sap = list(data.get("codigos", []))

        self._reconstruir_selector_centros()
        self.parent_win.cargar_df_249()

    def obtener_fecha_seleccionada_str(self) -> str:
        return self.date_picker.date().toString("yyyy-MM-dd")

    def _poblar_tabla_mix(self, tbl: QTableWidget, sal_gra: float, obj_gra: float, sal_env: float, obj_env: float, factor_tend: float):
        filas_datos = [
            ("granel", sal_gra, obj_gra, False),
            ("envasado", sal_env, obj_env, False),
            ("Total", sal_gra + sal_env, obj_gra + obj_env, True),
        ]
        for r_idx, (etiqueta, sal, obj, es_total) in enumerate(filas_datos):
            cump = (sal / obj * 100.0) if obj > 0 else 0.0
            tend = sal * factor_tend
            textos = [
                etiqueta,
                f"{sal:,.0f}",
                f"{obj:,.0f}" if obj > 0 else "-",
                f"{cump:.0f}%" if obj > 0 else "-",
                f"{tend:,.0f}",
            ]
            for c_idx, txt in enumerate(textos):
                item = QTableWidgetItem(txt)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                    if c_idx == 0
                    else Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
                if es_total:
                    f = QFont("Segoe UI", 10, QFont.Weight.Bold)
                    item.setFont(f)
                    item.setBackground(QColor("#F8FAFC"))
                tbl.setItem(r_idx, c_idx, item)
            tbl.setRowHeight(r_idx, 24)

    def _poblar_tabla_productos(self, tbl: QTableWidget, lista_filas: list):
        tbl.setRowCount(len(lista_filas))
        for r_idx, fila in enumerate(lista_filas):
            prod = fila["producto"]
            cargado = fila["cargado"]
            obj = fila["obj"]
            por_cargar = fila["por_cargar"]
            es_total = fila.get("es_total", False)

            cump = (cargado / obj * 100.0) if obj > 0 else None
            cump_str = f"{cump:.0f}%" if cump is not None else ""
            obj_str = f"{obj:,.0f}" if obj > 0 else ""

            vals = [
                prod,
                f"{cargado:,.0f}",
                obj_str,
                cump_str,
                f"{por_cargar:,.0f}",
            ]
            for c_idx, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                if c_idx == 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                if es_total:
                    item.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                    item.setBackground(QColor("#F1F5F9"))
                else:
                    if c_idx == 0:
                        item.setBackground(QColor("#F8FAFC"))
                        item.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))

                # Color condicional en columna % Cump (c_idx == 3)
                if c_idx == 3 and cump is not None:
                    item.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                    if cump >= 80:
                        item.setBackground(QColor("#86EFAC"))
                        item.setForeground(QColor("#14532D"))
                    elif cump >= 55:
                        item.setBackground(QColor("#FDE68A"))
                        item.setForeground(QColor("#713F12"))
                    else:
                        item.setBackground(QColor("#FECACA"))
                        item.setForeground(QColor("#7F1D1D"))

                # Color rojo en columna Por Cargar (c_idx == 4)
                if c_idx == 4:
                    item.setForeground(QColor("#B91C1C"))
                    item.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))

                tbl.setItem(r_idx, c_idx, item)
            tbl.setRowHeight(r_idx, 23)

    def renderizar_metricas(self, m: dict):
        """Actualiza todos los componentes visuales del Dashboard con el diccionario calculado."""
        fecha_dt = m["fecha_dt"]
        self.lbl_fecha_larga.setText(formatear_fecha_larga_es(fecha_dt))
        self.lbl_ultima_act.setText(f"Última Actualización: {m['ultima_actualizacion']}")

        # 1. KPIs Globales
        tot_cargado = m["total_cargado"]
        oferta = m["oferta_planta"]
        cump_global = (tot_cargado / oferta * 100.0) if oferta > 0 else 0.0
        tend_global = m["tendencia_global"]

        tot_cargado_fmt = f"{tot_cargado:,.3f}".rstrip("0").rstrip(".")
        self.lbl_total_cargado.setText(f"{tot_cargado_fmt} ton")
        self.lbl_pct_cumplimiento.setText(f"{cump_global:.0f}%")
        self.bar_cumplimiento.setValue(min(100, max(0, int(round(cump_global)))))

        sem_of = m.get("semana_oferta")
        suf_sem = f" (Sem {sem_of})" if sem_of is not None else ""
        self.lbl_oferta_planta.setText(f"{oferta:,.0f} ton{suf_sem}")
        flecha = "↗" if tend_global >= oferta else "↘"
        color_tend = "#15803D" if tend_global >= oferta else "#DC2626"
        self.lbl_tendencia_dia.setText(f"{flecha} {tend_global:,.0f} ton")
        self.lbl_tendencia_dia.setStyleSheet(f"color: {color_tend}; font-weight: bold;")
        self.lbl_turnos_op.setText(f"{m['turnos_operativos']:.0f}")

        # 2. Arribos y Patio
        self.lbl_arribo_mas_1d.setText(f"{m['arribo_mas_1d']:,.0f}")
        self.lbl_arribo_hoy.setText(f"{m['arribo_hoy']:,.0f}")
        self.lbl_total_arribado.setText(f"{m['total_arribado']:,.0f}")
        self.lbl_total_por_cargar.setText(f"{m['total_por_cargar']:,.0f}")

        # 3. Modalidad y Mix Entregado
        mod = m["modalidad"]
        tot_mod = max(tot_cargado, 0.001)
        self.lbl_mod_ent_txt.setText(f"Entregado ({mod['ENTREGADO'] / tot_mod * 100:.0f}%)")
        self.lbl_mod_ent_val.setText(f"{mod['ENTREGADO']:,.0f}")
        self.lbl_mod_ret_txt.setText(f"Retirado ({mod['RETIRADO'] / tot_mod * 100:.0f}%)")
        self.lbl_mod_ret_val.setText(f"{mod['RETIRADO']:,.0f}")
        self.lbl_mod_aut_txt.setText(f"Autoflete ({mod['AUTOFLETE'] / tot_mod * 100:.0f}%)")
        self.lbl_mod_aut_val.setText(f"{mod['AUTOFLETE']:,.0f}")

        mix_ent = m["mix_entregado"]
        tot_ent = max(mix_ent["granel"] + mix_ent["envasado"], 0.001)
        self.lbl_ent_gra_txt.setText(f"granel ({mix_ent['granel'] / tot_ent * 100:.0f}%)")
        self.lbl_ent_gra_val.setText(f"{mix_ent['granel']:,.0f}")
        self.lbl_ent_env_txt.setText(f"envasado ({mix_ent['envasado'] / tot_ent * 100:.0f}%)")
        self.lbl_ent_env_val.setText(f"{mix_ent['envasado']:,.0f}")

        # 4. Gráficos de Barras Sobrepuestas (Salidas vs Oferta Planta) según selectores
        filtros = m.get("filtros", {"tipo_producto": "ambos", "turno": "todos", "centro": "todos"})
        tipo_sel = filtros.get("tipo_producto", "ambos")
        subtitulo_graf = m.get("subtitulo_graficos", "")
        graf = m.get("graficos", {})
        g_gra = graf.get("granel", {"salidas": 0.0, "objetivo": 0.0, "tendencia": 0.0})
        g_env = graf.get("envasado", {"salidas": 0.0, "objetivo": 0.0, "tendencia": 0.0})

        self.grafico_granel.actualizar_datos(
            objetivo=g_gra["objetivo"],
            salidas=g_gra["salidas"],
            tendencia=g_gra["tendencia"],
            subtitulo=subtitulo_graf,
        )
        self.grafico_envasado.actualizar_datos(
            objetivo=g_env["objetivo"],
            salidas=g_env["salidas"],
            tendencia=g_env["tendencia"],
            subtitulo=subtitulo_graf,
        )

        mostrar_gra = tipo_sel in ("ambos", "granel")
        mostrar_env = tipo_sel in ("ambos", "envasado")
        self.grafico_granel.setVisible(mostrar_gra)
        self.grafico_envasado.setVisible(mostrar_env)

        # 5. Tablas de Productos (ordenadas de mayor a menor por Cargado y filtradas por selectores)
        self.frm_prod_env.setVisible(mostrar_env)
        self.frm_prod_gra.setVisible(mostrar_gra)
        self._poblar_tabla_productos(self.tbl_prod_env, m["filas_productos_envasado"])
        self._poblar_tabla_productos(self.tbl_prod_gra, m["filas_productos_granel"])


# ==============================================================================
# VENTANA PRINCIPAL DE OPERACIÓN
# ==============================================================================
class VentanaBasculaMain(QMainWindow):
    def __init__(self, session_data: SessionData):
        super().__init__()
        self.sap_manager = SAPManager()
        self.manager_descargas = DescargasManager(sap_manager=self.sap_manager)

        self.session_data = session_data
        self.nombre_planta = session_data.planta_gui_nombre # <--
        self.codigos_sap = session_data.planta_gui_codigos # <--
        
        # --- CONFIGURACIÓN DINÁMICA DE VISTAS ---
        if "Tula" in self.nombre_planta:
            self.vistas_config = [
                {"nombre": "granel - LÍNEA 1 (MX47)",   "gpo": "granel",   "ce": "MX47", "filtro_mat": ""},
                {"nombre": "granel - LÍNEA 2 (MX57)",   "gpo": "granel",   "ce": "MX57", "filtro_mat": ""},
                {"nombre": "envasado - LÍNEA 2 (MX57) FORTALEZA", "gpo": "envasado", "ce": "MX57", "filtro_mat": "FORTALEZA"},
                {"nombre": "envasado - LÍNEA 2 (MX57) MORTEROS",  "gpo": "envasado", "ce": "MX57", "filtro_mat": "MORTERO"},
                {"nombre": "envasado - LÍNEA 2 (MX57) BIG BAG",   "gpo": "envasado", "ce": "MX57", "filtro_mat": "BIG BAG"},
                {"nombre": "envasado - LÍNEA 1 (MX47) MAGNOS",    "gpo": "envasado", "ce": "MX47", "filtro_mat": "MAGNO"},
                {"nombre": "envasado - LÍNEA 1 (MX47) BLANCOS",   "gpo": "envasado", "ce": "MX47", "filtro_mat": "BCO"},
                {"nombre": "DASHBOARD SALIDAS",             "gpo": "DASHBOARD","ce": "",     "filtro_mat": ""},
            ]
        else:
            self.vistas_config = [
                {"nombre": "granel",                  "gpo": "granel",    "ce": "", "filtro_mat": ""},
                {"nombre": "envasado",                "gpo": "envasado",  "ce": "", "filtro_mat": ""},
                {"nombre": "DASHBOARD SALIDAS", "gpo": "DASHBOARD", "ce": "", "filtro_mat": ""},
            ]

        
        # Estado
        self.indice_vista_actual = 0
        self.datos_totales = [] # Aquí vivirá la "Base de Datos" temporal (ZSDMX389)
        self.df_249 = pd.DataFrame() # DataFrame filtrado de salidas reales (249.parquet)
        self._auto_fecha_249_aplicada = False
        self._evaluando_llamado_automatico = False
        self._cache_oferta_parquet = {"ruta": None, "mtime": None, "df": None}
        
        # UI Config
        self.setWindowTitle(f"Control de Báscula - {session_data.planta_gui_nombre}")
        self.setGeometry(100, 100, 1200, 700)
        self.setMinimumSize(1024, 700) # Un tamaño base seguro por si el usuario restaura la ventana
        self.setStyleSheet("background-color: #FFFFFF;")

        # Atajo de teclado F5 para cambiar vista y F1 para alternar Dashboard
        self.shortcut_f5 = QShortcut(QKeySequence("F5"), self)
        self.shortcut_f5.activated.connect(self.cambiar_vista)

        self.shortcut_f1 = QShortcut(QKeySequence("F1"), self)
        self.shortcut_f1.activated.connect(self.alternar_vista_dashboard)

        # ====================================================================
        # CONFIGURACIÓN HOMOLOGADA DEL ÍCONO (HEREDADA DE gui_selector_planta)
        configurar_icono_app(self)

        # Layout Principal
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        self.main_layout = QVBoxLayout(central_widget)
        self.main_layout.setContentsMargins(10, 10, 10, 10)
        self.main_layout.setSpacing(10)

        # ---------------------------------------------------------
        # 1/3 SUPERIOR: PANEL DE CONTROL Y KPI
        # ---------------------------------------------------------
        self.frm_top = QFrame()
        self.frm_top.setStyleSheet("background-color: white; border-radius: 10px; border: none;")
        self.frm_top.setFixedHeight(280) # Aproximadamente 1/3 de pantalla FHD
        top_layout = QHBoxLayout(self.frm_top)
        
        # A. Info de Vista Actual (Izquierda)
        layout_info = QVBoxLayout()
        self.lbl_vista_titulo = QLabel("CARGANDO...")
        self.lbl_vista_titulo.setFont(QFont("Arial Black", 26, QFont.Weight.Bold))
        self.lbl_vista_titulo.setStyleSheet("color: #008080; padding: 2px 8px;")
        
        self.lbl_total_un_pend = QLabel("Unidades Pendientes: 0")
        self.lbl_total_un_pend.setFont(QFont("Arial", 16, QFont.Weight.Bold))
        self.lbl_total_un_pend.setStyleSheet("color: #1E293B; padding: 4px 10px;")
        
        self.lbl_total_ton_pend = QLabel("Toneladas Pendientes: 0 ton")
        self.lbl_total_ton_pend.setFont(QFont("Arial", 16, QFont.Weight.Bold))
        self.lbl_total_ton_pend.setStyleSheet("color: #D35400; padding: 4px 10px;") # Color óxido para resaltar

        fila_kpis_pend = QHBoxLayout()
        fila_kpis_pend.setSpacing(10)
        fila_kpis_pend.addWidget(self.lbl_total_un_pend, stretch=1)
        fila_kpis_pend.addWidget(self.lbl_total_ton_pend, stretch=1)
        
        layout_info.addWidget(self.lbl_vista_titulo)
        layout_info.addLayout(fila_kpis_pend)

        # Panel de Capacidad por Punto de Carga (3 labels por línea)
        self.frm_capacidad_lineas = QFrame()
        self.frm_capacidad_lineas.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border: none; border-radius: 8px; }"
        )
        self.layout_capacidad_lineas = QHBoxLayout(self.frm_capacidad_lineas)
        self.layout_capacidad_lineas.setContentsMargins(0, 0, 0, 0)
        self.layout_capacidad_lineas.setSpacing(10)
        layout_info.addWidget(self.frm_capacidad_lineas, stretch=1)
        
        # B. Botones de Acción (Derecha)
        layout_botones = QVBoxLayout()
        layout_botones.setSpacing(8)

        fila_botones_nav = QHBoxLayout()
        fila_botones_nav.setSpacing(8)

        # Botón Cambiar Vista
        self.btn_cambiar_vista = QPushButton("🔄 CAMBIAR VISTA (F5)")
        self.btn_cambiar_vista.setFixedHeight(65)
        self.btn_cambiar_vista.setFont(QFont("Arial", 12, QFont.Weight.Bold))
        self.btn_cambiar_vista.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_cambiar_vista.setStyleSheet("""
            QPushButton { background-color: #2C3E50; color: white; border-radius: 10px; padding: 0px 10px; }
            QPushButton:hover { background-color: #34495E; }
        """)
        self.btn_cambiar_vista.clicked.connect(self.cambiar_vista)

        # Botón Acceso Directo al Dashboard Salidas 249
        self.btn_ir_dashboard = QPushButton("📊 DASHBOARD SALIDAS (F1)")
        self.btn_ir_dashboard.setFixedHeight(65)
        self.btn_ir_dashboard.setFont(QFont("Arial", 12, QFont.Weight.Bold))
        self.btn_ir_dashboard.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_ir_dashboard.setStyleSheet("""
            QPushButton { background-color: #0F766E; color: white; border-radius: 10px; padding: 0px 14px; }
            QPushButton:hover { background-color: #115E59; }
        """)
        self.btn_ir_dashboard.clicked.connect(self.alternar_vista_dashboard)

        fila_botones_nav.addWidget(self.btn_cambiar_vista, stretch=1)
        fila_botones_nav.addWidget(self.btn_ir_dashboard, stretch=1)

        # Botón Nuevo Arribo (Pocket gui_arribo) + Toggle Modo Automático / Manual
        fila_arribo_modo = QHBoxLayout()
        fila_arribo_modo.setSpacing(8)

        self.btn_arribar_nvo = QPushButton("➕ NUEVO ARRIBO")
        self.btn_arribar_nvo.setFixedHeight(65)
        self.btn_arribar_nvo.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        self.btn_arribar_nvo.setStyleSheet("""
            QPushButton { background-color: #008080; color: white; border-radius: 10px; border: 2px solid #006666; }
            QPushButton:hover { background-color: #006666; }
            QPushButton:pressed { background-color: #004d4d; }
            QPushButton:disabled { background-color: #BDC3C7; color: #7F8C8D; border: 2px solid #A6ACAF; }
        """)
        self.btn_arribar_nvo.clicked.connect(self.accion_nuevo_arribo)

        # Toggle Button independiente por línea (Automático / Manual)
        self.btn_modo_automatico = QPushButton("Manual")
        self.btn_modo_automatico.setCheckable(True)
        self.btn_modo_automatico.setChecked(False)
        self.btn_modo_automatico.setFixedHeight(65)
        self.btn_modo_automatico.setFont(QFont("Arial", 13, QFont.Weight.Bold))
        self._actualizar_estilo_toggle(self.btn_modo_automatico, False)
        self.btn_modo_automatico.clicked.connect(self._on_toggle_modo_automatico_principal)

        fila_arribo_modo.addWidget(self.btn_arribar_nvo, stretch=1)
        fila_arribo_modo.addWidget(self.btn_modo_automatico, stretch=1)

        # Validación de permisos por usuario de Windows (environ)
        from catalogos import USUARIOS_AUTORIZADOS_ARRIBO
        usuario_windows = (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip().lower()
        if usuario_windows in USUARIOS_AUTORIZADOS_ARRIBO:
            self.btn_arribar_nvo.setEnabled(True)
            self.btn_arribar_nvo.setToolTip(f"Autorizado: {USUARIOS_AUTORIZADOS_ARRIBO[usuario_windows]} ({usuario_windows})")
        else:
            self.btn_arribar_nvo.setEnabled(False)
            self.btn_arribar_nvo.setToolTip(f"No disponible para el usuario actual ({usuario_windows})")

        # Fila 3 de botones (2 columnas x 3 filas = 6 botones): LLAMAR + ESTATUS WA
        fila_llamar_estatus = QHBoxLayout()
        fila_llamar_estatus.setSpacing(8)

        # Botón LLAMAR
        self.btn_llamar = QPushButton("📢 LLAMAR SELECCIONADOS")
        self.btn_llamar.setFixedHeight(80)
        self.btn_llamar.setFont(QFont("Arial", 13, QFont.Weight.Bold))
        self.btn_llamar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_llamar.setStyleSheet("""
            QPushButton { background-color: #27AE60; color: white; border-radius: 10px; border: 2px solid #1E8449; padding: 0px 8px; }
            QPushButton:hover { background-color: #2ECC71; }
            QPushButton:pressed { background-color: #1E8449; }
        """)
        self.btn_llamar.clicked.connect(lambda: self.accion_llamar_operadores())

        # Botón Copiar Resumen de Estatus para WhatsApp
        self.btn_estatus_msg = QPushButton("💬 ESTATUS WA")
        self.btn_estatus_msg.setFixedHeight(80)
        self.btn_estatus_msg.setFont(QFont("Arial", 13, QFont.Weight.Bold))
        self.btn_estatus_msg.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_estatus_msg.setStyleSheet("""
            QPushButton { background-color: #128C7E; color: white; border-radius: 10px; border: 2px solid #075E54; padding: 0px 8px; }
            QPushButton:hover { background-color: #16A085; }
            QPushButton:pressed { background-color: #075E54; }
        """)
        self.btn_estatus_msg.setToolTip("Copiar resumen de estatus de la fila seleccionada al portapapeles (WhatsApp)")
        self.btn_estatus_msg.clicked.connect(self.accion_copiar_mensaje_estatus)

        fila_llamar_estatus.addWidget(self.btn_llamar, stretch=1)
        fila_llamar_estatus.addWidget(self.btn_estatus_msg, stretch=1)

        layout_botones.addLayout(fila_botones_nav)
        layout_botones.addLayout(fila_arribo_modo)
        layout_botones.addLayout(fila_llamar_estatus)
        
        self.top_layout = top_layout
        self.top_layout.addLayout(layout_info, stretch=2)
        self.top_layout.addLayout(layout_botones, stretch=1)

        # ---------------------------------------------------------
        # 2/3 INFERIOR: CONTENEDOR APILADO (TABLA OPERADORES / DASHBOARD 249)
        # ---------------------------------------------------------
        self.tabla = QTableWidget()
        # Definimos las 13 columnas definitivas desde el inicio (Índices 0 al 12)
        self.columnas_tabla = [
            "sel", "estatus", "turno", "remision", "transporte",
            "material", "ton", "mod", "t un", "placas", 
            "operador", "destinatario", "estadia"
        ]
        self.tabla.setColumnCount(len(self.columnas_tabla))
        self.tabla.setHorizontalHeaderLabels(self.columnas_tabla)
        
        # Ajustamos al contenido las columnas de datos cortos
        columnas_autoajuste = [
            i for i, col_nom in enumerate(self.columnas_tabla)
            if col_nom not in ("material", "destinatario")
        ]
        for col in columnas_autoajuste:
            self.tabla.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
            
        # Dejamos que material y destinatario se estiren dinámicamente para llenar el monitor sin cortar la GUI
        self.tabla.horizontalHeader().setSectionResizeMode(
            self.columnas_tabla.index("material"), QHeaderView.ResizeMode.Stretch
        )
        self.tabla.horizontalHeader().setSectionResizeMode(
            self.columnas_tabla.index("destinatario"), QHeaderView.ResizeMode.Stretch
        )
        
        self.tabla.setStyleSheet("""
            QTableWidget { background-color: white; font-size: 14px; gridline-color: #ccc; }
            QHeaderView::section { background-color: #333; color: white; font-weight: bold; padding: 5px; }
            QCheckBox::indicator { width: 30px; height: 30px; }
        """)

        self.dashboard_widget = DashboardSalidasWidget(self)

        self.stack_central = QStackedWidget()
        self.stack_central.addWidget(self.tabla)            # Índice 0: Tabla Operativa Báscula
        self.stack_central.addWidget(self.dashboard_widget) # Índice 1: Dashboard Minimalista 249
        
        # Agregamos widgets al layout principal
        self.main_layout.addWidget(self.frm_top)
        self.main_layout.addWidget(self.stack_central, stretch=1)

        # ---------------------------------------------------------
        # INICIALIZACIÓN
        # ---------------------------------------------------------
        # Extraes de la sesión
        self.ruta_base_drive = self.session_data.ruta_base_drive

        # 2. Instanciar el manager de arribos
        self.arribos_manager = ArribosManager()

        # 3. Sincronización ligera inicial de parquets (389, vt16, 249 y oferta_planta)
        try:
            actualizar_parquet_zsdmx389(ruta_base_drive=self.ruta_base_drive)
            actualizar_parquet_vt16()
            actualizar_parquet_zsdmx249()
            obtener_oferta_plantas(ruta_base_drive=self.ruta_base_drive, limite_minutos=999)
        except Exception as e_pq_ini:
            print(f"⚠️ Aviso al sincronizar parquets en arranque: {e_pq_ini}")

        self.cargar_datos()
        self.actualizar_interfaz_vista()

         # 💻 KEEP-ALIVE WINDOWS: Evitamos que la gui entre en reposo
        evitar_bloqueo_windows()
        self.sap_manager.iniciar_keep_alive(intervalo_minutos=13)
        # No es necesario el keep alive, si estamos descargando el archivo cada 10 minutos
        
        # 4. Timer 
        # --- TEMPORIZADOR PARA ROBOT DESCARGA ZSDMX389, ZSDMX249 Y VT16 ---
        self.intervalo_robot_minutos = 10
        self.timer_robot_sap = QTimer(self)
        tiempo_robot_ms = self.intervalo_robot_minutos * 60 * 1000
        print(f"🤖 [SAP] Robot ZSDMX389 + ZSDMX249 + VT16 iniciado. Intervalo: {self.intervalo_robot_minutos} min")
        self.timer_robot_sap.start(tiempo_robot_ms)
        self.timer_robot_sap.timeout.connect(lambda: self._robot_bascula(forzar_descargas=False))
    
    # ==========================================================================
    # LÓGICA DE VISTAS
    # ==========================================================================
    
    def cambiar_vista(self):
        """Cicla entre las vistas configuradas en VISTAS_CONFIG."""
        self.indice_vista_actual = (self.indice_vista_actual + 1) % len(self.vistas_config)
        self.actualizar_interfaz_vista()

    def alternar_vista_dashboard(self):
        """Salta directamente a la vista Dashboard Salidas (249) o regresa a la primera vista operativa."""
        idx_dash = next(
            (i for i, v in enumerate(self.vistas_config) if v.get("gpo") == "DASHBOARD"),
            None,
        )
        if idx_dash is None:
            return
        if self.indice_vista_actual == idx_dash:
            self.indice_vista_actual = 0
        else:
            self.indice_vista_actual = idx_dash
        self.actualizar_interfaz_vista()

    def accion_nuevo_arribo(self):
        """
        Abre gui_arribo.py en modo satélite/pocket reutilizando los datos de planta
        de la sesión actual de Báscula. Al concluir el arribo, cierra la ventana
        y ejecuta cargar_datos() para reflejar el camión en la tabla.
        """
        from gui_arribo import AppWindow

        # Creamos una sesión limpia para el arribo pero heredando la planta y ruta activas en Báscula
        session_arribo = SessionData()
        session_arribo.planta_gui_nombre = self.session_data.planta_gui_nombre
        session_arribo.planta_gui_codigos = list(self.session_data.planta_gui_codigos)
        session_arribo.planta_gui_letra = getattr(self.session_data, "planta_gui_letra", "X")
        session_arribo.ruta_base_drive = self.session_data.ruta_base_drive

        self.ventana_arribo_pocket = AppWindow(session_config=session_arribo, modo_bascula=True)
        self.ventana_arribo_pocket.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.ventana_arribo_pocket.arribo_completado_signal.connect(self.cargar_datos)
        self.ventana_arribo_pocket.show()

    def actualizar_interfaz_vista(self):
        """Filtra los datos globales y repuebla la tabla o muestra el Dashboard minimalista según la vista actual."""
        config_actual = self.vistas_config[self.indice_vista_actual]
        nombre_vista = config_actual["nombre"]
        filtro_gpo = config_actual["gpo"]
        filtro_ce = config_actual["ce"]
        filtro_mat = config_actual.get("filtro_mat", "")

        self.lbl_vista_titulo.setText(f"VISTA: {nombre_vista}".upper())

        # --- MODO DASHBOARD SALIDAS (249) ---
        if filtro_gpo == "DASHBOARD":
            self.stack_central.setCurrentIndex(1)
            self.btn_cambiar_vista.setVisible(False)
            self.btn_arribar_nvo.setVisible(False)
            self.btn_modo_automatico.setVisible(False)
            self.btn_llamar.setVisible(False)
            self.btn_estatus_msg.setVisible(False)
            self.lbl_total_un_pend.setVisible(False)
            self.lbl_total_ton_pend.setVisible(False)
            self.frm_capacidad_lineas.setVisible(False)
            self.frm_top.setFixedHeight(90)
            self.lbl_vista_titulo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            self.btn_ir_dashboard.setText("🚛 VOLVER A TABLERO (F1)")
            self.btn_ir_dashboard.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.btn_ir_dashboard.setFixedWidth(self.btn_ir_dashboard.sizeHint().width() + 8)
            self.top_layout.setDirection(QHBoxLayout.Direction.LeftToRight)
            self.top_layout.setStretch(0, 1)
            self.top_layout.setStretch(1, 0)
            self.top_layout.activate()
            self.cargar_df_249()
            return

        # --- MODO TABLERO OPERATIVO DE BÁSCULA ---
        self.stack_central.setCurrentIndex(0)
        self.btn_cambiar_vista.setVisible(True)
        self.btn_arribar_nvo.setVisible(True)
        self.btn_modo_automatico.setVisible(True)
        self.btn_llamar.setVisible(True)
        self.btn_estatus_msg.setVisible(True)
        self.lbl_total_un_pend.setVisible(True)
        self.lbl_total_ton_pend.setVisible(True)
        self.frm_capacidad_lineas.setVisible(True)
        self.frm_top.setFixedHeight(280)
        self.btn_ir_dashboard.setMinimumWidth(0)
        self.btn_ir_dashboard.setMaximumWidth(16777215)
        self.btn_ir_dashboard.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_ir_dashboard.setText("📊 DASHBOARD SALIDAS (F1)")
        self.top_layout.setDirection(QHBoxLayout.Direction.LeftToRight)
        self.top_layout.setStretch(0, 2)
        self.top_layout.setStretch(1, 1)
        self.top_layout.activate()
        self._sincronizar_toggle_modo_automatico(filtro_gpo, filtro_ce)
        self._actualizar_panel_capacidad_lineas(filtro_gpo, filtro_ce)
        
        # Filtrado
        items_filtrados = []
        suma_toneladas = 0.0
        
        for x_remision in self.datos_totales:
            # 1. Filtro por Grupo de material (envasado o granel)
            if str(x_remision.get("gpo_material", "")).lower() != str(filtro_gpo).lower():
                continue

            # 2. Filtro por Centro de Expedición (Solo aplica si la vista tiene un "ce" específico como Tula)
            if filtro_ce != "" and x_remision.get("c_exp") != filtro_ce:
                continue

            # 3. Filtro por Familia de material (Solo si la vista lo requiere)
            if filtro_mat != "" and filtro_mat not in str(x_remision.get("material", "")): 
                continue

            # Si pasa todos los filtros, lo agregamos a la tabla
            items_filtrados.append(x_remision)
            suma_toneladas += float(x_remision.get("toneladas", 0.0))

        # Actualizar KPIs
        pendientes = len([
            x for x in items_filtrados
            if x.get("estatus") == CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"]
        ])
        self.lbl_total_un_pend.setText(f"Unidades Pendientes: {pendientes}")
        self.lbl_total_ton_pend.setText(f"Toneladas Pendientes: {suma_toneladas:.0f} ton")

        # ordenar array
        items_filtrados.sort(key=lambda x: str(x.get("transporte", "")))

        # Poblar Tabla
        self._llenar_tabla(items_filtrados)

    def _actualizar_estilo_toggle(self, boton: QPushButton, modo_automatico: bool, compacto: bool = False):
        """Aplica el estilo visual del Toggle Button según su estado (Automático / Manual)."""
        radio = "6px" if compacto else "10px"
        fuente = "font-size: 11px;" if compacto else ""
        if modo_automatico:
            boton.setText("🟢 Automático" if not compacto else "Auto")
            boton.setStyleSheet(
                f"QPushButton {{ background-color: #4C8991; color: white; border-radius: {radio}; "
                f"border: 2px solid #35666D; font-weight: bold; {fuente} }} "
                f"QPushButton:hover {{ background-color: #3D737A; }}"
            )
        else:
            boton.setText("⚪ Manual" if not compacto else "Manual")
            boton.setStyleSheet(
                f"QPushButton {{ background-color: #E2E8F0; color: #334155; border-radius: {radio}; "
                f"border: 2px solid #94A3B8; font-weight: bold; {fuente} }} "
                f"QPushButton:hover {{ background-color: #CBD5E1; }}"
            )

    def _sincronizar_toggle_modo_automatico(self, filtro_gpo: str, filtro_ce: str):
        """Sincroniza el estado visual del toggle principal con la(s) línea(s) de la vista activa."""
        lineas_vista = obtener_lineas_planta(self.nombre_planta, gpo=filtro_gpo, ce=filtro_ce)
        if not lineas_vista:
            self.btn_modo_automatico.setEnabled(False)
            self.btn_modo_automatico.blockSignals(True)
            self.btn_modo_automatico.setChecked(False)
            self._actualizar_estilo_toggle(self.btn_modo_automatico, False)
            self.btn_modo_automatico.blockSignals(False)
            self.btn_modo_automatico.setToolTip("Sin configuración de línea para esta vista.")
            return

        self.btn_modo_automatico.setEnabled(True)
        estado_activo = all(bool(linea.get("modo_automatico", False)) for linea in lineas_vista)
        nombres_lineas = ", ".join(linea.get("nombre", "Línea") for linea in lineas_vista)
        self.btn_modo_automatico.blockSignals(True)
        self.btn_modo_automatico.setChecked(estado_activo)
        self._actualizar_estilo_toggle(self.btn_modo_automatico, estado_activo)
        self.btn_modo_automatico.blockSignals(False)
        self.btn_modo_automatico.setToolTip(
            f"Modo de llamado para: {nombres_lineas} ({'Automático' if estado_activo else 'Manual'})"
        )

    def _on_toggle_modo_automatico_principal(self, activado: bool):
        """Actualiza modo_automatico para la(s) línea(s) de la vista actual y evalúa llamados si se activó."""
        config_actual = self.vistas_config[self.indice_vista_actual]
        filtro_gpo = config_actual.get("gpo", "")
        filtro_ce = config_actual.get("ce", "")
        lineas_vista = obtener_lineas_planta(self.nombre_planta, gpo=filtro_gpo, ce=filtro_ce)

        for config_linea in lineas_vista:
            config_linea["modo_automatico"] = bool(activado)

        self._sincronizar_toggle_modo_automatico(filtro_gpo, filtro_ce)
        self._actualizar_panel_capacidad_lineas(filtro_gpo, filtro_ce)

        if activado:
            self.evaluar_llamado_automatico()

    def _on_toggle_modo_linea_especifica(self, config_linea: dict, activado: bool):
        """Actualiza modo_automatico de una línea específica (útil en vistas multicarril como Vito Granel)."""
        config_linea["modo_automatico"] = bool(activado)
        config_actual = self.vistas_config[self.indice_vista_actual]
        self._sincronizar_toggle_modo_automatico(config_actual.get("gpo", ""), config_actual.get("ce", ""))
        self._actualizar_panel_capacidad_lineas(config_actual.get("gpo", ""), config_actual.get("ce", ""))

        if activado:
            self.evaluar_llamado_automatico()

    def _clave_orden_fifo_unidad(self, unidad_pendiente: dict) -> tuple:
        """
        Orden FIFO estricto para llamado automático:
        1. Respeta primero la columna 'turno' (con orden numérico natural).
        2. Si no tiene turno, respeta el orden ascendente de 'transporte'.
        """
        turno_texto = str(unidad_pendiente.get("turno", "")).strip()
        transporte_texto = str(unidad_pendiente.get("transporte", "")).strip()
        sin_turno = 0 if turno_texto else 1
        coincidencia_num = re.search(r"\d+", turno_texto)
        numero_turno = int(coincidencia_num.group()) if coincidencia_num else 0
        return (sin_turno, numero_turno, turno_texto.upper(), transporte_texto)

    def _calcular_ocupacion_linea(self, config_linea: dict) -> dict:
        """
        Calcula ocupación física actual en planta para una línea de carga,
        agrupando por transporte único (para no duplicar Fulles con 2 remisiones).
        - en_planta: unidades en estatus_2 ('02 ingresando...') o estatus_3 ('03 cargando...'),
          con frontera en estatus_4 ('04 cargado', donde ya finalizó la carga).
        - También contabiliza unidades ya llamadas ('01 llamado') para evitar llamados duplicados
          en modo automático mientras cruzan báscula.
        """
        grupo_linea = str(config_linea.get("gpo", "")).strip().lower()
        centro_linea = str(config_linea.get("ce", "")).strip().upper()
        capacidad_total = int(config_linea.get("capacidad_total", 0))
        max_fulles = int(config_linea.get("max_fulles", 0))
        peso_full = int(config_linea.get("peso_full", 1))

        estatus_en_planta = {
            CATALOGO_ESTATUS_BASCULA["estatus_2"]["texto"].strip().lower(),
            CATALOGO_ESTATUS_BASCULA["estatus_3"]["texto"].strip().lower(),
        }
        prefijo_llamado = CATALOGO_ESTATUS_BASCULA["estatus_1_2"]["texto"].strip().lower()

        unidades_en_planta = {}
        unidades_llamadas = {}

        for registro in self.datos_totales:
            if str(registro.get("gpo_material", "")).strip().lower() != grupo_linea:
                continue
            if centro_linea and str(registro.get("c_exp", "")).strip().upper() != centro_linea:
                continue

            clave_transporte = str(registro.get("transporte", "")).strip()
            if not clave_transporte or clave_transporte in ("---", "PENDIENTE", "None"):
                clave_transporte = f"REM_{str(registro.get('remision', '')).strip()}"

            estatus_actual = str(registro.get("estatus", "")).strip().lower()
            tipo_unidad = obtener_tipo_unidad(registro.get("clase_expedicion", ""))

            if estatus_actual in estatus_en_planta:
                if clave_transporte not in unidades_en_planta:
                    unidades_en_planta[clave_transporte] = tipo_unidad
            elif prefijo_llamado in estatus_actual or "llamado" in estatus_actual:
                if clave_transporte not in unidades_en_planta and clave_transporte not in unidades_llamadas:
                    unidades_llamadas[clave_transporte] = tipo_unidad

        uni_en_planta = len(unidades_en_planta)
        fulles_en_planta = sum(1 for tipo in unidades_en_planta.values() if tipo == "full")
        sencillos_en_planta = uni_en_planta - fulles_en_planta
        espacios_usados = (fulles_en_planta * peso_full) + sencillos_en_planta
        uni_por_ingresar = max(0, capacidad_total - uni_en_planta)

        uni_llamadas = len(unidades_llamadas)
        fulles_llamados = sum(1 for tipo in unidades_llamadas.values() if tipo == "full")
        sencillos_llamados = uni_llamadas - fulles_llamados

        uni_ocupadas_auto = uni_en_planta + uni_llamadas
        fulles_ocupados_auto = fulles_en_planta + fulles_llamados
        espacios_ocupados_auto = espacios_usados + (fulles_llamados * peso_full) + sencillos_llamados
        uni_por_ingresar_auto = max(0, capacidad_total - uni_ocupadas_auto)

        return {
            "capacidad_total": capacidad_total,
            "max_fulles": max_fulles,
            "peso_full": peso_full,
            "en_planta": uni_en_planta,
            "fulles": fulles_en_planta,
            "espacios_usados": espacios_usados,
            "disponibles": uni_por_ingresar,
            "uni_por_ingresar": uni_por_ingresar,
            "unidades_llamadas": uni_llamadas,
            "unidades_ocupadas_auto": uni_ocupadas_auto,
            "fulles_ocupados_auto": fulles_ocupados_auto,
            "espacios_ocupados_auto": espacios_ocupados_auto,
            "uni_por_ingresar_auto": uni_por_ingresar_auto,
        }

    def evaluar_llamado_automatico(self):
        """
        Motor de llamado automático:
        - Recorre las líneas de la planta activa con modo_automatico == True.
        - Si hay cupo disponible (uni_por_ingresar_auto > 0), toma las unidades en espera
          en orden FIFO estricto (turno -> transporte).
        - NO brinca operadores: si la siguiente unidad (ej. un Full) excede max_fulles
          o capacidad_total / espacios físicos, se detiene la evaluación en esa línea
          y espera a que se libere espacio.
        - Ejecuta accion_llamar_operadores en modo silencioso (sin pop-ups).
        """
        if self._evaluando_llamado_automatico:
            return

        self._evaluando_llamado_automatico = True
        try:
            lineas_planta = obtener_lineas_planta(self.nombre_planta)
            estatus_espera = CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"].strip().lower()
            remisiones_automaticas = []
            transportes_ya_agregados = set()

            for config_linea in lineas_planta:
                if not config_linea.get("modo_automatico", False):
                    continue

                ocupacion_linea = self._calcular_ocupacion_linea(config_linea)
                uni_por_ingresar = ocupacion_linea["uni_por_ingresar_auto"]
                if uni_por_ingresar <= 0:
                    continue

                grupo_linea = str(config_linea.get("gpo", "")).strip().lower()
                centro_linea = str(config_linea.get("ce", "")).strip().upper()

                # Agrupar pendientes ('01 en espera') por transporte único en esta línea
                pendientes_por_transporte = {}
                for registro in self.datos_totales:
                    if str(registro.get("gpo_material", "")).strip().lower() != grupo_linea:
                        continue
                    if centro_linea and str(registro.get("c_exp", "")).strip().upper() != centro_linea:
                        continue
                    if str(registro.get("estatus", "")).strip().lower() != estatus_espera:
                        continue

                    num_transporte = str(registro.get("transporte", "")).strip()
                    if not num_transporte or num_transporte in ("---", "PENDIENTE", "None"):
                        continue
                    if num_transporte in transportes_ya_agregados:
                        continue

                    remision_id = str(registro.get("remision", "")).strip()
                    if num_transporte not in pendientes_por_transporte:
                        pendientes_por_transporte[num_transporte] = {
                            "transporte": num_transporte,
                            "turno": str(registro.get("turno", "")).strip(),
                            "tipo_unidad": obtener_tipo_unidad(registro.get("clase_expedicion", "")),
                            "remisiones": [],
                        }
                    if remision_id and remision_id not in pendientes_por_transporte[num_transporte]["remisiones"]:
                        pendientes_por_transporte[num_transporte]["remisiones"].append(remision_id)

                if not pendientes_por_transporte:
                    continue

                # Ordenar estrictamente en orden FIFO (columna turno, respaldo transporte)
                unidades_pendientes_ordenadas = sorted(
                    pendientes_por_transporte.values(),
                    key=self._clave_orden_fifo_unidad,
                )

                unidades_acumuladas = ocupacion_linea["unidades_ocupadas_auto"]
                fulles_acumulados = ocupacion_linea["fulles_ocupados_auto"]
                espacios_acumulados = ocupacion_linea["espacios_ocupados_auto"]
                capacidad_total = ocupacion_linea["capacidad_total"]
                max_fulles = ocupacion_linea["max_fulles"]
                peso_full = ocupacion_linea["peso_full"]

                for unidad_candidata in unidades_pendientes_ordenadas:
                    es_full = (unidad_candidata["tipo_unidad"] == "full")
                    espacios_unidad = peso_full if es_full else 1

                    excede_unidades = (unidades_acumuladas + 1) > capacidad_total
                    excede_fulles = (fulles_acumulados + (1 if es_full else 0)) > max_fulles
                    excede_espacios = (espacios_acumulados + espacios_unidad) > capacidad_total

                    # Regla estricta FIFO: si la unidad en turno no cabe, detenerse y esperar (NO brincar)
                    if excede_unidades or excede_fulles or excede_espacios:
                        print(
                            f"⏸️ [AUTO - {config_linea.get('nombre', 'Línea')}] Esperando cupo para transporte "
                            f"{unidad_candidata['transporte']} ({unidad_candidata['tipo_unidad']}) sin brincar turno."
                        )
                        break

                    remisiones_automaticas.extend(unidad_candidata["remisiones"])
                    transportes_ya_agregados.add(unidad_candidata["transporte"])
                    unidades_acumuladas += 1
                    if es_full:
                        fulles_acumulados += 1
                    espacios_acumulados += espacios_unidad

                    if unidades_acumuladas >= capacidad_total or espacios_acumulados >= capacidad_total:
                        break

            if remisiones_automaticas:
                print(f"🤖 [MODO AUTOMÁTICO] Llamando {len(transportes_ya_agregados)} unidad(es) automáticamente...")
                self.accion_llamar_operadores(
                    remisiones_automaticas=remisiones_automaticas,
                    modo_silencioso=True,
                )
        finally:
            self._evaluando_llamado_automatico = False

    def _actualizar_panel_capacidad_lineas(self, filtro_gpo: str, filtro_ce: str):
        """Renderiza 3 tarjetas KPI por cada punto de carga activo de la vista actual."""
        while self.layout_capacidad_lineas.count():
            item = self.layout_capacidad_lineas.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        lineas = obtener_lineas_planta(self.nombre_planta, gpo=filtro_gpo, ce=filtro_ce)
        if not lineas:
            self.frm_capacidad_lineas.setVisible(False)
            return

        def _crear_frm_kpi_linea(titulo_borde: str, valor_num: int, color_num: str, bg_frm: str = "#F8FAFC") -> QGroupBox:
            frm_kpi = QGroupBox(titulo_borde)
            frm_kpi.setStyleSheet(
                f"QGroupBox {{ font-weight: bold; font-size: 12px; color: #334155; "
                f"border: 1px solid #94A3B8; border-radius: 8px; margin-top: 9px; padding-top: 4px; background-color: {bg_frm}; }} "
                f"QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #1E293B; }}"
            )
            lay_kpi = QVBoxLayout(frm_kpi)
            lay_kpi.setContentsMargins(8, 2, 8, 4)
            lbl_num = QLabel(f"{valor_num}")
            lbl_num.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_num.setStyleSheet(
                f"border: none; background: transparent; font-size: 26px; font-weight: bold; color: {color_num};"
            )
            lay_kpi.addWidget(lbl_num)
            return frm_kpi

        for config_linea in lineas:
            ocupacion_linea = self._calcular_ocupacion_linea(config_linea)

            # Solo en Planta Vito + granel mostramos el nombre de la línea de carga; en el resto (incl. Vito envasado) se oculta
            es_vito_granel = (
                "vito" in str(self.nombre_planta or "").strip().lower()
                and str(config_linea.get("gpo", "")).strip().lower() == "granel"
            )
            if es_vito_granel:
                grupo_box = QGroupBox(config_linea.get("nombre", "Línea"))
                grupo_box.setStyleSheet(
                    "QGroupBox { font-weight: bold; font-size: 12px; color: #0F172A; "
                    "border: 1px solid #CBD5E1; border-radius: 8px; margin-top: 8px; padding-top: 6px; background: white; } "
                    "QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }"
                )
                lay_box = QHBoxLayout(grupo_box)
                lay_box.setContentsMargins(10, 4, 10, 6)
            else:
                grupo_box = QGroupBox()
                grupo_box.setObjectName("contenedor_capacidad_linea")
                grupo_box.setStyleSheet(
                    "QGroupBox#contenedor_capacidad_linea { "
                    "border: none; margin: 0px; padding: 0px; background: transparent; }"
                )
                lay_box = QHBoxLayout(grupo_box)
                lay_box.setContentsMargins(0, 0, 0, 0)
            lay_box.setSpacing(12)

            frm_capacidad = _crear_frm_kpi_linea(
                "Capacidad de Carga",
                ocupacion_linea["capacidad_total"],
                "#1E293B",
            )
            frm_en_planta = _crear_frm_kpi_linea(
                "Unidades en Planta",
                ocupacion_linea["en_planta"],
                "#0F766E",
            )
            uni_por_ingresar = ocupacion_linea["uni_por_ingresar"]
            color_disp = "#15803D" if uni_por_ingresar > 0 else "#B91C1C"
            bg_disp = "#F0FDF4" if uni_por_ingresar > 0 else "#FEF2F2"
            frm_por_ingresar = _crear_frm_kpi_linea(
                "Falta por Ingresar",
                uni_por_ingresar,
                color_disp,
                bg_frm=bg_disp,
            )

            lay_box.addWidget(frm_capacidad, stretch=1)
            lay_box.addWidget(frm_en_planta, stretch=1)
            lay_box.addWidget(frm_por_ingresar, stretch=1)

            # En vistas con múltiples líneas simultáneas (ej. Vito Granel L1 y L2), mostrar toggle por línea
            if len(lineas) > 1:
                btn_toggle_linea = QPushButton()
                btn_toggle_linea.setCheckable(True)
                estado_linea = bool(config_linea.get("modo_automatico", False))
                btn_toggle_linea.setChecked(estado_linea)
                btn_toggle_linea.setFixedSize(96, 44)
                self._actualizar_estilo_toggle(btn_toggle_linea, estado_linea, compacto=True)
                btn_toggle_linea.clicked.connect(
                    lambda checked, ln=config_linea: self._on_toggle_modo_linea_especifica(ln, checked)
                )
                lay_box.addWidget(btn_toggle_linea)

            self.layout_capacidad_lineas.addWidget(grupo_box)

    def _llenar_tabla(self, lista_camiones):
        self.tabla.setRowCount(0)
        
        # 1. Asegurar que las columnas del encabezado sean las nuevas (puedes poner esto en tu __init__ también)
        #self.tabla.setColumnCount(len(columnas))
        #self.tabla.setHorizontalHeaderLabels(columnas)
        
        for i, datos in enumerate(lista_camiones):
            row = self.tabla.rowCount()
            self.tabla.insertRow(row)
            
            # Columna 0: Checkbox
            chk_widget = QWidget()
            chk = QCheckBox()
            chk.setStyleSheet("margin-left: 10px;")
            if datos["estatus"] == CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"]:
                chk.setChecked(False)
            else:
                chk.setDisabled(True) 
            
            # Usamos la remisión como el ID infalible para no depender del transporte vacío
            chk.setProperty("id_identificador", datos["remision"])
            
            layout_chk = QHBoxLayout(chk_widget)
            layout_chk.addWidget(chk)
            layout_chk.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout_chk.setContentsMargins(0,0,0,0)
            self.tabla.setCellWidget(row, 0, chk_widget)

            try:
                fch_str_raw = str(datos.get("fch_planif", "")).strip()
                fch_obj = None
                for fmt in ("%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y"):
                    try:
                        fch_obj = datetime.strptime(fch_str_raw, fmt)
                        break
                    except ValueError:
                        continue
                if fch_obj is None:
                    raise ValueError("Formato de fecha no reconocido")
                delta = datetime.now() - fch_obj
                
                dias = delta.days
                horas = delta.seconds // 3600
                minutos = (delta.seconds % 3600) // 60
                
                if dias > 0:
                    tiempo_estadia = f"{dias}d {horas}h"
                else:
                    tiempo_estadia = f"{horas}h {minutos}m"
            except Exception:
                tiempo_estadia = "---" # Por si SAP manda un formato raro o vacío

            modalidad = str(datos.get("modalidad", ""))[:3].upper()

            # 2. Ensamblar la fila en el orden EXACTO de tus columnas (Índices 1 al 12)
            vals = [
                datos["estatus"],                    # Columna 1: estatus
                datos["turno"],                      # Columna 2: turno
                datos["remision"],                   # Columna 3: remision
                datos["transporte"],                 # Columna 4: transporte
                datos["material"],                   # Columna 5: material
                f"{datos['toneladas']:.2f}",         # Columna 6: ton
                modalidad,                           # Columna 7: modalidad
                datos.get("clase_expedicion", ""),   # Columna 9: tipo unidad
                datos["placas"],                     # Columna 8: placas
                datos["operador"],                   # Columna 10: operador
                datos["destinatario_nom"],           # Columna 11: destinatario
                tiempo_estadia                       # Columna 12: estadia
            ]

            idx_est = self.columnas_tabla.index("estatus")
            idx_mod = self.columnas_tabla.index("mod")
            idx_mat = self.columnas_tabla.index("material")

            est_llamado_cfg = CATALOGO_ESTATUS_BASCULA["estatus_1_2"]
            est_llamado_txt = est_llamado_cfg["texto"].strip().lower()
            es_fila_llamado = (
                est_llamado_txt in str(datos["estatus"]).lower()
                or "llamado" in str(datos["estatus"]).lower()
            )

            for col_idx, valor in enumerate(vals, start=1):
                item = QTableWidgetItem(str(valor))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                
                if es_fila_llamado:
                    item.setBackground(QColor(est_llamado_cfg["bg"]))
                    item.setForeground(QColor(est_llamado_cfg["fg"]))

                # --- FORMATO CONDICIONAL PARA ESTATUS ---
                elif col_idx == idx_est:
                    val_low = str(valor).strip().lower()
                    for data_est in CATALOGO_ESTATUS_BASCULA.values():
                        txt_est = str(data_est.get("texto", "")).strip().lower()
                        if txt_est and (val_low == txt_est or val_low.startswith(txt_est)):
                            if "bg" in data_est:
                                item.setBackground(QColor(data_est["bg"]))
                            if "fg" in data_est:
                                item.setForeground(QColor(data_est["fg"]))
                            break

                # --- FORMATO CONDICIONAL PARA MODALIDAD ---
                elif col_idx == idx_mod: 
                    if valor == "ENT":
                        item.setBackground(QColor("#FFCBCE")) # Rosa/Rojo de tu VBA
                        item.setForeground(QColor("#943126")) # Texto rojo oscuro
                    elif valor == "AUT":
                        item.setBackground(QColor("#C6F3CE")) # Verde de tu VBA
                        item.setForeground(QColor("#1E8449")) # Texto verde oscuro
                    elif valor == "RET":
                        item.setBackground(QColor("#FFEB9C")) # Amarillo de tu VBA
                        item.setForeground(QColor("#7D6608")) # Texto café/dorado
                elif col_idx == idx_mat:
                    # Buscamos qué material del catálogo está contenido en el texto de la celda
                    for data in CATALOGO_MATERIALES.values():
                        if str(data["desc_nom_corto"]).upper() in str(valor).upper():
                            # Si lo encuentra, aplica los colores configurados y rompe el ciclo
                            if "bg" in data:
                                item.setBackground(QColor(data["bg"]))
                            if "fg" in data:
                                item.setForeground(QColor(data["fg"]))
                            break
            
                self.tabla.setItem(row, col_idx, item)
        print(f"✅ [{time.strftime('%H:%M:%S')}] Tabla Actualizada")

    def accion_copiar_mensaje_estatus(self):
        """
        Obtiene la remisión de la primera fila seleccionada (o celda activa) en la tabla,
        busca el registro completo en self.datos_totales (389_en_proceso.parquet),
        construye mensajeWA con formato WhatsApp incluyendo estatus y horarios registrados,
        y lo copia al portapapeles listo para pegar (Ctrl + V).
        """
        # 1. Identificar la fila activa (si hay varias seleccionadas, tomar solo la primera)
        filas_seleccionadas = sorted({indice.row() for indice in self.tabla.selectedIndexes()})
        if filas_seleccionadas:
            fila_objetivo = filas_seleccionadas[0]
        elif self.tabla.currentRow() >= 0:
            fila_objetivo = self.tabla.currentRow()
        else:
            QMessageBox.warning(
                self,
                "Selección Inválida",
                "Por favor, selecciona una fila o celda dentro de la tabla.",
            )
            return

        # 2. Extraer el número de remisión de la fila seleccionada
        columna_remision = self.columnas_tabla.index("remision")
        celda_remision = self.tabla.item(fila_objetivo, columna_remision)
        remision_objetivo = celda_remision.text().strip() if celda_remision else ""

        if not remision_objetivo:
            QMessageBox.warning(
                self,
                "Sin Remisión",
                "No se encontró un número de remisión válido en la fila seleccionada.",
            )
            return

        # 3. Buscar la información completa de la remisión en self.datos_totales
        registro_remision = next(
            (
                registro for registro in self.datos_totales
                if str(registro.get("remision", "")).strip() == remision_objetivo
            ),
            None,
        )
        if not registro_remision:
            QMessageBox.warning(
                self,
                "Registro No Encontrado",
                f"No se encontró la remisión {remision_objetivo} en los datos cargados.",
            )
            return

        # 4. Extraer datos explícitos del registro
        valor_pedido = str(registro_remision.get("pedido", "")).strip()
        valor_entrega = str(registro_remision.get("remision", "")).strip()
        valor_transporte = str(registro_remision.get("transporte", "")).strip()
        valor_estatus = str(registro_remision.get("estatus", "")).strip()
        valor_material = str(registro_remision.get("material", "")).strip()

        toneladas_num = float(registro_remision.get("toneladas", 0.0) or 0.0)
        valor_toneladas = f"{toneladas_num:,.2f}".rstrip("0").rstrip(".")

        valor_cliente_num = str(registro_remision.get("clte_solic_num", "")).strip()
        valor_cliente_nom = str(registro_remision.get("clte_solicitante", "")).strip()
        valor_destino_num = str(registro_remision.get("clte_dest_num", "")).strip()
        valor_destino_nom = str(registro_remision.get("destinatario_nom", "")).strip()
        valor_poblacion = str(registro_remision.get("poblacion_destino", "")).strip()
        #valor_comentarios = str(registro_remision.get("txt_cabecera", "")).strip()
        valor_ejecutivo_comercial = str(registro_remision.get("ej_comercial_nom", "")).strip()

        if valor_cliente_num and valor_cliente_nom:
            texto_cliente = f"{valor_cliente_num}-{valor_cliente_nom}"
        else:
            texto_cliente = valor_cliente_nom or valor_cliente_num

        if valor_destino_num and valor_destino_nom:
            texto_destino = f"{valor_destino_num}-{valor_destino_nom}"
        else:
            texto_destino = valor_destino_nom or valor_destino_num

        # 5. Construir líneas del mensaje WhatsApp (*texto* = negrita)
        lineas_mensaje = []
        if valor_pedido:
            lineas_mensaje.append(f"*Pedido:* {valor_pedido}")
        lineas_mensaje.append(f"*Entrega:* {valor_entrega}")
        if valor_transporte:
            lineas_mensaje.append(f"*Transporte:* {valor_transporte}")
        if valor_estatus:
            lineas_mensaje.append(f"*Estatus:* {valor_estatus}")
        if valor_material:
            lineas_mensaje.append(f"*Material:* {valor_material}")
        lineas_mensaje.append(f"*Ton:* {valor_toneladas}")
        if texto_cliente:
            lineas_mensaje.append(f"*Cliente:* {texto_cliente}")
        if texto_destino:
            lineas_mensaje.append(f"*Destino:* {texto_destino}")
        if valor_poblacion:
            lineas_mensaje.append(f"*Pob:* {valor_poblacion}")
        #if valor_comentarios:
        #    lineas_mensaje.append(f"*Comentarios:* {valor_comentarios}")

        # 6. Anexar trazabilidad de horarios desde 389_en_proceso.parquet (solo hitos con fecha válida)
        def _formatear_hito_horario(clave_fecha: str, clave_hora: str) -> str:
            fecha_txt = str(registro_remision.get(clave_fecha, "")).strip()
            hora_txt = str(registro_remision.get(clave_hora, "")).strip()
            if not fecha_txt or fecha_txt.lower() in ("nan", "none", "null", "nat", "00.00.0000", "0000-00-00"):
                return ""
            if hora_txt and hora_txt.lower() not in ("nan", "none", "null", "nat", "00:00:00"):
                return f"{fecha_txt} {hora_txt}"
            return fecha_txt

        hitos_proceso = [
            ("1_fch_planificacion", "1_hr_planificacion", "Planificación"),
            ("2_fch_bascula_entrada", "2_hr_bascula_entrada", "Báscula Entrada"),
            ("3_fch_inicio_carga", "3_hr_inicio_carga", "Inicio de Carga"),
            ("4_fch_fin_carga", "4_hr_fin_carga", "Fin de Carga"),
        ]
        lineas_horarios = []
        for clave_fch, clave_hr, etiqueta_hito in hitos_proceso:
            fecha_hora_hito = _formatear_hito_horario(clave_fch, clave_hr)
            if fecha_hora_hito:
                lineas_horarios.append(f"  • {etiqueta_hito}: {fecha_hora_hito}")

        if lineas_horarios:
            lineas_mensaje.append("*Horarios de Proceso:*")
            lineas_mensaje.extend(lineas_horarios)

        mensajeWA = "\n".join(lineas_mensaje)

        # 7. Copiar al portapapeles de Windows y confirmar al usuario
        QApplication.clipboard().setText(mensajeWA)
        self.mostrar_mensaje_estado(
            f"💬 Resumen de entrega {valor_entrega} copiado al portapapeles.",
            es_correcto=True,
        )

        texto_ejecutivo = valor_ejecutivo_comercial if valor_ejecutivo_comercial else "No disponible"
        QMessageBox.information(
            self,
            "Éxito",
            f"Resumen copiado al portapapeles. ¡Listo para pegar en WhatsApp!\n\n"
            f"Ejecutivo Comercial:\n{texto_ejecutivo}\n\n"
            f"--- Mensaje copiado ---\n{mensajeWA}",
        )

    def accion_llamar_operadores(self, remisiones_automaticas: list = None, modo_silencioso: bool = False):
            """
            Orquesta el llamado de operadores (Manual o Automático):
            1. Obtiene las remisiones seleccionadas (manual por checkboxes o lista automática) y sus transportes.
            2. En modo manual valida capacidad y muestra confirmación; en modo silencioso ejecuta sin pop-ups.
            3. Arma el diccionario data = {"TEXT3": "01 llamado DD/MM/YYYY HH:MM:SS"}.
            4. Ejecuta modificar_transporte en SAP (VT02N) en Modo Túnel y actualiza la tabla si devuelve True.
            """
            if isinstance(remisiones_automaticas, list):
                remisiones_seleccionadas = [str(r).strip() for r in remisiones_automaticas if str(r).strip()]
            else:
                remisiones_seleccionadas = []
                # 1. Escanear Tabla buscando checkboxes marcados
                filas = self.tabla.rowCount()
                for r in range(filas):
                    widget_chk = self.tabla.cellWidget(r, 0)
                    if widget_chk:
                        chk = widget_chk.findChild(QCheckBox)
                        if chk and chk.isChecked():
                            rem_id = str(chk.property("id_identificador")).strip()
                            remisiones_seleccionadas.append(rem_id)

            if not remisiones_seleccionadas:
                if not modo_silencioso:
                    QMessageBox.warning(self, "Atención", "Seleccione al menos un operador de la lista para llamar.")
                return

            # 2. Agrupar remisiones por Número de transporte (Evita entrar 2 veces a VT02N en un Full)
            # Estructura: { "4800123456": ["7530000001", "7530000002"] }
            mapa_transportes = {}
            sin_transporte = []

            for x_rem in self.datos_totales:
                rem_actual = str(x_rem.get("remision", "")).strip()
                if rem_actual in remisiones_seleccionadas:
                    num_trans = str(x_rem.get("transporte", "")).strip()
                    if num_trans and num_trans not in ["---", "PENDIENTE", "None", ""]:
                        if num_trans not in mapa_transportes:
                            mapa_transportes[num_trans] = []
                        mapa_transportes[num_trans].append(rem_actual)
                    else:
                        sin_transporte.append(rem_actual)

            if sin_transporte and not modo_silencioso:
                QMessageBox.warning(
                    self, "transporte Faltante",
                    f"Las siguientes remisiones aún no tienen número de transporte válido:\n{', '.join(sin_transporte)}"
                )
            if not mapa_transportes:
                return

            # 3. Validación preventiva de capacidad y confirmación (solo en modo manual)
            if not modo_silencioso:
                sel_por_clave = {}
                for num_trans, lista_rems in mapa_transportes.items():
                    rem_ref = next(
                        (
                            x for x in self.datos_totales
                            if str(x.get("remision", "")).strip() in lista_rems
                            or str(x.get("transporte", "")).strip() == num_trans
                        ),
                        None,
                    )
                    if not rem_ref:
                        continue
                    gpo_r = str(rem_ref.get("gpo_material", "")).strip().lower()
                    ce_r = str(rem_ref.get("c_exp", "")).strip().upper()
                    tipo_u = obtener_tipo_unidad(rem_ref.get("clase_expedicion", ""))
                    clave = (gpo_r, ce_r)
                    if clave not in sel_por_clave:
                        sel_por_clave[clave] = {"unidades": 0, "fulles": 0}
                    sel_por_clave[clave]["unidades"] += 1
                    if tipo_u == "full":
                        sel_por_clave[clave]["fulles"] += 1

                lineas_excedidas = []
                for (gpo_r, ce_r), conteo_sel in sel_por_clave.items():
                    for config_linea in obtener_lineas_planta(self.nombre_planta, gpo=gpo_r, ce=ce_r):
                        ocupacion_linea = self._calcular_ocupacion_linea(config_linea)
                        tot_un = ocupacion_linea["en_planta"] + conteo_sel["unidades"]
                        tot_fulles = ocupacion_linea["fulles"] + conteo_sel["fulles"]
                        sel_senc = conteo_sel["unidades"] - conteo_sel["fulles"]
                        tot_espacios = (
                            ocupacion_linea["espacios_usados"]
                            + (conteo_sel["fulles"] * ocupacion_linea["peso_full"])
                            + sel_senc
                        )

                        if (
                            tot_un > ocupacion_linea["capacidad_total"]
                            or tot_fulles > ocupacion_linea["max_fulles"]
                            or tot_espacios > ocupacion_linea["capacidad_total"]
                        ):
                            lineas_excedidas.append(config_linea.get("nombre", "Línea"))

                if lineas_excedidas:
                    nombres_str = ", ".join(dict.fromkeys(lineas_excedidas))
                    confirm_cap = QMessageBox.warning(
                        self,
                        "Capacidad Máxima Superada",
                        f"Vas a superar la capacidad de unidades máximas dentro de planta en {nombres_str}. ¿Deseas continuar?",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if confirm_cap != QMessageBox.Yes:
                        return
                else:
                    # Confirmación normal del usuario en Báscula
                    confirm = QMessageBox.question(
                        self, "Confirmar Llamado",
                        f"¿Desea llamar a {len(mapa_transportes)} unidad(es) ({len(remisiones_seleccionadas)} remisiones) a Báscula?",
                        QMessageBox.Yes | QMessageBox.No
                    )
                    if confirm != QMessageBox.Yes:
                        return

            # 4. Armar el diccionario con la estampa de tiempo al momento
            ahora_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            texto_llamado = f"{CATALOGO_ESTATUS_BASCULA['estatus_1_2']['texto']} {ahora_str}"
            
            data_cambios = {
                "TEXT3": texto_llamado
            }

            # 5. Iterar sobre cada transporte único y mandarlo a SAP VT02N dentro del Modo Túnel
            transportes_exitosos = []
            errores_sap = []

            # Importamos SAPError por si hay bloqueo en SAP
            from manager_sap import SAPError

            etiqueta_tunel = "Báscula [AUTO]" if modo_silencioso else "Báscula"
            with self.sap_manager.tunel(f"{etiqueta_tunel}: Llamar {len(mapa_transportes)} transporte(s) en VT02N"):
                for num_transporte, lista_rems in mapa_transportes.items():
                    try:
                        QApplication.processEvents() # Mantiene viva la ventana de Qt5 mientras trabaja SAP
                        exito = self.sap_manager.modificar_transporte(num_transporte, data_cambios)
                        
                        if exito:
                            transportes_exitosos.append(num_transporte)
                            # Actualizamos en memoria todas las remisiones asociadas a este transporte
                            for x_remision in self.datos_totales:
                                if str(x_remision.get("transporte", "")).strip() == num_transporte:
                                    x_remision["estatus"] = texto_llamado
                                    
                    except SAPError as e_sap:
                        print(f"❌ Error SAP al llamar transporte {num_transporte}: {e_sap}")
                        errores_sap.append(f"• {e_sap}")
                    except Exception as e_gen:
                        print(f"❌ Error inesperado con transporte {num_transporte}: {e_gen}")
                        errores_sap.append(f"transporte {num_transporte}: {e_gen}")

            # 6. Refrescar interfaz y dar retroalimentación al usuario
            self.actualizar_interfaz_vista()

            if modo_silencioso:
                if transportes_exitosos and not errores_sap:
                    self.mostrar_mensaje_estado(
                        f"🤖 [AUTO] Llamado exitoso de {len(transportes_exitosos)} unidad(es) en SAP ({texto_llamado})",
                        es_correcto=True,
                    )
                elif errores_sap:
                    self.mostrar_mensaje_estado(
                        f"⚠️ [AUTO] Llamados OK: {len(transportes_exitosos)} | Errores SAP: {len(errores_sap)}",
                        es_correcto=False,
                    )
                return

            if transportes_exitosos and not errores_sap:
                QMessageBox.information(
                    self, "Éxito", 
                    f"Se actualizaron correctamente {len(transportes_exitosos)} transporte(s) en SAP con:\n'{texto_llamado}'"
                )
            elif transportes_exitosos and errores_sap:
                detalle_err = "\n".join(errores_sap)
                QMessageBox.warning(
                    self, "Llamado Parcial",
                    f"Se llamaron {len(transportes_exitosos)} transporte(s), pero hubo errores en otros:\n\n{detalle_err}"
                )
            else:
                detalle_err = "\n".join(errores_sap)
                QMessageBox.critical(
                    self, "Error en SAP",
                    f"No se pudo modificar ningún transporte en VT02N:\n\n{detalle_err}"
                )
                
    # ==========================================================================
    # CARGA DE DATOS Y SINCRONIZACIÓN DE PARQUETS (389, 249, VT16, OFERTA)
    # ==========================================================================
    def _robot_bascula(self, forzar_descargas: bool = False):
        """
        Orquestación periódica del Robot de Báscula (cada 10 min):
        - Descarga las remisiones EN PROCESO (ZSDMX389).
        - Actualiza 389_en_proceso.parquet y 389_pendientes.parquet con CONFIG_389.
        - Descarga los últimos 2 días (ayer y hoy) de ZSDMX249 (límite 10 min, o forzado si forzar_descargas=True).
        - Descarga VT16 del mes en curso (límite 10 min, o forzado si forzar_descargas=True).
        - Actualiza vt16.parquet y consolida/enriquece 249.parquet (horas, turnos y modalidades).
        - Actualiza oferta_planta.parquet (1 vez al día).
        - Recarga datos desde 389_en_proceso.parquet para el tablero de báscula y el Dashboard 249.
        - Se ejecuta en Modo Túnel / Fila Virtual para no colisionar con llamados VT02N ni nuevos arribos.
        """
        import time

        def _tareas_descargas_bascula():
            if not self.sap_manager.validar_conexion():
                return
            modo_txt = "FORZADO" if forzar_descargas else "AUTOMÁTICO"
            print(f"⏳ [{time.strftime('%H:%M:%S')}] [ROBOT BÁSCULA - {modo_txt}] Iniciando actualización (ZSDMX389 + ZSDMX249 + VT16)...")
            limite_efectivo = 0 if forzar_descargas else self.intervalo_robot_minutos
            try:
                # 1. Descarga ZSDMX389 (En Proceso)
                res_389 = self.manager_descargas.zsdmx389_robot(
                    self.ruta_base_drive,
                    tipo_descarga="en_proceso",
                )

                # 1.1. Crear/Actualizar 389_en_proceso.parquet y 389_pendientes.parquet (CONFIG_389)
                res_pq_389 = actualizar_parquet_zsdmx389(ruta_base_drive=self.ruta_base_drive)

                # 2. Descarga ZSDMX249 (ayer y hoy -> dias_atras=1; hoy se fuerza con limite=0 si forzar_descargas=True, ayer se evalúa con limite_minutos)
                res_249 = self.manager_descargas.zsdmx249_robot(
                    self.ruta_base_drive,
                    dias_atras=1,
                    extension="xls",
                    limite_minutos=limite_efectivo,
                    forzar=False,
                )

                # 3. Descarga VT16 (mes en curso)
                res_vt16 = self.manager_descargas.vt16_robot(
                    self.ruta_base_drive,
                    extension="xls",
                    limite_minutos=limite_efectivo,
                )

                # 4. Actualizar vt16.parquet primero para que el cruce de 249.parquet tome los datos en vivo
                res_pq_vt16 = actualizar_parquet_vt16()

                # 5. Actualizar 249.parquet (consolida nuevos/modificados y enriquece con VT16)
                res_pq_249 = actualizar_parquet_zsdmx249()

                # 6. Actualizar oferta_planta.parquet (validando limite_minutos=999 -> solo 1 vez por día)
                obtener_oferta_plantas(ruta_base_drive=self.ruta_base_drive, limite_minutos=999)

                ok_389 = res_389.get("estatus", False)
                ok_249 = res_249.get("estatus", False)
                ok_vt16 = res_vt16.get("estatus", False)

                # Recargar datos de la vista activa (desde 389_en_proceso.parquet) y del Dashboard 249
                self.cargar_datos()

                if ok_389 and ok_249 and ok_vt16:
                    msg_exito = f"SAP Sincronizado | 389 OK | 249 OK | VT16 OK"
                    self.mostrar_mensaje_estado(msg=msg_exito, es_correcto=True)
                else:
                    errores = []
                    if not ok_389:
                        errores.append(f"389: {res_389.get('msg', 'Error')}")
                    if not ok_249:
                        errores.append(f"249: {res_249.get('msg', 'Error')}")
                    if not ok_vt16:
                        errores.append(f"VT16: {res_vt16.get('msg', 'Error')}")
                    msg_error = " | ".join(errores)
                    print(f"⚠️ [{time.strftime('%H:%M:%S')}] Aviso en robot SAP: {msg_error}")
                    self.mostrar_mensaje_estado(msg=msg_error, es_correcto=False)

            except Exception as e:
                print(f"⚠️ [{time.strftime('%H:%M:%S')}] Error crítico en ejecución de báscula: {e}")

        self.sap_manager.ejecutar_o_encolar(
            "Robot Báscula: ZSDMX389 + ZSDMX249 + VT16",
            _tareas_descargas_bascula
        )

    def cargar_df_249(self, fecha_str: str = None):
            """
            Lee '249.parquet', filtra por los códigos de centro de la planta activa
            (self.session_data.planta_gui_codigos) y por la fecha seleccionada,
            guarda el resultado en self.df_249 y actualiza el Dashboard.
            """
            try:
                if not fecha_str:
                    fecha_str = self.dashboard_widget.obtener_fecha_seleccionada_str()
    
                codigos_dash = list(self.dashboard_widget.codigos_sap or self.session_data.planta_gui_codigos)
                df_planta_actual = obtener_df_249(
                    codigos_planta=codigos_dash,
                    fecha_sm=fecha_str,
                )
    
                # Si en el arranque inicial hoy aún no tiene registros en 249.parquet,
                # seleccionamos automáticamente la fecha más reciente con salidas de la planta
                if df_planta_actual.empty and not self._auto_fecha_249_aplicada:
                    self._auto_fecha_249_aplicada = True
                    df_hist = obtener_df_249(
                        codigos_planta=codigos_dash,
                        fecha_sm=None,
                    )
                    if not df_hist.empty and "fch_sm_real" in df_hist.columns:
                        fechas_validas = sorted(
                            [f for f in df_hist["fch_sm_real"].dropna().astype(str).unique() if f and f != "NaT"]
                        )
                        if fechas_validas:
                            ultima_fch = fechas_validas[-1]
                            qdate_ult = QDate.fromString(ultima_fch, "yyyy-MM-dd")
                            if qdate_ult.isValid():
                                self.dashboard_widget.date_picker.blockSignals(True)
                                self.dashboard_widget.date_picker.setDate(qdate_ult)
                                self.dashboard_widget.date_picker.blockSignals(False)
                                fecha_str = ultima_fch
                                df_planta_actual = df_hist[df_hist["fch_sm_real"] == fecha_str].copy()
                else:
                    self._auto_fecha_249_aplicada = True
    
                self.df_249 = df_planta_actual
                metricas = self.calcular_metricas_dashboard_249(fecha_str=fecha_str)
                self.dashboard_widget.renderizar_metricas(metricas)
    
            except Exception as e:
                print(f"⚠️ Error al cargar/calcular df_249 para el Dashboard: {e}")

    def actualizar_metricas_dashboard_desde_filtros(self):
        """Recalcula al instante gráficos y tablas de producto usando self.df_249 en memoria al cambiar selectores."""
        try:
            fecha_str = self.dashboard_widget.obtener_fecha_seleccionada_str()
            metricas = self.calcular_metricas_dashboard_249(fecha_str=fecha_str)
            self.dashboard_widget.renderizar_metricas(metricas)
        except Exception as e:
            print(f"⚠️ Error al aplicar filtros dinámicos en Dashboard: {e}")
    
    def cargar_datos(self):
        """
        Manda cargar la información desde '389_en_proceso.parquet', estructura los estatus
        de unidades en proceso de carga para gui_bascula, actualiza df_249 y refresca la vista activa.
        """
        try:
            nuevos_datos = obtener_tablero_389_en_proceso(
                codigos_planta=self.session_data.planta_gui_codigos,
                ruta_base_drive=self.ruta_base_drive,
            )

            # Conservar el estatus visual de llamado para remisiones ya llamadas en la sesión
            remisiones_llamadas = {
                str(x_remision.get("remision", "")).strip(): x_remision.get("estatus", "")
                for x_remision in self.datos_totales
                if "llamado" in str(x_remision.get("estatus", "")).lower()
            }

            for nuevo_cam in nuevos_datos:
                rem_k = str(nuevo_cam.get("remision", "")).strip()
                if rem_k in remisiones_llamadas and nuevo_cam.get("estatus") == CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"]:
                    nuevo_cam["estatus"] = remisiones_llamadas[rem_k]

            self.datos_totales = nuevos_datos
            self.cargar_df_249()
            self.actualizar_interfaz_vista()
            self.evaluar_llamado_automatico()

        except Exception as e:
            print(f"⚠️ Aviso: No se pudo refrescar el tablero de báscula desde 389_en_proceso.parquet: {e}")

    def calcular_oferta_planta_desde_parquet(self, fecha_dt: datetime) -> dict:
        """
        Flujo homologado data -> parquet -> gui:
        1. Asegura que 'oferta_planta.parquet' esté vigente (1 vez al día con limite_minutos=999).
        2. Carga 'oferta_planta.parquet' con caché basado en fecha de modificación (mtime).
        3. Calcula la oferta de planta por semana, por planta, por código y el tonelaje POR DÍA,
           incluyendo mix_planta, por_centro, por_turno (oferta / turnos_operativos) y por producto.
        """
        if fecha_dt is None:
            fecha_dt = datetime.now()

        # Verificar/generar parquet de oferta (solo se regenera si no existe o pasaron > 999 min)
        obtener_oferta_plantas(ruta_base_drive=self.ruta_base_drive, limite_minutos=999)

        nombre_planta_dash = getattr(self.dashboard_widget, "nombre_planta", self.nombre_planta)
        codigos_dash = getattr(self.dashboard_widget, "codigos_sap", self.codigos_sap)

        info_planta_cat = CATALOGO_PLANTAS.get(nombre_planta_dash or "", {})
        turnos_operativos = int(info_planta_cat.get("turnos_operativos", 3) or 3)
        nombre_centro_cat = str(info_planta_cat.get("nombre_centro", "")).strip().upper()
        cods_upper = [str(c).strip().upper() for c in (codigos_dash or []) if str(c).strip()]

        turnos_nombres = ["1er turno", "2do turno", "3er turno"]
        resultado_base = {
            "semana_oferta": None,
            "oferta_planta": 0.0,
            "turnos_operativos": turnos_operativos,
            "mix_planta": {"granel": 0.0, "envasado": 0.0},
            "por_centro": {c: {"granel": 0.0, "envasado": 0.0} for c in cods_upper},
            "por_turno": {t: {"granel": 0.0, "envasado": 0.0} for t in turnos_nombres},
            "productos_envasado": {},
            "productos_granel_bigbag": {},
        }

        rutas_oferta = obtener_rutas_transaccion("oferta_planta")
        archivo_parquet = rutas_oferta["archivo_parquet"]
        if not os.path.exists(archivo_parquet):
            return resultado_base

        # Cargar con caché basado en fecha de modificación para no releer el disco innecesariamente, en este caso el parquet creado
        try:
            mtime_actual = os.path.getmtime(archivo_parquet)
            if (
                self._cache_oferta_parquet["df"] is not None
                and self._cache_oferta_parquet["ruta"] == archivo_parquet
                and self._cache_oferta_parquet["mtime"] == mtime_actual
            ):
                df = self._cache_oferta_parquet["df"].copy()
            else:
                try:
                    df = pd.read_parquet(archivo_parquet, engine="fastparquet")
                except Exception:
                    df = pd.read_parquet(archivo_parquet)
                self._cache_oferta_parquet["ruta"] = archivo_parquet
                self._cache_oferta_parquet["mtime"] = mtime_actual
                self._cache_oferta_parquet["df"] = df.copy()
        except Exception as e:
            print(f"⚠️ [oferta_planta.parquet] Error leyendo '{archivo_parquet}': {e}")
            return resultado_base

        if df is None or df.empty:
            return resultado_base

        # 1. Filtrar por planta (por c_exp en codigos de la planta activa o respaldo por nombre_centro)
        ce_col = df["c_exp"].fillna("").astype(str).str.strip().str.upper()
        if cods_upper:
            df_planta = df[ce_col.isin(cods_upper)].copy()
            if df_planta.empty and nombre_centro_cat and "nombre_centro" in df.columns:
                nc_col = df["nombre_centro"].fillna("").astype(str).str.strip().str.upper()
                df_planta = df[nc_col == nombre_centro_cat].copy()
        elif nombre_centro_cat and "nombre_centro" in df.columns:
            nc_col = df["nombre_centro"].fillna("").astype(str).str.strip().str.upper()
            df_planta = df[nc_col == nombre_centro_cat].copy()
        else:
            df_planta = df.copy()

        if df_planta.empty:
            return resultado_base

        # Si el parquet trae turnos_operativos enriquecidos desde CATALOGO_PLANTAS, usarlos
        if "turnos_operativos" in df_planta.columns:
            turnos_vals = pd.to_numeric(df_planta["turnos_operativos"], errors="coerce").dropna()
            if not turnos_vals.empty:
                turnos_operativos = int(turnos_vals.iloc[0])

        # 2. Determinar la semana vigente (última semana declarada <= semana de fecha_dt, válida para semanas subsecuentes)
        semana_fecha = int(fecha_dt.isocalendar()[1])
        semanas_disp = sorted(pd.to_numeric(df_planta["semana"], errors="coerce").dropna().astype(int).unique())
        if not semanas_disp:
            return resultado_base
        semanas_candidatas = [s for s in semanas_disp if s <= semana_fecha]
        semana_vigente = int(semanas_candidatas[-1]) if semanas_candidatas else int(semanas_disp[-1])

        df_vigente = df_planta[pd.to_numeric(df_planta["semana"], errors="coerce") == semana_vigente].copy()
        if df_vigente.empty:
            return resultado_base

        fam_series = df_vigente["material_familia"].fillna("").astype(str).str.strip().str.lower()
        ton_series = pd.to_numeric(df_vigente["ton_of"], errors="coerce").fillna(0.0)
        ce_vig_series = df_vigente["c_exp"].fillna("").astype(str).str.strip().str.upper()

        # 3. Calcular Mix Planta y Oferta Total Planta (tonelaje POR DÍA)
        tot_granel = float(ton_series[fam_series == "granel"].sum())
        tot_envasado = float(ton_series[fam_series == "envasado"].sum())
        oferta_total = tot_granel + tot_envasado

        # 4. Calcular Objetivos por Centro de Expedición (c_exp)
        por_centro = {}
        centros_a_evaluar = cods_upper if cods_upper else sorted(ce_vig_series.unique())
        for cod_ce in centros_a_evaluar:
            g_ce = float(ton_series[(ce_vig_series == cod_ce) & (fam_series == "granel")].sum())
            e_ce = float(ton_series[(ce_vig_series == cod_ce) & (fam_series == "envasado")].sum())
            por_centro[cod_ce] = {"granel": g_ce, "envasado": e_ce}

        # 5. Calcular Objetivos por turno (oferta_planta / turnos_operativos)
        div_turnos = float(max(1, turnos_operativos))
        obj_gra_turno = round(tot_granel / div_turnos, 2)
        obj_env_turno = round(tot_envasado / div_turnos, 2)

        por_turno = {}
        for idx_t, nom_t in enumerate(turnos_nombres, start=1):
            if idx_t <= turnos_operativos:
                por_turno[nom_t] = {"granel": obj_gra_turno, "envasado": obj_env_turno}
            else:
                por_turno[nom_t] = {"granel": 0.0, "envasado": 0.0}

        # 6. Calcular Objetivos por Producto (Envasado vs Granel + Big Bag) — Global y por Centro
        productos_envasado = {}
        productos_granel_bigbag = {}
        productos_envasado_por_centro = {}
        productos_granel_por_centro = {}

        df_vigente["_nom_corto_u"] = df_vigente["mat_nom_corto"].fillna("").astype(str).str.strip().str.upper()
        df_vigente["_fam_l"] = fam_series
        df_vigente["_ton_v"] = ton_series
        df_vigente["_ce_u"] = ce_vig_series

        df_agrup_prod = (
            df_vigente.groupby(["_ce_u", "_nom_corto_u", "_fam_l"], as_index=False, sort=False)["_ton_v"]
            .sum()
        )
        for _, r_prod in df_agrup_prod.iterrows():
            ce_p = str(r_prod["_ce_u"]).strip().upper()
            nom_p = str(r_prod["_nom_corto_u"]).strip().upper()
            fam_p = str(r_prod["_fam_l"]).strip().lower()
            ton_p = float(r_prod["_ton_v"])

            if fam_p == "granel" or "BIG BAG" in nom_p:
                productos_granel_bigbag[nom_p] = productos_granel_bigbag.get(nom_p, 0.0) + ton_p
                dic_ce = productos_granel_por_centro.setdefault(ce_p, {})
                dic_ce[nom_p] = dic_ce.get(nom_p, 0.0) + ton_p
            elif fam_p == "envasado":
                productos_envasado[nom_p] = productos_envasado.get(nom_p, 0.0) + ton_p
                dic_ce = productos_envasado_por_centro.setdefault(ce_p, {})
                dic_ce[nom_p] = dic_ce.get(nom_p, 0.0) + ton_p

        return {
            "semana_oferta": semana_vigente,
            "oferta_planta": oferta_total,
            "turnos_operativos": turnos_operativos,
            "mix_planta": {"granel": tot_granel, "envasado": tot_envasado},
            "por_centro": por_centro,
            "por_turno": por_turno,
            "productos_envasado": productos_envasado,
            "productos_granel_bigbag": productos_granel_bigbag,
            "productos_envasado_por_centro": productos_envasado_por_centro,
            "productos_granel_por_centro": productos_granel_por_centro,
        }

    def calcular_metricas_dashboard_249(self, fecha_str: str) -> dict:
        """
        Calcula con condicionales todas las salidas de la fecha para la planta activa:
          - Cuánto de envasado y cuánto de granel (Total planta y por Centro de Expedición).
          - Cuánto ha salido por turno (1er, 2do y 3er turno).
          - Cuánto ha salido por Modalidad (Entregado, Retirado, Autoflete) y Mix Entregado. 
          - Cuánto ha salido por material/Producto y cuánto queda Por Cargar (desde ZSDMX389).
        """
        try:
            fecha_dt = datetime.strptime(fecha_str, "%Y-%m-%d")
        except Exception:
            fecha_dt = datetime.now()

        cfg_obj = self.calcular_oferta_planta_desde_parquet(fecha_dt=fecha_dt)
        semana_oferta = cfg_obj.get("semana_oferta")
        oferta_planta = float(cfg_obj.get("oferta_planta", 0.0))
        turnos_op = float(cfg_obj.get("turnos_operativos", 3.0))
        obj_mix_planta = cfg_obj.get("mix_planta", {"granel": 0.0, "envasado": 0.0})
        obj_por_centro = cfg_obj.get("por_centro", {})
        obj_por_turno = cfg_obj.get("por_turno", {})
        obj_prod_env = cfg_obj.get("productos_envasado", {})
        obj_prod_gra = cfg_obj.get("productos_granel_bigbag", {})

        df = self.df_249 if self.df_249 is not None else pd.DataFrame()

        # Factor de tendencia: si es hoy, proyecta sobre las horas transcurridas; si es día cerrado, factor = 1.0
        ahora = datetime.now()
        if fecha_dt.date() == ahora.date():
            horas_transcurridas = max(1.0, ahora.hour + (ahora.minute / 60.0))
            factor_tendencia = 24.0 / horas_transcurridas
        else:
            factor_tendencia = 1.0

        # ------------------------------------------------------------------
        # 1. CONDICIONALES: SALIDAS POR FAMILIA (envasado / granel) Y CENTRO
        # ------------------------------------------------------------------
        if not df.empty:
            fam_series = df["material_familia"].fillna("").astype(str).str.strip().str.lower()
            ce_series = df["c_exp"].fillna("").astype(str).str.strip().str.upper()
            ton_series = pd.to_numeric(df["ton"], errors="coerce").fillna(0.0)

            sal_granel_planta = float(ton_series[fam_series == "granel"].sum())
            sal_envasado_planta = float(ton_series[fam_series == "envasado"].sum())
        else:
            fam_series = pd.Series(dtype=str)
            ce_series = pd.Series(dtype=str)
            ton_series = pd.Series(dtype=float)
            sal_granel_planta = 0.0
            sal_envasado_planta = 0.0

        total_cargado = sal_granel_planta + sal_envasado_planta
        tendencia_global = total_cargado * factor_tendencia

        mix_planta = {
            "granel": {
                "salidas": sal_granel_planta,
                "objetivo": float(obj_mix_planta.get("granel", 0.0)),
            },
            "envasado": {
                "salidas": sal_envasado_planta,
                "objetivo": float(obj_mix_planta.get("envasado", 0.0)),
            },
        }

        # Caso por centro solo debe activarse si la planta tiene más de un centro (ej. Planta Tula con MX47 y MX57)
        codigos_dash = list(getattr(self.dashboard_widget, "codigos_sap", self.codigos_sap) or [])
        por_centro = {}
        if len(codigos_dash) > 1:
            for cod_ce in codigos_dash:
                cod_u = str(cod_ce).strip().upper()
                if not df.empty:
                    s_gra_ce = float(ton_series[(ce_series == cod_u) & (fam_series == "granel")].sum())
                    s_env_ce = float(ton_series[(ce_series == cod_u) & (fam_series == "envasado")].sum())
                else:
                    s_gra_ce = 0.0
                    s_env_ce = 0.0
                obj_ce = obj_por_centro.get(cod_u, {"granel": 0.0, "envasado": 0.0})
                por_centro[cod_u] = {
                    "granel": {"salidas": s_gra_ce, "objetivo": float(obj_ce.get("granel", 0.0))},
                    "envasado": {"salidas": s_env_ce, "objetivo": float(obj_ce.get("envasado", 0.0))},
                }

        # ------------------------------------------------------------------
        # 2. CONDICIONALES: SALIDAS POR TURNO (1er, 2do, 3er turno)
        # ------------------------------------------------------------------
        por_turno = {}
        turno_series = (
            df["turno_salida"].fillna("sin turno").astype(str).str.strip().str.lower()
            if not df.empty and "turno_salida" in df.columns
            else pd.Series(dtype=str)
        )

        # Normalizamos nombres de turno a minúsculas para empatar '1er Turno' (VT16) con '1er turno'
        for nom_t, rango_hr in [("1er turno", (0, 7)), ("2do turno", (7, 15)), ("3er turno", (15, 24))]:
            if not df.empty:
                s_gra_t = float(ton_series[(turno_series == nom_t) & (fam_series == "granel")].sum())
                s_env_t = float(ton_series[(turno_series == nom_t) & (fam_series == "envasado")].sum())
            else:
                s_gra_t = 0.0
                s_env_t = 0.0

            obj_t = obj_por_turno.get(nom_t, {"granel": 0.0, "envasado": 0.0})

            # Factor tendencia del turno (si es hoy y el turno sigue en curso, proyecta hasta fin del turno)
            hr_ini, hr_fin = rango_hr
            dur_turno = float(hr_fin - hr_ini)
            if fecha_dt.date() == ahora.date() and hr_ini <= ahora.hour < hr_fin:
                hrs_en_turno = max(0.5, (ahora.hour - hr_ini) + (ahora.minute / 60.0))
                f_tend_t = dur_turno / hrs_en_turno
            else:
                f_tend_t = 1.0

            por_turno[nom_t] = {
                "granel": {"salidas": s_gra_t, "objetivo": float(obj_t.get("granel", 0.0))},
                "envasado": {"salidas": s_env_t, "objetivo": float(obj_t.get("envasado", 0.0))},
                "factor_tend": f_tend_t,
            }

        # ------------------------------------------------------------------
        # 3. CONDICIONALES: SALIDAS POR MODALIDAD Y MIX ENTREGADO
        # ------------------------------------------------------------------
        modalidad_tot = {"ENTREGADO": 0.0, "RETIRADO": 0.0, "AUTOFLETE": 0.0}
        mix_entregado = {"granel": 0.0, "envasado": 0.0}

        if not df.empty:
            mod_raw = (
                df["modalidad"].fillna("").astype(str).str.strip().str.upper()
                if "modalidad" in df.columns
                else pd.Series("", index=df.index)
            )
            mask_ent = mod_raw.str.startswith("ENT")
            mask_ret = mod_raw.str.startswith("RET")
            mask_aut = mod_raw.str.startswith("AUT")

            modalidad_tot["ENTREGADO"] = float(ton_series[mask_ent].sum())
            modalidad_tot["RETIRADO"] = float(ton_series[mask_ret].sum())
            modalidad_tot["AUTOFLETE"] = float(ton_series[mask_aut].sum())

            mix_entregado["granel"] = float(ton_series[mask_ent & (fam_series == "granel")].sum())
            mix_entregado["envasado"] = float(ton_series[mask_ent & (fam_series == "envasado")].sum())

        # ------------------------------------------------------------------
        # 4. ARRIBOS Y PENDIENTES "POR CARGAR" (249.parquet + 389_en_proceso.parquet)
        # ------------------------------------------------------------------
        fecha_ref = fecha_dt.date()
        arribo_mas_1d = 0.0
        arribo_hoy = 0.0
        por_cargar_por_prod = {}
        por_cargar_por_prod_ce = {}

        # 4.1 Ya cargado (249.parquet) separado por 1_fch_planificacion (< fecha_ref vs == fecha_ref)
        if not df.empty:
            if "1_fch_planificacion" in df.columns:
                fch_plan_249 = pd.to_datetime(
                    df["1_fch_planificacion"], format="mixed", dayfirst=True, errors="coerce"
                ).dt.date
                mask_antiguo_249 = fch_plan_249.notna() & (fch_plan_249 < fecha_ref)
                mask_hoy_249 = fch_plan_249.isna() | (fch_plan_249 >= fecha_ref)
                arribo_mas_1d += float(ton_series[mask_antiguo_249].sum())
                arribo_hoy += float(ton_series[mask_hoy_249].sum())
            else:
                arribo_hoy += total_cargado

        # 4.2 Pendiente de carga (389_en_proceso.parquet) cuando la fecha consultada es hoy
        if fecha_ref == ahora.date():
            cods_sesion_u = {str(c).strip().upper() for c in (self.session_data.planta_gui_codigos or []) if str(c).strip()}
            cods_dash_u = {str(c).strip().upper() for c in codigos_dash if str(c).strip()}
            if cods_dash_u == cods_sesion_u:
                datos_389_dash = self.datos_totales
            else:
                datos_389_dash = obtener_tablero_389_en_proceso(
                    codigos_planta=codigos_dash,
                    ruta_base_drive=self.ruta_base_drive,
                )

            est_cargado = CATALOGO_ESTATUS_BASCULA["estatus_4"]["texto"].strip().lower()
            est_desp = CATALOGO_ESTATUS_BASCULA["estatus_5"]["texto"].strip().lower()
            for cam in datos_389_dash:
                estatus_cam = str(cam.get("estatus", "")).strip().lower()
                if estatus_cam in (est_cargado, est_desp):
                    continue
                ton_cam = float(cam.get("toneladas", 0.0))
                fch_p_str = str(cam.get("fch_planif", "")).strip()
                es_antiguo = False
                if fch_p_str:
                    for fmt_p in ("%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y"):
                        try:
                            dt_p = datetime.strptime(fch_p_str, fmt_p)
                            if dt_p.date() < fecha_ref:
                                es_antiguo = True
                            break
                        except ValueError:
                            continue
                if es_antiguo:
                    arribo_mas_1d += ton_cam
                else:
                    arribo_hoy += ton_cam

                mat_cam = str(cam.get("material", "")).strip().upper()
                ce_cam = str(cam.get("c_exp", "")).strip().upper()
                por_cargar_por_prod[mat_cam] = por_cargar_por_prod.get(mat_cam, 0.0) + ton_cam
                dic_pend_ce = por_cargar_por_prod_ce.setdefault(ce_cam, {})
                dic_pend_ce[mat_cam] = dic_pend_ce.get(mat_cam, 0.0) + ton_cam

        total_arribado = arribo_mas_1d + arribo_hoy
        total_por_cargar = max(0.0, total_arribado - total_cargado)

        # ------------------------------------------------------------------
        # 5. FILTROS DINÁMICOS (PRODUCTO / TURNO / CENTRO) PARA GRÁFICOS Y TABLAS
        # ------------------------------------------------------------------
        filtros = (
            self.dashboard_widget.obtener_filtros_activos()
            if hasattr(self, "dashboard_widget") and hasattr(self.dashboard_widget, "obtener_filtros_activos")
            else {"tipo_producto": "ambos", "turno": "todos", "centro": "todos"}
        )
        filtro_turno = str(filtros.get("turno", "todos")).strip().lower()
        filtro_centro = str(filtros.get("centro", "todos")).strip().upper()

        # Máscara combinada para gráficos y tablas de producto (los KPIs de col_izq permanecen estáticos)
        if not df.empty:
            mask_din = pd.Series(True, index=df.index)
            if filtro_turno != "todos":
                mask_din &= (turno_series == filtro_turno)
            if filtro_centro != "TODOS":
                mask_din &= (ce_series == filtro_centro)
            ton_din = ton_series[mask_din]
            fam_din = fam_series[mask_din]
            nom_corto_din = (
                df.loc[mask_din, "material_nom_corto"].fillna("").astype(str).str.strip().str.upper()
                if "material_nom_corto" in df.columns
                else pd.Series(dtype=str)
            )
        else:
            ton_din = pd.Series(dtype=float)
            fam_din = pd.Series(dtype=str)
            nom_corto_din = pd.Series(dtype=str)

        # Escala de objetivos y tendencia según Turno y Centro seleccionados
        if filtro_centro != "TODOS" and filtro_centro in obj_por_centro:
            base_obj_gra = float(obj_por_centro[filtro_centro].get("granel", 0.0))
            base_obj_env = float(obj_por_centro[filtro_centro].get("envasado", 0.0))
            obj_prod_env_din = cfg_obj.get("productos_envasado_por_centro", {}).get(filtro_centro, {})
            obj_prod_gra_din = cfg_obj.get("productos_granel_por_centro", {}).get(filtro_centro, {})
            pend_prod_din = por_cargar_por_prod_ce.get(filtro_centro, {})
        else:
            base_obj_gra = float(obj_mix_planta.get("granel", 0.0))
            base_obj_env = float(obj_mix_planta.get("envasado", 0.0))
            obj_prod_env_din = obj_prod_env
            obj_prod_gra_din = obj_prod_gra
            pend_prod_din = por_cargar_por_prod

        orden_turnos = {"1er turno": 1, "2do turno": 2, "3er turno": 3}
        if filtro_turno in orden_turnos:
            idx_t_sel = orden_turnos[filtro_turno]
            factor_obj_turno = (1.0 / max(1.0, turnos_op)) if idx_t_sel <= turnos_op else 0.0
            factor_tend_din = float(por_turno.get(filtro_turno, {}).get("factor_tend", 1.0))
            etq_turno = filtro_turno.replace("turno", "Turno")
        else:
            factor_obj_turno = 1.0
            factor_tend_din = factor_tendencia
            etq_turno = "Todos los turnos"

        sal_gra_din = float(ton_din[fam_din == "granel"].sum()) if not ton_din.empty else 0.0
        sal_env_din = float(ton_din[fam_din == "envasado"].sum()) if not ton_din.empty else 0.0
        obj_gra_din = base_obj_gra * factor_obj_turno
        obj_env_din = base_obj_env * factor_obj_turno

        etq_centro = filtro_centro if filtro_centro != "TODOS" else ", ".join(codigos_dash)
        subtitulo_graficos = f"{etq_turno}  ·  {etq_centro}" if etq_centro else etq_turno

        graficos_din = {
            "granel": {
                "salidas": sal_gra_din,
                "objetivo": obj_gra_din,
                "tendencia": sal_gra_din * factor_tend_din,
            },
            "envasado": {
                "salidas": sal_env_din,
                "objetivo": obj_env_din,
                "tendencia": sal_env_din * factor_tend_din,
            },
        }

        # ------------------------------------------------------------------
        # 6. CONDICIONALES: SALIDA POR PRODUCTO (ORDENADA DE MAYOR A MENOR POR CARGADO)
        # ------------------------------------------------------------------
        def _armar_filas_tabla_producto(dic_objetivos: dict, filtro_fam_extra: str = None) -> list:
            filas = []
            tot_carg = 0.0
            tot_obj = 0.0
            tot_pend = 0.0
            productos_vistos = set()

            for nom_prod, obj_val in dic_objetivos.items():
                nom_u = nom_prod.strip().upper()
                productos_vistos.add(nom_u)
                carg = float(ton_din[nom_corto_din == nom_u].sum()) if not ton_din.empty else 0.0
                obj_escalado = float(obj_val) * factor_obj_turno
                pend = sum(
                    v for k, v in pend_prod_din.items()
                    if nom_u == k or (nom_u in k.split(" / "))
                )
                tot_carg += carg
                tot_obj += obj_escalado
                tot_pend += pend
                filas.append({
                    "producto": nom_prod,
                    "cargado": carg,
                    "obj": obj_escalado,
                    "por_cargar": pend,
                    "es_total": False,
                })

            # Incluir cualquier otro producto con salida real que no estuviera en la plantilla fija
            if not ton_din.empty and filtro_fam_extra:
                if filtro_fam_extra == "ENVASADO_SIN_BIGBAG":
                    mask_extra = (fam_din == "envasado") & (~nom_corto_din.str.contains("BIG BAG"))
                else:
                    mask_extra = (fam_din == "granel") | (nom_corto_din.str.contains("BIG BAG"))

                for nom_real in sorted(nom_corto_din[mask_extra].unique()):
                    if not nom_real or nom_real in productos_vistos:
                        continue
                    carg_r = float(ton_din[nom_corto_din == nom_real].sum())
                    if carg_r <= 0:
                        continue
                    pend_r = sum(
                        v for k, v in pend_prod_din.items()
                        if nom_real == k or (nom_real in k.split(" / "))
                    )
                    tot_carg += carg_r
                    tot_pend += pend_r
                    filas.append({
                        "producto": nom_real,
                        "cargado": carg_r,
                        "obj": 0.0,
                        "por_cargar": pend_r,
                        "es_total": False,
                    })

            # Ordenar de mayor a menor según cargado (y desempate por objetivo y nombre)
            filas.sort(key=lambda x: (-x["cargado"], -x["obj"], x["producto"]))

            filas.append({
                "producto": "Total",
                "cargado": tot_carg,
                "obj": tot_obj,
                "por_cargar": tot_pend,
                "es_total": True,
            })
            return filas

        filas_env = _armar_filas_tabla_producto(obj_prod_env_din, filtro_fam_extra="ENVASADO_SIN_BIGBAG")
        filas_gra = _armar_filas_tabla_producto(obj_prod_gra_din, filtro_fam_extra="GRANEL_Y_BIGBAG")

        # Obtener estampa de tiempo de última actualización de 249.parquet
        rutas_249 = obtener_rutas_transaccion("249")
        arch_249 = rutas_249["archivo_parquet"]
        if os.path.exists(arch_249):
            ult_act_str = datetime.fromtimestamp(os.path.getmtime(arch_249)).strftime("%d/%m/%Y %H:%M:%S")
        else:
            ult_act_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        return {
            "fecha_dt": fecha_dt,
            "ultima_actualizacion": ult_act_str,
            "semana_oferta": semana_oferta,
            "total_cargado": total_cargado,
            "oferta_planta": oferta_planta,
            "tendencia_global": tendencia_global,
            "turnos_operativos": turnos_op,
            "factor_tendencia": factor_tendencia,
            "arribo_mas_1d": arribo_mas_1d,
            "arribo_hoy": arribo_hoy,
            "total_arribado": total_arribado,
            "total_por_cargar": total_por_cargar,
            "modalidad": modalidad_tot,
            "mix_entregado": mix_entregado,
            "mix_planta": mix_planta,
            "por_centro": por_centro,
            "por_turno": por_turno,
            "filtros": filtros,
            "subtitulo_graficos": subtitulo_graficos,
            "graficos": graficos_din,
            "filas_productos_envasado": filas_env,
            "filas_productos_granel": filas_gra,
        }

    def mostrar_mensaje_estado(self, msg: str, es_correcto: bool):
        """
        'aplicar_color_estado'.
        Muestra texto en la barra inferior (statusBar) con fondo y letra condicional.
        """
        if es_correcto:
            # Estado Válido / Éxito (Fondo Verde Claro, Texto Verde Oscuro)
            estilo = """
                QStatusBar { 
                    background-color: rgb(198, 239, 206); 
                    color: rgb(0, 97, 0); 
                    font-weight: bold; 
                }
            """
        else:
            # Estado Inválido / Error (Fondo Rosa, Texto Rojo Oscuro)
            estilo = """
                QStatusBar { 
                    background-color: rgb(255, 199, 206); 
                    color: rgb(156, 0, 6); 
                    font-weight: bold; 
                }
            """
        
        # Aplicamos el color y mandamos el texto a la pantalla
        self.statusBar().setStyleSheet(estilo)
        self.statusBar().showMessage(msg, 10000) # El 10000 indica que el mensaje se borrará solo a los 10 segundos


if __name__ == "__main__":
    app = QApplication(sys.argv)

    font = QFont("Arial", 12)
    app.setFont(font)
    
    # Usar el selector unificado (configura y hereda el .ico automáticamente)
    session_config = obtener_configuracion_inicial()
    
    if session_config:
        ventana = VentanaBasculaMain(session_config)
        print(f"🏢 Kiosko iniciado en {ventana.session_data.planta_gui_nombre} {ventana.session_data.planta_gui_codigos}")
        ventana.show()
        ventana.showMaximized()
        sys.exit(app.exec_())
    else:
        sys.exit(0)
