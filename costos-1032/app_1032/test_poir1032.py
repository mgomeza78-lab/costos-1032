# -*- coding: utf-8 -*-
"""Pruebas del CMI_POIR de la Res. CRA 1032 (poir1032_service) y de su balance en la BCR expost.
No usan base de datos.  Correr:  python -m pytest test_poir1032.py
"""
from datetime import date

import pytest

import bcr_anual_service as bca
import poir1032_service as poir

R = 0.10


def test_ci_act_nivelado_en_5_anios():
    # VAP 1000, op 1, PR 10: años 2–5 → 4 cuotas de 100 + r·(1000, 900, 800, 700) = 740; ÷5 = 148.
    assert poir.ci_act(1000.0, 1, 10, R) == pytest.approx(148.0)
    # op 3: años 4–5 → 2 cuotas de 100 + r·(1000, 900) = 390; ÷5 = 78.
    assert poir.ci_act(1000.0, 3, 10, R) == pytest.approx(78.0)


def test_ci_act_op5_es_cero_y_la_cuota_no_supera_el_saldo():
    assert poir.ci_act(1000.0, 5, 10, R) == 0.0
    # PR 2: años 2–3 recuperan todo (500 + 100, 500 + 50); años 4–5 sin saldo → 1150 / 5.
    assert poir.ci_act(1000.0, 1, 2, R) == pytest.approx(230.0)


def _act(op=1, fecha_real=None, vcost=None, codigo="P1"):
    return {"id": 1, "codigo": codigo, "nombre": "Planta", "servicio": "acueducto", "vap": 1000.0, "op": op,
            "pr": 10.0, "fecha_real": fecha_real, "vcost": vcost}


CCP = {0: {"acueducto": 100.0}, 1: {"acueducto": 200.0}, 2: {"acueducto": 220.0}}
IPC = {2026: 100.0, 2027: 110.0, 2028: 121.0}


def test_cmi_poir_por_anio_y_fa():
    res = poir.calcular([_act(op=2)], CCP, IPC, R)
    a = res["activos"][0]
    ci = poir.ci_act(1000.0, 2, 10, R)
    assert a["cmi"][1] == pytest.approx(ci / 100.0)            # año 1: CCP del inicio anualizado, fa = 1
    assert a["cmi"][2] == pytest.approx(ci / 200.0 * 1.10)     # año 2: CCP año 1, fa = IPC dic-27 / dic-26
    assert 3 not in a["cmi"]                                    # vencido (op = 2): sale del CMI_POIR
    assert res["por_anio"][1]["acueducto"] == pytest.approx(a["cmi"][1])


def test_vrec_y_vpr_si_entro_en_operacion():
    res = poir.calcular([_act(op=1, fecha_real=date(2027, 6, 30), vcost=900.0)], CCP, IPC, R)
    a = res["activos"][0]
    vrec = (148.0 / 100.0) * 200.0 * (110.0 / 100.0) * (1 + R) ** 0   # CMI año 1 × CCP año 1 × fa dic-26→dic-27
    assert a["entro"] and a["vrec"] == pytest.approx(vrec)
    assert a["vpr"] == pytest.approx(900.0 - vrec)


def test_vpr_negativo_si_no_entro():
    res = poir.calcular([_act(op=1, fecha_real=None, vcost=900.0)], CCP, IPC, R)
    a = res["activos"][0]
    assert not a["entro"] and a["vpr"] == pytest.approx(-a["vrec"])
    aj = poir.ajustes_bcr(res, 1)
    assert aj["a1"]["acueducto"][0]["vpr"] == pytest.approx(-a["vrec"])
    assert poir.ajustes_bcr(res, 0) == {}                            # todavía no vence


def test_balance_en_la_bcr_expost():
    ipc = {(2025, 12): 100.0, (2026, 12): 100.0, (2027, 12): 100.0}
    base = {"acueducto": [{"nombre": "Corto", "va": 300.0, "prr": 2}, {"nombre": "Largo", "va": 1000.0, "prr": 20}]}
    cr = {"inicio": {"acueducto": 50.0}, "a1": {"acueducto": 100.0}}
    # Activo POIR del año 1 que NO entró: VPR −100 se descuenta del de menor PRR ("Corto").
    aj = {"a1": {"acueducto": [{"id": "P1", "nombre": "Planta", "vpr": -100.0, "prr": 10, "entro": False}]}}
    sin = bca.rollforward(base, ipc, {}, cr, {"acueducto": 100.0}, R, 2)
    con = bca.rollforward(base, ipc, {}, cr, {"acueducto": 100.0}, R, 2, poir=aj)
    a_sin = {a["nombre"]: a["va"] for a in sin["pasos"][1]["servicios"]["acueducto"]["activos"]}
    a_con = {a["nombre"]: a["va"] for a in con["pasos"][1]["servicios"]["acueducto"]["activos"]}
    assert a_con["Corto"] == pytest.approx(a_sin["Corto"] - 100.0) and a_con["Largo"] == pytest.approx(a_sin["Largo"])
    assert con["pasos"][1]["servicios"]["acueducto"]["poir_desc"] == pytest.approx(100.0)
    # Activo POIR que SÍ entró con VPR 500: entra a la BCR con PRR = PR.
    aj2 = {"a1": {"acueducto": [{"id": "P2", "nombre": "Tanque", "vpr": 500.0, "prr": 25, "entro": True}]}}
    d = bca.rollforward(base, ipc, {}, cr, {"acueducto": 100.0}, R, 2, poir=aj2)["pasos"][1]["servicios"]["acueducto"]
    nuevo = [a for a in d["activos"] if a["nombre"] == "Tanque"][0]
    assert nuevo["va"] == pytest.approx(500.0) and nuevo["prr_ef"] == 25 and d["poir_vpr"] == pytest.approx(500.0)


def test_validar_plan_y_ejecucion():
    plan, err = poir.validar_plan([
        {"codigo_poir": "P1", "servicio": "AC", "valor_planeado": "1.000.000,5", "anio_operacion": "2028",
         "plazo_recuperacion": "30"},
        {"codigo_poir": "P2", "servicio": "al", "valor_planeado": "500", "anio_operacion": "3", "plazo_recuperacion": "20"}])
    assert not err and plan[0]["fecha_planeada_operacion"] == date(2028, 12, 31) and plan[0]["valor_planeado"] == pytest.approx(1000000.5)
    assert plan[1]["fecha_planeada_operacion"] == date(2029, 12, 31) and plan[1]["marco"] == "1032"
    _p, err = poir.validar_plan([{"codigo_poir": "X", "servicio": "ac", "valor_planeado": "1", "anio_operacion": "2033",
                                  "plazo_recuperacion": "5"}])
    assert err and "horizonte" in err[0]
    ej, err = poir.validar_ejecucion([{"codigo_poir": "P1", "fecha_real_operacion": "2028-05-10", "vcost": "900.000"}, {"codigo_poir": "P2", "vcost": "782.69"}])
    assert not err and ej[0]["vcost"] == pytest.approx(900000.0) and ej[1]["vcost"] == pytest.approx(782.69) and ej[0]["fecha_real_operacion"] == date(2028, 5, 10)


def test_servicio_sin_condicion_no_cobra_ni_balancea():
    res = poir.calcular([_act(op=1, fecha_real=None)], CCP, IPC, R, habilitado={"acueducto": False})
    a = res["activos"][0]
    assert not a["habilitado"] and a["cmi"] == {} and a["vrec"] is None and a["vpr"] is None
    assert res["por_anio"] == {} and poir.ajustes_bcr(res, 5) == {}
