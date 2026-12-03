# -*- coding: utf-8 -*-
"""Vista del CCP (Consumo Corregido por Pérdidas) — Res. CRA 1032, art. 2.1.2.1.3.3 y ss.

Reúne, de forma trazable, TODO lo que entra al CCP del período de inicio:
  · datos base por servicio (Σ suscriptores-mes N, Σ m³ facturados AF, Σ m³ producidos AP);
  · indicadores por unidad de facturación: ICUF, IPUF (real), ISUF = ICUF + IPUF;
  · IPUF real vs IPUF aplicado en el CCP (tope IPUF*, art. 2.1.2.1.3.5.2 par. 1);
  · senda de gradualidad del IPUF* por año tarifario (art. 2.1.2.1.2.3);
  · Fap (ajuste del ISUF, ccp_service): si aplica, CCP = (ISUF − Fap − IPUF*)·N;
  · CCP resultante = AF + pérdidas reconocidas.

No inventa datos: lo que no esté cargado se reporta como faltante.
"""
from sqlalchemy import text
import recalculo_service as rc
import ccp_service as ccp
import periodos as per

MESES = {1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
         7: "jul", 8: "ago", 9: "sep", 10: "oct", 11: "nov", 12: "dic"}

# Senda de gradualidad del IPUF* por año tarifario (m³/susc·mes), art. 2.1.2.1.2.3.
# Solo se declara la de los segmentos confirmados; para los demás se enuncia IPUF* de inicio.
SENDA_IPUF = {
    2: [6, 6, 6, 5, 5, 4],   # segundo segmento (p. ej. Las Ceibas)
}
ESTANDAR_IPUF = 4.0          # estándar de eficiencia de pérdidas (art. 2.1.2.1.2.2)
ART = {
    "ccp": "2.1.2.1.3.3", "ipuf_estrella": "2.1.2.1.3.5.2 par. 1",
    "senda": "2.1.2.1.2.3", "estandar": "2.1.2.1.2.2", "fap": "parágrafo 3 del art. del CCP",
}


def anios_con_datos(conn, empresa_id):
    """Años que tienen información comercial (suscriptores/facturación), de mayor a menor."""
    return [r[0] for r in conn.execute(text(
        "SELECT DISTINCT anio FROM carga_mensual WHERE empresa_id=:e ORDER BY anio DESC"),
        {"e": empresa_id}).all()]


def _agg(conn, empresa_id, anios, meses=None):
    """Por servicio, agregando sobre la VENTANA de años base `anios` (lista): N (Σ suscriptores-mes),
    AF (Σ m³ facturados), meses con dato, y AP (Σ m³ producidos). Para el período de inicio la ventana
    es [2024, 2025], así que se suma sobre los dos años (art. de la línea base, Res. 1032).
    `meses` (opcional): lista de (anio, mes) para restringir a los meses de un período (p. ej. el
    período de inicio jul–dic 2026), en vez de años completos."""
    anios = list(anios or [])
    if not anios:
        return {}
    ym = [a * 100 + m for a, m in meses] if meses else None
    f_ym = " AND anio*100+mes = ANY(:ym)" if ym else ""
    com = conn.execute(text(
        "SELECT servicio, COALESCE(SUM(suscriptores),0) n, COALESCE(SUM(m3_facturados),0) af, "
        "       COUNT(*) meses "
        "FROM carga_mensual WHERE empresa_id=:e AND anio = ANY(:aa) AND cod_dane=''" + f_ym +
        " GROUP BY servicio"),
        {"e": empresa_id, "aa": anios, "ym": ym}).mappings().all()
    mm = {r["servicio"]: float(r["ap"]) for r in conn.execute(text(
        "SELECT servicio, COALESCE(SUM(m3_producido),0) ap FROM macromedicion "
        "WHERE empresa_id=:e AND anio = ANY(:aa)" + f_ym + " GROUP BY servicio"),
        {"e": empresa_id, "aa": anios, "ym": ym}).mappings().all()}
    out = {}
    for r in com:
        s = r["servicio"]
        out[s] = {"n": float(r["n"]), "af": float(r["af"]), "meses": int(r["meses"]),
                  "ap": mm.get(s, 0.0)}
    return out


def _es_acueducto(s):
    return s.lower().startswith("acu")


def _es_alcantarillado(s):
    return s.lower().startswith("alc")


