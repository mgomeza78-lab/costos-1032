# -*- coding: utf-8 -*-
"""BCR expost (CMI_BCR) de los años tarifarios 1–10, activo por activo (Res. CRA 1032).

En el período de inicio la BCR₀ sale del balance desde la aplicación de la 688 (bcr_service,
compensada DENTRO de cada componente: `cmi_inicio(tipo='bcr')`). Desde el año tarifario 1 la BCR
al cierre del período anterior se obtiene activo por activo (art. 2.1.2.1.3.5.10):

    VAᵢ₋₁,ⱼ = [VAᵢ₋₂,ⱼ − (cakᵢ₋₂,ⱼ/CCPᵢ₋₂)·CCPᵢ₋₁ − (VAᵢ₋₂,ⱼ·r/CCPᵢ₋₂)·(CCPᵢ₋₁ − CCPᵢ₋₂/per)] · fa
    ó  VAᵢ₋₁,ⱼ = VAEOᵢ₋₁,ⱼ   (activo que entró en operación en el año i−1)

  · cakᵢ₋₂,ⱼ = VAᵢ₋₂,ⱼ / PRRᵢ₋₂,ⱼ (art. 2.1.2.1.3.5.11; PRR < 1 → 1). Terrenos: sin cuota.
  · CCPᵢ₋₁ = CCP del período anterior, con lo que cargó el usuario (art. 2.1.2.1.3.3.1); para el
    año 1 es el del período de inicio (jul–dic 2026). CCPᵢ₋₂ = el CCP con que se calculó el CMI
    cobrado en ese período; para el año 1, el de 2025.
  · per = 12 / meses de aplicación en el período anterior (2 si fue el período de inicio).
  · fa = IPC dic i−1 / IPC dic i−2.
  · VAEO = valor de adquisición (pesos de dic i−1), soportado en los estados financieros (par. 2).
  · Par. 1: la BCR solo incluye activos con valor pendiente por recuperar > 0; los demás salen.

Plazo de recuperación remanente (art. 2.1.2.1.3.5.12): PRRᵢ₋₁ = PRRᵢ₋₂ − AT (AT = 0,5 para el año
1; 1 después), en años y redondeado al entero mayor. Activos nuevos: PRR = PR (par. 1). Con
saldo y PRR ≤ 0 → PRR = 1 (par. 3).

CI = Σ cakⱼ + BCR·r ;  CMI_BCR = CI / CCP.

El CMI_POIR (plan cobrado ex ante y su balance de cobrado vs. ejecutado) es un módulo aparte.
"""
import math
import re
from datetime import date

from sqlalchemy import text

import periodos as per

SERVICIOS = {"acueducto": "Acueducto", "alcantarillado": "Alcantarillado"}
COLUMNAS = ["id_activo", "nombre", "servicio", "valor", "fecha_operacion", "vida_util", "observacion"]
_SERV = {"ac": "acueducto", "acueducto": "acueducto", "al": "alcantarillado", "alc": "alcantarillado",
         "alcantarillado": "alcantarillado"}
_EPS = 0.5          # pesos: saldo por debajo de esto se considera sin valor pendiente


# ───────────────────────── lectura del archivo ─────────────────────────
def _num(x):
    """Número en formato es-CO o US (1.234.567,89 · 1,234,567.89 · 1234567.89); None si no es número."""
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
    """Fecha 'AAAA-MM-DD', 'AAAA-MM', 'DD/MM/AAAA' o '2026-09-15 00:00:00' (Excel); None si vacía.
    Lanza ValueError si trae algo que no es fecha."""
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


