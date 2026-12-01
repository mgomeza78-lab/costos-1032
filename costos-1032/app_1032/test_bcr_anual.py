# -*- coding: utf-8 -*-
"""Pruebas de la BCR expost de los años 1–10 (bcr_anual_service), según los arts. 2.1.2.1.3.5.10
a .12 de la Res. CRA 1032. No usan base de datos.  Correr:  python -m pytest test_bcr_anual.py
"""
from datetime import date

import pytest

import bcr_anual_service as bca

R = 0.10
IPC = {(2025, 12): 100.0, (2026, 12): 105.0, (2027, 12): 110.0}


def _cadena(activos, ccp_real, ccp_2025=100.0, hasta=1, altas=None, ipc=IPC):
    cr = {c: {"acueducto": v} for c, v in ccp_real.items()}
    return bca.rollforward({"acueducto": activos}, ipc, altas or {}, cr, {"acueducto": ccp_2025}, R, hasta)


def _serv(out, k=0):
    return out["pasos"][k]["servicios"]["acueducto"]


def test_formula_art_10_anio_1():
    # VA 1000, PRR 10 → cak 100. CCP 2025 = 100; CCP del inicio (6 meses) = 60; per = 2; fa = 1,05.
    d = _serv(_cadena([{"nombre": "A", "va": 1000.0, "prr": 10}], {"inicio": 60.0}))
    a = d["activos"][0]
    recup = (100.0 / 100.0) * 60.0                       # cak/CCPᵢ₋₂ · CCPᵢ₋₁
    ajuste = (1000.0 * R / 100.0) * (60.0 - 100.0 / 2)   # rentabilidad por la diferencia de CCP
    assert a["recup"] == pytest.approx(recup) and a["ajuste"] == pytest.approx(ajuste)
    assert a["va"] == pytest.approx((1000.0 - recup - ajuste) * 1.05)
    assert a["prr_ef"] == 10                              # 10 − 0,5 = 9,5 → entero mayor
    assert d["bcr"] == pytest.approx(a["va"])
    assert d["ci"] == pytest.approx(a["va"] / 10 + a["va"] * R)
    assert d["cmi_bcr"] == pytest.approx(d["ci"] / 120.0)   # CCP del inicio llevado a 12 meses


def test_con_ccp_igual_al_esperado_baja_media_cuota_en_el_inicio():
    # CCPᵢ₋₁ = CCPᵢ₋₂/per: no hay ajuste de rentabilidad y se recupera media cuota (6 meses).
    a = _serv(_cadena([{"nombre": "A", "va": 1000.0, "prr": 10}], {"inicio": 50.0}))["activos"][0]
    assert a["ajuste"] == pytest.approx(0.0)
    assert a["va"] == pytest.approx((1000.0 - 50.0) * 1.05)


def test_aplicacion_tardia_en_el_inicio_per_3():
    # Se aplicó la 1032 solo 4 meses (sep–dic 2026): per = 3; el CCP de esos meses (40) es el esperado.
    out = bca.rollforward({"acueducto": [{"nombre": "A", "va": 1000.0, "prr": 10}]}, IPC, {},
                          {"inicio": {"acueducto": 40.0}}, {"acueducto": 120.0}, R, 1, meses_inicio=4)
    p = out["pasos"][0]
    a = p["servicios"]["acueducto"]["activos"][0]
    assert p["per"] == pytest.approx(3.0) and p["at"] == pytest.approx(0.5)
    assert a["ajuste"] == pytest.approx(0.0)                       # 40 − 120/3 = 0
    assert a["recup"] == pytest.approx(100.0 / 120.0 * 40.0)
    assert p["servicios"]["acueducto"]["ccp"] == pytest.approx(120.0)   # 40 × 3


def test_anio_2_usa_ccp_del_inicio_anualizado_y_at_1():
    out = _cadena([{"nombre": "A", "va": 1000.0, "prr": 10}], {"inicio": 50.0, "a1": 100.0}, hasta=2)
    a1, a2 = _serv(out, 0)["activos"][0], _serv(out, 1)["activos"][0]
    assert _serv(out, 1)["ccp_2"] == pytest.approx(100.0)          # 50 × 12/6
    assert out["pasos"][1]["per"] == pytest.approx(1.0) and out["pasos"][1]["at"] == pytest.approx(1.0)
    cak = a1["va"] / 10
    assert a2["va"] == pytest.approx((a1["va"] - cak) * 110.0 / 105.0)
    assert a2["prr_ef"] == 9                                        # 10 − 1


