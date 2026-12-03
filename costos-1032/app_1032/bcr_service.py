# -*- coding: utf-8 -*-
"""Base de Capital Regulada (BCR) y proyección indicativa del CMI (Res. CRA 1032).

Inventario de activos de la BCR por los tres componentes del art. 2.1.2.1.3.5.18
(1-infraestructura, 2-inversiones ambientales y de gestión del riesgo,
3-activos administrativos y operativos). En el período de inicio la BCR del año
tarifario i-1 es la BCR₀ (art. 2.1.2.1.3.5, par. 1), calculada según el marco
anterior de cada APS (Res. 688 → art. 2.1.2.1.3.5.4; Res. 825 → art. 2.1.2.1.3.5.7).

La proyección del CMI combina el CMI_BCR (remuneración de la BCR a la tasa r más la
cuota anual de recuperación del capital, arts. 2.1.2.1.3.5.10 y .11) con el CMI_POIR
de los proyectos del POIR que entran en operación (art. 2.1.2.1.3.5.14). Es una
**proyección indicativa** con supuestos explícitos; la cuantificación normativa
activo-por-activo corresponde al recálculo anual.
"""
import math
import re
from datetime import date, datetime
from sqlalchemy import text
import poir_cmi_service as poir

COMPONENTES = {1: "Infraestructura",
               2: "Inversiones ambientales y de gestión del riesgo",
               3: "Activos administrativos y operativos"}
SERVICIOS = {"acueducto": "Acueducto", "alcantarillado": "Alcantarillado"}


# ---------------- Inventario de activos ----------------
def lista(conn, empresa_id, servicio=None):
    sql = ("SELECT id, servicio, componente, nombre, codigo, cod_dane, valor_bruto, plazo_remanente, "
           "       cuota_anual, valor_pendiente, origen, observacion, tipo_activo, vida_util, "
           "       via688, vp_cmi_q, vpr0, va0, anio_poir, ejecucion_real, fecha_operacion "
           "FROM bcr_activo WHERE empresa_id=:e")
    p = {"e": empresa_id}
    if servicio:
        sql += " AND servicio=:s"; p["s"] = servicio
    sql += " ORDER BY servicio, componente, nombre"
    return conn.execute(text(sql), p).mappings().all()


def guardar(conn, empresa_id, d, usuario_id):
    serv = (d.get("servicio") or "").strip()
    if serv not in SERVICIOS:
        return None, "servicio inválido"
    try:
        comp = int(d.get("componente"))
    except (TypeError, ValueError):
        return None, "componente inválido"
    if comp not in COMPONENTES:
        return None, "componente inválido"
    nombre = (d.get("nombre") or "").strip()
    if not nombre:
        return None, "el nombre del activo es obligatorio"
    # VA₀: si el usuario no lo da pero da VPR₀, se calcula con los parámetros 688 del servicio.
    va0 = d.get("va0")
    vpr0 = d.get("vpr0")
    if va0 is None and vpr0 is not None:
        p = param_get(conn, empresa_id, serv)
        if p and p["r688"] is not None and p["fecha_inicio_688"] and _fa0(p) is not None:
            f1032 = conn.execute(text("SELECT fecha_inicio_1032 FROM empresa WHERE id=:e"),
                                 {"e": empresa_id}).scalar()
            va0 = va0_de_vpr0(vpr0, p["r688"], _t_anios(p["fecha_inicio_688"], f1032), _fa0(p),
                              terreno=es_terreno({"origen": d.get("origen"), "nombre": nombre}))
    vp = d.get("valor_pendiente")
    if vp is None and va0 is not None:
        vp = va0                       # el valor pendiente que integra la BCR (antes de compensar)
    campos = {"e": empresa_id, "s": serv, "c": comp, "n": nombre,
              "cd": (d.get("cod_dane") or "").strip() or None,
              "vb": d.get("valor_bruto"), "pr": d.get("plazo_remanente"),
              "ca": d.get("cuota_anual"), "vp": vp,
              "og": (d.get("origen") or "BCR0").strip(),
              "ob": (d.get("observacion") or "").strip() or None,
              "ta": (d.get("tipo_activo") or "").strip() or None, "vu": d.get("vida_util"),
              "via": d.get("via688"), "vpcq": d.get("vp_cmi_q"), "vpr": vpr0, "va0": va0,
              "ap": d.get("anio_poir"), "er": d.get("ejecucion_real"),
              "fo": (d.get("fecha_operacion") or None),
              "codg": (d.get("codigo") or "").strip() or None, "u": usuario_id}
    aid = d.get("id")
    if aid:
        conn.execute(text(
            "UPDATE bcr_activo SET servicio=:s, componente=:c, nombre=:n, cod_dane=:cd, "
            " valor_bruto=:vb, plazo_remanente=:pr, cuota_anual=:ca, valor_pendiente=:vp, "
            " origen=:og, observacion=:ob, tipo_activo=:ta, vida_util=:vu, via688=:via, "
            " vp_cmi_q=:vpcq, vpr0=:vpr, va0=:va0, anio_poir=:ap, ejecucion_real=:er, "
            " fecha_operacion=:fo, codigo=:codg, actualizado_en=now() WHERE empresa_id=:e AND id=:i"),
            {**campos, "i": aid})
        return aid, None
    aid = conn.execute(text(
        "INSERT INTO bcr_activo(empresa_id,servicio,componente,nombre,cod_dane,valor_bruto,"
        " plazo_remanente,cuota_anual,valor_pendiente,origen,observacion,tipo_activo,vida_util,"
        " via688,vp_cmi_q,vpr0,va0,anio_poir,ejecucion_real,fecha_operacion,codigo,cargado_por) "
        "VALUES (:e,:s,:c,:n,:cd,:vb,:pr,:ca,:vp,:og,:ob,:ta,:vu,:via,:vpcq,:vpr,:va0,:ap,:er,:fo,:codg,:u) "
        "RETURNING id"), campos).scalar()
    return aid, None


# ---------------- Carga masiva de activos de la BCR₀ (CSV / Excel) ----------------
# Columnas del archivo (una fila por activo). Alias aceptados entre paréntesis.
COLS_ACTIVO = ["codigo", "nombre", "servicio", "componente", "origen", "tipo_activo",
               "via688", "vpr0", "va0", "prr", "cak", "anio_poir", "ejecucion_real",
               "fecha_operacion", "observacion"]
_ALIAS = {"prr": "plazo_remanente", "cak": "cuota_anual", "vida_util": "vida_util"}


def _num_x(x):
    if x is None:
        return None
    s = str(x).strip().replace("$", "").replace(" ", "")
    if s == "":
        return None
    # admite 1.234.567,89 (es-CO), 1,234,567.89 (US), 1234567.89 y 30.000.000.000 (puntos de miles)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):   # la coma es el último separador = decimal (es-CO)
            s = s.replace(".", "").replace(",", ".")
        else:                             # el punto es el último = decimal (US)
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") > 1:               # varios puntos = separadores de miles
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def leer_archivo_activos(raw, filename=""):
    """Devuelve (filas, error). Lee CSV o Excel con las columnas de COLS_ACTIVO."""
    import io as _io
    fn = (filename or "").lower()
    rows = []
    try:
        if fn.endswith((".xlsx", ".xlsm", ".xls")):
            import openpyxl
            wb = openpyxl.load_workbook(_io.BytesIO(raw), data_only=True, read_only=True)
            ws = wb.active
            it = ws.iter_rows(values_only=True)
            hdr = next(it, None)
            if hdr and str(hdr[0] or "").strip().upper().startswith("SICTAAA"):
                hdr = next(it, None)   # la fila 1 es el banner de la plantilla; el encabezado va en la fila 2
            if not hdr:
                return [], "el archivo está vacío"
            cols = [str(h).strip().lower() if h is not None else "" for h in hdr]
            for vals in it:
                if vals is None or all(v is None or str(v).strip() == "" for v in vals):
                    continue
                rows.append({cols[i]: vals[i] for i in range(min(len(cols), len(vals)))})
            wb.close()
        else:
            import csv as _csv
            txt = raw.decode("utf-8-sig", "ignore") if isinstance(raw, bytes) else raw
            txt = txt.replace("\r\n", "\n")
            if txt.lstrip().upper().startswith("SICTAAA") and "\n" in txt:
                txt = txt.split("\n", 1)[1]   # descarta el banner de la fila 1
            rows = list(_csv.DictReader(_io.StringIO(txt)))
            rows = [{(k or "").strip().lower(): v for k, v in r.items()} for r in rows]
    except Exception as ex:
        return [], f"no se pudo leer el archivo ({type(ex).__name__})"
    if not rows:
        return [], "el archivo no tiene filas de datos"
    faltan = {"nombre", "servicio", "componente"} - set(rows[0].keys())
    if faltan:
        return [], f"faltan columnas obligatorias: {', '.join(sorted(faltan))}"
    return rows, None


def ingesta_activos(conn, empresa_id, filas, usuario_id):
    """Upsert masivo por (empresa, servicio, codigo). Devuelve (ok, errores)."""
    ok, err = 0, []
    for i, r in enumerate(filas, start=2):
        serv = _SERV_IN.get(str(r.get("servicio") or "").strip().lower())
        d = {
            "codigo": (str(r.get("codigo") or "").strip() or None),
            "nombre": str(r.get("nombre") or "").strip(),
            "servicio": serv or (r.get("servicio") or ""),
            "componente": r.get("componente"),
            "origen": (str(r.get("origen") or "").strip() or "BCR0"),
            "tipo_activo": (str(r.get("tipo_activo") or "").strip() or None),
            "via688": _num_x(r.get("via688")), "vpr0": _num_x(r.get("vpr0")),
            "va0": _num_x(r.get("va0")), "vp_cmi_q": _num_x(r.get("vp_cmi_q")),
            "plazo_remanente": _num_x(r.get("prr") if r.get("prr") is not None else r.get("plazo_remanente")),
            "cuota_anual": _num_x(r.get("cak") if r.get("cak") is not None else r.get("cuota_anual")),
            "vida_util": _num_x(r.get("vida_util")), "ejecucion_real": _num_x(r.get("ejecucion_real")),
            "observacion": (str(r.get("observacion") or "").strip() or None),
        }
        ap = str(r.get("anio_poir") or "").strip()
        d["anio_poir"] = int(float(ap)) if ap.replace(".", "").isdigit() else None
        fo = str(r.get("fecha_operacion") or "").strip()
        d["fecha_operacion"] = fo[:10] if fo and fo[:4].isdigit() else None
        if d["codigo"] and serv:
            ex = conn.execute(text("SELECT id FROM bcr_activo WHERE empresa_id=:e AND servicio=:s AND codigo=:c"),
                              {"e": empresa_id, "s": serv, "c": d["codigo"]}).scalar()
            if ex:
                d["id"] = ex
        _aid, e = guardar(conn, empresa_id, d, usuario_id)
        if e:
            err.append(f"fila {i}: {e}")
        else:
            ok += 1
    return ok, err


_MES3 = {1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
         7: "jul", 8: "ago", 9: "sep", 10: "oct", 11: "nov", 12: "dic"}


def ipc_mes(conn, anio, mes):
    """IPC (indice_ipc.indice) de un año y mes, o None."""
    return conn.execute(text("SELECT indice FROM indice_ipc WHERE anio=:a AND mes=:m AND indice IS NOT NULL"),
                        {"a": int(anio), "m": int(mes)}).scalar()


def _mes_txt(ym):
    """(2022, 2) → 'feb-22'."""
    return f"{_MES3[ym[1]]}-{ym[0] % 100:02d}"


def _fa_ao(conn, fecha):
    """Factor de actualización del VI_AO a pesos de dic-2025 (art. 2.1.2.1.3.5.6):
    IPC dic-2025 / IPC del MES y año de compra o avalúo (`fecha_operacion`, 'AAAA-MM-DD' o
    'AAAA-MM'). La norma solo exige «actualizado a pesos de diciembre de 2025» sin fijar el mes
    base; se adopta el mes, como el modelo radicado de amb (hoja 06_7_VI_AOM, col. U).
    Si ese mes no está cargado, se usa el IPC de diciembre de ese año como respaldo (también si la
    fecha solo trae el año). Una fecha posterior a dic-2025 da un factor menor que 1.

    Devuelve (fa, (anio, mes) del IPC usado). Si no se puede calcular, (None, (anio, mes) que
    falta) — o (None, None) si la fecha no es válida."""
    m = re.match(r"^\s*(\d{4})(?:-(\d{1,2}))?", str(fecha or ""))
    if not m:
        return None, None
    anio = int(m.group(1))
    mes = int(m.group(2)) if m.group(2) else None
    if mes is not None and not 1 <= mes <= 12:
        return None, None
    i25 = ipc_dic(conn, 2025)
    if not i25:
        return None, (2025, 12)
    usado = (anio, mes) if mes else None
    iop = ipc_mes(conn, anio, mes) if mes else None
    if not iop:                                     # respaldo: IPC de diciembre de ese año
        usado = (anio, 12)
        iop = ipc_dic(conn, anio)
    if not iop or float(iop) == 0:
        return None, ((anio, mes) if mes else (anio, 12))
    return float(i25) / float(iop), usado


_REM_SI = {"si", "sí", "s", "1", "true", "verdadero", "x"}


def ingesta_admin_operativos(conn, empresa_id, filas, usuario_id):
    """Carga los activos administrativos y operativos a la BCR₀ como componente 3 (origen VI_AO).

    VI_AO₀ = valor neto en libros a 30-jun-2026, actualizado a pesos de dic-2025
    (× IPC dic-2025 / IPC del mes y año de compra o avalúo; respaldo: dic de ese año), art.
    2.1.2.1.3.5.6 — ver _fa_ao. Reemplaza lo cargado antes.
    · Los activos ya remunerados en el CMI de la 688 se OMITEN (Parágrafo 1, no doble remuneración).
    · Un activo 'compartido' (servicio=3) se reparte por pct_acueducto / pct_alcantarillado.
    · El plazo de recuperación lo asigna el prestador (art. 2.1.2.1.3.5.13); la cuota anual (cak)
      se estima lineal = VA₀ / plazo."""
    conn.execute(text("DELETE FROM bcr_activo WHERE empresa_id=:e AND componente=3 AND origen='VI_AO'"),
                 {"e": empresa_id})
    ok, err, omit = 0, [], 0
    for i, r in enumerate(filas, start=2):
        nombre = str(r.get("nombre") or "").strip()
        if not nombre:
            continue
        if str(r.get("remunerado_cmi_688") or "").strip().lower() in _REM_SI:
            omit += 1
            continue
        vneto = _num_x(r.get("valor_neto_jun2026"))
        if vneto is None:
            c, dep = _num_x(r.get("costo_historico")), _num_x(r.get("depreciacion_acumulada"))
            vneto = (float(c) - float(dep or 0)) if c is not None else None
        if vneto is None:
            err.append(f"fila {i}: falta valor_neto_jun2026 (o costo_historico)")
            continue
        fo = str(r.get("fecha_operacion") or "").strip()
        fa, ym = _fa_ao(conn, fo)
        if fa is None:
            if ym is None:
                err.append(f"fila {i}: fecha_operacion «{fo}» no válida (use AAAA-MM-DD o AAAA-MM)")
            elif ym == (2025, 12):
                err.append(f"fila {i}: falta el IPC de dic-2025 para actualizar; carga los índices DANE")
            else:
                falta = _mes_txt(ym) + (f" (ni el de respaldo dic-{ym[0] % 100:02d})" if ym[1] != 12 else "")
                err.append(f"fila {i}: falta el IPC de {falta}; carga los índices DANE")
            continue
        fa_txt = (f"{fa:.4f}".replace(".", ",") + f" (IPC dic-25 / IPC {_mes_txt(ym)})")
        vi_ao = float(vneto) * fa
        plazo = _num_x(r.get("plazo_recuperacion"))
        codigo = str(r.get("codigo") or "").strip() or None
        cuenta = str(r.get("cuenta_contable") or "").strip()
        tipo, clase = str(r.get("tipo") or "").strip(), str(r.get("clase") or "").strip()
        sin = str(r.get("servicio") or "").strip().lower()
        if sin in ("3", "compartido", "ambos", "comp", "c"):
            pa = float(_num_x(r.get("pct_acueducto")) or 0.0)
            pal = float(_num_x(r.get("pct_alcantarillado")) or 0.0)
            if (pa + pal) <= 0:
                pa = pal = 50.0
            repartos = [("acueducto", pa), ("alcantarillado", pal)]
        else:
            serv = _SERV_IN.get(sin) or _ing._norm_serv(sin)
            if serv not in ("acueducto", "alcantarillado"):
                err.append(f"fila {i}: servicio inválido '{r.get('servicio')}'")
                continue
            repartos = [(serv, 100.0)]
        for serv, pct in repartos:
            if pct <= 0:
                continue
            va0 = round(vi_ao * pct / 100.0, 2)
            vb = round(float(vneto) * pct / 100.0, 2)
            cod = (f"{codigo}-{'AC' if serv == 'acueducto' else 'AL'}") if (codigo and len(repartos) > 1) else codigo
            cak = round(va0 / float(plazo), 2) if (plazo and float(plazo) > 0) else None
            obs = (f"VI_AO · cuenta {cuenta or 's/c'} · {tipo or '-'}/{clase or '-'} · "
                   f"neto jun-2026 {float(vneto):,.0f} × fa {fa_txt}"
                   + (f" · {pct:.0f}% (compartido)" if len(repartos) > 1 else ""))
            d = {"nombre": nombre, "servicio": serv, "componente": 3, "origen": "VI_AO",
                 "va0": va0, "valor_bruto": vb, "plazo_remanente": plazo, "cuota_anual": cak,
                 "codigo": cod, "observacion": obs[:400]}
            _aid, e = guardar(conn, empresa_id, d, usuario_id)
            if e:
                err.append(f"fila {i} ({serv}): {e}")
            else:
                ok += 1
    if omit:
        err.insert(0, f"{omit} activo(s) omitido(s): ya remunerados en el CMI de la 688 (no se duplican)")
    return ok, err


_SERV_IN = {"ac": "acueducto", "acueducto": "acueducto", "1": "acueducto",
            "al": "alcantarillado", "alcantarillado": "alcantarillado", "2": "alcantarillado"}


def plantilla_activos_bytes():
    """Plantilla Excel para la carga masiva de los activos de la BCR₀ de inicio (688)."""
    import io as _io
    import openpyxl
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Activos_BCR0"
    ws.append(COLS_ACTIVO)
    for c in ws[1]:
        c.font = Font(bold=True)
    ws.append(["AC-001", "Red matriz sector norte", 1, 1, "VI287", "red",
               41200000000, 9800000000, "", 22, "", "", "", "", "heredado 287"])
    ws.append(["AC-POIR-012", "Ampliación conducción", 1, 1, "POIR688", "conducción",
               "", "", "", 40, "", 5, 300000000, "2021-03-01", "proyecto POIR"])
    nota = wb.create_sheet("INSTRUCCIONES")
    txt = [
        "Una fila por activo que entró al inicio de la 688. Columnas:",
        "codigo: identificador del activo (para poder actualizarlo después). Opcional pero recomendado.",
        "nombre: descripción del activo (OBLIGATORIO).",
        "servicio: 1 = acueducto, 2 = alcantarillado (también acepta AC/AL o el nombre) (OBLIGATORIO).",
        "componente: 1 infraestructura · 2 ambiental/riesgo (OBLIGATORIO). Los activos administrativos y operativos NO van aquí: use plantilla_activos_admin_operativos.",
        "origen: VI287 · VIdif287 · POIR688 · VIDIF_688 · VI_IAR · TERRENO.",
        "via688: valor de inversión del activo en pesos de diciembre de 2014.",
        "vpr0: valor pendiente por recuperar al inicio de la 688 ($ dic-2014, sin capitalizar). Si lo cargas, el VA₀ se calcula solo: VPR₀·(1+r688)^t·fa0 (terrenos: valor·fa0, sin capitalizar).",
        "va0: valor actualizado ($dic-2025). Opcional; si no, se deriva del VPR₀.",
        "prr: plazo de recuperación remanente (años).  cak: cuota anual de capital ($).",
        "anio_poir / ejecucion_real / fecha_operacion: solo para activos del POIR (VIA=ejecucion/(1+r688)^anio).",
        "El r688, los IPC (fa0), el CCP y la fecha de inicio 688 ya se derivan automáticamente en el sistema.",
        "Puedes subir varios archivos a la vez. El sistema actualiza por (servicio + codigo) si el activo ya existe.",
    ]
    for i, t in enumerate(txt, 1):
        nota[f"A{i}"] = t
    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------- Parámetros 688 y series (agua facturada / CMI cobrado) ----------------
def _t_anios(fecha_inicio_688, fecha_inicio_1032=None):
    """Años de aplicación de la 688 (t del art. 2.1.2.1.3.5.5): meses desde su inicio hasta el
    30-jun-2026, ÷ 12. Si la 1032 empezó antes, hasta el mes anterior a ese inicio."""
    if not fecha_inicio_688:
        return 0.0
    # Art. 2.1.2.1.3.5.5: t = meses de aplicación de la 688 HASTA EL 30 DE JUNIO DE 2026, ÷ 12. El
    # corte es fijo aunque la empresa haya empezado a aplicar la 1032 más tarde (el VA₀ es «hasta el
    # año tarifario 0 (30 de junio de 2026)»). Se cuentan los meses completos: jul-2016 a jun-2026 = 120.
    ey, em = (2026, 7)
    if fecha_inicio_1032 and (fecha_inicio_1032.year, fecha_inicio_1032.month) < (ey, em):
        ey, em = fecha_inicio_1032.year, fecha_inicio_1032.month
    y, m = fecha_inicio_688.year, fecha_inicio_688.month
    meses = (ey - y) * 12 + (em - m)
    return max(meses, 0) / 12.0


def es_terreno(a):
    """¿El activo es un terreno? Por el origen (TERRENO) o por el nombre (inicia/contiene «TERRENO»)."""
    og = str((a.get("origen") if hasattr(a, "get") else None) or "").strip().upper()
    nm = str((a.get("nombre") if hasattr(a, "get") else None) or "").upper()
    return og == "TERRENO" or "TERRENO" in nm


