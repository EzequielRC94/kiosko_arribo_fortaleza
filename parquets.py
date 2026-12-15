# parquets.py
import sys
import os
import glob
import re
from datetime import datetime
import pandas as pd

if sys.stdout and hasattr(sys.stdout, "reconfigure"): #stdout
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr and hasattr(sys.stderr, "reconfigure"): #stderr
    sys.stderr.reconfigure(encoding="utf-8")


# ==============================================================================
# CONFIGURACIÓN DE ESQUEMAS Y TRANSFORMACIONES POR TRANSACCIÓN
# ==============================================================================

CONFIG_389 = {
    "columna_ancla": "entrega",
    "llaves_dedup": ["entrega", "entrega_pos"], # llave para eliminar duplicados
    "skiprows": 3, # Número de filas a saltar antes de leer encabezados (para zsdmx389)
    "columnas_extra": [
        "material_familia",
        "material_nom_corto",
        "aux_EG",
        "estatus_bascula",
    ],
    "columnas_fijas": [
        "clase_expedicion",        # 1. Ex / Clase de expedición
        "c_exp",                   # 2. Ce. / centro de expedición
        "entrega",                 # 3. Entrega
        "entrega_pos",             # 4. Posición de entrega
        "txt_cabecera",            # 5. Texto cabecera
        "material_cod",            # 6. Material / Código de material
        "mat_descripcion",         # 7. Denominación / Descripción del material
        "ton",                     # 8. Ctd.entr. / Cantidad entrega (ton)
        "gpo_mat",                 # 9. GrM2 / Grupo de material 2 F06 = envasado / F07 = granel
        "clte_solicitante",        # 10. Solic. / Cliente solicitante
        "clte_destinatario",       # 11. Nombre 1 / Nombre del cliente destinatario
        "poblacion_destino",       # 12. Pob. Dest. / Población destino
        "clte_solic_num",          # 13. Número de cliente solicitante
        "clte_dest_num",           # 14. Número de cliente destinatario
        "ruta_id",                 # 15. RutaTransp
        "ej_comercial_nom",        # 16. Vendedor / Ejecutivo comercial
        "modalidad",               # 17. (RETIRADO / ENTREGADO)
        "fecha_creacion_entrega",  # 18. Fe.Creació / Fecha creación entrega
        "hr_creacion_entrega",     # 19. Hr.Creació / Hora creación entrega
        "fecha_cita_entrega",      # 20. Fe.entrega / Fecha cita entrega
        "pedido",                  # 21. Pedido
        "crea_entrega",            # 22. Creador En / Creador de entrega
        "fecha_salida_mercancia",  # 23. Fe.SM real / Fecha salida mercancía real (vacio si no se ha despachado)
        "fch_carga_plan",          # 24. Fecha planeada de carga segun SAP
        "calle",                   # 25. Calle de entrega
        "cod_postal",              # 26. Código postal de entrega
        "region_destino",          # 27. RegionDest / Region Dest.
        "operador_remision",       # 28. Chofer Remisión
        "placas_remision",         # 29. Plac. Rem. / Placas Remisión
        "clase_entrega",           # 30. Clase de entrega
        "transporte",              # 31. Transporte / Nº de transporte
        "fch_crea_transporte",     # 32. Fecha creacion transporte
        "placas_transporte",       # 33. Placas transporte
        "ruta_transporte",         # 34. Ruta transporte
        "nombre_ruta_transporte",  # 35. Nombre de ruta transporte
        "crea_transporte",         # 36. Creador transporte
        "texto_adic_3",            # 37. Texto adic.3
        "estatus_transporte",      # 38. Estatus transporte
        "1_fch_planificacion",     # 39. Fecha planificación transporte real
        "1_hr_planificacion",      # 40. Hora planificación transporte real
        "2_fch_bascula_entrada",   # 41. Fecha registro en báscula
        "2_hr_bascula_entrada",    # 42. Hora registro en báscula
        "3_fch_inicio_carga",      # 43. Fecha inicio de carga
        "3_hr_inicio_carga",       # 44. Hora inicio de carga
        "4_fch_fin_carga",         # 45. Fecha fin de carga
        "4_hr_fin_carga",          # 46. Hora fin de carga
        "texto_adic_1",            # 47. Texto adic.1
        "texto_adic_2",             # 48. Texto adic.2 (Nombre del chofer / operador)
        "texto_adic_4",            # 49. Texto adic.4
    ],
    # Respaldo para archivos previos de 20 columnas del layout anterior de ZSDMX389
    "columnas_fijas_alt": {
        20: [
            "entrega", "entrega_pos", "c_exp", "gpo_mat", "ton",
            "material_cod", "mat_descripcion", "transporte", "placas_remision",
            "operador_remision", "clte_destinatario", "clte_dest_num",
            "clte_solicitante", "clte_solic_num", "poblacion_destino",
            "ruta_id", "modalidad", "clase_expedicion", "clase_entrega",
            "1_fch_planificacion",
        ]
    },
    "cols_int": [
        "aux_EG"
    ],
    "cols_float": [
        "ton"
    ],
    "cols_date": [
        "fecha_creacion_entrega", "fecha_cita_entrega", "fecha_salida_mercancia",
        "fch_carga_plan", "fch_crea_transporte", "1_fch_planificacion",
        "2_fch_bascula_entrada", "3_fch_inicio_carga", "4_fch_fin_carga"
    ],
    "cols_time": [
        "hr_creacion_entrega", "1_hr_planificacion", "2_hr_bascula_entrada",
        "3_hr_inicio_carga", "4_hr_fin_carga"
    ],
}

CONFIG_267 = {
    "columna_ancla": "entrega",
    "llaves_dedup": ["entrega", "entrega_pos"], # llave para eliminar duplicados
    "skiprows": 3, # Número de filas a saltar antes de leer encabezados (para zsdmx267)
    # Orden estático de las 20 columnas del layout /$ZQL_ROBOT en ZSDMX267
    "columnas_fijas": [
        "c_exp",               # 1. PtPlaTrnsp / PtoPlanifTransp
        "entrega",             # 2. Entrega
        "entrega_pos",         # 3. Posición de entrega
        "transporte",          # 4. Transporte / Nº de transporte
        "gasto_transporte",    # 5. Nº porte / Gasto de transporte
        "tarifa_normal",       # 6. Tarif norm / Tarifa normal
        "tarifa_total",        # 7. Neto / Valor neto
        "fch_creacion_gasto",  # 8. Fe.liquid. / Fecha creación gasto
        "gasto_estatus",       # 9. Estatus de flete
        "gasto_oc",            # 10. Doc.compr. / Orden de Compra
        "gasto_ceco",          # 11. Ce.coste / Centro de coste
        "gasto_division",      # 12. División
        "destino_poblacion",   # 13. Pob. Dest.
        "destino_region",      # 14. RegionDest / Region Dest.
        "operador_remision",   # 15. Chofer Remisión
        "placas_remision",     # 16. Plac. Rem. / Placas Remisión
        "4_fch_fin_carga",     # 17. Fe.fin.carg. / Fecha fin de carga
        "4_hr_fin_carga",      # 18. Hr.fin.carg. / Hora fin de carga
        "factura_doc",         # 19. Factura / Doc.facturación
        "factura_valor",       # 20. Neto.1 / Valor Factura / Valor neto.1
        "ruta_id",             # 21. RutaTransp
        "ruta_nombre",         # 22. Nombre de ruta
    ],
    # Respaldo para archivos antiguos de 19 columnas que no tenían 'entrega_pos'
    "columnas_fijas_alt": {
        19: [
            "c_exp", "entrega", "transporte", "gasto_transporte",
            "tarifa_normal", "tarifa_total", "fch_creacion_gasto", "gasto_estatus",
            "gasto_oc", "gasto_ceco", "gasto_division", "destino_poblacion",
            "destino_region", "operador_remision", "placas_remision", "factura_doc",
            "factura_valor", "ruta_id", "ruta_nombre",
        ]
    },
    "cols_int": [],
    "cols_float": [
        "tarifa_normal", "tarifa_total", "factura_valor"
    ],
    "cols_date": [
        "fch_creacion_gasto", "4_fch_fin_carga"
    ],
    "cols_time": [
        "4_hr_fin_carga"
    ],
}

CONFIG_249 = {
    "columna_ancla": "entrega", 
    "llaves_dedup": ["entrega", "pedido_pos"], # llave para eliminar duplicados
    "skiprows": 7, # En ZSDMX249 la fila de encabezados inicia en la fila 7
    "columnas_extra": [
        "material_familia",
        "material_nom_corto",
        "material_subgrupo",
        "material_subfamilia",
        "material_presentacion",
        "1_fch_planificacion",
        "1_hr_planificacion",
        "4_fch_fin_carga",
        "4_hr_fin_carga",
        "5_hr_despacho_exp",
        "modalidad",
        "turno_salida",
        "estatus_carga_tiempo",
    ],
    # Columnas ordenadas del layout /$ZQL_ROBOT en ZSDMX249 (23 columnas)
    "columnas_fijas": [
        "c_exp",                     # 1. PsEx / Centro expedición
        "entrega",                   # 2. Entrega
        "transporte",                # 3. Talón de E / Transporte
        "material_cod",              # 4. Material / Código de material
        "material_nom",              # 5. Denominación / Nombre del material
        "ton",                       # 6. Ctd.entr. / Cantidad entrega (ton)
        "gpo_mat",                   # 7. GrM2 / Grupo de material 2 F06 = envasado / F07 = granel  
        "clte_solicitante",          # 8. Solic. / Cliente solicitante            
        "clte_nombre",               # 9. Nombre 1 / Nombre del cliente
        "clte_destinatario",         # 10. Destinat. / Destinatario
        "clte_nombre_destinatario",  # 11. Nombre Destinatario
        "pedido",                    # 12. Pedido
        "pedido_pos",                # 13. Pos. / Posición de pedido
        "fch_sm_real",               # 14. Fe.SM real / Fecha salida mercancía real
        "ent_crea",                  # 15. Creador En / Creador de entrega
        "ej_comercial",              # 16. Vendedor / Ejecutivo comercial
        "ej_nombre_completo",        # 17. Nombre completo del vendedor
        "peso_neto",                 # 18. Entr Peso / Peso neto
        "peso_bruto",                # 19. Entr Peso.1 / Peso bruto
        "folio_manual",              # 20. Folio Manu / Folio manual
        "factura",                   # 21. Factura
        "fch_creacion_entrega",      # 22. Fe.Creació / Fecha creación entrega
        "fch_cita_entrega",          # 23. Fe.entrega / Fecha cita entrega
    ],

    "cols_int": [],
    "cols_float": ["ton", "peso_neto", "peso_bruto"],
    "cols_date": ["fch_sm_real", "fch_creacion_entrega", "fch_cita_entrega", "1_fch_planificacion", "4_fch_fin_carga"],
    "cols_time": ["1_hr_planificacion", "4_hr_fin_carga", "5_hr_despacho_exp"],
}

CONFIG_VT16 = {
    "columna_ancla": "transporte",
    "llaves_dedup": ["transporte"],
    "skiprows": 2,              # En VT16 los encabezados inician tras saltar la fila de metadatos inicial
    # Columnas ordenadas del layout /$ZQL_ROBOT en VT16 (41 columnas útiles tras descartar vacías)
    "columnas_fijas": [
        "transporte",                  # 1. Transporte
        "status_global",               # 2. G (Estatus global: 1 a 7)
        "c_exp",                       # 3. PTrp (Pto. planificación transporte / Centro exp.)
        "0_fch_creacion_transporte",   # 4. Creado el (Fecha creación transporte)
        "0_hr_creacion_transporte",    # 5. Hora (Hora creación transporte)
        "1_fch_planificacion",         # 6. FinPlanif (Fecha fin planificación)
        "1_hr_planificacion",          # 7. Planif (Hora planificación)
        "2_fch_bascula_entrada",       # 8. FeActReg (Fecha registro en báscula)
        "2_hr_bascula_entrada",        # 9. HoraAcRg (Hora registro en báscula)
        "3_fch_inicio_carga",          # 10. InActCarga (Fecha inicio de carga)
        "3_hr_inicio_carga",           # 11. HrAICg (Hora inicio de carga)
        "4_fch_fin_carga",             # 12. FinActCarg (Fecha fin de carga)
        "4_hr_fin_carga",              # 13. HrAFCg (Hora fin de carga)
        "5_fch_despacho_exp",          # 14. FeActDpExp (Fecha despacho expedición)
        "5_hr_despacho_exp",           # 15. HrADpExp (Hora despacho expedición)
        "6_fch_inicio_transporte",     # 16. InActTrans (Fecha inicio de transporte)
        "6_hr_inicio_transporte",      # 17. HrAITr (Hora inicio de transporte)
        "7_fch_fin_transporte",        # 18. FinActTran (Fecha fin de transporte)
        "7_hr_fin_transporte",         # 19. HrAFTr (Hora fin de transporte)
        "clase_expedicion",            # 20. Ex (Clase de expedición: F1, F2, F7...)
        "clase_exp_denom",             # 21. Denom.cl.exped. (Tolva Neumática, Trailer Plataforma...)
        "transp_num_proveedor",        # 22. AgServTran (Número de transportista / proveedor)
        "transp_nombre",               # 23. Nom.AS (Nombre transportista / CLIENTE RECOGE...)
        "id_track",                    # 24. IDTrackTransp (Identificador de tracking / Placas)
        "signatura",                   # 25. Signatura (Placas del transporte)
        "identif_ext_1",               # 26. Identif.ext.1
        "identif_ext_2",               # 27. Identif.ext.2
        "texto_adic_1",                # 28. Texto adic.1
        "texto_adic_2",                # 29. Texto adic.2 (Nombre del chofer / operador)
        "texto_adic_3",                # 30. Texto adic.3
        "texto_adic_4",                # 31. Texto adic.4
        "modalidad",                   # 32. Suplem.3 (RETIRADO / ENTREGADO)
        "suplem_4",                    # 33. Suplem.4
        "clase_transporte",            # 34. ClTr (Clase de transporte: ZTP1, ZTP2...)
        "clase_transp_desc",           # 35. Cl.transp. (Descripción clase transporte)
        "tmp_tot",                     # 36. TmpTot (Tiempo total)
        "est_gasto",                   # 37. CP / estatus_gasto
        "status_global_desc",          # 38. Den.stat.glob. (Descripción estatus: Fin de transporte...)
        "transporte_autor",            # 39. Autor (Usuario que creó el transporte en SAP)
        "ruta_id",                     # 40. Ruta (Código de ruta SAP)
        "km",                          # 41. Distancia (Kilometraje)
    ],
    "cols_int": [
        "km"
    ],
    "cols_float": [],
    "cols_date": [
        "0_fch_creacion_transporte", "1_fch_planificacion", "2_fch_bascula_entrada",
        "3_fch_inicio_carga", "4_fch_fin_carga", "5_fch_despacho_exp",
        "6_fch_inicio_transporte", "7_fch_fin_transporte"
    ],
    "cols_time": [
        "0_hr_creacion_transporte", "1_hr_planificacion", "2_hr_bascula_entrada",
        "3_hr_inicio_carga", "4_hr_fin_carga", "5_hr_despacho_exp",
        "6_hr_inicio_transporte", "7_hr_fin_transporte"
    ],
} 