def validar_filas(filas):
    """(altas, errores). Valida TODO antes de guardar: si hay errores no se carga nada."""
    if not filas:
        return [], ["el archivo no tiene filas de datos"]
    faltan = {"id_activo", "servicio", "valor"} - set(filas[0].keys())
    if faltan:
        return [], [f"faltan columnas obligatorias: {', '.join(sorted(faltan))}"]
    altas, errores = [], []
    for i, r in enumerate(filas, start=2):          # fila 1 = encabezado
        if not any(str(v or "").strip() for v in r.values()):
            continue
        ida = str(r.get("id_activo") or "").strip()
        serv = _SERV.get(str(r.get("servicio") or "").strip().lower())
        valor = _num(r.get("valor"))
        vida = _num(r.get("vida_util"))
        e = []
        if not ida:
            e.append("sin id_activo")
        if not serv:
            e.append(f"servicio «{r.get('servicio')}» no es acueducto ni alcantarillado")
        if valor is None:
            e.append(f"valor «{r.get('valor')}» no es un número")
        elif valor < 0:
            e.append("valor negativo")
        try:
            f = _fecha(r.get("fecha_operacion"))
        except ValueError as ex:
            f = None; e.append(str(ex))
        if vida is None:
            e.append("sin vida_util (años)")
        elif vida <= 0:
            e.append("vida_util debe ser mayor que 0")
        if e:
            errores.append(f"fila {i}: " + "; ".join(e))
            continue
        altas.append({"id_activo": ida, "nombre": (str(r.get("nombre") or "").strip() or None),
                      "servicio": serv, "valor": valor, "fecha": f, "vida_util": vida,
                      "observacion": (str(r.get("observacion") or "").strip() or None)})
    if not altas and not errores:
        errores.append("el archivo no tiene filas de datos")
    return altas, errores


# ───────────────────────── núcleo del cálculo (sin BD) ─────────────────────────
def prr_efectivo(prr):
    """PRR para la cuota: entero mayor, mínimo 1 (arts. 2.1.2.1.3.5.11 y .12 par. 3). None = terreno."""
    if prr is None:
        return None
    return max(math.ceil(round(prr, 9)), 1)


def _cuota(a):
    pe = prr_efectivo(a["prr"])
    return 0.0 if (a.get("terreno") or not pe) else a["va"] / pe


def _resumen(activos, r, ccp):
    bcr = sum(a["va"] for a in activos)
    cak = sum(_cuota(a) for a in activos)
    ci = cak + bcr * r
    return {"bcr": bcr, "cak": cak, "ci": ci, "ccp": ccp, "cmi_bcr": (ci / ccp) if ccp else None,
            "n": len(activos)}