def indicadores(conn, empresa_id, anios, ipuf_estrella, meses=None):
    """Indicadores y CCP por servicio para la ventana de años base dada (lista).

    CCP según el art. 2.1.2.1.3.3.1 (sin tope): CCP = (ISUF − IPUF*) × N × 12 = AP − IPUF*·N.
    La diferencia CCP − AF son las pérdidas POR ENCIMA del estándar; como el cargo se cobra sobre
    el agua facturada, ese costo lo asume el prestador → es el «castigo por pérdidas» (§ 11 bis del
    marco). Por eso la recuperación por peso del CMO/CMI/CMICT_ac vale AF/CCP.

    Alcantarillado (art. 2.1.2.1.3.3.1, fórmula de CCP_al): no tiene macromedición propia, así que
    el IPUF real se ESTIMA con el del acueducto:
        CCP_al = (ISUF_ac − ICUF_ac + ICUF_al − IPUF*)·N_al = AF_al + (IPUF_real_ac − IPUF*)·N_al.
    """
    datos = _agg(conn, empresa_id, anios, meses)
    # Fap (ajuste del ISUF, parágrafo 3 del art. 2.1.2.1.3.3.1). Es ÚNICO por empresa (se construye
    # sobre el ISUF del acueducto) y, cuando aplica, se descuenta del ISUF en el CCP de acueducto y
    # de alcantarillado: CCP = (ISUF − Fap − IPUF*)·N. Solo cuando el CCP sale de la fórmula.
    f = ccp.get(conn, empresa_id)
    fap_val = float(f["fap"]) if (f and f["fap"] is not None) else None
    fap_aplica = bool(f and f["aplica"] and fap_val)
    # IPUF real (por unidad) del acueducto, para estimar el de alcantarillado.
    ipuf_real_ac = None
    for s, d in datos.items():
        if _es_acueducto(s) and d["ap"] > 0 and d["n"] > 0:
            ipuf_real_ac = (d["ap"] - d["af"]) / d["n"]
            break
    res = {}
    for s, d in datos.items():
        n, af, ap = d["n"], d["af"], d["ap"]
        fila = {"servicio": s, "anios": anios, "meses": d["meses"], "n": n, "af": af, "ap": ap,
                "icuf": None, "ipuf_real": None, "isuf": None, "ipuf_estandar": ipuf_estrella,
                "perdidas_reales": None, "perdidas_estandar": (ipuf_estrella * n if n > 0 else None),
                "ccp": None, "sobre_estandar": None, "recuperacion": None, "castigo": None,
                "estimado": False, "usa_ap": ap > 0, "fap": None, "isuf_ajustado": None,
                "ccp_sin_fap": None, "fap_aplicado": False, "falta": []}
        if n <= 0:
            fila["falta"].append("suscriptores (Σ suscriptores-mes = 0)")
        if af <= 0:
            fila["falta"].append("m³ facturados")
        if n > 0:
            fila["icuf"] = af / n

        if _es_alcantarillado(s) and ap <= 0:
            # Sin macromedición propia: se estima con el IPUF real del acueducto.
            if ipuf_real_ac is not None and n > 0 and af > 0:
                fila["estimado"] = True
                fila["ipuf_real"] = ipuf_real_ac
                fila["isuf"] = fila["icuf"] + ipuf_real_ac
                fila["perdidas_reales"] = ipuf_real_ac * n
                fila["ccp"] = af + (ipuf_real_ac - ipuf_estrella) * n
            elif af > 0:
                fila["ccp"] = af
                fila["falta"].append("macromedición de ACUEDUCTO (para estimar el IPUF de alcantarillado)")
        elif ap > 0 and n > 0:
            # Servicio con macromedición propia (acueducto): fórmula directa, sin tope.
            fila["ipuf_real"] = (ap - af) / n
            fila["isuf"] = ap / n
            fila["perdidas_reales"] = max(ap - af, 0.0)
            fila["ccp"] = ap - ipuf_estrella * n          # = AF + (pérdidas reales − estándar)
        elif af > 0:
            fila["ccp"] = af
            if _es_acueducto(s):
                fila["falta"].append("m³ producidos (macromedición)")

        # Fap: el CCP de fórmula se guarda sin Fap (para mostrarlo) y se le descuenta Fap·N.
        if f and fap_val is not None:
            fila["fap"] = fap_val
            fila["fap_meta"] = {"ivh": f["ivh"], "metodologia": f["metodologia"],
                                "cumplio_meta": f["cumplio_meta"], "ipuf_real_fap": f["ipuf_real"],
                                "aplica": f["aplica"]}
            if fila["isuf"] is not None:
                fila["isuf_ajustado"] = fila["isuf"] - fap_val
        if fila["ccp"] is not None:
            fila["ccp_sin_fap"] = fila["ccp"]
            if fap_aplica and fila["isuf"] is not None and n > 0:
                fila["ccp"] = fila["ccp"] - fap_val * n
                fila["fap_aplicado"] = True

        # Derivados del CCP: pérdidas sobre el estándar, recuperación (AF/CCP) y castigo.
        if fila["ccp"] is not None:
            fila["sobre_estandar"] = fila["ccp"] - af
            if fila["ccp"] > 0:
                fila["recuperacion"] = af / fila["ccp"]
                fila["castigo"] = 1.0 - af / fila["ccp"]
        res[s] = fila
    return res


