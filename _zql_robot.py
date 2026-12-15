# _zql_robot.py
import argparse
import os
import json
import time
from datetime import datetime, timedelta
from manager_descargas import (
    DescargasManager,
    calcular_ultimo_dia_mes,
    obtener_ruta_base_drive_por_anio,
)
from manager_arribos import obtener_datos_remision


def obtener_ruta_base_drive() -> str:
    """Calcula la ruta base operativa del año actual en OneDrive."""
    perfil_usuario = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    anio_actual = datetime.now().strftime("%Y")
    return os.path.join(
        perfil_usuario,
        "Elementia S. A",
        "kiosko logistica cem - Documentos",
        anio_actual
    )


# ==============================================================================
# SINCRONIZACIÓN DE PARQUETS ESTÁTICOS DE CATÁLOGOS (MANDANTE: catalogos.py)
# ==============================================================================

def actualizar_catalogos_parquet(directorio_parquet: str = None) -> bool:
    """
    Genera y actualiza todos los Parquets estáticos de catálogos
    (centros, materiales, fechas y líneas de transporte) desde catalogos.py.
    """
    try:
        from parquets import actualizar_todos_catalogos_parquet
        res = actualizar_todos_catalogos_parquet(directorio_parquet=directorio_parquet)
        for clave, info in res.get("detalles", {}).items():
            estado = "OK" if info.get("estatus") else "ERROR"
            print(f"[{estado}] Catalogo {clave} Parquet: {info.get('archivo_parquet')} ({info.get('msg')})")
        return bool(res.get("estatus", False))
    except Exception as e:
        print(f"[ERROR] Al sincronizar catalogos Parquet: {e}")
        return False


def actualizar_catalogos_powerquery(directorio_base: str = None) -> bool:
    """Alias para mantener compatibilidad (ahora genera Parquets estáticos)."""
    return actualizar_catalogos_parquet(directorio_parquet=directorio_base)


def actualizar_catalogo_materiales(directorio_base: str = None) -> bool:
    """Alias para mantener compatibilidad."""
    return actualizar_catalogos_parquet(directorio_parquet=directorio_base)


def actualizar_catalogo_centros(directorio_base: str = None) -> bool:
    """Alias para mantener compatibilidad."""
    return actualizar_catalogos_parquet(directorio_parquet=directorio_base)