def rollforward(activos0, ipc, altas, ccp_real, ccp_2025, r, hasta_orden, meses_inicio=6, poir=None):
    """Cadena de la BCR, activo por activo, desde el período de inicio hasta `hasta_orden`.

    activos0: {servicio: [{"nombre", "va", "prr", "terreno"}]}  BCR₀ compensada (dic-2025)
    ipc:      {(anio, mes): IPC}
    altas:    {clave_período: [alta, …]}   activos que entraron en operación en ese período (VAEO)
    ccp_real: {clave_período: {servicio: CCP del período (sus meses)}}         → CCPᵢ₋₁
    ccp_2025: {servicio: CCP de 2025}   CCPᵢ₋₂ del año 1 (con él se calculó el CMI del inicio)
    r:        tasa de remuneración
    meses_inicio: meses en que se aplicó la 1032 en el período de inicio (6 si desde jul-2026; menos
              si la aplicación fue tardía) → per = 12/meses (art. 2.1.2.1.3.5.10).
    Para los años 2 en adelante, CCPᵢ₋₂ es el CCP con que se calculó el CMI cobrado en el período
    anterior: el CCP real del período previo a ese, llevado a 12 meses.
    poir:     {clave_período del año op: {servicio: [{"id","nombre","vpr","prr","entro"}]}} — balance del
              CMI_POIR (art. 2.1.2.1.3.5.17): VPR > 0 de un activo que entró → nuevo activo de la BCR;
              VPR < 0 → se descuenta de la BCR por menor PRR y, a igual PRR, mayor valor
              (art. 2.1.2.1.5.2.1.2).
    Devuelve {"inicio": {servicio: resumen}, "pasos": [...], "avisos": [...]}."""
    avisos = []
    poir = poir or {}
    estado = {s: [{"id": a.get("id") or a.get("nombre") or f"{s}-{i}", "nombre": a.get("nombre"),
                   "va": float(a["va"] or 0.0),
                   "prr": (prr_efectivo(float(a["prr"])) if a.get("prr") is not None else None),
                   "terreno": bool(a.get("terreno")), "origen": "BCR₀"}
                  for i, a in enumerate(lst, 1) if (a.get("va") or 0) > 0]
              for s, lst in activos0.items()}
    res_ini = {s: _resumen(lst, r, ccp_2025.get(s)) for s, lst in estado.items()}
    pasos = []
    for k in range(1, hasta_orden + 1):
        p, ant = per.PERIODOS[k], per.PERIODOS[k - 1]
        d0, d1 = (ant["anio"] - 1, 12), (ant["anio"], 12)          # dic i−2 → dic i−1
        fa = (ipc[d1] / ipc[d0]) if (ipc.get(d0) and ipc.get(d1)) else None
        if fa is None:
            avisos.append(f"{p['etiqueta']}: falta el IPC de dic-{d0[0]} o dic-{d1[0]}; fa = 1.")
            fa = 1.0
        at = ant["meses"] / 12.0                                    # AT: 0,5 en el año 1
        m_ant = meses_inicio if ant["es_inicio"] else ant["meses"]   # meses de aplicación en i−1
        per_ = 12.0 / m_ant                                          # per: 2 si fueron 6 meses; 3 si 4
        fin_ant = date(ant["anio"], 12, 31)
        paso = {"periodo": p, "anterior": ant, "precios": d1, "precios_ant": d0, "fa": fa, "at": at,
                "per": per_, "servicios": {}}
        servicios = sorted(set(estado) | {a["servicio"] for a in altas.get(ant["clave"], [])}
                           | set((poir.get(ant["clave"]) or {}).keys()))
        for s in servicios:
            lst = estado.setdefault(s, [])
            c1 = (ccp_real.get(ant["clave"]) or {}).get(s)          # CCPᵢ₋₁
            if k == 1:
                c2 = ccp_2025.get(s)                                # CCPᵢ₋₂ del año 1 = 2025
            else:
                prev = per.PERIODOS[k - 2]
                c_prev = (ccp_real.get(prev["clave"]) or {}).get(s)
                m_prev = meses_inicio if prev["es_inicio"] else prev["meses"]
                c2 = c_prev * 12.0 / m_prev if c_prev else None
            if lst and (not c1 or not c2):
                avisos.append(f"{p['etiqueta']} · {SERVICIOS.get(s, s)}: falta el CCP "
                              f"{'del ' + ant['etiqueta'].lower() if not c1 else 'con que se calculó el CMI cobrado'}; "
                              "no se descuenta lo recuperado (solo se indexa).")
            bcr_ant = recup = ajuste = 0.0
            for a in lst:
                cak = _cuota(a)
                r_cak = (cak / c2) * c1 if (c1 and c2) else 0.0
                r_rent = (a["va"] * r / c2) * (c1 - c2 / per_) if (c1 and c2) else 0.0
                a.update({"va_ant": a["va"], "prr_ant": a["prr"], "cak_ant": cak,
                          "cmi_ant": ((cak + a["va"] * r) / c2) if c2 else None,
                          "recup": r_cak, "ajuste": r_rent})
                bcr_ant += a["va"]; recup += r_cak; ajuste += r_rent
                a["va"] = (a["va"] - r_cak - r_rent) * fa
                if a["prr"] is not None:
                    a["prr"] = max(math.ceil(round(a["prr"] - at, 9)), 1)   # par. 3: con saldo → 1
            salen = [a for a in lst if a["va"] <= _EPS]                    # par. 1: sin valor pendiente
            lst[:] = [a for a in lst if a["va"] > _EPS]
            prr1 = [a for a in lst if a["prr"] == 1 and (a["prr_ant"] or 0) <= 1 and not a["terreno"]]
            for a in lst:
                a["prr_agotado"] = a in prr1           # con saldo y PRR agotado → PRR = 1 (par. 3)
            # Balance del CMI_POIR de los activos proyectados para el año anterior (art. .14 par. 3).
            poir_entran, poir_desc, sin_absorber = [], 0.0, 0.0
            for m in (poir.get(ant["clave"]) or {}).get(s, []):
                if m["vpr"] < 0:
                    poir_desc += -m["vpr"]
                elif m["entro"] and m["vpr"] > _EPS:
                    poir_entran.append({"id": m["id"], "nombre": m.get("nombre"), "va": float(m["vpr"]),
                                        "prr": prr_efectivo(float(m["prr"])) if m.get("prr") else None,
                                        "terreno": False, "origen": f"POIR 1032 (VPR) · {ant['corto'].lower()}"})
            if poir_desc > 0:
                neg = poir_desc
                for a in sorted(lst, key=lambda a: (prr_efectivo(a["prr"]) or 10 ** 9, -a["va"])):
                    if neg <= 0:
                        break
                    take = min(a["va"], neg)
                    a["va"] -= take; a["desc_poir"] = take; neg -= take
                sin_absorber = neg
                if sin_absorber > _EPS:
                    avisos.append(f"{p['etiqueta']} · {SERVICIOS.get(s, s)}: el descuento del POIR no ejecutado supera "
                                  f"la BCR en {sin_absorber:,.0f}; no se puede incluir el CMI en la tarifa "
                                  "(art. 2.1.2.1.5.2.1.2).")
                salen += [a for a in lst if a["va"] <= _EPS]
                lst[:] = [a for a in lst if a["va"] > _EPS]
            lst.extend(poir_entran)
            # Activos que entraron en operación en el período anterior (VAEO, pesos de dic i−1).
            en_curso, nuevas, v_altas = [], [], 0.0
            for m in (x for x in altas.get(ant["clave"], []) if x["servicio"] == s):
                fe = m.get("fecha")
                if fe is None or fe > fin_ant:
                    en_curso.append(m); continue
                nueva = {"id": m["id_activo"], "nombre": m.get("nombre"), "va": float(m["valor"]),
                         "prr": prr_efectivo(float(m["vida_util"])), "terreno": False,
                         "origen": f"entró en operación · {ant['corto'].lower()}", "fecha": fe}
                lst.append(nueva); nuevas.append(nueva); v_altas += nueva["va"]
            ccp_anual = (c1 * per_) if c1 else None                 # CCP del período llevado a 12 meses
            res = _resumen(lst, r, ccp_anual)
            res.update({"poir_entran": poir_entran, "poir_vpr": sum(x["va"] for x in poir_entran),
                        "poir_desc": poir_desc, "poir_sin_absorber": sin_absorber})
            res.update({"bcr_ant": bcr_ant, "recup": recup, "ajuste": ajuste, "ccp_1": c1, "ccp_2": c2,
                        "altas": v_altas, "salen": salen, "prr1": prr1, "nuevas": nuevas, "en_curso": en_curso,
                        "activos": [dict(a, prr_ef=prr_efectivo(a["prr"]), cuota=_cuota(a)) for a in lst]})
            paso["servicios"][s] = res
        pasos.append(paso)
    return {"inicio": res_ini, "pasos": pasos, "avisos": avisos}


