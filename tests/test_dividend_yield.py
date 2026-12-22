"""stats.dividend_yield de s/<SYM>/p.json: el `dividendYield` de Yahoo tal cual, en %, sin calcular, escalar, redondear ni rellenar. Sin red."""
import json

import pytest

import fetch_market_data as fm
import profile_v2 as pf
import sanity_check_v2 as sc
from test_impl2_profiles import INFO, doc_for, problems
from v2_world import REG, gen, install_world, jl


def dy(info, *a):
    return doc_for(info, *a).get("stats", {}).get("dividend_yield")


def test_tal_cual_en_porcentaje_y_sin_redondear():
    assert dy(INFO) == 0.52
    assert dy(dict(INFO, dividendYield=0.5234567891)) == 0.5234567891
    assert "dividend_yield" not in doc_for(INFO)["profile"]                       # el de v1 (derivado) sigue sin salir


def test_no_es_el_de_v1_aunque_difieran():
    info = dict(INFO, dividendYield=0.61)                                        # v1 daría 0.52 (tasa / precio)
    assert fm.parse_stock_profile(info)["dividend_yield"] == 0.52
    assert dy(info) == 0.61


def test_ausente_no_aparece_ni_se_rellena_ni_se_deriva():
    info = {k: v for k, v in INFO.items() if k != "dividendYield"}
    assert dy(info) is None                                                       # con tasa y precio: no se deriva
    assert dy(dict(info, trailingAnnualDividendYield=0.005)) is None              # ni se toma de otro campo
    info.pop("dividendRate")
    assert fm.parse_stock_profile(info)["dividend_yield"] == 0.0 and dy(info) is None


def test_un_cero_solo_sale_si_lo_sirve_yahoo():
    info = {k: v for k, v in INFO.items() if k != "dividendRate"}
    doc = doc_for(dict(info, dividendYield=0.0))
    assert doc["stats"]["dividend_yield"] == 0.0 and problems(doc) == []


@pytest.mark.parametrize("bad", [-0.1, 100.01, 1e9, float("nan"), float("inf"), "0.52", True, None], ids=repr)
def test_fuera_de_rango_o_de_tipo_no_aparece_y_lo_demas_sigue(bad):
    info = {k: v for k, v in INFO.items() if k != "dividendRate"}                 # sin tasa: solo decide el rango
    doc = doc_for(dict(info, dividendYield=bad))
    assert "dividend_yield" not in doc["stats"] and doc["stats"]["payoutRatio"] == 0.15 and problems(doc) == []


def test_escala_en_fraccion_no_se_publica_ni_se_corrige():
    assert dy(dict(INFO, dividendYield=0.0052)) is None                           # x100: no cuadra con tasa / precio
    info = {k: v for k, v in INFO.items() if k not in ("dividendRate", "regularMarketPrice")}
    assert dy(dict(info, dividendYield=0.0052)) is None                           # /v7/quote no respondió: es la fracción de summaryDetail


def test_dos_divisas_no_se_contrasta_con_la_tasa():
    assert dy(dict(INFO, financialCurrency="TWD", dividendRate=30.0), "TSM") == 0.52
    assert dy(dict(INFO, currency="GBp", financialCurrency="GBP", dividendRate=0.01), "SWDA.L", "GBp") == 0.52


@pytest.mark.parametrize("value,ok", [(0, True), (0.52, True), (100, True), (-0.01, False), (100.5, False), ("0.52", False)])
def test_validador(value, ok):
    doc = doc_for(INFO)
    doc["stats"]["dividend_yield"] = value
    assert (problems(doc) == []) is ok


def test_rango_del_generador_igual_que_el_del_validador():
    lo, hi = pf.DIVIDEND_YIELD_RANGE
    for v, ok in ((lo, True), (hi, True), (lo - 1e-6, False), (hi + 1e-6, False)):
        d = doc_for(INFO)
        d["stats"]["dividend_yield"] = v
        assert (problems(d) == []) is ok


def test_lo_que_no_es_accion_no_lo_lleva():
    assert "stats" not in doc_for(dict(INFO, quoteType="ETF"), "SWDA.L")


def test_run_completo_valida_y_un_p_json_anterior_sin_el_campo_sigue_siendo_valido(monkeypatch, tmp_path):
    w = install_world(monkeypatch)
    w.infos = {"AAPL": {k: v for k, v in INFO.items() if k != "dividendYield"}}
    a, _ = gen(tmp_path, "a")
    assert "dividend_yield" not in json.dumps(jl(a, "s/AAPL/p.json"))
    w.infos = {"AAPL": dict(INFO)}
    from datetime import timedelta
    from v2_world import NOW
    b, _ = gen(tmp_path, "b", prev=a, now=NOW + timedelta(hours=1))               # no toca: se conserva el anterior
    assert jl(b, "s/AAPL/p.json") == jl(a, "s/AAPL/p.json")
    d, _ = gen(tmp_path, "d", prev=b, now=NOW + timedelta(days=7))
    assert jl(d, "s/AAPL/p.json")["stats"]["dividend_yield"] == 0.52
    assert sc.check_site(str(b / "v2"), REG, None, today=NOW.date())[0] == []