def rutina_diaria(dias_atras: int = 5, ruta_base_drive: str = None):
    """
    Actividad rutinaria diaria:
    Descarga los reportes de SAP actualizando únicamente los últimos 'dias_atras' días (por defecto 5).
    """
    if ruta_base_drive is None:
        ruta_base_drive = obtener_ruta_base_drive()

    manager = DescargasManager()
    hoy = datetime.now()

    # Mes en curso (""). Si hoy está entre los primeros 3 días del mes, también incluye el mes previo
    meses_a_procesar = [""]
    if hoy.day <= dias_atras:
        mes_anterior = (hoy.replace(day=1) - timedelta(days=1)).month
        meses_a_procesar.append(str(mes_anterior))

    print("=" * 70)
    print(" INICIANDO DESCARGAS RUTINARIAS SAP (RUTINA DIARIA)")
    print(f" Ruta Base Drive: {ruta_base_drive}")
    print(f" Dias atras (249 / 267): {dias_atras} dias")
    print(f" Meses a procesar (VT16 / FBL4N): {[m if m else f'{hoy.month} (en curso)' for m in meses_a_procesar]}")
    print("=" * 70)

    # 0. Sincronización de Parquets estáticos de catálogos (Centros, Materiales, Fechas y Líneas de Transporte)
    print("\n▶ [0/5] Sincronizando Parquets estáticos de catálogos desde catalogos.py...")
    try:
        actualizar_catalogos_parquet()
    except Exception as e_cat:
        print(f"[AVISO] Error actualizando Parquets de catálogos: {e_cat}")

    # 1. ZSDMX389 (pendientes y en proceso)
    print("\n▶ [1/5] Ejecutando: descargar_zsdmx389 (tipo_descarga='ambos')...")
    try:
        res_389 = manager.descargar_zsdmx389(ruta_base_drive=ruta_base_drive, tipo_descarga="ambos")
        print(f"Resultado descargar_zsdmx389:\n{json.dumps(res_389, indent=4, ensure_ascii=False)}")
    except Exception as e_389:
        print(f"[ERROR] En descargar_zsdmx389: {e_389}")

    # 2. ZSDMX249 (hoy a -3 días, XLS)
    print(f"\n▶ [2/5] Ejecutando: descargar_zsdmx249 (dias_atras={dias_atras}, extension='xls')...")
    try:
        res_249 = manager.descargar_zsdmx249(ruta_base_drive=ruta_base_drive, dias_atras=dias_atras, extension="xls")
        print(f"Resultado descargar_zsdmx249:\n{json.dumps(res_249, indent=4, ensure_ascii=False)}")
    except Exception as e_249:
        print(f"[ERROR] En descargar_zsdmx249: {e_249}")

    # 3. ZSDMX267 (hoy a -3 días, XLS)
    print(f"\n▶ [3/5] Ejecutando: descargar_zsdmx267 (dias_atras={dias_atras}, extension='xls')...")
    try:
        res_267 = manager.descargar_zsdmx267(ruta_base_drive=ruta_base_drive, dias_atras=dias_atras, 
                                         extension="xls", forzar=True)
        print(f"Resultado descargar_zsdmx267:\n{json.dumps(res_267, indent=4, ensure_ascii=False)}")
    except Exception as e_267:
        print(f"[ERROR] En descargar_zsdmx267: {e_267}")

    # 4. VT16 (mes en curso / últimos días, XLS)
    print(f"\n▶ [4/5] Ejecutando: descargar_vt16 (extension='xls')...")
    for mes_param in meses_a_procesar:
        etiqueta_mes = f"mes {mes_param}" if mes_param else "mes en curso"
        print(f"  [VT16] Procesando {etiqueta_mes}...")
        try:
            res_vt16 = manager.descargar_vt16(ruta_base_drive=ruta_base_drive, mes=mes_param, extension="xls")
            print(f"  Resultado descargar_vt16 ({etiqueta_mes}):\n{json.dumps(res_vt16, indent=4, ensure_ascii=False)}")
        except Exception as e_vt16:
            print(f"  [ERROR] En descargar_vt16 ({etiqueta_mes}): {e_vt16}")

    # 5. FBL4N (mes en curso / últimos días, XLS)
    print(f"\n▶ [5/5] Ejecutando: descargar_fbl4n (extension='xls')...")
    for mes_param in meses_a_procesar:
        etiqueta_mes = f"mes {mes_param}" if mes_param else "mes en curso"
        print(f"  [FBL4N] Procesando {etiqueta_mes}...")
        try:
            res_fbl4n = manager.descargar_fbl4n(ruta_base_drive=ruta_base_drive, mes=mes_param, extension="xls")
            print(f"  Resultado descargar_fbl4n ({etiqueta_mes}):\n{json.dumps(res_fbl4n, indent=4, ensure_ascii=False)}")
        except Exception as e_fbl4n:
            print(f"  [ERROR] En descargar_fbl4n ({etiqueta_mes}): {e_fbl4n}")

    # 6. Actualización de Parquets operativos (vt16 -> 389 -> 249 -> 267 -> fbl4n)
    print(f"\n▶ [6/6] Actualizando Parquets operativos (vt16, 389, 249, 267 y fbl4n)...")
    try:
        from parquets import actualizar_parquets_operativos
        res_pq = actualizar_parquets_operativos(ruta_base_drive=ruta_base_drive)
        print(f"Resultado actualizar_parquets_operativos:\n{json.dumps(res_pq, indent=4, ensure_ascii=False)}")
    except Exception as e_pq:
        print(f"[ERROR] En actualizar_parquets_operativos: {e_pq}")

    # 6.1. FBL4N (Analizar adicionales del mes en curso y enviar correo)
    print(f"\n▶ [6.1] Analizando adicionales FBL4N del mes en curso y preparando correo...")
    try:
        res_analisis = analizar_fbl4n(mes_en_curso="", ruta_parquet=None)
        print(f"Resultado analizar_fbl4n:\n{json.dumps(res_analisis, indent=4, ensure_ascii=False)}")
    except Exception as e_analisis:
        print(f"[ERROR] En analizar_fbl4n: {e_analisis}")

    print("\n" + "=" * 70)
    print(" RUTINA DE DESCARGAS FINALIZADA")
    print("=" * 70)


