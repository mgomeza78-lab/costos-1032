"""Convención del mes en la serie de agua facturada 688 (sin base de datos).

La plantilla usa el mes del año‑688 (año 1, mes 1 = primer mes de la 688), pero hay
archivos que traen el mes CALENDARIO (año 1, mes 7 = julio de 2016). El lector debe
reconocer ambos y ubicar cada fila en su mes del año‑688; si no, el año en que cambia el
CMI se desordena y aparecen tramos falsos (caso EMDUPAR, año 5)."""
import ingesta
import bcr_service as bcr

ok_total = True


def check(c, d):
    global ok_total
    print(("  OK  " if c else "  FALLA ") + d)
    ok_total = ok_total and c


def _csv(filas, enc="servicio,cod_dane,anio,mes,agua_facturada_m3,cmi_poir,cmi_bcr,proyectado"):
    return enc + "\n" + "\n".join(",".join(str(x) for x in f) for f in filas) + "\n"


def _conv(contenido):
    rows = ingesta._rows(contenido)
    cols = set(h for h in rows[0].keys() if h)

    def col(r, *names):
        for n in names:
            if n in r and (r.get(n) or "").strip() != "":
                return r.get(n)
        return None
    return bcr.convencion_mes(rows, cols, ("anio",), ("mes", "mes_688", "mes_tarifario", "mes_calendario", "mes_cal"), col)


# Serie tipo EMDUPAR: inicio jul-2016, mes calendario, cambio de CMI en feb-2021 (año 5).
cal, tar = [], []
for k in range(120):
    anio, m688 = k // 12 + 1, k % 12 + 1
    mes_cal = (6 + k) % 12 + 1                       # jul=7 … jun=6
    cb = 116.23 if k < 55 else 385.01                # 55 meses del estudio 1ER
    cal.append((1, "20001", anio, mes_cal, 1800000, 0, cb, 0))
    tar.append((1, "20001", anio, m688, 1800000, 0, cb, 0))

print("== Convención del mes ==")
check(_conv(_csv(cal)) == "calendario", "mes calendario (7…12, 1…6 dentro del año) ⇒ calendario")
check(_conv(_csv(tar)) == "688", "mes del año‑688 (1…12) ⇒ año‑688")
check(_conv(_csv([(1, "20001", 1, "julio", 1, 0, 1, 0)])) == "calendario", "nombre de mes ⇒ calendario")
check(_conv(_csv([(1, "20001", 1, 7, 1, 0, 1, 0)], enc="servicio,cod_dane,anio,mes_calendario,agua_facturada_m3,cmi_poir,cmi_bcr,proyectado")) == "calendario",
      "columna mes_calendario ⇒ calendario")
check(_conv(_csv([(1, "20001", 1, 12, 1, 0, 1, 0), (1, "20001", 1, 1, 1, 0, 1, 0)], enc="servicio,cod_dane,anio,mes_688,agua_facturada_m3,cmi_poir,cmi_bcr,proyectado")) == "688",
      "columna mes_688 ⇒ año‑688 aunque baje")
# Dos servicios intercalados no se confunden entre sí
mix = [(1, "20001", 1, 1, 1, 0, 1, 0), (2, "20001", 1, 1, 1, 0, 1, 0), (1, "20001", 1, 2, 1, 0, 1, 0), (2, "20001", 1, 2, 1, 0, 1, 0)]
check(_conv(_csv(mix)) == "688", "servicios intercalados en año‑688 ⇒ año‑688")

print("== Conversión calendario → año‑688 (inicio en julio) ==")
check(bcr.mes_688_de_calendario(7, 7) == 1, "julio ⇒ 1")
check(bcr.mes_688_de_calendario(12, 7) == 6, "diciembre ⇒ 6")
check(bcr.mes_688_de_calendario(1, 7) == 7, "enero ⇒ 7")
check(bcr.mes_688_de_calendario(6, 7) == 12, "junio ⇒ 12")
check(all(bcr.mes_688_de_calendario(m, 1) == m for m in range(1, 13)), "inicio en enero ⇒ igual")

print("== El año 5 queda en orden: 7 meses del 1ER y luego 5 del ajustado ==")
a5 = sorted((bcr.mes_688_de_calendario(f[3], 7), f[6]) for f in cal if f[2] == 5)
check([v for _, v in a5] == [116.23] * 7 + [385.01] * 5, "jul-2020…ene-2021 = 116,23; feb…jun-2021 = 385,01")

print("\nRESULTADO:", "TODO OK" if ok_total else "HAY FALLAS")
assert ok_total


def test_mes_calendario():
    assert ok_total
