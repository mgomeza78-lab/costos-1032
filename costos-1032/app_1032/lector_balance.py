# -*- coding: utf-8 -*-
"""Lector flexible de Balance de Prueba — independiente del software contable.

Cada empresa exporta el balance con columnas/encabezados/formatos distintos (Integrasoft,
SIIGO, World Office, Helisa, SAP…). Lo común es el **código del PUC** (clase 5 gasto, 7 costo).
Este lector **auto-detecta** la hoja, la fila de encabezado y las columnas (código, nombre,
saldos) por su etiqueta —sin tildes ni mayúsculas— y **normaliza el código** quitando puntos y
espacios, de modo que `5.1.01.01` y `51010 1` queden como el mismo código canónico. Admite
además un **perfil por empresa** para forzar el mapeo cuando la auto-detección no baste.
"""
import io
import re
import unicodedata

CANON = ["saldo_inicial", "debito", "credito", "saldo_final"]
_ALIAS = {
    "codigo": ["codigo cuenta", "cuenta contable", "cuenta puc", "codigo", "cuenta", "cod"],
    "nombre": ["nombre cuenta", "descripcion", "nombre", "detalle", "concepto"],
    # Saldos partidos en dos columnas (p. ej. EMDUPAR: «Saldo Anterior Debito | Saldo Anterior
    # Credito | Debito | Credito | Saldo Nuevo Debito | Saldo Nuevo Credito»): saldo = débito − crédito.
    "saldo_inicial_db": ["saldo anterior debito", "saldo inicial debito"],
    "saldo_inicial_cr": ["saldo anterior credito", "saldo inicial credito"],
    "saldo_final_db": ["saldo nuevo debito", "saldo final debito", "saldo actual debito", "nuevo saldo debito"],
    "saldo_final_cr": ["saldo nuevo credito", "saldo final credito", "saldo actual credito", "nuevo saldo credito"],
    "saldo_inicial": ["saldo inicial", "saldo anterior"],
    "debito": ["movimiento debito", "total debito", "debitos", "debito", "debe"],
    "credito": ["movimiento credito", "total credito", "creditos", "credito", "haber"],
    "saldo_final": ["saldo final", "saldo actual", "nuevo saldo", "saldo"],
}


def _sinacentos(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in s if not unicodedata.combining(c)).strip().lower()


def norm_codigo(s):
    """Código canónico del PUC: solo dígitos (quita puntos, espacios, guiones)."""
    return re.sub(r"\D", "", str(s or ""))


def _es_codigo(v):
    s = str(v or "").strip()
    return bool(s) and bool(re.fullmatch(r"\d[\d.\-\s]*", s)) and len(norm_codigo(s)) >= 1


def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("$", "").replace(" ", "")
    # miles '.' y decimal ',' -> normalizar si corresponde
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _detectar(rows, perfil=None):
    """Devuelve (fila_encabezado, {campo: idx_columna})."""
    perfil = perfil or {}
    # 1) fila de encabezado: la primera con 'nombre'/'descripcion' y alguna columna de
    #    valor — 'saldo', o movimientos 'debito'/'credito', o saldo partido 'debe'/'haber'
    #    (p. ej. AMB exporta CODIGO | NOMBRE | DEBITO | CREDITO | DEBE | HABER, sin 'saldo').
    hr = None
    for i, r in enumerate(rows[:25]):
        etiquetas = [_sinacentos(c) for c in r]
        txt = " | ".join(etiquetas)
        tiene_nombre = any(a in txt for a in ["nombre", "descripcion"])
        tiene_valor = ("saldo" in txt or "debito" in txt or "credito" in txt
                       or ("debe" in txt and "haber" in txt))
        if tiene_nombre and tiene_valor:
            hr = i
            break
    if hr is None:
        hr = 0
    header = [_sinacentos(c) for c in rows[hr]]
    # asignación por columna: cada columna toma el campo cuyo alias calza más largo;
    # cada campo lo gana la primera columna que mejor lo calza (evita colisiones por "saldo").
    cols = dict(perfil) if perfil else {}
    for j, h in enumerate(header):
        if not h:
            continue
        mejor_campo, mejor_len = None, 0
        for campo, alias in _ALIAS.items():
            for a in alias:
                if (h == a or h.startswith(a)) and len(a) > mejor_len:
                    mejor_campo, mejor_len = campo, len(a)
        if mejor_campo and mejor_campo not in cols:
            cols[mejor_campo] = j
    # 2) si no se halló la columna de código por etiqueta, detectarla por contenido
    if "codigo" not in cols:
        best, score = None, -1
        for j in range(len(header)):
            s = sum(1 for r in rows[hr + 1:hr + 60] if j < len(r) and _es_codigo(r[j]))
            if s > score:
                best, score = j, s
        cols["codigo"] = best
    if "nombre" not in cols and cols.get("codigo") is not None:
        cols["nombre"] = cols["codigo"] + 1
    return hr, cols


