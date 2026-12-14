#gui_control_ingresos.py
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
from prevent_sleep import evitar_bloqueo_windows, restaurar_energia_windows
from manager_sap import SAPManager
from manager_descargas import DescargasManager, evaluar_descarga_diaria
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
FORMATOS_FECHA_SAP = (
    "%Y-%m-%d %H:%M:%S",
    "%d.%m.%Y %H:%M:%S",
    "%Y-%m-%d",
    "%d.%m.%Y",
)


def parsear_fecha_sap(fecha_texto: str):
    """Convierte una cadena de fecha proveniente de SAP o Parquet a datetime; retorna None si no coincide."""
    texto_limpio = str(fecha_texto or "").strip()
    if not texto_limpio:
        return None
    for formato_fecha in FORMATOS_FECHA_SAP:
        try:
            return datetime.strptime(texto_limpio, formato_fecha)
        except ValueError:
            continue
    return None


def normalizar_codigos_c_exp(codigos) -> list:
    """Devuelve una lista de centros de expedición (c_exp) limpios y en mayúsculas."""
    return [
        str(codigo).strip().upper()
        for codigo in (codigos or [])
        if codigo is not None and str(codigo).strip()
    ]


def es_transporte_valido(numero_transporte: str) -> bool:
    """Indica si el número de transporte es válido y no un marcador vacío o pendiente."""
    transporte_limpio = str(numero_transporte or "").strip()
    return bool(transporte_limpio) and transporte_limpio not in ("---", "PENDIENTE", "None")


def formatear_fecha_larga_es(fecha_dt: datetime) -> str:
    """Convierte un objeto datetime a formato largo en español (ej. 'domingo, 22 de noviembre de 2026')."""
    dia_semana = DIAS_SEMANA_ES[fecha_dt.weekday()]
    nombre_mes = MESES_ES[fecha_dt.month]
    return f"{dia_semana}, {fecha_dt.day} de {nombre_mes} de {fecha_dt.year}"


def obtener_tipo_unidad(clase_expedicion: str) -> str:
    """
    Devuelve 'full' o 'sencilla' a partir de clase_expedicion (F1, F2, F3, F4, F5, F7)
    consultando CATALOGO_UNIDADES.
    """
    clase_normalizada = str(clase_expedicion or "").strip().upper()
    info_unidad = CATALOGO_UNIDADES.get(clase_normalizada, {})
    return str(info_unidad.get("tipo_unidad", "sencilla")).strip().lower()


def obtener_lineas_planta(nombre_planta: str, gpo: str = "", ce: str = "") -> list:
    """Retorna la lista de configuraciones de líneas de carga para la planta/vista desde CATALOGO_PLANTAS."""
    planta_normalizada = str(nombre_planta or "").strip().upper()
    grupo_material_filtro = str(gpo or "").strip().lower()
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
        if grupo_material_filtro and str(config_linea.get("gpo", "")).lower() != grupo_material_filtro:
            continue
        if c_exp_filtro and str(config_linea.get("ce", "")).upper() != c_exp_filtro:
            continue
        lineas_filtradas.append(config_linea)
    return lineas_filtradas


def _normalizar_serie_id(serie: pd.Series) -> pd.Series:
    """Normaliza IDs de transporte/entrega quitando sufijo '.0' y ceros a la izquierda."""
    return (
        serie.fillna("")
        .astype(str)
        .str.strip()
        .str.replace(r"\.0$", "", regex=True)
        .str.lstrip("0")
    )


def obtener_pendientes_por_fecha_vt16(
    fecha_str: str,
    codigos_planta: list = None,
    ruta_base_drive: str = None,
    unidades_en_proceso_389: list = None,
    df_249_historico: pd.DataFrame = None,
) -> list:
    """
    Reconstruye al instante las unidades pendientes 'Por Cargar' al cierre de 'fecha_str'
    usando las columnas precalculadas en 249.parquet ('1_fch_planificacion', 'fch_sm_real'
    y 'estatus_carga_tiempo') + patio vigente de 389_en_proceso:
      1) Histórico (249 en memoria): estatus_carga_tiempo == 'REZAGADO' con
         1_fch_planificacion <= fecha_str y fch_sm_real > fecha_str (cero lecturas a disco).
      2) Patio vivo (389_en_proceso): unidades aún sin cargar cuyo arribo fue <= fecha_str.
      - Excluye estrictamente cualquier unidad cuyo arribo sea posterior a fecha_str (> fecha_str).
    """
    fecha_ref_str = str(fecha_str or "").strip()
    try:
        fecha_ref = datetime.strptime(fecha_ref_str, "%Y-%m-%d").date()
    except Exception:
        fecha_ref = datetime.now().date()
        fecha_ref_str = fecha_ref.strftime("%Y-%m-%d")
    hoy = datetime.now().date()

    pendientes = []
    transportes_contabilizados = set()
    transportes_cargados_hasta_fecha = set()

    # 1. Histórico vectorizado desde df_249_historico (ya recortado a 2 meses y precalculado)
    df_hist = (
        df_249_historico
        if df_249_historico is not None
        else obtener_df_249(codigos_planta=codigos_planta, fecha_sm=None, meses_atras=2)
    )
    if df_hist is not None and not df_hist.empty and "fch_sm_real" in df_hist.columns:
        serie_fch_sm = df_hist["fch_sm_real"].fillna("").astype(str).str.strip()
        serie_transp = (
            _normalizar_serie_id(df_hist["transporte"])
            if "transporte" in df_hist.columns
            else pd.Series("", index=df_hist.index)
        )

        # Registrar transportes ya cargados en o antes de fecha_ref para no duplicarlos desde 389
        mask_ya_cargados = (serie_fch_sm != "") & (serie_fch_sm <= fecha_ref_str)
        transportes_cargados_hasta_fecha.update(
            t for t in serie_transp[mask_ya_cargados].tolist() if t
        )

        # Filtro vectorizado ultrarrápido usando columna precalculada estatus_carga_tiempo
        serie_planif = (
            df_hist["1_fch_planificacion"].fillna("").astype(str).str.strip()
            if "1_fch_planificacion" in df_hist.columns
            else pd.Series("", index=df_hist.index)
        )
        if "estatus_carga_tiempo" in df_hist.columns:
            mask_rezagado = df_hist["estatus_carga_tiempo"].fillna("").astype(str) == "REZAGADO"
        else:
            mask_rezagado = (serie_planif != "") & (serie_fch_sm > serie_planif)

        mask_pend_249 = (
            mask_rezagado
            & (serie_planif != "")
            & (serie_planif <= fecha_ref_str)
            & (serie_fch_sm > fecha_ref_str)
        )
        df_pend = df_hist.loc[mask_pend_249]
        if not df_pend.empty:
            transp_pend = serie_transp.loc[mask_pend_249].tolist()
            c_exp_pend = df_pend["c_exp"].fillna("").astype(str).str.strip().str.upper().tolist()
            mat_pend = (
                df_pend["material_nom_corto"].fillna("").astype(str).str.strip().str.upper().tolist()
                if "material_nom_corto" in df_pend.columns
                else [""] * len(df_pend)
            )
            fam_pend = (
                df_pend["material_familia"].fillna("").astype(str).str.strip().str.lower().tolist()
                if "material_familia" in df_pend.columns
                else [""] * len(df_pend)
            )
            ton_pend = pd.to_numeric(df_pend["ton"], errors="coerce").fillna(0.0).tolist()
            planif_pend = serie_planif.loc[mask_pend_249].tolist()

            for t_norm, c_exp_val, mat_val, fam_val, ton_val, fch_p in zip(
                transp_pend, c_exp_pend, mat_pend, fam_pend, ton_pend, planif_pend
            ):
                if ton_val <= 0:
                    continue
                if t_norm:
                    transportes_contabilizados.add(t_norm)
                pendientes.append({
                    "transporte": t_norm,
                    "c_exp": c_exp_val,
                    "material": mat_val,
                    "gpo_material": fam_val,
                    "toneladas": float(ton_val),
                    "fch_planif": fch_p,
                    "fuente": "249_precalculado",
                })

    # 2. Patio vivo desde 389_en_proceso: unidades aún sin cargar hoy cuyo arribo fue <= fecha_ref
    if unidades_en_proceso_389 is None:
        unidades_en_proceso_389 = obtener_tablero_389_en_proceso(
            codigos_planta=codigos_planta,
            ruta_base_drive=ruta_base_drive,
        )

    estatus_cargado = CATALOGO_ESTATUS_BASCULA["estatus_4"]["texto"].strip().lower()
    estatus_despachado = CATALOGO_ESTATUS_BASCULA["estatus_5"]["texto"].strip().lower()

    for unidad in (unidades_en_proceso_389 or []):
        estatus_unidad = str(unidad.get("estatus", "") or "").strip().lower()
        if estatus_unidad in (estatus_cargado, estatus_despachado):
            continue

        t_raw = str(unidad.get("transporte", "") or "").strip()
        t_norm = re.sub(r"\.0$", "", t_raw).lstrip("0") if t_raw else ""
        if t_norm and (t_norm in transportes_contabilizados or t_norm in transportes_cargados_hasta_fecha):
            continue

        fch_dt = parsear_fecha_sap(unidad.get("fch_planif", ""))
        if fch_dt is not None:
            if fch_dt.date() > fecha_ref:
                continue
            fch_planif_str = fch_dt.strftime("%Y-%m-%d")
        else:
            if fecha_ref != hoy:
                continue
            fch_planif_str = ""

        ton_val = float(unidad.get("toneladas", 0.0) or 0.0)
        if ton_val <= 0:
            continue

        pendientes.append({
            "transporte": t_norm,
            "c_exp": str(unidad.get("c_exp", "") or "").strip().upper(),
            "material": str(unidad.get("material", "") or "").strip().upper(),
            "gpo_material": str(unidad.get("gpo_material", "") or "").strip().lower(),
            "toneladas": ton_val,
            "fch_planif": fch_planif_str,
            "fuente": "389_vivo",
        })

    return pendientes


def calcular_unidades_por_hora_249(
    codigos_planta: list,
    capacidades_lineas: list,
    fecha_sm: str = None,
    ahora: datetime = None,
) -> dict:
    """
    Calcula las unidades únicas salidas por hora desde '249.parquet' para cada línea
    de carga configurada en CATALOGO_PLANTAS ('capacidades_lineas'), filtrando por
    centro de expedición ('ce') y familia de material ('gpo').
    """
    fecha_actual = ahora or datetime.now()
    fecha_consulta = str(fecha_sm or fecha_actual.strftime("%Y-%m-%d")).strip()

    if fecha_consulta == fecha_actual.strftime("%Y-%m-%d"):
        horas_transcurridas = max(1.0, fecha_actual.hour + (fecha_actual.minute / 60.0))
    else:
        horas_transcurridas = 24.0

    df_salidas_249 = obtener_df_249(codigos_planta=codigos_planta, fecha_sm=fecha_consulta)
    resultados_por_linea = {}

    if not df_salidas_249.empty:
        serie_transporte = (
            _normalizar_serie_id(df_salidas_249["transporte"])
            if "transporte" in df_salidas_249.columns
            else pd.Series("", index=df_salidas_249.index)
        )
        serie_entrega = (
            _normalizar_serie_id(df_salidas_249["entrega"])
            if "entrega" in df_salidas_249.columns
            else pd.Series("", index=df_salidas_249.index)
        )
        df_salidas_249 = df_salidas_249.copy()
        df_salidas_249["_clave_unidad_unica"] = serie_transporte.where(
            serie_transporte != "",
            "REM_" + serie_entrega,
        )
        df_salidas_249["_c_exp_norm"] = df_salidas_249["c_exp"].fillna("").astype(str).str.strip().str.upper()
        df_salidas_249["_familia_norm"] = (
            df_salidas_249["material_familia"].fillna("").astype(str).str.strip().str.lower()
            if "material_familia" in df_salidas_249.columns
            else pd.Series("", index=df_salidas_249.index)
        )

    for configuracion_linea in (capacidades_lineas or []):
        id_linea = str(configuracion_linea.get("id_linea") or configuracion_linea.get("nombre") or "").strip()
        nombre_linea = str(configuracion_linea.get("nombre", id_linea)).strip()
        centro_linea = str(configuracion_linea.get("ce", "")).strip().upper()
        grupo_linea = str(configuracion_linea.get("gpo", "")).strip().lower()

        unidades_salidas = 0
        if not df_salidas_249.empty:
            mascara_linea = pd.Series(True, index=df_salidas_249.index)
            if centro_linea:
                mascara_linea = mascara_linea & (df_salidas_249["_c_exp_norm"] == centro_linea)
            if grupo_linea:
                mascara_linea = mascara_linea & (df_salidas_249["_familia_norm"] == grupo_linea)

            df_linea = df_salidas_249[mascara_linea]
            if not df_linea.empty:
                unidades_salidas = int(df_linea["_clave_unidad_unica"].nunique())

        unidades_por_hora = round(unidades_salidas / horas_transcurridas, 1) if unidades_salidas > 0 else 0.0
        resultados_por_linea[id_linea] = {
            "id_linea": id_linea,
            "nombre": nombre_linea,
            "ce": centro_linea,
            "gpo": grupo_linea,
            "unidades_salidas": unidades_salidas,
            "horas_transcurridas": horas_transcurridas,
            "unidades_por_hora": unidades_por_hora,
        }

    return resultados_por_linea