def va0_de_vpr0(vpr0, r688, t, fa0, terreno=False):
    """VA₀ⱼ del art. 2.1.2.1.3.5.5: VA₀ = VPR₀ × (1 + r688)^t × fa₀ (VPR₀ en dic-2014 al inicio de
    la 688, sin capitalizar). Terrenos (art. 2.1.2.1.3.5.4, par. 3): valor actualizado por IPC, sin
    capitalizar ⇒ VA₀ = valor × fa₀. None si falta algún parámetro."""
    if vpr0 is None or fa0 is None:
        return None
    if terreno:
        return float(vpr0) * fa0
    if r688 is None or t is None:
        return None
    return float(vpr0) * ((1.0 + float(r688)) ** float(t)) * fa0


def _fa0(p):
    """Factor de actualización = IPC dic-2025 / IPC dic-2014."""
    if not p:
        return None
    i14, i25 = p["ipc_dic_2014"], p["ipc_dic_2025"]
    if i14 and i25:
        return float(i25) / float(i14)
    return None


# WACC de la Resolución CRA 688 de 2014 por segmento de la 688 (dos segmentos):
#   · Segmento 1 — Grandes prestadores con más de 100.000 suscriptores → 12,28 %.
#   · Segmento 2 — Prestadores con 5.001–100.000 suscriptores        → 12,76 %.
R688_SEG = {1: 0.1228, 2: 0.1276}
IPUF_INICIO = 6.0   # IPUF* estándar del período de inicio (art. 2.1.2.1.3.5.2, par. 1): 6 m³/susc·mes


def segmento_688(suscriptores):
    """Segmento de la Res. 688 por número de suscriptores: 1 (>100.000), 2 (5.001–100.000)."""
    if suscriptores is None:
        return None
    n = int(suscriptores)
    if n > 100000:
        return 1
    if n > 5000:
        return 2
    return None


def r688_de_segmento(seg):
    return R688_SEG.get(seg)


def ipc_dic(conn, anio):
    """IPC de diciembre de un año desde la tabla de IPC (indice_ipc, mes 12), o None."""
    return conn.execute(text("SELECT indice FROM indice_ipc WHERE anio=:a AND mes=12 AND indice IS NOT NULL ORDER BY 1 LIMIT 1"),
                        {"a": anio}).scalar()


def ccp_desde_consumos(conn, empresa_id, servicio, anio=2025, ipuf=IPUF_INICIO):
    """CCP del año (art. 2.1.2.1.3.3.1), SIN tope: CCP = (ISUF − Fap − IPUF*)·N = AP − (Fap + IPUF*)·N.
    AP = Σ m³ producidos (macromedición) del año. IPUF* = 6 m³/susc·mes en el período de inicio.
    En alcantarillado (sin macromedición propia) el IPUF real se estima con el del acueducto del
    mismo año. Si no hay forma de estimar las pérdidas, CCP = AF (sin corrección). None si no hay
    información comercial."""
    row = conn.execute(text(
        "SELECT coalesce(sum(m3_facturados),0) AS m3, coalesce(sum(suscriptores),0) AS susc, count(*) AS n "
        "FROM carga_mensual WHERE empresa_id=:e AND servicio=:s AND anio=:a AND cod_dane='' AND m3_facturados IS NOT NULL"),
        {"e": empresa_id, "s": servicio, "a": anio}).mappings().first()
    if not row or not row["n"] or not row["susc"]:
        return None
    af = float(row["m3"]); n = float(row["susc"])
    # Fap (parágrafo 3 del art. 2.1.2.1.3.3.1): si aplica, CCP = (ISUF − Fap − IPUF*)·N, en los dos
    # casos de fórmula (no cuando CCP = AF). Mismo criterio que ccp_view.indicadores.
    _f = conn.execute(text("SELECT fap, aplica FROM ccp_fap WHERE empresa_id=:e"),
                      {"e": empresa_id}).mappings().first()
    ajuste = (float(_f["fap"]) * n) if (_f and _f["aplica"] and _f["fap"]) else 0.0
    ap = float(conn.execute(text(
        "SELECT coalesce(sum(m3_producido),0) FROM macromedicion WHERE empresa_id=:e AND servicio=:s AND anio=:a"),
        {"e": empresa_id, "s": servicio, "a": anio}).scalar() or 0.0)
    if ap > 0:
        return ap - ajuste - float(ipuf) * n
    # Sin AP propio (alcantarillado): estima el IPUF real con el del acueducto del año base.
    ac = conn.execute(text(
        "SELECT coalesce(sum(m3_facturados),0) AS af, coalesce(sum(suscriptores),0) AS susc "
        "FROM carga_mensual WHERE empresa_id=:e AND servicio='acueducto' AND anio=:a AND cod_dane='' "
        "AND m3_facturados IS NOT NULL"), {"e": empresa_id, "a": anio}).mappings().first()
    ap_ac = float(conn.execute(text(
        "SELECT coalesce(sum(m3_producido),0) FROM macromedicion WHERE empresa_id=:e AND servicio='acueducto' AND anio=:a"),
        {"e": empresa_id, "a": anio}).scalar() or 0.0)
    if ac and ac["susc"] and ap_ac > 0:
        ipuf_real_ac = (ap_ac - float(ac["af"])) / float(ac["susc"])
        return af + (ipuf_real_ac - float(ipuf)) * n - ajuste
    return af


def param_get(conn, empresa_id, servicio):
    return conn.execute(text("SELECT * FROM bcr_param WHERE empresa_id=:e AND servicio=:s"),
                        {"e": empresa_id, "s": servicio}).mappings().first()


def params(conn, empresa_id):
    return {p["servicio"]: p for p in conn.execute(text(
        "SELECT * FROM bcr_param WHERE empresa_id=:e"), {"e": empresa_id}).mappings().all()}


def param_set(conn, empresa_id, servicio, d):
    if servicio not in SERVICIOS:
        return False, "servicio inválido"
    conn.execute(text(
        "INSERT INTO bcr_param(empresa_id,servicio,r688,ipc_dic_2014,ipc_dic_2025,fecha_inicio_688,"
        " provision_poir,ccp_2025,observacion) VALUES (:e,:s,:r,:i14,:i25,:f,:pv,:ccp,:ob) "
        "ON CONFLICT (empresa_id,servicio) DO UPDATE SET "
        " r688=COALESCE(excluded.r688, bcr_param.r688), "
        " ipc_dic_2014=COALESCE(excluded.ipc_dic_2014, bcr_param.ipc_dic_2014), "
        " ipc_dic_2025=COALESCE(excluded.ipc_dic_2025, bcr_param.ipc_dic_2025), "
        " fecha_inicio_688=COALESCE(excluded.fecha_inicio_688, bcr_param.fecha_inicio_688), "
        " provision_poir=COALESCE(excluded.provision_poir, bcr_param.provision_poir), "
        " ccp_2025=COALESCE(excluded.ccp_2025, bcr_param.ccp_2025), "
        " observacion=COALESCE(excluded.observacion, bcr_param.observacion), actualizado_en=now()"),
        {"e": empresa_id, "s": servicio, "r": d.get("r688"), "i14": d.get("ipc_dic_2014"),
         "i25": d.get("ipc_dic_2025"), "f": d.get("fecha_inicio_688") or None,
         "pv": d.get("provision_poir"), "ccp": d.get("ccp_2025"),
         "ob": (d.get("observacion") or "").strip() or None})
    return True, None


_SERIE_COLS = None


def _serie_cols(conn):
    """Columnas existentes en bcr_serie (cache de proceso; tolera que la migración de
    cmi_terrenos no se haya corrido aún)."""
    global _SERIE_COLS
    if _SERIE_COLS is None:
        _SERIE_COLS = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name='bcr_serie'")).all()}
    return _SERIE_COLS


def serie_list(conn, empresa_id, servicio=None):
    ter = "cmi_terrenos" if "cmi_terrenos" in _serie_cols(conn) else "NULL AS cmi_terrenos"
    sql = ("SELECT servicio, cod_dane, anio_tarifario, mes, q_m3, proyectado, "
           "cmi_poir, cmi_bcr, " + ter + ", cmi_cobrado, cmi_corriente, segmento "
           "FROM bcr_serie WHERE empresa_id=:e")
    p = {"e": empresa_id}
    if servicio:
        sql += " AND servicio=:s"; p["s"] = servicio
    sql += " ORDER BY servicio, cod_dane, anio_tarifario, mes"
    return conn.execute(text(sql), p).mappings().all()


def serie_set(conn, empresa_id, servicio, anio_tarifario, q_m3, cmi_cobrado=None, segmento=None, mes=0,
              cod_dane="", cmi_corriente=None, cmi_poir=None, cmi_bcr=None, proyectado=0, cmi_terrenos=None):
    """Una fila por servicio, APS (cod_dane), año-688 y mes.

    El CMI688 (precios dic-2014, obligatorio para el VP) se carga por COMPONENTE:
    `cmi_poir` (POIR 688), `cmi_bcr` (BCR₀ 688) y `cmi_terrenos` (terrenos: en la 688 solo
    remuneración, sin depreciación). El total dic-2014 que entra al VP(CMI×Q) es su suma.
    `cmi_cobrado` se conserva como total dic-2014 (si se entregan componentes, se recalcula
    como su suma); `cmi_corriente` es opcional. `proyectado` marca el origen del Q
    (0 = real reportado por la empresa; 1 = proyección para cerrar la serie).
    El `segmento` por fila está obsoleto."""
    if servicio not in SERVICIOS:
        return False, "servicio inválido"
    # Si llegan componentes, el total dic-2014 es su suma (coherencia POIR + BCR + terrenos).
    if cmi_poir is not None or cmi_bcr is not None or cmi_terrenos is not None:
        cmi_cobrado = (cmi_poir or 0.0) + (cmi_bcr or 0.0) + (cmi_terrenos or 0.0)
    has_ter = "cmi_terrenos" in _serie_cols(conn)
    if not has_ter and cmi_terrenos is not None:
        # Sin la columna (migración 057 pendiente) los terrenos no se pierden: van dentro de cmi_bcr.
        cmi_bcr = (cmi_bcr or 0.0) + cmi_terrenos
    p = {"e": empresa_id, "s": servicio, "cd": (cod_dane or ""), "a": anio_tarifario, "m": int(mes or 0),
         "q": q_m3, "cp": cmi_poir, "cb": cmi_bcr, "c": cmi_cobrado, "cc": cmi_corriente,
         "pr": (1 if proyectado else 0), "g": segmento}
    if has_ter:
        p["ct"] = cmi_terrenos
        conn.execute(text(
            "INSERT INTO bcr_serie(empresa_id,servicio,cod_dane,anio_tarifario,mes,q_m3,"
            "cmi_poir,cmi_bcr,cmi_terrenos,cmi_cobrado,cmi_corriente,proyectado,segmento) "
            "VALUES (:e,:s,:cd,:a,:m,:q,:cp,:cb,:ct,:c,:cc,:pr,:g) "
            "ON CONFLICT (empresa_id,servicio,cod_dane,anio_tarifario,mes) DO UPDATE SET "
            " q_m3=excluded.q_m3, cmi_poir=excluded.cmi_poir, cmi_bcr=excluded.cmi_bcr, "
            " cmi_terrenos=excluded.cmi_terrenos, cmi_cobrado=excluded.cmi_cobrado, "
            " cmi_corriente=excluded.cmi_corriente, proyectado=excluded.proyectado, segmento=excluded.segmento"),
            p)
    else:
        conn.execute(text(
            "INSERT INTO bcr_serie(empresa_id,servicio,cod_dane,anio_tarifario,mes,q_m3,"
            "cmi_poir,cmi_bcr,cmi_cobrado,cmi_corriente,proyectado,segmento) "
            "VALUES (:e,:s,:cd,:a,:m,:q,:cp,:cb,:c,:cc,:pr,:g) "
            "ON CONFLICT (empresa_id,servicio,cod_dane,anio_tarifario,mes) DO UPDATE SET "
            " q_m3=excluded.q_m3, cmi_poir=excluded.cmi_poir, cmi_bcr=excluded.cmi_bcr, "
            " cmi_cobrado=excluded.cmi_cobrado, cmi_corriente=excluded.cmi_corriente, "
            " proyectado=excluded.proyectado, segmento=excluded.segmento"),
            p)
    return True, None


def serie_del(conn, empresa_id, servicio, anio_tarifario, mes=None, cod_dane=None):
    sql = "DELETE FROM bcr_serie WHERE empresa_id=:e AND servicio=:s AND anio_tarifario=:a"
    p = {"e": empresa_id, "s": servicio, "a": anio_tarifario}
    if mes is not None:
        sql += " AND mes=:m"; p["m"] = int(mes)
    if cod_dane is not None:
        sql += " AND cod_dane=:cd"; p["cd"] = cod_dane
    conn.execute(text(sql), p)


def mes_688_de_calendario(mes_cal, mes_inicio):
    """Mes del año‑688 (1 = mes de inicio de la 688) a partir del mes calendario.
    Con inicio en julio: julio → 1, diciembre → 6, enero → 7, junio → 12."""
    return (int(mes_cal) - int(mes_inicio)) % 12 + 1


def convencion_mes(rows, cols, a_anio, a_mes, col):
    """Decide si la columna de mes del archivo es el mes del año‑688 o el mes CALENDARIO.

    · Columna `mes_calendario`/`mes_cal` → calendario; `mes_688`/`mes_tarifario` → año‑688.
    · Columna `mes`: es calendario si trae nombres de mes ('julio', 'ene'…), o si dentro de un
      mismo año‑688 (por servicio y APS) el mes BAJA en el orden del archivo (…, 12, 1, …): eso
      solo ocurre cuando el año‑688 cruza el fin del año calendario. Si no hay señal, se toma
      el mes del año‑688 (convención de la plantilla: año 1, mes 1 = primer mes de la 688)."""
    import ingesta as _ing
    if cols & {"mes_calendario", "mes_cal"}:
        return "calendario"
    if cols & {"mes_688", "mes_tarifario"}:
        return "688"
    previo = {}
    for r in rows:
        raw = str(col(r, *a_mes) or "").strip()
        if not raw:
            continue
        try:
            float(raw.replace(",", "."))
        except ValueError:
            if _ing._mes_cell(raw):
                return "calendario"                  # nombre de mes ⇒ calendario
            continue
        mes = _ing._mes_cell(raw)
        anio = _ing._int(col(r, *a_anio))
        if not mes or not anio:
            continue
        k = (str(col(r, "servicio") or "").strip().lower(),
             str(col(r, "cod_dane", "aps", "municipio", "area", "área") or "").strip(), anio)
        if k in previo and mes < previo[k]:
            return "calendario"
        previo[k] = mes
    return "688"


def cargar_serie_csv(conn, empresa_id, contenido):
    """Cargue masivo de la serie de agua facturada 688, SEPARADA POR APS. Columnas:
    servicio, cod_dane|aps, anio (1-10), mes (1-12: mes del año‑688, 1 = mes de inicio; se acepta
    también el mes calendario, ver `convencion_mes`), agua_facturada_m3, y el CMI688
    en precios dic-2014 por componente: cmi_poir y cmi_bcr (obligatorios; su suma entra
    al VP). Se admite también cmi_cobrado (total dic-2014) y cmi_corriente (opcional,
    corrientes). Tolera mayúsculas, separador coma o ';' y alias. Devuelve (ok, errores)."""
    import ingesta as _ing
    rows = _ing._rows(contenido)
    if not rows:
        return 0, ["el archivo está vacío o sin encabezado"]
    cols = set(h for h in rows[0].keys() if h)
    A_ANIO = ("anio", "anio_tarifario", "año", "ano", "anio_688", "año_688")
    A_MES = ("mes", "month", "mes_688", "mes_tarifario", "mes_calendario", "mes_cal")
    A_Q = ("agua_facturada", "agua_facturada_m3", "q_m3", "q", "m3")
    A_APS = ("cod_dane", "aps", "municipio", "area", "área")
    A_CMIP = ("cmi_poir", "cmipoir", "cmi_poir_dic2014", "poir")
    A_CMIB = ("cmi_bcr", "cmi_bcr0", "cmibcr", "cmi_bcr_dic2014", "bcr", "bcr0")
    A_CMIT = ("cmi_terrenos", "cmiterrenos", "cmi_terreno", "terrenos")
    A_CMI = ("cmi_cobrado", "cmi_dic2014", "cmi_dic_2014", "cmi_2014", "cmi", "cmi688", "cmi_688", "cmi_total")
    A_CMIC = ("cmi_corriente", "cmi_corr", "cmi_cte", "corriente")
    A_PROY = ("proyectado", "proyeccion", "proyección", "es_proyectado", "proy")
    faltan = []
    if "servicio" not in cols:
        faltan.append("servicio")
    if not (cols & set(A_ANIO)):
        faltan.append("anio")
    if not (cols & set(A_MES)):
        faltan.append("mes")
    if not (cols & set(A_Q)):
        faltan.append("agua_facturada")
    if faltan:
        return 0, ["faltan columnas: " + ", ".join(faltan)]
    # Mapa de APS de la empresa: nombre / cod_dane -> cod_dane
    aps_map = {}
    for cd, nom in conn.execute(text(
            "SELECT a.cod_dane, m.nombre FROM aps a LEFT JOIN municipio m ON m.cod_dane=a.cod_dane "
            "WHERE a.empresa_id=:e"), {"e": empresa_id}).all():
        aps_map[str(cd).strip()] = str(cd).strip()
        if nom:
            aps_map[str(nom).strip().lower()] = str(cd).strip()

    def _col(r, *names):
        for n in names:
            if n in r and (r.get(n) or "").strip() != "":
                return r.get(n)
        return None

    def _aps(r):
        raw = _col(r, *A_APS)
        if not raw:
            return ""
        raw = str(raw).strip()
        return aps_map.get(raw) or aps_map.get(raw.lower()) or raw

    # ¿El mes viene como mes del año‑688 (1 = mes de inicio de la 688) o como mes CALENDARIO?
    fecha_ini = conn.execute(text("SELECT fecha_inicio_688 FROM empresa WHERE id=:e"),
                             {"e": empresa_id}).scalar()
    mes_inicio = fecha_ini.month if fecha_ini else None
    conv = convencion_mes(rows, cols, A_ANIO, A_MES, _col)
    if conv == "calendario" and not mes_inicio:
        return 0, ["el archivo trae meses calendario y la empresa no tiene fecha de inicio de la 688: "
                   "regístrala en «Punto de partida 688» para ubicar cada mes en su año‑688"]

    ok, err = 0, []
    for i, r in enumerate(rows, 2):
        serv = _ing._norm_serv(_col(r, "servicio"))
        if not serv:
            err.append(f"fila {i}: servicio inválido '{_col(r, 'servicio')}'")
            continue
        anio = _ing._int(_col(r, *A_ANIO))
        if not anio or not (1 <= anio <= 10):
            err.append(f"fila {i}: año de la 688 inválido (debe ser 1–10)")
            continue
        mes = _ing._mes_cell(_col(r, *A_MES))
        if not mes or not (1 <= mes <= 12):
            err.append(f"fila {i}: mes inválido '{_col(r, *A_MES)}' (debe ser 1–12 o nombre)")
            continue
        if conv == "calendario":
            mes = mes_688_de_calendario(mes, mes_inicio)
        q = _ing._num(_col(r, *A_Q))
        cpoir = _ing._num(_col(r, *A_CMIP))       # CMI688 componente POIR (dic-2014)
        cbcr = _ing._num(_col(r, *A_CMIB))        # CMI688 componente BCR₀ (dic-2014)
        cter = _ing._num(_col(r, *A_CMIT))        # CMI688 componente terrenos (dic-2014; solo remuneración)
        cmi = _ing._num(_col(r, *A_CMI))          # CMI688 total (dic-2014); se usa si no hay componentes
        cmic = _ing._num(_col(r, *A_CMIC))        # CMI688 en precios corrientes (opcional)
        praw = _col(r, *A_PROY)                    # 0 real · 1 proyectado
        proy = 1 if str(praw).strip().lower() in ("1", "si", "sí", "true", "proyectado", "proy", "x") else 0
        cd = _aps(r)
        if cd and aps_map and cd not in set(aps_map.values()):
            # p. ej. la fila de EJEMPLO de la plantilla (APS 41001 de Neiva) cargada por descuido
            err.append(f"fila {i}: el APS '{cd}' no es de esta empresa (¿fila de ejemplo de la plantilla?)")
            continue
        try:
            with conn.begin_nested():
                serie_set(conn, empresa_id, serv, anio, q, cmi, None, mes=mes,
                          cod_dane=cd, cmi_corriente=cmic, cmi_poir=cpoir, cmi_bcr=cbcr,
                          cmi_terrenos=cter, proyectado=proy)
            ok += 1
        except Exception as ex:
            err.append(f"fila {i}: {type(ex).__name__}")
    return ok, err


def _tramo_bcr_por_mes(conn, empresa_id):
    """(año‑688, mes) → índice del tramo BCR (1 = el primero). Un tramo nuevo empieza cada vez que
    cambia el CMI_BCR de la serie de algún servicio (misma regla que `cmi_tramos_componente`, que
    une los inicios de los servicios). Sirve para aplicar a cada mes los activos del tramo vigente."""
    vals = {}
    for x in serie_list(conn, empresa_id):
        if x["cmi_bcr"] is None:
            continue
        k = (int(x["anio_tarifario"]), int(x["mes"] or 0))
        vb = float(x["cmi_bcr"]) + (float(x["cmi_terrenos"]) if x["cmi_terrenos"] is not None else 0.0)
        vals.setdefault(k, {})[x["servicio"]] = round(vb, 6)
    out, prev, idx = {}, None, 0
    for k in sorted(vals):
        firma = tuple(sorted(vals[k].items()))
        if firma != prev:
            idx += 1
            prev = firma
        out[k] = idx
    return out


def _tasas_terrenos(conn, empresa_id, servicio):
    """CMI de terrenos ($/m³, dic-2014) por TRAMO BCR cargado: {tramo: Σ cmi de los activos-terreno}.
    Cada estudio de la 688 tuvo su propio inventario (y sus propios terrenos), así que el CMI de
    terrenos cambia de un tramo a otro."""
    rows = conn.execute(text(
        "SELECT tramo, COALESCE(SUM(cmi),0) v FROM cmi_proyecto WHERE empresa_id=:e AND servicio=:s "
        "AND tipo='bcr' AND strpos(upper(COALESCE(nombre,'')),'TERRENO')>0 GROUP BY tramo"),
        {"e": empresa_id, "s": servicio}).all()
    return {int(t): float(v or 0.0) for t, v in rows}


