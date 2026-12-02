# gui_arribo_front.py
"""
Vista Base Compartida en PyQt5 para Auto-Arribo (Kiosco y Ventanilla).

Contiene todas las pantallas secuenciales, estilos institucionales, el widget
circular de cuenta regresiva de 60 segundos (dibujado con QPainter) y la clase
base reutilizable `GuiArriboFront` que delega toda la lógica de negocio en
`ArribosManager` (manager_arribos.py) consumiendo respuestas estándar BAPIRET2.
"""
import os
import sys
import time
import socket

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QComboBox, QHeaderView, QMessageBox, QStackedWidget, QFrame, QSizePolicy
)
from PyQt5.QtGui import QFont, QPixmap, QPainter, QPen, QColor
from PyQt5.QtCore import Qt, pyqtSignal, QTimer, QRectF

from session_data import SessionData
from manager_arribos import ArribosManager, MODO_KIOSCO, MODO_VENTANILLA
from gui_selector_planta import configurar_icono_app
from prevent_sleep import evitar_bloqueo_windows, restaurar_energia_windows


# ==============================================================================
# WIDGET CIRCULAR DE CUENTA REGRESIVA (QPainter - 60 SEGUNDOS)
# ==============================================================================
class CircularCountdownWidget(QWidget):
    """
    Indicador circular de cuenta regresiva (progress ring) dibujado con QPainter.
    Muestra los segundos restantes en el centro y reduce suavemente el arco hasta 0,
    emitiendo `tiempo_agotado_signal` al finalizar.
    """
    tiempo_agotado_signal = pyqtSignal()

    def __init__(self, duracion_segundos: int = 60, diametro: int = 104, parent=None):
        super().__init__(parent)
        self._duracion_total_ms = max(1, int(duracion_segundos)) * 1000
        self._restante_ms = self._duracion_total_ms
        self._activo = False
        self._inicio_monotonic = 0.0

        self.set_diametro(diametro)

        # Intervalo corto (100 ms) para animación fluida del anillo
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

    def set_diametro(self, diametro: int):
        """Ajusta dinámicamente el diámetro del indicador circular para pantallas compactas."""
        d = max(60, int(diametro))
        if self.width() != d or self.height() != d:
            self.setFixedSize(d, d)
            self.update()

    @property
    def segundos_restantes(self) -> int:
        if self._restante_ms <= 0:
            return 0
        return int((self._restante_ms + 999) // 1000)

    def iniciar(self, segundos: int = 60):
        """Inicia o reinicia la cuenta regresiva circular desde `segundos` hasta 0."""
        self.detener()
        seg_seguro = max(1, int(segundos))
        self._duracion_total_ms = seg_seguro * 1000
        self._restante_ms = self._duracion_total_ms
        self._inicio_monotonic = time.monotonic()
        self._activo = True
        self._timer.start()
        self.update()

    def detener(self):
        """Detiene el temporizador sin emitir señal de expiración."""
        self._activo = False
        if self._timer.isActive():
            self._timer.stop()
        self.update()

    def _tick(self):
        if not self._activo:
            return
        transcurrido_ms = int((time.monotonic() - self._inicio_monotonic) * 1000)
        self._restante_ms = max(0, self._duracion_total_ms - transcurrido_ms)
        self.update()

        if self._restante_ms <= 0:
            self.detener()
            self.tiempo_agotado_signal.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        lado = min(self.width(), self.height())
        grosor = max(6, int(round(lado * 0.085)))
        margen = grosor // 2 + 4
        rect = QRectF(
            margen,
            margen,
            lado - 2 * margen,
            lado - 2 * margen,
        )

        # 1. Anillo base (fondo gris suave)
        pen_fondo = QPen(QColor("#E2E8F0"), grosor)
        pen_fondo.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_fondo)
        painter.drawEllipse(rect)

        # 2. Arco de progreso restante (desde las 12 en punto, sentido horario)
        progreso = (
            self._restante_ms / self._duracion_total_ms
            if self._duracion_total_ms > 0
            else 0.0
        )
        seg = self.segundos_restantes

        if seg <= 5:
            color_arco = QColor("#CC0000")   # Rojo últimos 5s
        elif seg <= 15:
            color_arco = QColor("#D97706")   # Ámbar últimos 15s
        else:
            color_arco = QColor("#008080")   # Institucional Teal

        pen_progreso = QPen(color_arco, grosor)
        pen_progreso.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_progreso)

        angulo_inicio = 90 * 16  # 12 en punto
        angulo_barrido = int(-360 * 16 * progreso)
        painter.drawArc(rect, angulo_inicio, angulo_barrido)

        # 3. Número de segundos escalado proporcionalmente al diámetro
        tam_num = max(14, int(round(lado * 0.22)))
        tam_lbl = max(8, int(round(lado * 0.085)))

        painter.setPen(color_arco)
        painter.setFont(QFont("Segoe UI", tam_num, QFont.Weight.Bold))
        rect_num = QRectF(0, lado * 0.19, lado, lado * 0.44)
        painter.drawText(rect_num, Qt.AlignmentFlag.AlignCenter, f"{seg}")

        # 4. Etiqueta secundaria "seg"
        painter.setPen(QColor("#64748B"))
        painter.setFont(QFont("Segoe UI", tam_lbl, QFont.Weight.Bold))
        rect_lbl = QRectF(0, lado * 0.61, lado, lado * 0.22)
        painter.drawText(rect_lbl, Qt.AlignmentFlag.AlignCenter, "seg")

        painter.end()


# ==============================================================================
# DEFINICIÓN DE VENTANAS SECUENCIALES COMPARTIDAS (V0 A V4)
# ==============================================================================
class Ventana0_Inicio(QWidget):
    """Ventana inicial con el botón '+ Nuevo Arribo'."""
    nuevo_arribo_signal = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btn_nuevo_arribo = QPushButton("+\nNuevo Arribo")
        btn_nuevo_arribo.setFixedSize(450, 450)
        btn_nuevo_arribo.setStyleSheet("""
            QPushButton {
                background-color: white;
                color: #008080;
                border-radius: 125px;
                border: 10px solid #008080;
                font-family: "Arial Black";
                font-size: 40px;
                font-weight: bold;
                padding: 10px;
            }
            QPushButton:hover {
                background-color: #f0f0f0;
            }
        """)

        layout.addWidget(btn_nuevo_arribo, alignment=Qt.AlignmentFlag.AlignCenter)
        btn_nuevo_arribo.clicked.connect(self.nuevo_arribo_signal.emit)