CONFIG_FBL4N = {
    "columna_ancla": "documento",
    "llaves_dedup": ["documento"],
    "skiprows": 5,          # Fila encbezados en FBL4N inicia tras saltar 5 filas de metadatos
    "cols_drop": ["St", "fch_pago"],  # Columnas a descartar antes de guardar en parquet
    "columnas_extra": ["4_fch_fin_carga"],  # Columna enriquecida mediante relación con vt16.parquet
    "columnas_fijas": [
        "St",               # 1. Estatus -> NO considerar (eliminar de parquet)
        "documento",        # 2. Documento
        "c_exp",            # 3. Centro
        "fch_documento",    # 4. Fecha documento
        "fch_registro",     # 5. Fecha registro
        "clase_documento",  # 6. Clase documento
        "libro_mayor",      # 7. Libro mayor
        "ceco",             # 8. Centro de costo
        "oc",               # 9. Orden de compra
        "transporte",       # 10. Referencia -> transporte
        "importe",          # 11. Importe
        "moneda",           # 12. Moneda
        "acreedor",         # 13. Acreedor
        "usuario_creacion", # 14. Usuario creación
        "fch_pago",         # 15. Fecha pago -> NO considerar (eliminar de parquet)
    ],

    "cols_int": [],
    "cols_float": ["importe"],
    "cols_date": ["fch_documento", "fch_registro", "4_fch_fin_carga"],
    "cols_time": [],
}

# ==============================================================================
# FUNCIONES AUXILIARES REUTILIZABLES (MOTOR DE PARQUETS)
# ==============================================================================

def obtener_rutas_transaccion(transaccion: str) -> dict:
    """
    Construye dinámicamente las rutas de origen, parquet y memoria_txt
    a partir del número o nombre de transacción (ej. '249', '267', '389_en_proceso', '389_pendientes' o 'zsdmx249').
    """
    cod_tx = str(transaccion).lower().replace("zsdmx", "").strip()

    perfil_usuario = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    carpeta_general = os.path.join(perfil_usuario, "Elementia S. A", "kiosko logistica cem - Documentos")
    anno = str(datetime.now().year)

    # Identificar la carpeta de origen (soporta '389_en_proceso', '389_pendientes', 'zsdmx267', 'vt16', 'fbl4n', etc.)
    if cod_tx.startswith("389_"):
        subtipo_389 = cod_tx.split("389_", 1)[1]
        candidatos_carpeta = [
            os.path.join(carpeta_general, anno, "zsdmx389", subtipo_389),
            os.path.join(carpeta_general, anno, "389", subtipo_389),
            os.path.join(carpeta_general, anno, "zsdmx389"),
        ]
    else:
        candidatos_carpeta = [
            os.path.join(carpeta_general, anno, f"zsdmx{cod_tx}"),
            os.path.join(carpeta_general, anno, str(transaccion).lower()),
            os.path.join(carpeta_general, anno, cod_tx),
        ]

    carpeta_origen = candidatos_carpeta[0]
    for c in candidatos_carpeta:
        if os.path.exists(c):
            carpeta_origen = c
            break

    archivo_parquet = os.path.join(carpeta_general, "bi", "parquet", f"{cod_tx}.parquet")
    archivo_log = os.path.join(carpeta_general, "bi", "memoria_txt", f"{cod_tx}.txt")

    try:
        os.makedirs(os.path.dirname(archivo_parquet), exist_ok=True)
        os.makedirs(os.path.dirname(archivo_log), exist_ok=True)
    except Exception:
        pass

    return {
        "cod_tx": cod_tx,
        "carpeta_general": carpeta_general,
        "carpeta_origen": carpeta_origen,
        "archivo_parquet": archivo_parquet,
        "archivo_log": archivo_log,
    }


def _cargar_memoria_modificacion(archivo_log: str) -> dict:
    """
    Lee el archivo de memoria (formato: 'nombre_archivo|YYYY-MM-DD HH:MM:SS').
    Soporta retrocompatibilidad si una línea solo tenía el nombre del archivo.
    """
    memoria = {}
    if os.path.exists(archivo_log):
        with open(archivo_log, "r", encoding="utf-8") as f:
            for linea in f.read().splitlines():
                linea = linea.strip()
                if not linea:
                    continue
                if "|" in linea:
                    nom, fch_mod = linea.split("|", 1)
                    memoria[nom.strip()] = fch_mod.strip()
                else:
                    memoria[linea] = "SIN_FECHA"
    return memoria


def _guardar_memoria_modificacion(archivo_log: str, memoria: dict):
    """Guarda el diccionario de archivos procesados y su fecha de modificación."""
    with open(archivo_log, "w", encoding="utf-8") as f:
        for nom in sorted(memoria.keys()):
            f.write(f"{nom}|{memoria[nom]}\n")


def _filtrar_columna_ancla(df: pd.DataFrame, col_ancla: str) -> pd.DataFrame:
    """
    Filtra rigurosamente filas donde la columna ancla sea nula, vacía, 'nan', 'none' o 'null'.
    Evita que Power BI rechace relaciones 1 a varios por valores en blanco.
    """
    if not col_ancla or df is None or df.empty:
        return df

    # Buscar coincidencia exacta insensible a mayúsculas
    col_target = None
    for c in df.columns:
        if str(c).strip().lower() == col_ancla.strip().lower():
            col_target = c
            break
    if not col_target:
        for c in df.columns:
            if col_ancla.strip().lower() in str(c).strip().lower():
                col_target = c
                break

    if not col_target or col_target not in df.columns:
        return df

    # 1. Eliminar NaN / Nulls nativos de pandas
    df = df.dropna(subset=[col_target])
    # 2. Eliminar cadenas vacías, espacios, 'nan', 'none', 'null' o 'undefined'
    val_limpio = df[col_target].astype(str).str.strip().str.lower()
    df = df[~val_limpio.isin(["", "nan", "none", "null", "undefined"])].copy()
    return df


def _leer_archivo_sap_flexible(archivo: str, config: dict = None) -> pd.DataFrame | None:
    """
    Lee un archivo descargado de SAP (.csv, .txt, .xls) probando distintos
    delimitadores y codificaciones, limpiando encabezados antes de numerar
    columnas duplicadas para evitar variaciones entre '.1' y '_1'.
    """
    filas_a_saltar = config.get("skiprows", 3) if config else 3
    df_raw = None
    sep_detectado = None
    for sep in ["\t", "|", ";", ","]:
        for enc in ["utf-16", "latin-1", "utf-8"]:
            try:
                df_raw = pd.read_csv(
                    archivo,
                    sep=sep,
                    skiprows=filas_a_saltar,
                    header=None, # No extraemos headers directamente con pandas
                    encoding=enc,
                    dtype=str,
                    quoting=3,
                    on_bad_lines="skip",
                )
                if len(df_raw.columns) > 3 and len(df_raw) > 1:
                    sep_detectado = sep
                    break
            except Exception:
                continue
        if df_raw is not None and len(df_raw.columns) > 3 and len(df_raw) > 1:
            break

    if df_raw is None or df_raw.empty or len(df_raw) < 2:
        return None

    # Extraer la fila de encabezados (fila 0) y limpiar espacios ANTES de deduplicar nombres
    encabezados_raw = df_raw.iloc[0].fillna("").astype(str).str.strip()
    indices_validos = [
        i for i, col in enumerate(encabezados_raw)
        if col and not col.startswith("Unnamed")
    ]
    if not indices_validos:
        return None

    df_temp = df_raw.iloc[1:, indices_validos].copy()
    columnas = pd.Series([encabezados_raw.iloc[i] for i in indices_validos], dtype=str)

    # Numerar columnas duplicadas siempre de forma estática y uniforme con '.1', '.2', etc.
    for dup in columnas[columnas.duplicated()].unique():
        indices = columnas[columnas == dup].index.tolist()
        for idx_count, idx in enumerate(indices):
            if idx_count > 0:
                columnas.iloc[idx] = f"{dup}.{idx_count}"

    df_temp.columns = columnas
    df_temp = df_temp.dropna(how="all").reset_index(drop=True)

    # En archivos SAP delimitados por '|', eliminar filas divisorias ('----') y espacios extra
    if sep_detectado == "|" and not df_temp.empty:
        primera_c = df_temp.iloc[:, 0].fillna("").astype(str).str.strip()
        es_linea_guiones = primera_c.str.match(r"^-+$", na=False)
        df_temp = df_temp[~es_linea_guiones].copy()
        for c in df_temp.columns:
            df_temp[c] = df_temp[c].map(lambda v: v.strip() if isinstance(v, str) else v)
        df_temp = df_temp.reset_index(drop=True)

    return df_temp


def _mover_columna_al_final(df: pd.DataFrame, columna: str = "_archivo_origen") -> pd.DataFrame:
    """Garantiza que la columna indicada (por defecto '_archivo_origen') quede al final del DataFrame."""
    if df is not None and columna in df.columns:
        cols_ordenadas = [c for c in df.columns if c != columna] + [columna]
        return df[cols_ordenadas]
    return df


def _normalizar_serie_transporte(serie: pd.Series) -> pd.Series:
    """
    Estandariza los números de transporte para cruces fiables entre tablas:
    - Retira espacios y sufijos decimales (ej. '.0').
    - Quita ceros no significativos a la izquierda ('0010456' -> '10456').
    - Conserva '0' si el valor original era numérico cero.
    """
    s = serie.fillna("").astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    s_lstrip = s.str.lstrip("0")
    return s_lstrip.mask((s_lstrip == "") & (s != ""), "0")


