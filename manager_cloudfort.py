# manager_cloudfort.py
import re
import unicodedata
from datetime import datetime

import requests

from catalogos import CATALOGO_MATERIALES


def crear_respuesta_cloudfort(
    success: bool,
    message: str = "",
    data: dict = None,
    msg_type: str = None,
) -> dict:
    """Construye una respuesta estándar estilo BAPIRET2 para CloudFortManager."""
    tipo = msg_type if msg_type in ("S", "W", "E") else ("S" if success else "E")
    return {
        "type": tipo,
        "success": bool(success),
        "message": str(message or ""),
        "data": data if isinstance(data, dict) else {},
    }


# =============================================================================
# FUNCIONES DE NORMALIZACIÓN DE TEXTO Y DATOS DE REMISIÓN (JSON API -> ESQUEMA)
# =============================================================================
_VALORES_VACIOS_TEXTO = {"none", "null", "nan", "nat", "n/a"}
_FECHAS_CERO_SAP = {
    "0000-00-00",
    "00000000",
    "00.00.0000",
    "00/00/0000",
    "0000-00-00 00:00:00",
    "00.00.0000 00:00:00",
    "00.00.0000 00:00",
}
_MAPA_GPO_MAT_SAP = {
    "F06": "ENVASADO",
    "F07": "GRANEL",
}


def normalizar_texto(
    valor,
    mayusculas: bool = False,
    quitar_acentos: bool = False,
) -> str:
    """
    Limpia un valor textual proveniente del Web Service:
    - Convierte None / 'null' / 'None' / 'nan' a cadena vacía.
    - Elimina espacios al inicio/fin y colapsa espacios múltiples, tabs o saltos de línea.
    - Opcionalmente quita acentos/diacríticos y convierte a MAYÚSCULAS.
    """
    if valor is None:
        return ""

    texto = re.sub(r"\s+", " ", str(valor)).strip()
    if not texto or texto.lower() in _VALORES_VACIOS_TEXTO:
        return ""

    if quitar_acentos:
        texto = "".join(
            c for c in unicodedata.normalize("NFD", texto)
            if unicodedata.category(c) != "Mn"
        )

    if mayusculas:
        texto = texto.upper()

    return texto


def normalizar_codigo_sap(valor, quitar_ceros: bool = True) -> str:
    """
    Normaliza identificadores/códigos provenientes de SAP (remisión, material, posición,
    cliente, destinatario, almacén):
    - Limpia espacios y elimina terminación '.0' accidental de conversiones numéricas.
    - Si `quitar_ceros=True`, remueve ceros a la izquierda (ej. '000000000000974531' -> '974531').
    - Si el código viene únicamente con ceros (ej. '000000'), retorna cadena vacía.
    """
    texto = normalizar_texto(valor, mayusculas=True)
    if not texto:
        return ""

    if texto.endswith(".0") and texto[:-2].isdigit():
        texto = texto[:-2]

    if quitar_ceros and texto.isdigit():
        texto = texto.lstrip("0")

    return texto


def normalizar_placa(valor) -> str:
    """Normaliza placas vehiculares a MAYÚSCULAS alfanuméricas sin espacios ni guiones."""
    texto = normalizar_texto(valor, mayusculas=True, quitar_acentos=True)
    if not texto:
        return ""
    return re.sub(r"[^A-Z0-9]", "", texto)


def normalizar_estatus_sap(valor, default: str = "") -> str:
    """Normaliza estatus SAP de 1 carácter (A, B, C) para VBUK-TRSTA/WBSTK/FKSTK."""
    texto = normalizar_texto(valor, mayusculas=True)
    if not texto:
        return default
    return texto[0] if texto in ("A", "B", "C") else texto


def normalizar_numero_float(valor, default: float = 0.0) -> float:
    """Convierte cantidades/pesos (ej. '36.0', '1,250.50') a float seguro."""
    if valor is None:
        return float(default)
    if isinstance(valor, (int, float)):
        return float(valor)

    texto = normalizar_texto(valor)
    if not texto:
        return float(default)

    try:
        return float(texto.replace(",", ""))
    except ValueError:
        return float(default)


