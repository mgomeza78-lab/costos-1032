# -*- coding: utf-8 -*-
"""CMI_POIR de la Res. CRA 1032 (ex ante) y su balance anual de cobrado vs. ejecutado.

CMI = CMI_BCR + CMI_POIR (art. 2.1.2.1.3.5.1). El CMI_POIR remunera, desde el año tarifario 1
(2027), los activos que el prestador PLANEA construir en el horizonte de 5 años (art. .14). Por
ahora se calcula por SERVICIO (total de la empresa); la apertura por APS queda pendiente.

Por activo j del POIR (art. .16), en pesos de dic del año 0 (dic-2026 para el primer POIR):
    cap      = VAP / PR                         cuota anual de recuperación
    spr      = VAP en el año op+1; luego baja una cap por año
    CI_ACTⱼ  = Σ_{at=op+1..5} [cap + r·spr_{at−1}] / 5      (nivelado en los 5 años)
  · op = año tarifario de entrada en operación proyectada (1..5); un activo con op = 5 tiene la
    sumatoria vacía → CI_ACT = 0 (fórmula literal, confirmada por el usuario).
  · La cuota no supera el saldo: si PR < años remanentes, la recuperación se detiene al llegar a 0
    (la norma no lo dice expresamente; evita saldos negativos).

CMI del activo en el año i (art. .15):  CMI_POIR_ACTᵢ,ⱼ = CI_ACTⱼ / CCPᵢ₋₁ × fa
    fa = IPC dic i−1 / IPC dic año 0, "una vez transcurrido el primer año" (año 1 → fa = 1).
CMI_POIRᵢ = Σ de los activos aún no vencidos (op ≥ i): al recalcular el año i se descuentan los
activos planeados en el año i−1 (art. .14 par. 3), que pasan al balance.

Balance de cada activo al cierre de su año op (art. .17):
    VRecⱼ = Σ_{at=1..op} CMI_POIR_ACT_at,ⱼ × CCP_at × fa_{at,op} × (1+r)^(op−at)
      fa_{at,op} = IPC dic op / IPC dic (at−1): lleva el CMI del año at (pesos dic at−1) a pesos
      de dic del año op.
    Si entró en operación en el año op: VPR = VCost − VRec → pasa a la BCR (CMI_BCR).
    Si no entró: VPR = 0 − VRec (negativo) → se descuenta de la BCR (art. 2.1.2.1.5.2.1.2).

Condición (art. .14 par. 1): quien aplicó la 688 solo incluye CMI_POIR si ejecutó ≥ 80 % del
POIR 688 al 30-jun-2026 (por servicio); quien aplicaba la 825, o no tuvo POIR, no tiene condición.
"""
import re
from datetime import date

from sqlalchemy import text

import periodos as per

HORIZONTE = 5
ANIO_0 = per.ANIO_INICIO            # año cero del horizonte del primer POIR (dic-2026)
UMBRAL_688 = 0.80
SERVICIOS = {"acueducto": "Acueducto", "alcantarillado": "Alcantarillado"}
COLS_PLAN = ["codigo_poir", "nombre", "servicio", "valor_planeado", "anio_operacion", "plazo_recuperacion",
             "componente_sistema", "meta_asociada", "observacion"]
COLS_EJEC = ["codigo_poir", "fecha_real_operacion", "vcost"]
_SERV = {"ac": "acueducto", "acueducto": "acueducto", "al": "alcantarillado", "alc": "alcantarillado",
         "alcantarillado": "alcantarillado"}


# ───────────────────────── núcleo (sin BD) ─────────────────────────
def ci_act(vap, op, pr, r):
    """Costo anual de inversión nivelado del activo (art. 2.1.2.1.3.5.16)."""
    if not vap or not pr or op is None or not 1 <= op <= HORIZONTE:
        return 0.0
    cap = vap / pr
    spr, tot = float(vap), 0.0
    for _at in range(op + 1, HORIZONTE + 1):
        cuota = min(cap, max(spr, 0.0))
        tot += cuota + r * max(spr, 0.0)
        spr -= cuota
    return tot / HORIZONTE


def fa_anio(ipc_dic, i):
    """fa del año tarifario i (art. .15): 1 en el año 1; luego IPC dic i−1 / IPC dic año 0."""
    if i <= 1:
        return 1.0
    a, b = ipc_dic.get(ANIO_0 + i - 1), ipc_dic.get(ANIO_0)
    return (a / b) if (a and b) else None