def relacionar_fbl4n_con_vt16(df_fbl4n: pd.DataFrame = None) -> pd.DataFrame | dict:
    """
    Relaciona la información de FBL4N con 'vt16.parquet' mediante la columna 'transporte'
    y consulta a VT16 por la columna '4_fch_fin_carga'.

    - Si se le proporciona un DataFrame 'df_fbl4n', realiza el cruce en memoria y lo retorna.
    - Si 'df_fbl4n' es None, lee 'fbl4n.parquet', efectúa el cruce con 'vt16.parquet',
      guarda el parquet maestro actualizado y retorna un diccionario con el resultado.
    """
    rutas_vt16 = obtener_rutas_transaccion("vt16")
    archivo_vt16 = rutas_vt16["archivo_parquet"]

    # 1. Validar existencia del parquet de VT16
    if not os.path.exists(archivo_vt16):
        print(f"  [FBL4N <-> VT16] 'vt16.parquet' no existe aun ({archivo_vt16}). Se omite cruce de '4_fch_fin_carga'.")
        if df_fbl4n is not None:
            if "4_fch_fin_carga" not in df_fbl4n.columns:
                df_fbl4n["4_fch_fin_carga"] = None
            return df_fbl4n
        return {"estatus": True, "msg": "vt16.parquet no existe aun; fbl4n sin cambios.", "cruzados": 0}

    # 2. Cargar vt16.parquet
    try:
        df_vt16 = pd.read_parquet(archivo_vt16, engine="fastparquet")
    except Exception:
        df_vt16 = pd.read_parquet(archivo_vt16)

    if "transporte" not in df_vt16.columns or "4_fch_fin_carga" not in df_vt16.columns:
        print("  [FBL4N <-> VT16] 'vt16.parquet' no contiene las columnas esperadas ('transporte', '4_fch_fin_carga').")
        if df_fbl4n is not None:
            if "4_fch_fin_carga" not in df_fbl4n.columns:
                df_fbl4n["4_fch_fin_carga"] = None
            return df_fbl4n
        return {"estatus": False, "msg": "Columnas faltantes en vt16.parquet.", "cruzados": 0}

    # 3. Preparar mapa de 'transporte' -> '4_fch_fin_carga' desde VT16
    df_vt16_sub = df_vt16.dropna(subset=["transporte"]).copy()
    df_vt16_sub["_t_norm"] = _normalizar_serie_transporte(df_vt16_sub["transporte"])
    df_vt16_sub = df_vt16_sub[df_vt16_sub["_t_norm"] != ""]
    # Priorizar registros que tengan fecha valida no nula
    df_vt16_sub = df_vt16_sub.sort_values(by="4_fch_fin_carga", na_position="first").drop_duplicates(
        subset=["_t_norm"], keep="last"
    )
    mapa_fin_carga = dict(zip(df_vt16_sub["_t_norm"], df_vt16_sub["4_fch_fin_carga"]))

    guardar_en_disco = False
    rutas_fbl4n = obtener_rutas_transaccion("fbl4n")
    archivo_fbl4n = rutas_fbl4n["archivo_parquet"]

    if df_fbl4n is None:
        if not os.path.exists(archivo_fbl4n):
            return {"estatus": False, "msg": f"No se encontro 'fbl4n.parquet' en: {archivo_fbl4n}", "cruzados": 0}
        try:
            df_fbl4n = pd.read_parquet(archivo_fbl4n, engine="fastparquet")
        except Exception:
            df_fbl4n = pd.read_parquet(archivo_fbl4n)
        guardar_en_disco = True

    # Retrocompatibilidad si el DataFrame aun tenia 'referencia'
    if "referencia" in df_fbl4n.columns and "transporte" not in df_fbl4n.columns:
        df_fbl4n.rename(columns={"referencia": "transporte"}, inplace=True)

    if "transporte" not in df_fbl4n.columns:
        print("  [FBL4N <-> VT16] 'fbl4n' no contiene la columna 'transporte' para relacionar.")
        if guardar_en_disco:
            return {"estatus": False, "msg": "Columna 'transporte' ausente en fbl4n.", "cruzados": 0}
        return df_fbl4n

    print("  -> [FBL4N <-> VT16] Consultando en vt16.parquet por '4_fch_fin_carga' mediante columna 'transporte'...")
    claves_fbl4n = _normalizar_serie_transporte(df_fbl4n["transporte"])
    fechas_vt16 = claves_fbl4n.map(mapa_fin_carga)

    if "4_fch_fin_carga" in df_fbl4n.columns:
        df_fbl4n["4_fch_fin_carga"] = fechas_vt16.combine_first(df_fbl4n["4_fch_fin_carga"])
    else:
        df_fbl4n["4_fch_fin_carga"] = fechas_vt16

    df_fbl4n["4_fch_fin_carga"] = pd.to_datetime(
        df_fbl4n["4_fch_fin_carga"],
        format="mixed",
        dayfirst=True,
        errors="coerce",
    ).dt.strftime("%Y-%m-%d")

    total_cruzados = int(df_fbl4n["4_fch_fin_carga"].notna().sum())
    print(f"  OK [FBL4N <-> VT16] Cruce completado: {total_cruzados} registros con '4_fch_fin_carga' asignada.")

    if guardar_en_disco:
        print(f"  -> Guardando 'fbl4n.parquet' con fecha fin de carga actualizada...")
        df_fbl4n = _mover_columna_al_final(df_fbl4n, "_archivo_origen")
        df_fbl4n.to_parquet(archivo_fbl4n, engine="fastparquet", index=False)
        return {
            "estatus": True,
            "msg": f"Cruce exitoso con VT16: {total_cruzados} registros con '4_fch_fin_carga'.",
            "cruzados": total_cruzados,
        }

    return df_fbl4n


CONFIG_FBL4N["fn_post_carga"] = relacionar_fbl4n_con_vt16


def _calcular_turno_desde_hora(serie_hora: pd.Series) -> pd.Series:
    """
    Clasifica una serie de horas ('HH:MM:SS') en los 3 turnos operativos:
      - 1er Turno: 00:00 a 06:59
      - 2do Turno: 07:00 a 14:59
      - 3er Turno: 15:00 a 23:59
    """
    horas_dt = pd.to_datetime(
        serie_hora.fillna("").astype(str).str.strip(),
        format="%H:%M:%S",
        errors="coerce",
    )
    hr = horas_dt.dt.hour
    resultado = pd.Series("sin turno", index=serie_hora.index, dtype="object")
    resultado = resultado.mask((hr >= 0) & (hr <= 6), "1er Turno")
    resultado = resultado.mask((hr >= 7) & (hr <= 14), "2do Turno")
    resultado = resultado.mask((hr >= 15) & (hr <= 23), "3er Turno")
    return resultado


def enriquecer_249(df_249: pd.DataFrame = None) -> pd.DataFrame | dict:
    """
    Paso 0 y Cruce de 249.parquet:
    1. Genera 'material_familia': cruza 'material_cod' con CATALOGO_MATERIALES['grupo']
       y usa 'gpo_mat' (F06 = envasado, F07 = granel) como respaldo si no está en el catálogo.
    2. Genera 'material_nom_corto': cruza 'material_cod' con CATALOGO_MATERIALES['desc_nom_corto']
       y usa 'material_nom' como respaldo.
    3. Genera 'material_subgrupo': cruza 'material_cod' con CATALOGO_MATERIALES['subgrupo']
       (cadena vacía si el material no tiene subgrupo configurado).
    4. Genera 'material_subfamilia': cruza 'material_cod' con CATALOGO_MATERIALES['familia']
       (cadena vacía si el material no tiene familia configurada).
    5. Genera 'material_presentacion': cruza 'material_cod' con CATALOGO_MATERIALES['presentacion']
       (cadena vacía si el material no tiene presentación configurada).
    6. Cruza con 'vt16.parquet' mediante 'transporte' para traer:
       '1_fch_planificacion', '1_hr_planificacion', '4_fch_fin_carga', '4_hr_fin_carga',
       '5_hr_despacho_exp', 'modalidad' y calcular 'turno_salida' y 'estatus_carga_tiempo'.
    """
    from catalogos import CATALOGO_MATERIALES

    guardar_en_disco = False
    rutas_249 = obtener_rutas_transaccion("249")
    archivo_249 = rutas_249["archivo_parquet"]

    if df_249 is None:
        if not os.path.exists(archivo_249):
            return {"estatus": False, "msg": f"No se encontró '249.parquet' en: {archivo_249}", "cruzados": 0}
        try:
            df_249 = pd.read_parquet(archivo_249, engine="fastparquet")
        except Exception:
            df_249 = pd.read_parquet(archivo_249)
        guardar_en_disco = True

    if df_249.empty:
        if guardar_en_disco:
            return {"estatus": True, "msg": "249.parquet vacío.", "cruzados": 0}
        return df_249

    # ------------------------------------------------------------------
    # A. PASO 0: COLUMNAS DE CATÁLOGO DE MATERIALES
    #    ('material_familia', 'material_nom_corto', 'material_subgrupo', 'material_subfamilia', 'material_presentacion')
    # ------------------------------------------------------------------
    mapa_grupo = {
        str(k).strip().lstrip("0"): str(v.get("grupo", "")).strip().lower()
        for k, v in CATALOGO_MATERIALES.items()
    }
    mapa_nom_corto = {
        str(k).strip().lstrip("0"): str(v.get("desc_nom_corto", "")).strip()
        for k, v in CATALOGO_MATERIALES.items()
    }
    mapa_subgrupo = {
        str(k).strip().lstrip("0"): str(v.get("subgrupo", "")).strip().lower()
        for k, v in CATALOGO_MATERIALES.items()
    }
    mapa_subfamilia = {
        str(k).strip().lstrip("0"): str(v.get("familia", "")).strip().lower()
        for k, v in CATALOGO_MATERIALES.items()
    }

    mapa_presentacion = {
        str(k).strip().lstrip("0"): str(v.get("presentacion", "")).strip().lower()
        for k, v in CATALOGO_MATERIALES.items()
    }

    cod_norm = (
        _normalizar_serie_transporte(df_249["material_cod"])
        if "material_cod" in df_249.columns
        else pd.Series("", index=df_249.index)
    )
    serie_grupo_catalogo = cod_norm.map(mapa_grupo)
    serie_subgrupo_catalogo = cod_norm.map(mapa_subgrupo)
    serie_subfamilia_catalogo = cod_norm.map(mapa_subfamilia)
    serie_presentacion_catalogo = cod_norm.map(mapa_presentacion)
    
    gpo_raw = (
        df_249["gpo_mat"].fillna("").astype(str).str.strip().str.upper()
        if "gpo_mat" in df_249.columns
        else pd.Series("", index=df_249.index)
    )
    fam_respaldo = gpo_raw.map({"F06": "envasado", "F07": "granel"}).fillna("otro")

    df_249["material_familia"] = serie_grupo_catalogo.where(
        serie_grupo_catalogo.notna() & (serie_grupo_catalogo != ""),
        fam_respaldo,
    ).str.lower()
    df_249["material_subgrupo"] = serie_subgrupo_catalogo.fillna("").astype(str).str.strip().str.lower()
    df_249["material_subfamilia"] = serie_subfamilia_catalogo.fillna("").astype(str).str.strip().str.lower()
    df_249["material_presentacion"] = serie_presentacion_catalogo.fillna("").astype(str).str.strip().str.lower()
    nom_cat = cod_norm.map(mapa_nom_corto)
    nom_respaldo = (
        df_249["material_nom"].fillna("").astype(str).str.strip()
        if "material_nom" in df_249.columns
        else pd.Series("", index=df_249.index)
    )
    df_249["material_nom_corto"] = nom_cat.where(nom_cat.notna() & (nom_cat != ""), nom_respaldo)

    # ------------------------------------------------------------------
    # B. CRUCE CON 'vt16.parquet' MEDIANTE 'transporte' (HORA / TURNO / MODALIDAD)
    # ------------------------------------------------------------------
    rutas_vt16 = obtener_rutas_transaccion("vt16")
    archivo_vt16 = rutas_vt16["archivo_parquet"]
    total_cruzados = 0

    if os.path.exists(archivo_vt16) and "transporte" in df_249.columns:
        try:
            df_vt16 = pd.read_parquet(archivo_vt16, engine="fastparquet")
        except Exception:
            try:
                df_vt16 = pd.read_parquet(archivo_vt16)
            except Exception:
                df_vt16 = pd.DataFrame()

        if not df_vt16.empty and "transporte" in df_vt16.columns:
            df_vt16_sub = df_vt16.dropna(subset=["transporte"]).copy()
            df_vt16_sub["_t_norm"] = _normalizar_serie_transporte(df_vt16_sub["transporte"])
            df_vt16_sub = df_vt16_sub[df_vt16_sub["_t_norm"] != ""]
            if "4_fch_fin_carga" in df_vt16_sub.columns:
                df_vt16_sub = df_vt16_sub.sort_values(by="4_fch_fin_carga", na_position="first")
            df_vt16_sub = df_vt16_sub.drop_duplicates(subset=["_t_norm"], keep="last")

            claves_249 = _normalizar_serie_transporte(df_249["transporte"])

            cols_vt16 = [
                "1_fch_planificacion",
                "1_hr_planificacion",
                "4_fch_fin_carga",
                "4_hr_fin_carga",
                "5_hr_despacho_exp",
                "modalidad",
            ]
            for col_vt in cols_vt16:
                if col_vt in df_vt16_sub.columns:
                    mapa_col = dict(zip(df_vt16_sub["_t_norm"], df_vt16_sub[col_vt]))
                    valores_vt = claves_249.map(mapa_col)
                    if col_vt in df_249.columns:
                        df_249[col_vt] = valores_vt.combine_first(df_249[col_vt])
                    else:
                        df_249[col_vt] = valores_vt
                elif col_vt not in df_249.columns:
                    df_249[col_vt] = None

            # Determinar hora efectiva de salida: prioriza 5_hr_despacho_exp y respalda con 4_hr_fin_carga
            hr_despacho = df_249["5_hr_despacho_exp"] if "5_hr_despacho_exp" in df_249.columns else pd.Series(None, index=df_249.index)
            hr_fin_carga = df_249["4_hr_fin_carga"] if "4_hr_fin_carga" in df_249.columns else pd.Series(None, index=df_249.index)
            hr_efectiva = hr_despacho.where(hr_despacho.notna() & (hr_despacho.astype(str).str.strip() != ""), hr_fin_carga)

            df_249["turno_salida"] = _calcular_turno_desde_hora(hr_efectiva)
            total_cruzados = int((df_249["turno_salida"] != "sin turno").sum())
        else:
            for col_vt in ["1_fch_planificacion", "1_hr_planificacion", "4_fch_fin_carga", "4_hr_fin_carga", "5_hr_despacho_exp", "modalidad"]:
                if col_vt not in df_249.columns:
                    df_249[col_vt] = None
            if "turno_salida" not in df_249.columns:
                df_249["turno_salida"] = "sin turno"
    else:
        for col_vt in ["1_fch_planificacion", "1_hr_planificacion", "4_fch_fin_carga", "4_hr_fin_carga", "5_hr_despacho_exp", "modalidad"]:
            if col_vt not in df_249.columns:
                df_249[col_vt] = None
        if "turno_salida" not in df_249.columns:
            df_249["turno_salida"] = "sin turno"

    # ------------------------------------------------------------------
    # C. ESTATUS PRECALCULADO DE CARGA EN TIEMPO (EN_TIEMPO / REZAGADO / SIN_ARRIBO)
    #    Permite al Dashboard filtrar y sumar directamente sin recalcular fechas
    # ------------------------------------------------------------------
    fch_planif_dt = (
        pd.to_datetime(df_249["1_fch_planificacion"], format="mixed", dayfirst=True, errors="coerce")
        if "1_fch_planificacion" in df_249.columns
        else pd.Series(pd.NaT, index=df_249.index)
    )
    fch_sm_dt = (
        pd.to_datetime(df_249["fch_sm_real"], format="mixed", dayfirst=True, errors="coerce")
        if "fch_sm_real" in df_249.columns
        else pd.Series(pd.NaT, index=df_249.index)
    )

    # Auto-reparación: si un archivo diario 'zsdmx249_YYYYMMDD' quedó guardado con mes/día
    # invertidos (ej. '2026-04-12' en 'zsdmx249_20261204.xls'), restaurar la fecha real YYYY-MM-DD
    if "_archivo_origen" in df_249.columns and "fch_sm_real" in df_249.columns:
        fechas_archivo = df_249["_archivo_origen"].fillna("").astype(str).str.extract(
            r"(\d{4})(\d{2})(\d{2})", expand=True
        )
        if fechas_archivo.notna().all(axis=1).any():
            fch_arch_dt = pd.to_datetime(
                fechas_archivo[0] + "-" + fechas_archivo[1] + "-" + fechas_archivo[2],
                format="%Y-%m-%d",
                errors="coerce",
            )
            mes_dia_invertidos = (
                fch_arch_dt.notna()
                & fch_sm_dt.notna()
                & (fch_sm_dt != fch_arch_dt)
                & (fch_sm_dt.dt.year == fch_arch_dt.dt.year)
                & (fch_sm_dt.dt.month == fch_arch_dt.dt.day)
                & (fch_sm_dt.dt.day == fch_arch_dt.dt.month)
            )
            if mes_dia_invertidos.any():
                fch_sm_dt = fch_sm_dt.mask(mes_dia_invertidos, fch_arch_dt)

    df_249["1_fch_planificacion"] = fch_planif_dt.dt.strftime("%Y-%m-%d").fillna("")
    if "fch_sm_real" in df_249.columns:
        df_249["fch_sm_real"] = fch_sm_dt.dt.strftime("%Y-%m-%d").fillna("")

    estatus_carga = pd.Series("SIN_ARRIBO", index=df_249.index, dtype="object")
    tiene_ambas = fch_planif_dt.notna() & fch_sm_dt.notna()
    estatus_carga = estatus_carga.mask(tiene_ambas & (fch_sm_dt <= fch_planif_dt), "EN_TIEMPO")
    estatus_carga = estatus_carga.mask(tiene_ambas & (fch_sm_dt > fch_planif_dt), "REZAGADO")
    df_249["estatus_carga_tiempo"] = estatus_carga

    if guardar_en_disco:
        df_249 = _mover_columna_al_final(df_249, "_archivo_origen")
        df_249.to_parquet(archivo_249, engine="fastparquet", index=False)
        return {
            "estatus": True,
            "msg": f"249.parquet enriquecido ('material_familia' y cruce VT16: {total_cruzados} con turno).",
            "cruzados": total_cruzados,
        }

    return df_249