def reprocesar_zsdmx249_rango(
    fecha_limite_str: str = "2026-07-01",
    ruta_base_drive: str = None,
    actualizar_parquet: bool = True,
) -> dict:
    """
    Re-descarga los archivos ZSDMX249 desde hoy hasta fecha_limite_str (inclusive, por defecto 2026-10-31)
    forzando la sobreescritura con el filtro WADAT en SAP y actualiza 249.parquet.
    """
    if not ruta_base_drive:
        ruta_base_drive = os.path.join(
            os.path.expanduser("~"),
            "Elementia S. A",
            "kiosko logistica cem - Documentos",
            str(datetime.now().year),
        )

    hoy_dt = datetime.now().date()
    limite_dt = datetime.strptime(fecha_limite_str, "%Y-%m-%d").date()
    dias_atras = max(0, (hoy_dt - limite_dt).days)

    print("=" * 70)
    print(f" REPROCESANDO ZSDMX249 (WADAT): {hoy_dt} -> {limite_dt} ({dias_atras} días atrás)")
    print(f" Ruta Base Drive: {ruta_base_drive}")
    print("=" * 70)

    manager = DescargasManager()
    res_249 = manager.descargar_zsdmx249(
        ruta_base_drive=ruta_base_drive,
        dias_atras=dias_atras,
        extension="xls",
        forzar=True,
    )
    print(f"Resultado descargar_zsdmx249:\n{json.dumps(res_249, indent=4, ensure_ascii=False)}")

    res_pq = None
    if actualizar_parquet:
        from parquets import actualizar_parquet_zsdmx249
        print("\n▶ Actualizando 249.parquet con los archivos recién descargados...")
        res_pq = actualizar_parquet_zsdmx249()
        print(f"Resultado actualizar_parquet_zsdmx249:\n{json.dumps(res_pq, indent=4, ensure_ascii=False)}")

    return {"descarga_249": res_249, "parquet_249": res_pq}