def calcular(activos, ccp_anual, ipc_dic, r, habilitado=None):
    """CMI_POIR por activo y por año, y balance de los activos vencidos.

    activos:   [{"id","codigo","nombre","servicio","vap","op","pr","fecha_real","vcost"}]
    ccp_anual: {k: {servicio: CCP del año tarifario k en m³/año}} (k = 0 es el período de inicio
               llevado a 12 meses); CCPᵢ₋₁ del año i es ccp_anual[i−1].
    ipc_dic:   {año calendario: IPC de diciembre}
    habilitado: {servicio: bool} — condición del art. .14 par. 1. Un servicio que no puede incluir el
               CMI_POIR no lo cobra: sin CMI ni balance (sus obras entran a la BCR como activos nuevos).
    Devuelve {"activos": [...], "por_anio": {i: {servicio: CMI_POIR}}, "avisos": [...]}."""
    avisos, por_anio, out = [], {}, []
    for a in activos:
        op, s = a.get("op"), a["servicio"]
        d = dict(a)
        d["ci_act"] = ci_act(a.get("vap"), op, a.get("pr"), r)
        d["cmi"] = {}
        d["habilitado"] = (habilitado or {}).get(s, True)
        d["vrec"] = d["vpr"] = None
        d["entro"] = bool(a.get("fecha_real") and op and a["fecha_real"].year == ANIO_0 + op)
        if not d["habilitado"]:
            out.append(d)
            continue
        for i in range(1, HORIZONTE + 1):
            if op is None or i > op:
                continue                         # vencido: sale del CMI_POIR (art. .14 par. 3)
            ccp, fa = (ccp_anual.get(i - 1) or {}).get(s), fa_anio(ipc_dic, i)
            v = (d["ci_act"] / ccp * fa) if (ccp and fa is not None) else None
            d["cmi"][i] = v
            if v is not None:
                por_anio.setdefault(i, {}).setdefault(s, 0.0)
                por_anio[i][s] += v
        # Balance al cierre del año op (solo si ya transcurrió y hay datos).
        if op:
            partes, falta = 0.0, None
            for at in range(1, op + 1):
                cmi_at, ccp_at = d["cmi"].get(at), (ccp_anual.get(at) or {}).get(s)
                i_op, i_at = ipc_dic.get(ANIO_0 + op), ipc_dic.get(ANIO_0 + at - 1)
                if cmi_at is None or not ccp_at or not i_op or not i_at:
                    falta = at; break
                partes += cmi_at * ccp_at * (i_op / i_at) * (1 + r) ** (op - at)
            if falta is None:
                d["vrec"] = partes
                vcost = float(a["vcost"]) if (d["entro"] and a.get("vcost") is not None) else 0.0
                if d["entro"] and a.get("vcost") is None:
                    avisos.append(f"{a.get('codigo')}: entró en operación pero no tiene VCost cargado; se toma 0.")
                d["vpr"] = vcost - partes
            d["falta_anio"] = falta
        out.append(d)
    return {"activos": out, "por_anio": por_anio, "avisos": avisos}


def ajustes_bcr(resultado, hasta_op):
    """Movimientos de la BCR por el balance del POIR, por período del año op: {clave: {servicio: [...]}}.
    Positivo (entró) → nuevo activo de la BCR con VA = VPR y PRR = PR. Negativo → descuento."""
    out = {}
    for d in resultado["activos"]:
        op = d.get("op")
        if not op or op > hasta_op or d.get("vpr") is None:
            continue
        out.setdefault(f"a{op}", {}).setdefault(d["servicio"], []).append(
            {"id": d.get("codigo"), "nombre": d.get("nombre"), "vpr": d["vpr"], "prr": d.get("pr"),
             "entro": d["entro"]})
    return out


# ───────────────────────── lectura de archivos ─────────────────────────
def _num(x):
    if x is None:
        return None
    s = str(x).strip().replace("$", "").replace(" ", "")
    if s == "":
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") > 1 or re.fullmatch(r"-?\d{1,3}\.\d{3}", s):
        s = s.replace(".", "")           # puntos de miles (es-CO): 1.234.567 · 900.000
    try:
        return float(s)
    except ValueError:
        return None