# ───────────────────────── acceso a datos ─────────────────────────
def altas_por_periodo(conn, empresa_id):
    """{clave_período: [alta, …]} de la empresa."""
    out = {}
    for r in conn.execute(text(
            "SELECT periodo, id_activo, nombre, servicio, valor, fecha, vida_util, observacion "
            "FROM bcr_alta WHERE empresa_id=:e ORDER BY periodo, servicio, id_activo"),
            {"e": empresa_id}).mappings().all():
        out.setdefault(r["periodo"], []).append(dict(r))
    return out


def guardar(conn, empresa_id, periodo, altas, usuario_id):
    """Reemplaza las altas del período de la empresa. Se llama solo con filas ya validadas."""
    conn.execute(text("DELETE FROM bcr_alta WHERE empresa_id=:e AND periodo=:p"),
                 {"e": empresa_id, "p": periodo})
    for m in altas:
        conn.execute(text(
            "INSERT INTO bcr_alta(empresa_id,periodo,id_activo,nombre,servicio,valor,fecha,vida_util,"
            " observacion,cargado_por) "
            "VALUES (:e,:p,:id_activo,:nombre,:servicio,:valor,:fecha,:vida_util,:observacion,:u)"),
            {"e": empresa_id, "p": periodo, "u": usuario_id, **m})
    return len(altas)