def analizar_fbl4n(mes_en_curso: str = None, ruta_parquet: str = None) -> dict:
    """
    Lee el archivo fbl4n.parquet, filtra los gastos de fletes creados en el mes corriente
    pero pertenecientes a viajes de meses pasados:
      - fch_documento == mes_en_curso
      - 4_fch_fin_carga != mes_en_curso
    Arma el resumen por usuario y el detalle por fecha y usuario, y prepara el correo
    mediante EmailManager (mailer.py).
    """
    import pandas as pd
    from parquets import obtener_rutas_transaccion, actualizar_parquet_vt16, actualizar_parquet_fbl4n
    from mailer import EmailManager

    hoy = datetime.now()
    if not mes_en_curso:
        mes_en_curso = hoy.strftime("%Y-%m")
    else:
        mes_en_curso = str(mes_en_curso).strip()
        if mes_en_curso.isdigit() and 1 <= int(mes_en_curso) <= 12:
            mes_en_curso = f"{hoy.year}-{int(mes_en_curso):02d}"

    if not ruta_parquet:
        # Asegurar que vt16.parquet y fbl4n.parquet estén actualizados con las últimas descargas
        actualizar_parquet_vt16()
        actualizar_parquet_fbl4n()
        rutas = obtener_rutas_transaccion("fbl4n")
        ruta_parquet = rutas["archivo_parquet"]

    if not os.path.exists(ruta_parquet):
        msg_err = f"No se encontró el archivo fbl4n.parquet en: {ruta_parquet}"
        print(f"⚠️ [analizar_fbl4n] {msg_err}")
        return {"estatus": False, "msg": msg_err}

    try:
        df = pd.read_parquet(ruta_parquet, engine="fastparquet")
    except Exception:
        df = pd.read_parquet(ruta_parquet)

    if df.empty:
        msg_vacio = "El archivo fbl4n.parquet está vacío."
        print(f"ℹ️ [analizar_fbl4n] {msg_vacio}")
        return {"estatus": False, "msg": msg_vacio}

    # Asegurar tipo numérico en importe y limpiar usuario_creacion
    df["importe"] = pd.to_numeric(df["importe"], errors="coerce").fillna(0.0)
    df["usuario_creacion"] = df["usuario_creacion"].fillna("SIN_USUARIO").astype(str).str.strip()

    # Extraer año-mes (YYYY-MM) de fch_documento y 4_fch_fin_carga
    fch_doc_ym = pd.to_datetime(
        df["fch_documento"], format="mixed", dayfirst=True, errors="coerce"
    ).dt.strftime("%Y-%m")

    if "4_fch_fin_carga" in df.columns:
        fch_carga_ym = pd.to_datetime(
            df["4_fch_fin_carga"], format="mixed", dayfirst=True, errors="coerce"
        ).dt.strftime("%Y-%m")
    else:
        fch_carga_ym = pd.Series([None] * len(df), index=df.index)

    # Filtrar: fch_documento == mes_en_curso y 4_fch_fin_carga != mes_en_curso
    mask = (fch_doc_ym == mes_en_curso) & (fch_carga_ym.fillna("") != mes_en_curso)
    df_adicionales = df[mask].copy()

    if "4_fch_fin_carga" in df_adicionales.columns:
        df_adicionales["4_fch_fin_carga"] = (
            df_adicionales["4_fch_fin_carga"]
            .fillna("SIN_FECHA")
            .astype(str)
            .str.strip()
            .replace({"": "SIN_FECHA", "nan": "SIN_FECHA", "None": "SIN_FECHA", "NaT": "SIN_FECHA"})
        )
    else:
        df_adicionales["4_fch_fin_carga"] = "SIN_FECHA"

    # 1. Tabla por usuario: usuario_creacion -> sumatoria(importe)
    df_por_usuario = (
        df_adicionales.groupby("usuario_creacion", as_index=False)["importe"]
        .sum()
        .sort_values(by="importe", ascending=False)
        .reset_index(drop=True)
    )

    # 2. Tabla por fecha y usuario: fch_documento -> usuario_creacion -> sumatoria(importe)
    df_por_fecha_usuario = (
        df_adicionales.groupby(["fch_documento", "usuario_creacion"], as_index=False)["importe"]
        .sum()
        .sort_values(by=["fch_documento", "importe"], ascending=[True, False])
        .reset_index(drop=True)
    )

    # 3. Tabla por fecha fin carga y usuario: 4_fch_fin_carga -> usuario_creacion -> sumatoria(importe)
    df_por_fch_fin_carga = (
        df_adicionales.groupby(["4_fch_fin_carga", "usuario_creacion"], as_index=False)["importe"]
        .sum()
        .sort_values(by=["4_fch_fin_carga", "importe"], ascending=[True, False])
        .reset_index(drop=True)
    )

    total_importe = float(df_por_usuario["importe"].sum()) if not df_por_usuario.empty else 0.0

    # Construir vista previa en texto
    lineas_resumen = [
        "=" * 65,
        f"Resumen de adicionales generados {mes_en_curso},",
        "=" * 65,
        "\n(Tabla por usuario)",
        "usuario_creacion -> (sumatoria) importe",
        "-" * 45,
    ]
    if df_por_usuario.empty:
        lineas_resumen.append("  (Sin registros para este periodo)")
    else:
        for _, row in df_por_usuario.iterrows():
            lineas_resumen.append(f"  {row['usuario_creacion']:<20} -> ${row['importe']:>14,.2f}")
        lineas_resumen.append("-" * 45)
        lineas_resumen.append(f"  {'TOTAL':<20} -> ${total_importe:>14,.2f}")

    lineas_resumen.extend([
        "\n(Tabla por fecha y usuario)",
        "Detalle por fecha,",
        "fch_documento -> usuario_creacion -> (sumatoria) importe",
        "-" * 60,
    ])
    if df_por_fecha_usuario.empty:
        lineas_resumen.append("  (Sin registros para este periodo)")
    else:
        for _, row in df_por_fecha_usuario.iterrows():
            lineas_resumen.append(
                f"  {str(row['fch_documento']):<12} -> {row['usuario_creacion']:<20} -> ${row['importe']:>14,.2f}"
            )
        lineas_resumen.append("-" * 60)
        lineas_resumen.append(f"  {'TOTAL':<36} -> ${total_importe:>14,.2f}")

    lineas_resumen.extend([
        "\n(Tabla por fecha fin carga)",
        "4_fch_fin_carga -> usuario_creacion -> (sumatoria) importe",
        "-" * 60,
    ])
    if df_por_fch_fin_carga.empty:
        lineas_resumen.append("  (Sin registros para este periodo)")
    else:
        for _, row in df_por_fch_fin_carga.iterrows():
            lineas_resumen.append(
                f"  {str(row['4_fch_fin_carga']):<12} -> {row['usuario_creacion']:<20} -> ${row['importe']:>14,.2f}"
            )
        lineas_resumen.append("-" * 60)
        lineas_resumen.append(f"  {'TOTAL':<36} -> ${total_importe:>14,.2f}")
    lineas_resumen.append("=" * 65)

    texto_resumen = "\n".join(lineas_resumen)
    print(texto_resumen)

    # Preparar correo mediante EmailManager (con mail.Send() comentado)
    email_mgr = EmailManager()
    res_correo = email_mgr.enviar_resumen_fbl4n(
        mes_en_curso=mes_en_curso,
        df_por_usuario=df_por_usuario,
        df_por_fecha_usuario=df_por_fecha_usuario,
        df_por_fch_fin_carga=df_por_fch_fin_carga,
    )

    return {
        "estatus": True,
        "mes_en_curso": mes_en_curso,
        "total_registros": int(len(df_adicionales)),
        "total_importe": round(total_importe, 2),
        "tabla_por_usuario": df_por_usuario.to_dict(orient="records"),
        "tabla_por_fecha_usuario": df_por_fecha_usuario.to_dict(orient="records"),
        "tabla_por_fch_fin_carga": df_por_fch_fin_carga.to_dict(orient="records"),
        "correo": res_correo,
    }


