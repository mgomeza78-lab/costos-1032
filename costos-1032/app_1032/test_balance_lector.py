# -*- coding: utf-8 -*-
"""Lector del balance de prueba: saldos partidos (débito/crédito), clase 7 por movimiento sin las
75xx95 (traslado de costos a la 6360), control clase 7 = 6360 y archivos .xls (Excel 97) con fila
de título y todos los niveles del PUC."""
import io
import lector_balance as lb
import clasificador as clf

_fail = []


def check(c, d):
    print(("  OK  " if c else "FALLA ") + d)
    if not c:
        _fail.append(d)


ENC = ("Codigo", "Nombre", "Saldo Anterior Debito", "Saldo Anterior Credito", "Debito", "Credito",
       "Saldo Nuevo Debito", "Saldo Nuevo Credito")
FILAS = [
    ("BALANCE DE PRUEBA DE ENERO A DICIEMBRE DE 2024",) + ("",) * 7,
    ENC,
    ("2", "PASIVOS", 0, 0, 0, 0, 0, 500),
    ("2405", "CUENTAS POR PAGAR", 0, 0, 0, 0, 0, 500),
    ("5", "GASTOS", 0, 0, 300, 0, 300, 0),
    ("5101", "SUELDOS", 0, 0, 300, 0, 300, 0),
    ("6360", "SERVICIOS PUBLICOS", 0, 0, 1000, 0, 1000, 0),
    ("636002", "ACUEDUCTO", 0, 0, 1000, 0, 1000, 0),
    ("7", "COSTOS DE TRANSFORMACION", 0, 0, 1100, 1100, 0, 0),
    ("75", "SERVICIOS PUBLICOS", 0, 0, 1100, 1100, 0, 0),
    ("7502", "ACUEDUCTO", 0, 0, 1100, 1100, 0, 0),
    ("750201", "MATERIALES", 0, 0, 700, 100, 600, 0),
    ("750202", "GENERALES", 0, 0, 400, 0, 400, 0),
    ("750295", "TRASLADO DE COSTOS (CR)", 0, 0, 0, 1000, 0, 1000),
    ("75029501", "PERSONAL", 0, 0, 0, 1000, 0, 1000),
]

print("== Saldos partidos y clase 7 ==")
filas, hr, cols = lb.leer_filas(FILAS)
check(hr == 1, f"detecta el encabezado tras la fila de título (fila {hr})")
pas = next(f for f in filas if f["codigo_norm"] == "2405")
check(pas["saldo_final"] == -500, "saldo = saldo nuevo débito − saldo nuevo crédito (pasivo −500)")
check(not any(lb.es_traslado_costos(f["codigo_norm"]) for f in filas), "las 75xx95 se excluyen")
m = next(f for f in filas if f["codigo_norm"] == "750201")
check(m["saldo_final"] == 600, "clase 7 = débitos − créditos (750201: 700 − 100)")
t7, s6360 = lb.control_clase7(filas)
check(t7 == 1000 and s6360 == 1000, f"control: clase 7 ({t7}) = 6360 ({s6360})")
tot = clf.totales_clase(filas)
check(tot["7"] == 1000 and tot["5"] == 300, f"totales por clase con cuentas hoja (5={tot['5']}, 7={tot['7']})")

print("== Clase 7 cancelada al cierre (saldo final cero) ==")
cerrado = [(r[0], r[1], 0, 0, r[4], r[5], 0, 0) if str(r[0]).startswith("7502") else r for r in FILAS]
f2, _, _ = lb.leer_filas(cerrado)
check(lb.control_clase7(f2)[0] == 1000, "con saldo final 0, la clase 7 sale del movimiento (1.000)")

print("== Archivo .xls (Excel 97) ==")
try:
    import xlwt
except ImportError:
    xlwt = None
if xlwt:
    wb = xlwt.Workbook()
    sh = wb.add_sheet("Subinforme BalancePrueba")
    for i, r in enumerate(FILAS):
        for j, v in enumerate(r):
            sh.write(i, j, (float(v) if (j == 0 and str(v).isdigit()) else v))
    buf = io.BytesIO(); wb.save(buf)
    fx, hrx, _ = lb.leer_xls(buf.getvalue())
    check(hrx == 1 and len(fx) == len(filas), f"lee el .xls con fila de título ({len(fx)} cuentas)")
    check(any(f["codigo_norm"] == "75029501" for f in filas) is False and
          next(f for f in fx if f["codigo_norm"] == "750201")["codigo"] == "750201",
          "códigos numéricos de Excel se leen como texto sin decimales")
    check(lb.control_clase7(fx) == (1000, 1000), "control clase 7 = 6360 en el .xls")
else:
    print("  (xlwt no instalado: se omite la prueba del archivo .xls)")

print("== Catálogo: el de la empresa (cargado) tiene prioridad sobre el por defecto ==")
from sqlalchemy import text
import db, main
with db.engine_owner.connect() as cn:
    tx = cn.begin()
    try:
        cn.execute(text("DELETE FROM catalogo_empresa WHERE empresa_id=1"))
        base = main._catalogo_para(cn, 1, "LAS_CEIBAS")
        csv_emp = ("codigo,codigo_norm,nombre,clase,subcomponente,componente,traslado,servicio\n"
                   "75030801,75030801,IMPUESTOS TASAS ALCANTARILLADO,7,ICTA,CMICT,si,alcantarillado\n")
        cn.execute(text("INSERT INTO catalogo_empresa(empresa_id, csv_texto) VALUES (1, :t)"), {"t": csv_emp})
        cat = main._catalogo_para(cn, 1, "LAS_CEIBAS")
        check(cat.get("75030801", ("",))[0] == "ICTA" and len(cat) == 1,
              "con catálogo propio cargado se usa ese (75030801 → ICTA), no el por defecto")
        check(base is not None and len(base) > 1, "sin catálogo propio se usa el de archivo")
    finally:
        tx.rollback()

print("\n" + ("TODAS LAS PRUEBAS DEL LECTOR PASARON" if not _fail else f"FALLARON {len(_fail)}: {_fail}"))