def _tasa_terrenos_mes(conn, empresa_id, servicio):
    """Función (año‑688, mes) → CMI de terrenos del tramo vigente ese mes. Si ese tramo no tiene
    detalle por activo cargado, usa el del último tramo cargado (comportamiento anterior)."""
    tasas = _tasas_terrenos(conn, empresa_id, servicio)
    ult = _tasa_terrenos(conn, empresa_id, servicio)
    if len(tasas) <= 1:
        return lambda i, m: ult
    tr_mes = _tramo_bcr_por_mes(conn, empresa_id)
    return lambda i, m: tasas.get(tr_mes.get((int(i), int(m or 0))), ult)


def _tasa_terrenos(conn, empresa_id, servicio):
    """CMI de terrenos ($/m³, dic-2014) = Σ cmi de los activos-terreno del último tramo BCR del
    servicio (se identifican por el nombre, que inicia en 'TERRENO'). Transversal: en la 688 los
    terrenos solo se remuneraban, así que su ingreso se SEPARA para mostrarlo, pero NO reduce el
    VPR₀ (que queda en valor pleno, activo por activo). Si no hay terrenos, devuelve 0."""
    tr = conn.execute(text("SELECT max(tramo) FROM cmi_proyecto WHERE empresa_id=:e AND tipo='bcr'"),
                      {"e": empresa_id}).scalar()
    if tr is None:
        return 0.0
    v = conn.execute(text(
        "SELECT COALESCE(SUM(cmi),0) FROM cmi_proyecto WHERE empresa_id=:e AND servicio=:s "
        "AND tipo='bcr' AND tramo=:tr AND strpos(upper(COALESCE(nombre,'')),'TERRENO')>0"),
        {"e": empresa_id, "s": servicio, "tr": tr}).scalar()
    return float(v or 0.0)


def ingresos_vp(conn, empresa_id, servicio):
    """VP de los ingresos recuperados vía CMI = Σ CMI688ᵢ·Qᵢ/(1+r688)^i.

    Es el término VP(CMI688×Q) del VPR₀ (art. 2.1.2.1.3.5.5). Devuelve el detalle
    año a año (ingreso = CMI·Q, factor de descuento, VP del año) y el total, a
    partir de las series de agua facturada y CMI cobrado de la 688.
    """
    p = param_get(conn, empresa_id, servicio)
    r = float(p["r688"]) if p and p["r688"] is not None else None
    if r is None:                                 # el r688 lo da el segmento de la 688
        susc = conn.execute(text("SELECT suscriptores_seg FROM empresa WHERE id=:e"),
                            {"e": empresa_id}).scalar()
        r = r688_de_segmento(segmento_688(susc))
    ter_de = _tasa_terrenos_mes(conn, empresa_id, servicio)   # $/m³ dic-2014 de terrenos del tramo vigente
    # Serie mensual: por cada año i el ingreso = Σ_mes (CMI688×Q); VP_i = ingreso_i/(1+r)^i.
    por_anio, meses = {}, []
    for s in serie_list(conn, empresa_id, servicio):
        i = int(s["anio_tarifario"]); mes = int(s["mes"] or 0)
        q = float(s["q_m3"]) if s["q_m3"] is not None else None
        cpoir = float(s["cmi_poir"]) if s["cmi_poir"] is not None else None
        cbcr = float(s["cmi_bcr"]) if s["cmi_bcr"] is not None else None
        cter_s = float(s["cmi_terrenos"]) if s["cmi_terrenos"] is not None else None
        if cter_s is not None:
            # La serie trae los terrenos aparte (columna cmi_terrenos): cmi_bcr es SIN terrenos.
            cmi = (cpoir or 0.0) + (cbcr or 0.0) + cter_s
            cbcr_neto, cter = cbcr, cter_s
        else:
            # El cmi_bcr de la serie INCLUYE los terrenos; se separan con el detalle por activo del
            # tramo vigente (Paso 2) para la desagregación (el total no cambia).
            if cpoir is not None or cbcr is not None:
                cmi = (cpoir or 0.0) + (cbcr or 0.0)
            else:
                cmi = float(s["cmi_cobrado"]) if s["cmi_cobrado"] is not None else None
            ter_rate = ter_de(i, mes)
            cbcr_neto = (cbcr - ter_rate) if cbcr is not None else None        # BCR₀ sin terrenos
            cter = ter_rate if (cbcr is not None and ter_rate) else None        # terrenos (solo remuneración)
        ingreso = (cmi * q) if (q is not None and cmi is not None) else None
        i_bcr = (cbcr_neto * q) if (q is not None and cbcr_neto is not None) else None
        i_poir = ((cpoir or 0.0) * q) if (q is not None and cpoir is not None) else None
        i_ter = (cter * q) if (q is not None and cter is not None) else None
        proy = int(s["proyectado"] or 0)
        d = por_anio.setdefault(i, {"ingreso": 0.0, "n": 0, "proy": 0, "q": 0.0, "nq": 0,
                                    "bcr": 0.0, "poir": 0.0, "ter": 0.0})
        if q is not None:
            d["q"] += q; d["nq"] += 1
        if ingreso is not None:
            d["ingreso"] += ingreso; d["n"] += 1
            if proy:
                d["proy"] += 1
        d["bcr"] += (i_bcr or 0.0); d["poir"] += (i_poir or 0.0); d["ter"] += (i_ter or 0.0)
        meses.append({"anio": i, "mes": mes, "cod_dane": s["cod_dane"], "q": q, "cmi": cmi,
                      "cmi_poir": cpoir, "cmi_bcr": cbcr_neto, "cmi_terrenos": cter, "proyectado": proy,
                      "cmi_corriente": (float(s["cmi_corriente"]) if s["cmi_corriente"] is not None else None),
                      "ingreso": ingreso})
    filas, total = [], 0.0
    tot_bcr = tot_poir = tot_ter = 0.0
    for i in sorted(por_anio):
        d = por_anio[i]
        ingreso_i = d["ingreso"] if d["n"] else None
        factor = (1.0 / ((1 + r) ** i)) if r is not None else None
        vp = (ingreso_i * factor) if (ingreso_i is not None and factor is not None) else None
        vp_bcr = (d["bcr"] * factor) if factor is not None else None
        vp_poir = (d["poir"] * factor) if factor is not None else None
        vp_ter = (d["ter"] * factor) if factor is not None else None
        if vp is not None:
            total += vp
        if factor is not None:
            tot_bcr += (vp_bcr or 0.0); tot_poir += (vp_poir or 0.0); tot_ter += (vp_ter or 0.0)
        filas.append({"anio": i, "ingreso": ingreso_i, "factor": factor, "vp": vp,
                      "q": (d["q"] if d["nq"] else None), "proy": d.get("proy", 0),
                      "ingreso_bcr": d["bcr"], "ingreso_poir": d["poir"], "ingreso_terrenos": d["ter"],
                      "vp_bcr": vp_bcr, "vp_poir": vp_poir, "vp_terrenos": vp_ter})
    qs = [f["q"] for f in filas if f["q"] is not None]
    ings = [f["ingreso"] for f in filas if f["ingreso"] is not None]
    return {"total": (total if r is not None else None), "r688": r, "filas": filas, "meses": meses,
            "total_q": (sum(qs) if qs else None),
            "total_ingreso": (sum(ings) if ings else None),
            "total_vp_bcr": (tot_bcr if r is not None else None),
            "total_vp_poir": (tot_poir if r is not None else None),
            "total_vp_terrenos": (tot_ter if r is not None else None)}


# compatibilidad: VP agregado de lo recuperado vía CMI
def vp_cmi_q_serie(conn, empresa_id, servicio):
    return ingresos_vp(conn, empresa_id, servicio)["total"]