def normalizar_fecha_hora(valor, hora_complemento: str = "") -> str:
    """
    Normaliza fechas/horas SAP o ISO al formato estándar 'YYYY-MM-DD HH:MM:SS'.
    - Ignora fechas en ceros de SAP ('0000-00-00', '00000000', '00.00.0000').
    - Acepta fecha y hora juntas o separadas (ej. LIKP-LDDAT + LIKP-LDUHR).
    """
    fecha_txt = normalizar_texto(valor)
    if not fecha_txt or fecha_txt in _FECHAS_CERO_SAP:
        return ""

    hora_txt = normalizar_texto(hora_complemento)
    if hora_txt in ("000000", "00:00:00", "00:00"):
        hora_txt = "00:00:00"

    # Unificar separador ISO 'T' y recortar milisegundos / zona horaria si existen
    fecha_limpia = fecha_txt.replace("T", " ")
    fecha_limpia = re.sub(r"\.\d+$", "", fecha_limpia)
    fecha_limpia = re.sub(r"Z$", "", fecha_limpia).strip()

    candidato = f"{fecha_limpia} {hora_txt}".strip() if (hora_txt and " " not in fecha_limpia) else fecha_limpia

    formatos = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%Y%m%d %H:%M:%S",
        "%Y%m%d %H:%M",
        "%Y%m%d %H%M%S",
        "%Y-%m-%d",
        "%d.%m.%Y",
        "%d/%m/%Y",
        "%Y%m%d",
    )
    for fmt in formatos:
        try:
            dt_obj = datetime.strptime(candidato, fmt)
            return dt_obj.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue

    return candidato


def obtener_info_material_catalogo(codigo_material) -> dict:
    """
    Enriquece el código de material contra catalogos.CATALOGO_MATERIALES
    (homologado con SAPManager.obtener_info_material).
    """
    codigo_limpio = normalizar_codigo_sap(codigo_material, quitar_ceros=True)
    if not codigo_limpio:
        return {"desc_nom_corto": "", "grupo": "DESCONOCIDO"}

    info = CATALOGO_MATERIALES.get(codigo_limpio)
    if info:
        return {
            "desc_nom_corto": normalizar_texto(info.get("desc_nom_corto"), mayusculas=True),
            "grupo": normalizar_texto(info.get("grupo"), mayusculas=True) or "DESCONOCIDO",
        }
    return {"desc_nom_corto": "", "grupo": "DESCONOCIDO"}


def normalizar_material_remision(material_raw: dict) -> dict:
    """
    Normaliza una posición individual dentro de `datos_remision['materiales']`
    al esquema exacto consumido por ArribosManager y SessionData.
    """
    if not isinstance(material_raw, dict):
        return {}

    material_cod = normalizar_codigo_sap(material_raw.get("material"), quitar_ceros=True)
    material_denom = normalizar_texto(material_raw.get("material_denominacion"), mayusculas=True)
    info_cat = obtener_info_material_catalogo(material_cod)

    desc_corto_raw = normalizar_texto(material_raw.get("material_desc_corto"), mayusculas=True)
    desc_corto = info_cat["desc_nom_corto"] or desc_corto_raw or material_denom

    gpo_cat = info_cat["grupo"]
    if gpo_cat and gpo_cat != "DESCONOCIDO":
        gpo_material = gpo_cat
    else:
        gpo_raw = normalizar_texto(material_raw.get("gpo_material"), mayusculas=True)
        gpo_sap = normalizar_texto(material_raw.get("gpo_mat_sap"), mayusculas=True)
        gpo_material = gpo_raw or _MAPA_GPO_MAT_SAP.get(gpo_sap, "DESCONOCIDO")

    return {
        "posicion": normalizar_codigo_sap(material_raw.get("posicion"), quitar_ceros=True),
        "material": material_cod,
        "cen_exp": normalizar_texto(material_raw.get("cen_exp"), mayusculas=True),
        "almacen": normalizar_codigo_sap(material_raw.get("almacen"), quitar_ceros=False),
        "peso_ton": normalizar_numero_float(material_raw.get("peso_ton"), default=0.0),
        "material_denominacion": material_denom,
        "material_desc_corto": desc_corto,
        "gpo_material": gpo_material,
    }


