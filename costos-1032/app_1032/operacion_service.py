# -*- coding: utf-8 -*-
"""Motor de operación mensual — indexación de la tarifa y factura por estrato.

Res. CRA 1032 (art. 2.1.2.1.5.3) y art. 125 de la Ley 142 de 1994. La 1032 usa DOS canastas:
**IPCs** (IPC sin alimentos) para CMA/CMO/CMICT e **IPC** para CMI, cada una con su propio
gatillo. Tarifa vigente = cargo fijo (CMA) + cargo por consumo (CMO+CMI+CMICT).

Regla de precios, igual en todos los períodos (inicio y años tarifarios 1–10):
  1. Los costos del período se calculan a precios de **diciembre del año anterior**
     (período de inicio → dic-2025; año 1 → dic-2026; año k → dic de 2025+k).
  2. Para la **aprobación** se actualizan con los **últimos IPC e IPCs disponibles**: el mes del
     índice registrado en el acto de aprobación de ese año (`aprobacion_costos.fecha_indice`,
     origen manual) o, si no se ha registrado, el último mes con índice cargado antes del inicio
     del período (supuesto).
  3. Durante el período se indexa **mes a mes** cuando la variación desde la última
     actualización alcanza el **3 %** (gatillo por canasta).
  4. Si un período no tiene costos recalculados, la tarifa anterior **continúa** con sus
     indexaciones (no se reinicia).

Cada fila de `tarifa_vigente` guarda a precios de qué mes están sus cargos por canasta
(`precios_ipcs`, `precios_ipc`; migración 054).

La **factura teórica por estrato** se deriva de los suscriptores y consumos (cargue
comercial del SUI) y la tarifa vigente, aplicando los factores de subsidio/contribución.
"""
from datetime import date

from sqlalchemy import text

import periodos as per

GATILLO = 0.03                       # 3 % (art. 125 Ley 142)
# Meses del período de inicio (los usa la semilla ilustrativa de operación).
PERIODOS = [(per.ANIO_INICIO, m) for m in range(per.MES_INICIO, 13)]
MESES = {1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
         7: "jul", 8: "ago", 9: "sep", 10: "oct", 11: "nov", 12: "dic"}
CLASES = {1: "Estrato 1", 2: "Estrato 2", 3: "Estrato 3", 4: "Estrato 4",
          5: "Estrato 5", 6: "Estrato 6", 10: "Industrial", 11: "Comercial",
          12: "Oficial", 13: "Especial"}   # códigos CLASEUSO del SUI


def componentes_base(conn, empresa_id):
    """CMA/CMO/CMI/CMICT base (período de inicio) por servicio."""
    rows = conn.execute(text(
        "SELECT servicio, componente, valor FROM resultado_componente "
        "WHERE empresa_id=:e AND componente IN ('CMA','CMO','CMI','CMICT')"),
        {"e": empresa_id}).mappings().all()
    base = {}
    for r in rows:
        base.setdefault(r["servicio"], {})[r["componente"].lower()] = r["valor"]
    return base


def bases_por_periodo(conn, empresa_id):
    """{clave_período: {servicio: {cma, cmo, cmi, cmict}}} con los costos de cada período, a precios
    de dic del año anterior. Salen de la foto por año (`resultado_componente_anio`); el período de
    inicio cae a `resultado_componente` si no hay foto. Un período sin costos no aparece."""
    out = {}
    for r in conn.execute(text(
            "SELECT anio, servicio, componente, valor FROM resultado_componente_anio "
            "WHERE empresa_id=:e AND componente IN ('CMA','CMO','CMI','CMICT')"),
            {"e": empresa_id}).mappings().all():
        p = per.POR_ANIO.get(r["anio"])
        if p:
            out.setdefault(p["clave"], {}).setdefault(r["servicio"], {})[r["componente"].lower()] = r["valor"]
    if "inicio" not in out:
        base = componentes_base(conn, empresa_id)
        if base:
            out["inicio"] = base
    return out


def meses_aprobacion(conn, empresa_id):
    """{año tarifario (calendario): (anio, mes)} del índice con que se aprobaron los costos: la
    fecha del índice del acto de aprobación (origen manual, no los borradores automáticos de
    indexación). Si hay varios, el primero."""
    out = {}
    for a, f in conn.execute(text(
            "SELECT anio_tarifario, MIN(fecha_indice) FROM aprobacion_costos "
            "WHERE empresa_id=:e AND origen <> 'automatica' AND fecha_indice IS NOT NULL "
            "GROUP BY anio_tarifario"), {"e": empresa_id}).all():
        out[int(a)] = (f.year, f.month)
    return out