# ============== Serie proyectada del 688 (CCP con el que se fijaron las tarifas) ==============
def _tabla_existe(conn, nombre):
    """¿Existe la tabla en el esquema public? Se consulta information_schema (nunca falla),
    para NO ejecutar un SELECT contra una tabla inexistente: ese SELECT aborta la transacción
    de toda la petición y, aunque se capture la excepción en Python, PostgreSQL deja la
    transacción en estado fallido y la siguiente consulta revienta (InFailedSqlTransaction)."""
    return conn.execute(text(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema='public' AND table_name=:t"), {"t": nombre}).first() is not None


def proyeccion_list(conn, empresa_id, servicio=None):
    """Serie CCP proyectada del 688 (base de las tarifas) por servicio y año-688.
    Tolera que la tabla bcr_proyeccion_688 no exista aún (devuelve [])."""
    if not _tabla_existe(conn, "bcr_proyeccion_688"):
        return []
    sql = ("SELECT servicio, anio_tarifario, ccp_proyectado, cmi688_proyectado "
           "FROM bcr_proyeccion_688 WHERE empresa_id=:e")
    p = {"e": empresa_id}
    if servicio:
        sql += " AND servicio=:s"; p["s"] = servicio
    sql += " ORDER BY servicio, anio_tarifario"
    return [dict(r) for r in conn.execute(text(sql), p).mappings().all()]


def proyeccion_cargar(conn, empresa_id, contenido):
    """Carga la serie CCP proyectada del 688: columnas servicio, anio (1-10), ccp_proyectado
    (m³/año) y, opcional, cmi688_proyectado ($/m³). Reemplaza lo cargado de la empresa."""
    import ingesta as _ing
    if not _tabla_existe(conn, "bcr_proyeccion_688"):
        return 0, ["la tabla bcr_proyeccion_688 no existe aún; corre la migración de CCP proyectado"]
    rows = _ing._rows(contenido)
    if not rows:
        return 0, ["el archivo está vacío o sin encabezado"]
    cols = set(h for h in rows[0].keys() if h)
    A_ANIO = ("anio", "anio_tarifario", "año", "ano", "anio_688")
    A_CCP = ("ccp_proyectado", "ccp", "ccp_proy", "q_proyectado", "ccp_688")
    A_CMI = ("cmi688_proyectado", "cmi688", "cmi_proyectado", "cmi")
    faltan = [c for c, al in (("servicio", ("servicio",)), ("anio", A_ANIO), ("ccp_proyectado", A_CCP))
              if not (cols & set(al))]
    if faltan:
        return 0, ["faltan columnas: " + ", ".join(faltan)]

    def _col(r, *names):
        for n in names:
            if n in r and (r.get(n) or "").strip() != "":
                return r.get(n)
        return None
    conn.execute(text("DELETE FROM bcr_proyeccion_688 WHERE empresa_id=:e"), {"e": empresa_id})
    ok, err = 0, []
    for i, r in enumerate(rows, 2):
        serv = _ing._norm_serv(_col(r, "servicio"))
        anio = _ing._int(_col(r, *A_ANIO))
        ccp = _ing._num(_col(r, *A_CCP))
        if not serv or not anio or not (1 <= anio <= 10):
            err.append(f"fila {i}: servicio o año (1-10) inválido"); continue
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO bcr_proyeccion_688(empresa_id,servicio,anio_tarifario,ccp_proyectado,"
                    "cmi688_proyectado) VALUES (:e,:s,:a,:c,:m) "
                    "ON CONFLICT (empresa_id,servicio,anio_tarifario) DO UPDATE SET "
                    " ccp_proyectado=excluded.ccp_proyectado, cmi688_proyectado=excluded.cmi688_proyectado"),
                    {"e": empresa_id, "s": serv, "a": anio, "c": ccp, "m": _ing._num(_col(r, *A_CMI))})
            ok += 1
        except Exception as ex:
            err.append(f"fila {i}: {type(ex).__name__}")
    return ok, err


def comparacion_688(conn, empresa_id):
    """Compara, por servicio, el **CCP proyectado** (base de las tarifas 688) con el **agua facturada
    real**, en total de la vigencia y en valor presente (r688), con Δ absoluta y %. Explica la BCR₀ de
    entrada a la 1032: la tarifa se fijó dividiendo el CI entre el CCP proyectado, pero se cobró sobre el
    agua facturada real; si AF_real < CCP_proy la empresa sub-recuperó → VPR₀ alto → BCR₀ alta."""
    servs = _servicios_empresa(conn, empresa_id)
    susc = conn.execute(text("SELECT suscriptores_seg FROM empresa WHERE id=:e"), {"e": empresa_id}).scalar()
    proy = {}
    for r in proyeccion_list(conn, empresa_id):
        proy.setdefault(r["servicio"], {})[int(r["anio_tarifario"])] = (
            float(r["ccp_proyectado"]) if r["ccp_proyectado"] is not None else None)
    out = {}
    for s in servs:
        p = param_get(conn, empresa_id, s)
        r = float(p["r688"]) if (p and p["r688"] is not None) else r688_de_segmento(segmento_688(susc))
        real = {}
        for row in serie_list(conn, empresa_id, s):
            if int(row["proyectado"] or 0):
                continue                                   # solo AF real (no el relleno proyectado mensual)
            q = float(row["q_m3"]) if row["q_m3"] is not None else None
            if q is None:
                continue
            i = int(row["anio_tarifario"]); real[i] = real.get(i, 0.0) + q
        pr = proy.get(s, {})
        anios = sorted(set(real) | set(pr))
        filas = []
        tr = tp = vr = vp = 0.0
        for i in anios:
            qr = real.get(i); qp = pr.get(i)
            f = (1.0 / ((1 + r) ** i)) if r is not None else None
            vrr = (qr * f) if (qr is not None and f is not None) else None
            vpp = (qp * f) if (qp is not None and f is not None) else None
            if qr:
                tr += qr
            if qp:
                tp += qp
            if vrr:
                vr += vrr
            if vpp:
                vp += vpp
            filas.append({"anio": i, "real": qr, "proy": qp, "vp_real": vrr, "vp_proy": vpp})
        maxq = max([v for v in (list(real.values()) + list(pr.values())) if v] or [0.0]) or 1.0
        out[s] = {"r688": r, "filas": filas, "tiene_proy": bool(pr), "maxq": maxq,
                  "total_real": tr, "total_proy": tp, "dif_total": (tr - tp),
                  "dif_total_pct": ((tr - tp) / tp * 100 if tp else None),
                  "vp_real": vr, "vp_proy": vp, "dif_vp": (vr - vp),
                  "dif_vp_pct": ((vr - vp) / vp * 100 if vp else None)}
    return out


_MES_ABR = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _mes_cal(fecha_inicio, i, m):
    """Mes calendario del año‑688 i, mes m (m=1 ⇒ el mes de inicio de la 688)."""
    if not fecha_inicio:
        return None
    off = (int(i) - 1) * 12 + (int(m) - 1)
    tot = (fecha_inicio.year * 12 + (fecha_inicio.month - 1)) + off
    return (tot // 12, tot % 12 + 1)                      # (año, mes) calendario


def _fmt_mes(ym):
    return f"{_MES_ABR[ym[1] - 1]}-{ym[0]}" if ym else None


def cmi_tramos(conn, empresa_id, servicio):
    """Tramos en los que cada componente del CMI688 se mantuvo ESTABLE (dic-2014).

    Devuelve, para `poir`, `bcr` y `total`, la lista de tramos consecutivos con el mismo
    valor: {valor, desde, hasta (mes calendario), meses, anio_desde/mes_desde…}. El CMI es
    el mismo en todas las APS de un mes, así que se consolida por (año‑688, mes)."""
    fecha = conn.execute(text("SELECT fecha_inicio_688 FROM empresa WHERE id=:e"),
                         {"e": empresa_id}).scalar()
    ter_de = _tasa_terrenos_mes(conn, empresa_id, servicio)   # terrenos del tramo vigente cada mes
    mm = {}
    for s in serie_list(conn, empresa_id, servicio):
        key = (int(s["anio_tarifario"]), int(s["mes"] or 0))
        cp = float(s["cmi_poir"]) if s["cmi_poir"] is not None else None
        cb = float(s["cmi_bcr"]) if s["cmi_bcr"] is not None else None
        cts = float(s["cmi_terrenos"]) if s["cmi_terrenos"] is not None else None
        if cts is not None:
            # Terrenos aparte en la serie: cmi_bcr viene SIN terrenos; el BCR completo es la suma.
            cb_neto, ct = cb, cts
            cb = (cb or 0.0) + cts
            tot = (cp or 0.0) + cb
        else:
            if cp is not None or cb is not None:
                tot = (cp or 0.0) + (cb or 0.0)
            else:
                tot = float(s["cmi_cobrado"]) if s["cmi_cobrado"] is not None else None
            ter_rate = ter_de(*key)
            cb_neto = (cb - ter_rate) if cb is not None else None          # BCR₀ sin terrenos (display)
            ct = ter_rate if (cb is not None and ter_rate) else None        # terrenos (display)
        mm.setdefault(key, {"poir": cp, "bcr": cb, "bcr_neto": cb_neto, "terrenos": ct, "total": tot})
    orden = sorted(mm)

    def tramos(campo):
        out, prev_idx = [], None
        for (i, m) in orden:
            v = mm[(i, m)][campo]
            if v is None:
                continue
            idx = (i - 1) * 12 + (m - 1)
            cal = _mes_cal(fecha, i, m) or (i, m)          # (año, mes) CALENDARIO
            cont = prev_idx is not None and idx == prev_idx + 1
            if out and cont and abs(out[-1]["valor"] - v) < 1e-6:
                out[-1]["hasta"] = _fmt_mes(cal); out[-1]["meses"] += 1
                out[-1]["anio_hasta"] = i; out[-1]["mes_hasta"] = m
                out[-1]["cal_hasta"] = cal
            else:
                out.append({"valor": v, "desde": _fmt_mes(cal), "hasta": _fmt_mes(cal),
                            "meses": 1, "anio_desde": i, "mes_desde": m,
                            "anio_hasta": i, "mes_hasta": m,
                            "cal_desde": cal, "cal_hasta": cal})
            prev_idx = idx
        return out

    return {"poir": tramos("poir"), "bcr": tramos("bcr"), "bcr_neto": tramos("bcr_neto"),
            "terrenos": tramos("terrenos"), "total": tramos("total")}


# ============== Detalle de proyectos del CMI (Paso 02): cargue por tramo y validación ==============
def _servicios_empresa(conn, empresa_id):
    row = conn.execute(text("SELECT presta_ac, presta_al FROM empresa WHERE id=:e"),
                       {"e": empresa_id}).mappings().first()
    servs = []
    if not row or row["presta_ac"]:
        servs.append("acueducto")
    if row and row["presta_al"]:
        servs.append("alcantarillado")
    return servs or ["acueducto"]


def _valor_en(tramos, y, m):
    """Valor del tramo (por servicio) cuyo rango CALENDARIO contiene el mes (y,m)."""
    idx = y * 12 + (m - 1)
    for t in tramos:
        cd, ch = t["cal_desde"], t["cal_hasta"]
        a = cd[0] * 12 + (cd[1] - 1)
        b = ch[0] * 12 + (ch[1] - 1)
        if a <= idx <= b:
            return t["valor"]
    return None


def cmi_tramos_componente(conn, empresa_id):
    """Tramos a nivel de COMPONENTE (bcr/poir), fusionando los servicios, con el CMI total
    esperado por servicio en cada tramo. Determina cuántos archivos cargar en el Paso 02 y
    contra qué validar la suma de los CMI individuales."""
    servs = _servicios_empresa(conn, empresa_id)
    por_serv = {s: cmi_tramos(conn, empresa_id, s) for s in servs}
    out = {}
    for tipo in ("bcr", "poir"):
        all_tr = [t for s in servs for t in por_serv[s][tipo]]
        if not all_tr:
            out[tipo] = []
            continue
        starts = sorted({t["cal_desde"] for t in all_tr})     # inicios CALENDARIO (unión de servicios)
        end = max(t["cal_hasta"] for t in all_tr)             # fin CALENDARIO global
        tramos = []
        for i, b in enumerate(starts):
            if i + 1 < len(starts):
                ii = starts[i + 1][0] * 12 + (starts[i + 1][1] - 1) - 1
                hasta = (ii // 12, ii % 12 + 1)
            else:
                hasta = end
            totales = {s: _valor_en(por_serv[s][tipo], b[0], b[1]) for s in servs}
            tramos.append({"idx": i + 1, "desde": _fmt_mes(b), "hasta": _fmt_mes(hasta),
                           "anio_desde": b[0], "mes_desde": b[1],
                           "anio_hasta": hasta[0], "mes_hasta": hasta[1], "totales": totales})
        out[tipo] = tramos
    return out


def cmi_proyecto_cargar(conn, empresa_id, tipo, tramo, contenido, usuario_id=None, reemplazar_todo=False):
    """Carga el CSV de un tramo/componente: columnas id_activo, servicio, cmi_dic2014 (obligatorias)
    y de soporte (nombre, vida_util_anios, anio_operacion, valor_via688_dic2014, vp_cmi_q_dic2014,
    vpr0_dic2014). Reemplaza lo cargado para (tipo, tramo), o para todo el tipo si reemplazar_todo
    (el POIR ejecutado es uno solo: la ejecución real). Devuelve (ok, errores)."""
    import ingesta as _ing
    tipo = (tipo or "").strip().lower()
    if tipo not in ("bcr", "poir"):
        return 0, ["tipo inválido (debe ser bcr o poir)"]
    rows = _ing._rows(contenido)
    if not rows:
        return 0, ["el archivo está vacío o sin encabezado"]
    cols = set(h for h in rows[0].keys() if h)
    A_ID = ("id_activo", "id", "codigo", "idactivo", "activo", "id_proyecto")
    A_SERV = ("servicio", "serv")
    A_CMI = ("cmi_dic2014", "cmi", "cmi_individual", "cmi688", "cmi_proyecto")
    A_NOM = ("nombre", "descripcion", "proyecto")
    A_VU = ("vida_util_anios", "vida_util", "vu", "vida_util_años")
    A_PRR = ("prr_anios", "prr", "vur", "vida_util_remanente")
    A_OP = ("anio_operacion", "año_operacion", "ano_operacion", "anio_entrada", "fecha_operacion")
    A_VIA = ("valor_via688_dic2014", "valor_via688", "via688", "via", "valor_bcr0", "valor_activo")
    A_VPQ = ("vp_cmi_q_dic2014", "vp_cmi_q", "vpcmiq", "vp")
    A_VPR = ("vpr0_dic2014", "vpr0", "vpr")
    # Metadata de trazabilidad de la valoración (se almacena solo si las columnas existen en la tabla).
    A_ORIGEN = ("origen",); A_SUBS = ("subsistema",); A_ACT = ("actividad",)
    A_TIPO = ("tipo_activo", "tipo_de_activo"); A_FOP = ("fecha_operacion", "fecha_op")
    A_VALTOT = ("valor_total_dic2014", "valor_total"); A_TOA = ("to_anios",)
    A_VURA = ("vur_anios",); A_OBS = ("observacion", "obs", "observaciones")
    faltan = [c for c, al in (("id_activo", A_ID), ("servicio", A_SERV), ("cmi", A_CMI))
              if not (cols & set(al))]
    if faltan:
        return 0, ["faltan columnas obligatorias: " + ", ".join(faltan)]

    def _col(r, *names):
        for n in names:
            if n in r and (r.get(n) or "").strip() != "":
                return r.get(n)
        return None

    if reemplazar_todo:
        conn.execute(text("DELETE FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t"),
                     {"e": empresa_id, "t": tipo})
    else:
        conn.execute(text("DELETE FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t AND tramo=:tr"),
                     {"e": empresa_id, "t": tipo, "tr": int(tramo)})
    # Columnas de metadata disponibles (tolerante a que el ALTER TABLE no se haya corrido todavía).
    _META = ("origen", "subsistema", "actividad", "tipo_activo", "fecha_operacion",
             "valor_total", "to_anios", "vur_anios", "observacion")
    _cols_cp = {row[0] for row in conn.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='cmi_proyecto'")).all()}
    _meta_on = all(c in _cols_cp for c in _META)
    ok, err = 0, []
    for i, r in enumerate(rows, 2):
        idv = _col(r, *A_ID)
        if not idv:
            err.append(f"fila {i}: falta id_activo"); continue
        serv = _ing._norm_serv(_col(r, *A_SERV))
        if not serv:
            err.append(f"fila {i}: servicio inválido '{_col(r, *A_SERV)}'"); continue
        cmi = _ing._num(_col(r, *A_CMI))
        if cmi is None:
            err.append(f"fila {i}: CMI vacío o inválido"); continue
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO cmi_proyecto(empresa_id,tipo,servicio,tramo,id_activo,nombre,cmi,"
                    "vida_util,prr,anio_operacion,valor_via688,vp_cmi_q,vpr0,cargado_por) "
                    "VALUES (:e,:t,:s,:tr,:id,:n,:c,:vu,:prr,:op,:via,:vpq,:vpr,:u) "
                    "ON CONFLICT (empresa_id,tipo,servicio,tramo,id_activo) DO UPDATE SET "
                    " nombre=excluded.nombre, cmi=excluded.cmi, vida_util=excluded.vida_util, "
                    " prr=excluded.prr, anio_operacion=excluded.anio_operacion, "
                    " valor_via688=excluded.valor_via688, vp_cmi_q=excluded.vp_cmi_q, vpr0=excluded.vpr0, "
                    " cargado_por=excluded.cargado_por, cargado_en=now()"),
                    {"e": empresa_id, "t": tipo, "s": serv, "tr": int(tramo),
                     "id": str(idv).strip(), "n": (str(_col(r, *A_NOM)).strip() if _col(r, *A_NOM) else None),
                     "c": cmi, "vu": _ing._num(_col(r, *A_VU)), "prr": _ing._num(_col(r, *A_PRR)),
                     "op": _ing._int(_col(r, *A_OP)),
                     "via": _ing._num(_col(r, *A_VIA)), "vpq": _ing._num(_col(r, *A_VPQ)),
                     "vpr": _ing._num(_col(r, *A_VPR)), "u": usuario_id})
                if _meta_on:
                    conn.execute(text(
                        "UPDATE cmi_proyecto SET origen=:o, subsistema=:ss, actividad=:ac, "
                        "tipo_activo=:tp, fecha_operacion=:fo, valor_total=:vt, to_anios=:too, "
                        "vur_anios=:vr, observacion=:ob WHERE empresa_id=:e AND tipo=:t "
                        "AND tramo=:tr AND id_activo=:idv"),
                        {"o": _col(r, *A_ORIGEN), "ss": _col(r, *A_SUBS), "ac": _col(r, *A_ACT),
                         "tp": _col(r, *A_TIPO), "fo": (_col(r, *A_FOP) or None),
                         "vt": _ing._num(_col(r, *A_VALTOT)), "too": _ing._num(_col(r, *A_TOA)),
                         "vr": _ing._num(_col(r, *A_VURA)), "ob": _col(r, *A_OBS),
                         "e": empresa_id, "t": tipo, "tr": int(tramo), "idv": str(idv).strip()})
            ok += 1
        except Exception as ex:
            err.append(f"fila {i}: {type(ex).__name__}")
    return ok, err


def cmi_proyecto_resumen(conn, empresa_id):
    """Por componente y tramo: lo esperado (tramos del Paso 01 con total por servicio) y lo cargado
    (nº proyectos y Σ cmi por servicio), con bandera de validación Σ=total (tolerancia por redondeo)."""
    tramos = cmi_tramos_componente(conn, empresa_id)
    cargado = {}
    for t, tr, s, n, su in conn.execute(text(
            "SELECT tipo, tramo, servicio, count(*), coalesce(sum(cmi),0) FROM cmi_proyecto "
            "WHERE empresa_id=:e GROUP BY tipo, tramo, servicio"), {"e": empresa_id}).all():
        cargado[(t, int(tr), s)] = (int(n), float(su))
    out = {}
    for tipo in ("bcr", "poir"):
        filas = []
        for tr in tramos.get(tipo, []):
            servicios = []
            for s, total in tr["totales"].items():
                n, su = cargado.get((tipo, tr["idx"], s), (0, None))
                tol = max(0.01, 0.0005 * abs(total)) if total else 0.01
                ok = (su is not None and total is not None and abs(su - total) <= tol)
                servicios.append({"servicio": s, "total": total, "n": n, "suma": su,
                                  "ok": ok, "cargado": n > 0,
                                  "dif": (su - total) if (su is not None and total is not None) else None})
            filas.append({**tr, "servicios": servicios})
        out[tipo] = filas
    return out


def _year_start(fecha_inicio, i):
    """Inicio del año tarifario i de la 688 (fecha_inicio + (i-1) años)."""
    if not fecha_inicio:
        return None
    return date(fecha_inicio.year + (i - 1), fecha_inicio.month, min(fecha_inicio.day, 28))


def vp_cmi_q_activo(codigo, mods, cmi_cod, serie_q, r688, fecha_inicio):
    """VP(CMI688ⱼ×Q) de un activo: Σ CMIⱼ,ᵢ·Qᵢ/(1+r688)^i, con el CMI de la modificación vigente en el año i."""
    cc = cmi_cod.get(codigo)
    if not cc or r688 is None:
        return None
    tot = 0.0
    for i, q in serie_q.items():
        cmi = poir.cmi_aplicable(mods, cc, _year_start(fecha_inicio, i))
        if cmi is not None and q is not None:
            tot += cmi * q / ((1 + r688) ** i)
    return tot


def via_de_ejecucion(a, r688):
    """VIA688 de un activo del POIR a partir de su ejecución: ejecución/(1+r688)^año."""
    if a["via688"] is not None:
        return float(a["via688"])
    if a["ejecucion_real"] is not None and a["anio_poir"] and r688 is not None:
        return float(a["ejecucion_real"]) / ((1 + r688) ** int(a["anio_poir"]))
    return None


def _activos_desde_cmi_proyecto(conn, empresa_id, fa0_auto, ps):
    """Activos-puente para la compensación cuando NO hay inventario en `bcr_activo`: derivan del
    detalle por proyecto cargado en `cmi_proyecto` (Paso 2 BCR / Paso 3 POIR, último tramo), que es
    el flujo real de cargue en la UI. El VA₀ se PRECALCULA = VPR₀(ya capitalizado, hoja 06_5)·fa0,
    para que compensacion_detalle lo use directo y no lo vuelva a capitalizar. El COMPONENTE es por la
    naturaleza del activo (art. 2.1.2.1.3.5.18): tanto el BCR heredado como las obras del POIR de
    EMDUPAR son infraestructura → componente 1 (igual que ESSMAR), de modo que la sobre-recuperación
    del POIR no ejecutado (VA₀<0) se descuenta contra los positivos del BCR dentro del MISMO componente
    (art. 2.1.2.1.5.2.1.1, lectura estricta). Devuelve dicts con las mismas claves que `lista()`."""
    out = []
    # (tipo de origen, componente real). El POIR de EMDUPAR es infraestructura → 1. Si una APS tuviera
    # obras ambientales/gestión del riesgo en el POIR, esas irían a componente 2 (requiere marcarlas).
    for tipo, comp_k in (("bcr", 1), ("poir", 1)):
        mx = conn.execute(text("SELECT max(tramo) FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t"),
                          {"e": empresa_id, "t": tipo}).scalar()
        if mx is None:
            continue
        for r in conn.execute(text(
                "SELECT servicio, id_activo, nombre, vpr0, valor_via688, vp_cmi_q, prr, vida_util "
                "FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t AND tramo=:tr"),
                {"e": empresa_id, "t": tipo, "tr": mx}).mappings().all():
            s = r["servicio"]
            p = ps.get(s)
            fa0 = _fa0(p) if (p and p["ipc_dic_2014"] and p["ipc_dic_2025"]) else fa0_auto
            vpr0 = float(r["vpr0"]) if r["vpr0"] is not None else None
            va0 = (vpr0 * fa0) if (vpr0 is not None and fa0 is not None) else None
            out.append({
                "id": None, "servicio": s, "componente": comp_k, "nombre": r["nombre"],
                "codigo": r["id_activo"], "cod_dane": "", "valor_bruto": None,
                "plazo_remanente": r["prr"], "cuota_anual": None, "valor_pendiente": None,
                "origen": "cmi_proyecto", "observacion": None, "tipo_activo": None,
                "vida_util": r["vida_util"], "via688": r["valor_via688"], "vp_cmi_q": r["vp_cmi_q"],
                "vpr0": vpr0, "va0": va0, "anio_poir": None, "ejecucion_real": None,
                "fecha_operacion": None,
            })
    return out


def compensacion_detalle(conn, empresa_id, r_emp=None):
    """Detalle POR ACTIVO de la compensación de la base de capital (art. 2.1.2.1.5.2.1.1).

    Los VA₀ⱼ NEGATIVOS (sobre-recuperación: lo que la tarifa 688 recaudó de más, típicamente
    POIR cobrado nivelado que no se ejecutó, con VIA688=0) se descuentan contra los activos
    POSITIVOS del mismo servicio y componente, por ORDEN DE PRELACIÓN de menor PRR primero
    —para absorber la sobre-recuperación en los activos que están por salir de la base—. Un
    activo "desaparece" de la base cuando su descuento asignado cancela su VA₀ bruto (VA₀
    compensado = 0). Expone por activo: VIA688, VPR₀, VA₀ bruto, PRR, orden de prelación,
    descuento asignado y VA₀ compensado; y por servicio/componente los totales, la BCR₀
    compensada y cuántos desaparecen. Misma derivación del VA₀ que la base (VA₀ⱼ =
    VPR₀ⱼ·fa0; VPR₀ = VIA − VP(CMI×Q) si no viene explícito). Fuente única de verdad:
    de aquí deriva bcr0_calculo sus agregados."""
    emp_row = conn.execute(text(
        "SELECT r, suscriptores_seg, fecha_inicio_688, fecha_inicio_1032 FROM empresa WHERE id=:e"),
        {"e": empresa_id}).mappings().first()
    if r_emp is None:
        r_emp = float(emp_row["r"]) if (emp_row and emp_row["r"] is not None) else 0.0
    seg688 = segmento_688(emp_row["suscriptores_seg"]) if emp_row else None
    r688_auto = r688_de_segmento(seg688)
    i14, i25 = ipc_dic(conn, 2014), ipc_dic(conn, 2025)
    fa0_auto = (float(i25) / float(i14)) if (i14 and i25) else None
    fecha_auto = emp_row["fecha_inicio_688"] if emp_row else None
    fecha_1032 = emp_row["fecha_inicio_1032"] if emp_row else None   # fin de la 688 = mes anterior
    ps = params(conn, empresa_id)
    activos = lista(conn, empresa_id)
    if not activos:   # sin inventario en bcr_activo → derivar del detalle cargado en cmi_proyecto
        activos = _activos_desde_cmi_proyecto(conn, empresa_id, fa0_auto, ps)
    out = {}
    for s in ("acueducto", "alcantarillado"):
        p = ps.get(s)
        r688 = float(p["r688"]) if (p and p["r688"] is not None) else r688_auto
        fecha_inicio = (p["fecha_inicio_688"] if (p and p["fecha_inicio_688"]) else fecha_auto)
        t = _t_anios(fecha_inicio, fecha_1032) if fecha_inicio else None
        fa0 = _fa0(p) if (p and p["ipc_dic_2014"] and p["ipc_dic_2025"]) else fa0_auto
        ccp = float(p["ccp_2025"]) if (p and p["ccp_2025"] is not None) else ccp_desde_consumos(conn, empresa_id, s)
        vping = ingresos_vp(conn, empresa_id, s)["total"]          # VP de los ingresos (agregado)
        mods = poir.mods_list(conn, empresa_id, s)
        cmi_cod = poir.cmi_por_codigo(conn, empresa_id, s)         # CMI por activo por modificación
        serie_q = {}   # Q anual = Σ de los meses del año (serie mensual)
        for x in serie_list(conn, empresa_id, s):
            if x["q_m3"] is not None:
                a_i = int(x["anio_tarifario"])
                serie_q[a_i] = (serie_q.get(a_i) or 0.0) + float(x["q_m3"])
        suma_via = sum(via_de_ejecucion(a, r688) or 0.0 for a in activos
                       if a["servicio"] == s and a["vpr0"] is None and a["va0"] is None
                       and not es_terreno(a)                    # los terrenos no absorben ingreso
                       and not (a["codigo"] and a["codigo"] in cmi_cod))
        comp = {1: {"pos": [], "neg": []}, 2: {"pos": [], "neg": []}, 3: {"pos": [], "neg": []}}
        for a in activos:
            if a["servicio"] != s:
                continue
            via688 = via_de_ejecucion(a, r688)
            vpr0 = float(a["vpr0"]) if a["vpr0"] is not None else None
            va0 = a["va0"]
            terr = es_terreno(a)
            if va0 is None and a["vpr0"] is not None and r688 is not None and t is not None and fa0 is not None:
                va0 = va0_de_vpr0(a["vpr0"], r688, t, fa0, terr)     # VPR₀ × (1+r688)^t × fa₀
            # Terrenos (art. 2.1.2.1.3.5.4, par. 3): valor actualizado por IPC, sin descontar ingreso
            # (en la 688 no se depreciaban, solo se remuneraban) y sin capitalizar.
            if va0 is None and terr and via688 is not None and fa0 is not None:
                vpr0 = float(via688) if vpr0 is None else vpr0
                va0 = float(via688) * fa0
            # Ingresos por proyecto: VP(CMI×Q) por activo con la modificación vigente año a año
            if (va0 is None and a["vpr0"] is None and a["codigo"] and r688 is not None
                    and t is not None and fa0 is not None):
                vpq = vp_cmi_q_activo(a["codigo"], mods, cmi_cod, serie_q, r688, fecha_inicio)
                via = via688
                if vpq is not None and via is not None:
                    va0 = va0_de_vpr0(via - vpq, r688, t, fa0)
                    if vpr0 is None:
                        vpr0 = via - vpq
            # Fallback: VIA688 sin VPR₀, repartiendo el VP de ingresos agregado por VIA
            if (va0 is None and a["vpr0"] is None and a["via688"] is not None and vping is not None
                    and suma_via and r688 is not None and t is not None and fa0 is not None):
                vp_j = vping * (float(a["via688"]) / suma_via)
                va0 = va0_de_vpr0(float(a["via688"]) - vp_j, r688, t, fa0)
                if vpr0 is None:
                    vpr0 = float(a["via688"]) - vp_j
            if va0 is None:
                va0 = a["valor_pendiente"]
            if va0 is None:
                continue
            va0 = float(va0)
            prr = float(a["plazo_remanente"]) if a["plazo_remanente"] is not None else None
            ca = float(a["cuota_anual"]) if a["cuota_anual"] is not None else None
            k = a["componente"] if a["componente"] in comp else 3
            item = {"id": a["id"], "nombre": a["nombre"], "origen": a["origen"], "componente": k,
                    "via688": via688, "vpr0": vpr0, "va0": va0, "prr": prr, "ca": ca}
            (comp[k]["pos"] if va0 >= 0 else comp[k]["neg"]).append(item)
        serv = {"componentes": {}, "bcr": 0.0, "cak": 0.0, "descuento": 0.0, "n_desaparecen": 0}
        hay_neg = False
        for k, g in comp.items():
            desc_total = sum(-x["va0"] for x in g["neg"])
            if desc_total > 0:
                hay_neg = True
            # compensar: absorber los negativos en los positivos, prioridad de menor PRR
            neg = desc_total
            orden = 0
            for a in sorted(g["pos"], key=lambda x: (x["prr"] if x["prr"] is not None else 1e9)):
                orden += 1
                a["orden"] = orden
                if neg <= 0:
                    a["descuento"] = 0.0
                    a["va0_comp"] = a["va0"]
                else:
                    take = min(a["va0"], neg)
                    a["descuento"] = take
                    a["va0_comp"] = a["va0"] - take
                    neg -= take
                a["desaparece"] = (a["va0_comp"] <= 1e-6 and a["va0"] > 0)
            bcr_k = sum(a["va0_comp"] for a in g["pos"])
            cak_k = 0.0
            for a in g["pos"]:
                if a["ca"] is not None:
                    cak_k += a["ca"]
                elif a["prr"] and a["prr"] > 0:
                    cak_k += a["va0_comp"] / a["prr"]
            ndes = sum(1 for a in g["pos"] if a.get("desaparece"))
            serv["componentes"][k] = {"positivos": g["pos"], "negativos": g["neg"],
                                       "descuento_total": desc_total, "bcr": bcr_k, "cak": cak_k,
                                       "n_pos": len(g["pos"]), "n_neg": len(g["neg"]),
                                       "n_desaparecen": ndes, "sin_absorber": neg}
            serv["bcr"] += bcr_k
            serv["cak"] += cak_k
            serv["descuento"] += desc_total
            serv["n_desaparecen"] += ndes
        serv["ci"] = serv["cak"] + serv["bcr"] * r_emp
        serv["cmi_bcr"] = (serv["ci"] / ccp) if ccp else None
        serv["ccp"] = ccp
        serv["r688"] = r688
        serv["t"] = t
        serv["fa0"] = fa0
        serv["vp_ingresos"] = vping
        serv["seg688"] = seg688
        serv["sin_param"] = r688 is None          # sin r688 (segmento 688) no se puede derivar el VA₀
        serv["hay_negativos"] = hay_neg
        serv["n_activos"] = sum(c["n_pos"] + c["n_neg"] for c in serv["componentes"].values())
        out[s] = serv
    out["_r"] = r_emp
    out["_seg688"] = seg688
    out["_ipc_14"] = float(i14) if i14 else None
    out["_ipc_25"] = float(i25) if i25 else None
    out["_fecha_688"] = str(fecha_auto) if fecha_auto else None
    return out


def bcr0_calculo(conn, empresa_id, r_emp=None):
    """BCR₀ por servicio y componente con compensación de VA₀<0 (art. 2.1.2.1.5.2.1.1).

    Agregado por servicio y componente derivado del detalle por activo (compensacion_detalle),
    única fuente de verdad de la compensación. CI = Σcak + BCR₀·r; CMI_BCR = CI/CCP."""
    det = compensacion_detalle(conn, empresa_id, r_emp)
    out = {}
    for s in ("acueducto", "alcantarillado"):
        d = det.get(s)
        if not d:
            continue
        comp = {k: {"bcr": v["bcr"], "cak": v["cak"], "n": v["n_pos"]}
                for k, v in d["componentes"].items()}
        out[s] = {"bcr": d["bcr"], "cak": d["cak"], "descuento": d["descuento"], "comp": comp,
                  "ci": d["ci"], "cmi_bcr": d["cmi_bcr"], "ccp": d["ccp"], "r688": d["r688"],
                  "t": d["t"], "fa0": d["fa0"], "vp_ingresos": d["vp_ingresos"],
                  "seg688": d["seg688"], "sin_param": d["sin_param"]}
    for gk in ("_r", "_seg688", "_ipc_14", "_ipc_25", "_fecha_688"):
        out[gk] = det.get(gk)
    return out


def _vp_q(conn, empresa_id, servicio, r688):
    """VP del agua facturada real: Σ q_m3/(1+r688)^año (solo real, no proyectado). Base para que el
    SISTEMA calcule el ingreso por activo —no se carga—: VP(CMI×Q)ⱼ = cmiⱼ · VP(Q)."""
    if not r688:
        return 0.0
    por_anio = {}
    for s in serie_list(conn, empresa_id, servicio):
        if int(s["proyectado"] or 0):
            continue
        q = s["q_m3"]
        if q is None:
            continue
        i = int(s["anio_tarifario"]); por_anio[i] = por_anio.get(i, 0.0) + float(q)
    return sum(q / ((1 + r688) ** i) for i, q in por_anio.items())


def _vp_por_cmi(conn, empresa_id, servicio, r688, tipo, filas):
    """VP del ingreso por cada $/m³ de CMI del ÚLTIMO tramo, para repartir entre los activos de ese
    tramo el ingreso REALMENTE facturado durante toda la 688 (art. 2.1.2.1.3.5.5: «si la persona
    prestadora realizó modificaciones al CMI, deberá utilizar el valor aplicado durante el periodo»).

    Con un solo tramo es el VP(Q) de siempre (cmiⱼ·VP(Q)). Con varios tramos (estudios con
    inventarios distintos) el VP del componente sale del Paso 1, mes a mes con el CMI vigente
    (sin terrenos para el BCR), y se reparte según la participación de cada activo en el CMI del
    último tramo: VP(CMI×Q)ⱼ = cmiⱼ / Σcmi · VP_componente."""
    vpq = _vp_q(conn, empresa_id, servicio, r688)
    campo = "bcr" if tipo == "bcr" else "poir"
    if len(cmi_tramos(conn, empresa_id, servicio).get(campo) or []) <= 1:
        return vpq
    ing = ingresos_vp(conn, empresa_id, servicio)
    tot = ing.get("total_vp_bcr") if tipo == "bcr" else ing.get("total_vp_poir")
    suma = sum(float(r["cmi"]) for r in filas if r["cmi"] is not None
               and not (tipo == "bcr" and "TERRENO" in str(r["nombre"] or "").upper()))
    return (tot / suma) if (tot is not None and suma) else vpq


def cmi_inicio(conn, empresa_id, tipo="bcr", r_emp=None):
    """Costos de un componente del CMI688 (tipo='bcr' | 'poir') para el PERÍODO DE INICIO, a partir
    del detalle de CMI por proyecto cargado en el Paso 02 y de la validación del Paso 01.

    El CMI del período de inicio es el que se venía cobrando al cierre de la 688: por eso se toma
    = Σ CMI individual del ÚLTIMO tramo = CMI total del último tramo del componente (Paso 01). La
    base de capital (BCR₀ para 'bcr'; VI_POIR₀ para 'poir'), insumo del primer recálculo, se deriva
    del soporte de esos activos: VA₀ⱼ = VPR₀ⱼ·fa0 (VPR₀ = VIA − VP(CMI×Q) si no viene
    explícito), compensando los VA₀ negativos contra los positivos (art. 2.1.2.1.5.2.1.1);
    cak = Σ VA₀d/PRR; CI = Σcak + base·r. Para 'bcr', si no hay soporte cargado la base cae a la de
    activos (bcr0_calculo). Una sola fuente de verdad para los cuadros de los Pasos 2 y 3 y para la
    proyección. Las claves de salida ('cmi_bcr', 'bcr', 'cak', 'ci', 'cmi_bcr_ci') son genéricas del
    componente: en 'poir' representan el CMI_POIR y su base."""
    tipo = (tipo or "bcr").strip().lower()
    emp_row = conn.execute(text(
        "SELECT r, suscriptores_seg, fecha_inicio_688, fecha_inicio_1032 FROM empresa WHERE id=:e"),
        {"e": empresa_id}).mappings().first()
    if r_emp is None:
        r_emp = float(emp_row["r"]) if (emp_row and emp_row["r"] is not None) else 0.0
    seg688 = segmento_688(emp_row["suscriptores_seg"]) if emp_row else None
    r688_auto = r688_de_segmento(seg688)
    i14, i25 = ipc_dic(conn, 2014), ipc_dic(conn, 2025)
    fa0_auto = (float(i25) / float(i14)) if (i14 and i25) else None
    fecha_auto = emp_row["fecha_inicio_688"] if emp_row else None
    fecha_1032 = emp_row["fecha_inicio_1032"] if emp_row else None
    ps = params(conn, empresa_id)
    servs = _servicios_empresa(conn, empresa_id)
    tramos_c = cmi_tramos_componente(conn, empresa_id).get(tipo, [])
    ultimo = tramos_c[-1] if tramos_c else None
    ult_idx = ultimo["idx"] if ultimo else None
    # Robustez: si aún no hay serie del Paso 01 pero sí se cargó el detalle, usa el tramo máximo
    # presente en cmi_proyecto (sin total contra el cual validar).
    if ult_idx is None:
        mx = conn.execute(text(
            "SELECT max(tramo) FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t"),
            {"e": empresa_id, "t": tipo}).scalar()
        ult_idx = int(mx) if mx is not None else None
    rows = conn.execute(text(
        "SELECT servicio, nombre, cmi, vpr0, valor_via688, vp_cmi_q, prr, vida_util "
        "FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t AND tramo=:tr"),
        {"e": empresa_id, "t": tipo, "tr": ult_idx}).mappings().all() if ult_idx else []
    by_serv = {}
    for r in rows:
        by_serv.setdefault(r["servicio"], []).append(r)
    calc_fallback = None
    out = {}
    for s in servs:
        p = ps.get(s)
        r688 = float(p["r688"]) if (p and p["r688"] is not None) else r688_auto
        fecha_inicio = (p["fecha_inicio_688"] if (p and p["fecha_inicio_688"]) else fecha_auto)
        t = _t_anios(fecha_inicio, fecha_1032) if fecha_inicio else None
        fa0 = _fa0(p) if (p and p["ipc_dic_2014"] and p["ipc_dic_2025"]) else fa0_auto
        ccp = float(p["ccp_2025"]) if (p and p["ccp_2025"] is not None) else ccp_desde_consumos(conn, empresa_id, s)
        total01 = (ultimo["totales"].get(s) if ultimo else None)
        rs = by_serv.get(s, [])
        n = len(rs)
        suma_cmi = sum(float(r["cmi"]) for r in rs if r["cmi"] is not None) if rs else None
        # CMI del período de inicio: lo cargado (Σ) si existe; si no, el total del Paso 01.
        cmi_c = suma_cmi if (suma_cmi is not None and n > 0) else total01
        sin_serie = total01 is None               # cargado sin serie del Paso 01 para validar
        tol = max(0.01, 0.0005 * abs(total01)) if total01 else 0.01
        ok = (suma_cmi is not None and total01 is not None and abs(suma_cmi - total01) <= tol)
        # Cadena de valores del soporte, tal como la calcula el modelo (hojas 06_5 / 06_BCR0),
        # separada por el signo del VPR₀. Es el resumen que se muestra en los Pasos 2/3 (antes de
        # compensar):
        #   VPR₀ = VIA688 (dic-2014) − VP(CMI·Q) (ingresos, dic-2014)  [dic-2014, al inicio de la 688];
        #   VA₀ = VPR₀ × (1+r688)^t × fa0  [dic-2025] (art. 2.1.2.1.3.5.5);
        #   terrenos: VA₀ = VIA × fa0, sin descontar ingreso ni capitalizar (art. 2.1.2.1.3.5.4, par. 3).
        # El VP(CMI·Q) lo deriva el sistema (cmi × VP(Q)).
        cad = {"pos": {"n": 0, "via": 0.0, "vp": 0.0, "dif": 0.0, "vpr0": 0.0, "va0": 0.0},
               "neg": {"n": 0, "via": 0.0, "vp": 0.0, "dif": 0.0, "vpr0": 0.0, "va0": 0.0}}
        okva0 = fa0 is not None                                   # VA₀ = VPR₀·fa0 requiere fa0
        pos, neg, con_soporte, todos = [], 0.0, False, []
        terr = {"va0": 0.0, "cak": 0.0, "cmi": 0.0, "n": 0}   # subtotal de TERRENOS, para separar el BCR neto
        vpq = _vp_por_cmi(conn, empresa_id, s, r688, tipo, rs)   # VP por $/m³: el sistema calcula el ingreso
        for r in rs:
            via = float(r["valor_via688"]) if r["valor_via688"] is not None else None
            cmi_a = float(r["cmi"]) if r["cmi"] is not None else None
            es_terr = "TERRENO" in (str(r["nombre"]) if r["nombre"] else "").upper()
            # Ingreso recuperado vía CMI = cmi × VP(Q); terrenos no se descuentan (solo se remuneraban).
            # POIR: el ingreso se recupera con el CMI_POIR PLANEADO (no el ejecutado); se usa el
            # VP(CMI×Q) persistido (cmi planeado × demanda). El cmi por activo del POIR es proporcional
            # al VIA ejecutado (0 si no se ejecutó) y no sirve para el VP del ingreso.
            if tipo == "poir":
                vp = 0.0 if es_terr else (float(r["vp_cmi_q"]) if r["vp_cmi_q"] is not None else None)
            else:
                vp = 0.0 if es_terr else ((cmi_a * vpq) if cmi_a is not None else None)
            dif = (via - vp) if (via is not None and vp is not None) else None
            vpr0 = dif   # VPR₀ = VIA − VP(CMI×Q) en dic-2014 (sin capitalizar)
            if vpr0 is None:
                continue
            g = cad["pos"] if vpr0 >= 0 else cad["neg"]
            g["n"] += 1
            if via is not None:
                g["via"] += via
            if vp is not None:
                g["vp"] += vp
            if dif is not None:
                g["dif"] += dif
            g["vpr0"] += vpr0
            if okva0:
                va0 = va0_de_vpr0(vpr0, r688, t, fa0, es_terr)
                if va0 is None:
                    continue
                g["va0"] += va0
                con_soporte = True
                prr = float(r["prr"]) if r["prr"] is not None else None
                todos.append({"va0": va0, "prr": prr})
                if es_terr:
                    terr["va0"] += va0; terr["n"] += 1
                    if cmi_a is not None:
                        terr["cmi"] += cmi_a
                    if prr and prr > 0:
                        terr["cak"] += va0 / prr
                if va0 >= 0:
                    pos.append({"va0": va0, "prr": prr, "nombre": r["nombre"], "terreno": es_terr})
                else:
                    neg += -va0
        vpr0_pos, vpr0_neg = cad["pos"]["vpr0"], cad["neg"]["vpr0"]
        n_pos, n_neg = cad["pos"]["n"], cad["neg"]["n"]
        base = cak = ci = None
        descuento = neg
        if con_soporte:
            negtot = neg
            for a in sorted(pos, key=lambda x: (x["prr"] if x["prr"] is not None else 1e9)):
                if negtot <= 0:
                    a["va0d"] = a["va0"]; continue
                take = min(a["va0"], negtot); a["va0d"] = a["va0"] - take; negtot -= take
            base = sum(a["va0d"] for a in pos)
            cak = sum((a["va0d"] / a["prr"]) for a in pos if a["prr"] and a["prr"] > 0)
            ci = cak + base * r_emp
        elif tipo == "bcr":
            # Solo el BCR tiene inventario de activos como respaldo alterno.
            if calc_fallback is None:
                calc_fallback = bcr0_calculo(conn, empresa_id, r_emp)
            cf = calc_fallback.get(s, {})
            base, cak, ci = cf.get("bcr"), cf.get("cak"), cf.get("ci")
            descuento = cf.get("descuento") or 0.0
        # CMI "firmado": incluye los VA₀ negativos (sobre-recuperación) sin compensar ni piso en 0.
        # Es el que muestra el Paso 3·BCR_POIR: negativo si la ejecución < lo planeado, positivo con
        # ejecución real. (El cmi_bcr_ci compensado — solo positivos — se usa en la base y la proyección.)
        cmi_ci_signed = base_sg = cak_sg = ci_sg = None
        if con_soporte and ccp:
            base_sg = sum(a["va0"] for a in todos)
            cak_sg = sum((a["va0"] / a["prr"]) for a in todos if a["prr"] and a["prr"] > 0)
            ci_sg = cak_sg + base_sg * r_emp
            cmi_ci_signed = ci_sg / ccp
        out[s] = {"cmi_bcr": cmi_c, "total01": total01, "suma_cmi": suma_cmi, "n": n, "ok": ok,
                  "sin_serie": sin_serie,
                  "vpr0_pos": vpr0_pos, "vpr0_neg": vpr0_neg, "n_pos": n_pos, "n_neg": n_neg,
                  "cad_pos": cad["pos"], "cad_neg": cad["neg"], "cad_okva0": okva0,
                  "bcr": base, "cak": cak, "ci": ci, "ccp": ccp, "r688": r688, "t": t, "fa0": fa0,
                  "con_soporte": con_soporte, "descuento": descuento, "seg688": seg688,
                  "cmi_bcr_ci": (ci / ccp if (ci is not None and ccp) else None),
                  "cmi_ci_signed": cmi_ci_signed,
                  "base_sg": base_sg, "cak_sg": cak_sg, "ci_sg": ci_sg,
                  "terr": terr,
                  # Detalle por activo ya compensado (VA₀ⱼ a dic-2025, PRRⱼ): punto de partida de
                  # la BCR expost de los años 1–10 (bcr_anual_service). None sin soporte cargado.
                  "activos": ([{"nombre": a["nombre"], "va": a["va0d"], "prr": a["prr"],
                                "terreno": a["terreno"]} for a in pos] if con_soporte else None),
                  "sin_param": r688 is None}
    out["_tipo"] = tipo
    out["_r"] = r_emp
    out["_seg688"] = seg688
    out["_ipc_14"] = float(i14) if i14 else None
    out["_ipc_25"] = float(i25) if i25 else None
    out["_fecha_688"] = str(fecha_auto) if fecha_auto else None
    out["_ultimo"] = (ultimo["desde"] + " → " + ultimo["hasta"]) if ultimo else None
    return out


def cmi_base_componentes(bcr_ini, poir_ini, comp_det, r_emp, conj=None):
    """Desglose del CMI de referencia del período de inicio por COMPONENTE (Paso 6): CMI_BCR (neto, sin
    terrenos), CMI_POIR, CMI terrenos, obras por fuera del POIR (VIDIF_688) y CMI administrativos —cada
    uno con cobrado (dic-2025), base compensada (Σ VA₀c), CAK, CI y CMI = CI/CCP— y el total.

    La base de cada componente sale de la compensación del CONJUNTO (`conj` = compensacion_conjunto,
    art. 2.1.2.1.5.2.1.1): los VA₀ negativos del POIR no ejecutado se descuentan de los positivos del
    servicio, así que reducen la base de los activos que los absorben (BCR, VIDIF…) y el CMI_POIR
    queda con lo ejecutado. Con el modo «arrastrar», la sobre-recuperación del POIR no toca la base y
    se informa como arrastrada. Sin `conj` (compatibilidad) se usa la compensación por componente."""
    out = {}
    servs = [k for k in bcr_ini.keys() if not str(k).startswith("_")]
    for s in servs:
        b = bcr_ini.get(s) or {}
        p = poir_ini.get(s) or {}
        cj = (conj or {}).get(s) if conj else None
        if cj and not ((cj.get("por_origen") or {}).get("bcr") or (cj.get("por_origen") or {}).get("poir")):
            cj = None     # empresa sin soporte en cmi_proyecto (inventario bcr_activo): sin cambio
        ccp = (cj or {}).get("ccp") or b.get("ccp")
        fa0 = b.get("fa0")
        terr = b.get("terr") or {"va0": 0.0, "cak": 0.0, "cmi": 0.0, "n": 0}
        po = (cj or {}).get("por_origen") or {}

        def _ref(base, cak, ccp=ccp):
            return ((cak + base * r_emp) / ccp) if (base is not None and cak is not None and ccp) else None

        def _de(origen):
            g = po.get(origen)
            return (g["va0d"], g["cak"], g["n"]) if g else (0.0, 0.0, 0)

        comps = []
        # 1) CMI_BCR neto (BCR − terrenos)
        ntot = b.get("suma_cmi") if b.get("suma_cmi") is not None else (b.get("total01") or 0.0)
        ncob = ((ntot - terr["cmi"]) * fa0) if (fa0 is not None) else None
        if cj:
            nbase, ncak, nn = _de("bcr")
            comps.append({"key": "bcr", "label": "CMI_BCR", "sub": "infraestructura y gestión ambiental",
                          "base_lab": "BCR₀", "kind": "bcr", "n": nn, "cobrado": ncob, "base": nbase,
                          "cak": ncak, "ci": ncak + nbase * r_emp, "ref": _ref(nbase, ncak),
                          "descuento": (po.get("bcr") or {}).get("descuento", 0.0)})
        elif b.get("bcr") is not None and b.get("cak") is not None:
            nbase = b["bcr"] - terr["va0"]; ncak = b["cak"] - terr["cak"]
            comps.append({"key": "bcr", "label": "CMI_BCR", "sub": "infraestructura y gestión ambiental",
                          "base_lab": "BCR₀", "kind": "bcr", "n": b.get("n_pos"),
                          "cobrado": ncob, "base": nbase, "cak": ncak,
                          "ci": (ncak + nbase * r_emp), "ref": _ref(nbase, ncak)})
        # 2) CMI_POIR
        pcob = ((p.get("total01") or 0.0) * fa0) if (fa0 is not None) else None
        if cj:
            pbase, pcak, pn = _de("poir")
            g = po.get("poir") or {}
            comps.append({"key": "poir", "label": "CMI_POIR", "sub": "plan de obras 688 (ejecutado)",
                          "base_lab": "VI_POIR₀", "kind": "poir", "n": pn, "cobrado": pcob,
                          "base": pbase, "cak": pcak, "ci": pcak + pbase * r_emp, "ref": _ref(pbase, pcak),
                          "raw": (g.get("va0") if g else None), "neg": g.get("neg", 0.0),
                          "modo": cj.get("modo"), "arrastrado": cj.get("arrastrado", 0.0)})
        else:
            comps.append({"key": "poir", "label": "CMI_POIR", "sub": "plan de obras 688",
                          "base_lab": "VI_POIR₀", "kind": "poir", "n": p.get("n"),
                          "cobrado": pcob, "base": p.get("bcr"), "cak": p.get("cak"), "ci": p.get("ci"),
                          "ref": p.get("cmi_bcr_ci"), "raw": p.get("base_sg")})
        # 3) CMI terrenos
        if terr["n"] or (cj and po.get("terreno")):
            tbase, tcak, tn = _de("terreno") if cj else (terr["va0"], terr["cak"], terr["n"])
            comps.append({"key": "terr", "label": "CMI terrenos", "sub": "remuneración del suelo (no se deprecia)",
                          "base_lab": "VA₀ terrenos", "kind": "bcr", "n": tn,
                          "cobrado": ((terr["cmi"] * fa0) if (fa0 is not None) else None),
                          "base": tbase, "cak": tcak, "ci": (tcak + tbase * r_emp), "ref": _ref(tbase, tcak)})
        # 4) Obras por fuera del POIR (VIDIF_688)
        if cj and po.get("vidif"):
            vbase, vcak, vn = _de("vidif")
            comps.append({"key": "vidif", "label": "CMI obras por fuera del POIR", "sub": "VIDIF_688 (art. 2.1.2.1.3.5.6)",
                          "base_lab": "VA₀ VIDIF", "kind": "bcr", "n": vn, "cobrado": None,
                          "base": vbase, "cak": vcak, "ci": vcak + vbase * r_emp, "ref": _ref(vbase, vcak),
                          "descuento": po["vidif"].get("descuento", 0.0)})
        # 5) CMI administrativos (VI_AO)
        if cj:
            abase, acak, an = _de("admin")
        else:
            c3 = ((comp_det.get(s, {}) or {}).get("componentes", {}) or {}).get(3)
            abase, acak, an = ((c3.get("bcr") or 0.0), (c3.get("cak") or 0.0), c3.get("n_pos")) if (c3 and c3.get("n_pos")) else (0.0, 0.0, 0)
        if an:
            comps.append({"key": "admin", "label": "CMI administrativos", "sub": "activos administrativos y operativos",
                          "base_lab": "VA₀ admin.", "kind": "bcr", "n": an,
                          "cobrado": None, "base": abase, "cak": acak,
                          "ci": (acak + abase * r_emp), "ref": _ref(abase, acak)})
        else:
            comps.append({"key": "admin", "label": "CMI administrativos", "sub": "activos administrativos y operativos",
                          "base_lab": "VA₀ admin.", "kind": "admin", "n": 0,
                          "cobrado": None, "base": None, "cak": None, "ci": None, "ref": None})
        tcob = sum(c["cobrado"] for c in comps if c.get("cobrado") is not None)
        tref = sum(c["ref"] for c in comps if c.get("ref") is not None)
        out[s] = {"ccp": ccp, "fa0": fa0, "r": r_emp, "comps": comps,
                  "total_cob": tcob, "total_ref": tref,
                  "total_var": (((tref - tcob) / tcob * 100) if tcob else None),
                  "r688": b.get("r688"), "t": b.get("t"), "seg688": b.get("seg688"),
                  "conj": cj}
    return out


def poir_provision(conn, empresa_id, r_emp=None, anio_eval=None):
    """Provisión POIR (Res. CRA 950 de 2021, art. 2.1.2.1.10.1) ACTIVO POR ACTIVO, contra el ÚLTIMO
    POIR (último tramo de poir_plan). Para cada activo j y un año de evaluación p:
        DIFⱼ = CMI_planeadoⱼ − CMI_ejecutadoⱼ   (en $/m³)
        Provisiónⱼ = MÁX( DIFⱼ · VP(Q)ₚ · (1+r)^p · (IPC_p / IPC_dic_2014) , 0 )
    VP(Q)ₚ = Σ_{i=1..p} AF_realᵢ/(1+r)^i  (m³ facturados descontados al WACC de la 688 hasta el año p). El
    MÁX evita que la sobre-ejecución de un activo compense la sub-ejecución de otro. CMI_ejecutadoⱼ se
    escala del plan por el valor que ENTRÓ EN OPERACIÓN (con fecha de operación); las OBRAS EN CURSO (valor
    sin fecha) reducen el Saldo pero no el CMI. Saldoⱼ = valor_planeadoⱼ − (valor en operación + en curso).
    Devuelve, por servicio, los totales Provisión/Saldo, el detalle por activo y los componentes del
    cálculo; y a nivel raíz el año evaluado y los años disponibles (≥5) para el selector. r_emp se recibe
    por consistencia de firma; el descuento usa el WACC de la 688 (no el r de la 1032)."""
    emp_row = conn.execute(text(
        "SELECT suscriptores_seg, fecha_inicio_1032 FROM empresa WHERE id=:e"),
        {"e": empresa_id}).mappings().first()
    seg688 = segmento_688(emp_row["suscriptores_seg"]) if emp_row else None
    r688_auto = r688_de_segmento(seg688)
    i14 = ipc_dic(conn, 2014)
    if not i14:
        i14 = conn.execute(text(
            "SELECT ipc_dic_2014 FROM bcr_param WHERE empresa_id=:e AND ipc_dic_2014 IS NOT NULL LIMIT 1"),
            {"e": empresa_id}).scalar()
    i14 = float(i14) if i14 else None
    fecha_1032 = emp_row["fecha_inicio_1032"] if emp_row else None
    anio_corte = fecha_1032.year if fecha_1032 else 2026
    ps = params(conn, empresa_id)
    servs = _servicios_empresa(conn, empresa_id)
    # Planeado = último tramo del POIR (el POIR actualizado vigente).
    tr = conn.execute(text("SELECT max(tramo) FROM poir_plan WHERE empresa_id=:e"), {"e": empresa_id}).scalar()
    plan = {}
    if tr is not None:
        for row in conn.execute(text(
                "SELECT servicio, id_activo, valor_poir, cmi FROM poir_plan WHERE empresa_id=:e AND tramo=:tr"),
                {"e": empresa_id, "tr": tr}).mappings().all():
            s = (row["servicio"] or "").strip().lower()
            plan[(s, str(row["id_activo"]).strip())] = {
                "valor": float(row["valor_poir"]) if row["valor_poir"] is not None else 0.0,
                "cmi": float(row["cmi"]) if row["cmi"] is not None else 0.0}
    # Ejecutado: en operación (con fecha) vs obra en curso (sin fecha de operación).
    oper, curso = {}, {}
    for row in conn.execute(text(
            "SELECT id_activo, servicio, valor_ejecutado, fecha_operacion FROM poir_ejec_registro WHERE empresa_id=:e"),
            {"e": empresa_id}).mappings().all():
        s = (row["servicio"] or "").strip().lower()
        k = (s, str(row["id_activo"]).strip())
        v = float(row["valor_ejecutado"]) if row["valor_ejecutado"] is not None else 0.0
        if row["fecha_operacion"]:
            oper[k] = oper.get(k, 0.0) + v
        else:
            curso[k] = curso.get(k, 0.0) + v
    # AF real (m³ facturados) por año tarifario (índice 688) por servicio.
    af = {}
    for x in serie_list(conn, empresa_id):
        if x["q_m3"] is None:
            continue
        s = (x["servicio"] or "").strip().lower()
        a = int(x["anio_tarifario"])
        af.setdefault(s, {})
        af[s][a] = af[s].get(a, 0.0) + float(x["q_m3"])
    max_anio = max((max(d.keys()) for d in af.values() if d), default=10)
    if anio_eval is None:
        anio_eval = max_anio
    anio_eval = max(1, min(int(anio_eval), max_anio))
    out = {}
    for s in servs:
        p = ps.get(s)
        r688 = float(p["r688"]) if (p and p["r688"] is not None) else r688_auto
        afs = af.get(s, {})
        vpq = (sum(afs.get(i, 0.0) / ((1 + r688) ** i) for i in range(1, anio_eval + 1)) if r688 else 0.0)
        fdd = ((1 + r688) ** anio_eval) if r688 else 1.0
        # El último año tarifario del POIR ancla al corte de la 1032 (año de inicio 1032); se cuenta hacia atrás.
        cal_year = anio_corte - (max_anio - anio_eval)
        # IPC de junio del año calendario (como en el modelo); si no hay junio, cae a diciembre y luego al más cercano.
        rip = conn.execute(text(
            "SELECT mes, indice FROM indice_ipc WHERE anio=:a AND indice IS NOT NULL "
            "ORDER BY CASE WHEN mes=6 THEN 0 WHEN mes=12 THEN 1 ELSE 2 END, abs(mes-6) LIMIT 1"),
            {"a": cal_year}).mappings().first()
        ipc_val = float(rip["indice"]) if rip else None
        ipc_mes = int(rip["mes"]) if rip else None
        ipc = (ipc_val / i14) if (ipc_val and i14) else None
        activos, prov_tot, saldo_tot = [], 0.0, 0.0
        for (serv, idv), pl in plan.items():
            if serv != s:
                continue
            cmi_plan, valor_plan = pl["cmi"], pl["valor"]
            v_oper = oper.get((s, idv), 0.0)
            v_curso = curso.get((s, idv), 0.0)
            cmi_ejec = (cmi_plan * (v_oper / valor_plan)) if valor_plan else 0.0
            dif = cmi_plan - cmi_ejec
            prov = (max(dif * vpq * fdd * ipc, 0.0) if ipc is not None else None)
            saldo = valor_plan - (v_oper + v_curso)
            activos.append({"id": idv, "cmi_plan": cmi_plan, "cmi_ejec": cmi_ejec, "dif": dif,
                            "prov": prov, "valor_plan": valor_plan, "valor_oper": v_oper,
                            "valor_curso": v_curso, "saldo": saldo})
            prov_tot += prov or 0.0
            if saldo > 0:
                saldo_tot += saldo
        activos.sort(key=lambda a: str(a["id"]))
        out[s] = {"anio_eval": anio_eval, "vpq": vpq, "fdd": fdd, "ipc": ipc, "ipc_val": ipc_val,
                  "ipc_mes": ipc_mes, "cal_year": cal_year,
                  "provision": (prov_tot if ipc is not None else None), "saldo": saldo_tot,
                  "activos": activos, "r688": r688, "n": len(activos)}
    out["_anio_eval"] = anio_eval
    out["_max_anio"] = max_anio
    out["_anios"] = list(range(5, max_anio + 1)) if max_anio >= 5 else list(range(1, max_anio + 1))
    out["_i14"] = i14
    return out


def bcr0_inicio(conn, empresa_id, r_emp=None):
    """Compat: componente BCR del período de inicio (= cmi_inicio con tipo='bcr')."""
    return cmi_inicio(conn, empresa_id, "bcr", r_emp)


# ---------------- Compensación de la base sobre el conjunto (art. 2.1.2.1.5.2.1.1) ----------------
CORTE_688 = date(2026, 6, 30)        # corte de la 688: TO y entrada en operación al 30-jun-2026
MODOS_COMPENSACION = {
    "conjunto": "Art. 2.1.2.1.5.2.1.1: los VA₀ negativos (POIR incluido) se descuentan de los positivos "
                "del mismo servicio (BCR + POIR + obras por fuera del POIR + VI_AO)",
    "arrastrar": "Lectura alternativa: la sobre-recuperación del POIR no toca la BCR₀ y se arrastra "
                 "para compensar el POIR futuro",
}


def anios_entre(d0, d1):
    """Años (días/365) entre dos fechas; la convención de la hoja BCR0_POIR_1032."""
    return (d1 - d0).days / 365.0


def prr_por_operacion(pr, fecha_op, corte=CORTE_688):
    """PRR₀ = PR − TO al 30-jun-2026 (par. 2 del art. 2.1.2.1.3.5.12), al entero mayor y mínimo 1.
    Sin fecha de operación (activo no ejecutado) se devuelve PR como referencia."""
    if pr is None:
        return None
    if not fecha_op:
        return float(pr)
    to = max(anios_entre(fecha_op, corte), 0.0)
    return float(max(math.ceil(float(pr) - to - 1e-9), 1))


def _hay_058(conn):
    """¿Está aplicada la migración 058? (evita abortar la transacción si falta la columna)."""
    return bool(conn.execute(text(
        "SELECT 1 FROM information_schema.columns WHERE table_name='empresa' "
        "AND column_name='compensacion_poir688'")).scalar())


def modo_compensacion(conn, empresa_id):
    m = None
    if _hay_058(conn):
        m = conn.execute(text("SELECT compensacion_poir688 FROM empresa WHERE id=:e"),
                         {"e": empresa_id}).scalar()
    return m if m in MODOS_COMPENSACION else "conjunto"


def set_modo_compensacion(conn, empresa_id, modo, incluir_por_confirmar=None):
    if modo not in MODOS_COMPENSACION:
        return False, "modo de compensación inválido"
    conn.execute(text("UPDATE empresa SET compensacion_poir688=:m WHERE id=:e"),
                 {"m": modo, "e": empresa_id})
    if incluir_por_confirmar is not None:
        conn.execute(text("UPDATE empresa SET vidif_incluir_por_confirmar=:v WHERE id=:e"),
                     {"v": bool(incluir_por_confirmar), "e": empresa_id})
    return True, None


def compensar(pos, neg_total):
    """Reparte `neg_total` (Σ|VA₀<0|) sobre los positivos `pos` (lista de dicts con va0, prr) por
    orden de menor PRR₀ y, a igual PRR₀, mayor valor (art. 2.1.2.1.5.2.1.1). Escribe en cada activo
    orden, descuento, va0d y desaparece. Devuelve el remanente sin absorber."""
    neg = neg_total
    orden = 0
    for a in sorted(pos, key=lambda x: ((x["prr"] if x["prr"] is not None else 1e9), -x["va0"])):
        orden += 1
        a["orden"] = orden
        take = min(a["va0"], neg) if neg > 0 else 0.0
        a["descuento"] = take
        a["va0d"] = a["va0"] - take
        a["desaparece"] = (a["va0"] > 0 and a["va0d"] <= 1e-6)
        neg -= take
    return max(neg, 0.0)


def vidif_lista(conn, empresa_id):
    if not _hay_058(conn):
        return []
    return conn.execute(text(
        "SELECT * FROM bcr_vidif WHERE empresa_id=:e ORDER BY servicio, id_obra"),
        {"e": empresa_id}).mappings().all()


def vidif_calculo(conn, empresa_id):
    """VIDIF_688 por obra (art. 2.1.2.1.3.5.6): obras en operación al 30-jun-2026, no incluidas en el
    POIR, con contribución a las metas del art. 9 de la Res. 688 (mod. Res. 798/2017).
    VA₀ = costo × IPC dic-2025 / IPC del mes de operación (sin descuento de ingreso ni r688);
    PRR₀ = PR − TO. Devuelve {servicio: {"obras": [...], "va0": Σ, "n": n incluidas}}."""
    incl_pc = bool(_hay_058(conn) and conn.execute(text(
        "SELECT vidif_incluir_por_confirmar FROM empresa WHERE id=:e"), {"e": empresa_id}).scalar())
    out = {"_incluir_por_confirmar": incl_pc}
    for r in vidif_lista(conn, empresa_id):
        s = r["servicio"]
        d = out.setdefault(s, {"obras": [], "va0": 0.0, "n": 0, "cak": 0.0})
        fo = r["fecha_operacion"]
        fa, ym = _fa_ao(conn, fo.strftime("%Y-%m") if fo else None)
        motivo = None
        if not r["en_operacion"]:
            motivo = "no está en operación"
        elif not fo:
            motivo = "sin fecha de entrada en operación"
        elif fo > CORTE_688:
            motivo = "entró en operación después del 30-jun-2026"
        elif r["contribuyo_metas"] == "NO":
            motivo = "no contribuyó a las metas (art. 9 Res. 688)"
        elif r["contribuyo_metas"] == "POR CONFIRMAR" and not incl_pc:
            motivo = "contribución a metas por confirmar (excluida por parámetro)"
        elif r["costo"] is None:
            motivo = "sin costo"
        elif r["pr"] is None:
            motivo = "sin PR (tabla del art. 2.1.2.1.3.5.13)"
        elif fa is None:
            motivo = "falta el IPC del mes de operación"
        va0 = (float(r["costo"]) * fa) if (fa is not None and r["costo"] is not None) else None
        prr = prr_por_operacion(r["pr"], fo) if (r["pr"] is not None and fo) else None
        o = {"id": r["id_obra"], "nombre": r["descripcion"], "contrato": r["contrato"],
             "tipo_activo": r["tipo_activo"], "pr": r["pr"], "fecha": fo, "costo": r["costo"],
             "fa": fa, "va0": va0, "prr": prr, "contribuyo": r["contribuyo_metas"],
             "en_operacion": r["en_operacion"], "observacion": r["observacion"],
             "incluida": motivo is None, "motivo": motivo,
             "to": (anios_entre(fo, CORTE_688) if fo else None)}
        d["obras"].append(o)
        if motivo is None:
            d["va0"] += va0
            d["n"] += 1
            d["cak"] += va0 / prr if prr else 0.0
    return out


_A_VIDIF = {
    "id_obra": ("id_obra", "id", "id_activo", "codigo", "obra"),
    "servicio": ("servicio", "serv"),
    "contrato": ("contrato", "no_contrato", "numero_contrato"),
    "descripcion": ("descripcion", "descripción", "nombre", "obra_descripcion"),
    "tipo_activo": ("tipo_activo", "tipo", "tipo_de_activo"),
    "pr": ("pr", "plazo_recuperacion", "plazo_de_recuperacion", "pr_anios", "vida_util"),
    "fecha_operacion": ("fecha_operacion", "fecha_entrada_operacion", "fecha_de_entrada_en_operacion",
                        "fecha_operación", "fecha"),
    "costo": ("costo", "costo_operacion", "valor", "costo_anio_operacion"),
    "en_operacion": ("en_operacion", "en_operación", "operacion", "en_operacion_30jun2026"),
    "contribuyo_metas": ("contribuyo_metas", "contribuyó_a_metas", "contribuyo_a_metas", "contribucion_metas",
                         "contribuyo"),
    "observacion": ("observacion", "observación", "observaciones"),
}


def _si_no(v):
    t = str(v or "").strip().upper().replace("Í", "I")
    if t in ("SI", "S", "1", "TRUE", "VERDADERO", "X"):
        return "SI"
    if t in ("NO", "N", "0", "FALSE", "FALSO"):
        return "NO"
    return "POR CONFIRMAR"


def vidif_cargar(conn, empresa_id, contenido, usuario_id=None):
    """Carga la plantilla de obras por fuera del POIR (VIDIF_688). Reemplaza lo cargado."""
    import ingesta as _ing
    rows = _ing._rows(contenido)
    if not rows:
        return 0, ["el archivo está vacío o sin encabezado"]
    cols = set(h for h in rows[0].keys() if h)
    faltan = [c for c in ("id_obra", "servicio", "fecha_operacion", "costo") if not (cols & set(_A_VIDIF[c]))]
    if faltan:
        return 0, ["faltan columnas obligatorias: " + ", ".join(faltan)]

    def _col(r, k):
        for n in _A_VIDIF[k]:
            if n in r and str(r.get(n) or "").strip() != "":
                return r.get(n)
        return None

    conn.execute(text("DELETE FROM bcr_vidif WHERE empresa_id=:e"), {"e": empresa_id})
    ok, err = 0, []
    for i, r in enumerate(rows, 2):
        idv = _col(r, "id_obra")
        serv = _ing._norm_serv(_col(r, "servicio"))
        if not idv:
            err.append(f"fila {i}: falta id_obra"); continue
        if serv not in ("acueducto", "alcantarillado"):
            err.append(f"fila {i}: servicio inválido '{_col(r, 'servicio')}'"); continue
        fo = _parse_fecha(_col(r, "fecha_operacion"))
        if fo is None:
            err.append(f"fila {i}: fecha de entrada en operación inválida"); continue
        eo = _col(r, "en_operacion")
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO bcr_vidif(empresa_id,id_obra,servicio,contrato,descripcion,tipo_activo,pr,"
                    "fecha_operacion,costo,en_operacion,contribuyo_metas,observacion,cargado_por) "
                    "VALUES (:e,:id,:s,:c,:d,:t,:pr,:f,:v,:eo,:cm,:ob,:u)"),
                    {"e": empresa_id, "id": str(idv).strip(), "s": serv,
                     "c": (str(_col(r, "contrato")).strip() if _col(r, "contrato") else None),
                     "d": (str(_col(r, "descripcion")).strip() if _col(r, "descripcion") else None),
                     "t": (str(_col(r, "tipo_activo")).strip() if _col(r, "tipo_activo") else None),
                     "pr": _ing._num(_col(r, "pr")), "f": fo, "v": _ing._num(_col(r, "costo")),
                     "eo": (eo is None or _si_no(eo) == "SI"),
                     "cm": _si_no(_col(r, "contribuyo_metas")),
                     "ob": (str(_col(r, "observacion")).strip()[:400] if _col(r, "observacion") else None),
                     "u": usuario_id})
            ok += 1
        except Exception as ex:
            err.append(f"fila {i}: {type(ex).__name__}")
    return ok, err


def plantilla_vidif_csv():
    return ("id_obra,servicio,contrato,descripcion,tipo_activo,pr,fecha_operacion,costo,en_operacion,"
            "contribuyo_metas,observacion\n"
            "VIDIF-01,acueducto,CTO-000-2019,Descripción de la obra,Tubería,40,2019-08-15,1000000000,SI,"
            "POR CONFIRMAR,Soporte: acta de recibo\n")


def compensacion_conjunto(conn, empresa_id, r_emp=None, modo=None):
    """BCR₀ del período de inicio compensada sobre el CONJUNTO de activos de cada servicio
    (art. 2.1.2.1.5.2.1.1): BCR heredada de la 688 + POIR de la 688 + obras por fuera del POIR
    (VIDIF_688, art. 2.1.2.1.3.5.6) + activos administrativos y operativos (VI_AO). Los VA₀
    negativos —típicamente el POIR cobrado y no ejecutado— se descuentan de los positivos del mismo
    servicio por menor PRR₀ y, a igual PRR₀, por mayor valor. Los terrenos NO absorben descuento
    (entran por valor × fa₀). Lo que queda alimenta CI = Σ VA₀c/PRR₀ + r·BCR₀ y CMI = CI/CCP.

    Con modo='arrastrar' (parámetro de la empresa) los negativos del POIR no se descuentan de la base:
    se reportan como sobre-recuperación arrastrada al POIR futuro.

    Una sola fuente de verdad para el Paso 6, la compensación de la base, la comparación y el
    «Costo de referencia». Por servicio devuelve los activos (origen, VA₀, PRR₀, descuento, VA₀c),
    los totales por origen y BCR₀, CAK, CI, CMI."""
    emp_row = conn.execute(text(
        "SELECT r, suscriptores_seg, fecha_inicio_688, fecha_inicio_1032 FROM empresa WHERE id=:e"),
        {"e": empresa_id}).mappings().first()
    if r_emp is None:
        r_emp = float(emp_row["r"]) if (emp_row and emp_row["r"] is not None) else 0.0
    modo = modo or modo_compensacion(conn, empresa_id)
    seg688 = segmento_688(emp_row["suscriptores_seg"]) if emp_row else None
    r688_auto = r688_de_segmento(seg688)
    i14, i25 = ipc_dic(conn, 2014), ipc_dic(conn, 2025)
    fa0_auto = (float(i25) / float(i14)) if (i14 and i25) else None
    fecha_auto = emp_row["fecha_inicio_688"] if emp_row else None
    fecha_1032 = emp_row["fecha_inicio_1032"] if emp_row else None
    ps = params(conn, empresa_id)
    servs = _servicios_empresa(conn, empresa_id)
    tramos_all = cmi_tramos_componente(conn, empresa_id)
    tr_by_tipo = {}
    for tipo in ("bcr", "poir"):
        tc = tramos_all.get(tipo, [])
        if tc:
            tr_by_tipo[tipo] = tc[-1]["idx"]
        else:
            mx = conn.execute(text("SELECT max(tramo) FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t"),
                              {"e": empresa_id, "t": tipo}).scalar()
            tr_by_tipo[tipo] = int(mx) if mx is not None else None
    vidif = vidif_calculo(conn, empresa_id)
    admin = [a for a in lista(conn, empresa_id) if a["componente"] == 3]
    out = {}
    for s in servs:
        p = ps.get(s)
        r688 = float(p["r688"]) if (p and p["r688"] is not None) else r688_auto
        fecha_inicio = (p["fecha_inicio_688"] if (p and p["fecha_inicio_688"]) else fecha_auto)
        t = _t_anios(fecha_inicio, fecha_1032) if fecha_inicio else None
        fa0 = _fa0(p) if (p and p["ipc_dic_2014"] and p["ipc_dic_2025"]) else fa0_auto
        ccp = float(p["ccp_2025"]) if (p and p["ccp_2025"] is not None) else ccp_desde_consumos(conn, empresa_id, s)
        items, cobrado = [], 0.0
        for tipo in ("bcr", "poir"):
            tr = tr_by_tipo.get(tipo)
            if tr is None:
                continue
            rows = conn.execute(text(
                "SELECT id_activo, nombre, cmi, vpr0, valor_via688, vp_cmi_q, prr, vida_util FROM cmi_proyecto "
                "WHERE empresa_id=:e AND tipo=:t AND tramo=:tr AND servicio=:s ORDER BY id_activo"),
                {"e": empresa_id, "t": tipo, "tr": tr, "s": s}).mappings().all()
            vpq_t = _vp_por_cmi(conn, empresa_id, s, r688, tipo, rows)
            for rr in rows:
                if rr["cmi"] is not None:
                    cobrado += float(rr["cmi"])
                via = float(rr["valor_via688"]) if rr["valor_via688"] is not None else None
                cmi_a = float(rr["cmi"]) if rr["cmi"] is not None else None
                es_terr = "TERRENO" in (str(rr["nombre"]) if rr["nombre"] else "").upper()
                if es_terr:
                    vp = 0.0                                   # terrenos: solo se remuneraban
                elif tipo == "poir" and rr["vp_cmi_q"] is not None:
                    vp = float(rr["vp_cmi_q"])                 # ingreso con el CMI_POIR PLANEADO
                else:
                    vp = (cmi_a * vpq_t) if cmi_a is not None else 0.0
                vpr0 = (via - vp) if via is not None else None
                if vpr0 is None or fa0 is None:
                    continue
                va0 = va0_de_vpr0(vpr0, r688, t, fa0, es_terr)
                if va0 is None:
                    continue
                prr = float(rr["prr"]) if rr["prr"] is not None else (
                    float(rr["vida_util"]) if rr["vida_util"] is not None else None)
                origen = "terreno" if es_terr else tipo
                items.append({"id": rr["id_activo"], "nombre": rr["nombre"], "origen": origen,
                              "via688": via, "vp": vp, "vpr0": vpr0, "va0": va0, "prr": prr, "ca": None})
        # Empresas sin soporte en cmi_proyecto (inventario en bcr_activo: Las Ceibas, ESSMAR, amb) no
        # usan este cálculo; no se les agregan VIDIF ni VI_AO para no alterar su resultado.
        con_soporte = bool(items)
        for o in ((vidif.get(s) or {}).get("obras", []) if con_soporte else []):
            if o["incluida"]:
                items.append({"id": o["id"], "nombre": o["nombre"], "origen": "vidif", "via688": None,
                              "vp": None, "vpr0": None, "va0": o["va0"], "prr": o["prr"], "ca": None})
        for a in (admin if con_soporte else []):
            if a["servicio"] == s and a["va0"] is not None:
                items.append({"id": a["codigo"] or a["id"], "nombre": a["nombre"], "origen": "admin",
                              "via688": None, "vp": None, "vpr0": None, "va0": float(a["va0"]),
                              "prr": (float(a["plazo_remanente"]) if a["plazo_remanente"] is not None else None),
                              "ca": (float(a["cuota_anual"]) if a["cuota_anual"] is not None else None)})
        pos = [x for x in items if x["va0"] >= 0 and x["origen"] != "terreno"]
        terr = [x for x in items if x["origen"] == "terreno"]
        negs = [x for x in items if x["va0"] < 0 and x["origen"] != "terreno"]
        arrastre = [x for x in negs if modo == "arrastrar" and x["origen"] == "poir"]
        a_comp = [x for x in negs if x not in arrastre]
        neg_total = sum(-x["va0"] for x in a_comp)
        sin_abs = compensar(pos, neg_total)
        for x in terr:                                    # terrenos: sin descuento, valor × fa₀
            x["orden"] = None; x["descuento"] = 0.0; x["va0d"] = max(x["va0"], 0.0); x["desaparece"] = False
        for x in negs:
            x["orden"] = None; x["descuento"] = 0.0; x["va0d"] = 0.0; x["desaparece"] = False
            x["arrastrado"] = x in arrastre

        def _cak(x):
            if x["ca"] is not None and x["descuento"] == 0:
                return x["ca"]
            return (x["va0d"] / x["prr"]) if (x["prr"] and x["prr"] > 0) else 0.0
        for x in items:
            x["cak"] = _cak(x) if x["va0"] >= 0 else 0.0
        en_base = pos + terr
        bcr0 = sum(x["va0d"] for x in en_base)
        cak = sum(x["cak"] for x in en_base)
        ci = cak + bcr0 * r_emp
        cmi = (ci / ccp) if ccp else None
        por_origen = {}
        for x in items:
            g = por_origen.setdefault(x["origen"], {"n": 0, "n_pos": 0, "n_neg": 0, "va0": 0.0, "pos": 0.0,
                                                    "neg": 0.0, "descuento": 0.0, "va0d": 0.0, "cak": 0.0})
            g["n"] += 1
            g["va0"] += x["va0"]
            if x["va0"] >= 0:
                g["n_pos"] += 1; g["pos"] += x["va0"]
            else:
                g["n_neg"] += 1; g["neg"] += -x["va0"]
            g["descuento"] += x["descuento"]
            g["va0d"] += x["va0d"]
            g["cak"] += x["cak"]
        out[s] = {"modo": modo, "activos": items, "por_origen": por_origen,
                  "bcr0": bcr0, "cak": cak, "ci": ci, "cmi": cmi, "ccp": ccp,
                  "descuento": neg_total, "sin_absorber": sin_abs,
                  "arrastrado": sum(-x["va0"] for x in arrastre),
                  "n_pos": len(pos) + len(terr), "n_neg": len(negs),
                  "n_desaparecen": sum(1 for x in pos if x["desaparece"]),
                  "cobrado_dic2014": cobrado, "cmi_cobrado_pool": (cobrado * fa0) if fa0 else None,
                  "r": r_emp, "fa0": fa0, "t": t, "r688": r688, "seg688": seg688,
                  # compatibilidad con la salida anterior de cmi_bcr0_pool
                  "por_tipo": {k: {"n": v["n"], "va0": v["va0"], "neg": v["neg"]}
                               for k, v in por_origen.items()}}
    out["_r"] = r_emp
    out["_seg688"] = seg688
    out["_modo"] = modo
    return out


def cmi_bcr0_pool(conn, empresa_id, r_emp=None):
    """CMI del período de inicio sobre la BCR₀ compensada del conjunto (ver compensacion_conjunto):
        CMI = ( r·BCR₀ + Σ VA₀c/PRR₀ ) / CCP        [$/m³, pesos de dic. del año i-1]
    Conserva las claves que consumen la comparación y el «Costo de referencia»."""
    return compensacion_conjunto(conn, empresa_id, r_emp)


def cmi_proyecto_detalle(conn, empresa_id, tipo):
    """Detalle por activo de lo cargado en el Paso 02 para un componente (para la tabla desplegable):
    filas {tramo, servicio, id_activo, nombre, cmi, vida_util, prr, anio_operacion, valor_via688,
    vp_cmi_q, vpr0}, más la metadata de valoración (origen, subsistema, actividad, tipo_activo,
    fecha_operacion, valor_total, to_anios, vur_anios, observacion) cuando esas columnas existen.
    El VPR₀ se deriva (VIA − VP(CMI×Q)) si no viene explícito. Orden: tramo, servicio, id_activo."""
    base = ["tramo", "servicio", "id_activo", "nombre", "cmi", "vida_util", "prr",
            "anio_operacion", "valor_via688", "vp_cmi_q", "vpr0"]
    meta = ["origen", "subsistema", "actividad", "tipo_activo", "fecha_operacion",
            "valor_total", "to_anios", "vur_anios", "observacion"]
    have = {row[0] for row in conn.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='cmi_proyecto'")).all()}
    sel = base + [c for c in meta if c in have]
    rows = conn.execute(text(
        "SELECT " + ", ".join(sel) + " FROM cmi_proyecto WHERE empresa_id=:e AND tipo=:t "
        "ORDER BY tramo, servicio, id_activo"),
        {"e": empresa_id, "t": (tipo or "").strip().lower()}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        # El VPR₀ cargado ya viene capitalizado (06_5: VPR_DIF0 = (VIA−VP)×(1+r)^10); se muestra tal
        # cual. La diferencia cruda VIA − VP se expone aparte para trazabilidad.
        d["dif"] = (float(d["valor_via688"]) - float(d["vp_cmi_q"])) \
            if (d.get("valor_via688") is not None and d.get("vp_cmi_q") is not None) else None
        out.append(d)
    return out


# ================== POIR PLANEADO (inicial y actualizado art. 52) — informativo ==================
def poir_plan_cargar(conn, empresa_id, tramo, contenido, usuario_id=None):
    """Carga el POIR PLANEADO de UN TRAMO (tramo 1 = inicial; 2..N = actualizaciones). Reemplaza lo
    cargado para ese tramo. Obligatorias: id_activo, servicio; el resto es informativo
    (codigo_poir, subsistema, actividad, nombre, anio, vida_util, valor_poir, vp, cmi)."""
    import ingesta as _ing
    try:
        tramo = int(tramo)
    except (TypeError, ValueError):
        return 0, ["tramo inválido"]
    rows = _ing._rows(contenido)
    if not rows:
        return 0, ["el archivo está vacío o sin encabezado"]
    cols = set(h for h in rows[0].keys() if h)
    A_ID = ("id_activo", "id", "idactivo", "activo")
    A_SERV = ("servicio", "serv")
    A_COD = ("codigo_poir", "codigo", "cod_poir", "código_poir")
    A_SUB = ("subsistema",)
    A_ACT = ("actividad",)
    A_NOM = ("nombre", "identificacion_del_activo", "identificacion", "descripcion", "proyecto")
    A_ANIO = ("anio_planeado", "anio_ejec_real", "ano_planeado", "año_planeado", "anio", "año")
    A_VU = ("vida_util_anios", "vida_util", "vu", "vida_util_años")
    A_VAL = ("valor_poir_planeado", "valor_poir", "valor", "valor_poir_activo")
    A_VP = ("vp_planeado", "vp", "vp_poir")
    A_CMI = ("cmi_dic2014", "cmi", "vp_ci", "cmi_poir")
    faltan = [c for c, al in (("id_activo", A_ID), ("servicio", A_SERV)) if not (cols & set(al))]
    if faltan:
        return 0, ["faltan columnas obligatorias: " + ", ".join(faltan)]

    def _col(r, *names):
        for n in names:
            if n in r and (r.get(n) or "").strip() != "":
                return r.get(n)
        return None

    conn.execute(text("DELETE FROM poir_plan WHERE empresa_id=:e AND tramo=:tr"),
                 {"e": empresa_id, "tr": tramo})
    ok, err = 0, []
    for i, r in enumerate(rows, 2):
        idv = _col(r, *A_ID)
        serv = _ing._norm_serv(_col(r, *A_SERV))
        if not serv:
            err.append(f"fila {i}: servicio inválido '{_col(r, *A_SERV)}'"); continue
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO poir_plan(empresa_id,tramo,servicio,id_activo,codigo_poir,subsistema,"
                    "actividad,nombre,anio_planeado,vida_util,valor_poir,vp_poir,cmi,cargado_por) "
                    "VALUES (:e,:tr,:s,:id,:cod,:sub,:act,:nom,:anio,:vu,:val,:vp,:cmi,:u)"),
                    {"e": empresa_id, "tr": tramo, "s": serv,
                     "id": (str(idv).strip() if idv else None),
                     "cod": (str(_col(r, *A_COD)).strip() if _col(r, *A_COD) else None),
                     "sub": (str(_col(r, *A_SUB)).strip() if _col(r, *A_SUB) else None),
                     "act": (str(_col(r, *A_ACT)).strip() if _col(r, *A_ACT) else None),
                     "nom": (str(_col(r, *A_NOM)).strip() if _col(r, *A_NOM) else None),
                     "anio": _ing._int(_col(r, *A_ANIO)), "vu": _ing._num(_col(r, *A_VU)),
                     "val": _ing._num(_col(r, *A_VAL)), "vp": _ing._num(_col(r, *A_VP)),
                     "cmi": _ing._num(_col(r, *A_CMI)), "u": usuario_id})
            ok += 1
        except Exception as ex:
            err.append(f"fila {i}: {type(ex).__name__}")
    return ok, err


def poir_ejec_anual_cargar(conn, empresa_id, contenido, usuario_id=None):
    """Carga el valor EJECUTADO del POIR por AÑO TARIFARIO (Paso 4, evaluación de cumplimiento).
    Reemplaza lo cargado para la empresa. Columnas: servicio, anio_tarifario, valor_ejecutado
    (a precios dic-2014). Usa el id de la empresa en contexto (no depende de un seed por id fijo)."""
    import ingesta as _ing
    rows = _ing._rows(contenido)
    if not rows:
        return 0, ["el archivo está vacío o sin encabezado"]
    cols = set(h for h in rows[0].keys() if h)
    A_SERV = ("servicio", "serv")
    A_ANIO = ("anio_tarifario", "anio", "año", "ano", "año_tarifario", "anio_tar")
    A_VAL = ("valor_ejecutado", "valor", "ejecutado", "valor_ejec", "poir_ejecutado")
    faltan = [c for c, al in (("servicio", A_SERV), ("anio_tarifario", A_ANIO),
                              ("valor_ejecutado", A_VAL)) if not (cols & set(al))]
    if faltan:
        return 0, ["faltan columnas obligatorias: " + ", ".join(faltan)]

    def _col(r, *names):
        for n in names:
            if n in r and (r.get(n) or "").strip() != "":
                return r.get(n)
        return None

    conn.execute(text("DELETE FROM poir_ejec_anual WHERE empresa_id=:e"), {"e": empresa_id})
    ok, err = 0, []
    for i, r in enumerate(rows, 2):
        serv = _ing._norm_serv(_col(r, *A_SERV))
        anio = _ing._int(_col(r, *A_ANIO))
        val = _ing._num(_col(r, *A_VAL))
        if not serv:
            err.append(f"fila {i}: servicio inválido '{_col(r, *A_SERV)}'"); continue
        if anio is None:
            err.append(f"fila {i}: año tarifario inválido"); continue
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO poir_ejec_anual(empresa_id,servicio,anio_tarifario,valor_ejecutado,cargado_por) "
                    "VALUES (:e,:s,:a,:v,:u) ON CONFLICT (empresa_id,servicio,anio_tarifario) "
                    "DO UPDATE SET valor_ejecutado=EXCLUDED.valor_ejecutado, cargado_por=EXCLUDED.cargado_por"),
                    {"e": empresa_id, "s": serv, "a": anio, "v": val, "u": usuario_id})
            ok += 1
        except Exception as ex:
            err.append(f"fila {i}: {type(ex).__name__}")
    return ok, err


def _parse_fecha(x):
    """Parsea una fecha de celda/CSV a date (YYYY-MM-DD, DD/MM/YYYY, o datetime)."""
    if x is None or x == "":
        return None
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    s = str(x).strip()
    if " " in s:
        s = s.split(" ")[0]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def poir_registro_computar(conn, empresa_id):
    """Calcula el POIR ejecutado desde el REGISTRO (poir_ejec_registro) y puebla lo que la base y el
    cumplimiento ya consumen: cmi_proyecto (tipo='poir') con VIA688/VP(CMI×Q)/VPR₀/CMI por activo, y
    poir_ejec_anual con la serie ejecutada por año. Reproduce la hoja 06_3 del modelo:
      · VIA688ⱼ = VPN del ejecutado = Σ valorₖ/(1+r688)^k (k = índice tarifario del año);
      · VP(CMI×Q)ⱼ = VP del CMI planeado (Paso 3) × demanda (Paso 1);
      · VPR₀ⱼ = VIA688ⱼ − VP (dic-2014, SIN capitalizar).
    Si un activo se ejecuta en varios años no hay problema: cada año se descuenta por separado. El CMI
    por activo reparte el CMI_POIR del período de inicio (Paso 1) en proporción al VIA688. Devuelve un
    resumen por servicio."""
    emp_row = conn.execute(text(
        "SELECT suscriptores_seg, fecha_inicio_688 FROM empresa WHERE id=:e"),
        {"e": empresa_id}).mappings().first()
    seg688 = segmento_688(emp_row["suscriptores_seg"]) if emp_row else None
    r688_auto = r688_de_segmento(seg688)
    fecha_auto = emp_row["fecha_inicio_688"] if emp_row else None
    ps = params(conn, empresa_id)
    servs = _servicios_empresa(conn, empresa_id)
    tramos = cmi_tramos_componente(conn, empresa_id).get("poir", [])
    ult = tramos[-1] if tramos else None
    ult_idx = int(ult["idx"]) if ult else 1
    # registro agregado por (servicio, id_activo): valor por año, fecha de operación, vida útil
    reg = {}
    for r in conn.execute(text(
            "SELECT id_activo, servicio, anio_tarifario, valor_ejecutado, fecha_operacion, vida_util "
            "FROM poir_ejec_registro WHERE empresa_id=:e"), {"e": empresa_id}).mappings().all():
        s = (r["servicio"] or "").strip().lower()
        key = (s, str(r["id_activo"]).strip())
        d = reg.setdefault(key, {"anios": {}, "anios_cal": {}, "fecha": None, "vu": None})
        if r["anio_tarifario"] is not None and r["valor_ejecutado"] is not None:
            ai = int(r["anio_tarifario"])
            ix = ai - 2015 if ai >= 2016 else ai   # año calendario → índice tarifario (1 = 2016); un índice ya pequeño se deja igual
            vv = float(r["valor_ejecutado"])
            d["anios"][ix] = d["anios"].get(ix, 0.0) + vv
            d["anios_cal"][ai] = d["anios_cal"].get(ai, 0.0) + vv
        if r["fecha_operacion"] and not d["fecha"]:
            d["fecha"] = r["fecha_operacion"]
        if r["vida_util"] is not None and d["vu"] is None:
            d["vu"] = float(r["vida_util"])
    # CMI planeado por activo y TRAMO del POIR (tramo 1 = inicial … último = período de inicio).
    # El VP(CMI×Q) reproduce la hoja 06_3 del modelo: cada mes aplica el CMI del tramo VIGENTE
    # (0 si el activo no está en ese tramo del POIR), igual que el modelo conmuta del POIR inicial al
    # ajustado. El tramo vigente mes a mes se lee del cambio del CMI_POIR en la serie (Paso 1): su
    # primer valor (en orden temporal) es el tramo inicial y cada cambio marca el tramo siguiente.
    cmi_tr = {}       # (servicio, id, tramo) -> Σ cmi del activo en ese tramo
    for r in conn.execute(text(
            "SELECT servicio, id_activo, tramo, sum(cmi) c FROM poir_plan WHERE empresa_id=:e "
            "GROUP BY servicio, id_activo, tramo"), {"e": empresa_id}).mappings().all():
        if r["c"] is not None:
            cmi_tr[((r["servicio"] or "").strip().lower(), str(r["id_activo"]).strip(), int(r["tramo"]))] = float(r["c"])
    tramos_all = sorted({t for (_, _, t) in cmi_tr})     # tramos del POIR, ascendente
    tr_ini = tramos_all[0] if tramos_all else 1
    cmi_plan = {(s2, i): cmi_tr[(s2, i, t)] for (s2, i, t) in cmi_tr if t == tr_ini}   # tramo inicial → universo
    filas, anual, resumen = [], {}, {}
    vu_plan = {}
    for r in conn.execute(text(
            "SELECT servicio, id_activo, max(vida_util) vu FROM poir_plan WHERE empresa_id=:e "
            "GROUP BY servicio, id_activo"), {"e": empresa_id}).mappings().all():
        if r["vu"] is not None:
            vu_plan[((r["servicio"] or "").strip().lower(), str(r["id_activo"]).strip())] = float(r["vu"])
    for s in servs:
        p = ps.get(s)
        r688 = float(p["r688"]) if (p and p["r688"] is not None) else r688_auto
        fecha_ini_s = (p["fecha_inicio_688"] if (p and p["fecha_inicio_688"]) else fecha_auto)
        # Serie mensual agregada por (año, mes): Q total y CMI_POIR (del tramo vigente ese mes).
        meses = {}
        for x in serie_list(conn, empresa_id, s):
            if x["q_m3"] is None:
                continue
            km = (int(x["anio_tarifario"]), int(x["mes"] or 0))
            d0 = meses.setdefault(km, {"q": 0.0, "cp": None})
            d0["q"] += float(x["q_m3"])
            if x["cmi_poir"] is not None:
                d0["cp"] = round(float(x["cmi_poir"]), 6)
        # VPD por tramo: cada mes se asigna al tramo vigente (según el cambio del CMI_POIR), descontado
        # al año (ancla año 1, igual que el VIA688). Σ vpd_seg = VPD total.
        vpd_seg, seen = {}, []
        for km in sorted(meses):
            anio = km[0]
            cp = meses[km]["cp"]
            if cp is not None and cp not in seen:
                seen.append(cp)
            seg = (seen.index(cp) + 1) if (cp is not None and cp in seen) else max(1, len(seen))
            tr = tramos_all[min(seg - 1, len(tramos_all) - 1)] if tramos_all else tr_ini
            if r688 is not None:
                vpd_seg[tr] = vpd_seg.get(tr, 0.0) + meses[km]["q"] / ((1 + r688) ** anio)
        total01 = (ult["totales"].get(s) if ult else None)   # CMI_POIR del período de inicio (Paso 1)
        # Universo = activos PLANEADOS tramo inicial (generen o no VIA688) ∪ activos EJECUTADOS (registro).
        # Los planeados no ejecutados tienen VIA688=0 pero VP>0 → VPR₀<0 (sobre-recuperación a compensar).
        # Los ejecutados no planeados en el tramo inicial toman su VP del CMI del tramo posterior (ajustado).
        ids_s = ({idv for (ss, idv) in cmi_plan if ss == s} |
                 {idv for (ss, idv) in reg if ss == s})
        act = []
        for idv in ids_s:
            d = reg.get((s, idv))
            # VIA688ⱼ = Σ valorₖ/(1+r688)^k con k = ÍNDICE tarifario del año de ejecución (ancla dic-2014,
            # misma convención que el VP del ingreso: el año 1 se descuenta ^1). Igual que la hoja «POIR».
            # Con fecha de entrada en operación (num. iii del art. 2.1.2.1.3.5.5): VIA688ⱼ = VP al
            # inicio de la 688 (1-jul-2016) del valor ejecutado, descontado desde su entrada en
            # operación (años = días/365). Lo que no entró en operación al 30-jun-2026 vale cero.
            fop = (d["fecha"] if d else None)
            if d and fop and fecha_ini_s and r688 is not None:
                ejec_j = sum(d["anios"].values())
                via = (ejec_j / ((1 + r688) ** max(anios_entre(fecha_ini_s, fop), 0.0))
                       if fop <= CORTE_688 else 0.0)
            else:
                via = (sum(d["anios"].get(k, 0.0) / ((1 + r688) ** k) for k in range(1, 16))
                       if (d and r688 is not None) else 0.0)
            # VP(CMI×Q)ⱼ = Σ_tramo CMIⱼ,tramo · VPD_tramo (cada tramo aporta solo sus meses vigentes).
            vp = (sum(cmi_tr.get((s, idv, tr), 0.0) * vp_seg for tr, vp_seg in vpd_seg.items())
                  if r688 is not None else None)
            vpr0 = (via - (vp or 0.0)) if r688 is not None else None   # dic-2014, SIN capitalizar
            # N = índice tarifario del activo (año de ejecución más temprano) → PRR = MÁX(VU−(11−N), 1).
            n_idx = (min(d["anios"].keys()) if (d and d["anios"]) else None)
            vu_j = (d["vu"] if (d and d["vu"] is not None) else vu_plan.get((s, idv)))
            ejecutado_j = sum(d["anios"].values()) if d else 0.0
            if ejecutado_j > 0 and fop and fop <= CORTE_688:
                prr_j = prr_por_operacion(vu_j, fop)          # PR − TO al 30-jun-2026 (par. 2, .5.12)
            elif ejecutado_j > 0 and vu_j is not None and n_idx is not None and not fop:
                prr_j = max(math.ceil(vu_j - (11 - n_idx)), 1)
            else:
                prr_j = vu_j                                   # sin ejecución: vida útil (referencia)
            act.append({"id": idv, "via": via, "vp": vp, "vpr0": vpr0, "prr": prr_j,
                        "ejecutado": ejecutado_j,
                        "anio_op": (d["fecha"].year if (d and d["fecha"]) else None),
                        "vu": vu_j})
            if d:
                for k, v in d["anios_cal"].items():
                    anual[(s, k)] = anual.get((s, k), 0.0) + v
        sum_via = sum(a["via"] for a in act if a["via"]) or 0.0
        for a in act:
            a["cmi"] = (total01 * a["via"] / sum_via) if (total01 and sum_via and a["via"]) else None
            a["s"] = s
            filas.append(a)
        resumen[s] = {"n": len(act), "sum_via": sum_via,
                      "sum_vpr0": sum(a["vpr0"] or 0.0 for a in act), "cmi_total": total01}
    # poblar cmi_proyecto (un solo set del POIR ejecutado, en el último tramo)
    conn.execute(text("DELETE FROM cmi_proyecto WHERE empresa_id=:e AND tipo='poir'"), {"e": empresa_id})
    for f in filas:
        conn.execute(text(
            "INSERT INTO cmi_proyecto(empresa_id,tipo,servicio,tramo,id_activo,cmi,vida_util,prr,"
            "anio_operacion,valor_via688,vp_cmi_q,vpr0,cargado_por) "
            "VALUES (:e,'poir',:s,:tr,:id,:cmi,:vu,:prr,:op,:via,:vp,:vpr,NULL) "
            "ON CONFLICT (empresa_id,tipo,servicio,tramo,id_activo) DO UPDATE SET "
            " cmi=excluded.cmi, vida_util=excluded.vida_util, prr=excluded.prr, anio_operacion=excluded.anio_operacion, "
            " valor_via688=excluded.valor_via688, vp_cmi_q=excluded.vp_cmi_q, vpr0=excluded.vpr0"),
            {"e": empresa_id, "s": f["s"], "tr": ult_idx, "id": f["id"], "cmi": f["cmi"], "vu": f["vu"],
             "prr": f.get("prr"), "op": f["anio_op"], "via": f["via"], "vp": f["vp"], "vpr": f["vpr0"]})
    # poblar poir_ejec_anual (serie ejecutada por año → cumplimiento)
    conn.execute(text("DELETE FROM poir_ejec_anual WHERE empresa_id=:e"), {"e": empresa_id})
    for (s, k), v in anual.items():
        conn.execute(text(
            "INSERT INTO poir_ejec_anual(empresa_id,servicio,anio_tarifario,valor_ejecutado) "
            "VALUES (:e,:s,:k,:v) ON CONFLICT (empresa_id,servicio,anio_tarifario) "
            "DO UPDATE SET valor_ejecutado=excluded.valor_ejecutado"),
            {"e": empresa_id, "s": s, "k": k, "v": v})
    return resumen


def poir_ejecucion_acreditada(conn, empresa_id):
    """Ejecución acreditada del POIR de la 688 por proyecto y servicio (Paso 4): valor planeado (POIR
    vigente = último tramo de poir_plan), valor ejecutado y fecha de entrada en operación (registro),
    % ejecutado, VIA688 (VP al 1-jul-2016 desde la entrada en operación, num. iii del art.
    2.1.2.1.3.5.5) y PRR₀ (PR − TO al 30-jun-2026, par. 2 del art. 2.1.2.1.3.5.12). El % del servicio
    se contrasta con el 80 % del parágrafo 1 del art. 2.1.2.1.3.5.14 (condición para cobrar el
    CMI_POIR desde el primer año tarifario)."""
    ut = conn.execute(text("SELECT max(tramo) FROM poir_plan WHERE empresa_id=:e"), {"e": empresa_id}).scalar()
    plan = {}
    if ut is not None:
        for r in conn.execute(text(
                "SELECT servicio, id_activo, max(nombre) nombre, sum(valor_poir) v, max(vida_util) vu "
                "FROM poir_plan WHERE empresa_id=:e AND tramo=:t GROUP BY servicio, id_activo"),
                {"e": empresa_id, "t": ut}).mappings().all():
            plan[(r["servicio"], str(r["id_activo"]).strip())] = r
    reg = {}
    for r in conn.execute(text(
            "SELECT servicio, id_activo, sum(valor_ejecutado) v, min(fecha_operacion) f "
            "FROM poir_ejec_registro WHERE empresa_id=:e GROUP BY servicio, id_activo"),
            {"e": empresa_id}).mappings().all():
        reg[(r["servicio"], str(r["id_activo"]).strip())] = r
    cp = {}
    for r in conn.execute(text(
            "SELECT servicio, id_activo, valor_via688, vp_cmi_q, vpr0, prr FROM cmi_proyecto "
            "WHERE empresa_id=:e AND tipo='poir'"), {"e": empresa_id}).mappings().all():
        cp[(r["servicio"], str(r["id_activo"]).strip())] = r
    out = {}
    for key in sorted(set(plan) | set(reg)):
        s, idv = key
        pl, rg, c = plan.get(key), reg.get(key), cp.get(key)
        vp = float(pl["v"]) if (pl and pl["v"] is not None) else 0.0
        ve = float(rg["v"]) if (rg and rg["v"] is not None) else 0.0
        d = out.setdefault(s, {"filas": [], "plan": 0.0, "ejec": 0.0})
        d["plan"] += vp
        d["ejec"] += ve
        d["filas"].append({"id": idv, "nombre": (pl["nombre"] if pl else None), "plan": vp, "ejec": ve,
                           "pct": (ve / vp) if vp else None, "fecha": (rg["f"] if rg else None),
                           "via688": (c["valor_via688"] if c else None), "vpr0": (c["vpr0"] if c else None),
                           "vp": (c["vp_cmi_q"] if c else None), "prr": (c["prr"] if c else None)})
    for s, d in out.items():
        d["pct"] = (d["ejec"] / d["plan"]) if d["plan"] else None
        d["cumple_80"] = (d["pct"] is not None and d["pct"] >= 0.80)
    return out


def poir_registro_cargar(conn, empresa_id, contenido, usuario_id=None):
    """Carga el REGISTRO de ejecución del POIR (un solo archivo) y recalcula todo. Columnas:
    id_activo, servicio, anio_tarifario, valor_ejecutado, fecha_operacion, vida_util. Reemplaza el
    registro de la empresa y repuebla cmi_proyecto (base) y poir_ejec_anual (cumplimiento)."""
    import ingesta as _ing
    rows = _ing._rows(contenido)
    if not rows:
        return 0, ["el archivo está vacío o sin encabezado"]
    cols = set(h for h in rows[0].keys() if h)
    A_ID = ("id_activo", "id", "idactivo", "activo", "id_proyecto", "codigo")
    A_SERV = ("servicio", "serv")
    A_ANIO = ("anio_tarifario", "anio", "año", "ano", "año_tarifario", "at")
    A_VAL = ("valor_ejecutado", "valor", "ejecutado", "capex")
    A_FOP = ("fecha_operacion", "fecha_entrada_operacion", "fecha_operación", "fecha_entrada", "fecha_entrada_operación")
    A_VU = ("vida_util", "vida_util_anios", "vu", "vida_util_años")
    faltan = [c for c, al in (("id_activo", A_ID), ("servicio", A_SERV), ("anio_tarifario", A_ANIO),
                              ("valor_ejecutado", A_VAL)) if not (cols & set(al))]
    if faltan:
        return 0, ["faltan columnas obligatorias: " + ", ".join(faltan)]

    def _col(r, *names):
        for n in names:
            if n in r and (r.get(n) or "").strip() != "":
                return r.get(n)
        return None

    conn.execute(text("DELETE FROM poir_ejec_registro WHERE empresa_id=:e"), {"e": empresa_id})
    ok, err = 0, []
    for i, r in enumerate(rows, 2):
        idv = _col(r, *A_ID)
        serv = _ing._norm_serv(_col(r, *A_SERV))
        anio = _ing._int(_col(r, *A_ANIO))
        val = _ing._num(_col(r, *A_VAL))
        if not idv:
            err.append(f"fila {i}: falta id_activo"); continue
        if not serv:
            err.append(f"fila {i}: servicio inválido '{_col(r, *A_SERV)}'"); continue
        if anio is None:
            err.append(f"fila {i}: año tarifario inválido"); continue
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO poir_ejec_registro(empresa_id,id_activo,servicio,anio_tarifario,"
                    "valor_ejecutado,fecha_operacion,vida_util,cargado_por) "
                    "VALUES (:e,:id,:s,:a,:v,:f,:vu,:u)"),
                    {"e": empresa_id, "id": str(idv).strip(), "s": serv, "a": anio, "v": val,
                     "f": _parse_fecha(_col(r, *A_FOP)), "vu": _ing._num(_col(r, *A_VU)), "u": usuario_id})
            ok += 1
        except Exception as ex:
            err.append(f"fila {i}: {type(ex).__name__}")
    try:
        poir_registro_computar(conn, empresa_id)
    except Exception as ex:
        err.append(f"cálculo: {type(ex).__name__}")
    return ok, err


