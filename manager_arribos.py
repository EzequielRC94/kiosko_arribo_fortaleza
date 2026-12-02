# manager_arribos.py
import os
import glob
import time
from datetime import datetime, timedelta
import pandas as pd

from session_data import SessionData


MODO_KIOSCO = "kiosco"
MODO_VENTANILLA = "ventanilla"

PLAN_A_WS = "A: Web Service"
PLAN_B_SAP = "B: Robot SAP"
PLAN_C_CONTINGENCIA = "C: Contingencia"

# Única fuente de verdad para las columnas del Excel operativo 'arribos.xlsx'
COLUMNAS_EXCEL_ARRIBOS = [
    "ticket",                  # ID Turno (CloudFort)
    "estatus_operacion",       # 01 EN ESPERA, 02 DOCUMENTADO, 03 LLAMADO, 04 CARGANDO
    "fecha_arribo",            # Momento del registro en DB
    "canal_arribo",            # kiosco / ventanilla

    "cliente_num",             # ID Cliente
    "destinatario_num",        # ID Destinatario
    "cliente_nombre",          # Nombre Cliente
    "destinatario_nombre",     # Nombre Destinatario

    "poblacion",               # Población
    "modalidad",               # RETIRADO // AUTOFLETE // ENTREGADO
    "clase_entrega",           # ZAM1, ZCCD, etc.
    "remision",                # Número de entrega
    "pos",                     # Posición (10, 20...)
    "c_exp",                   # Centro Expedición
    "gpo_material",            # GRANEL / ENVASADO
    "ton",                     # Peso en toneladas
    "material_cod",            # Código de Material
    "material_nombre",         # Nombre de Material

    "operador",                # Nombre de operador
    "placas",                  # Placas de la unidad
    "clase_expedicion",        # F1, F2, F3, F4, F5, F7
    "folio_bascula",           # Folio generado en báscula (Paso 1)
    "transporte",              # Número de transporte 48... (Paso 2)

    "origen_datos",            # "A: Web Service", "B: Robot SAP", "C: Contingencia"
    "folio_contingencia",      # Folio asignado en contingencia
    "estatus_contingencia",    # "N/A", "PENDIENTE", "CERRADO"

    "fch_cita_carga",          # Fecha cita de carga
    "fch_checklist",           # Timestamp ofertamiento/checklist
    "fch_inicio_arribo",       # Inicio Arribo
    "fch_fin_arribo",          # Fin Arribo

    "fch_bascula_entrada",     # Registro de báscula entrada
    "fch_inicio_carga",        # Inicio de carga
    "fch_fin_carga",           # Fin de carga
    "fch_bascula_salida",      # Despacho / Salida
    "gasto_transporte",        # Gasto de transporte
    "gasto_enviado",           # Indicador de envío a SAP
]


def crear_respuesta(
    success: bool,
    message: str = "",
    data: dict = None,
    msg_type: str = None,
) -> dict:
    """
    Construye el diccionario estándar uniforme estilo BAPIRET2 utilizado entre
    capa de datos, manager_arribos.py y la interfaz gráfica (PyQt5).

    Estructura:
    {
        "type": "S" | "W" | "E",
        "success": bool,
        "message": str,
        "data": dict
    }
    """
    tipo_mensaje = msg_type if msg_type in ("S", "W", "E") else ("S" if success else "E")
    return {
        "type": tipo_mensaje,
        "success": bool(success),
        "message": str(message or ""),
        "data": data if isinstance(data, dict) else {},
    }


def _valor_texto_limpio(valor) -> str:
    """Convierte valores de DataFrame/Excel a texto limpio evitando 'nan', 'None' o 'NaT'."""
    if valor is None or pd.isna(valor):
        return ""
    texto = str(valor).strip()
    return "" if texto.lower() in ("nan", "none", "null", "nat") else texto