def serie_ipc(conn):
    """{(anio,mes): (ipc, ipcs)}; ipcs cae a ipc si no está cargado. Omite los meses sin IPC
    (el IPC, el IPC-SAR y el ICTC se publican en fechas distintas, así que un mes puede tener
    solo el ICTC o solo el IPC-SAR; para la indexación por IPC esos meses no aplican)."""
    rows = conn.execute(text(
        "SELECT anio, mes, indice, ipcs FROM indice_ipc WHERE indice IS NOT NULL")).mappings().all()
    s = {}
    for r in rows:
        ipc = float(r["indice"])
        ipcs = float(r["ipcs"]) if r["ipcs"] is not None else ipc
        s[(r["anio"], r["mes"])] = (ipc, ipcs)
    return s


def _ultimo_antes(ipc, ym):
    """Último mes con índice estrictamente anterior a (anio, mes); None si no hay."""
    previos = [k for k in ipc if k < ym]
    return max(previos) if previos else None


def calcular_tarifas(ipc, bases, aprob, gatillo=GATILLO):
    """Núcleo puro del motor (sin BD). Recorre los períodos en orden y devuelve
    (filas, indexaciones, avisos); cada fila es un dict listo para `tarifa_vigente`.

    ipc:    {(anio, mes): (ipc, ipcs)}
    bases:  {clave_período: {servicio: {cma, cmo, cmi, cmict}}}  (precios de dic del año anterior)
    aprob:  {año calendario del período: (anio, mes) del índice de aprobación}"""
    filas, avisos, indexaciones = [], [], 0
    if not ipc:
        return filas, 0, ["No hay IPC cargado."]
    ultimo = max(ipc)
    estado = {}          # servicio → costos vigentes y meses de referencia por canasta
    for p in per.PERIODOS:
        if (p["anio"], p["mes_ini"]) > ultimo:
            break                                    # sin índices para este período todavía
        nuevos = bases.get(p["clave"])
        if nuevos:
            dic = (p["anio"] - 1, 12)
            m_ap = aprob.get(p["anio"])
            supuesto = m_ap is None
            if supuesto:
                m_ap = _ultimo_antes(ipc, (p["anio"], p["mes_ini"]))
            if dic not in ipc:
                avisos.append(f"{p['etiqueta']}: falta el IPC de dic-{dic[0]} (precios base); "
                              "no se puede anclar la tarifa.")
                estado = {}
                continue
            if m_ap is None or m_ap not in ipc or m_ap < dic:
                m_ap = dic                           # sin índice posterior: queda a precios de dic
            f_s = ipc[m_ap][1] / ipc[dic][1]         # IPCs: dic → aprobación
            f_c = ipc[m_ap][0] / ipc[dic][0]         # IPC:  dic → aprobación
            estado = {}
            for serv, c in nuevos.items():
                estado[serv] = {
                    "cma": (c.get("cma") or 0.0) * f_s, "cmo": (c.get("cmo") or 0.0) * f_s,
                    "cmict": (c.get("cmict") or 0.0) * f_s, "cmi": (c.get("cmi") or 0.0) * f_c,
                    "ref_ipcs": m_ap, "ref_ipc": m_ap, "cma0": (c.get("cma") or 0.0) or 1.0}
            if supuesto:
                avisos.append(f"{p['etiqueta']}: sin fecha de índice en el acto de aprobación; se "
                              f"actualizó a {MESES[m_ap[1]]}-{m_ap[0]} (último índice antes del período).")
        for m in range(p["mes_ini"], p["mes_fin"] + 1):
            ym = (p["anio"], m)
            if ym not in ipc:
                continue
            ipc_m, ipcs_m = ipc[ym]
            for serv, st in estado.items():
                var_s = ipcs_m / ipc[st["ref_ipcs"]][1] - 1.0
                var_c = ipc_m / ipc[st["ref_ipc"]][0] - 1.0
                ixs = ym > st["ref_ipcs"] and var_s >= gatillo      # canasta CMA/CMO/CMICT
                ixc = ym > st["ref_ipc"] and var_c >= gatillo       # canasta CMI
                if ixs:
                    f = ipcs_m / ipc[st["ref_ipcs"]][1]
                    st["cma"] *= f; st["cmo"] *= f; st["cmict"] *= f
                    st["ref_ipcs"] = ym
                    indexaciones += 1
                if ixc:
                    st["cmi"] *= ipc_m / ipc[st["ref_ipc"]][0]
                    st["ref_ipc"] = ym
                    indexaciones += 1
                filas.append({
                    "a": ym[0], "m": ym[1], "s": serv, "cf": st["cma"],
                    "cc": st["cmo"] + st["cmi"] + st["cmict"], "fa": st["cma"] / st["cma0"],
                    "vs": var_s, "ixs": ixs, "vc": var_c, "ixc": ixc,
                    "ps": date(*st["ref_ipcs"], 1), "pc": date(*st["ref_ipc"], 1)})
    return filas, indexaciones, avisos