def eliminar(conn, empresa_id, periodo):
    conn.execute(text("DELETE FROM bcr_alta WHERE empresa_id=:e AND periodo=:p"),
                 {"e": empresa_id, "p": periodo})


def _ipc_serie(conn):
    return {(r[0], r[1]): float(r[2]) for r in conn.execute(text(
        "SELECT anio, mes, indice FROM indice_ipc WHERE indice IS NOT NULL")).all()}


def ccp_periodo(conn, empresa_id, p, mes_ini=None):
    """{servicio: CCP} de los meses del período `p` (art. 2.1.2.1.3.3.1), con la información comercial
    y la macromedición que cargó el usuario y el IPUF* de ese período (mismo cálculo de «CCP y
    pérdidas»). None por servicio si falta información."""
    import ccp_view
    meses = [(p["anio"], m) for m in range(mes_ini or p["mes_ini"], p["mes_fin"] + 1)]
    ipuf = ccp_view._ipuf_de_periodo(conn, empresa_id, p)
    if ipuf is None:
        return {}
    ind = ccp_view.indicadores(conn, empresa_id, [p["anio"]], ipuf, meses=meses)
    return {s: d.get("ccp") for s, d in ind.items()}


def meses_inicio_1032(conn, empresa_id):
    """(mes en que empezó la 1032 en el período de inicio, meses aplicados). Aplicación tardía → menos de 6."""
    f1032 = conn.execute(text("SELECT fecha_inicio_1032 FROM empresa WHERE id=:e"), {"e": empresa_id}).scalar()
    mes_ini = per.MES_INICIO
    if f1032 and f1032.year == per.ANIO_INICIO and f1032.month > per.MES_INICIO:
        mes_ini = f1032.month
    return mes_ini, 12 - mes_ini + 1


def ccp_reales(conn, empresa_id, hasta_orden):
    """{clave: {servicio: CCP de los meses del período}} para los períodos 0..hasta_orden−1."""
    mes_ini, _m = meses_inicio_1032(conn, empresa_id)
    return {p["clave"]: ccp_periodo(conn, empresa_id, p, mes_ini if p["es_inicio"] else None)
            for p in per.PERIODOS[:hasta_orden]}


def ccp_anual(conn, empresa_id, hasta_k):
    """{k: {servicio: CCP del año tarifario k en m³/año}} para k = 0..hasta_k (0 = período de inicio
    llevado a 12 meses con los meses aplicados)."""
    _mi, meses = meses_inicio_1032(conn, empresa_id)
    reales = ccp_reales(conn, empresa_id, hasta_k + 1)
    out = {}
    for p in per.PERIODOS[:hasta_k + 1]:
        f = 12.0 / meses if p["es_inicio"] else 12.0 / p["meses"]
        out[p["orden"]] = {s: (v * f if v else None) for s, v in (reales.get(p["clave"]) or {}).items()}
    return out