def test_sin_valor_pendiente_sale_de_la_base():
    # PRR 1 → cak = VA: con CCP del inicio igual al anual se recupera todo (y algo más).
    d = _serv(_cadena([{"nombre": "Viejo", "va": 100.0, "prr": 1}], {"inicio": 100.0}))
    assert [a["nombre"] for a in d["salen"]] == ["Viejo"] and not d["activos"] and d["bcr"] == 0.0


def test_con_saldo_y_prr_agotado_queda_prr_1():
    out = _cadena([{"nombre": "Tanque", "va": 1000.0, "prr": 1}], {"inicio": 10.0, "a1": 10.0}, hasta=2)
    d = _serv(out, 1)
    a = d["activos"][0]
    assert a["va"] > 0 and a["prr_ef"] == 1 and a["cuota"] == pytest.approx(a["va"])
    assert [x["nombre"] for x in d["prr1"]] == ["Tanque"]


def test_terreno_sin_cuota():
    a = _serv(_cadena([{"nombre": "Lote", "va": 500.0, "prr": None, "terreno": True}], {"inicio": 60.0}))["activos"][0]
    assert a["recup"] == 0.0 and a["cuota"] == 0.0
    assert a["va"] == pytest.approx((500.0 - 500.0 * R / 100.0 * (60.0 - 50.0)) * 1.05)


def test_vaeo_entra_a_su_valor_de_adquisicion_con_prr_igual_a_pr():
    altas = {"inicio": [
        {"id_activo": "N1", "servicio": "acueducto", "valor": 104_000.0, "fecha": date(2026, 9, 15), "vida_util": 20},
        {"id_activo": "N2", "servicio": "acueducto", "valor": 30_000.0, "fecha": None, "vida_util": 10},
        {"id_activo": "N3", "servicio": "acueducto", "valor": 10_000.0, "fecha": date(2027, 2, 1), "vida_util": 10}]}
    d = _serv(_cadena([], {"inicio": 50.0}, altas=altas))
    assert d["altas"] == pytest.approx(104_000.0)                   # sin indexar (pesos de dic i−1)
    nuevo = d["activos"][0]
    assert nuevo["prr_ef"] == 20 and nuevo["cuota"] == pytest.approx(104_000.0 / 20)
    assert {m["id_activo"] for m in d["en_curso"]} == {"N2", "N3"}


def test_sin_ccp_se_avisa():
    out = _cadena([{"nombre": "A", "va": 1000.0, "prr": 10}], {})
    assert any("falta el CCP" in a for a in out["avisos"])
    assert _serv(out)["activos"][0]["va"] == pytest.approx(1050.0)   # solo se indexa


def test_validar_filas_valida_todo_antes_de_cargar():
    filas = [{"id_activo": "A1", "servicio": "AC", "valor": "1.234.567,89", "fecha_operacion": "2026-09-15",
              "vida_util": "20"},
             {"id_activo": "A2", "servicio": "alcantarillado", "valor": "50000", "fecha_operacion": "",
              "vida_util": "10"}]
    altas, err = bca.validar_filas(filas)
    assert not err and len(altas) == 2
    assert altas[0]["valor"] == pytest.approx(1_234_567.89) and altas[0]["servicio"] == "acueducto"
    assert altas[0]["fecha"] == date(2026, 9, 15) and altas[1]["fecha"] is None
    malas = filas + [{"id_activo": "", "servicio": "gas", "valor": "abc", "fecha_operacion": "ayer", "vida_util": ""}]
    altas, err = bca.validar_filas(malas)
    assert len(err) == 1 and "fila 4" in err[0] and "servicio" in err[0] and "vida_util" in err[0]
    assert bca.validar_filas([{"nombre": "x"}])[1][0].startswith("faltan columnas")