def senda(conn, empresa_id):
    """Senda del IPUF* por año tarifario según el segmento (período de inicio + 6 años)."""
    seg = conn.execute(text("SELECT segmento_id FROM empresa WHERE id=:e"),
                       {"e": empresa_id}).scalar()
    ipuf_ini = rc.ipuf_estrella(conn, empresa_id)
    s = SENDA_IPUF.get(seg)
    filas = [{"periodo": "Período de inicio", "anio": "jul–dic 2026", "ipuf": ipuf_ini,
              "calculado": True}]
    if s:
        for i, v in enumerate(s, start=1):
            filas.append({"periodo": f"Año tarifario {i}", "anio": str(2026 + i),
                          "ipuf": float(v), "calculado": False})
        conocida = True
    else:
        conocida = False
    return {"segmento": seg, "filas": filas, "conocida": conocida,
            "estandar": ESTANDAR_IPUF, "ipuf_inicio": ipuf_ini}


# Geometría de las gráficas (escala uniforme, sin distorsión).
GW, GH, GML, GMR, GMT, GMB = 600.0, 110.0, 50.0, 8.0, 8.0, 8.0


def _mil(v):
    try:
        return f"{int(round(v)):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "—"


def _dec(v):
    try:
        return f"{v:.1f}".replace(".", ",")
    except (TypeError, ValueError):
        return "—"


def _rango(vals):
    """Rango del eje Y ajustado a los datos (no arranca en 0, para ver la variación)."""
    vals = [v for v in vals if v is not None]
    if not vals:
        return 0.0, 1.0
    lo, hi = min(vals), max(vals)
    if hi <= lo:
        return (lo * 0.97, lo * 1.03) if lo else (0.0, 1.0)
    pad = (hi - lo) * 0.18
    return max(0.0, lo - pad), hi + pad


def _coords(vals, vmin, vmax, n):
    span = (vmax - vmin) or 1.0
    pw, ph = GW - GML - GMR, GH - GMT - GMB
    out = []
    for i, v in enumerate(vals):
        x = GML + (i / (n - 1) if n > 1 else 0.5) * pw
        y = GMT + (1 - (v - vmin) / span) * ph
        out.append((round(x, 1), round(y, 1)))
    return out


def _chart(series, labels, fmt):
    """Arma una gráfica de líneas (eje ajustado). `series`: [{name,color,vals,show}]."""
    allv = [v for s in series if s["show"] for v in s["vals"]]
    vmin, vmax = _rango(allv)
    out = {"vmin": vmin, "vmax": vmax, "vmin_lbl": fmt(vmin), "vmax_lbl": fmt(vmax), "series": []}
    for s in series:
        if not s["show"]:
            continue
        xy = _coords(s["vals"], vmin, vmax, len(labels))
        out["series"].append({"name": s["name"], "color": s["color"],
                              "poly": " ".join(f"{x},{y}" for x, y in xy),
                              "dots": [[x, y] for x, y in xy],
                              "ult": s["vals"][-1] if s["vals"] else 0})
    return out


# Geometría de las gráficas de BARRAS (comparación por año base).
BW, BH, BML, BMR, BMT, BMB = 600.0, 150.0, 10.0, 8.0, 24.0, 22.0