def descargar_historico_meses(
    meses: list = None,
    anio: int = None,
    ruta_base_drive: str = None,
    forzar: bool = False,
    actualizar_parquets: bool = True,
) -> dict:
    """
    Descarga histórica bajo demanda (basada en rutina_diaria) para uno o varios meses
    específicos, procesando únicamente ZSDMX249, ZSDMX267 y VT16 (SIN FBL4N ni ZSDMX389).
    Al finalizar, actualiza opcionalmente los Parquets operativos de vt16, 249 y 267.

    Recibe:
        meses (list | None): Lista de meses numéricos (1 a 12). Por defecto [1] (Enero).
        anio (int | None): Año a descargar. Por defecto el año en curso.
        ruta_base_drive (str | None): Carpeta base del año en OneDrive.
        forzar (bool): Si es True, sobreescribe archivos existentes ignorando vigencia.
        actualizar_parquets (bool): Si es True, regenera vt16, 249 y 267 en Parquet al terminar.

    Devuelve:
        dict: Respuesta estándar BAPIRET2 con el detalle por mes y actualización de Parquets.
    """
    def _log_historico(emoji: str, mensaje: str):
        hora_actual = datetime.now().strftime("%H:%M:%S")
        print(f"{emoji} [{hora_actual}] [HISTÓRICO] {mensaje}")

    anio_objetivo = int(anio) if anio is not None else datetime.now().year
    meses_lista = meses if meses is not None else [1]

    meses_validados = []
    for mes_item in meses_lista:
        mes_num = int(mes_item)
        if not 1 <= mes_num <= 12:
            msg_err = f"Mes inválido recibido: {mes_item}. Debe estar entre 1 y 12."
            _log_historico("❌", msg_err)
            return {"type": "E", "success": False, "message": msg_err, "data": None}
        if mes_num not in meses_validados:
            meses_validados.append(mes_num)

    if ruta_base_drive is None:
        ruta_base_drive = obtener_ruta_base_drive_por_anio(anio_objetivo)

    manager = DescargasManager()
    resultados_por_mes = {}
    hubo_errores = False

    _log_historico("⏳", f"Iniciando descarga histórica SAP (249, 267, VT16 — SIN FBL4N)")
    _log_historico("ℹ️", f"Año: {anio_objetivo} | Meses: {meses_validados} | Forzar: {forzar}")
    _log_historico("ℹ️", f"Ruta Base Drive: {ruta_base_drive}")

    for indice, mes_num in enumerate(meses_validados, start=1):
        fecha_inicio = datetime(anio_objetivo, mes_num, 1)
        fecha_fin = calcular_ultimo_dia_mes(anio_objetivo, mes_num)
        etiqueta_mes = f"{anio_objetivo}-{mes_num:02d}"

        _log_historico(
            "🔄",
            f"[{indice}/{len(meses_validados)}] Procesando mes {etiqueta_mes} "
            f"({fecha_inicio.strftime('%d.%m.%Y')} a {fecha_fin.strftime('%d.%m.%Y')})...",
        )

        detalle_mes = {"zsdmx249": None, "zsdmx267": None, "vt16": None}

        # 1. ZSDMX249 (día por día del mes, XLS)
        _log_historico("⏳", f"[{etiqueta_mes}] [1/3] Ejecutando descargar_zsdmx249 (extension='xls')...")
        try:
            res_249 = manager.descargar_zsdmx249(
                ruta_base_drive=ruta_base_drive,
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
                extension="xls",
                forzar=forzar,
            )
            detalle_mes["zsdmx249"] = res_249
            if not res_249.get("success", False):
                hubo_errores = True
            _log_historico(
                "✅" if res_249.get("success", False) else "⚠️",
                f"[{etiqueta_mes}] ZSDMX249: {res_249.get('message', '')}",
            )
        except Exception as exc_249:
            hubo_errores = True
            detalle_mes["zsdmx249"] = {"type": "E", "success": False, "message": str(exc_249), "data": None}
            _log_historico("❌", f"[{etiqueta_mes}] Error en descargar_zsdmx249: {exc_249}")

        # 2. ZSDMX267 (día por día del mes, XLS)
        _log_historico("⏳", f"[{etiqueta_mes}] [2/3] Ejecutando descargar_zsdmx267 (extension='xls')...")
        try:
            res_267 = manager.descargar_zsdmx267(
                ruta_base_drive=ruta_base_drive,
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
                extension="xls",
                forzar=forzar,
            )
            detalle_mes["zsdmx267"] = res_267
            if not res_267.get("success", False):
                hubo_errores = True
            _log_historico(
                "✅" if res_267.get("success", False) else "⚠️",
                f"[{etiqueta_mes}] ZSDMX267: {res_267.get('message', '')}",
            )
        except Exception as exc_267:
            hubo_errores = True
            detalle_mes["zsdmx267"] = {"type": "E", "success": False, "message": str(exc_267), "data": None}
            _log_historico("❌", f"[{etiqueta_mes}] Error en descargar_zsdmx267: {exc_267}")

        # 3. VT16 (reporte mensual completo, XLS)
        _log_historico("⏳", f"[{etiqueta_mes}] [3/3] Ejecutando descargar_vt16 (extension='xls')...")
        try:
            res_vt16 = manager.descargar_vt16(
                ruta_base_drive=ruta_base_drive,
                mes=str(mes_num),
                anio=anio_objetivo,
                extension="xls",
                forzar=forzar,
            )
            detalle_mes["vt16"] = res_vt16
            if not res_vt16.get("success", False):
                hubo_errores = True
            _log_historico(
                "✅" if res_vt16.get("success", False) else "⚠️",
                f"[{etiqueta_mes}] VT16: {res_vt16.get('message', '')}",
            )
        except Exception as exc_vt16:
            hubo_errores = True
            detalle_mes["vt16"] = {"type": "E", "success": False, "message": str(exc_vt16), "data": None}
            _log_historico("❌", f"[{etiqueta_mes}] Error en descargar_vt16: {exc_vt16}")

        resultados_por_mes[etiqueta_mes] = detalle_mes

    # 4. Actualización de Parquets operativos (solo vt16 -> 249 -> 267; SIN fbl4n ni 389)
    resultados_parquets = {}
    if actualizar_parquets:
        _log_historico("💾", "Actualizando Parquets operativos (vt16, 249 y 267 — sin FBL4N)...")
        try:
            from parquets import (
                actualizar_parquet_vt16,
                actualizar_parquet_zsdmx249,
                actualizar_parquet_zsdmx267,
            )

            tareas_parquet = [
                ("vt16", actualizar_parquet_vt16),
                ("249", actualizar_parquet_zsdmx249),
                ("267", actualizar_parquet_zsdmx267),
            ]
            for clave_pq, funcion_pq in tareas_parquet:
                try:
                    res_pq = funcion_pq()
                    resultados_parquets[clave_pq] = res_pq
                    ok_pq = bool(res_pq.get("estatus", False))
                    if not ok_pq:
                        hubo_errores = True
                    _log_historico(
                        "✅" if ok_pq else "⚠️",
                        f"Parquet {clave_pq}: {res_pq.get('msg', '')}",
                    )
                except Exception as exc_pq_item:
                    hubo_errores = True
                    resultados_parquets[clave_pq] = {"estatus": False, "msg": str(exc_pq_item)}
                    _log_historico("❌", f"Error actualizando Parquet {clave_pq}: {exc_pq_item}")
        except Exception as exc_pq:
            hubo_errores = True
            resultados_parquets["error_general"] = str(exc_pq)
            _log_historico("❌", f"Error general al actualizar Parquets: {exc_pq}")

    mensaje_final = (
        f"Descarga histórica completada con advertencias/errores para meses {meses_validados} ({anio_objetivo})."
        if hubo_errores
        else f"Descarga histórica completada correctamente para meses {meses_validados} ({anio_objetivo})."
    )
    _log_historico("⚠️" if hubo_errores else "✅", mensaje_final)

    return {
        "type": "W" if hubo_errores else "S",
        "success": not hubo_errores,
        "message": mensaje_final,
        "data": {
            "anio": anio_objetivo,
            "meses": meses_validados,
            "descargas_por_mes": resultados_por_mes,
            "parquets": resultados_parquets,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Robot de descargas SAP — ZQL SafeFlow")
    parser.add_argument(
        "--historico",
        action="store_true",
        help="Ejecuta la descarga histórica de 249, 267 y VT16 (sin FBL4N) para los meses indicados.",
    )
    parser.add_argument(
        "--meses",
        type=int,
        nargs="+",
        default=[1],
        help="Meses a descargar en modo --historico (ej. --meses 1 para Enero, o --meses 2 3 4 5 6 7).",
    )
    parser.add_argument(
        "--anio",
        type=int,
        default=None,
        help="Año a descargar en modo --historico (por defecto el año en curso).",
    )
    parser.add_argument(
        "--forzar",
        action="store_true",
        help="Fuerza la sobreescritura de archivos ya existentes en modo --historico.",
    )
    parser.add_argument(
        "--sin-parquets",
        action="store_true",
        help="Omite la actualización de Parquets al finalizar la descarga histórica.",
    )
    args = parser.parse_args()

    if args.historico:
        descargar_historico_meses(
            meses=args.meses,
            anio=args.anio,
            forzar=args.forzar,
            actualizar_parquets=not args.sin_parquets,
        )
    else:
        rutina_diaria()
    