def _fecha(x):
    s = str(x or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    raise ValueError(f"fecha no reconocida «{s}»")


def validar_plan(filas):
    """(proyectos, errores) del POIR 1032. anio_operacion: año calendario (2027–2031) u op (1–5)."""
    if not filas:
        return [], ["el archivo no tiene filas de datos"]
    faltan = {"codigo_poir", "servicio", "valor_planeado", "anio_operacion", "plazo_recuperacion"} - set(filas[0])
    if faltan:
        return [], [f"faltan columnas obligatorias: {', '.join(sorted(faltan))}"]
    out, err = [], []
    for i, r in enumerate(filas, start=2):
        if not any(str(v or "").strip() for v in r.values()):
            continue
        e = []
        cod = str(r.get("codigo_poir") or "").strip()
        serv = _SERV.get(str(r.get("servicio") or "").strip().lower())
        vap, pr = _num(r.get("valor_planeado")), _num(r.get("plazo_recuperacion"))
        ao = _num(r.get("anio_operacion"))
        op = None
        if ao is not None:
            ao = int(ao)
            op = ao - ANIO_0 if ao > 100 else ao
        if not cod:
            e.append("sin codigo_poir")
        if not serv:
            e.append(f"servicio «{r.get('servicio')}» no es acueducto ni alcantarillado")
        if vap is None or vap < 0:
            e.append(f"valor_planeado «{r.get('valor_planeado')}» no válido")
        if pr is None or pr <= 0:
            e.append(f"plazo_recuperacion «{r.get('plazo_recuperacion')}» no válido")
        if op is None or not 1 <= op <= HORIZONTE:
            e.append(f"anio_operacion «{r.get('anio_operacion')}» fuera del horizonte ({ANIO_0 + 1}–{ANIO_0 + HORIZONTE})")
        if e:
            err.append(f"fila {i}: " + "; ".join(e)); continue
        out.append({"codigo_poir": cod, "nombre": (str(r.get("nombre") or "").strip() or cod), "servicio": serv,
                    "valor_planeado": vap, "fecha_planeada_operacion": date(ANIO_0 + op, 12, 31),
                    "vida_util": pr, "componente_sistema": (str(r.get("componente_sistema") or "").strip() or None),
                    "meta_asociada": (str(r.get("meta_asociada") or "").strip() or None),
                    "observacion": (str(r.get("observacion") or "").strip() or None),
                    "clasificacion": "CMI_POIR", "origen": "POIR_nuevo", "marco": "1032"})
    if not out and not err:
        err.append("el archivo no tiene filas de datos")
    return out, err


def validar_ejecucion(filas):
    """(filas, errores) de la ejecución: codigo_poir, fecha_real_operacion, vcost (sin aportes bajo condición)."""
    if not filas:
        return [], ["el archivo no tiene filas de datos"]
    if "codigo_poir" not in filas[0]:
        return [], ["falta la columna obligatoria codigo_poir"]
    out, err = [], []
    for i, r in enumerate(filas, start=2):
        if not any(str(v or "").strip() for v in r.values()):
            continue
        e = []
        cod = str(r.get("codigo_poir") or "").strip()
        vc = _num(r.get("vcost"))
        try:
            f = _fecha(r.get("fecha_real_operacion"))
        except ValueError as ex:
            f = None; e.append(str(ex))
        if not cod:
            e.append("sin codigo_poir")
        if r.get("vcost") not in (None, "") and (vc is None or vc < 0):
            e.append(f"vcost «{r.get('vcost')}» no válido")
        if e:
            err.append(f"fila {i}: " + "; ".join(e)); continue
        out.append({"codigo_poir": cod, "fecha_real_operacion": f, "vcost": vc})
    if not out and not err:
        err.append("el archivo no tiene filas de datos")
    return out, err


# ───────────────────────── acceso a datos ─────────────────────────
def activos(conn, empresa_id):
    rows = conn.execute(text(
        "SELECT id, codigo_poir, nombre, servicio, valor_planeado, fecha_planeada_operacion, vida_util, "
        "       fecha_real_operacion, vcost, meta_asociada, componente_sistema "
        "FROM proyecto_inversion WHERE empresa_id=:e AND marco='1032' AND clasificacion='CMI_POIR' "
        "ORDER BY servicio, fecha_planeada_operacion, codigo_poir"), {"e": empresa_id}).mappings().all()
    out = []
    for r in rows:
        fpo = r["fecha_planeada_operacion"]
        out.append({"id": r["id"], "codigo": r["codigo_poir"], "nombre": r["nombre"], "servicio": r["servicio"],
                    "vap": float(r["valor_planeado"]) if r["valor_planeado"] is not None else None,
                    "op": (fpo.year - ANIO_0) if fpo else None,
                    "pr": float(r["vida_util"]) if r["vida_util"] is not None else None,
                    "fecha_real": r["fecha_real_operacion"],
                    "vcost": float(r["vcost"]) if r["vcost"] is not None else None,
                    "meta": r["meta_asociada"], "componente": r["componente_sistema"]})
    return out


def guardar_plan(conn, empresa_id, proyectos, usuario_id):
    import inversiones_service as inv
    n = 0
    for p in proyectos:
        _id, e = inv.crear_proyecto(conn, empresa_id, dict(p, creado_por=usuario_id))
        if e:
            raise ValueError(f"{p['codigo_poir']}: {e}")
        n += 1
    return n


def guardar_ejecucion(conn, empresa_id, filas):
    """Actualiza fecha real y VCost por código POIR (solo del POIR 1032). Devuelve (n, no_encontrados)."""
    n, faltan = 0, []
    for f in filas:
        rc = conn.execute(text(
            "UPDATE proyecto_inversion SET fecha_real_operacion=:f, vcost=:v, actualizado_en=now() "
            "WHERE empresa_id=:e AND codigo_poir=:c AND marco='1032'"),
            {"e": empresa_id, "c": f["codigo_poir"], "f": f["fecha_real_operacion"], "v": f["vcost"]}).rowcount
        if rc:
            n += 1
        else:
            faltan.append(f["codigo_poir"])
    return n, faltan


def condicion_688(conn, empresa_id):
    """{servicio: {"aplica": bool, "pct": %, "motivo": str}} — art. 2.1.2.1.3.5.14 par. 1."""
    import bcr_service as bcr
    met = conn.execute(text("SELECT metodologia_anterior FROM empresa WHERE id=:e"), {"e": empresa_id}).scalar()
    if (met or "688").strip() == "825":
        return {s: {"aplica": True, "pct": None, "motivo": "aplicaba la Res. 825: sin condición de cumplimiento"}
                for s in SERVICIOS}
    cum = bcr.poir_cumplimiento(conn, empresa_id)
    out = {}
    for d in cum.get("servicios", []):
        if not d.get("hay"):
            out[d["servicio"]] = {"aplica": True, "pct": 1.0, "motivo": "sin POIR en la 688: cumplimiento 100 %"}
        elif d.get("pct") is None:
            out[d["servicio"]] = {"aplica": False, "pct": None, "motivo": "no se pudo calcular el cumplimiento del POIR 688"}
        else:
            ok = d["pct"] >= UMBRAL_688
            out[d["servicio"]] = {"aplica": ok, "pct": d["pct"],
                                  "motivo": f"cumplimiento POIR 688 {d['pct'] * 100:.1f}".replace('.', ',')
                                            + f" % ({'≥' if ok else '<'} 80 %)"}
    return out


def ipc_dic_serie(conn):
    return {int(a): float(v) for a, v in conn.execute(text(
        "SELECT anio, indice FROM indice_ipc WHERE mes=12 AND indice IS NOT NULL")).all()}


def vista(conn, empresa_id, r_emp, ccp_anual=None):
    """Lo que muestra la sección POIR 1032: plan con CI_ACT y CMI_POIR por año, condición y balance."""
    import bcr_anual_service as bca
    if ccp_anual is None:
        ccp_anual = bca.ccp_anual(conn, empresa_id, HORIZONTE)
    act = activos(conn, empresa_id)
    cond = condicion_688(conn, empresa_id)
    res = calcular(act, ccp_anual, ipc_dic_serie(conn), r_emp or 0.0,
                   {s: c["aplica"] for s, c in cond.items()})
    tot = {}
    for d in res["activos"]:
        t = tot.setdefault(d["servicio"], {"vap": 0.0, "ci": 0.0, "n": 0})
        t["vap"] += d.get("vap") or 0.0; t["ci"] += d["ci_act"]; t["n"] += 1
    return dict(res, condicion=cond, totales=tot, ccp_anual=ccp_anual, r=r_emp,
                anios=list(range(1, HORIZONTE + 1)), anio0=ANIO_0, cols_plan=COLS_PLAN, cols_ejec=COLS_EJEC)