def poir_plan_resumen(conn, empresa_id):
    """POIR planeado por TRAMO del CMI_POIR (Paso 1). Por cada tramo: el total esperado por servicio
    (Paso 1), lo cargado (nº, Σcmi por servicio, validación Σ=total), las filas y la serie por año
    (Σ valor) para la gráfica. El nº de tramos lo fija el Paso 1; se añaden tramos extra si el usuario
    cargó más de los que hay en la serie."""
    tramos = cmi_tramos_componente(conn, empresa_id).get("poir", [])
    porf = {}
    for r in conn.execute(text(
            "SELECT tramo, servicio, id_activo, codigo_poir, subsistema, actividad, nombre, "
            "anio_planeado, vida_util, valor_poir, vp_poir, cmi FROM poir_plan WHERE empresa_id=:e "
            "ORDER BY tramo, servicio, id_activo"), {"e": empresa_id}).mappings().all():
        porf.setdefault(int(r["tramo"]), []).append(dict(r))

    servs_emp = _servicios_empresa(conn, empresa_id)

    def _anios(filas):
        # Σ valor por (año, servicio) → lista [(año, {acueducto:v, alcantarillado:v}), …] para la gráfica por servicio.
        ac = {}
        for f in filas:
            y = f["anio_planeado"]
            if y is not None:
                d = ac.setdefault(int(y), {})
                d[f["servicio"]] = d.get(f["servicio"], 0.0) + (f["valor_poir"] or 0.0)
        return sorted(ac.items())

    def _fila(idx, desde, hasta, totales, filas):
        servicios = []
        # servicios con total del Paso 1, más cualquier servicio cargado que no esté
        claves = list((totales or {}).keys()) or servs_emp
        for s in claves:
            total = (totales or {}).get(s)
            fs = [f for f in filas if f["servicio"] == s]
            suma = sum((f["cmi"] or 0.0) for f in fs) if fs else None
            valor = sum((f["valor_poir"] or 0.0) for f in fs) if fs else None
            vp = sum((f["vp_poir"] or 0.0) for f in fs) if fs else None
            tol = max(0.01, 0.0005 * abs(total)) if total else 0.01
            ok = (suma is not None and total is not None and abs(suma - total) <= tol)
            servicios.append({"servicio": s, "total": total, "n": len(fs), "suma": suma,
                              "valor": valor, "vp": vp, "ok": ok, "cargado": len(fs) > 0,
                              "dif": (suma - total) if (suma is not None and total is not None) else None})
        etq = "inicial" if idx == 1 else ("actualización %d" % (idx - 1))
        an = _anios(filas)
        mx = max((v for _, d in an for v in d.values()), default=0.0)
        return {"idx": idx, "desde": desde, "hasta": hasta, "etiqueta": etq,
                "servicios": servicios, "filas": filas, "n": len(filas),
                "anios": an, "anios_max": mx}

    out = []
    vistos = set()
    for tr in tramos:
        vistos.add(tr["idx"])
        out.append(_fila(tr["idx"], tr["desde"], tr["hasta"], tr["totales"], porf.get(tr["idx"], [])))
    # tramos cargados que exceden los del Paso 1 (el usuario cargó más versiones)
    for idx in sorted(porf):
        if idx not in vistos:
            out.append(_fila(idx, "—", "—", {}, porf[idx]))
    return out