CONFIG_249["fn_post_carga"] = enriquecer_249


def actualizar_parquet_transaccion(transaccion: str, config: dict = None) -> dict:
    """
    Motor genérico para actualizar el Parquet de cualquier transacción SAP ('249', '267', '389', etc.).
    - Valida la fecha de última modificación de cada archivo en la carpeta de la transacción.
    - Si la fecha de modificación no ha cambiado, NO vuelve a cargar el archivo.
    - Si el archivo es nuevo o fue actualizado, reemplaza sus datos previos en el Parquet maestro.
    """
    try:
        rutas = obtener_rutas_transaccion(transaccion)
        cod_tx = rutas["cod_tx"]
        carpeta_origen = rutas["carpeta_origen"]
        archivo_parquet = rutas["archivo_parquet"]
        archivo_log = rutas["archivo_log"]

        if not os.path.exists(carpeta_origen):
            return {"estatus": False, "msg": f"La carpeta de origen no existe: {carpeta_origen}"}

        # ==========================================
        # 1. MEMORIA POR FECHA DE MODIFICACIÓN
        # ==========================================
        memoria = _cargar_memoria_modificacion(archivo_log)

        patrones = [
            os.path.join(carpeta_origen, "*.csv"),
            os.path.join(carpeta_origen, "*.txt"),
            os.path.join(carpeta_origen, "*.xls"),
        ]
        todos_los_archivos = []
        for patron in patrones:
            todos_los_archivos.extend(glob.glob(patron))

        archivos_a_procesar = []
        for archivo in sorted(set(todos_los_archivos)):
            nom_base = os.path.basename(archivo)
            mtime_str = datetime.fromtimestamp(os.path.getmtime(archivo)).strftime("%Y-%m-%d %H:%M:%S")

            # Solo procesamos si el archivo no está en memoria o si su fecha de modificación cambió
            if memoria.get(nom_base) != mtime_str:
                archivos_a_procesar.append((archivo, nom_base, mtime_str))

        if not archivos_a_procesar:
            print(f"ℹ️ No hay archivos nuevos ni modificados. El Parquet {cod_tx} ya está actualizado.")
            return {"estatus": True, "msg": "Sin archivos pendientes por actualizar.", "procesados": 0}

        print(f"📦 [Parquet {cod_tx}] Se detectaron {len(archivos_a_procesar)} archivo(s) nuevo(s) o modificado(s)...")

        # ==========================================
        # 2. LECTURA Y LIMPIEZA DE ARCHIVOS NUEVOS/MODIFICADOS
        # ==========================================
        config = config or {}
        columnas_fijas = config.get("columnas_fijas")
        columna_ancla = config.get("columna_ancla")
        llaves_dedup = config.get("llaves_dedup", [])

        nuevos_dfs = []
        nombres_actualizados = {}

        for ruta_arch, nom_base, mtime_str in archivos_a_procesar:
            print(f"  -> Leyendo: {nom_base} (Modificado: {mtime_str})")
            df_temp = _leer_archivo_sap_flexible(ruta_arch, config=config)

            if df_temp is None or df_temp.empty:
                print(f"⚠️ No se pudo parsear adecuadamente: {nom_base}")
                continue

            # print(f"  -> Columnas en {nom_base} ({len(df_temp.columns)}): {list(df_temp.columns)}")

            # 1. Asignar nombres configurados en orden posicional (sin diccionarios)
            if columnas_fijas:
                if len(df_temp.columns) == len(columnas_fijas):
                    df_temp.columns = list(columnas_fijas)
                elif "columnas_fijas_alt" in config and len(df_temp.columns) in config["columnas_fijas_alt"]:
                    alt_cols = config["columnas_fijas_alt"][len(df_temp.columns)]
                    df_temp.columns = list(alt_cols)
                    # Completar columnas faltantes con None para mantener homogeneidad
                    for col_faltante in columnas_fijas:
                        if col_faltante not in df_temp.columns:
                            df_temp[col_faltante] = None
                else:
                    print(
                        f"⚠️ Advertencia en {nom_base}: tiene {len(df_temp.columns)} columnas, "
                        f"pero 'columnas_fijas' define {len(columnas_fijas)}. "
                        f"Se conservan nombres originales."
                    )

            # Retrocompatibilidad: estandarizar columna 'referencia' a 'transporte'
            if "referencia" in df_temp.columns and "transporte" not in df_temp.columns:
                df_temp.rename(columns={"referencia": "transporte"}, inplace=True)

            # 2. Filtrado estricto por columna ancla o primera columna para omitir subtotales/filas vacías
            if columna_ancla:
                df_temp = _filtrar_columna_ancla(df_temp, columna_ancla)
                if df_temp.empty:
                    print(f"⚠️ {nom_base}: sin registros válidos en columna ancla '{columna_ancla}'. Se omite.")
                    continue
            else:
                primera_col = df_temp.columns[0]
                df_temp = df_temp.dropna(subset=[primera_col])
                val_p = df_temp[primera_col].astype(str).str.strip().str.lower()
                df_temp = df_temp[~val_p.isin(["", "nan", "none", "null"])].copy()

            # Guardamos trazabilidad del archivo origen para poder reemplazarlo limpiamente si se re-descarga
            df_temp["_archivo_origen"] = nom_base

            nuevos_dfs.append(df_temp)
            nombres_actualizados[nom_base] = mtime_str

        if not nuevos_dfs:
            return {"estatus": False, "msg": f"No se extrajeron registros válidos para la transacción {cod_tx}."}

        # ==========================================
        # 3. CARGA DE HISTORIAL MAESTRO Y REEMPLAZO DE ARCHIVOS MODIFICADOS
        # ==========================================
        lista_dataframes = []
        if os.path.exists(archivo_parquet):
            print(f"🔄 Cargando Parquet maestro existente ({cod_tx}.parquet)...")
            try:
                df_master = pd.read_parquet(archivo_parquet, engine="fastparquet")
                if "_archivo_origen" in df_master.columns:
                    # Quitamos del maestro los registros viejos de los archivos que acabamos de volver a leer
                    df_master = df_master[~df_master["_archivo_origen"].isin(nombres_actualizados.keys())]
                # Retrocompatibilidad: estandarizar columna 'referencia' a 'transporte'
                if "referencia" in df_master.columns and "transporte" not in df_master.columns:
                    df_master.rename(columns={"referencia": "transporte"}, inplace=True)
                if columnas_fijas:
                    cols_extra = config.get("columnas_extra", [])
                    cols_permitidas = [
                        c for c in list(columnas_fijas) + list(cols_extra) + ["_archivo_origen"]
                        if c in df_master.columns
                    ]
                    df_master = df_master[cols_permitidas]
                if columna_ancla:
                    df_master = _filtrar_columna_ancla(df_master, columna_ancla)
                lista_dataframes.append(df_master)
            except Exception as e_pq:
                print(f"⚠️ Error al leer Parquet maestro (se reconstruirá): {e_pq}")

        lista_dataframes.extend(nuevos_dfs)

        # ==========================================
        # 4. CONSOLIDACIÓN Y TIPIFICACIÓN
        # ==========================================
        print("🔗 Consolidando registros...")
        df_final = pd.concat(lista_dataframes, ignore_index=True)

        # Asegurar únicamente las columnas esperadas (descartando cualquier columna huérfana de parquets viejos)
        if columnas_fijas:
            cols_extra = config.get("columnas_extra", [])
            cols_finales = [
                c for c in list(columnas_fijas) + list(cols_extra) + ["_archivo_origen"]
                if c in df_final.columns
            ]
            df_final = df_final[cols_finales]

        # Eliminar columnas explícitamente descartadas (ej. en FBL4N 'St', 'fch_pago')
        for c_drop in config.get("cols_drop", []):
            if c_drop in df_final.columns:
                df_final = df_final.drop(columns=[c_drop])

        # Filtrado de garantía de la columna ancla en df_final (elimina cualquier blanco/nulo restante)
        if columna_ancla:
            filas_antes = len(df_final)
            df_final = _filtrar_columna_ancla(df_final, columna_ancla)
            filas_despues = len(df_final)
            if filas_antes != filas_despues:
                print(f"🧹 Se purgaron {filas_antes - filas_despues} fila(s) con '{columna_ancla}' vacía o nula.")

        if llaves_dedup:
            llaves_presentes = [c for c in llaves_dedup if c in df_final.columns]
            if llaves_presentes:
                df_final = df_final.drop_duplicates(subset=llaves_presentes, keep="last")

        # Hook de post-procesamiento tras cargar y consolidar archivos (ej. relacionar FBL4N con VT16)
        fn_post = config.get("fn_post_carga")
        if callable(fn_post):
            df_final = fn_post(df_final)

        # Int64
        for col in config.get("cols_int", []):
            if col in df_final.columns:
                df_final[col] = pd.to_numeric(df_final[col], errors="coerce").round().astype("Int64")

        # Float
        for col in config.get("cols_float", []):
            if col in df_final.columns:
                df_final[col] = pd.to_numeric(
                    df_final[col].astype(str).str.replace(",", "").str.strip(),
                    errors="coerce",
                )

        # Date (YYYY-MM-DD)
        for col in config.get("cols_date", []):
            if col in df_final.columns:
                df_final[col] = pd.to_datetime(
                    df_final[col],
                    format="mixed",
                    dayfirst=True,
                    errors="coerce",
                ).dt.strftime("%Y-%m-%d")

        # Time (HH:MM:SS)
        for col in config.get("cols_time", []):
            if col in df_final.columns:
                df_final[col] = pd.to_datetime(
                    df_final[col].astype(str).str.strip(),
                    format="%H:%M:%S",
                    errors="coerce",
                ).dt.strftime("%H:%M:%S")

        # ==========================================
        # 5. GUARDADO FINAL Y ACTUALIZACIÓN DE MEMORIA
        # ==========================================
        df_final = _mover_columna_al_final(df_final, "_archivo_origen")
        print(f"💾 Escribiendo Parquet maestro en: {archivo_parquet}...")
        df_final.to_parquet(archivo_parquet, engine="fastparquet", index=False)

        memoria.update(nombres_actualizados)
        _guardar_memoria_modificacion(archivo_log, memoria)

        print(f"✅ Parquet {cod_tx} actualizado con éxito ({len(nombres_actualizados)} archivo(s), {len(df_final)} filas totales).")
        return {
            "estatus": True,
            "msg": f"Se procesaron {len(nombres_actualizados)} archivo(s). Total filas: {len(df_final)}.",
            "procesados": len(nombres_actualizados),
        }

    except Exception as e:
        print(f"❌ Error durante la generación del Parquet ({transaccion}): {e}")
        return {"estatus": False, "msg": str(e)}