def normalizar_datos_remision(remision_raw: dict, remision_fallback: str = "") -> dict:
    """
    Normaliza el JSON completo de una remisión recibida desde `getDataRemision`
    al diccionario homologado con `SAPManager.extraer_datos_remision`.
    """
    if not isinstance(remision_raw, dict):
        return {}

    materiales_raw = remision_raw.get("materiales")
    if isinstance(materiales_raw, dict):
        materiales_raw = [materiales_raw]
    elif not isinstance(materiales_raw, list):
        materiales_raw = []

    materiales_norm = [
        normalizar_material_remision(item)
        for item in materiales_raw
        if isinstance(item, dict)
    ]

    remision_num = normalizar_codigo_sap(
        remision_raw.get("remision") or remision_fallback,
        quitar_ceros=False,
    )

    return {
        "remision": remision_num,

        "cliente_num": normalizar_codigo_sap(remision_raw.get("cliente_num"), quitar_ceros=True),
        "cliente": normalizar_texto(remision_raw.get("cliente"), mayusculas=True),
        "destinatario_num": normalizar_codigo_sap(remision_raw.get("destinatario_num"), quitar_ceros=True),
        "destinatario_nombre": normalizar_texto(remision_raw.get("destinatario_nombre"), mayusculas=True),

        "operador": normalizar_texto(remision_raw.get("operador"), mayusculas=True),
        "placa": normalizar_placa(remision_raw.get("placa")),
        "poblacion": normalizar_texto(remision_raw.get("poblacion"), mayusculas=True),
        "modalidad": normalizar_texto(remision_raw.get("modalidad"), mayusculas=True),
        "ruta": normalizar_texto(remision_raw.get("ruta"), mayusculas=True),

        "clase_entrega": normalizar_texto(remision_raw.get("clase_entrega"), mayusculas=True),
        "clase_expedicion": normalizar_texto(remision_raw.get("clase_expedicion"), mayusculas=True),

        "fch_cita_carga": normalizar_fecha_hora(
            remision_raw.get("fch_cita_carga"),
            hora_complemento=remision_raw.get("hr_cita_carga", ""),
        ),

        "materiales": materiales_norm,

        "st_transporte": normalizar_estatus_sap(remision_raw.get("st_transporte")),
        "st_salida_merc": normalizar_estatus_sap(remision_raw.get("st_salida_merc")),
        "st_factura": normalizar_estatus_sap(remision_raw.get("st_factura")),
    }