def procesar_empresa(conn, empresa_id, gatillo=GATILLO):
    """Recalcula `tarifa_vigente` de la empresa para todos los períodos con índices disponibles
    (ver la regla de precios en el docstring del módulo). Devuelve (filas, indexaciones)."""
    filas, indexaciones, _avisos = calcular_tarifas(
        serie_ipc(conn), bases_por_periodo(conn, empresa_id), meses_aprobacion(conn, empresa_id), gatillo)
    # Tabla derivada: se reemplaza completa para no dejar meses de una corrida anterior.
    conn.execute(text("DELETE FROM tarifa_vigente WHERE empresa_id=:e"), {"e": empresa_id})
    for f in filas:
        conn.execute(text(
            "INSERT INTO tarifa_vigente "
            "(empresa_id,anio,mes,servicio,cargo_fijo,cargo_consumo,factor_acumulado,"
            " variacion_acum,indexado,var_ipc,indexado_ipc,precios_ipcs,precios_ipc) "
            "VALUES (:e,:a,:m,:s,:cf,:cc,:fa,:vs,:ixs,:vc,:ixc,:ps,:pc)"),
            {"e": empresa_id, **f})
    return len(filas), indexaciones


def punto_partida(conn, empresa_id, periodo_clave):
    """Punto de partida de un año tarifario (año 1 en adelante): la tarifa que se venía APLICANDO
    en el período anterior, antes del recálculo (año 1 → período de inicio; año k → año k−1).

    Se toma el valor MÁS ACTUALIZADO: el último mes del período anterior con tarifa en
    `tarifa_vigente` (salida del motor). Como la 1032 indexa con dos canastas, se informa a
    precios de qué mes está cada una (lo guarda el motor en `precios_ipcs` / `precios_ipc`):
      · IPCs → CMA, CMO y CMICT (todo el cargo fijo y parte del cargo por consumo);
      · IPC  → CMI (parte del cargo por consumo).
    Ese mes es el de la última actualización de la canasta: la de aprobación (últimos índices
    disponibles) o una indexación posterior por el gatillo del 3 %.
    Devuelve None en el período de inicio (allí el punto de partida es el de la metodología
    anterior, `ref688_service`)."""
    pa = per.por_clave(periodo_clave)
    if pa["es_inicio"]:
        return None
    ant = per.PERIODOS[pa["orden"] - 1]
    rows = conn.execute(text(
        "SELECT servicio, anio, mes, cargo_fijo, cargo_consumo, factor_acumulado, "
        "       indexado, indexado_ipc, precios_ipcs, precios_ipc "
        "FROM tarifa_vigente WHERE empresa_id=:e ORDER BY servicio, anio, mes"),
        {"e": empresa_id}).mappings().all()
    servicios = {}
    for r in rows:
        p = per.periodo_de(r["anio"], r["mes"])
        if not p or p["orden"] != ant["orden"]:
            continue                       # solo los meses del período anterior
        d = servicios.setdefault(r["servicio"], {"n_ix_ipcs": 0, "n_ix_ipc": 0})
        d["n_ix_ipcs"] += bool(r["indexado"])
        d["n_ix_ipc"] += bool(r["indexado_ipc"])
        ps, pc = r["precios_ipcs"], r["precios_ipc"]
        d.update({"cf": r["cargo_fijo"], "cc": r["cargo_consumo"], "fa": r["factor_acumulado"],
                  "anio": r["anio"], "mes": r["mes"],          # filas en orden → queda el último mes
                  "precios_ipcs": (ps.year, ps.month) if ps else None,
                  "precios_ipc": (pc.year, pc.month) if pc else None})
    return {"periodo": pa, "anterior": ant, "servicios": servicios}