def poir_desviacion(conn, empresa_id):
    """Desviación del POIR EJECUTADO frente al PLANEADO, por tramo y servicio (Paso 4):
    ejecutado (Σ CMI de cmi_proyecto tipo='poir') vs planeado (Σ CMI de poir_plan),
    desviación = ejecutado − planeado. Los tramos los fija el Paso 1."""
    ej, pl = {}, {}
    for t, s, su in conn.execute(text(
            "SELECT tramo, servicio, coalesce(sum(cmi),0) FROM cmi_proyecto "
            "WHERE empresa_id=:e AND tipo='poir' GROUP BY tramo, servicio"), {"e": empresa_id}).all():
        ej[(int(t), s)] = float(su)
    for t, s, su in conn.execute(text(
            "SELECT tramo, servicio, coalesce(sum(cmi),0) FROM poir_plan "
            "WHERE empresa_id=:e GROUP BY tramo, servicio"), {"e": empresa_id}).all():
        pl[(int(t), s)] = float(su)
    tramos = cmi_tramos_componente(conn, empresa_id).get("poir", [])
    out = []
    for tr in tramos:
        servs = []
        for s in tr["totales"]:
            e, p = ej.get((tr["idx"], s)), pl.get((tr["idx"], s))
            servs.append({"servicio": s, "ejec": e, "plan": p,
                          "desv": (e - p) if (e is not None and p is not None) else None,
                          "hay": (e is not None)})   # el ejecutado es uno solo: solo donde hay ejecución
        if any(sv["hay"] for sv in servs):
            out.append({"idx": tr["idx"], "desde": tr["desde"], "hasta": tr["hasta"], "etiqueta": tr.get("etiqueta", ""),
                        "servicios": servs})
    return out