def normalizar_estatus_bascula_tablero(texto_estatus: str = "", aux_eg: int = 0) -> str:
    """
    Determina y normaliza la etiqueta de estatus operativo para 'estatus_bascula'
    y el tablero de sala de espera usando CATALOGO_ESTATUS_BASCULA:
      - aux_EG >= 2 prevalece sobre textos previos ('01 llamado' / '01 EN ESPERA'):
          2 -> '02_Ingresando...'
          3 -> '03_Cargando...'
          4 -> '04_Cargado'
          5 -> '05_Despachado'
      - aux_EG < 2:
          si texto_estatus indica llamado -> '01_02_Llamado'
          si texto_estatus indica etapas posteriores -> etiqueta correspondiente
          en caso contrario -> '01_En Espera'
    """
    from catalogos import CATALOGO_ESTATUS_BASCULA, MAPA_AUX_EG_ESTATUS_TABLERO

    try:
        aux_eg_entero = 0 if aux_eg is None or pd.isna(aux_eg) else int(aux_eg)
    except (TypeError, ValueError):
        aux_eg_entero = 0

    if aux_eg_entero >= 2:
        return MAPA_AUX_EG_ESTATUS_TABLERO.get(
            aux_eg_entero,
            CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto_tablero"],
        )

    texto_limpio = "" if texto_estatus is None or pd.isna(texto_estatus) else str(texto_estatus).strip()
    texto_lower = texto_limpio.lower()

    if not texto_limpio or texto_limpio.upper() == "X" or texto_lower in ("nan", "none", "null", "nat"):
        return CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto_tablero"]

    if "llamado" in texto_lower or texto_lower.startswith("01_02"):
        return CATALOGO_ESTATUS_BASCULA["estatus_1_2"]["texto_tablero"]
    if "cargado" in texto_lower or texto_lower.startswith("04_") or texto_lower.startswith("04 "):
        return CATALOGO_ESTATUS_BASCULA["estatus_4"]["texto_tablero"]
    if "cargando" in texto_lower or texto_lower.startswith("03_") or texto_lower.startswith("03 "):
        return CATALOGO_ESTATUS_BASCULA["estatus_3"]["texto_tablero"]
    if "ingresando" in texto_lower or texto_lower.startswith("02_") or texto_lower.startswith("02 "):
        return CATALOGO_ESTATUS_BASCULA["estatus_2"]["texto_tablero"]
    if "despachado" in texto_lower or texto_lower.startswith("05_") or texto_lower.startswith("05 "):
        return CATALOGO_ESTATUS_BASCULA["estatus_5"]["texto_tablero"]

    return CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto_tablero"]


def enriquecer_389(df_389: pd.DataFrame) -> pd.DataFrame:
    """
    Enriquece el DataFrame de ZSDMX389 con CATALOGO_MATERIALES, calcula 'aux_EG'
    y genera 'estatus_bascula' normalizado desde CATALOGO_ESTATUS_BASCULA:
    1. Genera 'material_familia': cruza 'material_cod' con CATALOGO_MATERIALES['grupo']
       y usa 'gpo_mat' (F06 = envasado, F07 = granel) como respaldo.
    2. Genera 'material_nom_corto': cruza 'material_cod' con CATALOGO_MATERIALES['desc_nom_corto']
       y usa 'mat_descripcion' como respaldo.
    3. Genera 'aux_EG' (Auxiliar Estatus Global, entero 0-4) a partir de las fechas:
       - 1_fch_planificacion (sin datos) -> 0
       - 1_fch_planificacion (con datos) -> 1
       - 2_fch_bascula_entrada (con datos) -> 2
       - 3_fch_inicio_carga (con datos) -> 3
       - 4_fch_fin_carga (con datos) -> 4
    4. Genera 'estatus_bascula' combinando 'texto_adic_3' y 'aux_EG' con las
       etiquetas oficiales de CATALOGO_ESTATUS_BASCULA para tablero.
    """
    if df_389 is None or df_389.empty:
        return df_389

    from catalogos import CATALOGO_MATERIALES

    mapa_grupo = {
        str(k).strip().lstrip("0"): str(v.get("grupo", "")).strip().lower()
        for k, v in CATALOGO_MATERIALES.items()
    }
    mapa_nom_corto = {
        str(k).strip().lstrip("0"): str(v.get("desc_nom_corto", "")).strip()
        for k, v in CATALOGO_MATERIALES.items()
    }

    cod_norm = (
        _normalizar_serie_transporte(df_389["material_cod"])
        if "material_cod" in df_389.columns
        else pd.Series("", index=df_389.index)
    )
    fam_cat = cod_norm.map(mapa_grupo)

    gpo_raw = (
        df_389["gpo_mat"].fillna("").astype(str).str.strip().str.upper()
        if "gpo_mat" in df_389.columns
        else pd.Series("", index=df_389.index)
    )
    fam_respaldo = gpo_raw.map({"F06": "envasado", "F07": "granel"}).fillna("granel")
    df_389["material_familia"] = fam_cat.where(fam_cat.notna() & (fam_cat != ""), fam_respaldo).str.lower()

    nom_cat = cod_norm.map(mapa_nom_corto)
    nom_respaldo = (
        df_389["mat_descripcion"].fillna("").astype(str).str.strip()
        if "mat_descripcion" in df_389.columns
        else pd.Series("", index=df_389.index)
    )
    df_389["material_nom_corto"] = nom_cat.where(nom_cat.notna() & (nom_cat != ""), nom_respaldo)

    # Auxiliar Estatus Global (aux_EG): 0=Sin planificar, 1=Planificado, 2=Báscula, 3=Inicio Carga, 4=Fin Carga
    def _tiene_fecha(col_nombre: str) -> pd.Series:
        if col_nombre not in df_389.columns:
            return pd.Series(False, index=df_389.index)
        s = df_389[col_nombre].fillna("").astype(str).str.strip()
        invalidos = s.str.lower().isin(["", "nan", "none", "null", "nat", "00.00.0000", "0000-00-00", "00/00/0000"])
        parsed = pd.to_datetime(s.where(~invalidos, None), format="mixed", dayfirst=True, errors="coerce")
        return parsed.notna()

    aux_eg = pd.Series(0, index=df_389.index, dtype="Int64")
    aux_eg = aux_eg.mask(_tiene_fecha("1_fch_planificacion"), 1)
    aux_eg = aux_eg.mask(_tiene_fecha("2_fch_bascula_entrada"), 2)
    aux_eg = aux_eg.mask(_tiene_fecha("3_fch_inicio_carga"), 3)
    aux_eg = aux_eg.mask(_tiene_fecha("4_fch_fin_carga"), 4)
    df_389["aux_EG"] = aux_eg

    serie_texto_adic_3 = (
        df_389["texto_adic_3"].fillna("").astype(str)
        if "texto_adic_3" in df_389.columns
        else pd.Series("", index=df_389.index)
    )
    df_389["estatus_bascula"] = [
        normalizar_estatus_bascula_tablero(texto_estatus=texto_valor, aux_eg=aux_valor)
        for texto_valor, aux_valor in zip(serie_texto_adic_3.tolist(), aux_eg.tolist())
    ]

    return df_389


CONFIG_389["fn_post_carga"] = enriquecer_389


def _actualizar_parquet_389_subtipo(
    tipo_archivo: str,
    ruta_base_drive: str = None,
    config: dict = None,
    forzar: bool = False,
) -> dict:
    """
    Lee el último archivo descargado en la subcarpeta 'zsdmx389/{tipo_archivo}'
    (tomando como referencia leer_zsdmx389_local de manager_arribos.py)
    y genera el Parquet de fotografía actual ('389_en_proceso.parquet' o '389_pendientes.parquet')
    aplicando el esquema y tipificación de CONFIG_389.
    """
    config = config or CONFIG_389
    cod_tx = f"389_{tipo_archivo}"
    rutas = obtener_rutas_transaccion(cod_tx)
    archivo_parquet = rutas["archivo_parquet"]
    archivo_log = rutas["archivo_log"]

    if ruta_base_drive:
        carpeta_origen = os.path.join(ruta_base_drive, "zsdmx389", tipo_archivo)
    else:
        carpeta_origen = rutas["carpeta_origen"]

    if not os.path.exists(carpeta_origen):
        return {
            "estatus": False,
            "msg": f"La carpeta de origen no existe: {carpeta_origen}",
            "archivo_parquet": archivo_parquet,
            "procesados": 0,
        }

    # 1. Buscar el último archivo descargado en la carpeta 389/{tipo_archivo}
    patrones_especificos = [
        os.path.join(carpeta_origen, f"ZSDMX389_{tipo_archivo}_*.csv"),
        os.path.join(carpeta_origen, f"ZSDMX389_{tipo_archivo}_*.xls"),
        os.path.join(carpeta_origen, f"ZSDMX389_{tipo_archivo}_*.txt"),
    ]
    archivos = []
    for p in patrones_especificos:
        archivos.extend(glob.glob(p))

    if not archivos:
        for ext in ("*.csv", "*.xls", "*.txt"):
            archivos.extend(glob.glob(os.path.join(carpeta_origen, ext)))

    if not archivos:
        return {
            "estatus": False,
            "msg": f"No se encontraron archivos en: {carpeta_origen}",
            "archivo_parquet": archivo_parquet,
            "procesados": 0,
        }

    archivo_reciente = max(set(archivos), key=os.path.getmtime)
    nom_base = os.path.basename(archivo_reciente)
    mtime_str = datetime.fromtimestamp(os.path.getmtime(archivo_reciente)).strftime("%Y-%m-%d %H:%M:%S")

    memoria = _cargar_memoria_modificacion(archivo_log)
    esquema_valido = False
    if not forzar and os.path.exists(archivo_parquet) and memoria.get(nom_base) == mtime_str:
        try:
            df_chk = pd.read_parquet(archivo_parquet, engine="fastparquet")
            col_ancla_cfg = config.get("columna_ancla", "entrega")
            esquema_valido = {col_ancla_cfg, "ton", "c_exp"}.issubset(set(df_chk.columns))
        except Exception:
            esquema_valido = False

    if esquema_valido:
        print(f"ℹ️ [Parquet {cod_tx}] Sin cambios en el último archivo ({nom_base}). Parquet vigente.")
        return {
            "estatus": True,
            "msg": f"Parquet {cod_tx} ya está actualizado con {nom_base}.",
            "archivo_parquet": archivo_parquet,
            "procesados": 0,
        }

    print(f"📦 [Parquet {cod_tx}] Procesando último archivo descargado: {nom_base} (Modificado: {mtime_str})...")
    df_temp = _leer_archivo_sap_flexible(archivo_reciente, config=config)

    columnas_fijas = config.get("columnas_fijas", [])
    columna_ancla = config.get("columna_ancla", "entrega")
    llaves_dedup = config.get("llaves_dedup", ["entrega", "entrega_pos"])
    cols_extra = config.get("columnas_extra", [])

    if df_temp is None or df_temp.empty:
        # Si el reporte en_proceso o pendientes viene vacío, generar parquet vacío con el esquema de CONFIG_389
        df_vacio = pd.DataFrame(columns=list(columnas_fijas) + list(cols_extra) + ["_archivo_origen"])
        df_vacio.to_parquet(archivo_parquet, engine="fastparquet", index=False)
        _guardar_memoria_modificacion(archivo_log, {nom_base: mtime_str})
        return {
            "estatus": True,
            "msg": f"Archivo {nom_base} sin registros. Parquet {cod_tx} guardado vacío.",
            "archivo_parquet": archivo_parquet,
            "procesados": 1,
        }

    # 2. Asignar columnas fijas según CONFIG_389
    if columnas_fijas:
        if len(df_temp.columns) == len(columnas_fijas):
            df_temp.columns = list(columnas_fijas)
        elif "columnas_fijas_alt" in config and len(df_temp.columns) in config["columnas_fijas_alt"]:
            alt_cols = config["columnas_fijas_alt"][len(df_temp.columns)]
            df_temp.columns = list(alt_cols)
            for col_faltante in columnas_fijas:
                if col_faltante not in df_temp.columns:
                    df_temp[col_faltante] = None
        elif len(df_temp.columns) == len(columnas_fijas) - 1 and "txt_cabecera" in columnas_fijas:
            # Si SAP exportó 45 columnas y la lista tiene 46 o viceversa, alinear posicionalmente
            cols_recortadas = [c for c in columnas_fijas if c != "txt_cabecera"]
            if len(df_temp.columns) == len(cols_recortadas):
                df_temp.columns = cols_recortadas
                df_temp["txt_cabecera"] = None
        else:
            print(
                f"⚠️ Advertencia en {nom_base}: tiene {len(df_temp.columns)} columnas, "
                f"pero CONFIG_389 define {len(columnas_fijas)}."
            )

    # 3. Filtrar por columna ancla ('entrega') y limpiar sufijos '.0' (como en leer_zsdmx389_local)
    if columna_ancla:
        df_temp = _filtrar_columna_ancla(df_temp, columna_ancla)

    for col_limpiar in ["entrega", "entrega_pos", "material_cod", "transporte", "clte_solic_num", "clte_dest_num", "pedido"]:
        if col_limpiar in df_temp.columns:
            df_temp[col_limpiar] = (
                df_temp[col_limpiar]
                .fillna("")
                .astype(str)
                .str.replace(r"\.0$", "", regex=True)
                .str.strip()
            )

    # 4. Deduplicar por entrega y entrega_pos conservando el último registro
    if llaves_dedup:
        llaves_presentes = [c for c in llaves_dedup if c in df_temp.columns]
        if llaves_presentes:
            df_temp = df_temp.drop_duplicates(subset=llaves_presentes, keep="last").copy()

    df_temp["_archivo_origen"] = nom_base

    # 5. Enriquecimiento (fn_post_carga -> enriquecer_389)
    fn_post = config.get("fn_post_carga")
    if callable(fn_post):
        df_temp = fn_post(df_temp)

    # 6. Tipificación según CONFIG_389 (cols_int, cols_float, cols_date, cols_time)
    for col in config.get("cols_int", []):
        if col in df_temp.columns:
            df_temp[col] = pd.to_numeric(df_temp[col], errors="coerce").round().astype("Int64")

    for col in config.get("cols_float", []):
        if col in df_temp.columns:
            df_temp[col] = pd.to_numeric(
                df_temp[col].astype(str).str.replace(",", "").str.strip(),
                errors="coerce",
            )

    for col in config.get("cols_date", []):
        if col in df_temp.columns:
            df_temp[col] = pd.to_datetime(
                df_temp[col],
                format="mixed",
                dayfirst=True,
                errors="coerce",
            ).dt.strftime("%Y-%m-%d")

    for col in config.get("cols_time", []):
        if col in df_temp.columns:
            df_temp[col] = pd.to_datetime(
                df_temp[col].astype(str).str.strip(),
                format="%H:%M:%S",
                errors="coerce",
            ).dt.strftime("%H:%M:%S")

    if columnas_fijas:
        cols_finales = [
            c for c in list(columnas_fijas) + list(cols_extra) + ["_archivo_origen"]
            if c in df_temp.columns
        ]
        df_temp = df_temp[cols_finales]

    # 7. Guardar Parquet de fotografía actual y actualizar memoria
    df_temp = _mover_columna_al_final(df_temp, "_archivo_origen")
    df_temp.to_parquet(archivo_parquet, engine="fastparquet", index=False)
    _guardar_memoria_modificacion(archivo_log, {nom_base: mtime_str})

    print(f"✅ Parquet {cod_tx}.parquet actualizado con éxito ({len(df_temp)} filas desde {nom_base}).")
    return {
        "estatus": True,
        "msg": f"{cod_tx}.parquet actualizado ({len(df_temp)} filas desde {nom_base}).",
        "archivo_parquet": archivo_parquet,
        "procesados": 1,
        "filas": len(df_temp),
    }