class ArribosManager:
    """
    Orquestador central de lógica de negocio de Arribos y gestor del archivo operativo 'arribos.xlsx'.

    Planes de trabajo por canal (`modo`):
    - `modo="kiosco"` (NO utiliza SAP GUI):
        * Plan A: CloudFort Web Services JSON (`manager_cloudfort.py`)
        * Plan B: N/A (SAP GUI no aplica en Kiosco)
        * Plan C: Contingencia local leyendo `389_pendientes` vía `parquets.obtener_df_389`
                  y guardando el arribo en `arribos.xlsx` con estatus PENDIENTE.
    - `modo="ventanilla"` (Utiliza los 3 planes):
        * Plan A: CloudFort Web Services JSON (`manager_cloudfort.py`)
        * Plan B: SAP GUI (`manager_sap.py`) cuando algún Web Service pierde comunicación
        * Plan C: Contingencia local leyendo `389_pendientes` vía `parquets.obtener_df_389`
                  y guardando el arribo en `arribos.xlsx` cuando no hay SAP o no hay internet.

    Responsabilidades adicionales:
    - Control de la lista de remisiones agregadas en la sesión de arribo.
    - Validaciones de negocio de remisiones (formato, duplicados, disponibilidad, facturación,
      transporte, salida de mercancías, modalidad, centro de expedición, no mezcla GRANEL/ENVASADO).
    - Validación de seguridad por placas contra el WS productivo en línea de CloudFort (`getDataArriveStatus`).
    - Orquestación secuencial estricta de cierre:
        1) Crear Folio de Báscula -> validar `success=True` y `folio_bascula`.
        2) Crear Número de Transporte -> validar `success=True` y `transporte`.
        3) Registrar siempre la data final en `arribos.xlsx` (Kiosco o Ventanilla), logs y avisos.
    """

    def __init__(
        self,
        modo: str = MODO_VENTANILLA,
        cloudfort_manager=None,
        sap_manager=None,
        logger=None,
        email_manager=None,
    ):
        modo_normalizado = str(modo or MODO_VENTANILLA).strip().lower()
        if modo_normalizado not in (MODO_KIOSCO, MODO_VENTANILLA):
            raise ValueError(
                f"Modo inválido '{modo}'. Use '{MODO_KIOSCO}' o '{MODO_VENTANILLA}'."
            )

        self.modo = modo_normalizado
        self.cloudfort_manager = cloudfort_manager
        self.sap_manager = sap_manager
        self.logger = logger
        self.email_manager = email_manager

        self.nombre_archivo = "arribos.xlsx"
        self.ruta_base = ""
        self.ruta_completa = ""

    # =========================================================================
    # HELPERS DE INSTANCIACIÓN DIFERIDA Y RESPUESTA ESTÁNDAR
    # =========================================================================
    @staticmethod
    def crear_respuesta(
        success: bool,
        message: str = "",
        data: dict = None,
        msg_type: str = None,
    ) -> dict:
        return crear_respuesta(success=success, message=message, data=data, msg_type=msg_type)

    def _get_cloudfort_manager(self):
        if self.cloudfort_manager is None:
            from manager_cloudfort import CloudFortManager
            usar_mocks_default = self.modo == MODO_KIOSCO
            self.cloudfort_manager = CloudFortManager(usar_mocks=usar_mocks_default)
        return self.cloudfort_manager

    def _get_sap_manager(self):
        if self.sap_manager is None:
            from manager_sap import SAPManager
            self.sap_manager = SAPManager()
        return self.sap_manager

    def _get_logger(self):
        if self.logger is None:
            from manager_logs import LogManager
            self.logger = LogManager()
        return self.logger

    def _get_email_manager(self):
        if self.email_manager is None:
            from mailer import EmailManager
            self.email_manager = EmailManager()
        return self.email_manager

    @staticmethod
    def _resolver_ruta_base_drive(session_data: SessionData = None, ruta_base_drive: str = None) -> str:
        """Determina la ruta operativa de OneDrive para el año en curso."""
        if ruta_base_drive:
            return ruta_base_drive
        if session_data and getattr(session_data, "ruta_base_drive", ""):
            return session_data.ruta_base_drive
        perfil_usuario = os.environ.get("USERPROFILE", os.path.expanduser("~"))
        anio_actual = datetime.now().strftime("%Y")
        return os.path.join(
            perfil_usuario,
            "Elementia S. A",
            "kiosko logistica cem - Documentos",
            anio_actual,
        )

    @staticmethod
    def _extraer_numeros_remision(session_data: SessionData) -> list:
        """Devuelve la lista ordenada y sin duplicados de los números de remisión en la sesión."""
        lista_remisiones_numeros = []
        for remision_item in getattr(session_data, "remisiones_agregadas", []) or []:
            numero_remision = str(remision_item.get("remision", "")).strip()
            if numero_remision and numero_remision not in lista_remisiones_numeros:
                lista_remisiones_numeros.append(numero_remision)
        return lista_remisiones_numeros

    def obtener_lista_remisiones_sesion(self, session_data: SessionData) -> dict:
        """
        Retorna la lista completa de remisiones acumuladas en la sesión actual de arribo
        bajo el estándar BAPIRET2.
        """
        remisiones_detalle = list(getattr(session_data, "remisiones_agregadas", []) or [])
        lista_remisiones_numeros = self._extraer_numeros_remision(session_data)
        peso_total_ton = session_data.obtener_peso_total() if session_data else 0.0

        return crear_respuesta(
            success=True,
            message=f"La sesión contiene {len(lista_remisiones_numeros)} remisión(es) agregada(s).",
            data={
                "remisiones": remisiones_detalle,
                "remisiones_numeros": lista_remisiones_numeros,
                "total_remisiones": len(lista_remisiones_numeros),
                "peso_total": peso_total_ton,
            },
            msg_type="S",
        )

    # =========================================================================
    # CONFIGURACIÓN DE RUTA Y ESCRITURA DEL EXCEL OPERATIVO (arribos.xlsx)
    # =========================================================================
    def configurar_ruta(self, session_data: SessionData) -> dict:
        """
        Crea y configura la ruta de carpeta y archivo Excel 'arribos.xlsx' a partir
        de la planta y ruta base en SessionData. También configura LogManager.
        Retorna diccionario estándar BAPIRET2.
        """
        ruta_global = getattr(session_data, "ruta_base_drive", "") or ""
        nombre_planta = getattr(session_data, "planta_gui_nombre", "") or ""

        if not ruta_global or not nombre_planta:
            return crear_respuesta(
                success=False,
                message="Faltan datos de ruta base o planta en SessionData para configurar arribos.xlsx.",
                data={},
                msg_type="W",
            )

        self.ruta_base = os.path.join(ruta_global, "arribos", nombre_planta)
        self.ruta_completa = os.path.join(self.ruta_base, self.nombre_archivo)

        try:
            if not os.path.exists(self.ruta_base):
                os.makedirs(self.ruta_base, exist_ok=True)
                print(f"📁 Carpeta de arribos creada para {nombre_planta}: {self.ruta_base}")
        except Exception as e_dir:
            return crear_respuesta(
                success=False,
                message=f"Error creando carpeta de arribos ({self.ruta_base}): {e_dir}",
                data={"ruta_base": self.ruta_base},
                msg_type="E",
            )

        respuesta_init = self._inicializar_archivo()

        try:
            self._get_logger().configurar_ruta(ruta_global)
        except Exception as e_log:
            print(f"⚠️ Aviso configurando LogManager: {e_log}")

        if not respuesta_init.get("success"):
            return respuesta_init

        return crear_respuesta(
            success=True,
            message="Ruta y archivo Excel de arribos configurados correctamente.",
            data={
                "ruta_base": self.ruta_base,
                "ruta_completa": self.ruta_completa,
                "columnas": list(COLUMNAS_EXCEL_ARRIBOS),
            },
            msg_type="S",
        )

    def _inicializar_archivo(self) -> dict:
        """
        Crea el archivo 'arribos.xlsx' con la cabecera oficial `COLUMNAS_EXCEL_ARRIBOS`
        si todavía no existe en disco. Retorna diccionario estándar BAPIRET2.
        """
        if not self.ruta_completa:
            return crear_respuesta(
                success=False,
                message="No hay ruta configurada para inicializar arribos.xlsx.",
                data={},
                msg_type="E",
            )

        if os.path.exists(self.ruta_completa):
            return crear_respuesta(
                success=True,
                message=f"El archivo de arribos ya existe: {self.ruta_completa}",
                data={"ruta_completa": self.ruta_completa, "creado": False},
                msg_type="S",
            )

        try:
            df_cabecera = pd.DataFrame(columns=COLUMNAS_EXCEL_ARRIBOS)
            df_cabecera.to_excel(self.ruta_completa, index=False, engine="openpyxl")
            print(f"✅ Base de datos Arribos inicializada en: {self.ruta_completa}")
            return crear_respuesta(
                success=True,
                message=f"Archivo arribos.xlsx creado con cabecera oficial en: {self.ruta_completa}",
                data={
                    "ruta_completa": self.ruta_completa,
                    "creado": True,
                    "columnas": list(COLUMNAS_EXCEL_ARRIBOS),
                },
                msg_type="S",
            )
        except Exception as e:
            mensaje_error = f"Error inicializando arribos.xlsx: {e}"
            print(f"❌ {mensaje_error}")
            return crear_respuesta(
                success=False,
                message=mensaje_error,
                data={"ruta_completa": self.ruta_completa},
                msg_type="E",
            )

    def registrar_nuevo_arribo(self, session_data: SessionData) -> dict:
        """
        Al finalizar cualquier arribo de Ventanilla o Kiosco, registra UNA FILA POR MATERIAL
        en 'arribos.xlsx' manteniendo alineación exacta de columnas con la cabecera existente.
        Retorna diccionario estándar BAPIRET2.
        """
        if not self.ruta_completa:
            respuesta_ruta = self.configurar_ruta(session_data)
            if not respuesta_ruta.get("success"):
                return respuesta_ruta

        if not os.path.exists(self.ruta_completa):
            respuesta_init = self._inicializar_archivo()
            if not respuesta_init.get("success"):
                return respuesta_init

        filas_a_insertar = []
        folio_bascula_real = getattr(session_data, "folio_bascula", "")
        transporte_real = getattr(session_data, "transporte_sap", "")
        estatus_contingencia_real = getattr(session_data, "estatus_contingencia", "") or "N/A"
        inicio_arr_str = (
            session_data.inicio_arribo.strftime("%Y-%m-%d %H:%M:%S")
            if session_data.inicio_arribo
            else ""
        )
        fin_arr_str = (
            session_data.fin_arribo.strftime("%Y-%m-%d %H:%M:%S")
            if session_data.fin_arribo
            else ""
        )

        for remision_dict in session_data.remisiones_agregadas:
            numero_remision = str(remision_dict.get("remision", "")).strip()
            clase_entrega = str(remision_dict.get("clase_entrega", session_data.clase_entrega)).strip()
            lista_materiales = remision_dict.get("materiales", []) or []

            for material in lista_materiales:
                fila = {
                    "ticket":                  session_data.ticket_id,
                    "estatus_operacion":       "01 EN ESPERA",
                    "fecha_arribo":            inicio_arr_str,
                    "canal_arribo":            self.modo,

                    "cliente_num":             session_data.cliente_num,
                    "destinatario_num":        session_data.destinatario_num,
                    "cliente_nombre":          session_data.cliente_nombre,
                    "destinatario_nombre":     session_data.destinatario_nombre,

                    "poblacion":               session_data.poblacion,
                    "modalidad":               session_data.modalidad,
                    "clase_entrega":           clase_entrega,
                    "remision":                numero_remision,
                    "pos":                     material.get("posicion", ""),
                    "c_exp":                   material.get("cen_exp", ""),
                    "gpo_material":            material.get("gpo_material", "DESCONOCIDO"),
                    "ton":                     material.get("peso_ton", 0.0),
                    "material_cod":            material.get("material", ""),
                    "material_nombre":         material.get("material_denominacion", ""),

                    "operador":                session_data.operador,
                    "placas":                  session_data.placa,
                    "clase_expedicion":        session_data.clase_expedicion,
                    "folio_bascula":           folio_bascula_real,
                    "transporte":              transporte_real,

                    "origen_datos":            session_data.origen_datos,
                    "folio_contingencia":      session_data.folio_contingencia,
                    "estatus_contingencia":    estatus_contingencia_real,

                    "fch_cita_carga":          session_data.fch_cita_carga,
                    "fch_checklist":           session_data.fecha_checklist,
                    "fch_inicio_arribo":       inicio_arr_str,
                    "fch_fin_arribo":          fin_arr_str,

                    "fch_bascula_entrada":     "",
                    "fch_inicio_carga":        "",
                    "fch_fin_carga":           "",
                    "fch_bascula_salida":      "",
                    "gasto_transporte":        "",
                    "gasto_enviado":           "",
                }
                filas_a_insertar.append(fila)

        if not filas_a_insertar:
            return crear_respuesta(
                success=False,
                message="No existen posiciones/materiales para registrar en arribos.xlsx.",
                data={"posiciones_registradas": 0},
                msg_type="W",
            )

        try:
            df_nuevas_filas = pd.DataFrame(filas_a_insertar, columns=COLUMNAS_EXCEL_ARRIBOS)

            if os.path.exists(self.ruta_completa):
                df_existente = pd.read_excel(self.ruta_completa, engine="openpyxl")
                columnas_existentes = list(df_existente.columns)

                if set(COLUMNAS_EXCEL_ARRIBOS).issubset(set(columnas_existentes)):
                    # Esquema vigente: anexamos respetando el orden exacto de las columnas del Excel
                    df_alineado = df_nuevas_filas.reindex(columns=columnas_existentes, fill_value="")
                    fila_inicio = len(df_existente) + 1
                    with pd.ExcelWriter(
                        self.ruta_completa, mode="a", engine="openpyxl", if_sheet_exists="overlay"
                    ) as writer:
                        df_alineado.to_excel(writer, index=False, header=False, startrow=fila_inicio)
                else:
                    # Archivo previo con cabecera antigua: homologamos columnas sin desplazar datos
                    columnas_finales = list(columnas_existentes)
                    for col_nueva in COLUMNAS_EXCEL_ARRIBOS:
                        if col_nueva not in columnas_finales:
                            columnas_finales.append(col_nueva)
                    df_consolidado = pd.concat(
                        [df_existente, df_nuevas_filas], ignore_index=True
                    ).reindex(columns=columnas_finales, fill_value="")
                    df_consolidado.to_excel(self.ruta_completa, index=False, engine="openpyxl")
            else:
                df_nuevas_filas.to_excel(self.ruta_completa, index=False, engine="openpyxl")

            print(
                f"✅ [{self.modo.upper()}] Arribo registrado en arribos.xlsx "
                f"({len(filas_a_insertar)} posición(es))."
            )
            return crear_respuesta(
                success=True,
                message=f"Arribo registrado en arribos.xlsx ({len(filas_a_insertar)} posición(es)).",
                data={
                    "posiciones_registradas": len(filas_a_insertar),
                    "ruta_completa": self.ruta_completa,
                    "remisiones_numeros": self._extraer_numeros_remision(session_data),
                },
                msg_type="S",
            )

        except PermissionError:
            mensaje_err = "El archivo 'arribos.xlsx' está abierto por otro usuario/programa. No se pudo registrar."
            print(f"❌ ERROR: {mensaje_err}")
            return crear_respuesta(success=False, message=mensaje_err, data={}, msg_type="E")
        except Exception as e:
            mensaje_err = f"Error guardando en arribos.xlsx: {e}"
            print(f"❌ {mensaje_err}")
            return crear_respuesta(success=False, message=mensaje_err, data={}, msg_type="E")

    def agregar_a_zsdmx389_local(self, session_data: SessionData, tipo_archivo: str = "en_proceso") -> bool:
        """
        Agrega la(s) remisión(es) y posiciones recién arribadas al archivo CSV más reciente
        de ZSDMX389 (por defecto 'en_proceso') para que el tablero de Báscula lo refleje de inmediato.
        """
        ruta_base_drive = getattr(session_data, "ruta_base_drive", "")
        if not ruta_base_drive:
            print("⚠️ No se encontró ruta_base_drive en session_data para actualizar ZSDMX389 local.")
            return False

        ruta_carpeta = os.path.join(ruta_base_drive, "zsdmx389", tipo_archivo)
        os.makedirs(ruta_carpeta, exist_ok=True)

        archivos = glob.glob(os.path.join(ruta_carpeta, f"ZSDMX389_{tipo_archivo}_*.csv"))

        encabezado_default = [
            "", "Entrega", "Posición E", "Ce.", "GrM2", "Peso Entre", "Material P",
            "Descripción Material", "No. Viaje", "Número de", "Número de carta de p",
            "Nombre Destinatario", "Destinatar", "Nombre Cliente", "Cliente",
            "Población", "Ruta", "Pto Descar", "Ex", "Clase de e", "Fecha crea.1"
        ]

        if archivos:
            archivo_reciente = max(archivos, key=os.path.getmtime)
        else:
            fecha_str = datetime.now().strftime("%Y%m%d")
            archivo_reciente = os.path.join(ruta_carpeta, f"ZSDMX389_{tipo_archivo}_{fecha_str}.csv")
            with open(archivo_reciente, mode="w", encoding="latin1", errors="replace") as f_init:
                f_init.write("\n\n\n")
                f_init.write("\t".join(encabezado_default) + "\n")

        try:
            with open(archivo_reciente, mode="r", encoding="latin1", errors="replace") as f_read:
                lineas = f_read.readlines()

            if len(lineas) >= 4:
                columnas_archivo = [col.strip() for col in lineas[3].rstrip("\r\n").split("\t")]
            else:
                columnas_archivo = [col.strip() for col in encabezado_default]

            transporte_real = str(getattr(session_data, "transporte_sap", "")).strip()
            fch_crea_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
            nuevas_lineas = []

            for remision in session_data.remisiones_agregadas:
                num_remision = str(remision.get("remision", "")).strip()
                clase_ent = str(remision.get("clase_entrega", session_data.clase_entrega)).strip()
                materiales = remision.get("materiales", [])

                for mat in materiales:
                    gpo_mat = str(mat.get("gpo_material", "")).strip().upper()
                    grm2_val = "F06" if gpo_mat == "ENVASADO" else "F07"

                    mapa_valores = {
                        "Entrega": num_remision,
                        "Posición E": str(mat.get("posicion", "10")).strip(),
                        "Ce.": str(mat.get("cen_exp", "")).strip(),
                        "GrM2": grm2_val,
                        "Peso Entre": str(mat.get("peso_ton", 0.0)),
                        "Material P": str(mat.get("material", "")).strip(),
                        "Descripción Material": str(mat.get("material_denominacion", "")).strip(),
                        "No. Viaje": transporte_real,
                        "Número de": str(session_data.placa).strip(),
                        "Número de carta de p": str(session_data.operador).strip(),
                        "Nombre Destinatario": str(session_data.destinatario_nombre).strip(),
                        "Destinatar": str(session_data.destinatario_num).strip(),
                        "Nombre Cliente": str(session_data.cliente_nombre).strip(),
                        "Cliente": str(session_data.cliente_num).strip(),
                        "Población": str(session_data.poblacion).strip(),
                        "Ruta": str(session_data.ruta).strip(),
                        "Pto Descar": str(session_data.modalidad).strip(),
                        "Ex": str(session_data.clase_expedicion).strip(),
                        "Clase de e": clase_ent,
                        "Fecha crea.1": fch_crea_str,
                    }

                    fila_campos = [mapa_valores.get(col_nombre, "") for col_nombre in columnas_archivo]
                    nuevas_lineas.append("\t".join(fila_campos))

            if not nuevas_lineas:
                return False

            necesita_salto = bool(lineas and not lineas[-1].endswith(("\n", "\r")))
            with open(archivo_reciente, mode="a", encoding="latin1", errors="replace") as f_append:
                if necesita_salto:
                    f_append.write("\n")
                for linea in nuevas_lineas:
                    f_append.write(linea + "\n")

            print(f"✅ Inyectadas {len(nuevas_lineas)} posición(es) en {os.path.basename(archivo_reciente)}")
            try:
                from parquets import actualizar_parquet_zsdmx389
                actualizar_parquet_zsdmx389(ruta_base_drive=ruta_base_drive, tipo_archivo=tipo_archivo, forzar=True)
            except Exception as e_pq:
                print(f"⚠️ Aviso sincronizando 389_{tipo_archivo}.parquet tras inyección local: {e_pq}")
            return True

        except Exception as e:
            print(f"⚠️ Error al agregar arribo en CSV ZSDMX389 ({tipo_archivo}): {e}")
            return False

    # =========================================================================
    # PLAN C (CONTINGENCIA LOCAL): EXTRACCIÓN DE REMISIÓN DESDE parquets.obtener_df_389
    # =========================================================================
    def leer_zsdmx389_local(
        self,
        remision: str = None,
        ruta_base_drive: str = None,
        tipo_archivo: str = "pendientes",
        codigos_planta: list = None,
        rem: str = None,
    ) -> dict:
        """
        Plan C (Contingencia Local para Kiosco y Ventanilla):
        Obtiene el DataFrame 389 desde `parquets.obtener_df_389` (por defecto `389_pendientes`),
        filtra por el número de remisión recibido como parámetro y arma el JSON/diccionario
        homologado de la remisión.

        Retorna diccionario estándar BAPIRET2 con `data.remision`.
        """
        numero_remision = str(remision or rem or "").strip()
        if not numero_remision:
            return crear_respuesta(
                success=False,
                message="Debe proporcionar un número de remisión para consultar en contingencia local (389).",
                data={"remision": None, "origen": PLAN_C_CONTINGENCIA},
                msg_type="E",
            )

        try:
            from parquets import obtener_df_389

            df_389 = obtener_df_389(
                tipo_archivo=tipo_archivo,
                codigos_planta=codigos_planta,
                ruta_base_drive=ruta_base_drive,
            )
        except Exception as e_parquet:
            return crear_respuesta(
                success=False,
                message=f"Error obteniendo DataFrame 389_{tipo_archivo} desde parquets.py: {e_parquet}",
                data={"remision": None, "origen": PLAN_C_CONTINGENCIA},
                msg_type="E",
            )

        if df_389 is None or df_389.empty or "entrega" not in df_389.columns:
            return crear_respuesta(
                success=False,
                message=f"No hay información disponible en contingencia local (389_{tipo_archivo}).",
                data={"remision": None, "origen": PLAN_C_CONTINGENCIA},
                msg_type="E",
            )

        entregas_normalizadas = (
            df_389["entrega"]
            .fillna("")
            .astype(str)
            .str.replace(r"\.0$", "", regex=True)
            .str.strip()
        )
        df_remision = df_389[entregas_normalizadas == numero_remision]

        if df_remision.empty:
            return crear_respuesta(
                success=False,
                message=f"Remisión {numero_remision} no encontrada en la contingencia local (389_{tipo_archivo}).",
                data={"remision": None, "origen": PLAN_C_CONTINGENCIA},
                msg_type="E",
            )

        fila_cabecera = df_remision.iloc[0]
        lista_materiales = []

        for _, fila in df_remision.iterrows():
            try:
                peso_texto = _valor_texto_limpio(fila.get("ton", "0")).replace(",", "")
                peso_ton = float(peso_texto) if peso_texto else 0.0
            except ValueError:
                peso_ton = 0.0

            familia_material = _valor_texto_limpio(fila.get("material_familia", "")).upper()
            if familia_material not in ("ENVASADO", "GRANEL"):
                codigo_grupo = _valor_texto_limpio(fila.get("gpo_mat", "")).upper()
                familia_material = {"F06": "ENVASADO", "F07": "GRANEL"}.get(codigo_grupo, "DESCONOCIDO")

            descripcion_larga = _valor_texto_limpio(fila.get("mat_descripcion", ""))
            descripcion_corta = _valor_texto_limpio(fila.get("material_nom_corto", "")) or descripcion_larga
            codigo_material = _valor_texto_limpio(fila.get("material_cod", "")).replace(".0", "")
            posicion = _valor_texto_limpio(fila.get("entrega_pos", "")).replace(".0", "")
            centro_expedicion = _valor_texto_limpio(fila.get("c_exp", "")).upper()

            lista_materiales.append({
                "posicion": posicion,
                "material": codigo_material,
                "cen_exp": centro_expedicion,
                "almacen": "",
                "peso_ton": peso_ton,
                "material_denominacion": descripcion_larga or descripcion_corta,
                "material_desc_corto": descripcion_corta,
                "gpo_material": familia_material,
            })

        transporte_en_389 = _valor_texto_limpio(fila_cabecera.get("transporte", "")).replace(".0", "")
        fecha_sm_real = _valor_texto_limpio(fila_cabecera.get("fecha_salida_mercancia", ""))

        estatus_transporte = "C" if (transporte_en_389 and transporte_en_389 != "0") else "A"
        estatus_salida_merc = "C" if fecha_sm_real else "A"

        operador_remision = (
            _valor_texto_limpio(fila_cabecera.get("operador_remision", ""))
            or _valor_texto_limpio(fila_cabecera.get("texto_adic_2", ""))
        )
        placas_remision = (
            _valor_texto_limpio(fila_cabecera.get("placas_remision", ""))
            or _valor_texto_limpio(fila_cabecera.get("placas_transporte", ""))
        )
        fecha_cita = (
            _valor_texto_limpio(fila_cabecera.get("fecha_cita_entrega", ""))
            or _valor_texto_limpio(fila_cabecera.get("fch_carga_plan", ""))
        )
        ruta_transporte = (
            _valor_texto_limpio(fila_cabecera.get("ruta_id", ""))
            or _valor_texto_limpio(fila_cabecera.get("ruta_transporte", ""))
        )

        remision_json = {
            "remision": numero_remision,
            "cliente": _valor_texto_limpio(fila_cabecera.get("clte_solicitante", "")),
            "cliente_num": _valor_texto_limpio(fila_cabecera.get("clte_solic_num", "")).replace(".0", ""),
            "destinatario_nombre": _valor_texto_limpio(fila_cabecera.get("clte_destinatario", "")),
            "destinatario_num": _valor_texto_limpio(fila_cabecera.get("clte_dest_num", "")).replace(".0", ""),
            "fch_cita_carga": fecha_cita,
            "operador": operador_remision,
            "placa": placas_remision,
            "poblacion": _valor_texto_limpio(fila_cabecera.get("poblacion_destino", "")),
            "ruta": ruta_transporte,
            "modalidad": _valor_texto_limpio(fila_cabecera.get("modalidad", "")).upper(),
            "clase_expedicion": _valor_texto_limpio(fila_cabecera.get("clase_expedicion", "")),
            "clase_entrega": _valor_texto_limpio(fila_cabecera.get("clase_entrega", "")),
            "st_transporte": estatus_transporte,
            "st_salida_merc": estatus_salida_merc,
            "st_factura": "A",
            "materiales": lista_materiales,
        }

        return crear_respuesta(
            success=True,
            message=f"Remisión {numero_remision} localizada en contingencia local (389_{tipo_archivo}).",
            data={
                "remision": remision_json,
                "origen": PLAN_C_CONTINGENCIA,
                "error_sap": "",
            },
            msg_type="W",
        )

    # =========================================================================
    # CICLO DE SESIÓN DE ARRIBO
    # =========================================================================
    def iniciar_nuevo_arribo(self, session_data: SessionData) -> dict:
        """Reinicia la sesión de arribo y genera el siguiente ID de movimiento."""
        session_data.reset_session()
        session_data.ultimo_paso = "V1_Ingreso_Remision"
        try:
            nuevo_id = self._get_logger().generar_siguiente_id_movimiento()
        except Exception:
            nuevo_id = f"{datetime.now().strftime('%Y%m%d')}_001"
        session_data.id_movimiento = nuevo_id
        print(f"🚀 [{self.modo.upper()}] Inició Nuevo Arribo. ID Generado: {nuevo_id}")
        return crear_respuesta(
            success=True,
            message=f"Nuevo arribo iniciado ({nuevo_id}).",
            data={"id_movimiento": nuevo_id, "modo": self.modo},
            msg_type="S",
        )

    def registrar_cancelacion_o_error(
        self,
        session_data: SessionData,
        paso_actual: str,
        mensaje_error: str,
        titulo_pantalla: str = "ARRIBO CANCELADO",
        es_advertencia: bool = False,
    ) -> dict:
        """
        Centraliza el cierre con error o cancelación:
        1. Registra el paso en memoria.
        2. Marca fin_arribo.
        3. Persiste el log diario en Excel.
        4. Reinicia la sesión.
        Retorna diccionario estándar BAPIRET2.
        """
        session_data.registrar_paso(paso_actual, f"Error: {mensaje_error}")
        session_data.fin_arribo = datetime.now()

        try:
            self._get_logger().guardar_evento(session_data)
        except Exception as e_log:
            print(f"⚠️ Aviso guardando log de error/cancelación: {e_log}")

        session_data.reset_session()

        return crear_respuesta(
            success=False,
            message=mensaje_error,
            data={
                "titulo_pantalla": titulo_pantalla,
                "paso_actual": paso_actual,
            },
            msg_type="W" if es_advertencia else "E",
        )

    # =========================================================================
    # ENRUTAMIENTO POR CANAL Y PLANES DE TRABAJO (PLAN A -> PLAN B -> PLAN C)
    # =========================================================================
    def obtener_datos_remision(
        self,
        remision: str,
        session_data: SessionData = None,
        cloudfort_manager=None,
        sap_manager=None,
        ruta_base_drive: str = None,
        on_status=None,
        modo: str = None,
        hay_internet: bool = True,
        permitir_contingencia: bool = True,
    ) -> dict:
        """
        Extrae datos de una remisión aplicando los planes de trabajo del canal:
        - `modo="kiosco"`:
            Plan A (CloudFort WS) -> [Plan B: N/A sin SAP GUI] -> Plan C (389_pendientes local).
        - `modo="ventanilla"`:
            Plan A (CloudFort WS) -> Plan B (SAP GUI VL03N) -> Plan C (389_pendientes local).
        - Si `hay_internet=False`, ambos canales pasan directo al Plan C.

        Retorna diccionario estándar estilo BAPIRET2.
        """
        canal_activo = str(modo or self.modo).strip().lower()
        numero_remision = str(remision or "").strip()
        ruta_drive_efectiva = self._resolver_ruta_base_drive(session_data, ruta_base_drive)

        def _notificar_status(mensaje_estado: str):
            if callable(on_status):
                on_status(mensaje_estado)

        # -----------------------------------------------------------------
        # SIN INTERNET -> DIRECTO A PLAN C (AMBOS CANALES)
        # -----------------------------------------------------------------
        if not hay_internet:
            if session_data is not None:
                session_data.registrar_paso("[RED] Sin Internet", "Activando Plan C (389_pendientes)")
            if permitir_contingencia:
                _notificar_status("Plan C: Sin internet, consultando 389_pendientes local...")
                return self._ejecutar_plan_c_consulta(
                    numero_remision=numero_remision,
                    ruta_base_drive=ruta_drive_efectiva,
                    session_data=session_data,
                )
            return crear_respuesta(
                success=False,
                message="Sin conexión a internet y contingencia local deshabilitada.",
                data={"remision": None, "origen": "", "error_sap": "", "titulo_pantalla": "ERROR DE RED"},
                msg_type="E",
            )

        # -----------------------------------------------------------------
        # PLAN A: WEB SERVICE CLOUDFORT (ACTIVO EN KIOSCO Y EN VENTANILLA)
        # -----------------------------------------------------------------
        gestor_cloudfort = cloudfort_manager or self._get_cloudfort_manager()
        codigos_planta = getattr(session_data, "planta_gui_codigos", None) if session_data else None
        _notificar_status("Plan A: Consultando remisión vía Web Service CloudFort...")
        if session_data is not None:
            session_data.registrar_paso("[API CF] Plan A", f"Consultando remisión {numero_remision} en CloudFort")

        respuesta_cloudfort = gestor_cloudfort.obtener_datos_remision(
            numero_remision,
            planta_codigos=codigos_planta,
        )
        datos_remision_ws = (
            respuesta_cloudfort.get("data", {}).get("remision")
            if isinstance(respuesta_cloudfort, dict)
            else None
        )

        if isinstance(respuesta_cloudfort, dict) and respuesta_cloudfort.get("success") and isinstance(datos_remision_ws, dict):
            return crear_respuesta(
                success=True,
                message=respuesta_cloudfort.get("message") or f"Remisión {numero_remision} obtenida vía Web Service.",
                data={
                    "remision": datos_remision_ws,
                    "origen": PLAN_A_WS,
                    "error_sap": "",
                },
                msg_type="S",
            )

        mensaje_error_ws = (
            respuesta_cloudfort.get("message")
            if isinstance(respuesta_cloudfort, dict) and respuesta_cloudfort.get("message")
            else f"Falla consultando remisión {numero_remision} en Web Service CloudFort."
        )
        es_falla_conexion_ws = bool(
            respuesta_cloudfort.get("data", {}).get("es_error_conexion", True)
            if isinstance(respuesta_cloudfort, dict)
            else True
        )
        if session_data is not None:
            session_data.registrar_paso("[API CF] Falla Plan A", mensaje_error_ws)

        # -----------------------------------------------------------------
        # PLAN B: SAP GUI (SOLO EN MODO VENTANILLA; EN KIOSCO ES N/A)
        # -----------------------------------------------------------------
        if canal_activo == MODO_VENTANILLA:
            gestor_sap = sap_manager or self._get_sap_manager()
            _notificar_status("Plan B: Consultando remisión en SAP GUI (VL03N)...")
            if session_data is not None:
                session_data.registrar_paso("[SAP] Plan B", f"Buscando remisión {numero_remision} en SAP")

            respuesta_sap = gestor_sap.extraer_datos_remision(numero_remision)
            datos_remision_sap = (
                respuesta_sap.get("data", {}).get("remision")
                if isinstance(respuesta_sap, dict)
                else None
            )

            if isinstance(respuesta_sap, dict) and respuesta_sap.get("success") and isinstance(datos_remision_sap, dict):
                return crear_respuesta(
                    success=True,
                    message=respuesta_sap.get("message") or f"Remisión {numero_remision} obtenida vía SAP.",
                    data={
                        "remision": datos_remision_sap,
                        "origen": PLAN_B_SAP,
                        "error_sap": "",
                    },
                    msg_type="S",
                )

            es_error_negocio_sap = bool(
                respuesta_sap.get("data", {}).get("es_error_negocio", False)
                if isinstance(respuesta_sap, dict)
                else False
            )
            if es_error_negocio_sap:
                error_sap = respuesta_sap.get("message") or "Bloqueo reportado por SAP."
                return crear_respuesta(
                    success=False,
                    message=error_sap,
                    data={
                        "remision": None,
                        "origen": PLAN_B_SAP,
                        "error_sap": error_sap,
                        "titulo_pantalla": "MENSAJE DE SAP",
                    },
                    msg_type="E",
                )

            error_tecnico_sap = (
                respuesta_sap.get("message")
                if isinstance(respuesta_sap, dict)
                else "Error técnico en SAP."
            )
            if session_data is not None:
                session_data.registrar_paso("[SAP] Falla Técnica Plan B", error_tecnico_sap)

        # -----------------------------------------------------------------
        # PLAN C: CONTINGENCIA LOCAL (389_pendientes vía parquets.obtener_df_389)
        # - En Ventanilla: cuando falló Plan A y falló técnicamente Plan B.
        # - En Kiosco: cuando Plan A perdió comunicación (`es_falla_conexion_ws`).
        # -----------------------------------------------------------------
        debe_intentar_plan_c = permitir_contingencia and (
            canal_activo == MODO_VENTANILLA or es_falla_conexion_ws
        )

        if debe_intentar_plan_c:
            _notificar_status("Plan C: Buscando remisión en contingencia local (389_pendientes)...")
            respuesta_plan_c = self._ejecutar_plan_c_consulta(
                numero_remision=numero_remision,
                ruta_base_drive=ruta_drive_efectiva,
                session_data=session_data,
            )
            if respuesta_plan_c.get("success"):
                return respuesta_plan_c

        mensaje_final_error = (
            mensaje_error_ws
            if (canal_activo == MODO_KIOSCO and not es_falla_conexion_ws)
            else "No se pudo localizar la remisión en el sistema (WS, SAP ni Contingencia Local). Favor de pasar a ventanilla."
        )
        return crear_respuesta(
            success=False,
            message=mensaje_final_error,
            data={
                "remision": None,
                "origen": PLAN_A_WS if canal_activo == MODO_KIOSCO else "",
                "error_sap": "",
                "titulo_pantalla": "REMISIÓN NO ENCONTRADA",
            },
            msg_type="E",
        )

    def _ejecutar_plan_c_consulta(
        self,
        numero_remision: str,
        ruta_base_drive: str,
        session_data: SessionData = None,
    ) -> dict:
        """Ejecuta el Plan C leyendo el DataFrame 389_pendientes mediante `leer_zsdmx389_local`."""
        if session_data is not None:
            session_data.registrar_paso("[PLAN C] Inicio", f"Buscando {numero_remision} en 389_pendientes")

        respuesta_contingencia = self.leer_zsdmx389_local(
            remision=numero_remision,
            ruta_base_drive=ruta_base_drive,
            tipo_archivo="pendientes",
            codigos_planta=None,  # La pertenencia a planta se valida en validar_reglas_remision
        )

        if not respuesta_contingencia.get("success") and session_data is not None:
            session_data.registrar_paso(
                "[PLAN C] Falla",
                respuesta_contingencia.get("message", "No encontrada en 389_pendientes"),
            )

        return respuesta_contingencia

    # =========================================================================
    # VALIDACIONES DE NEGOCIO DE REMISIÓN Y SESIÓN
    # =========================================================================
    def validar_reglas_remision(self, datos_remision: dict, session_data: SessionData) -> dict:
        """
        Aplica todas las reglas de negocio sobre los datos de una remisión:
        - Existencia de materiales.
        - Modalidad permitida (bloquea ENTREGADO).
        - Centro de expedición perteneciente a la planta configurada.
        - Estatus de facturación, transporte y salida de mercancías (disponibilidad / no cargada).
        - Compatibilidad de grupo de material (no mezclar GRANEL y ENVASADO en el mismo arribo).
        """
        if not isinstance(datos_remision, dict):
            return crear_respuesta(
                success=False,
                message="Los datos de la remisión están vacíos o son inválidos.",
                data={"titulo_pantalla": "ESTATUS DE REMISIÓN"},
                msg_type="E",
            )

        estatus_factura = str(datos_remision.get("st_factura", "")).strip().upper()
        estatus_transporte = str(datos_remision.get("st_transporte", "")).strip().upper()
        estatus_salida = str(datos_remision.get("st_salida_merc", "")).strip().upper()
        modalidad = str(datos_remision.get("modalidad", "")).strip().upper()
        lista_materiales = datos_remision.get("materiales", []) or []
        centro_expedicion = str(lista_materiales[0].get("cen_exp", "")).strip().upper() if lista_materiales else ""

        estatus_bloqueantes = ("B", "C")
        motivo_rechazo = ""

        if not lista_materiales:
            motivo_rechazo = "Remisión sin materiales."
        elif modalidad == "ENTREGADO":
            motivo_rechazo = f"Modalidad no permitida: {modalidad} - Remisión NO aplica en KIOSKO."
        elif (
            centro_expedicion
            and getattr(session_data, "planta_gui_codigos", None)
            and centro_expedicion not in session_data.planta_gui_codigos
        ):
            motivo_rechazo = (
                f"Esta remisión es del centro ({centro_expedicion}) y no pertenece a "
                f"{session_data.planta_gui_nombre}."
            )
        elif estatus_factura in estatus_bloqueantes:
            motivo_rechazo = f"Remisión ya Facturada (Estatus {estatus_factura})."
        elif estatus_transporte in estatus_bloqueantes:
            motivo_rechazo = f"Remisión con número de transporte asignado (Estatus {estatus_transporte})."
        elif estatus_salida in estatus_bloqueantes:
            motivo_rechazo = f"Salida de Mercancías ya realizada / unidad ya cargada (Estatus {estatus_salida})."

        if motivo_rechazo:
            return crear_respuesta(
                success=False,
                message=motivo_rechazo,
                data={"titulo_pantalla": "ESTATUS DE REMISIÓN", "remision": datos_remision},
                msg_type="E",
            )

        # Regla de oro: validar que no se mezcle GRANEL y ENVASADO al acumular remisiones
        remisiones_simuladas = list(session_data.remisiones_agregadas) + [datos_remision]
        validacion_mezcla = self.calcular_clase_expedicion(remisiones_simuladas)
        if not validacion_mezcla.get("success"):
            return crear_respuesta(
                success=False,
                message=validacion_mezcla.get("message", "No se permite mezclar GRANEL con ENVASADO."),
                data={"titulo_pantalla": "ESTATUS DE REMISIÓN", "remision": datos_remision},
                msg_type="E",
            )

        return crear_respuesta(
            success=True,
            message="Remisión disponible y aprobada por reglas de negocio.",
            data={"remision": datos_remision},
            msg_type="S",
        )

    def procesar_escaneo_remision(
        self,
        remision: str,
        session_data: SessionData,
        on_status=None,
        modo_bascula: bool = False,
        hay_internet: bool = True,
    ) -> dict:
        """
        Orquesta el flujo completo al ingresar/escanear una remisión:
        1. Valida formato estricto de 10 dígitos.
        2. Valida anti-duplicados contra la lista de remisiones en `session_data`.
        3. Consulta datos aplicando los planes del canal (`Plan A -> Plan B (si Ventanilla) -> Plan C`).
        4. Ejecuta reglas de negocio.
        5. Acumula la remisión en `session_data` y retorna la lista actualizada de remisiones.
        """
        numero_remision = str(remision or "").strip()

        # 0A. Formato estricto
        if not (numero_remision.isdigit() and len(numero_remision) == 10):
            return crear_respuesta(
                success=False,
                message=(
                    "La remisión debe ser un número de exactamente 10 dígitos.\n"
                    f"Usted ingresó: {len(numero_remision)} dígitos."
                ),
                data={"accion": "FORMATO_INVALIDO", "remision": numero_remision},
                msg_type="W",
            )

        # 0B. Anti-duplicados en sesión actual
        remisiones_existentes = self._extraer_numeros_remision(session_data)
        if numero_remision in remisiones_existentes:
            session_data.registrar_paso(
                "[REMISION] Duplicado",
                f"Intentó ingresar remisión repetida en la misma sesión: {numero_remision}",
            )
            return crear_respuesta(
                success=False,
                message=(
                    f"La remisión {numero_remision} ya fue agregada a este arribo.\n\n"
                    "Por favor, escanee una remisión diferente o CONTINUE su registro."
                ),
                data={
                    "accion": "DUPLICADO",
                    "remision": numero_remision,
                    "remisiones_numeros": remisiones_existentes,
                },
                msg_type="W",
            )

        # 1. Extracción de datos según planes del canal
        session_data.registrar_paso("[USUARIO] Ingreso", f"Escaneó remisión: {numero_remision}")
        respuesta_extraccion = self.obtener_datos_remision(
            remision=numero_remision,
            session_data=session_data,
            on_status=on_status,
            hay_internet=hay_internet,
        )

        if not respuesta_extraccion.get("success"):
            titulo_pantalla = respuesta_extraccion.get("data", {}).get("titulo_pantalla", "REMISIÓN NO ENCONTRADA")
            paso_fallo = (
                "[SAP] Validación"
                if respuesta_extraccion.get("data", {}).get("error_sap")
                else "[SISTEMA] Extracción"
            )
            return crear_respuesta(
                success=False,
                message=respuesta_extraccion.get("message", "No se pudo localizar la remisión."),
                data={
                    "accion": "ERROR_TERMINAL",
                    "paso_actual": paso_fallo,
                    "titulo_pantalla": titulo_pantalla,
                    "remision": None,
                    "remisiones_numeros": remisiones_existentes,
                },
                msg_type="E",
            )

        datos_remision = respuesta_extraccion["data"]["remision"]
        origen_datos = respuesta_extraccion["data"].get("origen", "")

        session_data.registrar_paso("[SISTEMA] Extracción", f"Datos obtenidos vía {origen_datos}")
        session_data.origen_datos = origen_datos
        if origen_datos == PLAN_C_CONTINGENCIA:
            session_data.estatus_contingencia = "PENDIENTE"
            session_data.folio_contingencia = session_data.folio_contingencia or "EMB_1"

        # 2. Validación de reglas de negocio
        respuesta_reglas = self.validar_reglas_remision(datos_remision, session_data)
        if not respuesta_reglas.get("success"):
            return crear_respuesta(
                success=False,
                message=respuesta_reglas.get("message", "La remisión no cumple reglas de negocio."),
                data={
                    "accion": "ERROR_TERMINAL",
                    "paso_actual": "[SISTEMA] Reglas Negocio",
                    "titulo_pantalla": respuesta_reglas.get("data", {}).get("titulo_pantalla", "ESTATUS DE REMISIÓN"),
                    "remision": datos_remision,
                    "remisiones_numeros": remisiones_existentes,
                },
                msg_type="E",
            )

        # 3. Acumular remisión aprobada en la sesión
        session_data.registrar_paso("[SISTEMA] Reglas Negocio", "Remisión disponible OK")
        session_data.agregar_remision(datos_remision)
        lista_remisiones_actualizada = self._extraer_numeros_remision(session_data)

        if modo_bascula:
            if not session_data.ticket_id:
                ahora_dt = datetime.now()
                session_data.ticket_id = self.generar_ticket_turno(session_data, ahora_dt)
                session_data.fecha_checklist = ahora_dt.strftime("%Y-%m-%d %H:%M:%S")
            if not session_data.tipo_unidad_cloudfort:
                session_data.tipo_unidad_cloudfort = "F1"

        siguiente_vista = "V3" if modo_bascula else "V2_FACECAM"
        return crear_respuesta(
            success=True,
            message=f"Remisión {numero_remision} validada y agregada al arribo.",
            data={
                "remision": datos_remision,
                "remisiones": list(session_data.remisiones_agregadas),
                "remisiones_numeros": lista_remisiones_actualizada,
                "origen": origen_datos,
                "ticket": session_data.ticket_id,
                "total_remisiones": len(lista_remisiones_actualizada),
                "peso_total": session_data.obtener_peso_total(),
                "siguiente_vista": siguiente_vista,
            },
            msg_type="S",
        )

    # =========================================================================
    # VALIDACIÓN DE SEGURIDAD DEL OPERADOR (WS REAL EN LÍNEA — SIN MOCK)
    # =========================================================================
    @staticmethod
    def generar_ticket_turno(session_data: SessionData, fecha_base: datetime = None) -> str:
        """Ensambla el Ticket de Turno corto: <LetraPlanta><LetraDia>-<HHMM> (Ej. TL-1545)."""
        fecha_ref = fecha_base or datetime.now()
        dias_letra = {0: "L", 1: "M", 2: "X", 3: "J", 4: "V", 5: "S", 6: "D"}
        letra_planta = getattr(session_data, "planta_gui_letra", "X") or "X"
        letra_dia = dias_letra.get(fecha_ref.weekday(), "X")
        hora_minuto = fecha_ref.strftime("%H%M")
        return f"{letra_planta}{letra_dia}-{hora_minuto}"

    def validar_seguridad_operador(
        self,
        session_data: SessionData,
        hay_internet: bool = True,
        modo_bascula: bool = False,
        limite_minutos_checklist: int = 600,
    ) -> dict:
        """
        Valida las placas del operador contra el Web Service PRODUCTIVO en línea de CloudFort
        (`getDataArriveStatus`, sin mock), aplica las reglas de tiempo, ruleta y antidoping,
        y genera el Ticket de Turno.
        En ausencia de internet (Plan C: Contingencia), asume checklist manual OK.
        """
        placas_operador = str(session_data.placa or "").strip()
        session_data.ultimo_paso = "V2_Validacion_CloudFort"
        session_data.registrar_paso("[API CF] Validar Placa", f"Iniciando validación para {placas_operador}")

        if modo_bascula:
            ahora_dt = datetime.now()
            ticket_turno = session_data.ticket_id or self.generar_ticket_turno(session_data, ahora_dt)
            session_data.ticket_id = ticket_turno
            session_data.fecha_checklist = session_data.fecha_checklist or ahora_dt.strftime("%Y-%m-%d %H:%M:%S")
            session_data.tipo_unidad_cloudfort = session_data.tipo_unidad_cloudfort or "F1"
            return crear_respuesta(
                success=True,
                message="Validación omitida en modo báscula.",
                data={"ticket": ticket_turno, "clase_exp": session_data.tipo_unidad_cloudfort},
                msg_type="S",
            )

        datos_validacion_cf = {}

        if not hay_internet:
            print("⚙️ [CONTINGENCIA] Sin internet. Omitiendo validación CloudFort...")
            session_data.registrar_paso(
                "[API CF] Contingencia",
                "Validación WS omitida por falta de red. Check-list manual asumido OK.",
            )
            fecha_contingencia = datetime.now() - timedelta(minutes=5)
            datos_validacion_cf = {
                "fch_hr_ofertamiento": fecha_contingencia.strftime("%Y-%m-%d %H:%M:%S"),
                "checklist_ruleta": "VERDE",
                "dopping": "NEGATIVO",
                "clase_exp": "F1",
            }
        else:
            # Llamada directa al Web Service productivo en línea getDataArriveStatus (sin mock)
            respuesta_ws_placa = self._get_cloudfort_manager().validar_placa(placas_operador)
            if not respuesta_ws_placa.get("success"):
                mensaje_err = respuesta_ws_placa.get("message", "Error consultando CloudFort.")
                session_data.registrar_paso("[API CF] Error", mensaje_err)
                return crear_respuesta(
                    success=False,
                    message=f"Error de conexión con CloudFort:\n{mensaje_err}",
                    data={
                        "paso_actual": "V2_Validacion_CloudFort",
                        "titulo_pantalla": "ERROR DE RED",
                    },
                    msg_type="E",
                )
            datos_validacion_cf = respuesta_ws_placa.get("data", {})

        if not datos_validacion_cf or "fch_hr_ofertamiento" not in datos_validacion_cf:
            return crear_respuesta(
                success=False,
                message="La respuesta de CloudFort no contiene datos válidos para procesar el arribo.",
                data={
                    "paso_actual": "V2_Validacion_CloudFort",
                    "titulo_pantalla": "DATOS INVÁLIDOS",
                },
                msg_type="E",
            )

        # Procesamiento de fecha y generación de ticket
        try:
            fecha_checklist_dt = datetime.strptime(
                str(datos_validacion_cf.get("fch_hr_ofertamiento", "")).strip(),
                "%Y-%m-%d %H:%M:%S",
            )
        except ValueError:
            fecha_checklist_dt = datetime.now()

        ticket_turno = self.generar_ticket_turno(session_data, fecha_checklist_dt)
        session_data.ticket_id = ticket_turno
        session_data.fecha_checklist = str(datos_validacion_cf.get("fch_hr_ofertamiento", ""))
        session_data.tipo_unidad_cloudfort = str(datos_validacion_cf.get("clase_exp", "F1"))
        session_data.registrar_paso(
            "[API CF] Ticket Creado",
            f"Turno: {ticket_turno} (Ofertamiento: {fecha_checklist_dt.strftime('%H%M')})",
        )

        # Reglas de negocio (tiempo, ruleta y antidoping)
        minutos_transcurridos = (datetime.now() - fecha_checklist_dt).total_seconds() / 60
        tiempo_en_rango = minutos_transcurridos <= limite_minutos_checklist
        ruleta_es_verde = str(datos_validacion_cf.get("checklist_ruleta", "")).upper() == "VERDE"
        dopping_es_negativo = str(datos_validacion_cf.get("dopping", "")).upper() == "NEGATIVO"

        pasa_seguridad = False
        motivo_bloqueo = ""

        if not tiempo_en_rango:
            motivo_bloqueo = (
                f"Tiempo para arribo excedido \n fecha de check-list: \n "
                f"{fecha_checklist_dt} > 120 min"
            )
        elif ruleta_es_verde or dopping_es_negativo:
            pasa_seguridad = True
        else:
            estatus_dopping = str(datos_validacion_cf.get("dopping", "DESCONOCIDO")).upper()
            if estatus_dopping == "0":
                motivo_bloqueo = "RULETA ROJA Y DOPPING PENDIENTE."
            else:
                motivo_bloqueo = f"BLOQUEO SEGURIDAD: DOPPING {estatus_dopping}."

        if pasa_seguridad:
            print("✅ Validación DE SEGURIDAD Exitosa.")
            session_data.registrar_paso("[API CF] Resultado", "Validación Exitosa (Tiempo y Seguridad OK)")
            return crear_respuesta(
                success=True,
                message="Validación de seguridad exitosa.",
                data={
                    "ticket": ticket_turno,
                    "fecha_checklist": session_data.fecha_checklist,
                    "clase_exp": session_data.tipo_unidad_cloudfort,
                    "respuesta_cloudfort": datos_validacion_cf,
                },
                msg_type="S",
            )

        print(f"❌ Acceso denegado: {motivo_bloqueo}")
        return crear_respuesta(
            success=False,
            message=motivo_bloqueo,
            data={
                "paso_actual": "V2_Validacion_CloudFort",
                "titulo_pantalla": "ACCESO DENEGADO",
                "ticket": ticket_turno,
            },
            msg_type="E",
        )

    # =========================================================================
    # CÁLCULO DE CLASE DE EXPEDICIÓN (REGLAS OPERATIVAS CENTRALIZADAS)
    # =========================================================================
    def calcular_clase_expedicion(self, remisiones: list, tipo_unidad_cloudfort: str = "") -> dict:
        """
        Reglas operativas para calcular la clase de expedición (F1..F7):
        1. Bloquea mezcla GRANEL + ENVASADO en el mismo viaje.
        2. Suma peso total de todas las remisiones.
        3. Determina F1, F2, F3, F4, F5 o F7 según peso y grupo de material.
        """
        grupos_detectados = set()
        peso_total_ton = 0.0

        for remision_item in remisiones or []:
            for material in remision_item.get("materiales", []):
                grupo_mat = str(material.get("gpo_material", "DESCONOCIDO")).strip().upper()
                if grupo_mat in ("GRANEL", "ENVASADO"):
                    grupos_detectados.add(grupo_mat)
                try:
                    peso_total_ton += float(material.get("peso_ton", 0) or 0)
                except (ValueError, TypeError):
                    pass

        if "GRANEL" in grupos_detectados and "ENVASADO" in grupos_detectados:
            return crear_respuesta(
                success=False,
                message="BLOQUEO DE SEGURIDAD: No se puede mezclar carga GRANEL con ENVASADO en el mismo viaje.",
                data={"clase_expedicion": "", "peso_total": peso_total_ton},
                msg_type="E",
            )

        es_granel = "GRANEL" in grupos_detectados
        es_envasado = "ENVASADO" in grupos_detectados or (not es_granel)

        if peso_total_ton <= 20:
            clase_calculada = "F5" if es_granel else "F3"
        elif peso_total_ton >= 38:
            clase_calculada = "F7" if es_granel else "F4"
        else:
            clase_calculada = "F1" if es_granel else "F2"
            # Excepción operativa Tula (25-27 ton granel -> Full F7)
            if 25 <= peso_total_ton <= 27 and es_granel:
                clase_calculada = "F7"

        if tipo_unidad_cloudfort:
            clase_cf = str(tipo_unidad_cloudfort)[:2].upper()
            if clase_cf != clase_calculada:
                print(
                    f"⚠️ Conflicto en tipo de Unidad: CloudFort indica {clase_cf}, "
                    f"por peso ({peso_total_ton:.2f} ton) corresponde {clase_calculada}."
                )

        return crear_respuesta(
            success=True,
            message=f"Clase de expedición calculada: {clase_calculada}",
            data={
                "clase_expedicion": clase_calculada,
                "peso_total": peso_total_ton,
                "es_granel": es_granel,
                "es_envasado": es_envasado,
            },
            msg_type="S",
        )

    # =========================================================================
    # EJECUCIÓN DE FOLIO DE BÁSCULA Y TRANSPORTE POR PLAN (A -> B)
    # =========================================================================
    def crear_folio_bascula(
        self,
        remisiones: list,
        centro_expedicion: str,
        tipo_remision: str,
        operador: str,
        placas: str,
        modalidad: str,
        modo: str = None,
        forzar_plan: str = None,
    ) -> dict:
        """
        Paso 1 de cierre con soporte de planes por canal:
        - `kiosco`     -> Plan A (CloudFort WS). Plan B = N/A.
        - `ventanilla` -> Plan A (CloudFort WS) y si pierde comunicación cae a Plan B (SAP GUI).
        Retorna diccionario estándar BAPIRET2.
        """
        canal_activo = str(modo or self.modo).strip().lower()
        plan_solicitado = str(forzar_plan or "").strip().upper()

        # --- PLAN A: CloudFort Web Service ---
        if plan_solicitado != "B":
            respuesta_ws = self._get_cloudfort_manager().crear_folio_bascula(
                remisiones=remisiones,
                centro_expedicion=centro_expedicion,
                tipo_remision=tipo_remision,
                operador=operador,
                placas=placas,
                modalidad=modalidad,
            )
            folio_ws = str(respuesta_ws.get("data", {}).get("folio_bascula", "")).strip() if isinstance(respuesta_ws, dict) else ""
            if isinstance(respuesta_ws, dict) and respuesta_ws.get("success") is True and folio_ws:
                return crear_respuesta(
                    success=True,
                    message=respuesta_ws.get("message") or f"Folio de báscula creado vía WS: {folio_ws}",
                    data={
                        "folio_bascula": folio_ws,
                        "plan_usado": PLAN_A_WS,
                        "modo": canal_activo,
                        "es_error_conexion": False,
                    },
                    msg_type="S",
                )

            es_error_conexion_ws = bool(
                respuesta_ws.get("data", {}).get("es_error_conexion", False)
                if isinstance(respuesta_ws, dict)
                else True
            )
            mensaje_err_ws = (
                respuesta_ws.get("message")
                if isinstance(respuesta_ws, dict) and respuesta_ws.get("message")
                else "No se recibió un Folio de Báscula válido del Web Service."
            )

            # En Kiosco NO existe Plan B (SAP GUI)
            if canal_activo == MODO_KIOSCO or plan_solicitado == "A":
                return crear_respuesta(
                    success=False,
                    message=mensaje_err_ws,
                    data={
                        "folio_bascula": "",
                        "plan_usado": PLAN_A_WS,
                        "modo": canal_activo,
                        "es_error_conexion": es_error_conexion_ws,
                    },
                    msg_type="E",
                )

            # En Ventanilla, si el WS devolvió un rechazo de negocio (no error de comunicación), detener
            if not es_error_conexion_ws:
                return crear_respuesta(
                    success=False,
                    message=mensaje_err_ws,
                    data={
                        "folio_bascula": "",
                        "plan_usado": PLAN_A_WS,
                        "modo": canal_activo,
                        "es_error_conexion": False,
                    },
                    msg_type="E",
                )

            print(f"⚠️ [VENTANILLA] Plan A Folio WS sin comunicación ({mensaje_err_ws}). Conmutando a Plan B (SAP)...")

        # --- PLAN B: SAP GUI (exclusivo de Ventanilla) ---
        respuesta_sap = self._get_sap_manager().crear_folio_bascula(
            remisiones=remisiones,
            centro_expedicion=centro_expedicion,
            tipo_remision=tipo_remision,
            operador=operador,
            placas=placas,
            modalidad=modalidad,
        )
        folio_sap = str(respuesta_sap.get("data", {}).get("folio_bascula", "")).strip() if isinstance(respuesta_sap, dict) else ""
        if isinstance(respuesta_sap, dict) and respuesta_sap.get("success") is True and folio_sap:
            return crear_respuesta(
                success=True,
                message=respuesta_sap.get("message") or f"Folio de báscula creado en SAP: {folio_sap}",
                data={
                    "folio_bascula": folio_sap,
                    "plan_usado": PLAN_B_SAP,
                    "modo": canal_activo,
                    "es_error_conexion": False,
                },
                msg_type="S",
            )

        es_error_conexion_sap = bool(
            respuesta_sap.get("data", {}).get("es_error_conexion", False)
            if isinstance(respuesta_sap, dict)
            else True
        )
        mensaje_err_sap = (
            respuesta_sap.get("message")
            if isinstance(respuesta_sap, dict) and respuesta_sap.get("message")
            else "No se recibió un Folio de Báscula válido desde SAP."
        )
        return crear_respuesta(
            success=False,
            message=mensaje_err_sap,
            data={
                "folio_bascula": "",
                "plan_usado": PLAN_B_SAP,
                "modo": canal_activo,
                "es_error_conexion": es_error_conexion_sap,
            },
            msg_type="E",
        )

    def crear_transporte(
        self,
        remisiones: list,
        centro_expedicion: str,
        modalidad: str,
        operador: str,
        placas: str,
        clase_expedicion_f: str,
        fecha_checklist: str = "",
        turno: str = "",
        folio_bascula: str = "",
        modo: str = None,
        forzar_plan: str = None,
    ) -> dict:
        """
        Paso 2 de cierre con soporte de planes por canal:
        - `kiosco`     -> Plan A (CloudFort WS). Plan B = N/A.
        - `ventanilla` -> Plan A (CloudFort WS) y si pierde comunicación cae a Plan B (SAP GUI VT01N).
        Retorna diccionario estándar BAPIRET2.
        """
        canal_activo = str(modo or self.modo).strip().lower()
        plan_solicitado = str(forzar_plan or "").strip().upper()

        # --- PLAN A: CloudFort Web Service ---
        if plan_solicitado != "B":
            respuesta_ws = self._get_cloudfort_manager().crear_transporte(
                remisiones=remisiones,
                centro_expedicion=centro_expedicion,
                modalidad=modalidad,
                operador=operador,
                placas=placas,
                clase_expedicion_f=clase_expedicion_f,
                fecha_checklist=fecha_checklist,
                turno=turno,
                folio_bascula=folio_bascula,
            )
            transporte_ws = str(respuesta_ws.get("data", {}).get("transporte", "")).strip() if isinstance(respuesta_ws, dict) else ""
            if isinstance(respuesta_ws, dict) and respuesta_ws.get("success") is True and transporte_ws:
                return crear_respuesta(
                    success=True,
                    message=respuesta_ws.get("message") or f"Transporte creado vía WS: {transporte_ws}",
                    data={
                        "transporte": transporte_ws,
                        "folio_bascula": folio_bascula,
                        "plan_usado": PLAN_A_WS,
                        "modo": canal_activo,
                        "es_error_conexion": False,
                    },
                    msg_type="S",
                )

            es_error_conexion_ws = bool(
                respuesta_ws.get("data", {}).get("es_error_conexion", False)
                if isinstance(respuesta_ws, dict)
                else True
            )
            mensaje_err_ws = (
                respuesta_ws.get("message")
                if isinstance(respuesta_ws, dict) and respuesta_ws.get("message")
                else "No se recibió un Número de Transporte válido del Web Service."
            )

            if canal_activo == MODO_KIOSCO or plan_solicitado == "A":
                return crear_respuesta(
                    success=False,
                    message=mensaje_err_ws,
                    data={
                        "transporte": "",
                        "folio_bascula": folio_bascula,
                        "plan_usado": PLAN_A_WS,
                        "modo": canal_activo,
                        "es_error_conexion": es_error_conexion_ws,
                    },
                    msg_type="E",
                )

            if not es_error_conexion_ws:
                return crear_respuesta(
                    success=False,
                    message=mensaje_err_ws,
                    data={
                        "transporte": "",
                        "folio_bascula": folio_bascula,
                        "plan_usado": PLAN_A_WS,
                        "modo": canal_activo,
                        "es_error_conexion": False,
                    },
                    msg_type="E",
                )

            print(f"⚠️ [VENTANILLA] Plan A Transporte WS sin comunicación ({mensaje_err_ws}). Conmutando a Plan B (SAP)...")

        # --- PLAN B: SAP GUI VT01N (exclusivo de Ventanilla) ---
        respuesta_sap = self._get_sap_manager().crear_transporte(
            remisiones=remisiones,
            centro_expedicion=centro_expedicion,
            modalidad=modalidad,
            operador=operador,
            placas=placas,
            clase_expedicion_f=clase_expedicion_f,
            fecha_checklist=fecha_checklist,
            turno=turno,
            folio_bascula=folio_bascula,
        )
        transporte_sap = str(respuesta_sap.get("data", {}).get("transporte", "")).strip() if isinstance(respuesta_sap, dict) else ""
        if isinstance(respuesta_sap, dict) and respuesta_sap.get("success") is True and transporte_sap:
            return crear_respuesta(
                success=True,
                message=respuesta_sap.get("message") or f"Transporte creado en SAP: {transporte_sap}",
                data={
                    "transporte": transporte_sap,
                    "folio_bascula": folio_bascula,
                    "plan_usado": PLAN_B_SAP,
                    "modo": canal_activo,
                    "es_error_conexion": False,
                },
                msg_type="S",
            )

        es_error_conexion_sap = bool(
            respuesta_sap.get("data", {}).get("es_error_conexion", False)
            if isinstance(respuesta_sap, dict)
            else True
        )
        mensaje_err_sap = (
            respuesta_sap.get("message")
            if isinstance(respuesta_sap, dict) and respuesta_sap.get("message")
            else "No se recibió un Número de Transporte válido desde SAP."
        )
        return crear_respuesta(
            success=False,
            message=mensaje_err_sap,
            data={
                "transporte": "",
                "folio_bascula": folio_bascula,
                "plan_usado": PLAN_B_SAP,
                "modo": canal_activo,
                "es_error_conexion": es_error_conexion_sap,
            },
            msg_type="E",
        )

    # =========================================================================
    # ORQUESTACIÓN DE CIERRE DE ARRIBO (ORDEN ESTRICTO: FOLIO -> TRANSPORTE -> EXCEL ARRIBOS)
    # =========================================================================
    def finalizar_arribo(
        self,
        session_data: SessionData,
        clase_expedicion_seleccionada: str = None,
        on_status=None,
        hay_internet: bool = True,
    ) -> dict:
        """
        Ejecuta el cierre del arribo en ORDEN ESTRICTO respetando los 3 planes por canal:
          1. Valida reglas operativas y clase de expedición.
          2. Si no hay internet o el arribo nació en Plan C -> guarda en Contingencia Local (`arribos.xlsx`).
          3. Paso Estricto 1: Crea **Folio de Báscula** (Kiosco: Plan A WS -> Plan C si sin red |
             Ventanilla: Plan A WS -> Plan B SAP -> Plan C si sin SAP/red). Valida `success == True` + `folio_bascula`.
          4. Paso Estricto 2: Crea **Número de Transporte** (Kiosco: Plan A WS | Ventanilla: Plan A WS -> Plan B SAP).
             Valida `success == True` + `transporte`.
          5. Paso Estricto 3: Registra SIEMPRE el arribo en el Excel `arribos.xlsx` (Kiosco o Ventanilla),
             guarda logs, actualiza ZSDMX389 local, envía aviso y retorna BAPIRET2 con
             `remisiones_numeros`, `folio_bascula`, `transporte` y `ticket`.
        """
        def _notificar(mensaje_ui: str, color: str = "blue"):
            if callable(on_status):
                on_status(mensaje_ui, color)

        if not session_data.remisiones_agregadas:
            return crear_respuesta(
                success=False,
                message="No hay remisiones agregadas para finalizar el arribo.",
                data={
                    "remisiones_numeros": [],
                    "folio_bascula": "",
                    "transporte": "",
                    "ticket": session_data.ticket_id,
                },
                msg_type="E",
            )

        if clase_expedicion_seleccionada:
            session_data.clase_expedicion = clase_expedicion_seleccionada

        lista_remisiones_numeros = self._extraer_numeros_remision(session_data)

        # 1. Validación de reglas de expedición
        session_data.registrar_paso("Sistema: Validando Reglas", "Verificando peso y material")
        _notificar("Validando reglas operativas...", "blue")

        respuesta_clase = self.calcular_clase_expedicion(
            remisiones=session_data.remisiones_agregadas,
            tipo_unidad_cloudfort=session_data.tipo_unidad_cloudfort,
        )
        if not respuesta_clase.get("success"):
            return self._cerrar_fallo_arribo(
                session_data=session_data,
                paso="Validación Reglas",
                mensaje=respuesta_clase.get("message", "Error en reglas operativas."),
                folio_bascula="",
                transporte="",
            )

        clase_exp_calculada = respuesta_clase["data"]["clase_expedicion"]
        clase_exp_elegida = str(session_data.clase_expedicion or "")[:2].upper()
        if clase_exp_elegida and clase_exp_calculada != clase_exp_elegida:
            session_data.registrar_paso(
                "Sistema: Autocorrección",
                f"Op. eligió {clase_exp_elegida}. Sistema forzó {clase_exp_calculada} por reglas operativas.",
            )
        clase_exp_final = clase_exp_calculada
        session_data.clase_expedicion = clase_exp_final

        if not session_data.ticket_id:
            session_data.ticket_id = self.generar_ticket_turno(session_data)

        # 2. Preparación de parámetros comunes
        remisiones_detalle = session_data.remisiones_agregadas
        modalidad = session_data.modalidad
        operador = session_data.operador
        placas = session_data.placa
        fecha_checklist = session_data.fecha_checklist
        clase_entrega = remisiones_detalle[0].get("clase_entrega", "")

        centro_expedicion = "MX47"
        if remisiones_detalle and remisiones_detalle[0].get("materiales"):
            centro_expedicion = remisiones_detalle[0]["materiales"][0].get("cen_exp", "MX47") or "MX47"

        # 3. Caso Plan C: Sin internet o arribo originado en contingencia local (Kiosco y Ventanilla)
        if (not hay_internet) or (session_data.origen_datos == PLAN_C_CONTINGENCIA):
            return self._finalizar_en_contingencia_local(
                session_data=session_data,
                clase_exp_final=clase_exp_final,
                on_status=_notificar,
            )

        # 4. Flujo secuencial estricto: Paso 1 Folio de Báscula -> Paso 2 Transporte
        #    (En Ventanilla, si el paso entra a Plan B SAP se resguarda con el túnel SAP)
        session_data.registrar_paso("Cierre: Paso 1 Folio", f"Creando folio de báscula (modo {self.modo})")
        _notificar("⏳ Paso 1/2: Creando folio de báscula en sistema...", "blue")

        respuesta_folio = self.crear_folio_bascula(
            remisiones=remisiones_detalle,
            centro_expedicion=centro_expedicion,
            tipo_remision=clase_entrega,
            operador=operador,
            placas=placas,
            modalidad=modalidad,
        )

        folio_bascula = str(respuesta_folio.get("data", {}).get("folio_bascula", "")).strip()
        plan_usado_folio = respuesta_folio.get("data", {}).get("plan_usado", PLAN_A_WS)
        falla_conexion_folio = bool(respuesta_folio.get("data", {}).get("es_error_conexion", False))

        if not (respuesta_folio.get("success") is True and folio_bascula):
            # Si falló por pérdida total de comunicación (sin WS y sin SAP), caemos a Plan C local
            if falla_conexion_folio:
                session_data.registrar_paso(
                    "Plan C: Activación Automática",
                    f"Sin comunicación en {plan_usado_folio}. Guardando en contingencia local.",
                )
                return self._finalizar_en_contingencia_local(
                    session_data=session_data,
                    clase_exp_final=clase_exp_final,
                    on_status=_notificar,
                )

            return self._cerrar_fallo_arribo(
                session_data=session_data,
                paso="CREAR_FOLIO_BASCULA",
                mensaje=respuesta_folio.get("message") or "Error al generar el Folio de Báscula.",
                folio_bascula="",
                transporte="",
            )

        session_data.folio_bascula = folio_bascula
        session_data.origen_datos = plan_usado_folio
        session_data.registrar_paso(f"{plan_usado_folio}: Folio Creado", f"Folio Báscula: {folio_bascula}")
        _notificar(f"✅ Folio de báscula creado ({folio_bascula})\n⏳ Paso 2/2: Creando transporte...", "blue")

        # Pausa preventiva COM solo si el folio se creó vía SAP GUI (Plan B en Ventanilla)
        if plan_usado_folio == PLAN_B_SAP:
            time.sleep(0.5)

        # --- PASO ESTRICTO 2: CREAR NÚMERO DE TRANSPORTE ---
        session_data.registrar_paso("Cierre: Paso 2 Transporte", "Creando número de transporte")
        forzar_plan_transporte = "B" if (self.modo == MODO_VENTANILLA and plan_usado_folio == PLAN_B_SAP) else None

        respuesta_transporte = self.crear_transporte(
            remisiones=remisiones_detalle,
            centro_expedicion=centro_expedicion,
            modalidad=modalidad,
            operador=operador,
            placas=placas,
            clase_expedicion_f=clase_exp_final,
            fecha_checklist=fecha_checklist,
            turno=session_data.ticket_id,
            folio_bascula=folio_bascula,
            forzar_plan=forzar_plan_transporte,
        )

        numero_transporte = str(respuesta_transporte.get("data", {}).get("transporte", "")).strip()
        plan_usado_transporte = respuesta_transporte.get("data", {}).get("plan_usado", plan_usado_folio)

        if not (respuesta_transporte.get("success") is True and numero_transporte):
            return self._cerrar_fallo_arribo(
                session_data=session_data,
                paso="CREAR_TRANSPORTE",
                mensaje=respuesta_transporte.get("message") or "Error al generar el Número de Transporte.",
                folio_bascula=folio_bascula,
                transporte="",
            )

        session_data.transporte_sap = numero_transporte
        session_data.origen_datos = plan_usado_transporte
        session_data.estatus_contingencia = "N/A"
        session_data.registrar_paso(f"{plan_usado_transporte}: Transporte Creado", f"Transporte: {numero_transporte}")

        # --- PASO ESTRICTO 3: CONFIRMACIÓN Y PERSISTENCIA EN EXCEL ARRIBOS (KIOSCO Y VENTANILLA) ---
        session_data.estatus_arribo_mensaje = f"Proceso exitoso ({plan_usado_transporte})"
        session_data.estatus_arribo_ultimo_paso = "OK"
        session_data.fin_arribo = datetime.now()

        respuesta_excel = self._persistir_cierre_exitoso(session_data)

        return crear_respuesta(
            success=True,
            message="¡ARRIBO REGISTRADO EXITOSAMENTE!",
            data={
                "remision": remisiones_detalle[0],
                "remisiones": list(remisiones_detalle),
                "remisiones_numeros": lista_remisiones_numeros,
                "folio_bascula": folio_bascula,
                "transporte": numero_transporte,
                "ticket": session_data.ticket_id,
                "clase_expedicion": clase_exp_final,
                "plan_ejecutado": plan_usado_transporte,
                "contingencia": False,
                "modo": self.modo,
                "excel_arribos": respuesta_excel,
            },
            msg_type="S",
        )

    def _finalizar_en_contingencia_local(
        self,
        session_data: SessionData,
        clase_exp_final: str,
        on_status=None,
    ) -> dict:
        """
        Plan C de cierre (Kiosco y Ventanilla sin internet / sin comunicación):
        Guarda la operación localmente en 'arribos.xlsx' con estatus_contingencia = 'PENDIENTE'
        para su sincronización posterior.
        """
        session_data.origen_datos = PLAN_C_CONTINGENCIA
        session_data.estatus_contingencia = "PENDIENTE"
        session_data.folio_contingencia = session_data.folio_contingencia or "EMB_1"
        session_data.folio_bascula = "PENDIENTE"
        session_data.transporte_sap = "PENDIENTE"
        session_data.registrar_paso("PLAN C: CONTINGENCIA", "Guardando arribo local en arribos.xlsx (PENDIENTE).")

        if callable(on_status):
            on_status("Guardando arribo localmente (Plan C - Contingencia)...", "#D4A017")

        session_data.estatus_arribo_mensaje = "Guardado Localmente (Plan C - Contingencia)"
        session_data.estatus_arribo_ultimo_paso = "OK"
        session_data.fin_arribo = datetime.now()

        respuesta_excel = self._persistir_cierre_exitoso(session_data)
        lista_remisiones_numeros = self._extraer_numeros_remision(session_data)

        return crear_respuesta(
            success=True,
            message="¡ARRIBO REGISTRADO EN CONTINGENCIA! (Folio y Transporte pendientes de sincronización)",
            data={
                "remision": session_data.remisiones_agregadas[0],
                "remisiones": list(session_data.remisiones_agregadas),
                "remisiones_numeros": lista_remisiones_numeros,
                "folio_bascula": "PENDIENTE",
                "transporte": "PENDIENTE",
                "ticket": session_data.ticket_id,
                "clase_expedicion": clase_exp_final,
                "plan_ejecutado": PLAN_C_CONTINGENCIA,
                "contingencia": True,
                "modo": self.modo,
                "excel_arribos": respuesta_excel,
            },
            msg_type="W",
        )

    def _cerrar_fallo_arribo(
        self,
        session_data: SessionData,
        paso: str,
        mensaje: str,
        folio_bascula: str = "",
        transporte: str = "",
    ) -> dict:
        """Registra en log un fallo durante el cierre del arribo y devuelve BAPIRET2 de error."""
        session_data.registrar_paso(f"Error {paso}", mensaje)
        session_data.fin_arribo = datetime.now()
        try:
            self._get_logger().guardar_evento(session_data)
        except Exception as e_log:
            print(f"⚠️ Error al guardar Excel Log: {e_log}")

        return crear_respuesta(
            success=False,
            message=mensaje,
            data={
                "paso_fallo": paso,
                "remisiones_numeros": self._extraer_numeros_remision(session_data),
                "folio_bascula": folio_bascula,
                "transporte": transporte,
                "ticket": session_data.ticket_id,
                "modo": self.modo,
            },
            msg_type="E",
        )

    def _persistir_cierre_exitoso(self, session_data: SessionData) -> dict:
        """
        Persiste log diario, archivo Excel 'arribos.xlsx' (obligatorio en Kiosco y Ventanilla),
        ZSDMX389 local (en_proceso) y aviso por correo.
        Retorna el resultado BAPIRET2 de `registrar_nuevo_arribo`.
        """
        try:
            self._get_logger().guardar_evento(session_data)
        except Exception as e_log:
            print(f"⚠️ Error al guardar Excel Log: {e_log}")

        respuesta_excel = crear_respuesta(
            success=False,
            message="No se ejecutó el guardado en arribos.xlsx.",
            data={},
            msg_type="W",
        )
        try:
            respuesta_excel = self.registrar_nuevo_arribo(session_data)
            self.agregar_a_zsdmx389_local(session_data, tipo_archivo="en_proceso")
        except Exception as e_arribos:
            print(f"⚠️ Error al registrar en Arribos/ZSDMX389: {e_arribos}")
            respuesta_excel = crear_respuesta(
                success=False,
                message=f"Error al registrar en arribos.xlsx: {e_arribos}",
                data={},
                msg_type="E",
            )

        try:
            print("✉️ Enviando notificación a Embarques...")
            self._get_email_manager().enviar_aviso_arribo(session_data)
        except Exception as e_mail:
            print(f"⚠️ Error envío correo (no crítico): {e_mail}")

        return respuesta_excel

    # =========================================================================
    # SINCRONIZACIÓN DE CONTINGENCIAS PENDIENTES (VENTANILLA / KIOSCO)
    # =========================================================================
    def procesar_contingencias_pendientes(self, on_status=None) -> dict:
        """
        Lee arribos.xlsx, ubica estatus_contingencia == 'PENDIENTE' y ejecuta
        Folio de Báscula -> Transporte en orden estricto, actualizando a 'CERRADO'.
        """
        def _notificar(mensaje_ui: str, ok: bool = True):
            if callable(on_status):
                on_status(mensaje_ui, ok)

        if not self.ruta_completa or not os.path.exists(self.ruta_completa):
            return crear_respuesta(
                success=True,
                message="No existe archivo de arribos para sincronizar contingencias.",
                data={"sincronizados": 0},
                msg_type="S",
            )

        _notificar("🔄 [SYNC] Buscando operaciones en contingencia para sincronizar...", True)
        try:
            df_arribos = pd.read_excel(self.ruta_completa, engine="openpyxl")
        except Exception as e:
            return crear_respuesta(
                success=False,
                message=f"Error leyendo excel de arribos: {e}",
                data={},
                msg_type="E",
            )

        if "estatus_contingencia" not in df_arribos.columns:
            return crear_respuesta(
                success=True,
                message="No hay columna de contingencias pendientes.",
                data={"sincronizados": 0},
                msg_type="S",
            )

        df_pendientes = df_arribos[df_arribos["estatus_contingencia"] == "PENDIENTE"]
        if df_pendientes.empty:
            _notificar("✅ [SYNC] Contingencias al día.", True)
            return crear_respuesta(
                success=True,
                message="No hay contingencias pendientes.",
                data={"sincronizados": 0},
                msg_type="S",
            )

        hubo_cambios = False
        tickets_sincronizados = 0

        for ticket_id, grupo_ticket in df_pendientes.groupby("ticket"):
            try:
                _notificar(f"🔄 Sincronizando arribo pendiente: {ticket_id}", True)
                primera_fila = grupo_ticket.iloc[0]

                centro = primera_fila.get("c_exp", "MX47")
                clase_entrega = primera_fila.get("clase_entrega", "")
                operador = primera_fila.get("operador", "")
                placas = primera_fila.get("placas", "")
                modalidad = primera_fila.get("modalidad", "")
                clase_exp_final = primera_fila.get("clase_expedicion", "")
                fch_checklist = str(primera_fila.get("fch_checklist", ""))
                canal_sync = str(primera_fila.get("canal_arribo", self.modo) or self.modo).strip().lower()
                if canal_sync not in (MODO_KIOSCO, MODO_VENTANILLA):
                    canal_sync = self.modo

                remisiones_agrupadas = {}
                for _, fila in grupo_ticket.iterrows():
                    numero_rem = str(fila["remision"]).strip()
                    if numero_rem not in remisiones_agrupadas:
                        remisiones_agrupadas[numero_rem] = {
                            "remision": numero_rem,
                            "clase_entrega": str(fila.get("clase_entrega", "")),
                            "materiales": [],
                        }
                    remisiones_agrupadas[numero_rem]["materiales"].append({
                        "cen_exp": str(fila.get("c_exp", "")),
                        "peso_ton": float(fila.get("ton", 0.0)),
                        "material": str(fila.get("material_cod", "")),
                        "gpo_material": str(fila.get("gpo_material", "")),
                    })
                lista_remisiones = list(remisiones_agrupadas.values())

                respuesta_folio = self.crear_folio_bascula(
                    remisiones=lista_remisiones,
                    centro_expedicion=centro,
                    tipo_remision=clase_entrega,
                    operador=operador,
                    placas=placas,
                    modalidad=modalidad,
                    modo=canal_sync,
                )
                folio_bascula = respuesta_folio.get("data", {}).get("folio_bascula", "")
                plan_folio = respuesta_folio.get("data", {}).get("plan_usado", PLAN_A_WS)
                if not (respuesta_folio.get("success") and folio_bascula):
                    print(f"❌ [SYNC] Fallo folio báscula {ticket_id}: {respuesta_folio.get('message')}")
                    continue

                if plan_folio == PLAN_B_SAP:
                    time.sleep(0.5)

                respuesta_trans = self.crear_transporte(
                    remisiones=lista_remisiones,
                    centro_expedicion=centro,
                    modalidad=modalidad,
                    operador=operador,
                    placas=placas,
                    clase_expedicion_f=clase_exp_final,
                    fecha_checklist=fch_checklist,
                    turno=str(ticket_id),
                    folio_bascula=folio_bascula,
                    modo=canal_sync,
                    forzar_plan="B" if plan_folio == PLAN_B_SAP else None,
                )
                transporte_generado = respuesta_trans.get("data", {}).get("transporte", "")
                if respuesta_trans.get("success") and transporte_generado:
                    df_arribos.loc[df_arribos["ticket"] == ticket_id, "estatus_contingencia"] = "CERRADO"
                    if "folio_bascula" in df_arribos.columns:
                        df_arribos.loc[df_arribos["ticket"] == ticket_id, "folio_bascula"] = folio_bascula
                    df_arribos.loc[df_arribos["ticket"] == ticket_id, "transporte"] = transporte_generado
                    hubo_cambios = True
                    tickets_sincronizados += 1
                    print(f"🎉 [SYNC] Ticket {ticket_id} cerrado exitosamente (Transporte {transporte_generado}).")
                else:
                    print(f"❌ [SYNC] Fallo transporte {ticket_id}: {respuesta_trans.get('message')}")

            except Exception as e:
                print(f"❌ [SYNC] Error procesando ticket pendiente {ticket_id}: {e}")

        if hubo_cambios:
            try:
                df_arribos.to_excel(self.ruta_completa, index=False, engine="openpyxl")
                _notificar("✅ Contingencias sincronizadas correctamente.", True)
            except Exception as e:
                return crear_respuesta(
                    success=False,
                    message=f"Error al sobrescribir {self.ruta_completa}: {e}",
                    data={"sincronizados": tickets_sincronizados},
                    msg_type="E",
                )

        return crear_respuesta(
            success=True,
            message=f"Sincronización finalizada. Tickets cerrados: {tickets_sincronizados}.",
            data={"sincronizados": tickets_sincronizados},
            msg_type="S",
        )


def obtener_datos_remision(
    remision: str,
    session_data: SessionData = None,
    cloudfort_manager=None,
    sap_manager=None,
    arribos_manager: ArribosManager = None,
    ruta_base_drive: str = None,
    on_status=None,
    modo: str = MODO_VENTANILLA,
    hay_internet: bool = True,
) -> dict:
    """
    Función de acceso directo a la extracción de remisiones en ArribosManager
    (retorna diccionario estándar BAPIRET2).
    """
    if arribos_manager is None:
        arribos_manager = ArribosManager(
            modo=modo,
            cloudfort_manager=cloudfort_manager,
            sap_manager=sap_manager,
        )

    return arribos_manager.obtener_datos_remision(
        remision=remision,
        session_data=session_data,
        cloudfort_manager=cloudfort_manager,
        sap_manager=sap_manager,
        ruta_base_drive=ruta_base_drive,
        on_status=on_status,
        modo=modo,
        hay_internet=hay_internet,
    )