def poir_cumplimiento(conn, empresa_id):
    """Evaluación del CUMPLIMIENTO del POIR ejecutado frente al planeado, por servicio (Paso 4).

    Planeado por año = Σ valor_poir del POIR planeado (poir_plan, último tramo = actualizado,
    art. 52 Res. 688) agrupado por año tarifario. Ejecutado por año = valor ejecutado del
    registro de ejecución (poir_ejec_anual). El VNA (valor neto actual, precios dic-2014) de
    cada serie = NPV(r688, serie años 1..10) = Σ v_año/(1+r688)^año. % de ejecución =
    VNA_ejec/VNA_plan; rezago = planeado − ejecutado, en VNA y nominal (hoja 06_Seguimiento del
    modelo). Devuelve por servicio la serie por año, los VNA, el % y el rezago, más el consolidado."""
    emp_row = conn.execute(text(
        "SELECT suscriptores_seg FROM empresa WHERE id=:e"), {"e": empresa_id}).mappings().first()
    seg688 = segmento_688(emp_row["suscriptores_seg"]) if emp_row else None
    r688_auto = r688_de_segmento(seg688)
    ps = params(conn, empresa_id)
    servs = _servicios_empresa(conn, empresa_id)
    utramo = conn.execute(text("SELECT max(tramo) FROM poir_plan WHERE empresa_id=:e"),
                          {"e": empresa_id}).scalar()
    plan = {}
    if utramo is not None:
        for s, y, v in conn.execute(text(
                "SELECT servicio, anio_planeado, coalesce(sum(valor_poir),0) FROM poir_plan "
                "WHERE empresa_id=:e AND tramo=:t AND anio_planeado IS NOT NULL "
                "GROUP BY servicio, anio_planeado"), {"e": empresa_id, "t": utramo}).all():
            plan[(s, int(y))] = float(v)
    ejec = {}
    for s, y, v in conn.execute(text(
            "SELECT servicio, anio_tarifario, valor_ejecutado FROM poir_ejec_anual WHERE empresa_id=:e"),
            {"e": empresa_id}).all():
        if v is not None:
            ejec[(s, int(y))] = float(v)
    anios = sorted({y for (_, y) in plan} | {y for (_, y) in ejec})

    def _serie(getter_plan, getter_ejec, r688):
        serie, vna_p, vna_e, tot_p, tot_e, mx = [], 0.0, 0.0, 0.0, 0.0, 0.0
        for y in anios:
            vp, ve = getter_plan(y), getter_ejec(y)
            serie.append({"anio": y, "plan": vp, "ejec": ve})
            if vp is not None:
                tot_p += vp; mx = max(mx, vp)
                if r688 is not None:
                    vna_p += vp / ((1 + r688) ** y)
            if ve is not None:
                tot_e += ve; mx = max(mx, ve)
                if r688 is not None:
                    vna_e += ve / ((1 + r688) ** y)
        pct = (vna_e / vna_p) if vna_p else None
        return {"serie": serie, "vna_plan": vna_p, "vna_ejec": vna_e, "pct": pct,
                "rezago_vna": vna_p - vna_e, "tot_plan": tot_p, "tot_ejec": tot_e,
                "rezago_nom": tot_p - tot_e, "anios_max": mx,
                "hay": bool(serie) and (tot_p > 0 or tot_e > 0)}

    out = {"servicios": [], "anios": anios}
    cons_plan, cons_ejec, cons_r688 = {}, {}, None
    for s in servs:
        p = ps.get(s)
        r688 = float(p["r688"]) if (p and p["r688"] is not None) else r688_auto
        if r688 is not None:
            cons_r688 = r688
        for y in anios:
            if plan.get((s, y)) is not None:
                cons_plan[y] = cons_plan.get(y, 0.0) + plan[(s, y)]
            if ejec.get((s, y)) is not None:
                cons_ejec[y] = cons_ejec.get(y, 0.0) + ejec[(s, y)]
        d = _serie(lambda y, s=s: plan.get((s, y)), lambda y, s=s: ejec.get((s, y)), r688)
        d["servicio"] = s
        d["r688"] = r688
        out["servicios"].append(d)
    if cons_r688 is not None and (cons_plan or cons_ejec):
        out["consolidado"] = _serie(lambda y: cons_plan.get(y), lambda y: cons_ejec.get(y), cons_r688)
        out["consolidado"]["r688"] = cons_r688
    else:
        out["consolidado"] = None
    return out