def _barras(grupos, series, fmt):
    """Gráfica de barras agrupadas: un grupo por indicador (ICUF/IPUF/ISUF o AF/AP) y, dentro de
    cada grupo, una barra por año base, para comparar 2024 vs 2025. `series`: [{name,color,vals}]."""
    allv = [v for s in series for v in s["vals"] if v is not None]
    vmax = max(allv) if allv else 1.0
    if vmax <= 0:
        vmax = 1.0
    pw, ph = BW - BML - BMR, BH - BMT - BMB
    ng, ns = max(len(grupos), 1), max(len(series), 1)
    gw = pw / ng
    bw = gw * 0.78 / ns
    out = []
    for gi, glab in enumerate(grupos):
        gx = BML + gi * gw
        bars = []
        for si, s in enumerate(series):
            v = s["vals"][gi] if gi < len(s["vals"]) else None
            if v is None:
                continue
            x = gx + gw * 0.11 + si * bw
            h = (max(v, 0.0) / vmax) * ph
            bars.append({"x": round(x, 1), "y": round(BMT + ph - h, 1),
                         "w": round(bw * 0.9, 1), "h": round(h, 1),
                         "color": s["color"], "lbl": fmt(v), "name": s["name"]})
        out.append({"label": glab, "cx": round(gx + gw / 2, 1), "bars": bars})
    return {"W": BW, "H": BH, "x0": BML, "x1": BML + pw, "y0": BMT, "y1": BMT + ph,
            "vmax_lbl": fmt(vmax), "grupos": out,
            "leyenda": [{"name": s["name"], "color": s["color"]} for s in series]}


def serie_mensual(conn, empresa_id, servicio, anios=None):
    """Serie mensual (cronológica) de AF, AP y los indicadores ICUF/IPUF/ISUF del servicio, sobre la
    ventana de años base `anios` (lista; para el período de inicio, [2024, 2025]). Los meses del eje
    los define el comercial (N/AF), así que un mes con producción pero sin comercial no aparece como
    cero. El total/N usa el conjunto (cod_dane='')."""
    anios = list(anios or [])
    fa = " AND anio = ANY(:aa)" if anios else ""
    pp = {"e": empresa_id, "s": servicio}
    if anios:
        pp["aa"] = anios
    com = {(r["anio"], r["mes"]): (float(r["n"] or 0), float(r["af"] or 0)) for r in conn.execute(text(
        "SELECT anio, mes, COALESCE(suscriptores,0) n, COALESCE(m3_facturados,0) af "
        "FROM carga_mensual WHERE empresa_id=:e AND servicio=:s AND cod_dane=''" + fa), pp).mappings().all()}
    mm = {(r["anio"], r["mes"]): float(r["ap"] or 0) for r in conn.execute(text(
        "SELECT anio, mes, COALESCE(SUM(m3_producido),0) ap FROM macromedicion "
        "WHERE empresa_id=:e AND servicio=:s" + fa + " GROUP BY anio, mes"), pp).mappings().all()}
    pers = sorted(com)        # el eje lo define el comercial (evita meses fantasma en cero)
    if not pers:
        return None
    af = [com.get(k, (0, 0))[1] for k in pers]
    ap = [mm.get(k, 0.0) for k in pers]
    n = [com.get(k, (0, 0))[0] for k in pers]
    icuf = [(af[i] / n[i]) if n[i] else 0.0 for i in range(len(pers))]
    ipuf = [((ap[i] - af[i]) / n[i]) if (n[i] and ap[i] > 0) else 0.0 for i in range(len(pers))]
    isuf = [(ap[i] / n[i]) if (n[i] and ap[i] > 0) else 0.0 for i in range(len(pers))]
    hay_ap = any(v > 0 for v in ap)
    labels = [f"{MESES.get(m, m)}·{str(a)[2:]}" for (a, m) in pers]
    return {
        "labels": labels, "hay_ap": hay_ap,
        "W": GW, "H": GH, "x0": GML, "x1": GW - GMR, "y0": GMT, "y1": GH - GMB,
        "vol": _chart([{"name": "Producida", "color": "#3b6ea5", "vals": ap, "show": hay_ap},
                       {"name": "Facturada", "color": "#1f7a6b", "vals": af, "show": True}], labels, _mil),
        "ind": _chart([{"name": "ICUF", "color": "#1f7a6b", "vals": icuf, "show": True},
                       {"name": "IPUF", "color": "#b5651d", "vals": ipuf, "show": hay_ap},
                       {"name": "ISUF", "color": "#7a4fa0", "vals": isuf, "show": hay_ap}], labels, _dec),
    }