def vista(conn, empresa_id, periodo_clave, r_emp):
    """Todo lo que muestra la sección «BCR expost del año» (año tarifario 1 en adelante)."""
    import bcr_service as bcr
    import ccp_view
    pa = per.por_clave(periodo_clave)
    if pa["es_inicio"]:
        return None
    ant = per.PERIODOS[pa["orden"] - 1]
    ini = bcr.cmi_inicio(conn, empresa_id, "bcr", r_emp)
    avisos_base, activos0 = [], {}
    inventario = None       # respaldo: BCR₀ del inventario de activos (bcr_activo), compensada por componente
    for s in SERVICIOS:
        d = ini.get(s)
        if not isinstance(d, dict):
            continue
        if d.get("activos") is not None:                   # detalle por proyecto (Paso 02)
            activos0[s] = d["activos"]
            continue
        if inventario is None:
            inventario = bcr.compensacion_detalle(conn, empresa_id, r_emp)
        comps = (inventario.get(s) or {}).get("componentes") or {}
        lst = [{"id": a.get("id"), "nombre": a.get("nombre"), "va": a.get("va0_comp"), "prr": a.get("prr"),
                "terreno": "TERRENO" in f"{a.get('nombre') or ''} {a.get('origen') or ''}".upper()}
               for g in comps.values() for a in g.get("positivos", []) if (a.get("va0_comp") or 0) > 0]
        if lst:
            activos0[s] = lst
        elif d.get("bcr"):
            avisos_base.append(f"{SERVICIOS[s]}: la BCR₀ no tiene detalle por activo (ni Paso 02 ni inventario); "
                               "sin él no se puede actualizar la base activo por activo.")
    if not activos0:
        avisos_base.append("No hay BCR₀ cargada (ni el detalle de CMI por proyecto del Paso 02 ni el inventario de "
                           "activos): cárguela en los pasos del período de inicio para poder calcular la BCR del año.")
    # CCPᵢ₋₂ del año 1: el de 2025, con el IPUF* del período de inicio (con él se calculó el CMI del inicio).
    p_ini = per.PERIODOS[0]
    ipuf_ini = ccp_view._ipuf_de_periodo(conn, empresa_id, p_ini)
    ind25 = ccp_view.indicadores(conn, empresa_id, [p_ini["anios_base"][-1]], ipuf_ini) if ipuf_ini is not None else {}
    ccp_2025 = {s: (ind25.get(s) or {}).get("ccp") or (ini.get(s) or {}).get("ccp") for s in activos0}
    # CCPᵢ₋₁ de cada período anterior al activo (sus meses); aplicación tardía → per (art. 2.1.2.1.3.5.10).
    _mi, meses_inicio = meses_inicio_1032(conn, empresa_id)
    ccp_real = ccp_reales(conn, empresa_id, pa["orden"])
    altas = altas_por_periodo(conn, empresa_id)
    # Balance del CMI_POIR de los activos proyectados hasta el año anterior (art. .14 par. 3 y .17).
    import poir1032_service as poir
    res_poir = poir.calcular(poir.activos(conn, empresa_id), ccp_anual(conn, empresa_id, pa["orden"]),
                             poir.ipc_dic_serie(conn), r_emp or 0.0,
                             {sv: c["aplica"] for sv, c in poir.condicion_688(conn, empresa_id).items()})
    ajustes = poir.ajustes_bcr(res_poir, pa["orden"] - 1)
    cadena = rollforward(activos0, _ipc_serie(conn), altas, ccp_real, ccp_2025,
                         r_emp or 0.0, pa["orden"], meses_inicio, ajustes)
    cadena["avisos"] = avisos_base + cadena["avisos"]
    return {"periodo": pa, "anterior": ant, "cadena": cadena, "r": r_emp,
            "actual": cadena["pasos"][-1] if cadena["pasos"] else None,
            "altas_ant": altas.get(ant["clave"], []), "columnas": COLUMNAS}