def derivar_factura(conn, empresa_id):
    """Factura teórica por clase = tarifa vigente × cantidades, con subsidios/contribuciones."""
    # El detalle puede venir repartido por APS (cod_dane); la factura es a nivel total, así que
    # se agregan las cantidades por clase (suma sobre las APS) antes de calcular.
    rows = conn.execute(text(
        "SELECT d.anio, d.mes, d.servicio, d.clase, "
        "       SUM(d.suscriptores) AS suscriptores, SUM(d.m3) AS m3, SUM(d.m3_subsidiable) AS m3_subsidiable, "
        "       tv.cargo_fijo, tv.cargo_consumo, fs.factor_cargofijo, fs.factor_consumo "
        "FROM carga_mensual_detalle d "
        "JOIN tarifa_vigente tv ON tv.empresa_id=d.empresa_id AND tv.anio=d.anio "
        "     AND tv.mes=d.mes AND tv.servicio=d.servicio "
        "LEFT JOIN factor_subsidio fs ON fs.empresa_id=d.empresa_id AND fs.vigencia=d.anio "
        "     AND fs.servicio=d.servicio AND fs.clase=d.clase "
        "WHERE d.empresa_id=:e "
        "GROUP BY d.anio, d.mes, d.servicio, d.clase, tv.cargo_fijo, tv.cargo_consumo, "
        "         fs.factor_cargofijo, fs.factor_consumo"), {"e": empresa_id}).mappings().all()
    filas = 0
    for r in rows:
        CF = r["cargo_fijo"] or 0.0
        CC = r["cargo_consumo"] or 0.0
        fcf = r["factor_cargofijo"] or 0.0
        fcc = r["factor_consumo"] or 0.0
        susc = r["suscriptores"] or 0
        m3 = r["m3"] or 0.0
        m3s = r["m3_subsidiable"] or 0.0
        cf_fact = susc * CF * (1 + fcf)
        cc_fact = CC * (m3s * (1 + fcc) + (m3 - m3s))
        sub = susc * CF * fcf + CC * m3s * fcc
        conn.execute(text(
            "INSERT INTO factura_clase(empresa_id,anio,mes,servicio,clase,suscriptores,m3,"
            " m3_subsidiable,cf_facturado,cc_facturado,subsidio_contribucion,factura_total) "
            "VALUES (:e,:a,:m,:s,:c,:su,:m3,:ms,:cf,:cc,:sb,:tot) "
            "ON CONFLICT (empresa_id,anio,mes,servicio,clase) DO UPDATE SET "
            " suscriptores=excluded.suscriptores, m3=excluded.m3, m3_subsidiable=excluded.m3_subsidiable, "
            " cf_facturado=excluded.cf_facturado, cc_facturado=excluded.cc_facturado, "
            " subsidio_contribucion=excluded.subsidio_contribucion, factura_total=excluded.factura_total, "
            " calculado_en=now()"),
            {"e": empresa_id, "a": r["anio"], "m": r["mes"], "s": r["servicio"], "c": r["clase"],
             "su": susc, "m3": m3, "ms": m3s, "cf": cf_fact, "cc": cc_fact, "sb": sub,
             "tot": cf_fact + cc_fact})
        filas += 1
    return filas


def tablero(conn, empresa_id):
    rows = conn.execute(text(
        "SELECT tv.servicio, tv.anio, tv.mes, tv.cargo_fijo, tv.cargo_consumo, "
        "       tv.factor_acumulado, tv.variacion_acum, tv.indexado, tv.var_ipc, tv.indexado_ipc, "
        "       ip.indice AS ipc, ip.ipcs, "
        "       cm.suscriptores, cm.m3_facturados "
        "FROM tarifa_vigente tv "
        "LEFT JOIN indice_ipc ip ON ip.anio=tv.anio AND ip.mes=tv.mes "
        "LEFT JOIN carga_mensual cm ON cm.empresa_id=tv.empresa_id AND cm.anio=tv.anio "
        "     AND cm.mes=tv.mes AND cm.servicio=tv.servicio AND cm.cod_dane='' "
        "WHERE tv.empresa_id=:e ORDER BY tv.servicio, tv.anio, tv.mes"),
        {"e": empresa_id}).mappings().all()
    por = {}
    for r in rows:
        por.setdefault(r["servicio"], []).append(dict(r))
    return por


def meses_con_factura(conn, empresa_id):
    rows = conn.execute(text(
        "SELECT DISTINCT anio, mes FROM factura_clase WHERE empresa_id=:e ORDER BY anio, mes"),
        {"e": empresa_id}).all()
    return [(r[0], r[1]) for r in rows]


def tablero_factura(conn, empresa_id, anio, mes):
    rows = conn.execute(text(
        "SELECT servicio, clase, suscriptores, m3, m3_subsidiable, cf_facturado, cc_facturado, "
        "       subsidio_contribucion, factura_total FROM factura_clase "
        "WHERE empresa_id=:e AND anio=:a AND mes=:m ORDER BY servicio, clase"),
        {"e": empresa_id, "a": anio, "m": mes}).mappings().all()
    por = {}
    for r in rows:
        d = por.setdefault(r["servicio"], {"filas": [], "tot_susc": 0, "tot_fact": 0.0, "tot_sub": 0.0})
        d["filas"].append(dict(r))
        d["tot_susc"] += r["suscriptores"] or 0
        d["tot_fact"] += r["factura_total"] or 0.0
        d["tot_sub"] += r["subsidio_contribucion"] or 0.0
    return por