def _ipuf_de_periodo(conn, empresa_id, sel):
    """IPUF* del período seleccionado: en el inicio, el del segmento; en el año tarifario k, el de
    la senda (SENDA_IPUF); si la senda no está declarada para el segmento, el del inicio."""
    base = rc.ipuf_estrella(conn, empresa_id)
    if sel.get("es_inicio"):
        return base
    seg = conn.execute(text("SELECT segmento_id FROM empresa WHERE id=:e"), {"e": empresa_id}).scalar()
    s = SENDA_IPUF.get(seg)
    k = sel.get("orden", 0)
    if s and k >= 1:
        return float(s[min(k, len(s)) - 1])
    return base


def resumen(conn, empresa_id, per_clave=None, servicio=None):
    """Paquete para la vista CCP. Se elige un AÑO TARIFARIO cualquiera (período de inicio o años 1–10)
    y la información se muestra para los DOS años de su línea base POR SEPARADO, para compararlos
    (no se agregan). En el período de inicio esos años son 2024 (base de CMA/CMO, i-2) y 2025 (base de
    CMICT/CMI, i-1). `servicio` (opcional) restringe a un servicio (selector)."""
    sel = per.POR_CLAVE.get(per_clave) or per.POR_CLAVE["inicio"]
    anios_base = sel["anios_base"]
    ipuf_sel = _ipuf_de_periodo(conn, empresa_id, sel)
    # Indicadores de CADA año base por separado (reutiliza indicadores() con un solo año).
    por_anio = {a: indicadores(conn, empresa_id, [a], ipuf_sel) for a in anios_base}
    servicios = sorted({s for d in por_anio.values() for s in d})
    serv_sel = servicio if servicio in servicios else None
    serv_vista = [s for s in servicios if (not serv_sel or s == serv_sel)]
    # Gráficas de BARRAS: comparan los dos años base por indicador (ICUF/IPUF/ISUF y AF/AP).
    col_anio = ["#1f7a6b", "#b5651d"]
    barras = {}
    for s in serv_vista:
        hay_ap = any((por_anio[a].get(s) or {}).get("ap", 0) > 0 for a in anios_base)
        vol_grupos = ["AF (facturada)"] + (["AP (producida)"] if hay_ap else [])
        vol_series = [{"name": str(a), "color": col_anio[i % len(col_anio)],
                       "vals": [(por_anio[a].get(s) or {}).get("af")]
                               + ([(por_anio[a].get(s) or {}).get("ap")] if hay_ap else [])}
                      for i, a in enumerate(anios_base)]
        ind_series = [{"name": str(a), "color": col_anio[i % len(col_anio)],
                       "vals": [(por_anio[a].get(s) or {}).get("icuf"),
                                (por_anio[a].get(s) or {}).get("ipuf_real"),
                                (por_anio[a].get(s) or {}).get("isuf")]}
                      for i, a in enumerate(anios_base)]
        barras[s] = {"vol": _barras(vol_grupos, vol_series, _mil),
                     "ind": _barras(["ICUF", "IPUF", "ISUF"], ind_series, _dec)}
    hay = any((por_anio[a].get(s) or {}).get("af") for a in anios_base for s in servicios)
    # Rol de cada año de la línea base: i-2 alimenta CMA/CMO; i-1 alimenta CMICT/CMI.
    roles = ["base de CMA y CMO (i-2)", "base de CMICT y CMI (i-1)"]
    anio_cols = [{"anio": a, "rol": roles[i] if i < len(roles) else ""} for i, a in enumerate(anios_base)]
    # Metadatos por servicio (agregados sobre los años base) para simplificar la plantilla.
    serv_meta = {}
    for s in serv_vista:
        est = any((por_anio[a].get(s) or {}).get("estimado") for a in anios_base)
        falta = []
        for a in anios_base:
            for x in (por_anio[a].get(s) or {}).get("falta", []):
                if x not in falta:
                    falta.append(x)
        serv_meta[s] = {"estimado": est, "falta": falta}
    return {"periodo": sel, "periodos": per.PERIODOS, "anios_base": anios_base,
            "anios_base_lbl": "–".join(str(a) for a in anios_base), "anio_cols": anio_cols,
            "por_anio": por_anio, "servicios": servicios, "servicio": serv_sel,
            "servicios_vista": serv_vista, "serv_meta": serv_meta, "barras": barras,
            "ipuf_estrella": ipuf_sel, "hay_datos": hay, "senda": senda(conn, empresa_id), "art": ART}