def actualizar_parquet_zsdmx389(
    ruta_base_drive: str = None,
    tipo_archivo: str = "ambos",
    forzar: bool = False,
) -> dict:
    """
    Crea y actualiza '389_en_proceso.parquet' y '389_pendientes.parquet'
    usando el catálogo CONFIG_389 y tomando el último archivo descargado en cada subcarpeta de zsdmx389.
    """
    tipos = ["en_proceso", "pendientes"] if tipo_archivo == "ambos" else [tipo_archivo]
    resultados = {}
    mensajes = []
    exito_al_menos_uno = False

    for t in tipos:
        res_t = _actualizar_parquet_389_subtipo(
            tipo_archivo=t,
            ruta_base_drive=ruta_base_drive,
            config=CONFIG_389,
            forzar=forzar,
        )
        resultados[t] = res_t
        if res_t.get("estatus", False):
            exito_al_menos_uno = True
        mensajes.append(f"{t}: {res_t.get('msg', '')}")

    return {
        "estatus": exito_al_menos_uno,
        "msg": " | ".join(mensajes),
        "detalles": resultados,
    }


actualizar_parquet_389 = actualizar_parquet_zsdmx389


def obtener_df_389(
    tipo_archivo: str = "en_proceso",
    codigos_planta: list = None,
    ruta_base_drive: str = None,
) -> pd.DataFrame:
    """
    Lee '389_en_proceso.parquet' (o '389_pendientes.parquet') y filtra opcionalmente
    por los códigos de centro de expedición de la planta activa.
    """
    cod_tx = f"389_{tipo_archivo}"
    rutas_389 = obtener_rutas_transaccion(cod_tx)
    archivo_389 = rutas_389["archivo_parquet"]

    if not os.path.exists(archivo_389):
        _actualizar_parquet_389_subtipo(tipo_archivo=tipo_archivo, ruta_base_drive=ruta_base_drive)

    if not os.path.exists(archivo_389):
        return pd.DataFrame()

    try:
        df = pd.read_parquet(archivo_389, engine="fastparquet")
    except Exception:
        try:
            df = pd.read_parquet(archivo_389)
        except Exception as e:
            print(f"⚠️ Error leyendo {cod_tx}.parquet: {e}")
            return pd.DataFrame()

    if df.empty:
        return df

    if not {"material_familia", "material_nom_corto", "aux_EG", "estatus_bascula"}.issubset(set(df.columns)):
        df = enriquecer_389(df)

    df["ton"] = (
        pd.to_numeric(df["ton"], errors="coerce").fillna(0.0)
        if "ton" in df.columns
        else pd.Series(0.0, index=df.index)
    )
    df["c_exp"] = (
        df["c_exp"].fillna("").astype(str).str.strip().str.upper()
        if "c_exp" in df.columns
        else pd.Series("", index=df.index)
    )

    if codigos_planta:
        cods_upper = [str(c).strip().upper() for c in codigos_planta if str(c).strip()]
        if cods_upper:
            df = df[df["c_exp"].isin(cods_upper)].copy()

    return df.reset_index(drop=True)


def obtener_tablero_389_en_proceso(
    codigos_planta: list = None,
    ruta_base_drive: str = None,
) -> list:
    """
    Lee '389_en_proceso.parquet' y estructura la lista de remisiones en proceso
    y sus estatus para poblar las vistas y el tablero de gui_bascula.py
    (homologando la lógica que antes vivía en leer_zsdmx389_local de manager_arribos.py).
    """
    import re
    from catalogos import (
        CATALOGO_MATERIALES,
        CATALOGO_ESTATUS_BASCULA,
        MAPA_AUX_EG_ESTATUS,
    )

    # Sincronizar si el archivo CSV en_proceso cambió en disco (ej. nuevo arribo local)
    _actualizar_parquet_389_subtipo(tipo_archivo="en_proceso", ruta_base_drive=ruta_base_drive)

    df = obtener_df_389(
        tipo_archivo="en_proceso",
        codigos_planta=codigos_planta,
        ruta_base_drive=ruta_base_drive,
    )
    if df is None or df.empty or "entrega" not in df.columns:
        return []

    def limpiar_operador(texto):
        if not texto or str(texto).strip().lower() in ("nan", "none", "null"):
            return "POR ASIGNAR"
        t = re.sub(r"[^A-Za-zÁÉÍÓÚáéíóúÑñ\s]", "", str(texto))
        t = re.sub(r"\s+", " ", t).strip().upper()
        return t if t else "POR ASIGNAR"

    def _val_str(val) -> str:
        if val is None or pd.isna(val):
            return ""
        s = str(val).strip()
        return "" if s.lower() in ("nan", "none", "null", "nat") else s

    lista_tablero = []
    grouped = df.groupby("entrega", sort=False)

    for entrega, group in grouped:
        row_cab = group.iloc[0]
        c_exp = _val_str(row_cab.get("c_exp", "")).upper()

        gpo_mat = _val_str(row_cab.get("gpo_mat", "")).upper()
        fam_mat = _val_str(row_cab.get("material_familia", "")).lower()
        if gpo_mat == "F06" or fam_mat == "envasado":
            x_gpo_material = "envasado"
        else:
            x_gpo_material = "granel"

        peso_total = float(pd.to_numeric(group["ton"], errors="coerce").fillna(0.0).sum())

        materiales_desc = []
        for _, row in group.iterrows():
            mat_corto = _val_str(row.get("material_nom_corto", ""))
            if not mat_corto:
                mat_cod_limpio = _val_str(row.get("material_cod", "")).replace(".0", "").lstrip("0")
                info_mat = CATALOGO_MATERIALES.get(mat_cod_limpio, {})
                mat_corto = info_mat.get("desc_nom_corto") or _val_str(row.get("mat_descripcion", ""))
            if mat_corto and mat_corto not in materiales_desc:
                materiales_desc.append(mat_corto)

        material_combinado = " / ".join(materiales_desc)

        transporte_str = _val_str(row_cab.get("transporte", "")).replace(".0", "")
        placas_str = _val_str(row_cab.get("placas_remision", "")) or _val_str(row_cab.get("placas_transporte", ""))
        operador_crudo = _val_str(row_cab.get("operador_remision", ""))
        destinatario_nom = _val_str(row_cab.get("clte_destinatario", "")) or _val_str(row_cab.get("clte_solicitante", ""))
        modalidad = _val_str(row_cab.get("modalidad", ""))

        fch_1 = _val_str(row_cab.get("1_fch_planificacion", "")) or _val_str(row_cab.get("fch_crea_transporte", ""))
        hr_1 = _val_str(row_cab.get("1_hr_planificacion", ""))
        if fch_1 and hr_1:
            fch_planif = f"{fch_1} {hr_1}"
        elif fch_1:
            fch_planif = f"{fch_1} 00:00:00" if len(fch_1) == 10 else fch_1
        else:
            fch_planif = ""

        # Determinar estatus operativo inicial desde 389_en_proceso.parquet
        texto_adic_1 = _val_str(row_cab.get("texto_adic_1", ""))
        texto_adic_3 = _val_str(row_cab.get("texto_adic_3", ""))
        clase_expedicion = _val_str(row_cab.get("clase_expedicion", ""))
        estatus_transp = _val_str(row_cab.get("estatus_transporte", ""))
        fch_basc = _val_str(row_cab.get("2_fch_bascula_entrada", ""))
        fch_ini_carga = _val_str(row_cab.get("3_fch_inicio_carga", ""))
        fch_fin_carga = _val_str(row_cab.get("4_fch_fin_carga", ""))

        aux_eg_raw = row_cab.get("aux_EG", 0)
        try:
            aux_eg_int = 0 if aux_eg_raw is None or pd.isna(aux_eg_raw) else int(aux_eg_raw)
        except (TypeError, ValueError):
            aux_eg_int = 0

        texto_llamado_base = CATALOGO_ESTATUS_BASCULA["estatus_1_2"]["texto"].strip().lower()
        es_llamado = bool(texto_adic_3) and (
            texto_llamado_base in texto_adic_3.lower() or "llamado" in texto_adic_3.lower()
        )

        # Si texto_adic_3 es vacío/"X"/"01 EN ESPERA", o si ya avanzó a ingreso/carga (aux_EG >= 2) tras ser llamado,
        # calculamos el estatus con aux_EG para no quedar pegado en "01 llamado" o "01 en espera".
        es_espera_manual = texto_adic_3.upper() in ("", "X", "01 EN ESPERA") or "en espera" in texto_adic_3.lower()
        if es_espera_manual or (es_llamado and aux_eg_int >= 2) or aux_eg_int >= 2:
            estatus_op = MAPA_AUX_EG_ESTATUS.get(
                aux_eg_int, CATALOGO_ESTATUS_BASCULA["estatus_1"]["texto"]
            )
        else:
            estatus_op = texto_adic_3

        estatus_bascula_tablero = normalizar_estatus_bascula_tablero(
            texto_estatus=_val_str(row_cab.get("estatus_bascula", "")) or texto_adic_3,
            aux_eg=aux_eg_int,
        )

        lista_tablero.append({
            "remision": _val_str(entrega),
            "pedido": _val_str(row_cab.get("pedido", "")).replace(".0", ""),
            "c_exp": c_exp,
            "clte_solicitante": _val_str(row_cab.get("clte_solicitante", "")),
            "clte_solic_num": _val_str(row_cab.get("clte_solic_num", "")).replace(".0", ""),
            "destinatario_nom": destinatario_nom,
            "clte_dest_num": _val_str(row_cab.get("clte_dest_num", "")).replace(".0", ""),
            "poblacion_destino": _val_str(row_cab.get("poblacion_destino", "")),
            "txt_cabecera": _val_str(row_cab.get("txt_cabecera", "")),
            "ej_comercial_nom": _val_str(row_cab.get("ej_comercial_nom", "")),
            "modalidad": modalidad,
            "material": material_combinado,
            "gpo_material": x_gpo_material,
            "toneladas": peso_total,
            "placas": placas_str,
            "clase_expedicion": clase_expedicion,
            "operador": limpiar_operador(operador_crudo),
            "transporte": transporte_str,
            "fch_planif": fch_planif,
            "estatus_transporte": estatus_transp,
            "1_fch_planificacion": _val_str(row_cab.get("1_fch_planificacion", "")),
            "1_hr_planificacion": hr_1,
            "2_fch_bascula_entrada": fch_basc,
            "2_hr_bascula_entrada": _val_str(row_cab.get("2_hr_bascula_entrada", "")),
            "3_fch_inicio_carga": fch_ini_carga,
            "3_hr_inicio_carga": _val_str(row_cab.get("3_hr_inicio_carga", "")),
            "4_fch_fin_carga": fch_fin_carga,
            "4_hr_fin_carga": _val_str(row_cab.get("4_hr_fin_carga", "")),
            "estatus": estatus_op,
            "estatus_bascula": estatus_bascula_tablero,
            "turno": texto_adic_1,
        })

    return lista_tablero


# ==============================================================================
# FUNCIONES DE ENTRADA POR TRANSACCIÓN
# ==============================================================================


def actualizar_parquet_zsdmx249() -> dict:
    """
    Lee todos los archivos de la carpeta zsdmx249, valida su fecha de actualización
    y consolida incrementalmente en '249.parquet'.
    Garantiza que la columna 'material_familia' y el cruce con VT16 estén sincronizados.
    """
    res = actualizar_parquet_transaccion("249", config=CONFIG_249)
    if not res.get("estatus", False):
        return res

    # Si no hubo archivos nuevos pero el parquet maestro ya existe, asegurar enriquecimiento
    if res.get("procesados", 0) == 0:
        res_enr = enriquecer_249()
        if isinstance(res_enr, dict) and res_enr.get("estatus"):
            res["msg"] += f" | {res_enr.get('msg', '')}"

    return res


