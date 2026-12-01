# -*- coding: utf-8 -*-
"""Pruebas del motor de indexación (operacion_service.calcular_tarifas). No usan base de datos.

Regla (Res. CRA 1032, art. 2.1.2.1.5.3; art. 125 Ley 142):
  · costos del período a precios de dic del año anterior;
  · actualización para la aprobación con los últimos IPC / IPCs disponibles;
  · indexación posterior por gatillo del 3 %, por canasta (IPCs: CMA/CMO/CMICT; IPC: CMI);
  · sin costos nuevos, la tarifa anterior continúa.
Correr:  python -m pytest test_motor_indexacion.py
"""
from datetime import date

import pytest

import operacion_service as ops

# IPC e IPCs (sin alimentos) del DANE, dic-2025 a ago-2026 (despliegue/ipc_dane_seed_supabase.sql).
DANE = {(2025, 12): (152.27, 140.09),
        (2026, 1): (154.07, 141.47), (2026, 2): (155.73, 142.75), (2026, 3): (156.94, 143.80),
        (2026, 4): (158.17, 144.62), (2026, 5): (158.91, 145.32), (2026, 6): (159.53, 145.78),
        (2026, 7): (159.79, 146.05), (2026, 8): (160.42, 146.61)}
BASE = {"inicio": {"acueducto": {"cma": 1000.0, "cmo": 2000.0, "cmi": 500.0, "cmict": 100.0}}}


def _filas(ipc, bases=BASE, aprob=None):
    filas, ix, avisos = ops.calcular_tarifas(ipc, bases, aprob or {})
    return {(f["a"], f["m"], f["s"]): f for f in filas}, ix, avisos


def test_inicio_sin_acto_se_actualiza_al_ultimo_indice_antes_del_periodo():
    f, ix, avisos = _filas(DANE)
    jul = f[(2026, 7, "acueducto")]
    fs, fc = 145.78 / 140.09, 159.53 / 152.27          # dic-2025 → jun-2026
    assert jul["cf"] == pytest.approx(1000.0 * fs)
    assert jul["cc"] == pytest.approx((2000.0 + 100.0) * fs + 500.0 * fc)
    assert jul["ps"] == date(2026, 6, 1) and jul["pc"] == date(2026, 6, 1)
    assert ix == 0                                       # jul/ago no superan el 3 %
    assert set(m for (_, m, _) in f) == {7, 8}           # solo hay índices hasta ago-2026
    assert any("sin fecha de índice" in a for a in avisos)


def test_inicio_con_fecha_de_indice_del_acto_de_aprobacion():
    f, _, avisos = _filas(DANE, aprob={2026: (2026, 3)})
    jul = f[(2026, 7, "acueducto")]
    assert jul["cf"] == pytest.approx(1000.0 * 143.80 / 140.09)
    assert jul["ps"] == date(2026, 3, 1)
    assert not avisos


def test_gatillo_3_por_ciento_por_canasta():
    ipc = {(2025, 12): (100.0, 100.0), (2026, 6): (100.0, 100.0),
           (2026, 7): (101.0, 102.0), (2026, 8): (103.5, 102.9), (2026, 9): (104.0, 103.1)}
    f, ix, _ = _filas(ipc)
    ago, sep = f[(2026, 8, "acueducto")], f[(2026, 9, "acueducto")]
    assert ago["ixc"] and not ago["ixs"]                 # IPC +3,5 % → indexa CMI; IPCs +2,9 % no
    assert ago["pc"] == date(2026, 8, 1) and ago["ps"] == date(2026, 6, 1)
    assert sep["ixs"] and not sep["ixc"]                 # IPCs +3,1 % → indexa CMA/CMO/CMICT
    assert sep["cf"] == pytest.approx(1000.0 * 1.031)
    assert sep["cc"] == pytest.approx(2100.0 * 1.031 + 500.0 * 1.035)
    assert ix == 2


def test_continuidad_y_reanclaje_del_anio_1():
    ipc = {(2025, 12): (100.0, 100.0), (2026, 6): (100.0, 100.0),
           **{(2026, m): (100.0, 100.0) for m in range(7, 13)},
           (2027, 1): (101.0, 101.0), (2027, 2): (101.0, 101.0)}
    # Sin costos del año 1: la tarifa del inicio continúa en 2027.
    f, _, _ = _filas(ipc)
    assert f[(2027, 1, "acueducto")]["cf"] == pytest.approx(1000.0)
    # Con costos del año 1 (precios de dic-2026), sin acto: se actualizan a dic-2026 (último antes de ene).
    bases = {**BASE, "a1": {"acueducto": {"cma": 1200.0, "cmo": 0.0, "cmi": 0.0, "cmict": 0.0}}}
    f, _, _ = _filas(ipc, bases)
    ene = f[(2027, 1, "acueducto")]
    assert ene["cf"] == pytest.approx(1200.0) and ene["ps"] == date(2026, 12, 1)
    # Con acto de aprobación del año 1 a ene-2027: 1200 × 101/100.
    f, _, _ = _filas(ipc, bases, {2027: (2027, 1)})
    assert f[(2027, 2, "acueducto")]["cf"] == pytest.approx(1212.0)


def test_sin_ipc_de_diciembre_no_ancla():
    ipc = {k: v for k, v in DANE.items() if k != (2025, 12)}
    f, _, avisos = _filas(ipc)
    assert not f
    assert any("dic-2025" in a for a in avisos)
