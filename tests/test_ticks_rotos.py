"""Mínimos y máximos rotos (peniques/libras) y ticks rotos de divisas, con las cifras publicadas de verdad."""
import pytest

import feed_v2_common as c
from v2_world import NOW, gen, install_world, jl, mk


def bar(d, o, h, lo, cl):
    return {"d": d, "o": o, "h": h, "l": lo, "c": cl, "v": 1}


def clean(prev_c, mid, next_c, **kw):
    bars = [bar("2019-01-01", prev_c, prev_c, prev_c, prev_c), bar("2019-01-02", *mid), bar("2019-01-03", next_c, next_c, next_c, next_c)]
    out, bad = c.clean_ticks(bars, **kw)
    return out[1] if len(out) == 3 else None, bad


@pytest.mark.parametrize("prev_c,mid,next_c,want", [
    (2239.0, (2249.0, 2289.5, 26.088, 2281.5), 2303.0, (2249.0, 2289.5, 2249.0, 2281.5)),     # SHEL.L 2019-10-22
    (263.0, (263.15, 508.7, 260.95, 262.35), 259.4, (263.15, 263.15, 260.95, 262.35)),        # BP.L 2020-12-29
    (66.47, (10.99, 66.98, 10.99, 66.82), 66.01, (66.82, 66.98, 66.82, 66.82)),               # J36.SI 2019-01-24 (apertura y mínimo)
])
def test_mecha_rota_en_accion(prev_c, mid, next_c, want):
    got, bad = clean(prev_c, mid, next_c)
    assert (got["o"], got["h"], got["l"], got["c"]) == want and not bad


@pytest.mark.parametrize("prev_c,mid,next_c", [
    (15.66, (16.60, 18.35, 16.59, 16.61), 13.48),          # USDTRY 2021-12-20: crisis real, los cierres vecinos no son parecidos
    (3.13, (3.1357, 3.4052, 3.1311, 3.1334), 3.38),        # USDBRL 2017-05-18: real
    (4.99, (4.9679, 5.459, 4.9602, 4.9602), 5.373),        # USDBRL 2026-10-26: real
])
def test_movimiento_real_de_divisa_no_se_toca(prev_c, mid, next_c):
    got, bad = clean(prev_c, mid, next_c, fx=True)
    assert (got["o"], got["h"], got["l"], got["c"]) == mid and not bad


def test_mecha_rota_en_divisa():                            # USDINR 2025-05-05
    got, _ = clean(84.6967, (84.5263, 84.5596, 72.967, 84.5263), 84.2208, fx=True)
    assert got["l"] == 84.5263


def test_cierre_roto_de_divisa_se_descarta():               # USDNOK 2020-03-20: cierre 7,74 entre 10,78 y 11,76
    got, bad = clean(10.779, (11.341, 11.679, 7.735, 7.735), 11.76, fx=True)
    assert got is None and bad == ["2019-01-02"]


def test_sin_los_dos_vecinos_no_se_juzga():
    bars = [bar("2019-07-22", 73.69, 83.89, 41.61, 54.38), bar("2019-07-23", 55.9, 55.9, 55.9, 55.9)]     # 688012.SS, estreno
    assert c.clean_ticks(bars) == (bars, [])


REG = [mk("SWDA.L", "subunit", "GBp")]
BAD_DAY = "2019-10-11"


def test_anio_cerrado_solo_se_corrige_con_allow_regression(tmp_path, monkeypatch):
    w = install_world(monkeypatch)
    w.decl["SWDA.L"] = REG[0]

    def wick(df):
        hit = df.index.strftime("%Y-%m-%d") == BAD_DAY
        df.loc[hit, "Low"] = 0.5
        return df
    w.mutate["SWDA.L"] = wick
    real = c.clean_ticks
    monkeypatch.setattr(c, "clean_ticks", lambda bars, fx=False: (bars, []))        # sitio publicado antes del arreglo: el mínimo roto está dentro
    first, _ = gen(tmp_path, "a", registry=REG)
    monkeypatch.setattr(c, "clean_ticks", real)
    low = lambda out: (lambda d: d["l"][d["d"].index(BAD_DAY)])(jl(out, "s/SWDA.L/d/2019.json"))   # noqa: E731
    assert low(first) == 0.5
    normal, _ = gen(tmp_path, "b", prev=first, registry=REG, force_all=True)
    assert low(normal) == 0.5
    fixed, run = gen(tmp_path, "c", prev=first, registry=REG, force_all=True, allow_regression=True)
    assert low(fixed) > 1 and not run.held


def test_anio_en_curso_se_corrige_en_un_run_normal(tmp_path, monkeypatch):
    w = install_world(monkeypatch)
    w.decl["SWDA.L"] = REG[0]

    def wick(df):
        df.loc[df.index.strftime("%Y-%m-%d") == "2026-10-20", "Low"] = 0.5
        return df
    w.mutate["SWDA.L"] = wick
    out, _ = gen(tmp_path, "a", registry=REG, now=NOW)
    doc = jl(out, "s/SWDA.L/d/2026.json")
    assert doc["l"][doc["d"].index("2026-10-20")] > 1