class GraficoBarraSobrepuestaWidget(QWidget):
    """
    Gráfico de barras verticales 100% sobrepuestas estilo Power BI / Excel:
      - Barra externa (Oferta / Objetivo): gris pastel (#D9D9D9) con borde del mismo color.
      - Barra interna (Salidas / Cargado): verde pastel (#DCF0D5) sin borde, superpuesta al centro.
    """
    def __init__(self, titulo: str, parent=None):
        """Inicializa el widget de gráfico de barras sobrepuestas con título y valores en cero."""
        super().__init__(parent)
        self.titulo = titulo
        self.subtitulo = ""
        self.objetivo = 0.0
        self.salidas = 0.0
        self.tendencia = 0.0
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def actualizar_datos(self, objetivo: float, salidas: float, tendencia: float = 0.0, subtitulo: str = ""):
        """Actualiza los valores de objetivo, salidas, tendencia y subtítulo, y solicita repintar el gráfico."""
        self.objetivo = max(0.0, float(objetivo or 0.0))
        self.salidas = max(0.0, float(salidas or 0.0))
        self.tendencia = max(0.0, float(tendencia or 0.0))
        self.subtitulo = str(subtitulo or "")
        self.update()

    def _path_barra_top_redondeado(self, rect: QRectF, radio: float) -> QPainterPath:
        """Construye un QPainterPath rectangular con solo las esquinas superiores redondeadas."""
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
        """Dibuja la tarjeta, las barras sobrepuestas (objetivo vs salidas), etiquetas y pie de cumplimiento."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        ancho_widget = self.width()
        alto_widget = self.height()

        # Tarjeta contenedora limpia
        rect_tarjeta = QRectF(0.5, 0.5, ancho_widget - 1.0, alto_widget - 1.0)
        painter.setPen(QPen(QColor("#CBD5E1"), 1.0))
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRoundedRect(rect_tarjeta, 10.0, 10.0)

        # Título y subtítulo
        painter.setPen(QColor("#334155"))
        painter.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        painter.drawText(
            QRectF(12, 8, ancho_widget - 24, 24),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            self.titulo,
        )

        tope_superior = 34.0
        if self.subtitulo:
            painter.setPen(QColor("#64748B"))
            painter.setFont(QFont("Segoe UI", 8))
            painter.drawText(
                QRectF(12, 30, ancho_widget - 24, 16),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                self.subtitulo,
            )
            tope_superior = 48.0

        alto_pie = 34.0
        pos_y_base = float(alto_widget) - alto_pie
        tope_maximo_barra = tope_superior + 24.0
        alto_maximo_barra = max(30.0, pos_y_base - tope_maximo_barra)

        # Línea base horizontal
        painter.setPen(QPen(QColor("#CBD5E1"), 1.5))
        painter.drawLine(int(24), int(pos_y_base), int(ancho_widget - 24), int(pos_y_base))

        # Ancho de barra proporcional y equilibrado
        ancho_barra = max(84.0, min(148.0, (ancho_widget - 60.0) * 0.42))
        pos_x_barra = (ancho_widget - ancho_barra) / 2.0

        valor_maximo = max(self.objetivo, self.salidas)
        if valor_maximo <= 0:
            painter.setPen(QColor("#94A3B8"))
            painter.setFont(QFont("Segoe UI", 10))
            painter.drawText(
                QRectF(12, tope_superior, ancho_widget - 24, pos_y_base - tope_superior),
                Qt.AlignmentFlag.AlignCenter,
                "Sin datos para este filtro",
            )
        else:
            escala_maxima = valor_maximo * 1.02
            alto_objetivo = (self.objetivo / escala_maxima) * alto_maximo_barra if self.objetivo > 0 else 0.0
            alto_salidas = (self.salidas / escala_maxima) * alto_maximo_barra if self.salidas > 0 else 0.0
            if self.salidas > 0:
                alto_salidas = max(alto_salidas, 4.0)

            grosor_borde_px = 5.0
            pos_y_objetivo = pos_y_base - alto_objetivo
            pos_y_salidas = pos_y_base - alto_salidas

            # 1. Barra externa: oferta_planta (gris pastel con borde del mismo color)
            if alto_objetivo > 0:
                rect_objetivo = QRectF(pos_x_barra, pos_y_objetivo, ancho_barra, alto_objetivo)
                path_objetivo = self._path_barra_top_redondeado(rect_objetivo, 6.0)
                lapiz_objetivo = QPen(QColor("#D9D9D9"), grosor_borde_px)
                lapiz_objetivo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(lapiz_objetivo)
                painter.setBrush(QBrush(QColor("#D9D9D9")))
                painter.drawPath(path_objetivo)

            # 2. Barra interna sobrepuesta: salidas (verde pastel sin borde, con el mismo redondeo superior)
            if alto_salidas > 0:
                margen_interno = grosor_borde_px if alto_objetivo > 0 else 0.0
                pos_x_salidas = pos_x_barra + margen_interno
                ancho_salidas = max(12.0, ancho_barra - 2.0 * margen_interno)
                rect_salidas = QRectF(pos_x_salidas, pos_y_salidas, ancho_salidas, alto_salidas)
                path_salidas = self._path_barra_top_redondeado(rect_salidas, 6.0)
                painter.setPen(Qt.PenStyle.NoPen)
                color_verde = (
                    QColor("#C6E8BC")
                    if (self.objetivo > 0 and self.salidas >= self.objetivo)
                    else QColor("#DCF0D5")
                )
                painter.setBrush(QBrush(color_verde))
                painter.drawPath(path_salidas)

            # 3. Etiquetas numéricas con control anti-empalme
            texto_objetivo = f"{self.objetivo:,.0f}"
            texto_salidas = f"{self.salidas:,.0f}"

            ancho_etiqueta = max(ancho_barra + 40.0, 120.0)
            pos_x_etiqueta = (ancho_widget - ancho_etiqueta) / 2.0

            hay_colision_etiquetas = (
                alto_objetivo > 0
                and alto_salidas > 0
                and abs(pos_y_salidas - pos_y_objetivo) < 22.0
            )

            if alto_objetivo > 0:
                pos_y_texto_objetivo = pos_y_objetivo - 24.0
                if hay_colision_etiquetas and self.salidas >= self.objetivo:
                    pos_y_texto_objetivo = pos_y_salidas - 42.0 if alto_salidas < 28 else pos_y_objetivo - 24.0
                painter.setPen(QColor("#334155"))
                painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                painter.drawText(
                    QRectF(pos_x_etiqueta, max(tope_superior - 2.0, pos_y_texto_objetivo), ancho_etiqueta, 20.0),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                    texto_objetivo,
                )

            if alto_salidas > 0:
                if hay_colision_etiquetas and alto_salidas >= 26.0:
                    # Dibujar dentro de la parte superior de la barra verde para no empalmar con el objetivo
                    pos_y_texto_salidas = pos_y_salidas + 4.0
                    alineacion_salidas = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
                    painter.setPen(QColor("#14532D"))
                else:
                    pos_y_texto_salidas = pos_y_salidas - 22.0
                    alineacion_salidas = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom
                    painter.setPen(QColor("#1E293B"))
                painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                painter.drawText(
                    QRectF(pos_x_etiqueta, max(tope_superior, pos_y_texto_salidas), ancho_etiqueta, 20.0),
                    alineacion_salidas,
                    texto_salidas,
                )

        # 4. Pie con tendencia de tonelaje, tendencia de cumplimiento al cierre y leyenda compacta
        porcentaje_tend_cumplimiento = (self.tendencia / self.objetivo * 100.0) if self.objetivo > 0 else None
        texto_tend_cumplimiento = f"{porcentaje_tend_cumplimiento:.0f}%" if porcentaje_tend_cumplimiento is not None else "--"
        if porcentaje_tend_cumplimiento is None:
            color_cumplimiento = "#475569"
        elif porcentaje_tend_cumplimiento >= 80:
            color_cumplimiento = "#15803D"
        elif porcentaje_tend_cumplimiento >= 55:
            color_cumplimiento = "#B45309"
        else:
            color_cumplimiento = "#DC2626"

        pos_y_pie = pos_y_base + 6.0
        # Leyenda izquierda + métricas derecha/centro
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        painter.setPen(QColor(color_cumplimiento))
        texto_resumen = f"Tend: {self.tendencia:,.0f} ton   |   Tend Cump: {texto_tend_cumplimiento}"
        painter.drawText(
            QRectF(12, pos_y_pie, ancho_widget - 24, 22),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            texto_resumen,
        )

        # Mini leyenda discreta en esquina superior derecha
        pos_y_leyenda = 12.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#D9D9D9")))
        painter.drawRoundedRect(QRectF(ancho_widget - 118, pos_y_leyenda + 2, 9, 9), 2, 2)
        painter.setBrush(QBrush(QColor("#DCF0D5")))
        painter.drawRoundedRect(QRectF(ancho_widget - 64, pos_y_leyenda + 2, 9, 9), 2, 2)
        painter.setPen(QColor("#64748B"))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(
            QRectF(ancho_widget - 106, pos_y_leyenda - 1, 40, 14),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Obj",
        )
        painter.drawText(
            QRectF(ancho_widget - 52, pos_y_leyenda - 1, 46, 14),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Salidas",
        )


class DashboardSalidasWidget(QWidget):
    """
    Dashboard minimalista en PyQt5 para visualizar en tiempo real las salidas
    de la planta desde 249.parquet (cruzado con VT16 y pendientes Por Cargar de ZSDMX389).
    """
    def __init__(self, parent_window: "VentanaBasculaMain"):
        """Inicializa el widget del Dashboard vinculándolo a la ventana principal de báscula."""
        super().__init__(parent_window)
        self.parent_win = parent_window
        self.nombre_planta = parent_window.nombre_planta
        self.codigos_sap = list(parent_window.codigos_sap or [])
        self._init_ui()

    def _crear_frm_card(self, color_fondo: str = "#FFFFFF", color_borde: str = "#E2E8F0") -> QFrame:
        """Crea un contenedor QFrame con estilo de tarjeta (fondo, borde redondeado y etiquetas transparentes)."""
        frm_tarjeta = QFrame()
        frm_tarjeta.setStyleSheet(
            f"QFrame {{ background-color: {color_fondo}; border: 1px solid {color_borde}; border-radius: 10px; }}"
            f"QLabel {{ border: none; background: transparent; }}"
        )
        return frm_tarjeta

    def _crear_tabla_compacta(self, encabezados: list, cantidad_filas: int) -> QTableWidget:
        """Construye un QTableWidget de solo lectura y diseño limpio para bloques de métricas y productos."""
        tabla_compacta = QTableWidget(cantidad_filas, len(encabezados))
        tabla_compacta.setHorizontalHeaderLabels(encabezados)
        tabla_compacta.verticalHeader().setVisible(False)
        tabla_compacta.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tabla_compacta.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        tabla_compacta.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        tabla_compacta.setShowGrid(False)
        tabla_compacta.setAlternatingRowColors(False)
        tabla_compacta.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for indice_columna in range(1, len(encabezados)):
            tabla_compacta.horizontalHeader().setSectionResizeMode(
                indice_columna, QHeaderView.ResizeMode.ResizeToContents
            )
        tabla_compacta.setStyleSheet("""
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
        return tabla_compacta

    def _init_ui(self):
        """Construye la interfaz completa del Dashboard (encabezado, KPIs, selectores, gráficos y tablas de producto)."""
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
        c_exp_session = set(
            normalizar_codigos_c_exp(getattr(self.parent_win.session_data, "planta_gui_codigos", []))
        )
        indice_inicial_combo = 0
        for nombre_planta_cat, info_planta in CATALOGO_PLANTAS.items():
            if not info_planta.get("activo", False):
                continue
            codigos_c_exp = normalizar_codigos_c_exp(info_planta.get("codigos", []))
            nombre_centro = info_planta.get("nombre_centro", nombre_planta_cat)
            etiqueta_combo = f"{nombre_centro} ({', '.join(codigos_c_exp)})" if codigos_c_exp else nombre_centro
            self.cmb_planta_seleccionada.addItem(
                etiqueta_combo,
                {"nombre_planta": nombre_planta_cat, "codigos": codigos_c_exp},
            )
            if c_exp_session and set(codigos_c_exp) == c_exp_session:
                indice_inicial_combo = self.cmb_planta_seleccionada.count() - 1
            elif not c_exp_session and nombre_planta_cat == self.nombre_planta:
                indice_inicial_combo = self.cmb_planta_seleccionada.count() - 1
        self.cmb_planta_seleccionada.setCurrentIndex(indice_inicial_combo)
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
        self.date_picker.setMinimumDate(QDate.currentDate().addMonths(-2))
        self.date_picker.setMaximumDate(QDate.currentDate())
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
        self.btn_sync_sap.clicked.connect(self.parent_win.solicitar_sincronizacion_sap_manual)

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

    def _agregar_par_metrica(
        self,
        grid: QGridLayout,
        fila: int,
        etiqueta: str,
        valor_inicial: str,
        color_valor: str,
        bold: bool = False,
    ) -> QLabel:
        """
        Agrega un par de etiquetas ('etiqueta fija' + 'valor') en una fila de un QGridLayout.
        'Par' se refiere al conjunto de dos QLabel por fila (izquierda: descripción fija; derecha: valor numérico).
        Retorna solo el QLabel del valor para actualizarlo después, ya que el texto izquierdo no cambia.
        """
        lbl_etiqueta = QLabel(etiqueta)
        lbl_etiqueta.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold if bold else QFont.Weight.Normal))
        lbl_etiqueta.setStyleSheet("color: #475569;")

        lbl_valor = QLabel(valor_inicial)
        lbl_valor.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lbl_valor.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold if bold else QFont.Weight.Normal))
        lbl_valor.setStyleSheet(f"color: {color_valor};")

        grid.addWidget(lbl_etiqueta, fila, 0)
        grid.addWidget(lbl_valor, fila, 1)
        return lbl_valor

    def _agregar_par_dinamico(self, grid: QGridLayout, fila: int, etiqueta: str, valor_inicial: str):
        """
        Agrega un par de etiquetas ('etiqueta' + 'valor') en una fila de un QGridLayout.
        'Par' significa la pareja de QLabel (descripción a la izquierda, cantidad a la derecha).
        A diferencia de _agregar_par_metrica, retorna ambos QLabel (lbl_etiqueta, lbl_valor) porque la etiqueta
        izquierda también cambia dinámicamente (ej. actualizar porcentajes como 'Entregado (65%)').
        """
        lbl_etiqueta = QLabel(etiqueta)
        lbl_etiqueta.setFont(QFont("Segoe UI", 10))
        lbl_etiqueta.setStyleSheet("color: #334155;")

        lbl_valor = QLabel(valor_inicial)
        lbl_valor.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lbl_valor.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_valor.setStyleSheet("color: #0F172A;")

        grid.addWidget(lbl_etiqueta, fila, 0)
        grid.addWidget(lbl_valor, fila, 1)
        return lbl_etiqueta, lbl_valor

    def _crear_frm_bloque_mix(
        self,
        parent_layout: QVBoxLayout,
        titulo: str,
        color_fondo_header: str,
        color_texto_header: str,
    ) -> QTableWidget:
        """
        Crea una tarjeta (QFrame) con encabezado de color y una tabla compacta de 3 filas
        (granel, envasado, Total) para mostrar Salidas vs Objetivo, Cumplimiento y Tendencia,
        la agrega a parent_layout y retorna el QTableWidget para poblarlo con _poblar_tabla_mix.
        """
        frm_bloque_mix = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        layout_bloque = QVBoxLayout(frm_bloque_mix)
        layout_bloque.setContentsMargins(8, 6, 8, 6)
        layout_bloque.setSpacing(2)

        lbl_titulo = QLabel(titulo)
        lbl_titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_titulo.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_titulo.setStyleSheet(
            f"background-color: {color_fondo_header}; color: {color_texto_header}; padding: 4px; border-radius: 4px;"
        )
        layout_bloque.addWidget(lbl_titulo)

        tabla_mix = self._crear_tabla_compacta(["Gpo Mat", "Salidas", "Objetivo", "Cump", "Tend"], 3)
        tabla_mix.setFixedHeight(104)
        layout_bloque.addWidget(tabla_mix)
        parent_layout.addWidget(frm_bloque_mix)
        return tabla_mix

    def _crear_frm_bloque_productos(self, parent_layout: QHBoxLayout, titulo: str):
        """
        Crea una tarjeta (QFrame) con encabezado y tabla de desglose por producto
        (columnas: Modo, Producto, Cargado, Obj, % Cump, Por Cargar), la agrega a parent_layout
        y retorna (frm_bloque_productos, tabla_productos) para mostrar/ocultar la tarjeta y llenar sus filas.
        """
        frm_bloque_productos = self._crear_frm_card("#FFFFFF", "#CBD5E1")
        layout_bloque = QVBoxLayout(frm_bloque_productos)
        layout_bloque.setContentsMargins(8, 6, 8, 6)
        layout_bloque.setSpacing(4)

        lbl_titulo = QLabel(titulo)
        lbl_titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_titulo.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_titulo.setStyleSheet(
            "background-color: #336B78; color: #FFFFFF; padding: 5px; border-radius: 4px;"
        )
        layout_bloque.addWidget(lbl_titulo)

        tabla_productos = self._crear_tabla_compacta(["Modo", "Producto", "Cargado", "Obj", "% Cump", "Por Cargar"], 0)
        tabla_productos.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        tabla_productos.setColumnWidth(0, 92)
        tabla_productos.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for indice_columna in range(2, 6):
            tabla_productos.horizontalHeader().setSectionResizeMode(
                indice_columna, QHeaderView.ResizeMode.ResizeToContents
            )
        layout_bloque.addWidget(tabla_productos)
        parent_layout.addWidget(frm_bloque_productos, stretch=1)
        return frm_bloque_productos, tabla_productos

    def _ir_ayer(self):
        """Cambia la fecha del selector al día de ayer y actualiza el rango permitido (últimos 2 meses)."""
        hoy = QDate.currentDate()
        self.date_picker.setMinimumDate(hoy.addMonths(-2))
        self.date_picker.setMaximumDate(hoy)
        self.date_picker.setDate(hoy.addDays(-1))

    def _ir_hoy(self):
        """Restablece la fecha del selector al día actual y actualiza el rango permitido (últimos 2 meses)."""
        hoy = QDate.currentDate()
        self.date_picker.setMinimumDate(hoy.addMonths(-2))
        self.date_picker.setMaximumDate(hoy)
        self.date_picker.setDate(hoy)

    def _on_date_changed(self, qdate: QDate):
        """Filtra en memoria los datos de 249 y recalcula el Dashboard al instante al cambiar la fecha."""
        fecha_str = qdate.toString("yyyy-MM-dd")
        self.parent_win.cargar_df_249(fecha_str=fecha_str, recargar_parquet=False)

    def _reconstruir_selector_centros(self):
        """Crea o esconde los botones de Centro según si la planta tiene más de un centro (ej. Tula MX47/MX57)."""
        for boton in list(self.grp_filtro_centro.buttons()):
            self.grp_filtro_centro.removeButton(boton)
        while self.lay_filtro_centro.count():
            item_layout = self.lay_filtro_centro.takeAt(0)
            if item_layout.widget() is not None:
                item_layout.widget().deleteLater()

        if len(self.codigos_sap) > 1:
            separador_centro = QFrame()
            separador_centro.setFrameShape(QFrame.Shape.VLine)
            separador_centro.setStyleSheet("color: #CBD5E1;")
            self.lay_filtro_centro.addWidget(separador_centro)

            lbl_centro = QLabel("Centro:")
            lbl_centro.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            lbl_centro.setStyleSheet("color: #475569;")
            self.lay_filtro_centro.addWidget(lbl_centro)

            opciones_centro = [("Todos", "todos")] + [
                (codigo, codigo) for codigo in normalizar_codigos_c_exp(self.codigos_sap)
            ]
            for indice_boton, (etiqueta, valor_centro) in enumerate(opciones_centro):
                boton = QPushButton(etiqueta)
                boton.setCheckable(True)
                boton.setProperty("filtro_val", valor_centro)
                boton.setStyleSheet(self._pill_style_filtros)
                if indice_boton == 0:
                    boton.setChecked(True)
                self.grp_filtro_centro.addButton(boton)
                self.lay_filtro_centro.addWidget(boton)
            self.widget_filtro_centro.setVisible(True)
        else:
            self.widget_filtro_centro.setVisible(False)

    def obtener_filtros_activos(self) -> dict:
        """
        Lee los botones seleccionados en Producto, Turno y Centro y devuelve sus valores activos.
        Lo utiliza calcular_metricas_dashboard_249 para filtrar self.df_249 y escalar objetivos/tendencias
        de los gráficos y tablas de producto, e indica a renderizar_metricas qué bloques mostrar/ocultar.
        """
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
        self.parent_win.cargar_df_249(recargar_parquet=True)

    def obtener_fecha_seleccionada_str(self) -> str:
        """Devuelve la fecha seleccionada actualmente en el date_picker con formato 'yyyy-MM-dd'."""
        return self.date_picker.date().toString("yyyy-MM-dd")

    def _poblar_tabla_mix(
        self,
        tabla: QTableWidget,
        salidas_granel: float,
        objetivo_granel: float,
        salidas_envasado: float,
        objetivo_envasado: float,
        factor_tendencia: float,
    ):
        """Llena una tabla compacta de mix (granel, envasado y Total) con salidas, objetivo, cumplimiento y tendencia."""
        filas_datos = [
            ("granel", salidas_granel, objetivo_granel, False),
            ("envasado", salidas_envasado, objetivo_envasado, False),
            ("Total", salidas_granel + salidas_envasado, objetivo_granel + objetivo_envasado, True),
        ]
        for indice_fila, (etiqueta, salidas, objetivo, es_total) in enumerate(filas_datos):
            porcentaje_cumplimiento = (salidas / objetivo * 100.0) if objetivo > 0 else 0.0
            tendencia_proyectada = salidas * factor_tendencia
            valores_celdas = [
                etiqueta,
                f"{salidas:,.0f}",
                f"{objetivo:,.0f}" if objetivo > 0 else "-",
                f"{porcentaje_cumplimiento:.0f}%" if objetivo > 0 else "-",
                f"{tendencia_proyectada:,.0f}",
            ]
            for indice_col, texto_celda in enumerate(valores_celdas):
                item = QTableWidgetItem(texto_celda)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                    if indice_col == 0
                    else Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
                if es_total:
                    item.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                    item.setBackground(QColor("#F8FAFC"))
                tabla.setItem(indice_fila, indice_col, item)
            tabla.setRowHeight(indice_fila, 24)

    def _poblar_tabla_productos(self, tabla: QTableWidget, lista_filas: list):
        """
        Llena la tabla de salidas por producto con:
          - Columna 0 ('Modo'): Toggle independiente por producto (Auto / Manual).
          - Columnas 1..5 ('Producto', 'Cargado', 'Obj', '% Cump', 'Por Cargar') con formato condicional.
        """
        tabla.setRowCount(0)
        tabla.setRowCount(len(lista_filas))

        es_planta_operativa = (
            str(self.nombre_planta or "").strip().upper()
            == str(getattr(self.parent_win, "nombre_planta", "") or "").strip().upper()
        )

        for indice_fila, fila in enumerate(lista_filas):
            nombre_producto = fila["producto"]
            toneladas_cargadas = fila["cargado"]
            toneladas_objetivo = fila["obj"]
            toneladas_por_cargar = fila["por_cargar"]
            es_total = fila.get("es_total", False)

            porcentaje_cumplimiento = (toneladas_cargadas / toneladas_objetivo * 100.0) if toneladas_objetivo > 0 else None
            texto_cumplimiento = f"{porcentaje_cumplimiento:.0f}%" if porcentaje_cumplimiento is not None else ""
            texto_objetivo = f"{toneladas_objetivo:,.0f}" if toneladas_objetivo > 0 else ""

            # Columna 0: Modo (Toggle independiente por producto)
            item_modo = QTableWidgetItem("")
            item_modo.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if es_total:
                item_modo.setBackground(QColor("#F1F5F9"))
                tabla.setItem(indice_fila, 0, item_modo)
            else:
                item_modo.setBackground(QColor("#F8FAFC"))
                tabla.setItem(indice_fila, 0, item_modo)

                estado_auto_producto = self.parent_win.obtener_estado_auto_producto(
                    self.nombre_planta, nombre_producto
                )
                contenedor_modo = QWidget()
                contenedor_modo.setStyleSheet("background: transparent;")
                layout_modo = QHBoxLayout(contenedor_modo)
                layout_modo.setContentsMargins(0, 0, 0, 0)
                layout_modo.setSpacing(0)
                layout_modo.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

                btn_modo_producto = QPushButton()
                btn_modo_producto.setCheckable(True)
                btn_modo_producto.setChecked(estado_auto_producto)
                btn_modo_producto.setFixedSize(74, 22)
                self.parent_win._actualizar_estilo_toggle(
                    btn_modo_producto, estado_auto_producto, compacto=True
                )

                if es_planta_operativa:
                    btn_modo_producto.setEnabled(True)
                    btn_modo_producto.setToolTip(
                        f"Activar o desactivar llamado automático para el producto '{nombre_producto}'"
                    )
                    planta_actual = self.nombre_planta
                    producto_actual = nombre_producto

                    def _on_click_modo_producto(
                        checked,
                        boton=btn_modo_producto,
                        planta_ref=planta_actual,
                        producto_ref=producto_actual,
                    ):
                        # Actualizar estilo antes de disparar la evaluación para evitar tocar widgets reconstruidos
                        self.parent_win._actualizar_estilo_toggle(boton, bool(checked), compacto=True)
                        self.parent_win.cambiar_modo_automatico_producto(
                            planta_ref, producto_ref, bool(checked)
                        )

                    btn_modo_producto.clicked.connect(_on_click_modo_producto)
                else:
                    btn_modo_producto.setEnabled(False)
                    btn_modo_producto.setToolTip(
                        f"El modo automático solo puede modificarse para la planta operativa activa "
                        f"({self.parent_win.nombre_planta})."
                    )

                layout_modo.addWidget(btn_modo_producto)
                tabla.setCellWidget(indice_fila, 0, contenedor_modo)

            valores_fila = [
                nombre_producto,
                f"{toneladas_cargadas:,.0f}",
                texto_objetivo,
                texto_cumplimiento,
                f"{toneladas_por_cargar:,.0f}",
            ]
            for indice_col, texto_celda in enumerate(valores_fila):
                columna_tabla = indice_col + 1
                item = QTableWidgetItem(texto_celda)
                if indice_col == 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                if es_total:
                    item.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                    item.setBackground(QColor("#F1F5F9"))
                else:
                    if indice_col == 0:
                        item.setBackground(QColor("#F8FAFC"))
                        item.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))

                # Color condicional en columna % Cump (indice_col == 3 -> columna_tabla == 4)
                if indice_col == 3 and porcentaje_cumplimiento is not None:
                    item.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                    if porcentaje_cumplimiento >= 80:
                        item.setBackground(QColor("#86EFAC"))
                        item.setForeground(QColor("#14532D"))
                    elif porcentaje_cumplimiento >= 55:
                        item.setBackground(QColor("#FDE68A"))
                        item.setForeground(QColor("#713F12"))
                    else:
                        item.setBackground(QColor("#FECACA"))
                        item.setForeground(QColor("#7F1D1D"))

                # Color rojo en columna Por Cargar (indice_col == 4 -> columna_tabla == 5)
                if indice_col == 4:
                    item.setForeground(QColor("#B91C1C"))
                    item.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))

                tabla.setItem(indice_fila, columna_tabla, item)
            tabla.setRowHeight(indice_fila, 24 if es_total else 30)

    def renderizar_metricas(self, metricas: dict):
        """Actualiza todos los componentes visuales del Dashboard con el diccionario calculado."""
        fecha_dt = metricas["fecha_dt"]
        self.lbl_fecha_larga.setText(formatear_fecha_larga_es(fecha_dt))
        self.lbl_ultima_act.setText(f"Última Actualización: {metricas['ultima_actualizacion']}")

        # 1. KPIs Globales
        total_cargado = metricas["total_cargado"]
        oferta_planta = metricas["oferta_planta"]
        cumplimiento_global = (total_cargado / oferta_planta * 100.0) if oferta_planta > 0 else 0.0
        tendencia_global = metricas["tendencia_global"]

        total_cargado_texto = f"{total_cargado:,.3f}".rstrip("0").rstrip(".")
        self.lbl_total_cargado.setText(f"{total_cargado_texto} ton")
        self.lbl_pct_cumplimiento.setText(f"{cumplimiento_global:.0f}%")
        self.bar_cumplimiento.setValue(min(100, max(0, int(round(cumplimiento_global)))))

        semana_oferta = metricas.get("semana_oferta")
        #sufijo_semana = f" (Sem {semana_oferta})" if semana_oferta is not None else ""
        sufijo_semana = ""
        self.lbl_oferta_planta.setText(f"{oferta_planta:,.0f} ton{sufijo_semana}")
        flecha_tendencia = "↗" if tendencia_global >= oferta_planta else "↘"
        color_tendencia = "#15803D" if tendencia_global >= oferta_planta else "#DC2626"
        self.lbl_tendencia_dia.setText(f"{flecha_tendencia} {tendencia_global:,.0f} ton")
        self.lbl_tendencia_dia.setStyleSheet(f"color: {color_tendencia}; font-weight: bold;")
        self.lbl_turnos_op.setText(f"{metricas['turnos_operativos']:.0f}")

        # 2. Arribos y Patio
        self.lbl_arribo_mas_1d.setText(f"{metricas['arribo_mas_1d']:,.0f}")
        self.lbl_arribo_hoy.setText(f"{metricas['arribo_hoy']:,.0f}")
        self.lbl_total_arribado.setText(f"{metricas['total_arribado']:,.0f}")
        self.lbl_total_por_cargar.setText(f"{metricas['total_por_cargar']:,.0f}")

        # 3. Modalidad y Mix Entregado
        salidas_por_modalidad = metricas["modalidad"]
        divisor_modalidad = max(total_cargado, 0.001)
        self.lbl_mod_ent_txt.setText(f"Entregado ({salidas_por_modalidad['ENTREGADO'] / divisor_modalidad * 100:.0f}%)")
        self.lbl_mod_ent_val.setText(f"{salidas_por_modalidad['ENTREGADO']:,.0f}")
        self.lbl_mod_ret_txt.setText(f"Retirado ({salidas_por_modalidad['RETIRADO'] / divisor_modalidad * 100:.0f}%)")
        self.lbl_mod_ret_val.setText(f"{salidas_por_modalidad['RETIRADO']:,.0f}")
        self.lbl_mod_aut_txt.setText(f"Autoflete ({salidas_por_modalidad['AUTOFLETE'] / divisor_modalidad * 100:.0f}%)")
        self.lbl_mod_aut_val.setText(f"{salidas_por_modalidad['AUTOFLETE']:,.0f}")

        mix_entregado = metricas["mix_entregado"]
        divisor_entregado = max(mix_entregado["granel"] + mix_entregado["envasado"], 0.001)
        self.lbl_ent_gra_txt.setText(f"granel ({mix_entregado['granel'] / divisor_entregado * 100:.0f}%)")
        self.lbl_ent_gra_val.setText(f"{mix_entregado['granel']:,.0f}")
        self.lbl_ent_env_txt.setText(f"envasado ({mix_entregado['envasado'] / divisor_entregado * 100:.0f}%)")
        self.lbl_ent_env_val.setText(f"{mix_entregado['envasado']:,.0f}")

        # 4. Gráficos de Barras Sobrepuestas (Salidas vs Oferta Planta) según selectores
        filtros_activos = metricas.get("filtros", {"tipo_producto": "ambos", "turno": "todos", "centro": "todos"})
        tipo_producto_sel = filtros_activos.get("tipo_producto", "ambos")
        subtitulo_graficos = metricas.get("subtitulo_graficos", "")
        datos_graficos = metricas.get("graficos", {})
        datos_granel = datos_graficos.get("granel", {"salidas": 0.0, "objetivo": 0.0, "tendencia": 0.0})
        datos_envasado = datos_graficos.get("envasado", {"salidas": 0.0, "objetivo": 0.0, "tendencia": 0.0})

        self.grafico_granel.actualizar_datos(
            objetivo=datos_granel["objetivo"],
            salidas=datos_granel["salidas"],
            tendencia=datos_granel["tendencia"],
            subtitulo=subtitulo_graficos,
        )
        self.grafico_envasado.actualizar_datos(
            objetivo=datos_envasado["objetivo"],
            salidas=datos_envasado["salidas"],
            tendencia=datos_envasado["tendencia"],
            subtitulo=subtitulo_graficos,
        )

        mostrar_granel = tipo_producto_sel in ("ambos", "granel")
        mostrar_envasado = tipo_producto_sel in ("ambos", "envasado")
        self.grafico_granel.setVisible(mostrar_granel)
        self.grafico_envasado.setVisible(mostrar_envasado)

        # 5. Tablas de Productos (ordenadas de mayor a menor por Cargado y filtradas por selectores)
        self.frm_prod_env.setVisible(mostrar_envasado)
        self.frm_prod_gra.setVisible(mostrar_granel)
        self._poblar_tabla_productos(self.tbl_prod_env, metricas["filas_productos_envasado"])
        self._poblar_tabla_productos(self.tbl_prod_gra, metricas["filas_productos_granel"])


