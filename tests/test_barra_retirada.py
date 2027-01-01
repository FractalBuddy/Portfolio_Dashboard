"""Barras que Yahoo publica y luego retira (festivo de Londres del 2026-12-28 en SWDA.L, CSPX.L, EIMI.L e ISF.L).

Visto en Yahoo: el día retirado no viene de ninguna forma; un día real que Yahoo deja en blanco (2026-12-18) viene como fila sin precios
(`keepna=True`). Solo lo primero se quita. Sin calendario de festivos."""
import pandas as pd
import pytest

import fetch_market_data as fm
from v2_world import gen, install_world, jl, mk

REG = [mk("SWDA.L", "subunit", "GBp")]
DAY = "2026-10-20"


@pytest.fixture
def world(monkeypatch):
    w = install_world(monkeypatch)
    w.decl["SWDA.L"] = REG[0]
    return w


def without(*days, blank=()):
    """Yahoo ya no trae `days`; los de `blank` los trae como fila vacía (yf_history los anota en attrs["null_days"])."""
    def f(df):
        out = df[~df.index.strftime("%Y-%m-%d").isin(days + tuple(blank))]
        out.attrs["null_days"] = list(blank)
        return out
    return f


def two_runs(tmp_path, world, mutate):
    first, _ = gen(tmp_path, "a", registry=REG)
    assert DAY in jl(first, "s/SWDA.L/d/2026.json")["d"]
    world.mutate["SWDA.L"] = mutate
    second, _ = gen(tmp_path, "b", prev=first, registry=REG, force_all=True)
    return jl(second, "s/SWDA.L/d/2026.json")["d"]


def test_barra_retirada_por_yahoo_se_quita(tmp_path, world):
    assert DAY not in two_runs(tmp_path, world, without(DAY))


def test_dia_en_blanco_se_conserva(tmp_path, world):
    assert DAY in two_runs(tmp_path, world, without(blank=(DAY,)))


def test_descarga_con_muchos_huecos_no_borra_nada(tmp_path, world):
    days = ("2026-10-19", DAY, "2026-10-21")
    assert set(days) <= set(two_runs(tmp_path, world, without(*days)))


def test_sin_informacion_de_filas_vacias_no_se_borra(tmp_path, world):
    assert DAY in two_runs(tmp_path, world, lambda df: df[df.index.strftime("%Y-%m-%d") != DAY])


def test_yf_history_anota_las_filas_sin_precio(monkeypatch):
    seen = {}

    class T:
        def __init__(self, s):
            pass
        history_metadata = {"currency": "GBp"}

        def history(self, **kw):
            seen.update(kw)
            nan = float("nan")
            return pd.DataFrame({"Open": [1, nan, 1], "High": [1, nan, 1], "Low": [1, nan, 1], "Close": [1, nan, 1], "Volume": [5, 0, 5]},
                                index=pd.DatetimeIndex(["2026-12-17", "2026-12-18", "2026-12-21"]))
    monkeypatch.setattr(fm.yf, "Ticker", T)
    monkeypatch.setattr(fm, "_DEADLINE", 1e12)
    monkeypatch.setattr(fm, "_yf_pace", lambda: None)
    df = fm.yf_history("SWDA.L", period="1mo", keepna=True)
    assert seen["keepna"] is True and len(df) == 2 and df.attrs["null_days"] == ["2026-12-18"]


def test_un_indice_no_pierde_dias(tmp_path, world):
    # Yahoo dejó de traer el 24-12-2026 de ^STOXX y ^STOXX50E, que sí fue sesión (media jornada): en índices no se quita nada.
    reg = [mk("^STOXX", "points", "EUR")]
    world.decl["^STOXX"] = reg[0]
    first, _ = gen(tmp_path, "a", registry=reg)
    assert DAY in jl(first, "s/^STOXX/d/2026.json")["d"]
    world.mutate["^STOXX"] = without(DAY)
    second, _ = gen(tmp_path, "b", prev=first, registry=reg, force_all=True)
    assert DAY in jl(second, "s/^STOXX/d/2026.json")["d"]