def obtener_df_249(
    codigos_planta: list = None,
    fecha_sm: str = None,
    meses_atras: int = 2,
) -> pd.DataFrame:
    """
    Lee '249.parquet', recorta por ventana reciente (por defecto últimos 2 meses) y por códigos
    de planta ANTES de enriquecer/procesar, asegura las columnas precalculadas
    ('material_familia', 'material_nom_corto', 'turno_salida', 'modalidad',
    '1_fch_planificacion', 'estatus_carga_tiempo') y filtra opcionalmente por 'fecha_sm'.
    """
    rutas_249 = obtener_rutas_transaccion("249")
    archivo_249 = rutas_249["archivo_parquet"]

    if not os.path.exists(archivo_249):
        return pd.DataFrame()

    try:
        df = pd.read_parquet(archivo_249, engine="fastparquet")
    except Exception:
        try:
            df = pd.read_parquet(archivo_249)
        except Exception as e:
            print(f"⚠️ Error leyendo 249.parquet: {e}")
            return pd.DataFrame()

    if df.empty:
        return df

    df["c_exp"] = (
        df["c_exp"].fillna("").astype(str).str.strip().str.upper()
        if "c_exp" in df.columns
        else pd.Series("", index=df.index)
    )

    if codigos_planta:
        cods_upper = [str(c).strip().upper() for c in codigos_planta if str(c).strip()]
        if cods_upper:
            df = df[df["c_exp"].isin(cods_upper)].copy()

    if df.empty:
        return df.reset_index(drop=True)

    # Normalizar fch_sm_real y recortar a los últimos N meses antes de cualquier cálculo
    if "fch_sm_real" in df.columns:
        serie_fch_sm = df["fch_sm_real"].fillna("").astype(str).str.strip()
        df["fch_sm_real"] = serie_fch_sm
        if fecha_sm:
            df = df[serie_fch_sm == str(fecha_sm).strip()].copy()
        elif meses_atras and int(meses_atras) > 0:
            fecha_limite = (pd.Timestamp.now().normalize() - pd.DateOffset(months=int(meses_atras))).strftime("%Y-%m-%d")
            df = df[serie_fch_sm >= fecha_limite].copy()

    if df.empty:
        return df.reset_index(drop=True)

    # Garantizar en memoria el enriquecimiento con catálogo, VT16 y estatus_carga_tiempo si faltara alguna columna
    cols_requeridas = {
        "material_familia",
        "material_nom_corto",
        "material_subgrupo",
        "material_subfamilia",
        "material_presentacion",
        "turno_salida",
        "modalidad",
        "1_fch_planificacion",
        "estatus_carga_tiempo",
    }
    if not cols_requeridas.issubset(set(df.columns)):
        df = enriquecer_249(df)

    df["ton"] = (
        pd.to_numeric(df["ton"], errors="coerce").fillna(0.0)
        if "ton" in df.columns
        else pd.Series(0.0, index=df.index)
    )

    return df.reset_index(drop=True)


def obtener_df_vt16(codigos_planta: list = None) -> pd.DataFrame:
    """
    Lee 'vt16.parquet', normaliza 'transporte' y 'c_exp', deduplica por transporte
    conservando el registro más reciente y filtra opcionalmente por códigos de planta.
    """
    rutas_vt16 = obtener_rutas_transaccion("vt16")
    archivo_vt16 = rutas_vt16["archivo_parquet"]

    if not os.path.exists(archivo_vt16):
        return pd.DataFrame()

    try:
        df = pd.read_parquet(archivo_vt16, engine="fastparquet")
    except Exception:
        try:
            df = pd.read_parquet(archivo_vt16)
        except Exception as e:
            print(f"⚠️ Error leyendo vt16.parquet: {e}")
            return pd.DataFrame()

    if df.empty:
        return df

    if "c_exp" in df.columns:
        df["c_exp"] = df["c_exp"].fillna("").astype(str).str.strip().str.upper()
    else:
        df["c_exp"] = ""

    if codigos_planta:
        cods_upper = [str(c).strip().upper() for c in codigos_planta if str(c).strip()]
        if cods_upper:
            df = df[df["c_exp"].isin(cods_upper)].copy()

    if df.empty:
        return df.reset_index(drop=True)

    if "transporte" in df.columns:
        df["_t_norm"] = _normalizar_serie_transporte(df["transporte"])
        df = df[df["_t_norm"] != ""].copy()
        if "4_fch_fin_carga" in df.columns:
            df = df.sort_values(by="4_fch_fin_carga", na_position="first")
        df = df.drop_duplicates(subset=["_t_norm"], keep="last")

    return df.reset_index(drop=True)


def obtener_oferta_plantas(ruta_base_drive: str = None, limite_minutos: int = 999) -> dict:
    """
    Genera y actualiza 'oferta_planta.parquet' siguiendo el flujo data -> parquet -> gui:
    1. Valida mediante evaluar_descarga_diaria(archivo_parquet, limite_minutos=999) si el parquet
       necesita actualizarse (una vez por día).
    2. Si requiere actualización, lee '{ruta_base_drive}\\oferta_plantas\\oferta_plantas.xlsx'
       (hoja 'oferta_plantas').
    3. Ejecuta las tareas de limpieza de datos (semana, planta, c_exp, mat_codigo_norm,
       mat_nombre_norm, ton_of).
    4. Cruza información con CATALOGO_PLANTAS (turnos_operativos, nombre_centro, codigos)
       y CATALOGO_MATERIALES (material_familia, mat_nom_corto).
    5. Guarda la tabla limpia y enriquecida en 'oferta_planta.parquet' (sin cálculos de agregación).
    """
    from catalogos import CATALOGO_PLANTAS, CATALOGO_MATERIALES
    from manager_descargas import evaluar_descarga_diaria

    rutas_oferta = obtener_rutas_transaccion("oferta_planta")
    archivo_parquet = rutas_oferta["archivo_parquet"]

    if not ruta_base_drive:
        anno = str(datetime.now().year)
        ruta_base_drive = os.path.join(rutas_oferta["carpeta_general"], anno)

    ruta_excel = os.path.join(ruta_base_drive, "oferta_plantas", "oferta_plantas.xlsx")

    # 1. Analizar si realmente requiere actualizar el parquet (por defecto limite_minutos=999 -> 1 vez al día)
    if not evaluar_descarga_diaria(archivo_parquet, limite_minutos=limite_minutos)["data"]["requiere_descarga"]:
        return {
            "estatus": True,
            "msg": "oferta_planta.parquet vigente (actualizado hoy).",
            "archivo_parquet": archivo_parquet,
            "actualizado": False,
        }

    if not os.path.exists(ruta_excel):
        msg_err = f"No se encontró el archivo origen en: {ruta_excel}"
        print(f"⚠️ [oferta_planta.parquet] {msg_err}")
        return {
            "estatus": os.path.exists(archivo_parquet),
            "msg": msg_err,
            "archivo_parquet": archivo_parquet,
            "actualizado": False,
        }

    # 2. Lectura del Excel origen
    try:
        try:
            df_raw = pd.read_excel(ruta_excel, sheet_name="oferta_plantas", engine="openpyxl")
        except Exception:
            df_raw = pd.read_excel(ruta_excel, sheet_name=0, engine="openpyxl")
    except Exception as e:
        msg_err = f"Error leyendo '{ruta_excel}': {e}"
        print(f"⚠️ [oferta_planta.parquet] {msg_err}")
        return {
            "estatus": os.path.exists(archivo_parquet),
            "msg": msg_err,
            "archivo_parquet": archivo_parquet,
            "actualizado": False,
        }

    if df_raw is None or df_raw.empty:
        return {
            "estatus": False,
            "msg": "El archivo oferta_plantas.xlsx está vacío.",
            "archivo_parquet": archivo_parquet,
            "actualizado": False,
        }

    # 3. Tareas de limpieza de datos
    df = df_raw.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]
    cols_esperadas = {"semana", "planta", "c_exp", "mat_codigo", "mat_nombre", "ton_of"}
    if not cols_esperadas.issubset(set(df.columns)):
        msg_err = f"Columnas inesperadas en oferta_plantas.xlsx: {list(df.columns)}"
        print(f"⚠️ [oferta_planta.parquet] {msg_err}")
        return {
            "estatus": False,
            "msg": msg_err,
            "archivo_parquet": archivo_parquet,
            "actualizado": False,
        }

    df["semana"] = pd.to_numeric(df["semana"], errors="coerce")
    df = df.dropna(subset=["semana"]).copy()
    df["semana"] = df["semana"].astype(int)

    df["planta"] = df["planta"].fillna("").astype(str).str.strip()
    df["c_exp"] = df["c_exp"].fillna("").astype(str).str.strip().str.upper()

    df["mat_codigo_norm"] = (
        df["mat_codigo"]
        .fillna("")
        .astype(str)
        .str.strip()
        .str.replace(r"\.0$", "", regex=True)
        .str.lstrip("0")
    )
    df["mat_nombre_norm"] = df["mat_nombre"].fillna("").astype(str).str.strip()

    ton_limpio = (
        df["ton_of"]
        .fillna("0")
        .astype(str)
        .str.replace(",", "", regex=False)
        .str.replace("$", "", regex=False)
        .str.strip()
    )
    ton_limpio = ton_limpio.replace({"-": "0", "": "0", "nan": "0", "None": "0"})
    df["ton_of"] = pd.to_numeric(ton_limpio, errors="coerce").fillna(0.0)

    # 4. Cruce de información con CATALOGO_PLANTAS (turnos_operativos, nombre_centro, codigos)
    mapa_ce_info = {}
    mapa_centro_info = {}
    for nom_planta_gui, info_p in CATALOGO_PLANTAS.items():
        cods_list = [str(c).strip().upper() for c in info_p.get("codigos", []) if str(c).strip()]
        cods_str = ",".join(cods_list)
        nom_centro = str(info_p.get("nombre_centro", "")).strip()
        turnos_op = int(info_p.get("turnos_operativos", 3) or 3)
        registro_info = {
            "planta_gui_nombre": nom_planta_gui,
            "nombre_centro": nom_centro,
            "turnos_operativos": turnos_op,
            "codigos": cods_str,
        }
        for c_code in cods_list:
            mapa_ce_info[c_code] = registro_info
        if nom_centro:
            mapa_centro_info[nom_centro.upper()] = registro_info

    nombres_centro_col = []
    turnos_op_col = []
    codigos_col = []
    planta_gui_col = []

    for _, row in df.iterrows():
        ce_val = row["c_exp"]
        pl_val = row["planta"].upper()
        info_match = mapa_ce_info.get(ce_val) or mapa_centro_info.get(pl_val) or {}
        nombres_centro_col.append(info_match.get("nombre_centro", row["planta"]))
        turnos_op_col.append(int(info_match.get("turnos_operativos", 3)))
        codigos_col.append(info_match.get("codigos", ce_val))
        planta_gui_col.append(info_match.get("planta_gui_nombre", ""))

    df["nombre_centro"] = nombres_centro_col
    df["turnos_operativos"] = pd.Series(turnos_op_col, index=df.index, dtype="int64")
    df["codigos"] = codigos_col
    df["planta_gui_nombre"] = planta_gui_col

    # 5. Cruce con CATALOGO_MATERIALES para material_familia y mat_nom_corto
    mapa_grupo_cat = {
        str(k).strip().lstrip("0"): str(v.get("grupo", "")).strip().lower()
        for k, v in CATALOGO_MATERIALES.items()
    }
    mapa_nom_cat = {
        str(k).strip().lstrip("0"): str(v.get("desc_nom_corto", "")).strip()
        for k, v in CATALOGO_MATERIALES.items()
    }

    familias_col = []
    nom_corto_col = []
    for _, row in df.iterrows():
        cod_m = row["mat_codigo_norm"]
        nom_m_upper = row["mat_nombre_norm"].upper()

        fam = mapa_grupo_cat.get(cod_m, "")
        if not fam:
            fam = "granel" if "GRANEL" in nom_m_upper else "envasado"
        familias_col.append(fam.lower())

        nom_c = mapa_nom_cat.get(cod_m, "")
        if not nom_c:
            nom_c = row["mat_nombre_norm"] or cod_m
        nom_corto_col.append(nom_c)

    df["material_familia"] = familias_col
    df["mat_nom_corto"] = nom_corto_col

    # 6. Guardar en oferta_planta.parquet
    try:
        df.to_parquet(archivo_parquet, engine="fastparquet", index=False)
        print(f"✅ [oferta_planta.parquet] Actualizado correctamente ({len(df)} registros) en: {archivo_parquet}")
        return {
            "estatus": True,
            "msg": f"oferta_planta.parquet actualizado ({len(df)} filas).",
            "archivo_parquet": archivo_parquet,
            "actualizado": True,
        }
    except Exception as e:
        msg_err = f"Error guardando oferta_planta.parquet: {e}"
        print(f"❌ [oferta_planta.parquet] {msg_err}")
        return {
            "estatus": False,
            "msg": msg_err,
            "archivo_parquet": archivo_parquet,
            "actualizado": False,
        }


def actualizar_parquet_zsdmx267() -> dict:
    """
    Lee todos los archivos de la carpeta zsdmx267, valida su fecha de actualización
    y consolida incrementalmente en '267.parquet'.
    """
    return actualizar_parquet_transaccion("267", config=CONFIG_267)


def actualizar_parquet_vt16() -> dict:
    """
    Lee todos los archivos de la carpeta vt16, valida su fecha de actualización
    y consolida incrementalmente en 'vt16.parquet'.
    """
    return actualizar_parquet_transaccion("vt16", config=CONFIG_VT16)