def eliminar(conn, empresa_id, aid):
    conn.execute(text("DELETE FROM bcr_activo WHERE empresa_id=:e AND id=:i"),
                 {"e": empresa_id, "i": aid})


def resumen(conn, empresa_id):
    """BCR₀ por servicio y componente (suma de valor pendiente por recuperar) y cuota anual."""
    rows = conn.execute(text(
        "SELECT servicio, componente, count(*) AS n, "
        "       coalesce(sum(valor_pendiente),0) AS bcr, coalesce(sum(cuota_anual),0) AS cuota "
        "FROM bcr_activo WHERE empresa_id=:e GROUP BY servicio, componente"),
        {"e": empresa_id}).mappings().all()
    por_serv = {}
    for r in rows:
        s = por_serv.setdefault(r["servicio"], {"bcr": 0.0, "cuota": 0.0, "n": 0, "comp": {}})
        s["bcr"] += float(r["bcr"] or 0); s["cuota"] += float(r["cuota"] or 0); s["n"] += r["n"]
        s["comp"][r["componente"]] = {"bcr": float(r["bcr"] or 0), "cuota": float(r["cuota"] or 0), "n": r["n"]}
    return por_serv


# ---------------- Plan / ejecución / cumplimiento por año tarifario ----------------
def plan_por_anio(conn, empresa_id, servicio=None, marco=None):
    sql = ("SELECT EXTRACT(YEAR FROM fecha_planeada_operacion)::int AS anio, "
           "       coalesce(sum(valor_planeado),0) AS planeado, count(*) AS n "
           "FROM proyecto_inversion WHERE empresa_id=:e AND fecha_planeada_operacion IS NOT NULL")
    p = {"e": empresa_id}
    if servicio:
        sql += " AND servicio=:s"; p["s"] = servicio
    if marco:
        sql += " AND marco=:marco"; p["marco"] = marco
    sql += " GROUP BY 1 ORDER BY 1"
    return {int(r[0]): {"planeado": float(r[1] or 0), "n": r[2]}
            for r in conn.execute(text(sql), p).all() if r[0]}


def real_por_anio(conn, empresa_id, servicio=None, marco=None):
    """Ejecutado acumulado por año = suma del último corte (mes mayor) de cada proyecto en el año."""
    sql = ("SELECT a.anio, coalesce(sum(a.avance_financiero),0) AS ejecutado "
           "FROM (SELECT DISTINCT ON (ai.proyecto_id, ai.anio) ai.proyecto_id, ai.anio, "
           "             ai.avance_financiero "
           "      FROM avance_inversion ai JOIN proyecto_inversion p ON p.id=ai.proyecto_id "
           "      WHERE ai.empresa_id=:e" + (" AND p.servicio=:s" if servicio else "")
           + (" AND p.marco=:marco" if marco else "") +
           "      ORDER BY ai.proyecto_id, ai.anio, ai.mes DESC) a GROUP BY a.anio ORDER BY a.anio")
    p = {"e": empresa_id}
    if servicio:
        p["s"] = servicio
    if marco:
        p["marco"] = marco
    return {int(r[0]): float(r[1] or 0) for r in conn.execute(text(sql), p).all()}


def cumplimiento(conn, empresa_id, servicio=None, umbral=0.80, marco=None):
    plan = plan_por_anio(conn, empresa_id, servicio, marco=marco)
    real = real_por_anio(conn, empresa_id, servicio, marco=marco)
    anios = sorted(set(plan) | set(real))
    out = []
    for a in anios:
        pl = plan.get(a, {}).get("planeado", 0.0)
        ej = real.get(a, 0.0)
        pct = (ej / pl * 100.0) if pl else None
        out.append({"anio": a, "planeado": pl, "ejecutado": ej, "pct": pct,
                    "supera": (pct is not None and pct >= umbral * 100.0),
                    "en_curso": ej > 0 and (pct is None or pct < umbral * 100.0)})
    return out


# ---------------- Demanda y proyección del CMI ----------------
def demanda_anual(conn, empresa_id, servicio):
    """m³ anuales a partir de lo facturado (anualiza si hay menos de 12 meses). None si no hay datos."""
    row = conn.execute(text(
        "SELECT coalesce(sum(m3_facturados),0) AS m3, count(*) AS n "
        "FROM carga_mensual WHERE empresa_id=:e AND servicio=:s AND cod_dane='' AND m3_facturados IS NOT NULL"),
        {"e": empresa_id, "s": servicio}).mappings().first()
    if not row or not row["n"] or not row["m3"]:
        return None
    m3 = float(row["m3"]); n = int(row["n"])
    return m3 * (12.0 / n) if n < 12 else m3


def proyeccion(conn, empresa_id, servicio, r, demanda=None, horizonte=5, anio0=2027, vida_util=20.0,
               marco="1032"):
    """Proyección indicativa del CMI ($/m³) para `horizonte` años desde `anio0` — evolución de la BCR.

    Supuestos: la BCR₀ se remunera a la tasa r y recupera su cuota anual; los proyectos del
    POIR del marco `marco` (por defecto el POIR 1032, prospectivo) entran a la BCR en su año
    planeado (se asume ejecución ≥80 %) y aportan CMI_POIR como anualidad (remuneración +
    depreciación lineal a `vida_util`). El POIR 688 no se suma aquí: su valor ya está incorporado
    en la BCR₀, de modo que la evolución hacia adelante la gobierna el POIR 1032.
    """
    # BCR₀ del período de inicio (detalle de CMI por proyecto; cae a activos si no hay soporte).
    calc = bcr0_inicio(conn, empresa_id, r).get(servicio, {"bcr": 0.0, "cak": 0.0})
    bcr = float(calc.get("bcr") or 0.0); cuota = float(calc.get("cak") or 0.0)
    if demanda is None:
        demanda = demanda_anual(conn, empresa_id, servicio)
    if demanda is None:
        p = param_get(conn, empresa_id, servicio)   # fallback: CCP 2025 cargado en los parámetros 688
        if p and p["ccp_2025"]:
            demanda = float(p["ccp_2025"])
    plan = plan_por_anio(conn, empresa_id, servicio, marco=marco)
    poir_acum = 0.0
    filas = []
    for k in range(horizonte):
        a = anio0 + k
        entra = plan.get(a, {}).get("planeado", 0.0)       # POIR que entra en operación ese año
        bcr = max(bcr - cuota, 0.0) + entra                 # roll-forward indicativo de la BCR
        poir_acum += entra
        rem_bcr = bcr * r
        rem_poir = poir_acum * r + (poir_acum / vida_util if vida_util else 0.0)
        cmi_bcr = (rem_bcr + cuota) / demanda if demanda else None
        cmi_poir = rem_poir / demanda if demanda else None
        cmi_tot = (cmi_bcr + cmi_poir) if (cmi_bcr is not None and cmi_poir is not None) else None
        filas.append({"anio": a, "bcr": bcr, "poir_entra": entra, "poir_acum": poir_acum,
                      "cmi_bcr": cmi_bcr, "cmi_poir": cmi_poir, "cmi_total": cmi_tot})
    return {"servicio": servicio, "bcr0": bcr, "cuota": cuota, "r": r,
            "demanda": demanda, "vida_util": vida_util, "filas": filas}