# ==============================================================================
# VENTANA PRINCIPAL DE OPERACIÓN
# ==============================================================================
class VentanaBasculaMain(QMainWindow):
    """ 
        Ventana principal de Control de acceos 
        Muestra la informacion de unidades en espera/ingresando.../cargando.../cargado
        Manda llamar unidades manualmente 
        Se puede activar ingresos automaticos para que la linea nunca este vacia en caso de haber unidades
        Dashboard de salidas actualizable cada 10 min
        carrusel de vistas operativas.
    """

    def __init__(self, session_data: SessionData):
        """Inicializa la ventana de báscula, layouts, vistas por planta, sincronización de parquets y timer SAP."""
        super().__init__()
        self.sap_manager = SAPManager()
        self.manager_descargas = DescargasManager(sap_manager=self.sap_manager)

        self.session_data = session_data
        self.nombre_planta = session_data.planta_gui_nombre # <--
        self.codigos_sap = session_data.planta_gui_codigos # <--
        
        # --- CONFIGURACIÓN DINÁMICA DE VISTAS --- 
        # "Tula" -> cambiamos "Tula" -> "x" para que tula se comporte igual que el resto de plantas 
        if "Tula" in self.nombre_planta: 
            self.vistas_config = [
                {"nombre": "granel - LÍNEA 1 (MX47)",   "gpo": "granel",   "ce": "MX47", "filtro_mat": ""},
                {"nombre": "granel - LÍNEA 2 (MX57)",   "gpo": "granel",   "ce": "MX57", "filtro_mat": ""},
                #{"nombre": "envasado - LÍNEA 2 (MX57) FORTALEZA", "gpo": "envasado", "ce": "MX57", "filtro_mat": "FORTALEZA"},
                #{"nombre": "envasado - LÍNEA 2 (MX57) MORTEROS",  "gpo": "envasado", "ce": "MX57", "filtro_mat": "MORTERO"},
                #{"nombre": "envasado - LÍNEA 2 (MX57) BIG BAG",   "gpo": "envasado", "ce": "MX57", "filtro_mat": "BIG BAG"},
                #{"nombre": "envasado - LÍNEA 1 (MX47) MAGNOS",    "gpo": "envasado", "ce": "MX47", "filtro_mat": "MAGNO"},
                #{"nombre": "envasado - LÍNEA 1 (MX47) BLANCOS",   "gpo": "envasado", "ce": "MX47", "filtro_mat": "BCO"},
                {"nombre": "envasado - LÍNEA 1 (MX47)",   "gpo": "envasado",   "ce": "MX47", "filtro_mat": ""},
                {"nombre": "envasado - LÍNEA 2 (MX57)",   "gpo": "envasado",   "ce": "MX57", "filtro_mat": ""},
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
        self.datos_totales = [] # Aquí vivirá la "Base de Datos" proveniente de parques
        self.df_249_historico = pd.DataFrame() # Ventana de últimos 2 meses en memoria (249.parquet)
        self._codigos_df_249_historico = None
        self.df_249 = pd.DataFrame() # DataFrame filtrado del día seleccionado (slice en memoria)
        self._auto_fecha_249_aplicada = False
        self._evaluando_llamado_automatico = False
        # Estado en memoria del modo automático por producto: {(PLANTA_UPPER, PRODUCTO_UPPER): bool}
        self.productos_modo_automatico = {}
        self._cache_oferta_parquet = {"ruta": None, "mtime": None, "df": None}
        self._cache_pendientes_vt16 = {"clave": None, "datos": []}
        
        # UI Config
        self.setWindowTitle(f"Control de Ingresos - {session_data.planta_gui_nombre}")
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
        
        self.lbl_total_ton_pend = QLabel("Toneladas Pendientes: 0")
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

        # Fila 2 de botones (2 columnas x 2 filas = 4 botones): LLAMAR + ESTATUS WA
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

        # 2. Sincronización ligera inicial de parquets (389, vt16, 249 y oferta_planta)
        try:
            actualizar_parquet_zsdmx389(ruta_base_drive=self.ruta_base_drive)
            actualizar_parquet_vt16()
            actualizar_parquet_zsdmx249()
            obtener_oferta_plantas(ruta_base_drive=self.ruta_base_drive, limite_minutos=999)
        except Exception as error_sync_inicial:
            print(f"⚠️ Aviso al sincronizar parquets en arranque: {error_sync_inicial}")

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
        intervalo_robot_ms = self.intervalo_robot_minutos * 60 * 1000
        print(f"🤖 [SAP] Robot ZSDMX389 + ZSDMX249 + VT16 iniciado. Intervalo: {self.intervalo_robot_minutos} min")
        self.timer_robot_sap.start(intervalo_robot_ms)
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
        indice_dashboard = next(
            (indice for indice, vista in enumerate(self.vistas_config) if vista.get("gpo") == "DASHBOARD"),
            None,
        )
        if indice_dashboard is None:
            return
        if self.indice_vista_actual == indice_dashboard:
            self.indice_vista_actual = 0
        else:
            self.indice_vista_actual = indice_dashboard
        self.actualizar_interfaz_vista()

    def actualizar_interfaz_vista(self):
        """Filtra los datos globales y repuebla la tabla o muestra el Dashboard minimalista según la vista actual."""
        config_actual = self.vistas_config[self.indice_vista_actual]
        nombre_vista = config_actual["nombre"]
        grupo_filtro = config_actual["gpo"]
        c_exp_filtro = config_actual["ce"]
        material_filtro = config_actual.get("filtro_mat", "")

        self.lbl_vista_titulo.setText(f"VISTA: {nombre_vista}".upper())

        # --- MODO DASHBOARD SALIDAS (249) ---
        if grupo_filtro == "DASHBOARD":
            self.stack_central.setCurrentIndex(1)
            self.btn_cambiar_vista.setVisible(False)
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
        self._actualizar_panel_capacidad_lineas(grupo_filtro, c_exp_filtro)
        
        # Filtrado
        unidades_filtradas = []
        suma_toneladas = 0.0
        
        for remision_data in self.datos_totales:
            # 1. Filtro por Grupo de material (envasado o granel)
            if str(remision_data.get("gpo_material", "")).lower() != str(grupo_filtro).lower():
                continue

            # 2. Filtro por Centro de Expedición (Solo aplica si la vista tiene un "ce" específico como Tula)
            if c_exp_filtro != "" and remision_data.get("c_exp") != c_exp_filtro:
                continue

            # 3. Filtro por Familia de material (Solo si la vista lo requiere)
            if material_filtro != "" and material_filtro not in str(remision_data.get("material", "")): 
                continue

            # Si pasa todos los filtros, lo agregamos a la tabla
            unidades_filtradas.append(remision_data)
            suma_toneladas += float(remision_data.get("toneladas", 0.0))

        # Actualizar KPIs
        estatus_en_espera = CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"]
        unidades_pendientes = len([
            registro for registro in unidades_filtradas
            if registro.get("estatus") == estatus_en_espera
        ])
        self.lbl_total_un_pend.setText(f"Unidades Pendientes: {unidades_pendientes}")
        self.lbl_total_ton_pend.setText(f"Toneladas Pendientes: {suma_toneladas:.0f}")

        # ordenar array
        unidades_filtradas.sort(key=lambda registro: str(registro.get("transporte", "")))

        # Poblar Tabla
        self._llenar_tabla(unidades_filtradas)

    def _actualizar_estilo_toggle(
        self,
        boton: QPushButton,
        modo_automatico: bool,
        compacto: bool = False,
        texto_personalizado: str = None,
    ):
        """Aplica el estilo visual del Toggle Button según su estado (Automático / Manual)."""
        radio = "6px" if compacto else "10px"
        fuente = "font-size: 11px; padding: 0px 6px;" if compacto else ""
        borde = "1px" if compacto else "2px"
        if modo_automatico:
            texto_final = (
                texto_personalizado
                if texto_personalizado is not None
                else ("Auto" if compacto else "🟢 Automático")
            )
            boton.setText(texto_final)
            boton.setStyleSheet(
                f"QPushButton {{ background-color: #4C8991; color: white; border-radius: {radio}; "
                f"border: {borde} solid #35666D; font-weight: bold; {fuente} }} "
                f"QPushButton:hover {{ background-color: #3D737A; }} "
                f"QPushButton:disabled {{ background-color: #94B4B8; color: #F1F5F9; border: 1px solid #94A3B8; }}"
            )
        else:
            texto_final = (
                texto_personalizado
                if texto_personalizado is not None
                else ("Manual" if compacto else "⚪ Manual")
            )
            boton.setText(texto_final)
            boton.setStyleSheet(
                f"QPushButton {{ background-color: #E2E8F0; color: #334155; border-radius: {radio}; "
                f"border: {borde} solid #94A3B8; font-weight: bold; {fuente} }} "
                f"QPushButton:hover {{ background-color: #CBD5E1; }} "
                f"QPushButton:disabled {{ background-color: #F1F5F9; color: #94A3B8; border: 1px solid #CBD5E1; }}"
            )

    @staticmethod
    def _resolver_producto_operativo(nombre_producto: str, c_exp: str = "") -> str:
        """
        Resuelve el nombre de producto operativo contemplando la particularidad de Planta Tula:
          - El material 'GRANEL' opera en dos líneas independientes según su centro de expedición:
              * MX47 -> 'GRANEL L1'
              * MX57 -> 'GRANEL L2'
          - El resto de materiales y plantas mantienen su nombre corto normalizado sin cambios.
        """
        producto_normalizado = str(nombre_producto or "").strip().upper()
        c_exp_normalizado = str(c_exp or "").strip().upper()
        if producto_normalizado == "GRANEL":
            if c_exp_normalizado == "MX47":
                return "GRANEL L1"
            if c_exp_normalizado == "MX57":
                return "GRANEL L2"
        return producto_normalizado

    @staticmethod
    def _normalizar_clave_producto_auto(nombre_planta: str, nombre_producto: str) -> tuple:
        """Normaliza la clave (planta, producto) en mayúsculas limpias para el estado automático."""
        planta_norm = str(nombre_planta or "").strip().upper()
        producto_norm = str(nombre_producto or "").strip().upper()
        return (planta_norm, producto_norm)

    def obtener_estado_auto_producto(self, nombre_planta: str, nombre_producto: str) -> bool:
        """Devuelve True si el producto tiene activado el modo automático en la planta indicada."""
        clave = self._normalizar_clave_producto_auto(nombre_planta, nombre_producto)
        return bool(self.productos_modo_automatico.get(clave, False))

    def obtener_productos_automaticos_planta(self, nombre_planta: str = None) -> set:
        """Devuelve el conjunto (en mayúsculas) de productos con modo automático activo en la planta."""
        planta_objetivo = str(nombre_planta or self.nombre_planta or "").strip().upper()
        return {
            prod_norm
            for (planta_norm, prod_norm), activo in self.productos_modo_automatico.items()
            if activo and planta_norm == planta_objetivo and prod_norm
        }

    def cambiar_modo_automatico_producto(self, nombre_planta: str, nombre_producto: str, activado: bool):
        """
        Activa o desactiva el modo automático de un producto específico desde la columna 'Modo'
        de la tabla 'Salida Por Producto' en el Dashboard. Si se activa para la planta operativa
        actual, dispara de inmediato evaluar_llamado_automatico().
        """
        clave = self._normalizar_clave_producto_auto(nombre_planta, nombre_producto)
        self.productos_modo_automatico[clave] = bool(activado)

        planta_activa_norm = str(self.nombre_planta or "").strip().upper()
        if clave[0] == planta_activa_norm:
            estado_txt = "AUTOMÁTICO" if activado else "MANUAL"
            print(f"⚙️ [MODO PRODUCTO - {self.nombre_planta}] '{clave[1]}' -> {estado_txt}")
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
            if not es_transporte_valido(clave_transporte):
                clave_transporte = f"REM_{str(registro.get('remision', '')).strip()}"

            estatus_actual = str(registro.get("estatus", "")).strip().lower()
            tipo_unidad = obtener_tipo_unidad(registro.get("clase_expedicion", ""))

            if estatus_actual in estatus_en_planta:
                if clave_transporte not in unidades_en_planta:
                    unidades_en_planta[clave_transporte] = tipo_unidad
            elif prefijo_llamado in estatus_actual or "llamado" in estatus_actual:
                if clave_transporte not in unidades_en_planta and clave_transporte not in unidades_llamadas:
                    unidades_llamadas[clave_transporte] = tipo_unidad

        total_unidades_en_planta = len(unidades_en_planta)
        fulles_en_planta = sum(1 for tipo in unidades_en_planta.values() if tipo == "full")
        sencillos_en_planta = total_unidades_en_planta - fulles_en_planta
        espacios_usados = (fulles_en_planta * peso_full) + sencillos_en_planta
        unidades_por_ingresar = max(0, capacidad_total - total_unidades_en_planta)

        total_unidades_llamadas = len(unidades_llamadas)
        fulles_llamados = sum(1 for tipo in unidades_llamadas.values() if tipo == "full")
        sencillos_llamados = total_unidades_llamadas - fulles_llamados

        unidades_ocupadas_auto = total_unidades_en_planta + total_unidades_llamadas
        fulles_ocupados_auto = fulles_en_planta + fulles_llamados
        espacios_ocupados_auto = espacios_usados + (fulles_llamados * peso_full) + sencillos_llamados
        unidades_por_ingresar_auto = max(0, capacidad_total - unidades_ocupadas_auto)
        espacios_disponibles_auto = max(0, capacidad_total - espacios_ocupados_auto)

        ocupacion = {
            "capacidad_total": capacidad_total,
            "max_fulles": max_fulles,
            "peso_full": peso_full,
            "en_planta": total_unidades_en_planta,
            "fulles": fulles_en_planta,
            "espacios_usados": espacios_usados,
            "disponibles": unidades_por_ingresar,
            "uni_por_ingresar": unidades_por_ingresar,
            "unidades_llamadas": total_unidades_llamadas,
            "unidades_ocupadas_auto": unidades_ocupadas_auto,
            "fulles_ocupados_auto": fulles_ocupados_auto,
            "espacios_ocupados_auto": espacios_ocupados_auto,
            "uni_por_ingresar_auto": unidades_por_ingresar_auto,
            "espacios_disponibles_auto": espacios_disponibles_auto,
        }
        exceso_actual = self._evaluar_exceso_linea(ocupacion)
        ocupacion["esta_excedida"] = exceso_actual["esta_excedida"]
        return ocupacion

    @staticmethod
    def _evaluar_exceso_linea(
        ocupacion_linea: dict,
        unidades_extra: int = 0,
        fulles_extra: int = 0,
    ) -> dict:
        """
        Evalúa si una línea supera su capacidad física (unidades, fulles o espacios ocupados),
        opcionalmente sumando unidades/fulles adicionales seleccionados para llamado manual.
        """
        capacidad_total = int(ocupacion_linea.get("capacidad_total", 0))
        max_fulles = int(ocupacion_linea.get("max_fulles", 0))
        peso_full = int(ocupacion_linea.get("peso_full", 1))

        total_unidades = int(ocupacion_linea.get("en_planta", 0)) + int(unidades_extra)
        total_fulles = int(ocupacion_linea.get("fulles", 0)) + int(fulles_extra)
        sencillos_extra = max(0, int(unidades_extra) - int(fulles_extra))
        total_espacios = (
            int(ocupacion_linea.get("espacios_usados", 0))
            + (int(fulles_extra) * peso_full)
            + sencillos_extra
        )

        excede_unidades = total_unidades > capacidad_total
        excede_fulles = total_fulles > max_fulles
        excede_espacios = total_espacios > capacidad_total

        return {
            "esta_excedida": excede_unidades or excede_fulles or excede_espacios,
            "excede_unidades": excede_unidades,
            "excede_fulles": excede_fulles,
            "excede_espacios": excede_espacios,
            "total_unidades": total_unidades,
            "total_fulles": total_fulles,
            "total_espacios": total_espacios,
            "capacidad_total": capacidad_total,
            "max_fulles": max_fulles,
        }

    # ==========================================================================
    # REGLAS DIRECTRICES DEL MOTOR DE LLAMADO AUTOMÁTICO POR PRODUCTO
    # ==========================================================================
    # Estas reglas operativas son MANDANTES y deben mantenerse siempre presentes:
    #
    # REGLA 1 - CAPACIDAD FÍSICA DE LA LÍNEA (FULLES vs SENCILLOS):
    #   Revisamos la capacidad de unidades disponible considerando los fulles
    #   (capacidad_total, max_fulles y peso_full). Si no hay disponibilidad
    #   física en la línea, finalizamos el análisis de esa línea.
    #   * RESTRICCIÓN ESTRICTA: NO podemos brincarnos a los operadores por tema
    #     de FULL vs Sencillo; si el siguiente operador elegible (con producto
    #     en modo automático) es un Full y no cabe por capacidad física o por
    #     max_fulles, nos detenemos (break) y esperamos a que se libere espacio
    #     en el siguiente análisis de ingreso.
    #
    # REGLA 2 - PRODUCTOS EN MODO AUTOMÁTICO:
    #   Revisamos qué productos están activados en modo automático desde la
    #   columna "Modo" de la tabla "Salida Por Producto" en el Dashboard.
    #   Si ningún producto está activo en modo automático, finalizamos.
    #
    # REGLA 3 - ORDEN FIFO DE LA FILA DE ESPERA:
    #   Leemos quién es el siguiente operador en la lista ('01 en espera')
    #   usando primero la columna "turno" (orden numérico natural); si no hay
    #   dato en "turno", usamos la columna "transporte" en orden ascendente.
    #
    # REGLA 4 - VALIDACIÓN DE TODOS LOS PRODUCTOS DE LA UNIDAD (PLURAL):
    #   Revisamos TODOS los productos que lleva la unidad (todas sus remisiones
    #   y materiales separados por '/'). ÚNICAMENTE si TODOS los productos que
    #   lleva la unidad están en modo automático (hay existencia), mandamos
    #   llamar a accion_llamar_operadores(..., modo_silencioso=True).
    #
    # NOTA 1 (PLURALIDAD DE PRODUCTOS):
    #   Si una unidad carga múltiples productos (ej. FORTALEZA 50 + MORTERO FZ 50)
    #   y al menos uno está en modo Manual, la unidad NO se llama.
    #
    # NOTA 2 (CUÁNDO SÍ SALTAR OPERADORES vs CUÁNDO ESPERAR):
    #   - SÍ podemos saltar (continue) a un operador cuyo(s) producto(s) están
    #     en modo Manual (sin existencia), para poder ingresar a operadores
    #     posteriores cuyos productos SÍ están en modo Automático.
    #   - NO podemos saltar (break) a un operador cuyos productos SÍ están todos
    #     en modo Automático cuando no cabe por capacidad física / max_fulles
    #     (ej. siguiente unidad elegible es Full pero no hay cupo de Full):
    #     detenemos la evaluación de esa línea y esperamos al siguiente análisis.
    #
    # NOTA 3 (PARTICULARIDAD PLANTA TULA — GRANEL L1 vs GRANEL L2):
    #   En Planta Tula el producto 'GRANEL' se separa por centro/línea en dos
    #   controles independientes ('GRANEL L1' para MX47 y 'GRANEL L2' para MX57),
    #   de modo que activar 'GRANEL L1' o 'GRANEL L2' en la tabla del Dashboard
    #   apunta exclusivamente a su línea específica sin afectar la otra.
    # ==========================================================================
    def evaluar_llamado_automatico(self):
        """
        Motor de llamado automático por producto guiado por las 4 Reglas Directrices
        y Notas 1 y 2 documentadas arriba.
        """
        if self._evaluando_llamado_automatico:
            return

        self._evaluando_llamado_automatico = True
        try:
            # ------------------------------------------------------------------
            # REGLA 2: Revisamos productos activos en modo automático
            # ------------------------------------------------------------------
            productos_auto_activos = self.obtener_productos_automaticos_planta(self.nombre_planta)
            if not productos_auto_activos:
                return

            lineas_planta = obtener_lineas_planta(self.nombre_planta)
            estatus_espera = CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"].strip().lower()
            remisiones_automaticas = []
            transportes_ya_agregados = set()

            for config_linea in lineas_planta:
                # --------------------------------------------------------------
                # REGLA 1: Revisamos capacidad disponible considerando fulles
                # --------------------------------------------------------------
                ocupacion_linea = self._calcular_ocupacion_linea(config_linea)
                uni_por_ingresar_auto = ocupacion_linea["uni_por_ingresar_auto"]
                espacios_disponibles_auto = ocupacion_linea["espacios_disponibles_auto"]
                if uni_por_ingresar_auto <= 0 or espacios_disponibles_auto <= 0:
                    continue

                grupo_linea = str(config_linea.get("gpo", "")).strip().lower()
                centro_linea = str(config_linea.get("ce", "")).strip().upper()
                nombre_linea = config_linea.get("nombre", "Línea")

                # Agrupar pendientes ('01 en espera') por transporte único en esta línea,
                # consolidando TODAS sus remisiones y TODOS sus productos (Nota 1)
                pendientes_por_transporte = {}
                for registro in self.datos_totales:
                    if str(registro.get("gpo_material", "")).strip().lower() != grupo_linea:
                        continue
                    if centro_linea and str(registro.get("c_exp", "")).strip().upper() != centro_linea:
                        continue
                    if str(registro.get("estatus", "")).strip().lower() != estatus_espera:
                        continue

                    num_transporte = str(registro.get("transporte", "")).strip()
                    if not es_transporte_valido(num_transporte):
                        continue
                    if num_transporte in transportes_ya_agregados:
                        continue

                    remision_id = str(registro.get("remision", "")).strip()
                    turno_registro = str(registro.get("turno", "")).strip()
                    tipo_registro = obtener_tipo_unidad(registro.get("clase_expedicion", ""))

                    if num_transporte not in pendientes_por_transporte:
                        pendientes_por_transporte[num_transporte] = {
                            "transporte": num_transporte,
                            "turno": turno_registro,
                            "tipo_unidad": tipo_registro,
                            "remisiones": [],
                            "productos": set(),
                        }
                    else:
                        if not pendientes_por_transporte[num_transporte]["turno"] and turno_registro:
                            pendientes_por_transporte[num_transporte]["turno"] = turno_registro
                        if tipo_registro == "full":
                            pendientes_por_transporte[num_transporte]["tipo_unidad"] = "full"

                    if remision_id and remision_id not in pendientes_por_transporte[num_transporte]["remisiones"]:
                        pendientes_por_transporte[num_transporte]["remisiones"].append(remision_id)

                    # Extraer todos los productos que lleva el registro (soportando 'MAT A / MAT B'
                    # y la particularidad de Planta Tula: GRANEL en MX47 -> GRANEL L1, en MX57 -> GRANEL L2)
                    ce_registro = str(registro.get("c_exp", "")).strip().upper() or centro_linea
                    material_texto = str(registro.get("material", "")).strip()
                    for prod_segmento in material_texto.split("/"):
                        prod_norm = self._resolver_producto_operativo(prod_segmento, ce_registro)
                        if prod_norm:
                            pendientes_por_transporte[num_transporte]["productos"].add(prod_norm)

                if not pendientes_por_transporte:
                    continue

                # --------------------------------------------------------------
                # REGLA 3: Ordenar FIFO por columna 'turno' (respaldo 'transporte')
                # --------------------------------------------------------------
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
                    # ----------------------------------------------------------
                    # REGLA 4 + NOTA 1 + NOTA 2 (Productos de la unidad):
                    # Evaluar TODOS los productos que lleva la unidad.
                    # Si al menos uno está en modo Manual (sin existencia),
                    # SÍ podemos saltar al operador (continue) para buscar al
                    # siguiente operador cuyos productos SÍ estén en Automático.
                    # ----------------------------------------------------------
                    productos_unidad = unidad_candidata["productos"]
                    todos_productos_en_auto = bool(productos_unidad) and all(
                        prod in productos_auto_activos for prod in productos_unidad
                    )
                    if not todos_productos_en_auto:
                        productos_manuales = sorted(
                            prod for prod in productos_unidad if prod not in productos_auto_activos
                        )
                        print(
                            f"⏭️ [AUTO - {nombre_linea}] Saltando transporte {unidad_candidata['transporte']} "
                            f"(turno '{unidad_candidata['turno'] or 'S/T'}'): producto(s) en modo Manual "
                            f"{productos_manuales or ['SIN MATERIAL']}."
                        )
                        continue

                    # ----------------------------------------------------------
                    # REGLA 1 + NOTA 2 (Capacidad física Full vs Sencillo):
                    # La unidad SÍ tiene todos sus productos en Automático.
                    # Si excede capacidad_total, max_fulles o espacios físicos
                    # (ej. siguiente unidad es Full y no cabe), NO brincamos al
                    # operador: detenemos (break) esta línea hasta el siguiente
                    # análisis de ingreso cuando se libere espacio.
                    # ----------------------------------------------------------
                    es_full = (unidad_candidata["tipo_unidad"] == "full")
                    espacios_unidad = peso_full if es_full else 1

                    excede_unidades = (unidades_acumuladas + 1) > capacidad_total
                    excede_fulles = (fulles_acumulados + (1 if es_full else 0)) > max_fulles
                    excede_espacios = (espacios_acumulados + espacios_unidad) > capacidad_total

                    if excede_unidades or excede_fulles or excede_espacios:
                        print(
                            f"⏸️ [AUTO - {nombre_linea}] Esperando cupo físico para transporte "
                            f"{unidad_candidata['transporte']} ({unidad_candidata['tipo_unidad']}, "
                            f"productos={sorted(productos_unidad)}) sin brincar turno."
                        )
                        break

                    # Unidad aprobada: cumple capacidad física y TODOS sus productos están en Automático
                    remisiones_automaticas.extend(unidad_candidata["remisiones"])
                    transportes_ya_agregados.add(unidad_candidata["transporte"])
                    unidades_acumuladas += 1
                    if es_full:
                        fulles_acumulados += 1
                    espacios_acumulados += espacios_unidad

                    if unidades_acumuladas >= capacidad_total or espacios_acumulados >= capacidad_total:
                        break

            if remisiones_automaticas:
                print(
                    f"🤖 [MODO AUTOMÁTICO] Llamando {len(transportes_ya_agregados)} unidad(es) "
                    f"automáticamente (productos activos: {sorted(productos_auto_activos)})..."
                )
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

        def _crear_frm_kpi_linea(
            titulo_borde: str,
            valor_num: int,
            color_num: str,
            bg_frm: str = "#F8FAFC",
            border_color: str = "#94A3B8",
            border_width: int = 1,
            title_color: str = "#1E293B",
            tooltip: str = "",
        ) -> QGroupBox:
            """Crea una tarjeta QGroupBox con un indicador numérico grande para una línea de carga."""
            frm_kpi = QGroupBox(titulo_borde)
            frm_kpi.setStyleSheet(
                f"QGroupBox {{ font-weight: bold; font-size: 12px; color: {title_color}; "
                f"border: {border_width}px solid {border_color}; border-radius: 8px; margin-top: 9px; "
                f"padding-top: 4px; background-color: {bg_frm}; }} "
                f"QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {title_color}; }}"
            )
            if tooltip:
                frm_kpi.setToolTip(tooltip)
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
            esta_excedida = ocupacion_linea["esta_excedida"]
            tooltip_excedida = (
                f"⚠️ Línea excedida: {ocupacion_linea['en_planta']}/{ocupacion_linea['capacidad_total']} unidades en planta | "
                f"Fulles: {ocupacion_linea['fulles']}/{ocupacion_linea['max_fulles']} | "
                f"Espacios: {ocupacion_linea['espacios_usados']}/{ocupacion_linea['capacidad_total']}"
                if esta_excedida
                else ""
            )

            # Solo en Planta Vito + granel mostramos el nombre de la línea de carga; en el resto (incl. Vito envasado) se oculta
            es_vito_granel = (
                "vito" in str(self.nombre_planta or "").strip().lower()
                and str(config_linea.get("gpo", "")).strip().lower() == "granel"
            )
            if es_vito_granel:
                nombre_linea = config_linea.get("nombre", "Línea")
                titulo_grupo = f"⚠️ {nombre_linea} (EXCEDIDA)" if esta_excedida else nombre_linea
                grupo_box = QGroupBox(titulo_grupo)
                if esta_excedida:
                    grupo_box.setStyleSheet(
                        "QGroupBox { font-weight: bold; font-size: 12px; color: #9C0006; "
                        "border: 2px solid #DC2626; border-radius: 8px; margin-top: 8px; padding-top: 6px; background: #FFF5F5; } "
                        "QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #9C0006; }"
                    )
                else:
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
            if esta_excedida:
                frm_en_planta = _crear_frm_kpi_linea(
                    "⚠️ Unidades en Planta (EXCEDIDA)",
                    ocupacion_linea["en_planta"],
                    "#9C0006",
                    bg_frm="#FFC7CE",
                    border_color="#DC2626",
                    border_width=2,
                    title_color="#9C0006",
                    tooltip=tooltip_excedida,
                )
            else:
                frm_en_planta = _crear_frm_kpi_linea(
                    "Unidades en Planta",
                    ocupacion_linea["en_planta"],
                    "#0F766E",
                )

            uni_por_ingresar = ocupacion_linea["uni_por_ingresar"]
            if esta_excedida:
                frm_por_ingresar = _crear_frm_kpi_linea(
                    "Falta por Ingresar",
                    uni_por_ingresar,
                    "#9C0006",
                    bg_frm="#FFC7CE",
                    border_color="#DC2626",
                    border_width=2,
                    title_color="#9C0006",
                    tooltip=tooltip_excedida,
                )
            else:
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

            self.layout_capacidad_lineas.addWidget(grupo_box)

    def _llenar_tabla(self, lista_unidades: list):
        """Puebla la tabla operativa de báscula con checkboxes, estadía calculada y formato condicional por estatus/modalidad/material."""
        self.tabla.setRowCount(0)

        col_estatus = self.columnas_tabla.index("estatus")
        col_modalidad = self.columnas_tabla.index("mod")
        col_material = self.columnas_tabla.index("material")
        config_estatus_llamado = CATALOGO_ESTATUS_BASCULA["estatus_1_2"]
        texto_estatus_llamado = config_estatus_llamado["texto"].strip().lower()
        texto_estatus_espera = CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"]

        for unidad in lista_unidades:
            indice_fila = self.tabla.rowCount()
            self.tabla.insertRow(indice_fila)

            # Columna 0: Checkbox
            contenedor_checkbox = QWidget()
            checkbox_seleccion = QCheckBox()
            checkbox_seleccion.setStyleSheet("margin-left: 10px;")
            if unidad["estatus"] == texto_estatus_espera:
                checkbox_seleccion.setChecked(False)
            else:
                checkbox_seleccion.setDisabled(True)

            # Usamos la remisión como el ID infalible para no depender del transporte vacío
            checkbox_seleccion.setProperty("id_identificador", unidad["remision"])

            layout_checkbox = QHBoxLayout(contenedor_checkbox)
            layout_checkbox.addWidget(checkbox_seleccion)
            layout_checkbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout_checkbox.setContentsMargins(0, 0, 0, 0)
            self.tabla.setCellWidget(indice_fila, 0, contenedor_checkbox)

            fecha_planificacion = parsear_fecha_sap(unidad.get("fch_planif", ""))
            if fecha_planificacion is not None:
                tiempo_transcurrido = datetime.now() - fecha_planificacion
                dias_estadia = tiempo_transcurrido.days
                horas_estadia = tiempo_transcurrido.seconds // 3600
                minutos_estadia = (tiempo_transcurrido.seconds % 3600) // 60
                if dias_estadia > 0:
                    tiempo_estadia = f"{dias_estadia}d {horas_estadia}h"
                else:
                    tiempo_estadia = f"{horas_estadia}h {minutos_estadia}m"
            else:
                tiempo_estadia = "---"  # Por si SAP manda un formato raro o vacío

            modalidad_corta = str(unidad.get("modalidad", ""))[:3].upper()

            # 2. Ensamblar la fila en el orden EXACTO de las columnas (Índices 1 al 12)
            valores_fila = [
                unidad["estatus"],                    # Columna 1: estatus
                unidad["turno"],                      # Columna 2: turno
                unidad["remision"],                   # Columna 3: remision
                unidad["transporte"],                 # Columna 4: transporte
                unidad["material"],                   # Columna 5: material
                f"{unidad['toneladas']:.2f}",         # Columna 6: ton
                modalidad_corta,                      # Columna 7: modalidad
                unidad.get("clase_expedicion", ""),   # Columna 8: tipo unidad
                unidad["placas"],                     # Columna 9: placas
                unidad["operador"],                   # Columna 10: operador
                unidad["destinatario_nom"],           # Columna 11: destinatario
                tiempo_estadia,                       # Columna 12: estadia
            ]

            estatus_unidad_lower = str(unidad["estatus"]).lower()
            es_fila_llamado = (
                texto_estatus_llamado in estatus_unidad_lower
                or "llamado" in estatus_unidad_lower
            )

            for indice_col, valor_celda in enumerate(valores_fila, start=1):
                item = QTableWidgetItem(str(valor_celda))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                if es_fila_llamado:
                    item.setBackground(QColor(config_estatus_llamado["bg"]))
                    item.setForeground(QColor(config_estatus_llamado["fg"]))

                # --- FORMATO CONDICIONAL PARA ESTATUS ---
                elif indice_col == col_estatus:
                    estatus_celda_lower = str(valor_celda).strip().lower()
                    for config_estatus in CATALOGO_ESTATUS_BASCULA.values():
                        texto_estatus = str(config_estatus.get("texto", "")).strip().lower()
                        if texto_estatus and (
                            estatus_celda_lower == texto_estatus
                            or estatus_celda_lower.startswith(texto_estatus)
                        ):
                            if "bg" in config_estatus:
                                item.setBackground(QColor(config_estatus["bg"]))
                            if "fg" in config_estatus:
                                item.setForeground(QColor(config_estatus["fg"]))
                            break

                # --- FORMATO CONDICIONAL PARA MODALIDAD ---
                elif indice_col == col_modalidad:
                    if valor_celda == "ENT":
                        item.setBackground(QColor("#FFCBCE"))
                        item.setForeground(QColor("#943126"))
                    elif valor_celda == "AUT":
                        item.setBackground(QColor("#C6F3CE"))
                        item.setForeground(QColor("#1E8449"))
                    elif valor_celda == "RET":
                        item.setBackground(QColor("#FFEB9C"))
                        item.setForeground(QColor("#7D6608"))

                # --- FORMATO CONDICIONAL PARA MATERIAL ---
                elif indice_col == col_material:
                    for config_material in CATALOGO_MATERIALES.values():
                        if str(config_material["desc_nom_corto"]).upper() in str(valor_celda).upper():
                            if "bg" in config_material:
                                item.setBackground(QColor(config_material["bg"]))
                            if "fg" in config_material:
                                item.setForeground(QColor(config_material["fg"]))
                            break

                self.tabla.setItem(indice_fila, indice_col, item)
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
            """Formatea un par fecha/hora de trazabilidad si contiene una fecha válida."""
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
        for clave_fecha, clave_hora, etiqueta_hito in hitos_proceso:
            fecha_hora_hito = _formatear_hito_horario(clave_fecha, clave_hora)
            if fecha_hora_hito:
                lineas_horarios.append(f"  • {etiqueta_hito}: {fecha_hora_hito}")

        if lineas_horarios:
            lineas_mensaje.append("*Horarios de Proceso:*")
            lineas_mensaje.extend(lineas_horarios)

        mensaje_whatsapp = "\n".join(lineas_mensaje)

        # 7. Copiar al portapapeles de Windows y confirmar al usuario
        QApplication.clipboard().setText(mensaje_whatsapp)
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
            f"--- Mensaje copiado ---\n{mensaje_whatsapp}",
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
            remisiones_seleccionadas = [str(rem).strip() for rem in remisiones_automaticas if str(rem).strip()]
        else:
            remisiones_seleccionadas = []
            # 1. Escanear Tabla buscando checkboxes marcados
            total_filas = self.tabla.rowCount()
            for indice_fila in range(total_filas):
                contenedor_checkbox = self.tabla.cellWidget(indice_fila, 0)
                if contenedor_checkbox:
                    checkbox = contenedor_checkbox.findChild(QCheckBox)
                    if checkbox and checkbox.isChecked():
                        remision_id = str(checkbox.property("id_identificador")).strip()
                        remisiones_seleccionadas.append(remision_id)

        if not remisiones_seleccionadas:
            if not modo_silencioso:
                QMessageBox.warning(self, "Atención", "Seleccione al menos un operador de la lista para llamar.")
            return

        # 2. Agrupar remisiones por Número de transporte (Evita entrar 2 veces a VT02N en un Full)
        # Estructura: { "4800123456": ["7530000001", "7530000002"] }
        mapa_transportes = {}
        remisiones_sin_transporte = []

        for registro in self.datos_totales:
            remision_actual = str(registro.get("remision", "")).strip()
            if remision_actual in remisiones_seleccionadas:
                num_transporte = str(registro.get("transporte", "")).strip()
                if es_transporte_valido(num_transporte):
                    if num_transporte not in mapa_transportes:
                        mapa_transportes[num_transporte] = []
                    mapa_transportes[num_transporte].append(remision_actual)
                else:
                    remisiones_sin_transporte.append(remision_actual)

        if remisiones_sin_transporte and not modo_silencioso:
            QMessageBox.warning(
                self,
                "transporte Faltante",
                f"Las siguientes remisiones aún no tienen número de transporte válido:\n{', '.join(remisiones_sin_transporte)}",
            )
        if not mapa_transportes:
            return

        # 3. Validación preventiva de capacidad y confirmación (solo en modo manual)
        if not modo_silencioso:
            seleccion_por_linea = {}
            for num_transporte, remisiones_transporte in mapa_transportes.items():
                registro_ref = next(
                    (
                        registro for registro in self.datos_totales
                        if str(registro.get("remision", "")).strip() in remisiones_transporte
                        or str(registro.get("transporte", "")).strip() == num_transporte
                    ),
                    None,
                )
                if not registro_ref:
                    continue
                grupo_material = str(registro_ref.get("gpo_material", "")).strip().lower()
                c_exp = str(registro_ref.get("c_exp", "")).strip().upper()
                tipo_unidad = obtener_tipo_unidad(registro_ref.get("clase_expedicion", ""))
                clave_linea = (grupo_material, c_exp)
                if clave_linea not in seleccion_por_linea:
                    seleccion_por_linea[clave_linea] = {"unidades": 0, "fulles": 0}
                seleccion_por_linea[clave_linea]["unidades"] += 1
                if tipo_unidad == "full":
                    seleccion_por_linea[clave_linea]["fulles"] += 1

            lineas_excedidas = []
            for (grupo_material, c_exp), conteo_seleccionado in seleccion_por_linea.items():
                for config_linea in obtener_lineas_planta(self.nombre_planta, gpo=grupo_material, ce=c_exp):
                    ocupacion_linea = self._calcular_ocupacion_linea(config_linea)
                    exceso = self._evaluar_exceso_linea(
                        ocupacion_linea,
                        unidades_extra=conteo_seleccionado["unidades"],
                        fulles_extra=conteo_seleccionado["fulles"],
                    )
                    if exceso["esta_excedida"]:
                        nombre_linea = config_linea.get("nombre", "Línea")
                        lineas_excedidas.append(
                            f"{nombre_linea} ({exceso['total_unidades']}/{exceso['capacidad_total']} uds)"
                        )

            if lineas_excedidas:
                nombres_lineas = ", ".join(dict.fromkeys(lineas_excedidas))
                confirmar_capacidad = QMessageBox.warning(
                    self,
                    "Capacidad Máxima Superada",
                    f"Vas a superar la capacidad de unidades máximas dentro de planta en {nombres_lineas}. ¿Deseas continuar?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if confirmar_capacidad != QMessageBox.Yes:
                    return
            else:
                # Confirmación normal del usuario en Báscula
                confirmar_llamado = QMessageBox.question(
                    self,
                    "Confirmar Llamado",
                    f"¿Desea llamar a {len(mapa_transportes)} unidad(es) ({len(remisiones_seleccionadas)} remisiones) a Báscula?",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if confirmar_llamado != QMessageBox.Yes:
                    return

        # 4. Armar el diccionario con la estampa de tiempo al momento
        fecha_hora_llamado = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        texto_llamado = f"{CATALOGO_ESTATUS_BASCULA['estatus_1_2']['texto']} {fecha_hora_llamado}"

        datos_modificacion_sap = {
            "TEXT3": texto_llamado
        }

        # 5. Iterar sobre cada transporte único y mandarlo a SAP VT02N dentro del Modo Túnel
        transportes_exitosos = []
        errores_sap = []

        # Importamos SAPError por si hay bloqueo en SAP
        from manager_sap import SAPError

        etiqueta_tunel = "Báscula [AUTO]" if modo_silencioso else "Báscula"
        with self.sap_manager.tunel(f"{etiqueta_tunel}: Llamar {len(mapa_transportes)} transporte(s) en VT02N"):
            for num_transporte, remisiones_transporte in mapa_transportes.items():
                try:
                    QApplication.processEvents()  # Mantiene viva la ventana de Qt5 mientras trabaja SAP
                    exito_modificacion = self.sap_manager.modificar_transporte(num_transporte, datos_modificacion_sap)

                    if exito_modificacion:
                        transportes_exitosos.append(num_transporte)
                        # Actualizamos en memoria todas las remisiones asociadas a este transporte
                        for registro in self.datos_totales:
                            if str(registro.get("transporte", "")).strip() == num_transporte:
                                registro["estatus"] = texto_llamado

                except SAPError as error_sap:
                    print(f"❌ Error SAP al llamar transporte {num_transporte}: {error_sap}")
                    errores_sap.append(f"• {error_sap}")
                except Exception as error_general:
                    print(f"❌ Error inesperado con transporte {num_transporte}: {error_general}")
                    errores_sap.append(f"transporte {num_transporte}: {error_general}")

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
                self,
                "Éxito",
                f"Se actualizaron correctamente {len(transportes_exitosos)} transporte(s) en SAP con:\n'{texto_llamado}'",
            )
        elif transportes_exitosos and errores_sap:
            detalle_errores = "\n".join(errores_sap)
            QMessageBox.warning(
                self,
                "Llamado Parcial",
                f"Se llamaron {len(transportes_exitosos)} transporte(s), pero hubo errores en otros:\n\n{detalle_errores}",
            )
        else:
            detalle_errores = "\n".join(errores_sap)
            QMessageBox.critical(
                self,
                "Error en SAP",
                f"No se pudo modificar ningún transporte en VT02N:\n\n{detalle_errores}",
            )
                
    # ==========================================================================
    # CARGA DE DATOS Y SINCRONIZACIÓN DE PARQUETS (389, 249, VT16, OFERTA)
    # ==========================================================================
    def _consultar_validacion_archivos_bascula(self) -> dict:
        """
        Consulta evaluar_descarga_diaria en manager_descargas.py para cada uno de los
        4 archivos operativos de Báscula (389 en_proceso, 389 pendientes, 249 hoy, VT16 mes).
        """
        hoy = datetime.now()
        fecha_dia = hoy.strftime("%Y%m%d")
        fecha_mes = hoy.strftime("%Y%m")
        archivos_objetivo = [
            ("ZSDMX389 (En Proceso)", os.path.join(self.ruta_base_drive, "zsdmx389", "en_proceso", f"ZSDMX389_en_proceso_{fecha_dia}.csv")),
            ("ZSDMX389 (Pendientes)", os.path.join(self.ruta_base_drive, "zsdmx389", "pendientes", f"ZSDMX389_pendientes_{fecha_dia}.csv")),
            ("ZSDMX249 (Hoy)", os.path.join(self.ruta_base_drive, "zsdmx249", f"zsdmx249_{fecha_dia}.xls")),
            ("VT16 (Mes)", os.path.join(self.ruta_base_drive, "vt16", f"VT16_{fecha_mes}.xls")),
        ]

        alguno_requiere = False
        antiguedades = []
        resumen_lineas = []

        for etiqueta, ruta_archivo in archivos_objetivo:
            respuesta = evaluar_descarga_diaria(
                ruta_archivo=ruta_archivo,
                limite_minutos=self.intervalo_robot_minutos,
            )
            datos = respuesta.get("data") or {}
            if datos.get("requiere_descarga", True):
                alguno_requiere = True

            if datos.get("existe"):
                hora_mod = datos.get("ultima_actualizacion") or "--/--/---- --:--:--"
                antiguedad_min = datos.get("antiguedad_min")
                if antiguedad_min is not None:
                    antiguedades.append(antiguedad_min)
                    resumen_lineas.append(f"• {etiqueta}: {hora_mod} (hace {antiguedad_min:.1f} min)")
                else:
                    resumen_lineas.append(f"• {etiqueta}: {hora_mod}")
            else:
                resumen_lineas.append(f"• {etiqueta}: Sin archivo descargado hoy")

        return {
            "requiere_descarga": alguno_requiere,
            "max_antiguedad_min": max(antiguedades) if antiguedades else None,
            "resumen_lineas": resumen_lineas,
        }

    def solicitar_sincronizacion_sap_manual(self):
        """
        Muestra la fecha/hora de la última actualización de los archivos operativos (389/249/VT16)
        y pregunta al usuario si desea forzar la descarga desde SAP (Sí / No).
        """
        estado_archivos = self._consultar_validacion_archivos_bascula()
        detalle_actualizacion = "\n".join(estado_archivos["resumen_lineas"])
        mensaje = (
            f"Última actualización de archivos operativos:\n\n"
            f"{detalle_actualizacion}\n\n"
            f"¿Desea forzar la actualización desde SAP?"
        )
        respuesta = QMessageBox.question(
            self,
            "Actualizar SAP (249 / VT16 / 389)",
            mensaje,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if respuesta == QMessageBox.Yes:
            self._robot_bascula(forzar_descargas=True)

    def _robot_bascula(self, forzar_descargas: bool = False):
        """
        Orquestación periódica del Robot de Báscula (cada 10 min):
        - En modo automático (forzar_descargas=False): consulta evaluar_descarga_diaria en
          manager_descargas.py para cada archivo operativo (389, 249, VT16). Si todos tienen menos
          de 10 minutos (ej. descargados por manager_robot.py u otra planta), omite llamadas a SAP
          y solo refresca parquets y UI.
        - Si algún archivo supera 10 minutos o si forzar_descargas=True, ejecuta las descargas
          correspondientes en SAP en Modo Túnel / Fila Virtual y recarga parquets y UI.
        """
        def _refrescar_parquets_y_ui_local():
            """Sincroniza parquets locales y recarga el tablero y Dashboard sin consultar SAP."""
            actualizar_parquet_zsdmx389(ruta_base_drive=self.ruta_base_drive)
            actualizar_parquet_vt16()
            actualizar_parquet_zsdmx249()
            obtener_oferta_plantas(ruta_base_drive=self.ruta_base_drive, limite_minutos=999)
            self.cargar_datos()

        # En modo automático, evitar encolar/tocar SAP si todos los archivos son recientes (< 10 min)
        if not forzar_descargas:
            estado_archivos = self._consultar_validacion_archivos_bascula()
            if not estado_archivos["requiere_descarga"]:
                antiguedad_txt = (
                    f"{estado_archivos['max_antiguedad_min']:.1f} min"
                    if estado_archivos["max_antiguedad_min"] is not None
                    else f"< {self.intervalo_robot_minutos} min"
                )
                print(
                    f"ℹ️ [{datetime.now().strftime('%H:%M:%S')}] [ROBOT BÁSCULA - AUTOMÁTICO] "
                    f"Archivos vigentes (máx. {antiguedad_txt} < {self.intervalo_robot_minutos} min). "
                    f"Se omite descarga SAP y se refrescan datos locales."
                )
                try:
                    _refrescar_parquets_y_ui_local()
                    self.mostrar_mensaje_estado(
                        msg=f"Datos refrescados desde archivos recientes ({antiguedad_txt}) sin consultar SAP",
                        es_correcto=True,
                    )
                except Exception as error_local:
                    print(
                        f"⚠️ [{datetime.now().strftime('%H:%M:%S')}] [ROBOT BÁSCULA] "
                        f"Error al refrescar parquets locales: {error_local}"
                    )
                return

        def _tareas_descargas_bascula():
            """Ejecuta en secuencia las descargas SAP (389, 249, VT16), actualiza parquets y recarga la UI."""
            # Revalidar antigüedad al tomar turno en la fila virtual si es automático
            if not forzar_descargas and not self._consultar_validacion_archivos_bascula()["requiere_descarga"]:
                print(
                    f"ℹ️ [{datetime.now().strftime('%H:%M:%S')}] [ROBOT BÁSCULA - AUTOMÁTICO] "
                    f"Archivos ya actualizados recientemente (< {self.intervalo_robot_minutos} min). "
                    f"Se omite descarga SAP."
                )
                try:
                    _refrescar_parquets_y_ui_local()
                except Exception as error_local:
                    print(
                        f"⚠️ [{datetime.now().strftime('%H:%M:%S')}] [ROBOT BÁSCULA] "
                        f"Error al refrescar parquets locales: {error_local}"
                    )
                return

            if not self.sap_manager.validar_conexion():
                return
            modo_texto = "FORZADO" if forzar_descargas else "AUTOMÁTICO"
            print(f"⏳ [{datetime.now().strftime('%H:%M:%S')}] [ROBOT BÁSCULA - {modo_texto}] Iniciando actualización (ZSDMX389 + ZSDMX249 + VT16)...")
            limite_minutos_efectivo = 0 if forzar_descargas else self.intervalo_robot_minutos
            try:
                # 1. Descarga ZSDMX389 (En Proceso y Pendientes)
                resultado_descarga_389 = self.manager_descargas.descargar_zsdmx389(
                    self.ruta_base_drive,
                    tipo_descarga="ambos",
                    limite_minutos=limite_minutos_efectivo,
                    forzar=forzar_descargas,
                )

                # 1.1. Crear/Actualizar 389_en_proceso.parquet y 389_pendientes.parquet (CONFIG_389)
                actualizar_parquet_zsdmx389(ruta_base_drive=self.ruta_base_drive)

                # 2. Descarga ZSDMX249 (ayer y hoy -> dias_atras=1)
                resultado_descarga_249 = self.manager_descargas.descargar_zsdmx249(
                    self.ruta_base_drive,
                    dias_atras=1,
                    extension="xls",
                    limite_minutos=limite_minutos_efectivo,
                    forzar=forzar_descargas,
                )

                # 3. Descarga VT16 (mes en curso)
                resultado_descarga_vt16 = self.manager_descargas.descargar_vt16(
                    self.ruta_base_drive,
                    extension="xls",
                    limite_minutos=limite_minutos_efectivo,
                    forzar=forzar_descargas,
                )

                # 4. Actualizar vt16.parquet primero para que el cruce de 249.parquet tome los datos en vivo
                actualizar_parquet_vt16()

                # 5. Actualizar 249.parquet (consolida nuevos/modificados y enriquece con VT16)
                actualizar_parquet_zsdmx249()

                # 6. Actualizar oferta_planta.parquet (validando limite_minutos=999 -> solo 1 vez por día)
                obtener_oferta_plantas(ruta_base_drive=self.ruta_base_drive, limite_minutos=999)

                descarga_389_ok = resultado_descarga_389.get("success", False)
                descarga_249_ok = resultado_descarga_249.get("success", False)
                descarga_vt16_ok = resultado_descarga_vt16.get("success", False)

                # Recargar datos de la vista activa (desde 389_en_proceso.parquet) y del Dashboard 249
                self.cargar_datos()

                if descarga_389_ok and descarga_249_ok and descarga_vt16_ok:
                    self.mostrar_mensaje_estado(
                        msg="SAP Sincronizado | 389 OK | 249 OK | VT16 OK",
                        es_correcto=True,
                    )
                else:
                    errores_descarga = []
                    if not descarga_389_ok:
                        errores_descarga.append(f"389: {resultado_descarga_389.get('message', 'Error')}")
                    if not descarga_249_ok:
                        errores_descarga.append(f"249: {resultado_descarga_249.get('message', 'Error')}")
                    if not descarga_vt16_ok:
                        errores_descarga.append(f"VT16: {resultado_descarga_vt16.get('message', 'Error')}")
                    mensaje_error = " | ".join(errores_descarga)
                    print(f"⚠️ [{datetime.now().strftime('%H:%M:%S')}] Aviso en robot SAP: {mensaje_error}")
                    self.mostrar_mensaje_estado(msg=mensaje_error, es_correcto=False)

            except Exception as error_bascula:
                print(f"⚠️ [{datetime.now().strftime('%H:%M:%S')}] Error crítico en ejecución de báscula: {error_bascula}")

        self.sap_manager.ejecutar_o_encolar(
            "Robot Báscula: ZSDMX389 + ZSDMX249 + VT16",
            _tareas_descargas_bascula,
        )

    def cargar_df_249(self, fecha_str: str = None, recargar_parquet: bool = False):
        """
        Mantiene en memoria 'self.df_249_historico' acotado a los últimos 2 meses para la planta
        activa del Dashboard (solo lee disco si recargar_parquet=True o cambió de planta) y
        extrae al instante 'self.df_249' para la fecha seleccionada.
        """
        try:
            hoy_qdate = QDate.currentDate()
            self.dashboard_widget.date_picker.setMinimumDate(hoy_qdate.addMonths(-2))
            self.dashboard_widget.date_picker.setMaximumDate(hoy_qdate)
            if not fecha_str:
                fecha_str = self.dashboard_widget.obtener_fecha_seleccionada_str()

            c_exp_dashboard = list(self.dashboard_widget.codigos_sap or self.session_data.planta_gui_codigos)
            clave_codigos = tuple(sorted(set(normalizar_codigos_c_exp(c_exp_dashboard))))

            # Cargar 249.parquet (acotado a 2 meses atrás) solo cuando es necesario
            if (
                recargar_parquet
                or self.df_249_historico.empty
                or self._codigos_df_249_historico != clave_codigos
            ):
                self.df_249_historico = obtener_df_249(
                    codigos_planta=c_exp_dashboard,
                    fecha_sm=None,
                    meses_atras=2,
                )
                self._codigos_df_249_historico = clave_codigos

            if not self.df_249_historico.empty and "fch_sm_real" in self.df_249_historico.columns:
                df_planta_actual = self.df_249_historico[
                    self.df_249_historico["fch_sm_real"] == fecha_str
                ].copy()
            else:
                df_planta_actual = pd.DataFrame()

            # Si en el arranque inicial hoy aún no tiene registros en 249.parquet,
            # seleccionamos automáticamente la fecha más reciente con salidas de la planta
            if df_planta_actual.empty and not self._auto_fecha_249_aplicada:
                self._auto_fecha_249_aplicada = True
                if not self.df_249_historico.empty and "fch_sm_real" in self.df_249_historico.columns:
                    fechas_validas = sorted(
                        [
                            fecha for fecha in self.df_249_historico["fch_sm_real"].dropna().astype(str).unique()
                            if fecha and fecha != "NaT"
                        ]
                    )
                    if fechas_validas:
                        ultima_fecha = fechas_validas[-1]
                        qdate_ultima = QDate.fromString(ultima_fecha, "yyyy-MM-dd")
                        if qdate_ultima.isValid():
                            self.dashboard_widget.date_picker.blockSignals(True)
                            self.dashboard_widget.date_picker.setDate(qdate_ultima)
                            self.dashboard_widget.date_picker.blockSignals(False)
                            fecha_str = ultima_fecha
                            df_planta_actual = self.df_249_historico[
                                self.df_249_historico["fch_sm_real"] == fecha_str
                            ].copy()
            else:
                self._auto_fecha_249_aplicada = True

            self.df_249 = df_planta_actual
            # Invalidar caché de pendientes al cambiar fecha, planta o recargar datos
            self._cache_pendientes_vt16 = {"clave": None, "datos": []}
            metricas = self.calcular_metricas_dashboard_249(fecha_str=fecha_str)
            self.dashboard_widget.renderizar_metricas(metricas)

        except Exception as error_carga_249:
            print(f"⚠️ Error al cargar/calcular df_249 para el Dashboard: {error_carga_249}")

    def actualizar_metricas_dashboard_desde_filtros(self):
        """Recalcula al instante gráficos y tablas de producto usando self.df_249 en memoria al cambiar selectores."""
        try:
            fecha_str = self.dashboard_widget.obtener_fecha_seleccionada_str()
            metricas = self.calcular_metricas_dashboard_249(fecha_str=fecha_str)
            self.dashboard_widget.renderizar_metricas(metricas)
        except Exception as error_filtros:
            print(f"⚠️ Error al aplicar filtros dinámicos en Dashboard: {error_filtros}")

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
                str(registro_previo.get("remision", "")).strip(): registro_previo.get("estatus", "")
                for registro_previo in self.datos_totales
                if "llamado" in str(registro_previo.get("estatus", "")).lower()
            }

            estatus_en_espera = CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"]
            for registro_nuevo in nuevos_datos:
                remision_id = str(registro_nuevo.get("remision", "")).strip()
                if remision_id in remisiones_llamadas and registro_nuevo.get("estatus") == estatus_en_espera:
                    registro_nuevo["estatus"] = remisiones_llamadas[remision_id]

            self.datos_totales = nuevos_datos
            self.cargar_df_249(recargar_parquet=True)
            self.actualizar_interfaz_vista()
            self.evaluar_llamado_automatico()

        except Exception as error_carga_389:
            print(f"⚠️ Aviso: No se pudo refrescar el tablero de báscula desde 389_en_proceso.parquet: {error_carga_389}")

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

        nombre_planta_dashboard = getattr(self.dashboard_widget, "nombre_planta", self.nombre_planta)
        codigos_dashboard = getattr(self.dashboard_widget, "codigos_sap", self.codigos_sap)

        info_planta_catalogo = CATALOGO_PLANTAS.get(nombre_planta_dashboard or "", {})
        turnos_operativos = int(info_planta_catalogo.get("turnos_operativos", 3) or 3)
        nombre_centro_catalogo = str(info_planta_catalogo.get("nombre_centro", "")).strip().upper()
        c_exp_planta = normalizar_codigos_c_exp(codigos_dashboard)

        nombres_turnos = ["1er turno", "2do turno", "3er turno"]
        resultado_vacio = {
            "semana_oferta": None,
            "oferta_planta": 0.0,
            "turnos_operativos": turnos_operativos,
            "mix_planta": {"granel": 0.0, "envasado": 0.0},
            "por_centro": {c_exp: {"granel": 0.0, "envasado": 0.0} for c_exp in c_exp_planta},
            "por_turno": {turno: {"granel": 0.0, "envasado": 0.0} for turno in nombres_turnos},
            "productos_envasado": {},
            "productos_granel_bigbag": {},
        }

        rutas_oferta = obtener_rutas_transaccion("oferta_planta")
        ruta_archivo_parquet = rutas_oferta["archivo_parquet"]
        if not os.path.exists(ruta_archivo_parquet):
            return resultado_vacio

        # Cargar con caché basado en fecha de modificación para no releer el disco innecesariamente
        try:
            mtime_actual = os.path.getmtime(ruta_archivo_parquet)
            if (
                self._cache_oferta_parquet["df"] is not None
                and self._cache_oferta_parquet["ruta"] == ruta_archivo_parquet
                and self._cache_oferta_parquet["mtime"] == mtime_actual
            ):
                df_oferta = self._cache_oferta_parquet["df"].copy()
            else:
                try:
                    df_oferta = pd.read_parquet(ruta_archivo_parquet, engine="fastparquet")
                except Exception:
                    df_oferta = pd.read_parquet(ruta_archivo_parquet)
                self._cache_oferta_parquet["ruta"] = ruta_archivo_parquet
                self._cache_oferta_parquet["mtime"] = mtime_actual
                self._cache_oferta_parquet["df"] = df_oferta.copy()
        except Exception as error_lectura:
            print(f"⚠️ [oferta_planta.parquet] Error leyendo '{ruta_archivo_parquet}': {error_lectura}")
            return resultado_vacio

        if df_oferta is None or df_oferta.empty:
            return resultado_vacio

        # 1. Filtrar por planta (por c_exp en códigos de la planta activa o respaldo por nombre_centro)
        col_c_exp = df_oferta["c_exp"].fillna("").astype(str).str.strip().str.upper()
        if c_exp_planta:
            df_planta = df_oferta[col_c_exp.isin(c_exp_planta)].copy()
            if df_planta.empty and nombre_centro_catalogo and "nombre_centro" in df_oferta.columns:
                col_nombre_centro = df_oferta["nombre_centro"].fillna("").astype(str).str.strip().str.upper()
                df_planta = df_oferta[col_nombre_centro == nombre_centro_catalogo].copy()
        elif nombre_centro_catalogo and "nombre_centro" in df_oferta.columns:
            col_nombre_centro = df_oferta["nombre_centro"].fillna("").astype(str).str.strip().str.upper()
            df_planta = df_oferta[col_nombre_centro == nombre_centro_catalogo].copy()
        else:
            df_planta = df_oferta.copy()

        if df_planta.empty:
            return resultado_vacio

        # Si el parquet trae turnos_operativos enriquecidos desde CATALOGO_PLANTAS, usarlos
        if "turnos_operativos" in df_planta.columns:
            turnos_validos = pd.to_numeric(df_planta["turnos_operativos"], errors="coerce").dropna()
            if not turnos_validos.empty:
                turnos_operativos = int(turnos_validos.iloc[0])

        # 2. Determinar la semana vigente (última semana declarada <= semana de fecha_dt, válida para semanas subsecuentes)
        semana_objetivo = int(fecha_dt.isocalendar()[1])
        semanas_disponibles = sorted(
            pd.to_numeric(df_planta["semana"], errors="coerce").dropna().astype(int).unique()
        )
        if not semanas_disponibles:
            return resultado_vacio
        semanas_candidatas = [semana for semana in semanas_disponibles if semana <= semana_objetivo]
        semana_vigente = int(semanas_candidatas[-1]) if semanas_candidatas else int(semanas_disponibles[-1])

        df_semana_vigente = df_planta[pd.to_numeric(df_planta["semana"], errors="coerce") == semana_vigente].copy()
        if df_semana_vigente.empty:
            return resultado_vacio

        serie_familia = df_semana_vigente["material_familia"].fillna("").astype(str).str.strip().str.lower()
        serie_toneladas = pd.to_numeric(df_semana_vigente["ton_of"], errors="coerce").fillna(0.0)
        serie_c_exp_vigente = df_semana_vigente["c_exp"].fillna("").astype(str).str.strip().str.upper()

        # 3. Calcular Mix Planta y Oferta Total Planta (tonelaje POR DÍA)
        total_granel = float(serie_toneladas[serie_familia == "granel"].sum())
        total_envasado = float(serie_toneladas[serie_familia == "envasado"].sum())
        oferta_total = total_granel + total_envasado

        # 4. Calcular Objetivos por Centro de Expedición (c_exp)
        objetivo_por_centro = {}
        centros_a_evaluar = c_exp_planta if c_exp_planta else sorted(serie_c_exp_vigente.unique())
        for c_exp_centro in centros_a_evaluar:
            granel_centro = float(serie_toneladas[(serie_c_exp_vigente == c_exp_centro) & (serie_familia == "granel")].sum())
            envasado_centro = float(serie_toneladas[(serie_c_exp_vigente == c_exp_centro) & (serie_familia == "envasado")].sum())
            objetivo_por_centro[c_exp_centro] = {"granel": granel_centro, "envasado": envasado_centro}

        # 5. Calcular Objetivos por turno (oferta_planta / turnos_operativos)
        divisor_turnos = float(max(1, turnos_operativos))
        objetivo_granel_turno = round(total_granel / divisor_turnos, 2)
        objetivo_envasado_turno = round(total_envasado / divisor_turnos, 2)

        objetivo_por_turno = {}
        for indice_turno, nombre_turno in enumerate(nombres_turnos, start=1):
            if indice_turno <= turnos_operativos:
                objetivo_por_turno[nombre_turno] = {"granel": objetivo_granel_turno, "envasado": objetivo_envasado_turno}
            else:
                objetivo_por_turno[nombre_turno] = {"granel": 0.0, "envasado": 0.0}

        # 6. Calcular Objetivos por Producto (Envasado vs Granel + Big Bag) — Global y por Centro
        productos_envasado = {}
        productos_granel_bigbag = {}
        productos_envasado_por_centro = {}
        productos_granel_por_centro = {}

        df_semana_vigente["_nom_corto_u"] = (
            df_semana_vigente["mat_nom_corto"].fillna("").astype(str).str.strip().str.upper()
        )
        df_semana_vigente["_fam_l"] = serie_familia
        df_semana_vigente["_ton_v"] = serie_toneladas
        df_semana_vigente["_ce_u"] = serie_c_exp_vigente

        df_agrupado_producto = (
            df_semana_vigente.groupby(["_ce_u", "_nom_corto_u", "_fam_l"], as_index=False, sort=False)["_ton_v"]
            .sum()
        )
        for _, fila_producto in df_agrupado_producto.iterrows():
            c_exp_producto = str(fila_producto["_ce_u"]).strip().upper()
            nombre_producto_raw = str(fila_producto["_nom_corto_u"]).strip().upper()
            # Particularidad Planta Tula: separar GRANEL por línea (MX47 -> GRANEL L1, MX57 -> GRANEL L2)
            nombre_producto = self._resolver_producto_operativo(nombre_producto_raw, c_exp_producto)
            familia_producto = str(fila_producto["_fam_l"]).strip().lower()
            toneladas_producto = float(fila_producto["_ton_v"])

            # Omitir productos sin oferta (> 0) para no mostrar materiales de otro centro con objetivo en 0
            if toneladas_producto <= 0:
                continue

            if familia_producto == "granel" or "BIG BAG" in nombre_producto:
                productos_granel_bigbag[nombre_producto] = productos_granel_bigbag.get(nombre_producto, 0.0) + toneladas_producto
                productos_del_centro = productos_granel_por_centro.setdefault(c_exp_producto, {})
                productos_del_centro[nombre_producto] = productos_del_centro.get(nombre_producto, 0.0) + toneladas_producto
            elif familia_producto == "envasado":
                productos_envasado[nombre_producto] = productos_envasado.get(nombre_producto, 0.0) + toneladas_producto
                productos_del_centro = productos_envasado_por_centro.setdefault(c_exp_producto, {})
                productos_del_centro[nombre_producto] = productos_del_centro.get(nombre_producto, 0.0) + toneladas_producto

        return {
            "semana_oferta": semana_vigente,
            "oferta_planta": oferta_total,
            "turnos_operativos": turnos_operativos,
            "mix_planta": {"granel": total_granel, "envasado": total_envasado},
            "por_centro": objetivo_por_centro,
            "por_turno": objetivo_por_turno,
            "productos_envasado": productos_envasado,
            "productos_granel_bigbag": productos_granel_bigbag,
            "productos_envasado_por_centro": productos_envasado_por_centro,
            "productos_granel_por_centro": productos_granel_por_centro,
        }

    @staticmethod
    def _sumar_pendientes_producto(pendientes_por_producto: dict, nombre_producto_norm: str) -> float:
        """Suma las toneladas por cargar de un producto, considerando materiales combinados separados por '/'."""
        return sum(
            toneladas
            for clave_material, toneladas in pendientes_por_producto.items()
            if nombre_producto_norm == clave_material
            or nombre_producto_norm in [segmento.strip() for segmento in clave_material.split("/")]
        )

    def _calcular_salidas_por_turno(
        self,
        df_249: pd.DataFrame,
        serie_toneladas: pd.Series,
        serie_familia: pd.Series,
        objetivo_por_turno: dict,
        fecha_dt: datetime,
        ahora: datetime,
    ) -> tuple:
        """Calcula las salidas reales, objetivos y factor de tendencia por cada turno (1er, 2do y 3er turno)."""
        salidas_por_turno = {}
        serie_turno = (
            df_249["turno_salida"].fillna("sin turno").astype(str).str.strip().str.lower()
            if not df_249.empty and "turno_salida" in df_249.columns
            else pd.Series(dtype=str)
        )

        # Normalizamos nombres de turno a minúsculas para empatar '1er Turno' (VT16) con '1er turno'
        definicion_turnos = [
            ("1er turno", (0, 7)),
            ("2do turno", (7, 15)),
            ("3er turno", (15, 24)),
        ]
        for nombre_turno, (hora_inicio, hora_fin) in definicion_turnos:
            if not df_249.empty:
                salidas_granel_turno = float(
                    serie_toneladas[(serie_turno == nombre_turno) & (serie_familia == "granel")].sum()
                )
                salidas_envasado_turno = float(
                    serie_toneladas[(serie_turno == nombre_turno) & (serie_familia == "envasado")].sum()
                )
            else:
                salidas_granel_turno = 0.0
                salidas_envasado_turno = 0.0

            objetivo_turno = objetivo_por_turno.get(nombre_turno, {"granel": 0.0, "envasado": 0.0})

            # Factor tendencia del turno (si es hoy y el turno sigue en curso, proyecta hasta fin del turno)
            duracion_turno_horas = float(hora_fin - hora_inicio)
            if fecha_dt.date() == ahora.date() and hora_inicio <= ahora.hour < hora_fin:
                horas_transcurridas_turno = max(0.5, (ahora.hour - hora_inicio) + (ahora.minute / 60.0))
                factor_tendencia_turno = duracion_turno_horas / horas_transcurridas_turno
            else:
                factor_tendencia_turno = 1.0

            salidas_por_turno[nombre_turno] = {
                "granel": {"salidas": salidas_granel_turno, "objetivo": float(objetivo_turno.get("granel", 0.0))},
                "envasado": {"salidas": salidas_envasado_turno, "objetivo": float(objetivo_turno.get("envasado", 0.0))},
                "factor_tend": factor_tendencia_turno,
            }
        return salidas_por_turno, serie_turno

    def _calcular_arribos_y_pendientes_389(
        self,
        df_249: pd.DataFrame,
        serie_toneladas: pd.Series,
        total_cargado: float,
        c_exp_dashboard: list,
        fecha_referencia,
        ahora: datetime,
    ) -> dict:
        """
        Calcula el balance de arribos (más de 1 día vs hoy) y toneladas por cargar por producto y centro,
        combinando lo ya cargado en 249.parquet con lo pendiente de carga en 389_en_proceso.parquet.
        """
        arribo_mas_1d = 0.0
        arribo_hoy = 0.0
        por_cargar_por_producto = {}
        por_cargar_por_producto_centro = {}
        productos_pendientes_por_familia = {"ENVASADO_SIN_BIGBAG": set(), "GRANEL_Y_BIGBAG": set()}
        productos_pendientes_por_familia_centro = {}

        # 4.1 Ya cargado (249.parquet) usando columna precalculada 'estatus_carga_tiempo'
        if not df_249.empty:
            if "estatus_carga_tiempo" in df_249.columns:
                es_arribo_anterior_249 = df_249["estatus_carga_tiempo"].fillna("").astype(str) == "REZAGADO"
                arribo_mas_1d += float(serie_toneladas[es_arribo_anterior_249].sum())
                arribo_hoy += float(serie_toneladas[~es_arribo_anterior_249].sum())
            elif "1_fch_planificacion" in df_249.columns:
                fecha_ref_iso = fecha_referencia.strftime("%Y-%m-%d")
                serie_planif_249 = df_249["1_fch_planificacion"].fillna("").astype(str).str.strip()
                es_arribo_anterior_249 = (serie_planif_249 != "") & (serie_planif_249 < fecha_ref_iso)
                arribo_mas_1d += float(serie_toneladas[es_arribo_anterior_249].sum())
                arribo_hoy += float(serie_toneladas[~es_arribo_anterior_249].sum())
            else:
                arribo_hoy += total_cargado

        # 4.2 Pendiente de carga al cierre de fecha_referencia (hoy o histórico)
        #     en memoria usando self.df_249_historico precalculado + 389_en_proceso
        fecha_ref_str = fecha_referencia.strftime("%Y-%m-%d")
        c_exp_session = set(normalizar_codigos_c_exp(self.session_data.planta_gui_codigos))
        c_exp_dashboard_norm = sorted(set(normalizar_codigos_c_exp(c_exp_dashboard)))
        clave_cache = (fecha_ref_str, tuple(c_exp_dashboard_norm))

        if self._cache_pendientes_vt16.get("clave") == clave_cache:
            unidades_pendientes_fecha = self._cache_pendientes_vt16.get("datos", [])
        else:
            unidades_389_ref = self.datos_totales if set(c_exp_dashboard_norm) == c_exp_session else None
            unidades_pendientes_fecha = obtener_pendientes_por_fecha_vt16(
                fecha_str=fecha_ref_str,
                codigos_planta=c_exp_dashboard,
                ruta_base_drive=self.ruta_base_drive,
                unidades_en_proceso_389=unidades_389_ref,
                df_249_historico=self.df_249_historico,
            )
            self._cache_pendientes_vt16 = {"clave": clave_cache, "datos": unidades_pendientes_fecha}

        for unidad_pendiente in unidades_pendientes_fecha:
            toneladas_unidad = float(unidad_pendiente.get("toneladas", 0.0) or 0.0)
            if toneladas_unidad <= 0:
                continue

            fecha_planificacion = parsear_fecha_sap(unidad_pendiente.get("fch_planif", ""))
            es_arribo_anterior = bool(
                fecha_planificacion is not None and fecha_planificacion.date() < fecha_referencia
            )
            if es_arribo_anterior:
                arribo_mas_1d += toneladas_unidad
            else:
                arribo_hoy += toneladas_unidad

            material_unidad_raw = str(unidad_pendiente.get("material", "")).strip().upper()
            c_exp_unidad = str(unidad_pendiente.get("c_exp", "")).strip().upper()
            grupo_material_unidad = str(unidad_pendiente.get("gpo_material", "")).strip().lower()

            # Particularidad Planta Tula: separar GRANEL en GRANEL L1 (MX47) y GRANEL L2 (MX57)
            segmentos_material = [
                self._resolver_producto_operativo(segmento, c_exp_unidad)
                for segmento in material_unidad_raw.split("/")
                if segmento.strip()
            ]
            material_unidad = " / ".join(segmentos_material) if segmentos_material else material_unidad_raw

            por_cargar_por_producto[material_unidad] = (
                por_cargar_por_producto.get(material_unidad, 0.0) + toneladas_unidad
            )
            pendientes_centro = por_cargar_por_producto_centro.setdefault(c_exp_unidad, {})
            pendientes_centro[material_unidad] = pendientes_centro.get(material_unidad, 0.0) + toneladas_unidad

            for material_individual in segmentos_material:
                clave_familia_pendiente = (
                    "GRANEL_Y_BIGBAG"
                    if (grupo_material_unidad == "granel" or "BIG BAG" in material_individual)
                    else "ENVASADO_SIN_BIGBAG"
                )
                productos_pendientes_por_familia[clave_familia_pendiente].add(material_individual)
                familias_pendientes_centro = productos_pendientes_por_familia_centro.setdefault(
                    c_exp_unidad, {"ENVASADO_SIN_BIGBAG": set(), "GRANEL_Y_BIGBAG": set()}
                )
                familias_pendientes_centro[clave_familia_pendiente].add(material_individual)

        total_arribado = arribo_mas_1d + arribo_hoy
        total_por_cargar = max(0.0, total_arribado - total_cargado)

        return {
            "arribo_mas_1d": arribo_mas_1d,
            "arribo_hoy": arribo_hoy,
            "total_arribado": total_arribado,
            "total_por_cargar": total_por_cargar,
            "por_cargar_por_producto": por_cargar_por_producto,
            "por_cargar_por_producto_centro": por_cargar_por_producto_centro,
            "productos_pendientes_por_familia": productos_pendientes_por_familia,
            "productos_pendientes_por_familia_centro": productos_pendientes_por_familia_centro,
        }

    def _armar_filas_tabla_producto(
        self,
        objetivos_por_producto: dict,
        filtro_familia_extra: str,
        serie_toneladas_filtradas: pd.Series,
        serie_familias_filtradas: pd.Series,
        serie_materiales_filtrados: pd.Series,
        pendientes_por_producto: dict,
        productos_pendientes_por_familia: dict,
        factor_objetivo_turno: float,
    ) -> list:
        """Construye y ordena las filas de producto (cargado, objetivo, por cargar y fila Total)."""
        filas_tabla = []
        total_cargado_tabla = 0.0
        total_objetivo_tabla = 0.0
        total_por_cargar_tabla = 0.0
        productos_vistos = set()

        for nombre_producto, objetivo_base in objetivos_por_producto.items():
            producto_norm = nombre_producto.strip().upper()
            productos_vistos.add(producto_norm)
            ton_cargadas = (
                float(serie_toneladas_filtradas[serie_materiales_filtrados == producto_norm].sum())
                if not serie_toneladas_filtradas.empty
                else 0.0
            )
            objetivo_escalado = float(objetivo_base) * factor_objetivo_turno
            ton_por_cargar = self._sumar_pendientes_producto(pendientes_por_producto, producto_norm)

            total_cargado_tabla += ton_cargadas
            total_objetivo_tabla += objetivo_escalado
            total_por_cargar_tabla += ton_por_cargar
            filas_tabla.append({
                "producto": nombre_producto,
                "cargado": ton_cargadas,
                "obj": objetivo_escalado,
                "por_cargar": ton_por_cargar,
                "es_total": False,
            })

        # Incluir cualquier otro producto con salida real que no estuviera en la plantilla fija
        if not serie_toneladas_filtradas.empty and filtro_familia_extra:
            if filtro_familia_extra == "ENVASADO_SIN_BIGBAG":
                mascara_extra = (serie_familias_filtradas == "envasado") & (
                    ~serie_materiales_filtrados.str.contains("BIG BAG")
                )
            else:
                mascara_extra = (serie_familias_filtradas == "granel") | (
                    serie_materiales_filtrados.str.contains("BIG BAG")
                )

            for producto_real in sorted(serie_materiales_filtrados[mascara_extra].unique()):
                if not producto_real or producto_real in productos_vistos:
                    continue
                ton_cargadas_real = float(
                    serie_toneladas_filtradas[serie_materiales_filtrados == producto_real].sum()
                )
                if ton_cargadas_real <= 0:
                    continue
                ton_por_cargar_real = self._sumar_pendientes_producto(pendientes_por_producto, producto_real)
                total_cargado_tabla += ton_cargadas_real
                total_por_cargar_tabla += ton_por_cargar_real
                productos_vistos.add(producto_real)
                filas_tabla.append({
                    "producto": producto_real,
                    "cargado": ton_cargadas_real,
                    "obj": 0.0,
                    "por_cargar": ton_por_cargar_real,
                    "es_total": False,
                })

        # Incluir productos con unidades pendientes en 389 aunque aún no tengan salidas en 249 ni oferta
        if filtro_familia_extra:
            for producto_pendiente in sorted(productos_pendientes_por_familia.get(filtro_familia_extra, set())):
                if not producto_pendiente or producto_pendiente in productos_vistos:
                    continue
                ton_solo_pendiente = self._sumar_pendientes_producto(pendientes_por_producto, producto_pendiente)
                if ton_solo_pendiente <= 0:
                    continue
                productos_vistos.add(producto_pendiente)
                total_por_cargar_tabla += ton_solo_pendiente
                filas_tabla.append({
                    "producto": producto_pendiente,
                    "cargado": 0.0,
                    "obj": 0.0,
                    "por_cargar": ton_solo_pendiente,
                    "es_total": False,
                })

        # Ordenar de mayor a menor según cargado (y desempate por objetivo y nombre)
        filas_tabla.sort(key=lambda fila: (-fila["cargado"], -fila["obj"], fila["producto"]))

        filas_tabla.append({
            "producto": "Total",
            "cargado": total_cargado_tabla,
            "obj": total_objetivo_tabla,
            "por_cargar": total_por_cargar_tabla,
            "es_total": True,
        })
        return filas_tabla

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

        config_oferta = self.calcular_oferta_planta_desde_parquet(fecha_dt=fecha_dt)
        semana_oferta = config_oferta.get("semana_oferta")
        oferta_planta = float(config_oferta.get("oferta_planta", 0.0))
        turnos_operativos = float(config_oferta.get("turnos_operativos", 3.0))
        objetivo_mix_planta = config_oferta.get("mix_planta", {"granel": 0.0, "envasado": 0.0})
        objetivo_por_centro = config_oferta.get("por_centro", {})
        objetivo_por_turno = config_oferta.get("por_turno", {})
        objetivo_productos_envasado = config_oferta.get("productos_envasado", {})
        objetivo_productos_granel = config_oferta.get("productos_granel_bigbag", {})

        df_249 = self.df_249 if self.df_249 is not None else pd.DataFrame()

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
        if not df_249.empty:
            serie_familia = df_249["material_familia"].fillna("").astype(str).str.strip().str.lower()
            serie_c_exp = df_249["c_exp"].fillna("").astype(str).str.strip().str.upper()
            serie_toneladas = pd.to_numeric(df_249["ton"], errors="coerce").fillna(0.0)

            salidas_granel_planta = float(serie_toneladas[serie_familia == "granel"].sum())
            salidas_envasado_planta = float(serie_toneladas[serie_familia == "envasado"].sum())
        else:
            serie_familia = pd.Series(dtype=str)
            serie_c_exp = pd.Series(dtype=str)
            serie_toneladas = pd.Series(dtype=float)
            salidas_granel_planta = 0.0
            salidas_envasado_planta = 0.0

        total_cargado = salidas_granel_planta + salidas_envasado_planta
        tendencia_global = total_cargado * factor_tendencia

        mix_planta = {
            "granel": {
                "salidas": salidas_granel_planta,
                "objetivo": float(objetivo_mix_planta.get("granel", 0.0)),
            },
            "envasado": {
                "salidas": salidas_envasado_planta,
                "objetivo": float(objetivo_mix_planta.get("envasado", 0.0)),
            },
        }

        # Caso por centro solo debe activarse si la planta tiene más de un centro (ej. Planta Tula con MX47 y MX57)
        c_exp_dashboard = list(getattr(self.dashboard_widget, "codigos_sap", self.codigos_sap) or [])
        salidas_por_centro = {}
        if len(c_exp_dashboard) > 1:
            for c_exp_norm in normalizar_codigos_c_exp(c_exp_dashboard):
                if not df_249.empty:
                    salidas_granel_centro = float(
                        serie_toneladas[(serie_c_exp == c_exp_norm) & (serie_familia == "granel")].sum()
                    )
                    salidas_envasado_centro = float(
                        serie_toneladas[(serie_c_exp == c_exp_norm) & (serie_familia == "envasado")].sum()
                    )
                else:
                    salidas_granel_centro = 0.0
                    salidas_envasado_centro = 0.0
                objetivo_centro = objetivo_por_centro.get(c_exp_norm, {"granel": 0.0, "envasado": 0.0})
                salidas_por_centro[c_exp_norm] = {
                    "granel": {"salidas": salidas_granel_centro, "objetivo": float(objetivo_centro.get("granel", 0.0))},
                    "envasado": {"salidas": salidas_envasado_centro, "objetivo": float(objetivo_centro.get("envasado", 0.0))},
                }

        # ------------------------------------------------------------------
        # 2. CONDICIONALES: SALIDAS POR TURNO (1er, 2do, 3er turno)
        # ------------------------------------------------------------------
        salidas_por_turno, serie_turno = self._calcular_salidas_por_turno(
            df_249=df_249,
            serie_toneladas=serie_toneladas,
            serie_familia=serie_familia,
            objetivo_por_turno=objetivo_por_turno,
            fecha_dt=fecha_dt,
            ahora=ahora,
        )

        # ------------------------------------------------------------------
        # 3. CONDICIONALES: SALIDAS POR MODALIDAD Y MIX ENTREGADO
        # ------------------------------------------------------------------
        totales_por_modalidad = {"ENTREGADO": 0.0, "RETIRADO": 0.0, "AUTOFLETE": 0.0}
        mix_entregado = {"granel": 0.0, "envasado": 0.0}

        if not df_249.empty:
            serie_modalidad = (
                df_249["modalidad"].fillna("").astype(str).str.strip().str.upper()
                if "modalidad" in df_249.columns
                else pd.Series("", index=df_249.index)
            )
            es_entregado = serie_modalidad.str.startswith("ENT")
            es_retirado = serie_modalidad.str.startswith("RET")
            es_autoflete = serie_modalidad.str.startswith("AUT")

            totales_por_modalidad["ENTREGADO"] = float(serie_toneladas[es_entregado].sum())
            totales_por_modalidad["RETIRADO"] = float(serie_toneladas[es_retirado].sum())
            totales_por_modalidad["AUTOFLETE"] = float(serie_toneladas[es_autoflete].sum())

            mix_entregado["granel"] = float(serie_toneladas[es_entregado & (serie_familia == "granel")].sum())
            mix_entregado["envasado"] = float(serie_toneladas[es_entregado & (serie_familia == "envasado")].sum())

        # ------------------------------------------------------------------
        # 4. ARRIBOS Y PENDIENTES "POR CARGAR" (249.parquet + 389_en_proceso.parquet)
        # ------------------------------------------------------------------
        balance_arribos = self._calcular_arribos_y_pendientes_389(
            df_249=df_249,
            serie_toneladas=serie_toneladas,
            total_cargado=total_cargado,
            c_exp_dashboard=c_exp_dashboard,
            fecha_referencia=fecha_dt.date(),
            ahora=ahora,
        )

        # ------------------------------------------------------------------
        # 5. FILTROS DINÁMICOS (PRODUCTO / TURNO / CENTRO) PARA GRÁFICOS Y TABLAS
        # ------------------------------------------------------------------
        filtros_activos = (
            self.dashboard_widget.obtener_filtros_activos()
            if hasattr(self, "dashboard_widget") and hasattr(self.dashboard_widget, "obtener_filtros_activos")
            else {"tipo_producto": "ambos", "turno": "todos", "centro": "todos"}
        )
        filtro_turno = str(filtros_activos.get("turno", "todos")).strip().lower()
        filtro_centro = str(filtros_activos.get("centro", "todos")).strip().upper()

        # Máscara combinada para gráficos y tablas de producto (los KPIs de col_izq permanecen estáticos)
        if not df_249.empty:
            mascara_filtros = pd.Series(True, index=df_249.index)
            if filtro_turno != "todos":
                mascara_filtros &= (serie_turno == filtro_turno)
            if filtro_centro != "TODOS":
                mascara_filtros &= (serie_c_exp == filtro_centro)
            serie_toneladas_filtradas = serie_toneladas[mascara_filtros]
            serie_familias_filtradas = serie_familia[mascara_filtros]
            serie_c_exp_filtrados = serie_c_exp[mascara_filtros]
            if "material_nom_corto" in df_249.columns:
                serie_materiales_filtrados = (
                    df_249.loc[mascara_filtros, "material_nom_corto"]
                    .fillna("")
                    .astype(str)
                    .str.strip()
                    .str.upper()
                )
                # Particularidad Planta Tula: separar GRANEL en GRANEL L1 (MX47) y GRANEL L2 (MX57)
                es_granel_exacto = (serie_materiales_filtrados == "GRANEL")
                serie_materiales_filtrados = serie_materiales_filtrados.mask(
                    es_granel_exacto & (serie_c_exp_filtrados == "MX47"), "GRANEL L1"
                )
                serie_materiales_filtrados = serie_materiales_filtrados.mask(
                    es_granel_exacto & (serie_c_exp_filtrados == "MX57"), "GRANEL L2"
                )
            else:
                serie_materiales_filtrados = pd.Series(dtype=str)
        else:
            serie_toneladas_filtradas = pd.Series(dtype=float)
            serie_familias_filtradas = pd.Series(dtype=str)
            serie_materiales_filtrados = pd.Series(dtype=str)

        # Escala de objetivos y tendencia según Turno y Centro seleccionados
        if filtro_centro != "TODOS":
            objetivo_centro_activo = objetivo_por_centro.get(filtro_centro, {})
            objetivo_base_granel = float(objetivo_centro_activo.get("granel", 0.0))
            objetivo_base_envasado = float(objetivo_centro_activo.get("envasado", 0.0))
            objetivos_envasado_activos = dict(
                config_oferta.get("productos_envasado_por_centro", {}).get(filtro_centro, {})
            )
            objetivos_granel_activos = dict(
                config_oferta.get("productos_granel_por_centro", {}).get(filtro_centro, {})
            )
            pendientes_por_producto_activos = balance_arribos["por_cargar_por_producto_centro"].get(filtro_centro, {})
            productos_pendientes_familia_activos = balance_arribos["productos_pendientes_por_familia_centro"].get(
                filtro_centro, {"ENVASADO_SIN_BIGBAG": set(), "GRANEL_Y_BIGBAG": set()}
            )
        else:
            objetivo_base_granel = float(objetivo_mix_planta.get("granel", 0.0))
            objetivo_base_envasado = float(objetivo_mix_planta.get("envasado", 0.0))
            objetivos_envasado_activos = dict(objetivo_productos_envasado)
            objetivos_granel_activos = dict(objetivo_productos_granel)
            pendientes_por_producto_activos = balance_arribos["por_cargar_por_producto"]
            productos_pendientes_familia_activos = balance_arribos["productos_pendientes_por_familia"]

        # Garantizar visibilidad de ambas líneas de granel en Planta Tula (GRANEL L1 y GRANEL L2)
        c_exp_dashboard_set = set(normalizar_codigos_c_exp(c_exp_dashboard))
        if "MX47" in c_exp_dashboard_set and "MX57" in c_exp_dashboard_set:
            if filtro_centro in ("TODOS", "MX47"):
                objetivos_granel_activos.setdefault("GRANEL L1", 0.0)
            if filtro_centro in ("TODOS", "MX57"):
                objetivos_granel_activos.setdefault("GRANEL L2", 0.0)

        orden_turnos = {"1er turno": 1, "2do turno": 2, "3er turno": 3}
        if filtro_turno in orden_turnos:
            indice_turno_sel = orden_turnos[filtro_turno]
            factor_objetivo_turno = (1.0 / max(1.0, turnos_operativos)) if indice_turno_sel <= turnos_operativos else 0.0
            factor_tendencia_activo = float(salidas_por_turno.get(filtro_turno, {}).get("factor_tend", 1.0))
            etiqueta_turno = filtro_turno.replace("turno", "Turno")
        else:
            factor_objetivo_turno = 1.0
            factor_tendencia_activo = factor_tendencia
            etiqueta_turno = "Todos los turnos"

        salidas_granel_filtradas = (
            float(serie_toneladas_filtradas[serie_familias_filtradas == "granel"].sum())
            if not serie_toneladas_filtradas.empty
            else 0.0
        )
        salidas_envasado_filtradas = (
            float(serie_toneladas_filtradas[serie_familias_filtradas == "envasado"].sum())
            if not serie_toneladas_filtradas.empty
            else 0.0
        )
        objetivo_granel_activo = objetivo_base_granel * factor_objetivo_turno
        objetivo_envasado_activo = objetivo_base_envasado * factor_objetivo_turno

        etiqueta_centro = filtro_centro if filtro_centro != "TODOS" else ", ".join(c_exp_dashboard)
        subtitulo_graficos = f"{etiqueta_turno}  ·  {etiqueta_centro}" if etiqueta_centro else etiqueta_turno

        datos_graficos = {
            "granel": {
                "salidas": salidas_granel_filtradas,
                "objetivo": objetivo_granel_activo,
                "tendencia": salidas_granel_filtradas * factor_tendencia_activo,
            },
            "envasado": {
                "salidas": salidas_envasado_filtradas,
                "objetivo": objetivo_envasado_activo,
                "tendencia": salidas_envasado_filtradas * factor_tendencia_activo,
            },
        }

        # ------------------------------------------------------------------
        # 6. CONDICIONALES: SALIDA POR PRODUCTO (ORDENADA DE MAYOR A MENOR POR CARGADO)
        # ------------------------------------------------------------------
        filas_envasado = self._armar_filas_tabla_producto(
            objetivos_por_producto=objetivos_envasado_activos,
            filtro_familia_extra="ENVASADO_SIN_BIGBAG",
            serie_toneladas_filtradas=serie_toneladas_filtradas,
            serie_familias_filtradas=serie_familias_filtradas,
            serie_materiales_filtrados=serie_materiales_filtrados,
            pendientes_por_producto=pendientes_por_producto_activos,
            productos_pendientes_por_familia=productos_pendientes_familia_activos,
            factor_objetivo_turno=factor_objetivo_turno,
        )
        filas_granel = self._armar_filas_tabla_producto(
            objetivos_por_producto=objetivos_granel_activos,
            filtro_familia_extra="GRANEL_Y_BIGBAG",
            serie_toneladas_filtradas=serie_toneladas_filtradas,
            serie_familias_filtradas=serie_familias_filtradas,
            serie_materiales_filtrados=serie_materiales_filtrados,
            pendientes_por_producto=pendientes_por_producto_activos,
            productos_pendientes_por_familia=productos_pendientes_familia_activos,
            factor_objetivo_turno=factor_objetivo_turno,
        )

        # Obtener estampa de tiempo de última actualización de 249.parquet
        rutas_archivo_249 = obtener_rutas_transaccion("249")
        ruta_parquet_249 = rutas_archivo_249["archivo_parquet"]
        if os.path.exists(ruta_parquet_249):
            ultima_actualizacion_str = datetime.fromtimestamp(os.path.getmtime(ruta_parquet_249)).strftime(
                "%d/%m/%Y %H:%M:%S"
            )
        else:
            ultima_actualizacion_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        return {
            "fecha_dt": fecha_dt,
            "ultima_actualizacion": ultima_actualizacion_str,
            "semana_oferta": semana_oferta,
            "total_cargado": total_cargado,
            "oferta_planta": oferta_planta,
            "tendencia_global": tendencia_global,
            "turnos_operativos": turnos_operativos,
            "factor_tendencia": factor_tendencia,
            "arribo_mas_1d": balance_arribos["arribo_mas_1d"],
            "arribo_hoy": balance_arribos["arribo_hoy"],
            "total_arribado": balance_arribos["total_arribado"],
            "total_por_cargar": balance_arribos["total_por_cargar"],
            "modalidad": totales_por_modalidad,
            "mix_entregado": mix_entregado,
            "mix_planta": mix_planta,
            "por_centro": salidas_por_centro,
            "por_turno": salidas_por_turno,
            "filtros": filtros_activos,
            "subtitulo_graficos": subtitulo_graficos,
            "graficos": datos_graficos,
            "filas_productos_envasado": filas_envasado,
            "filas_productos_granel": filas_granel,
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

    def closeEvent(self, event):
        """Detiene el temporizador del robot y restaura la configuración de energía de Windows al cerrar."""
        try:
            if hasattr(self, "timer_robot_sap") and self.timer_robot_sap.isActive():
                self.timer_robot_sap.stop()
        except Exception:
            pass
        try:
            restaurar_energia_windows()
            print(f"ℹ️ [{datetime.now().strftime('%H:%M:%S')}] [ENERGÍA] Configuración de energía de Windows restaurada.")
        except Exception as error_energia:
            print(f"⚠️ [{datetime.now().strftime('%H:%M:%S')}] [ENERGÍA] Error al restaurar energía: {error_energia}")
        event.accept()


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