class CloudFortManager:
    """
    Cliente centralizado de Web Services JSON de CloudFort.
    - `validar_placa` (`getDataArriveStatus`): Web Service PRODUCTIVO y en línea (sin mock).
    - `obtener_datos_remision`, `crear_folio_bascula` y `crear_transporte`:
      operan con mocks estructurados cuando `usar_mocks=True` mientras se liberan en PRD,
      y ejecutan el POST productivo real cuando `usar_mocks=False`.
    """

    def __init__(self, usar_mocks: bool = True):
        # 1. Base URL general del servicio
        self.url_base = "https://cloudfort.elementia.com/cementosfortaleza/api/"
        self.usar_mocks_ws = bool(usar_mocks)

        # 2. Gestión de Tokens (Token por defecto + Diccionario para tokens por endpoint)
        self.token_default = "6Lkosl00sCAkBBBLdei_J12Y456e4VD6Zgxw5RqR"

        self.tokens_por_endpoint = {
            "getDataArriveStatus": self.token_default,
            "getDataRemision": self.token_default,
            "crearFolioBascula": self.token_default,
            "crearTransporte": self.token_default,
        }

    def _obtener_token(self, endpoint: str) -> str:
        """Devuelve el token específico para un endpoint o el token por defecto."""
        return self.tokens_por_endpoint.get(endpoint, self.token_default)

    def _ejecutar_post(self, endpoint: str, payload_data: dict, timeout: int = 10) -> dict:
        """
        Método centralizado para realizar peticiones POST a las APIs de CloudFort.
        Construye la URL completa e inyecta el token correspondiente.

        """
        url_completa = f"{self.url_base}{endpoint}"
        payload = dict(payload_data)

        if "token" not in payload:
            payload["token"] = self._obtener_token(endpoint)

        print(f"📡 Enviando POST a CloudFort [{endpoint}]")

        try:
            response = requests.post(url_completa, json=payload, timeout=timeout)

            if response.status_code == 200:
                data = response.json()
                print(f"✅ Respuesta CloudFort [{endpoint}] OK")
                return data
            elif response.status_code == 404:
                raise ConnectionError(f"Endpoint no disponible en CloudFort ({endpoint} - HTTP 404).")
            else:
                raise ConnectionError(f"Error HTTP {response.status_code} en {endpoint}: {response.text}")

        except requests.exceptions.Timeout:
            raise ConnectionError(f"Tiempo de espera agotado en API {endpoint}.")
        except requests.exceptions.ConnectionError:
            raise ConnectionError("Error de conexión con CloudFort. Verifique su red.")
        except ConnectionError:
            raise
        except Exception as e:
            raise Exception(f"Falla al conectar con API ({endpoint}): {e}")

    # =========================================================================
    # 1. VALIDAR PLACA (WEB SERVICE PRODUCTIVO EN LÍNEA: getDataArriveStatus)
    # =========================================================================
    def validar_placa(self, placa: str) -> dict:
        """
        Consulta la API PRODUCTIVA en línea de estatus de arribo y seguridad por Placa.
        Endpoint: getDataArriveStatus (NO utiliza mock).
        Retorna diccionario estándar BAPIRET2.
        ========================================
        ✅ JSON RECIBIDO DE LA API:
        {
            "placa": "HTZB15126",
            "fch_hr_ofertamiento": "2025-10-31 08:52:31",
            "fch_hr_fin_checklist": "2025-10-31 08:53:02",
            "checklist_ruleta": "VERDE"
            "dopping": "NEGATIVO",
            "comentario_salud": null
        }
        ========================================
 
        """
        placa_limpia = str(placa or "").strip().upper()
        if not placa_limpia:
            return crear_respuesta_cloudfort(
                success=False,
                message="No se recibieron placas válidas para consultar en CloudFort.",
                data={"es_error_conexion": False},
                msg_type="E",
            )

        endpoint = "getDataArriveStatus"
        payload = {"placas": placa_limpia}

        try:
            datos_respuesta = self._ejecutar_post(endpoint=endpoint, payload_data=payload, timeout=10)
            if not isinstance(datos_respuesta, dict):
                return crear_respuesta_cloudfort(
                    success=False,
                    message="La respuesta del Web Service de placas no tiene formato JSON válido.",
                    data={"es_error_conexion": False},
                    msg_type="E",
                )
            return crear_respuesta_cloudfort(
                success=True,
                message="Consulta de seguridad por placa en CloudFort exitosa.",
                data=datos_respuesta,
                msg_type="S",
            )
        except ConnectionError as e_conn:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e_conn),
                data={"es_error_conexion": True},
                msg_type="E",
            )
        except Exception as e:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e),
                data={"es_error_conexion": True},
                msg_type="E",
            )

    # =========================================================================
    # 2. CONSULTAR REMISIÓN (MOCK ESTRUCTURADO HASTA PUBLICACIÓN EN PRD)
    # =========================================================================
    def obtener_datos_remision(
        self,
        remision: str,
        planta_codigos: list = None,
        usar_mock: bool = None,
    ) -> dict:
        """
        Consulta la API de datos de Remisión (getDataRemision).
        Mientras no exista el endpoint en PRD (`usar_mocks=True`), devuelve un mock estructurado
        con el esquema exacto que consume ArribosManager.

        Escenarios Mock opcionales para pruebas rápidas (según últimos 3 dígitos):
          - Termina en '000': Simula remisión no encontrada (Error).
          - Termina en '999': Simula remisión ya facturada (st_factura='C').
          - Termina en '888': Simula remisión con transporte previo (st_transporte='C').
          - Termina en '777': Simula salida de mercancías realizada (st_salida_merc='C').
          - Termina en '666': Simula modalidad ENTREGADO (no permitida en Kiosco).
          - Cualquier otra remisión de 10 dígitos: Remisión válida y disponible.

        ========================================
        ✅ JSON ESPERADO DE LA API (getDataRemision) — YA ESTRUCTURADO POR REMISIÓN:
        (Sin campos *_TR de transporte; cada llave indica el campo SAP exacto de origen)
        {
            "remision": "7532757426",                                  // LIKP-VBELN  -> remision

            "cliente_num": "0005000027",                               // LIKP-KUNAG  -> Nº Cliente / Solicitante
            "cliente": "BODEGA FORTALEZA SAN LUIS POTOSI",             // KNA1-NAME1  -> Razón social / Nombre del Solicitante
            "destinatario_num": "0005000027",                          // LIKP-KUNNR  -> Nº Destinatario de mercancías
            "destinatario_nombre": "BODEGA FORTALEZA SAN LUIS POTOSI", // KNA1-NAME1  -> Nombre del Destinatario de mercancías

            "operador": "JUAN PEREZ OPERADOR",                         // LIKP-BOLNR  -> Operador
            "placa": "57BK1D",                                         // LIKP-XABLN  -> Placas en la remisión
            "poblacion": "SAN LUIS POTOSI",                            // KNA1-ORT01 / ADRC-CITY1 -> Población del Destinatario
            "modalidad": "RETIRADO",                                   // LIKP-ABLAD  -> Modalidad / puesto de descarga (RETIRADO, AUTOFLETE, ENTREGADO)
            "ruta": "SLP001",                                          // LIKP-ROUTE  -> Ruta de la entrega

            "clase_entrega": "ZAM1",                                   // LIKP-LFART  -> Clase de entrega (ZAM1, NL, ZCCD, YUNC) (NO VBAK-AUART)
            "clase_expedicion": "F1",                                  // LIKP-VSART  -> Clase de expedición (F1, F2, F3, F4, F5, F7)

            "fch_cita_carga": "2026-08-13 08:00:00",                   // LIKP-LDDAT + LIKP-LDUHR -> Fecha y hora cita de carga (YYYY-MM-DD HH:MM:SS)

            "st_transporte": "A",                                      // VBUK-TRSTA  -> Estatus de transporte (A=Sin tratar, B=Parcial, C=Concluido)
            "st_salida_merc": "A",                                     // VBUK-WBSTK  -> Estatus de salida de mercancías (A/B/C) [opcional apoyo: LIKP-WADAT_IST, NO LIKP-WADAT]
            "st_factura": "A",                                         // VBUK-FKSTK  -> Estatus de facturación (A/B/C)

            "materiales": [                                            // Posiciones de la entrega (tabla LIPS) — 1 objeto por posición
                {
                    "posicion": "10",                                  // LIPS-POSNR  -> Posición de entrega (ej. "000010" -> "10")
                    "material": "974531",                              // LIPS-MATNR  -> Código de material (ej. "000000000000974531" -> "974531")
                    "cen_exp": "MX16",                                 // LIPS-WERKS  -> Centro de expedición / Planta (ej. MX16, MX47, MX57)
                    "almacen": "0001",                                 // LIPS-LGORT  -> Almacén de salida (ej. ALPT, ALST, AENV)
                    "peso_ton": 36.0,                                  // LIPS-LFIMG  -> Cantidad / peso de entrega en toneladas (float)
                    "material_denominacion": "CEMENTO GRIS CPC-40 GRANEL" // LIPS-ARKTX -> Denominación del material
                    // (Enriquecimiento local en Python con catalogos.CATALOGO_MATERIALES):
                    //   "material_desc_corto" -> descripción corta del catálogo
                    //   "gpo_material"        -> GRANEL / ENVASADO (respaldo opcional del WS: "gpo_mat_sap" <- LIPS-MVGR2: F06/F07)
                }
            ]
        }
        ========================================
        """
        remision_limpia = normalizar_codigo_sap(remision, quitar_ceros=False)
        ejecutar_mock = self.usar_mocks_ws if usar_mock is None else bool(usar_mock)

        if ejecutar_mock:
            if remision_limpia.endswith("000"):
                return crear_respuesta_cloudfort(
                    success=False,
                    message=f"[MOCK WS] Remisión {remision_limpia} no localizada en Web Service CloudFort.",
                    data={"remision": None, "mock": True, "es_error_conexion": False},
                    msg_type="E",
                )

            centro_default = (
                str(planta_codigos[0]).strip().upper()
                if planta_codigos and len(planta_codigos) > 0
                else "MX47"
            )
            st_factura = "C" if remision_limpia.endswith("999") else "A"
            st_transporte = "C" if remision_limpia.endswith("888") else "A"
            st_salida_merc = "C" if remision_limpia.endswith("777") else "A"
            modalidad = "ENTREGADO" if remision_limpia.endswith("666") else "RETIRADO"

            datos_mock = {
                "remision": remision_limpia,
                "cliente_num": "0001002540",
                "cliente": "DISTRIBUIDORA FORTALEZA DEMO S.A. DE C.V.",
                "destinatario_num": "0001002540",
                "destinatario_nombre": "DISTRIBUIDORA FORTALEZA DEMO S.A. DE C.V.",
                "operador": "JUAN PEREZ OPERADOR DEMO",
                "placa": "133AJ7",
                "poblacion": "TULA DE ALLENDE",
                "modalidad": modalidad,
                "ruta": "MX0001",
                "clase_entrega": "ZAM1",
                "clase_expedicion": "F2",
                "fch_cita_carga": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "materiales": [
                    {
                        "posicion": "10",
                        "material": "1331169",
                        "cen_exp": centro_default,
                        "almacen": "0001",
                        "peso_ton": 30.0,
                        "material_denominacion": "CEMENTO CPC 30R EXTRA 50KG",
                        "material_desc_corto": "CPC 30R 50KG",
                        "gpo_material": "ENVASADO",
                    }
                ],
                "st_transporte": st_transporte,
                "st_salida_merc": st_salida_merc,
                "st_factura": st_factura,
                "mock": True,
            }
            print(f"🧪 [MOCK CloudFort] Remisión simulada {remision_limpia} (Centro: {centro_default})")
            return crear_respuesta_cloudfort(
                success=True,
                message=f"[MOCK WS] Datos de remisión {remision_limpia} obtenidos vía CloudFort.",
                data={"remision": datos_mock, "mock": True, "es_error_conexion": False},
                msg_type="S",
            )

        endpoint = "getDataRemision"
        payload = {"remision": remision_limpia}

        try:
            data = self._ejecutar_post(endpoint=endpoint, payload_data=payload, timeout=4)
            if not isinstance(data, dict):
                return crear_respuesta_cloudfort(
                    success=False,
                    message="Respuesta inválida del Web Service getDataRemision (se esperaba un objeto JSON).",
                    data={"remision": None, "es_error_conexion": False},
                    msg_type="E",
                )

            if data.get("success") is False:
                return crear_respuesta_cloudfort(
                    success=False,
                    message=normalizar_texto(data.get("message")) or f"Remisión {remision_limpia} no localizada en CloudFort.",
                    data={"remision": None, "es_error_conexion": False},
                    msg_type="E",
                )

            remision_payload = data.get("data", {}).get("remision") if isinstance(data.get("data"), dict) else None
            if remision_payload is None:
                remision_payload = data.get("remision_data") or data

            if not isinstance(remision_payload, dict) or not remision_payload:
                return crear_respuesta_cloudfort(
                    success=False,
                    message=f"La API getDataRemision no devolvió datos para la remisión {remision_limpia}.",
                    data={"remision": None, "es_error_conexion": False},
                    msg_type="E",
                )

            remision_normalizada = normalizar_datos_remision(
                remision_payload,
                remision_fallback=remision_limpia,
            )
            return crear_respuesta_cloudfort(
                success=True,
                message=f"Remisión {remision_limpia} consultada vía CloudFort.",
                data={"remision": remision_normalizada, "es_error_conexion": False},
                msg_type="S",
            )
        except ConnectionError as e_conn:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e_conn),
                data={"remision": None, "es_error_conexion": True},
                msg_type="E",
            )
        except Exception as e:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e),
                data={"remision": None, "es_error_conexion": True},
                msg_type="E",
            )

    # =========================================================================
    # 3. CREAR FOLIO DE BÁSCULA (MOCK ESTRUCTURADO HASTA PUBLICACIÓN EN PRD)
    # =========================================================================
    def crear_folio_bascula(
        self,
        remisiones: list,
        centro_expedicion: str,
        tipo_remision: str,
        operador: str,
        placas: str,
        modalidad: str,
        usar_mock: bool = None,
    ) -> dict:
        """
        Paso 1 de cierre vía Web Service: Crea el Folio de Báscula en CloudFort/SAP WS.
        Retorna diccionario estándar BAPIRET2 con `data.folio_bascula`.
        """
        ejecutar_mock = self.usar_mocks_ws if usar_mock is None else bool(usar_mock)
        lista_remisiones = [str(r.get("remision", "")).strip() for r in (remisiones or []) if r.get("remision")]

        if not lista_remisiones:
            return crear_respuesta_cloudfort(
                success=False,
                message="No hay remisiones válidas para generar el Folio de Báscula.",
                data={"folio_bascula": "", "es_error_conexion": False},
                msg_type="E",
            )

        if ejecutar_mock:
            folio_mock = f"FB{datetime.now().strftime('%m%d%H%M%S')}"
            print(f"🧪 [MOCK CloudFort] Folio de báscula generado: {folio_mock} | Remisiones: {lista_remisiones}")
            return crear_respuesta_cloudfort(
                success=True,
                message=f"[MOCK WS] Folio de báscula creado correctamente: {folio_mock}",
                data={
                    "folio_bascula": folio_mock,
                    "remisiones": lista_remisiones,
                    "centro_expedicion": centro_expedicion,
                    "mock": True,
                    "es_error_conexion": False,
                },
                msg_type="S",
            )

        endpoint = "crearFolioBascula"
        payload = {
            "remisiones": lista_remisiones,
            "centro_expedicion": centro_expedicion,
            "tipo_remision": tipo_remision,
            "operador": operador,
            "placas": placas,
            "modalidad": modalidad,
        }

        try:
            resp = self._ejecutar_post(endpoint=endpoint, payload_data=payload, timeout=15)
            folio = (
                resp.get("folio_bascula")
                or (resp.get("data", {}).get("folio_bascula") if isinstance(resp.get("data"), dict) else "")
                or ""
            )
            folio = str(folio).strip()
            exito_ws = bool(resp.get("success", bool(folio))) and bool(folio)

            if not exito_ws:
                return crear_respuesta_cloudfort(
                    success=False,
                    message=resp.get("message") or "El Web Service no devolvió un Folio de Báscula válido.",
                    data={"folio_bascula": "", "es_error_conexion": False},
                    msg_type="E",
                )

            return crear_respuesta_cloudfort(
                success=True,
                message=resp.get("message") or f"Folio de báscula creado: {folio}",
                data={"folio_bascula": folio, "es_error_conexion": False},
                msg_type="S",
            )
        except ConnectionError as e_conn:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e_conn),
                data={"folio_bascula": "", "es_error_conexion": True},
                msg_type="E",
            )
        except Exception as e:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e),
                data={"folio_bascula": "", "es_error_conexion": True},
                msg_type="E",
            )

    # =========================================================================
    # 4. CREAR TRANSPORTE (MOCK ESTRUCTURADO HASTA PUBLICACIÓN EN PRD)
    # =========================================================================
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
        usar_mock: bool = None,
    ) -> dict:
        """
        Paso 2 de cierre vía Web Service: Crea el Número de Transporte en CloudFort/SAP WS.
        Requiere que el Folio de Báscula haya sido generado previamente.
        Retorna diccionario estándar BAPIRET2 con `data.transporte`.
        """
        ejecutar_mock = self.usar_mocks_ws if usar_mock is None else bool(usar_mock)
        lista_remisiones = [str(r.get("remision", "")).strip() for r in (remisiones or []) if r.get("remision")]

        if not lista_remisiones:
            return crear_respuesta_cloudfort(
                success=False,
                message="No hay remisiones válidas para generar el Transporte.",
                data={"transporte": "", "es_error_conexion": False},
                msg_type="E",
            )

        if ejecutar_mock:
            transporte_mock = f"48{datetime.now().strftime('%m%d%H%M')}"
            print(
                f"🧪 [MOCK CloudFort] Transporte generado: {transporte_mock} "
                f"| Folio Báscula: {folio_bascula} | Turno: {turno}"
            )
            return crear_respuesta_cloudfort(
                success=True,
                message=f"[MOCK WS] Transporte creado correctamente: {transporte_mock}",
                data={
                    "transporte": transporte_mock,
                    "folio_bascula": folio_bascula,
                    "turno": turno,
                    "mock": True,
                    "es_error_conexion": False,
                },
                msg_type="S",
            )

        endpoint = "crearTransporte"
        payload = {
            "remisiones": lista_remisiones,
            "centro_expedicion": centro_expedicion,
            "modalidad": modalidad,
            "operador": operador,
            "placas": placas,
            "clase_expedicion": clase_expedicion_f,
            "fecha_checklist": fecha_checklist,
            "turno": turno,
            "folio_bascula": folio_bascula,
        }

        try:
            resp = self._ejecutar_post(endpoint=endpoint, payload_data=payload, timeout=15)
            transporte = (
                resp.get("transporte")
                or (resp.get("data", {}).get("transporte") if isinstance(resp.get("data"), dict) else "")
                or ""
            )
            transporte = str(transporte).strip()
            exito_ws = bool(resp.get("success", bool(transporte))) and bool(transporte)

            if not exito_ws:
                return crear_respuesta_cloudfort(
                    success=False,
                    message=resp.get("message") or "El Web Service no devolvió un Número de Transporte válido.",
                    data={"transporte": "", "es_error_conexion": False},
                    msg_type="E",
                )

            return crear_respuesta_cloudfort(
                success=True,
                message=resp.get("message") or f"Transporte creado: {transporte}",
                data={"transporte": transporte, "folio_bascula": folio_bascula, "es_error_conexion": False},
                msg_type="S",
            )
        except ConnectionError as e_conn:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e_conn),
                data={"transporte": "", "es_error_conexion": True},
                msg_type="E",
            )
        except Exception as e:
            return crear_respuesta_cloudfort(
                success=False,
                message=str(e),
                data={"transporte": "", "es_error_conexion": True},
                msg_type="E",
            )