def leer_filas(rows, perfil=None):
    """rows = lista de tuplas (de openpyxl o csv). Devuelve filas canónicas."""
    hr, cols = _detectar(rows, perfil)
    out = []
    cc = cols.get("codigo")
    for r in rows[hr + 1:]:
        if cc is None or cc >= len(r):
            continue
        cod = r[cc]
        if not _es_codigo(cod):
            continue
        d = {"codigo": str(cod).strip(), "codigo_norm": norm_codigo(cod),
             "nombre": (r[cols["nombre"]] if cols.get("nombre") is not None and cols["nombre"] < len(r) else None)}
        for campo in CANON:
            j = cols.get(campo)
            d[campo] = _num(r[j]) if (j is not None and j < len(r)) else None
        for campo in ("saldo_inicial", "saldo_final"):
            jd, jc = cols.get(campo + "_db"), cols.get(campo + "_cr")
            if jd is not None or jc is not None:
                vd = _num(r[jd]) if (jd is not None and jd < len(r)) else None
                vc = _num(r[jc]) if (jc is not None and jc < len(r)) else None
                if vd is not None or vc is not None:
                    d[campo] = (vd or 0.0) - (vc or 0.0)
        out.append(d)
    return ajustar_clase7(out), hr, cols


def es_traslado_costos(codigo_norm):
    """Subcuentas 75xx95 (y sus auxiliares): traslado de costos al cierre contra la 6360."""
    c = codigo_norm or ""
    return len(c) >= 6 and c[:2] == "75" and c[4:6] == "95"


def ajustar_clase7(filas):
    """Clase 7 (costos de transformación). Al cierre se cancela contra la 6360 por las subcuentas
    75xx95 (traslado de costos), así que su saldo final puede ser cero. El costo del año se toma
    como movimiento: débitos − créditos, y se excluyen las 75xx95. Si la cuenta no trae movimiento
    (débitos y créditos vacíos o en cero), se deja el saldo final. Las demás clases no cambian."""
    out = []
    for f in filas:
        cn = f.get("codigo_norm") or ""
        if cn[:1] == "7":
            if es_traslado_costos(cn):
                continue
            if f.get("debito") or f.get("credito"):       # con movimiento; si no, queda el saldo
                f = dict(f)
                f["saldo_final"] = (f.get("debito") or 0.0) - (f.get("credito") or 0.0)
        out.append(f)
    return out


def leer_xlsx(path, hoja=None, perfil=None):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[hoja] if (hoja and hoja in wb.sheetnames) else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    return leer_filas(rows, perfil)


def _celda_xls(c, datemode):
    import xlrd
    if c.ctype == xlrd.XL_CELL_EMPTY or c.ctype == xlrd.XL_CELL_BLANK:
        return None
    return c.value


def leer_xls(raw, hoja=None, perfil=None):
    """Balance en Excel 97-2003 (.xls), p. ej. el «Subinforme BalancePrueba» de EMDUPAR (fila de
    título antes del encabezado y todos los niveles del PUC). Los códigos que Excel guarda como
    número se convierten a texto sin decimales."""
    import xlrd
    wb = xlrd.open_workbook(file_contents=raw)
    sh = wb.sheet_by_name(hoja) if (hoja and hoja in wb.sheet_names()) else wb.sheet_by_index(0)
    rows = []
    for i in range(sh.nrows):
        fila = []
        for j in range(sh.ncols):
            c = sh.cell(i, j)
            v = _celda_xls(c, wb.datemode)
            fila.append(v)
        rows.append(tuple(fila))
    # Código numérico (p. ej. 51010101.0) → texto «51010101» para que no lo confunda el punto.
    hr, cols = _detectar(rows, perfil)
    cc = cols.get("codigo")
    if cc is not None:
        for k in range(hr + 1, len(rows)):
            r = list(rows[k])
            if cc < len(r) and isinstance(r[cc], float) and r[cc].is_integer():
                r[cc] = str(int(r[cc]))
                rows[k] = tuple(r)
    return leer_filas(rows, perfil)


def control_clase7(filas):
    """Total de control de la clase 7 (cuentas hoja, ya sin 75xx95) frente a la 6360 (costo de
    ventas de servicios públicos), que es a donde se trasladan al cierre. Devuelve
    (total_clase7, total_6360 o None)."""
    codes = {f["codigo_norm"] for f in filas if f.get("codigo_norm")}
    hojas = {c for c in codes if not any(o != c and o.startswith(c) for o in codes)}
    t7 = sum((f.get("saldo_final") or 0.0) for f in filas
             if f.get("codigo_norm") in hojas and f["codigo_norm"][:1] == "7")
    s6360 = next((f.get("saldo_final") for f in filas if f.get("codigo_norm") == "6360"), None)
    if s6360 is None:
        h = [f for f in filas if (f.get("codigo_norm") or "").startswith("6360") and f["codigo_norm"] in hojas]
        s6360 = sum((f.get("saldo_final") or 0.0) for f in h) if h else None
    return t7, s6360


def leer_csv(contenido, perfil=None):
    import csv
    rows = list(csv.reader(io.StringIO(contenido.replace("\r\n", "\n"))))
    return leer_filas(rows, perfil)


def totales_por_clase(filas):
    """Suma saldo_final (o débito) por clase (primer dígito del PUC)."""
    tot = {}
    for f in filas:
        cn = f["codigo_norm"]
        if not cn:
            continue
        clase = cn[0]
        val = f.get("saldo_final")
        if val is None:
            val = f.get("debito") or 0.0
        tot[clase] = tot.get(clase, 0.0) + (val or 0.0)
    return tot