def actualizar_parquet_fbl4n() -> dict:
    """
    Lee todos los archivos de la carpeta fbl4n, valida su fecha de actualización
    y consolida incrementalmente en 'fbl4n.parquet'.
    Cuando termina de cargar los archivos, realiza una llamada a 'vt16.parquet',
    relaciona la columna 'transporte' y consulta a VT16 por '4_fch_fin_carga'.
    """
    res = actualizar_parquet_transaccion("fbl4n", config=CONFIG_FBL4N)
    if not res.get("estatus", False):
        return res

    # Si no hubo archivos nuevos por procesar en fbl4n pero el parquet maestro ya existe,
    # ejecutamos la llamada a vt16.parquet para mantener sincronizada '4_fch_fin_carga'
    if res.get("procesados", 0) == 0:
        res_cruce = relacionar_fbl4n_con_vt16()
        if res_cruce.get("estatus") and res_cruce.get("cruzados", 0) > 0:
            res["msg"] += f" | Sincronizado con VT16: {res_cruce['cruzados']} registros con '4_fch_fin_carga'."

    return res


# ==============================================================================
# PARQUETS ESTÁTICOS DE CATÁLOGOS (DESDE catalogos.py)
# ==============================================================================

def _resolver_ruta_parquet_catalogo(nombre_catalogo: str, directorio_parquet: str = None) -> str:
    """Resuelve la ruta final del archivo .parquet para un catálogo estático."""
    nombre_limpio = str(nombre_catalogo).strip().lower()
    if not nombre_limpio.endswith(".parquet"):
        nombre_limpio = f"{nombre_limpio}.parquet"

    if directorio_parquet:
        os.makedirs(directorio_parquet, exist_ok=True)
        return os.path.join(directorio_parquet, nombre_limpio)

    rutas = obtener_rutas_transaccion(nombre_limpio.replace(".parquet", ""))
    return rutas["archivo_parquet"]


def actualizar_parquet_catalogo_centros(directorio_parquet: str = None) -> dict:
    """
    Genera el parquet estático 'catalogo_centros.parquet' a partir de CATALOGO_PLANTAS (catalogos.py).
    Columnas: c_exp, nombre_centro, tipo_centro, activo.
    """
    from catalogos import CATALOGO_PLANTAS

    archivo_parquet = _resolver_ruta_parquet_catalogo("catalogo_centros", directorio_parquet)
    filas = []
    for nombre, info in CATALOGO_PLANTAS.items():
        nom_centro = str(info.get("nombre_centro", nombre)).strip()
        tipo = info.get("tipo_centro")
        activo = bool(info.get("activo", False))
        for cod in info.get("codigos", []):
            filas.append({
                "c_exp": str(cod).strip(),
                "nombre_centro": nom_centro,
                "tipo_centro": None if tipo is None else str(tipo).strip(),
                "activo": activo,
            })

    df = pd.DataFrame(filas, columns=["c_exp", "nombre_centro", "tipo_centro", "activo"])
    df["activo"] = df["activo"].astype(bool)
    df.to_parquet(archivo_parquet, engine="fastparquet", index=False)
    print(f"✅ [catalogo_centros.parquet] Generado ({len(df)} registros) en: {archivo_parquet}")
    return {
        "estatus": True,
        "msg": f"catalogo_centros.parquet generado ({len(df)} filas).",
        "archivo_parquet": archivo_parquet,
        "filas": len(df),
    }


def actualizar_parquet_catalogo_materiales(directorio_parquet: str = None) -> dict:
    """
    Genera el parquet estático 'catalogo_materiales.parquet' a partir de CATALOGO_MATERIALES (catalogos.py).
    Columnas: mat_codigo, mat_nom_corto, material_nombre_sap, grupo, subgrupo, subfamilia, presentacion.
    """
    from catalogos import CATALOGO_MATERIALES

    archivo_parquet = _resolver_ruta_parquet_catalogo("catalogo_materiales", directorio_parquet)
    filas = [
        {
            "mat_codigo": str(cod).strip(),
            "mat_nom_corto": str(info.get("desc_nom_corto", "")).strip(),
            "material_nombre_sap": str(info.get("material_nombre_sap", "")).strip(),
            "grupo": str(info.get("grupo", "")).strip().lower(),
            "subgrupo": str(info.get("subgrupo", "")).strip().lower(),
            "subfamilia": str(info.get("familia", "")).strip().lower(),
            "presentacion": str(info.get("presentacion", "")).strip().lower(),
        }
        for cod, info in CATALOGO_MATERIALES.items()
    ]

    columnas_catalogo = [
        "mat_codigo",
        "mat_nom_corto",
        "material_nombre_sap",
        "grupo",
        "subgrupo",
        "subfamilia",
        "presentacion",
    ]
    df = pd.DataFrame(filas, columns=columnas_catalogo)
    df.to_parquet(archivo_parquet, engine="fastparquet", index=False)
    print(f"✅ [{datetime.now().strftime('%H:%M:%S')}] [catalogo_materiales.parquet] Generado ({len(df)} registros) en: {archivo_parquet}")
    return {
        "estatus": True,
        "msg": f"catalogo_materiales.parquet generado ({len(df)} filas).",
        "archivo_parquet": archivo_parquet,
        "filas": len(df),
    }


def actualizar_parquet_catalogo_fechas(directorio_parquet: str = None) -> dict:
    """
    Genera el parquet estático 'catalogo_fechas.parquet' a partir de CATALOGO_FECHAS (catalogos.py).
    Columnas: Fecha, Nombre del día, Semana, Etiqueta Semana, Nombre del mes, Mes, Año,
              mes_año, Nombre del día completo, Día de la semana, EsDescanso, EsFestivo, EsDiaHabil.
    """
    from catalogos import CATALOGO_FECHAS

    archivo_parquet = _resolver_ruta_parquet_catalogo("catalogo_fechas", directorio_parquet)
    columnas = [
        "Fecha",
        "Nombre del día",
        "Semana",
        "Etiqueta Semana",
        "Nombre del mes",
        "Mes",
        "Año",
        "mes_año",
        "Nombre del día completo",
        "Día de la semana",
        "EsDescanso",
        "EsFestivo",
        "EsDiaHabil",
    ]
    filas = [CATALOGO_FECHAS[k] for k in sorted(CATALOGO_FECHAS.keys())]
    df = pd.DataFrame(filas, columns=columnas)

    for col_int in ["Semana", "Mes", "Año", "Día de la semana", "EsDescanso", "EsFestivo", "EsDiaHabil"]:
        df[col_int] = pd.to_numeric(df[col_int], errors="coerce").astype("Int64")

    df.to_parquet(archivo_parquet, engine="fastparquet", index=False)
    print(f"✅ [catalogo_fechas.parquet] Generado ({len(df)} registros) en: {archivo_parquet}")
    return {
        "estatus": True,
        "msg": f"catalogo_fechas.parquet generado ({len(df)} filas).",
        "archivo_parquet": archivo_parquet,
        "filas": len(df),
    }


def actualizar_parquet_catalogo_lineas_transporte(directorio_parquet: str = None) -> dict:
    """
    Genera el parquet estático 'catalogo_lineas_transporte.parquet' a partir de
    CATALOGO_LINEAS_TRANSPORTE (catalogos.py).
    Columnas: no_transporte, razon_social, nom_corto, clase_transportista, activo.
    """
    from catalogos import CATALOGO_LINEAS_TRANSPORTE

    archivo_parquet = _resolver_ruta_parquet_catalogo("catalogo_lineas_transporte", directorio_parquet)
    filas = [
        {
            "no_transporte": str(cod).strip(),
            "razon_social": str(info.get("razon_social", "")).strip(),
            "nom_corto": str(info.get("nom_corto", "")).strip(),
            "clase_transportista": str(info.get("clase_transportista", "")).strip(),
            "activo": bool(info.get("activo", False)),
        }
        for cod, info in CATALOGO_LINEAS_TRANSPORTE.items()
    ]

    df = pd.DataFrame(
        filas,
        columns=["no_transporte", "razon_social", "nom_corto", "clase_transportista", "activo"],
    )
    df["activo"] = df["activo"].astype(bool)
    df.to_parquet(archivo_parquet, engine="fastparquet", index=False)
    print(f"✅ [catalogo_lineas_transporte.parquet] Generado ({len(df)} registros) en: {archivo_parquet}")
    return {
        "estatus": True,
        "msg": f"catalogo_lineas_transporte.parquet generado ({len(df)} filas).",
        "archivo_parquet": archivo_parquet,
        "filas": len(df),
    }


def actualizar_parquet_catalogo_ejecutivos(directorio_parquet: str = None) -> dict:
    """
    Genera el parquet estático 'catalogo_ejecutivos.parquet' a partir de
    CATALOGOS_EJECUTIVOS (catalogos.py).
    Columnas: ejecutivo_comercial_id, ejecutivo_comercial_nombre, ejecutivo_gerente_2.
    """
    from catalogos import CATALOGOS_EJECUTIVOS

    archivo_parquet = _resolver_ruta_parquet_catalogo("catalogo_ejecutivos", directorio_parquet)
    filas = [
        {
            "ejecutivo_comercial_id": str(info.get("ejecutivo_comercial_id", "")).strip(),
            "ejecutivo_comercial_nombre": str(info.get("ejecutivo_comercial_nombre", clave)).strip(),
            "ejecutivo_gerente_2": str(info.get("ejecutivo_gerente_2", "")).strip(),
        }
        for clave, info in CATALOGOS_EJECUTIVOS.items()
    ]

    df = pd.DataFrame(
        filas,
        columns=["ejecutivo_comercial_id", "ejecutivo_comercial_nombre", "ejecutivo_gerente_2"],
    )
    df.to_parquet(archivo_parquet, engine="fastparquet", index=False)
    print(f"✅ [{datetime.now().strftime('%H:%M:%S')}] [catalogo_ejecutivos.parquet] Generado ({len(df)} registros) en: {archivo_parquet}")
    return {
        "estatus": True,
        "msg": f"catalogo_ejecutivos.parquet generado ({len(df)} filas).",
        "archivo_parquet": archivo_parquet,
        "filas": len(df),
    }


# ==============================================================================
# ACTUALIZADOR 1: PARQUETS OPERATIVOS (ACTUALIZACIÓN CONTINUA)
# ==============================================================================

def actualizar_parquets_operativos(ruta_base_drive: str = None) -> dict:
    """
    Actualizador 1: consolida y actualiza todos los Parquets operativos
    respetando el orden de dependencias (vt16 primero para los cruces de 249 y fbl4n):
      1. vt16.parquet
      2. 389_en_proceso.parquet y 389_pendientes.parquet
      3. 249.parquet
      4. 267.parquet
      5. fbl4n.parquet
    """
    tareas = [
        ("vt16", lambda: actualizar_parquet_vt16()),
        ("389", lambda: actualizar_parquet_zsdmx389(ruta_base_drive=ruta_base_drive)),
        ("249", lambda: actualizar_parquet_zsdmx249()),
        ("267", lambda: actualizar_parquet_zsdmx267()),
        ("fbl4n", lambda: actualizar_parquet_fbl4n()),
    ]
    detalles = {}
    todo_ok = True
    for clave, fn in tareas:
        try:
            res_tx = fn()
        except Exception as e:
            res_tx = {"estatus": False, "msg": str(e)}
        detalles[clave] = res_tx
        if not res_tx.get("estatus", False):
            todo_ok = False

    return {
        "estatus": todo_ok,
        "msg": "Parquets operativos actualizados correctamente." if todo_ok else "Algunos Parquets operativos reportaron avisos/errores.",
        "detalles": detalles,
    }


# ==============================================================================
# ACTUALIZADOR 2: PARQUETS ESTÁTICOS (SIN ACTUALIZACIÓN CONTINUA)
# ==============================================================================

def actualizar_todos_catalogos_parquet(directorio_parquet: str = None) -> dict:
    """
    Actualizador 2 (bajo demanda): genera y actualiza los archivos .parquet
    estáticos de catálogos a partir de catalogos.py (no requieren actualización continua):
      - catalogo_centros.parquet           (desde CATALOGO_PLANTAS)
      - catalogo_materiales.parquet        (desde CATALOGO_MATERIALES)
      - catalogo_fechas.parquet            (desde CATALOGO_FECHAS)
      - catalogo_lineas_transporte.parquet (desde CATALOGO_LINEAS_TRANSPORTE)
      - catalogo_ejecutivos.parquet        (desde CATALOGOS_EJECUTIVOS)
    """
    generadores = {
        "centros": actualizar_parquet_catalogo_centros,
        "materiales": actualizar_parquet_catalogo_materiales,
        "fechas": actualizar_parquet_catalogo_fechas,
        "lineas_transporte": actualizar_parquet_catalogo_lineas_transporte,
        "ejecutivos": actualizar_parquet_catalogo_ejecutivos,
    }
    detalles = {}
    todo_ok = True
    for clave, fn in generadores.items():
        try:
            res_cat = fn(directorio_parquet=directorio_parquet)
        except Exception as e:
            res_cat = {"estatus": False, "msg": str(e), "archivo_parquet": None, "filas": 0}
        detalles[clave] = res_cat
        if not res_cat.get("estatus", False):
            todo_ok = False

    return {
        "estatus": todo_ok,
        "msg": "Parquets estáticos de catálogos actualizados correctamente." if todo_ok else "Algunos catálogos tuvieron error.",
        "detalles": detalles,
    }


actualizar_parquets_catalogos = actualizar_todos_catalogos_parquet


if __name__ == "__main__":
    if "--catalogos" in sys.argv:
        # Actualizador 2: Parquets estáticos (solo bajo demanda)
        actualizar_todos_catalogos_parquet()
        print("Actualizador 2 finalizado. Parquets estáticos de catálogos actualizados.")
    else:
        # Actualizador 1: Parquets operativos (actualización continua)
        actualizar_parquets_operativos()
        print("Actualizador 1 finalizado. Todos los Parquets operativos se han actualizado correctamente.")
