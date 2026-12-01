# -*- coding: utf-8 -*-
"""Pruebas del factor de actualización del VI_AO (bcr_service._fa_ao) con una tabla de IPC simulada.
No usan base de datos.  Correr:  python -m pytest test_fa_ao.py
"""
import pytest

import bcr_service as bcr

IPC = {(2025, 12): 152.27, (2022, 2): 115.11, (2019, 12): 103.80, (2026, 4): 158.17}


class _Res:
    def __init__(self, v):
        self.v = v

    def scalar(self):
        return self.v


class _Conn:
    """Responde las consultas de ipc_dic (mes 12 fijo en el SQL) e ipc_mes (parámetro :m)."""
    def execute(self, _sql, params):
        return _Res(IPC.get((params["a"], params.get("m", 12))))


def test_mes_cargado_usa_el_ipc_de_ese_mes():
    fa, ym = bcr._fa_ao(_Conn(), "2022-02-15")
    assert ym == (2022, 2)
    assert fa == pytest.approx(152.27 / 115.11)
    assert bcr._mes_txt(ym) == "feb-22"
    assert bcr._fa_ao(_Conn(), "2022-02") == (fa, (2022, 2))          # AAAA-MM


def test_mes_sin_cargar_usa_diciembre_de_respaldo():
    fa, ym = bcr._fa_ao(_Conn(), "2019-07-01")
    assert ym == (2019, 12)
    assert fa == pytest.approx(152.27 / 103.80)


def test_fecha_de_2026_da_factor_menor_que_1():
    fa, ym = bcr._fa_ao(_Conn(), "2026-04-30")                       # p. ej. activo 47507 de amb
    assert ym == (2026, 4)
    assert fa == pytest.approx(152.27 / 158.17) and fa < 1


def test_sin_ipc_dice_que_mes_falta():
    assert bcr._fa_ao(_Conn(), "2018-03-01") == (None, (2018, 3))
    assert bcr._fa_ao(_Conn(), "abc") == (None, None)