class Ventana1_IngresoRemision(QWidget):
    """Ventana para escanear QR o ingresar el número de remisión (10 dígitos)."""
    buscar_remision_signal = pyqtSignal(str)
    cancelar_arribo_signal = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_imagen_qr = QLabel(self)
        directorio_actual = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ruta_imagen = os.path.join(directorio_actual, "images", "logo_escaner.png")
        pixmap_qr = QPixmap(ruta_imagen)
        if not pixmap_qr.isNull():
            pixmap_escalado = pixmap_qr.scaled(
                200, 200,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.lbl_imagen_qr.setPixmap(pixmap_escalado)
        self.lbl_imagen_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_imagen_qr.setStyleSheet("margin-bottom: 10px;")

        lbl_titulo = QLabel("▣ Escanee QR o ingrese número de remisión")
        lbl_titulo.setFont(QFont("Arial", 20, QFont.Weight.Bold))
        lbl_titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_titulo.setStyleSheet("color: #008080; margin-bottom: 20px;")

        self.txt_remision = QLineEdit()
        self.txt_remision.setPlaceholderText("Ej. 7530000000")
        self.txt_remision.setFont(QFont("Arial", 24))
        self.txt_remision.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.txt_remision.setFixedHeight(60)
        self.txt_remision.setMinimumWidth(450)
        self.txt_remision.setStyleSheet("border: 3px solid #008080; padding: 10px;")

        btn_buscar = QPushButton("🔍 BUSCAR")
        btn_buscar.setFixedHeight(70)
        btn_buscar.setMinimumWidth(450)

        btn_cancelar_arribo = QPushButton("❌ CANCELAR")
        btn_cancelar_arribo.setFixedHeight(60)
        btn_cancelar_arribo.setMinimumWidth(450)
        btn_cancelar_arribo.setFont(QFont("Arial", 16, QFont.Weight.Bold))
        btn_cancelar_arribo.setStyleSheet("""
            QPushButton {
                background-color: #CC0000;
                color: white;
                margin-top: 10px;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #990000;
            }
            QPushButton:pressed {
                background-color: #660000;
            }
        """)

        layout.addWidget(self.lbl_imagen_qr, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(lbl_titulo, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.txt_remision, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(btn_buscar, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(btn_cancelar_arribo, alignment=Qt.AlignmentFlag.AlignCenter)

        btn_buscar.clicked.connect(self._on_buscar_clicked)
        btn_cancelar_arribo.clicked.connect(self.cancelar_arribo_signal.emit)
        self.txt_remision.returnPressed.connect(self._on_buscar_clicked)
        self.txt_remision.textChanged.connect(self._on_text_changed)

    def _on_text_changed(self, text: str):
        texto_limpio = text.strip()
        if len(texto_limpio) == 10 and texto_limpio.isdigit():
            self.txt_remision.setDisabled(True)
            QTimer.singleShot(100, self._on_buscar_clicked)

    def _on_buscar_clicked(self):
        remision = self.txt_remision.text().strip()
        self.buscar_remision_signal.emit(remision)

    def limpiar(self):
        self.txt_remision.clear()
        self.txt_remision.setDisabled(False)
        self.txt_remision.setFocus()


class Ventana2_datos_operador(QWidget):
    """Ventana para que el operador valide su nombre y placas ('Sí soy / No soy')."""
    confirmar_operador_signal = pyqtSignal()
    cancelar_arribo_signal = pyqtSignal()

    def __init__(self, session_data: SessionData, parent=None):
        super().__init__(parent)
        self.session_data = session_data
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_pregunta = QLabel("¿LOS DATOS SON CORRECTOS?")
        lbl_pregunta.setFont(QFont("Arial", 26, QFont.Weight.Bold))
        lbl_pregunta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_pregunta.setStyleSheet("color: #333333; margin-bottom: 30px;")

        self.lbl_operador = self._crear_lbl_grande("NOMBRE DEL OPERADOR:", "---")
        self.lbl_placa = self._crear_lbl_grande("PLACAS DEL VEHÍCULO:", "---")

        layout.addWidget(lbl_pregunta)
        layout.addWidget(self.lbl_operador)
        layout.addWidget(self.lbl_placa)

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(50)

        self.btn_no = QPushButton("✖  NO")
        self.btn_no.setFixedSize(300, 80)
        self.btn_no.setFont(QFont("Arial", 18, QFont.Weight.Bold))
        self.btn_no.setStyleSheet("""
            QPushButton {
                background-color: #FFC000;
                color: black;
                border-radius: 10px;
                border: 2px solid #D4A017;
            }
            QPushButton:hover {
                background-color: #E6AC00;
            }
        """)

        self.btn_si = QPushButton("✔  SÍ, Si Soy")
        self.btn_si.setFixedSize(300, 80)
        self.btn_si.setFont(QFont("Arial", 18, QFont.Weight.Bold))
        self.btn_si.setStyleSheet("""
            QPushButton {
                background-color: #28A745;
                color: white;
                border-radius: 10px;
                border: 2px solid #1E7E34;
            }
            QPushButton:hover {
                background-color: #218838;
            }
        """)

        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_no)
        btn_layout.addWidget(self.btn_si)
        btn_layout.addStretch()

        layout.addLayout(btn_layout)

        self.btn_si.clicked.connect(self.confirmar_operador_signal.emit)
        self.btn_no.clicked.connect(self.cancelar_arribo_signal.emit)

    def _crear_lbl_grande(self, titulo: str, valor: str) -> QWidget:
        widget = QWidget()
        v_layout = QVBoxLayout(widget)
        l1 = QLabel(titulo)
        l1.setFont(QFont("Arial", 12))
        l1.setStyleSheet("color: gray;")
        l2 = QLabel(valor)
        l2.setFont(QFont("Arial", 26, QFont.Weight.Bold))
        l2.setStyleSheet("color: #333333; margin-bottom: 20px;")
        l2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v_layout.addWidget(l1, alignment=Qt.AlignmentFlag.AlignCenter)
        v_layout.addWidget(l2, alignment=Qt.AlignmentFlag.AlignCenter)
        return widget

    def actualizar_datos(self, session_real: SessionData):
        self.lbl_operador.findChildren(QLabel)[1].setText(session_real.operador or "---")
        self.lbl_placa.findChildren(QLabel)[1].setText(session_real.placa or "---")


class Ventana2_1_DatosOperadorFacecam(QWidget):
    """
    Ventana de simulación de Facecam (duración 3 segundos).
    Prepara al operador visualmente para la futura validación biométrica.
    """
    tiempo_terminado_signal = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(40, 40, 40, 40)

        lbl_titulo = QLabel("VALIDACIÓN POR CÁMARA")
        lbl_titulo.setFont(QFont("Arial", 26, QFont.Weight.Bold))
        lbl_titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_titulo.setStyleSheet("color: #333333; margin-bottom: 20px;")
        layout.addWidget(lbl_titulo)

        self.frame_camara = QFrame()
        self.frame_camara.setStyleSheet("""
            QFrame {
                background-color: #1A1A1A;
                border-radius: 15px;
            }
        """)
        layout.addWidget(self.frame_camara, stretch=3)

        layout_interno_cam = QVBoxLayout(self.frame_camara)
        layout_interno_cam.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_icono = QLabel("📷 ❌")
        lbl_icono.setFont(QFont("Arial", 48))
        lbl_icono.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout_interno_cam.addWidget(lbl_icono)

        lbl_estado_cam = QLabel("NO SE HA DETECTADO CÁMARA ACTIVA")
        lbl_estado_cam.setFont(QFont("Arial", 22, QFont.Weight.Bold))
        lbl_estado_cam.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_estado_cam.setStyleSheet("color: #D9534F; margin-top: 10px;")
        layout_interno_cam.addWidget(lbl_estado_cam)

        lbl_subtexto = QLabel("Por favor, espere un momento...")
        lbl_subtexto.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        lbl_subtexto.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_subtexto.setStyleSheet("color: #888888; margin-top: 5px;")
        layout_interno_cam.addWidget(lbl_subtexto)

        self.lbl_contador = QLabel("Iniciando validación alternativa en 3 segundos...")
        self.lbl_contador.setFont(QFont("Arial", 16, QFont.Weight.Bold))
        self.lbl_contador.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_contador.setStyleSheet("color: #008080; margin-top: 25px;")
        layout.addWidget(self.lbl_contador, stretch=1)

        self.tiempo_restante = 3
        self.timer_segundos = QTimer(self)
        self.timer_segundos.setInterval(1000)
        self.timer_segundos.timeout.connect(self._actualizar_contador)

    def iniciar_simulacion(self):
        self.tiempo_restante = 3
        self.lbl_contador.setText(f"Iniciando validación tradicional en {self.tiempo_restante} segundos...")
        self.timer_segundos.start()

    def detener_simulacion(self):
        if self.timer_segundos.isActive():
            self.timer_segundos.stop()

    def _actualizar_contador(self):
        self.tiempo_restante -= 1
        if self.tiempo_restante > 0:
            self.lbl_contador.setText(f"Iniciando validación tradicional en {self.tiempo_restante} segundos...")
        else:
            self.timer_segundos.stop()
            self.tiempo_terminado_signal.emit()


class Ventana3_Verificacion(QWidget):
    """Ventana de verificación de datos, tabla de materiales y botones de acción."""
    finalizar_arribo_signal = pyqtSignal()
    agregar_nueva_remision_signal = pyqtSignal()
    cancelar_arribo_signal = pyqtSignal()

    def __init__(self, session_data: SessionData, parent=None):
        super().__init__(parent)
        self.session_data = session_data
        layout = QVBoxLayout(self)

        # 1. Datos del Camión (Fila Superior)
        self.lbl_cliente = self._crear_lbl_data("CLIENTE:", "---")
        self.lbl_operador = self._crear_lbl_data("OPERADOR:", "---")
        self.lbl_placa = self._crear_lbl_data("PLACAS:", "---")
        self.lbl_peso_total = self._crear_lbl_data("PESO TOTAL:", "0.00 TON")

        data_layout = QHBoxLayout()
        data_layout.addWidget(self.lbl_cliente)
        data_layout.addWidget(self.lbl_operador)
        data_layout.addWidget(self.lbl_placa)
        data_layout.addWidget(self.lbl_peso_total)
        layout.addLayout(data_layout)

        # 2. Selección Clase Expedición
        layout_expedicion = QHBoxLayout()
        lbl_tipo = QLabel("CLASE EXPEDICIÓN:")
        lbl_tipo.setFont(QFont("Arial", 12, QFont.Weight.Bold))
        lbl_tipo.setStyleSheet("color: #008080;")

        self.cmb_clase_expedicion = QComboBox()
        self.cmb_clase_expedicion.addItems([
            "F1 - TOLVA SENCILLA", "F2 - PLANA SENCILLA", "F3 - TORTON",
            "F4 - PLANA FULL", "F5 - TOLVITA", "F7 - TOLVA FULL"
        ])
        self.cmb_clase_expedicion.setMinimumWidth(250)
        self.cmb_clase_expedicion.setFont(QFont("Arial", 12))

        layout_expedicion.addWidget(lbl_tipo)
        layout_expedicion.addWidget(self.cmb_clase_expedicion)
        layout_expedicion.addStretch()
        layout.addLayout(layout_expedicion)

        # 3. Tabla de Remisiones / Materiales
        self.tabla_materiales = QTableWidget()
        columnas = ["Remisión", "Material", "Ton"]
        self.tabla_materiales.setColumnCount(len(columnas))
        self.tabla_materiales.setHorizontalHeaderLabels(columnas)
        self.tabla_materiales.setFont(QFont("Arial", 18))

        self.tabla_materiales.horizontalHeader().setStyleSheet(
            "QHeaderView::section { background-color: #008080; color: white; font-weight: bold; "
            "font-size: 18px; border: 1px solid white; text-align: center; }"
        )
        self.tabla_materiales.setStyleSheet("QTableWidget::item { padding-left: 15px; padding-right: 15px; }")

        header = self.tabla_materiales.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        layout.addWidget(self.tabla_materiales)

        # 4. Botones de Acción
        btn_layout = QHBoxLayout()

        self.btn_finalizar_arribo = QPushButton("FINALIZAR ARRIBO")
        self.btn_finalizar_arribo.setFont(QFont("Arial", 18, QFont.Weight.Bold))

        self.btn_add_remision = QPushButton("AGREGAR OTRA REMISIÓN")
        self.btn_add_remision.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        self.btn_add_remision.setStyleSheet("""
            QPushButton {
                background-color: #FFC000;
                color: #333333;
                padding: 10px;
                border: none;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #E6AC00;
            }
            QPushButton:pressed {
                background-color: #CC9900;
            }
        """)

        self.btn_cancelar_arribo = QPushButton("CANCELAR")
        self.btn_cancelar_arribo.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        self.btn_cancelar_arribo.setStyleSheet("""
            QPushButton {
                background-color: #CC0000;
                color: white;
                padding: 10px;
                border: none;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #990000;
            }
            QPushButton:pressed {
                background-color: #660000;
            }
        """)

        btn_layout.addWidget(self.btn_finalizar_arribo)
        btn_layout.addWidget(self.btn_add_remision)
        btn_layout.addWidget(self.btn_cancelar_arribo)

        layout.addLayout(btn_layout)

        self.btn_add_remision.clicked.connect(self.agregar_nueva_remision_signal.emit)
        self.btn_finalizar_arribo.clicked.connect(self._on_finalizar_arribo_clicked)
        self.btn_cancelar_arribo.clicked.connect(self.cancelar_arribo_signal.emit)

    def _crear_lbl_data(self, titulo: str, valor: str) -> QWidget:
        widget = QWidget()
        v_layout = QVBoxLayout(widget)
        v_layout.setContentsMargins(0, 0, 0, 0)

        lbl_titulo = QLabel(titulo)
        lbl_titulo.setFont(QFont("Arial", 10, QFont.Weight.Bold))
        lbl_titulo.setStyleSheet("color: #008080;")

        lbl_valor = QLabel(valor)
        lbl_valor.setFont(QFont("Arial", 16))
        lbl_valor.setStyleSheet("color: #333333; border-bottom: 2px solid gray; padding-bottom: 5px;")

        v_layout.addWidget(lbl_titulo)
        v_layout.addWidget(lbl_valor)
        return widget

    def _on_finalizar_arribo_clicked(self):
        self.session_data.clase_expedicion = self.cmb_clase_expedicion.currentText()
        self.finalizar_arribo_signal.emit()

    def actualizar_datos(self, session_real: SessionData):
        self.lbl_cliente.findChildren(QLabel)[1].setText(session_real.destinatario_nombre or "---")
        self.lbl_operador.findChildren(QLabel)[1].setText(session_real.operador or "---")
        self.lbl_placa.findChildren(QLabel)[1].setText(session_real.placa or "---")

        peso_acumulado = session_real.obtener_peso_total()
        self.lbl_peso_total.findChildren(QLabel)[1].setText(f"{peso_acumulado:,.2f} TON")

        clase_epx_cf = str(session_real.tipo_unidad_cloudfort or "").upper()[:2]
        if clase_epx_cf:
            for i in range(self.cmb_clase_expedicion.count()):
                if self.cmb_clase_expedicion.itemText(i).startswith(clase_epx_cf):
                    self.cmb_clase_expedicion.setCurrentIndex(i)
                    break

        self.tabla_materiales.setRowCount(0)
        for remision_data in session_real.remisiones_agregadas:
            remision_id = str(remision_data.get("remision", "N/A"))
            for material in remision_data.get("materiales", []):
                row_pos = self.tabla_materiales.rowCount()
                self.tabla_materiales.insertRow(row_pos)

                item_remision = QTableWidgetItem(remision_id)
                item_material = QTableWidgetItem(str(material.get("material_denominacion", "")))
                item_peso = QTableWidgetItem(f"{float(material.get('peso_ton', 0) or 0):,.2f}")

                item_remision.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item_material.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item_peso.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                self.tabla_materiales.setItem(row_pos, 0, item_remision)
                self.tabla_materiales.setItem(row_pos, 1, item_material)
                self.tabla_materiales.setItem(row_pos, 2, item_peso)


class Ventana4_Final(QWidget):
    """
    Pantalla final de procesamiento y confirmación de arribo.
    - En estado de éxito muestra el Ticket de Turno, Folio de Báscula, Transporte,
      el botón 'Aceptar' y el indicador circular de cuenta regresiva (60 segundos)
      en la parte inferior que regresa automáticamente al inicio al llegar a 0.
    """
    regresar_inicio_signal = pyqtSignal()

    def __init__(self, duracion_autoreset_seg: int = 60, parent=None):
        super().__init__(parent)
        self.duracion_autoreset_seg = duracion_autoreset_seg

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(10)
        layout.setContentsMargins(32, 16, 32, 16)

        layout.addStretch(1)

        # 1. Mensaje principal / Título de estado (se escala automáticamente si falta espacio)
        self.lbl_estado = QLabel("ESPERE, ESTAMOS PROCESANDO SU ARRIBO...")
        self.lbl_estado.setFont(QFont("Segoe UI", 20, QFont.Weight.Bold))
        self.lbl_estado.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_estado.setStyleSheet("color: orange;")
        self.lbl_estado.setWordWrap(True)
        self.lbl_estado.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.lbl_estado)

        # 2. Tarjeta destacada de Ticket de Turno (prioridad visual: nunca se recorta)
        self.card_ticket = QFrame()
        self.card_ticket.setStyleSheet("""
            QFrame {
                background-color: #E6F4F4;
                border: 3px solid #008080;
                border-radius: 16px;
            }
        """)
        self.card_ticket.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        card_layout = QVBoxLayout(self.card_ticket)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.setContentsMargins(40, 12, 40, 14)
        card_layout.setSpacing(2)

        self.lbl_ticket_titulo = QLabel("TICKET DE TURNO")
        self.lbl_ticket_titulo.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        self.lbl_ticket_titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_ticket_titulo.setStyleSheet("color: #006666; border: none; background: transparent;")

        self.lbl_ticket_valor = QLabel("---")
        self.lbl_ticket_valor.setFont(QFont("Arial Black", 40, QFont.Weight.Bold))
        self.lbl_ticket_valor.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_ticket_valor.setMinimumHeight(62)
        self.lbl_ticket_valor.setStyleSheet("color: #004D4D; border: none; background: transparent;")

        card_layout.addWidget(self.lbl_ticket_titulo)
        card_layout.addWidget(self.lbl_ticket_valor)
        self.card_ticket.hide()
        layout.addWidget(self.card_ticket, alignment=Qt.AlignmentFlag.AlignCenter)

        # 3. Flow Process visual (✅ / ❌ Remisión, Folio de Báscula y Transporte)
        self.lbl_folios = QLabel("")
        self.lbl_folios.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        self.lbl_folios.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_folios.setStyleSheet(
            "color: #2D3748; background-color: #F1F5F9; border: 1px solid #CBD5E1; "
            "border-radius: 10px; padding: 10px 24px;"
        )
        self.lbl_folios.setWordWrap(True)
        self.lbl_folios.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        self.lbl_folios.hide()
        layout.addWidget(self.lbl_folios, alignment=Qt.AlignmentFlag.AlignCenter)

        # 4. Botón Aceptar
        self.btn_aceptar = QPushButton("✔ ACEPTAR")
        self.btn_aceptar.setMinimumWidth(260)
        self.btn_aceptar.setFixedHeight(54)
        self.btn_aceptar.setFont(QFont("Segoe UI", 17, QFont.Weight.Bold))
        self._aplicar_estilo_boton(es_exito=True)
        self.btn_aceptar.hide()
        layout.addWidget(self.btn_aceptar, alignment=Qt.AlignmentFlag.AlignCenter)

        layout.addStretch(1)

        # 5. Zona Inferior: Indicador circular de cuenta regresiva (60s, adaptable al alto)
        self.contenedor_countdown = QWidget()
        cd_layout = QVBoxLayout(self.contenedor_countdown)
        cd_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cd_layout.setSpacing(4)
        cd_layout.setContentsMargins(0, 4, 0, 0)

        self.countdown_ring = CircularCountdownWidget(
            duracion_segundos=self.duracion_autoreset_seg,
            diametro=96,
            parent=self.contenedor_countdown,
        )
        self.lbl_countdown_leyenda = QLabel("Regresando al inicio automáticamente...")
        self.lbl_countdown_leyenda.setFont(QFont("Segoe UI", 10))
        self.lbl_countdown_leyenda.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_countdown_leyenda.setStyleSheet("color: #64748B;")

        cd_layout.addWidget(self.countdown_ring, alignment=Qt.AlignmentFlag.AlignCenter)
        cd_layout.addWidget(self.lbl_countdown_leyenda, alignment=Qt.AlignmentFlag.AlignCenter)
        self.contenedor_countdown.hide()
        layout.addWidget(self.contenedor_countdown, alignment=Qt.AlignmentFlag.AlignCenter)

        # Alias de compatibilidad
        self.btn_regresar = self.btn_aceptar

        # Conexiones
        self.btn_aceptar.clicked.connect(self._on_regresar_inicio)
        self.countdown_ring.tiempo_agotado_signal.connect(self._on_regresar_inicio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._ajustar_tamano_responsivo()

    def _ajustar_tamano_responsivo(self):
        """
        Escala el título de estado y el contador circular según la altura disponible
        para garantizar que la tarjeta del TICKET DE TURNO permanezca siempre 100% visible.
        """
        alto = self.height() if self.height() > 0 else 650

        if alto < 540:
            tam_estado = 13
            tam_ticket = 34
            diametro_ring = 66
            alto_boton = 44
            tam_folios = 11
        elif alto < 650:
            tam_estado = 16
            tam_ticket = 38
            diametro_ring = 80
            alto_boton = 48
            tam_folios = 12
        elif alto < 760:
            tam_estado = 19
            tam_ticket = 42
            diametro_ring = 92
            alto_boton = 52
            tam_folios = 13
        else:
            tam_estado = 22
            tam_ticket = 44
            diametro_ring = 108
            alto_boton = 56
            tam_folios = 14

        self.lbl_estado.setFont(QFont("Segoe UI", tam_estado, QFont.Weight.Bold))
        self.lbl_ticket_valor.setFont(QFont("Arial Black", tam_ticket, QFont.Weight.Bold))
        self.lbl_folios.setFont(QFont("Segoe UI", tam_folios, QFont.Weight.Bold))
        self.btn_aceptar.setFixedHeight(alto_boton)
        self.countdown_ring.set_diametro(diametro_ring)

    @staticmethod
    def _construir_texto_flow_process(
        remisiones: list = None,
        folio_bascula: str = "",
        transporte: str = "",
        es_exito: bool = True,
        es_contingencia: bool = False,
        paso_fallo: str = "",
    ) -> str:
        """Construye el checklist visual tipo flow process (✅ / ❌ / ⏳) para éxito y fallos."""
        lista_remisiones_limpias = []
        for rem_item in remisiones or []:
            num_rem = (
                str(rem_item.get("remision", "")).strip()
                if isinstance(rem_item, dict)
                else str(rem_item or "").strip()
            )
            if num_rem and num_rem not in lista_remisiones_limpias:
                lista_remisiones_limpias.append(num_rem)

        etiqueta_remisiones = "Remisiones" if len(lista_remisiones_limpias) > 1 else "Remisión"
        texto_remisiones = ", ".join(lista_remisiones_limpias) if lista_remisiones_limpias else "---"

        folio_limpio = str(folio_bascula or "").strip()
        transporte_limpio = str(transporte or "").strip()

        icono_remision = "✅" if lista_remisiones_limpias else "❌"

        if es_exito and not es_contingencia:
            icono_folio = "✅" if folio_limpio else "❌"
            icono_transporte = "✅" if transporte_limpio else "❌"
        elif es_contingencia:
            icono_folio = "⏳" if folio_limpio.upper() == "PENDIENTE" else ("✅" if folio_limpio else "⏳")
            icono_transporte = "⏳" if transporte_limpio.upper() == "PENDIENTE" else ("✅" if transporte_limpio else "⏳")
        else:
            icono_folio = "✅" if (folio_limpio and folio_limpio.upper() != "PENDIENTE") else "❌"
            icono_transporte = "✅" if (transporte_limpio and transporte_limpio.upper() != "PENDIENTE") else "❌"

        return (
            f"{icono_remision} {etiqueta_remisiones}:  {texto_remisiones}\n"
            f"{icono_folio} Folio de Báscula:  {folio_limpio or '---'}\n"
            f"{icono_transporte} Transporte:  {transporte_limpio or '---'}"
        )

    def _aplicar_estilo_boton(self, es_exito: bool = True):
        if es_exito:
            self.btn_aceptar.setStyleSheet("""
                QPushButton {
                    background-color: #28A745;
                    color: white;
                    padding: 12px 32px;
                    margin-top: 10px;
                    border: none;
                    border-radius: 10px;
                    font-size: 20px;
                    font-weight: bold;
                }
                QPushButton:hover {
                    background-color: #218838;
                }
                QPushButton:pressed {
                    background-color: #1E7E34;
                }
            """)
        else:
            self.btn_aceptar.setStyleSheet("""
                QPushButton {
                    background-color: #CC0000;
                    color: white;
                    padding: 12px 32px;
                    margin-top: 10px;
                    border: none;
                    border-radius: 10px;
                    font-size: 20px;
                    font-weight: bold;
                }
                QPushButton:hover {
                    background-color: #990000;
                }
                QPushButton:pressed {
                    background-color: #660000;
                }
            """)

    def _on_regresar_inicio(self):
        self.detener_countdown()
        self.regresar_inicio_signal.emit()

    def detener_countdown(self):
        self.countdown_ring.detener()

    def set_estado_procesando(self, mensaje: str, color: str = "blue"):
        self.detener_countdown()
        self.lbl_estado.setText(mensaje)
        self.lbl_estado.setStyleSheet(f"color: {color};")
        self.card_ticket.hide()
        self.lbl_folios.hide()
        self.btn_aceptar.hide()
        self.contenedor_countdown.hide()

    def mostrar_exito(
        self,
        ticket: str,
        folio_bascula: str,
        transporte: str,
        remisiones: list = None,
        mensaje: str = "¡ARRIBO REGISTRADO EXITOSAMENTE!",
        es_contingencia: bool = False,
        segundos_autoreset: int = None,
    ):
        """Muestra la confirmación de éxito con Ticket, flow process visual, botón Aceptar y anillo de 60s."""
        color_titulo = "#B7791F" if es_contingencia else "#1E7E34"
        prefijo = "⚠️ " if es_contingencia else "✅ "
        self.lbl_estado.setText(f"{prefijo}{mensaje}")
        self.lbl_estado.setStyleSheet(f"color: {color_titulo};")

        self.lbl_ticket_valor.setText(str(ticket or "---"))
        self.card_ticket.show()

        self.lbl_folios.setStyleSheet(
            "color: #2D3748; background-color: #F1F5F9; border: 1px solid #CBD5E1; "
            "border-radius: 10px; padding: 10px 24px;"
        )
        self.lbl_folios.setText(
            self._construir_texto_flow_process(
                remisiones=remisiones,
                folio_bascula=folio_bascula,
                transporte=transporte,
                es_exito=True,
                es_contingencia=es_contingencia,
            )
        )
        self.lbl_folios.show()

        self._aplicar_estilo_boton(es_exito=True)
        self.btn_aceptar.setText("✔ ACEPTAR")
        self.btn_aceptar.show()

        seg = self.duracion_autoreset_seg if segundos_autoreset is None else int(segundos_autoreset)
        self.contenedor_countdown.show()
        self._ajustar_tamano_responsivo()
        self.countdown_ring.iniciar(seg)

    def mostrar_error(
        self,
        titulo: str,
        mensaje: str,
        segundos_autoreset: int = None,
        remisiones: list = None,
        folio_bascula: str = "",
        transporte: str = "",
        paso_fallo: str = "",
    ):
        """Muestra pantalla de error o cancelación con flow process visual, botón Aceptar y cuenta regresiva."""
        self.lbl_estado.setText(f"{titulo}:\n{mensaje}")
        self.lbl_estado.setStyleSheet("color: #CC0000;")
        self.card_ticket.hide()

        tiene_avance_proceso = bool(remisiones or folio_bascula or transporte or paso_fallo)
        if tiene_avance_proceso:
            self.lbl_folios.setStyleSheet(
                "color: #2D3748; background-color: #FFF5F5; border: 1px solid #FEB2B2; "
                "border-radius: 10px; padding: 10px 24px;"
            )
            self.lbl_folios.setText(
                self._construir_texto_flow_process(
                    remisiones=remisiones,
                    folio_bascula=folio_bascula,
                    transporte=transporte,
                    es_exito=False,
                    es_contingencia=False,
                    paso_fallo=paso_fallo,
                )
            )
            self.lbl_folios.show()
        else:
            self.lbl_folios.hide()

        self._aplicar_estilo_boton(es_exito=False)
        self.btn_aceptar.setText("✔ ACEPTAR")
        self.btn_aceptar.show()

        seg = self.duracion_autoreset_seg if segundos_autoreset is None else int(segundos_autoreset)
        self.contenedor_countdown.show()
        self._ajustar_tamano_responsivo()
        self.countdown_ring.iniciar(seg)

    def set_estado(self, mensaje: str, color: str, msg_ult_paso: str = "", mostrar_boton: bool = False):
        """Método de compatibilidad para actualizaciones directas de estado."""
        self.lbl_estado.setText(mensaje)
        self.lbl_estado.setStyleSheet(f"color: {color};")
        self.card_ticket.hide()
        self.lbl_folios.hide()
        if mostrar_boton:
            self._aplicar_estilo_boton(es_exito=(color == "green"))
            self.btn_aceptar.show()
        else:
            self.btn_aceptar.hide()
            self.contenedor_countdown.hide()
            self.detener_countdown()


# Alias de compatibilidad
navegar_a_v_final = Ventana4_Final


# ==============================================================================
# VENTANA PRINCIPAL BASE COMPARTIDA (KIOSCO Y VENTANILLA)
# ==============================================================================
class GuiArriboFront(QMainWindow):
    """
    Ventana principal compartida (PyQt5) para Auto-Arribo.
    No contiene lógica de negocio ni llamadas directas a SAP o CloudFort:
    delega todas las operaciones en `ArribosManager` y consume exclusivamente
    respuestas estándar BAPIRET2 (`type`, `success`, `message`, `data`).
    """
    arribo_completado_signal = pyqtSignal()

    def __init__(
        self,
        arribos_manager: ArribosManager = None,
        session_config: SessionData = None,
        modo: str = MODO_VENTANILLA,
        modo_bascula: bool = False,
        duracion_autoreset_seg: int = 60,
        titulo_prefijo: str = None,
    ):
        super().__init__()

        self.modo = str(modo or MODO_VENTANILLA).strip().lower()
        self.modo_bascula = bool(modo_bascula)
        self.duracion_autoreset_seg = int(duracion_autoreset_seg)
        self.titulo_prefijo = (
            titulo_prefijo
            or ("KIOSCO AUTO-ARRIBO" if self.modo == MODO_KIOSCO else "VENTANILLA ARRIBO")
        )

        self.session_data = session_config if session_config is not None else SessionData()
        self.arribos_manager = arribos_manager or ArribosManager(modo=self.modo)

        if session_config is not None:
            self.arribos_manager.configurar_ruta(self.session_data)

        self.setWindowTitle(f"{self.titulo_prefijo} - Inicio")
        self.setGeometry(100, 100, 1200, 700)
        self.setStyleSheet("""
            QMainWindow {
                background-color: #FFFFFF;
            }
            QLabel {
                font-family: 'Segoe UI', Helvetica, Arial, sans-serif;
                color: #2D3748;
            }
            QPushButton {
                background-color: #008080;
                color: white;
                border: none;
                border-radius: 8px;
                padding: 12px 24px;
                font-family: 'Segoe UI', Helvetica, Arial, sans-serif;
                font-weight: bold;
                font-size: 24px;
            }
            QPushButton:hover {
                background-color: #006666;
            }
            QPushButton:pressed {
                background-color: #004d4d;
            }
            QLineEdit, QComboBox {
                border: 2px solid #E2E8F0;
                border-radius: 6px;
                padding: 8px;
                background-color: #F7FAFC;
                font-family: 'Segoe UI', Helvetica, Arial, sans-serif;
                font-size: 20px;
                color: #2D3748;
            }
            QLineEdit:focus, QComboBox:focus {
                border: 2px solid #008080;
            }
        """)

        configurar_icono_app(self)

        self.stacked_widget = QStackedWidget()
        self.setCentralWidget(self.stacked_widget)
        self._setup_views()

        for boton in self.findChildren(QPushButton):
            boton.setCursor(Qt.CursorShape.PointingHandCursor)

        # Monitor de red y servicios de fondo (extensibles en subclases)
        self.hay_internet = True
        if not self.modo_bascula:
            self._iniciar_servicios_fondo()

        if self.modo_bascula:
            self.navegar_a_v1()

    def _setup_views(self):
        """Inicializa las vistas secuenciales (V0 a V4 + Facecam) y conecta señales."""
        self.v0 = Ventana0_Inicio()
        self.v1 = Ventana1_IngresoRemision()
        self.v2 = Ventana2_datos_operador(self.session_data)
        self.v3 = Ventana3_Verificacion(self.session_data)
        self.v4 = Ventana4_Final(duracion_autoreset_seg=self.duracion_autoreset_seg)
        self.v2_1_facecam = Ventana2_1_DatosOperadorFacecam()

        self.stacked_widget.addWidget(self.v0)           # index 0
        self.stacked_widget.addWidget(self.v1)           # index 1
        self.stacked_widget.addWidget(self.v2)           # index 2
        self.stacked_widget.addWidget(self.v3)           # index 3
        self.stacked_widget.addWidget(self.v4)           # index 4
        self.stacked_widget.addWidget(self.v2_1_facecam) # index 5

        self.v0.nuevo_arribo_signal.connect(self.navegar_a_v1)
        self.v1.buscar_remision_signal.connect(self.obtener_datos_remision)
        self.v1.cancelar_arribo_signal.connect(
            lambda: self.finalizar_con_error(
                paso_actual="Btn Cancelar V1",
                mensaje_error="Cancelado por usuario al ingresar remisión.",
                titulo_pantalla="ARRIBO CANCELADO",
                es_advertencia=True,
            )
        )

        self.v2_1_facecam.tiempo_terminado_signal.connect(self.navegar_v2_validar_op)

        self.v2.confirmar_operador_signal.connect(self.validar_placa_CloudFort)
        self.v2.cancelar_arribo_signal.connect(
            lambda: self.finalizar_con_error(
                paso_actual="Btn Cancelar V2",
                mensaje_error="Operador rechazó datos (No soy yo).",
                titulo_pantalla="ARRIBO CANCELADO",
                es_advertencia=True,
            )
        )

        self.v3.agregar_nueva_remision_signal.connect(self.navegar_a_v1_add_mode)
        self.v3.finalizar_arribo_signal.connect(self.navegar_a_v_final)
        self.v3.cancelar_arribo_signal.connect(
            lambda: self.finalizar_con_error(
                paso_actual="Btn Cancelar V3",
                mensaje_error="Cancelado por el usuario durante verificación de materiales.",
                titulo_pantalla="ARRIBO CANCELADO",
                es_advertencia=True,
            )
        )

        self.v4.regresar_inicio_signal.connect(self.navegar_a_v0)
        self.stacked_widget.setCurrentIndex(0)

    # ==========================================================================
    # SERVICIOS DE FONDO (HOOKS EXTENSIBLES POR MODO KIOSCO / VENTANILLA)
    # ==========================================================================
    def _iniciar_servicios_fondo(self):
        """Inicia Keep-Alive de Windows y monitor periódico de conectividad."""
        evitar_bloqueo_windows()

        self.timer_internet = QTimer(self)
        self.timer_internet.timeout.connect(self._ping_internet)
        intervalo_ping_minutos = 5
        print(f"🌐 [RED] Monitor de conectividad iniciado. Intervalo: {intervalo_ping_minutos} min")
        self.timer_internet.start(intervalo_ping_minutos * 60 * 1000)

    def _detener_servicios_fondo(self):
        """Detiene servicios auxiliares al cerrar la ventana."""
        restaurar_energia_windows()

    def _al_recuperar_internet(self):
        """Hook invocado cuando la red regresa tras una caída (sobrescribible en subclases)."""
        pass

    # ==========================================================================
    # MÉTODOS DE NAVEGACIÓN DE PANTALLAS
    # ==========================================================================
    def navegar_a_v0(self):
        """Regresa a la pantalla inicial y limpia por completo la sesión."""
        self.v4.detener_countdown()
        self.v2_1_facecam.detener_simulacion()
        self.session_data.reset_session()
        self.v1.limpiar()
        if self.modo_bascula:
            self.close()
            return
        self.stacked_widget.setCurrentIndex(0)
        self.setWindowTitle(f"{self.titulo_prefijo} - Inicio")

    def navegar_a_v1(self):
        """Inicia un nuevo arribo a través de ArribosManager y muestra V1."""
        self.v4.detener_countdown()
        self._ping_internet()
        self.arribos_manager.iniciar_nuevo_arribo(self.session_data)
        self.v1.limpiar()
        self.stacked_widget.setCurrentIndex(1)
        self.setWindowTitle(f"{self.titulo_prefijo} - Paso 1: Ingresar Remisión")

    def navegar_a_v1_add_mode(self):
        """Muestra V1 sin reiniciar la sesión para acumular otra remisión."""
        self.v1.limpiar()
        rem_count = len(self.session_data.remisiones_agregadas) + 1
        self.stacked_widget.setCurrentIndex(1)
        self.setWindowTitle(f"{self.titulo_prefijo} - Ingresar Remisión {rem_count}")

    def navegar_v2_1_validar_op_facecam(self):
        self.stacked_widget.setCurrentWidget(self.v2_1_facecam)
        self.v2_1_facecam.iniciar_simulacion()

    def navegar_v2_validar_op(self):
        self.v2.actualizar_datos(self.session_data)
        self.stacked_widget.setCurrentIndex(2)
        self.setWindowTitle(
            f"{self.titulo_prefijo} - Paso 2: Validar Operador: "
            f"{self.session_data.operador} - {self.session_data.placa}"
        )

    def navegar_a_v3(self):
        self.session_data.ultimo_paso = "V3_Verificacion_Materiales"
        self.v3.actualizar_datos(self.session_data)
        self.stacked_widget.setCurrentIndex(3)
        self.setWindowTitle(f"{self.titulo_prefijo} - Paso 3: Verificar Carga")

    def navegar_a_v_final(self):
        """Muestra V4 en estado de procesamiento y dispara el cierre secuencial."""
        self.v4.set_estado_procesando("ESPERE, ESTAMOS PROCESANDO SU ARRIBO...", "orange")
        self.stacked_widget.setCurrentIndex(4)
        self.setWindowTitle(f"{self.titulo_prefijo} - Paso 4: Procesando Arribo...")
        QTimer.singleShot(400, self._procesar_arribo_real)

    # ==========================================================================
    # DELEGACIÓN A manager_arribos.py (CONTRATO BAPIRET2)
    # ==========================================================================
    def obtener_datos_remision(self, remision: str):
        """Delega la consulta y validación de la remisión en ArribosManager."""
        self.v1.txt_remision.setDisabled(True)
        self.mostrar_mensaje_estado(f"Buscando remisión {remision}...", True)
        QApplication.processEvents()

        respuesta = self.arribos_manager.procesar_escaneo_remision(
            remision=remision,
            session_data=self.session_data,
            on_status=lambda msg: (
                self.mostrar_mensaje_estado(msg, True),
                QApplication.processEvents(),
            ),
            modo_bascula=self.modo_bascula,
            hay_internet=self.hay_internet,
        )

        self.v1.txt_remision.setDisabled(False)

        if respuesta.get("success"):
            siguiente = respuesta.get("data", {}).get("siguiente_vista", "V2_FACECAM")
            if siguiente == "V3":
                self.navegar_a_v3()
            else:
                self.navegar_v2_1_validar_op_facecam()
            return

        data = respuesta.get("data", {})
        accion = data.get("accion", "ERROR_TERMINAL")
        mensaje = respuesta.get("message", "No se pudo procesar la remisión.")

        if accion == "FORMATO_INVALIDO":
            QMessageBox.warning(self, "Error Formato", mensaje)
            self.v1.txt_remision.setFocus()
            return

        if accion == "DUPLICADO":
            self.v1.limpiar()
            QMessageBox.warning(self, "Remisión Duplicada", mensaje)
            self.navegar_a_v3()
            return

        self.finalizar_con_error(
            paso_actual=data.get("paso_actual", "[SISTEMA] Extracción"),
            mensaje_error=mensaje,
            titulo_pantalla=data.get("titulo_pantalla", "REMISIÓN NO ENCONTRADA"),
        )

    def validar_placa_CloudFort(self):
        """Delega la validación de seguridad (WS productivo CloudFort en línea) en ArribosManager."""
        self.mostrar_mensaje_estado(f"Validando seguridad de placas {self.session_data.placa}...", True)
        QApplication.processEvents()

        respuesta = self.arribos_manager.validar_seguridad_operador(
            session_data=self.session_data,
            hay_internet=self.hay_internet,
            modo_bascula=self.modo_bascula,
        )

        if respuesta.get("success"):
            self.navegar_a_v3()
            return

        data = respuesta.get("data", {})
        self.finalizar_con_error(
            paso_actual=data.get("paso_actual", "V2_Validacion_CloudFort"),
            mensaje_error=respuesta.get("message", "Acceso denegado por seguridad."),
            titulo_pantalla=data.get("titulo_pantalla", "ACCESO DENEGADO"),
        )

    def _procesar_arribo_real(self):
        """
        Ejecuta el cierre estricto en ArribosManager (Folio de Báscula -> Transporte -> Excel Arribos)
        y actualiza la pantalla final con el resultado BAPIRET2.
        """
        QApplication.processEvents()

        def _on_status(msg: str, color: str = "blue"):
            self.v4.set_estado_procesando(msg, color)
            QApplication.processEvents()

        respuesta = self.arribos_manager.finalizar_arribo(
            session_data=self.session_data,
            clase_expedicion_seleccionada=self.session_data.clase_expedicion,
            on_status=_on_status,
            hay_internet=self.hay_internet,
        )

        data = respuesta.get("data", {})
        segundos_cierre = 3 if (self.modo_bascula and respuesta.get("success")) else self.duracion_autoreset_seg

        if respuesta.get("success"):
            remisiones_registradas = data.get("remisiones_numeros") or [
                rem.get("remision", "") for rem in self.session_data.remisiones_agregadas
            ]
            self.arribo_completado_signal.emit()
            self.v4.mostrar_exito(
                ticket=data.get("ticket", self.session_data.ticket_id),
                folio_bascula=data.get("folio_bascula", ""),
                transporte=data.get("transporte", ""),
                remisiones=remisiones_registradas,
                mensaje=respuesta.get("message", "¡ARRIBO REGISTRADO EXITOSAMENTE!"),
                es_contingencia=bool(data.get("contingencia", False)),
                segundos_autoreset=segundos_cierre,
            )
            self.setWindowTitle(f"{self.titulo_prefijo} - Arribo Confirmado ({data.get('ticket', '')})")
        else:
            remisiones_fallo = data.get("remisiones_numeros") or [
                rem.get("remision", "") for rem in self.session_data.remisiones_agregadas
            ]
            self.v4.mostrar_error(
                titulo="ERROR EN PROCESO DE ARRIBO",
                mensaje=respuesta.get("message", "Ocurrió un error al finalizar el arribo."),
                segundos_autoreset=self.duracion_autoreset_seg,
                remisiones=remisiones_fallo,
                folio_bascula=data.get("folio_bascula", self.session_data.folio_bascula),
                transporte=data.get("transporte", self.session_data.transporte_sap),
                paso_fallo=data.get("paso_fallo", ""),
            )
            self.setWindowTitle(f"{self.titulo_prefijo} - Error")

    def finalizar_con_error(
        self,
        paso_actual: str,
        mensaje_error: str,
        titulo_pantalla: str,
        es_advertencia: bool = False,
    ):
        """Delega el registro del error/cancelación en ArribosManager y muestra pantalla roja V4."""
        self.v2_1_facecam.detener_simulacion()
        remisiones_previas = [
            rem.get("remision", "") for rem in self.session_data.remisiones_agregadas
        ]
        folio_previo = self.session_data.folio_bascula
        transporte_previo = self.session_data.transporte_sap

        respuesta = self.arribos_manager.registrar_cancelacion_o_error(
            session_data=self.session_data,
            paso_actual=paso_actual,
            mensaje_error=mensaje_error,
            titulo_pantalla=titulo_pantalla,
            es_advertencia=es_advertencia,
        )
        self.v4.mostrar_error(
            titulo=respuesta.get("data", {}).get("titulo_pantalla", titulo_pantalla),
            mensaje=respuesta.get("message", mensaje_error),
            segundos_autoreset=self.duracion_autoreset_seg,
            remisiones=remisiones_previas,
            folio_bascula=folio_previo,
            transporte=transporte_previo,
        )
        self.stacked_widget.setCurrentIndex(4)

    # ==========================================================================
    # BARRA DE ESTADO, CONECTIVIDAD Y CIERRE
    # ==========================================================================
    def mostrar_mensaje_estado(self, msg: str, es_correcto: bool = True, var_color: str = ""):
        if var_color:
            estilo = f"""
                QStatusBar {{
                    color: {var_color};
                    font-weight: bold;
                }}
            """
        elif es_correcto:
            estilo = """
                QStatusBar {
                    background-color: rgb(198, 239, 206);
                    color: rgb(0, 97, 0);
                    font-weight: bold;
                }
            """
        else:
            estilo = """
                QStatusBar {
                    background-color: rgb(255, 199, 206);
                    color: rgb(156, 0, 6);
                    font-weight: bold;
                }
            """
        self.statusBar().setStyleSheet(estilo)
        self.statusBar().showMessage(msg, 10000)

    def _ping_internet(self):
        """Verifica conectividad de red y actualiza la barra de estado."""
        estado_actual = False
        try:
            socket.setdefaulttimeout(2)
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect(("8.8.8.8", 53))
            s.close()
            estado_actual = True
        except OSError:
            estado_actual = False

        if not estado_actual:
            if self.hay_internet:
                self.hay_internet = False
                print(f"[{time.strftime('%H:%M:%S')}] 🌐 [RED] Conexión perdida.")
            self.mostrar_mensaje_estado(
                f"⚠️ [{time.strftime('%H:%M:%S')}] SIN CONEXIÓN A INTERNET.",
                es_correcto=False,
            )
        else:
            if not self.hay_internet:
                self.hay_internet = True
                self.mostrar_mensaje_estado(
                    f"✅ [{time.strftime('%H:%M:%S')}] Conexión a Internet RECUPERADA.",
                    es_correcto=True,
                )
                print(f"✅ [{time.strftime('%H:%M:%S')}] 🌐 [RED] Conexión recuperada.")
                self._al_recuperar_internet()
            else:
                self.mostrar_mensaje_estado(
                    f"✅ [{time.strftime('%H:%M:%S')}] Trabajando con internet",
                    es_correcto=True,
                )

    def closeEvent(self, event):
        self.v4.detener_countdown()
        self.v2_1_facecam.detener_simulacion()
        if not self.modo_bascula:
            self._detener_servicios_fondo()
        super().closeEvent(event)
