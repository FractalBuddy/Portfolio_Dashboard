"""Valoración desde `info` (FIXES_VALORACION_DESDE_INFO). Criterio del dueño: los datos de valoración se sacan de Yahoo tal como Yahoo
los sirve; no se calculan ni se derivan. Código REAL de yfinance 1.7.0 (Ticker, Quote y caché lru de verdad; solo la petición HTTP es
falsa, ver yf_tabla_fakes.py). Cada test afirma también lo que NO debe pasar."""
import pytest
import yfinance as yf
from yfinance.data import YfData

import fetch_market_data as fm
import yf_tabla_fakes as F

VAL_KEYS = ("market_cap", "enterprise_value", "pe_trailing", "pe_forward", "ev_ebitda", "peg", "ps", "pb", "ev_revenue")


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fm, "_YF_429_CONSECUTIVE", 0)
    monkeypatch.setattr(fm, "_YF_429_TOTAL", 0)
    monkeypatch.setattr(fm, "_YF_ABANDONED", False)
    monkeypatch.setattr(fm, "_VAL_DIAG_DONE", False, raising=False)
    monkeypatch.setattr(fm, "_LAST_VALUATION", dict(fm._LAST_VALUATION))
    antes = yf.config.debug.hide_exceptions
    yf.config.debug.hide_exceptions = True
    yield
    YfData.cache_get.cache_clear()
    yf.config.debug.hide_exceptions = antes


def _val(p):
    return {k: p[k] for k in VAL_KEYS if k in p}


def _perfil(monkeypatch, tabla, info):
    mundo = F.instalar(monkeypatch, fm, tabla if isinstance(tabla, list) else [tabla], info)
    return fm.fetch_stock_profile("SYN"), mundo


# ============================================================ Punto 1: misma moneda -> lo que sirve info, tal cual
def test_P1_aapl_misma_moneda_publica_lo_de_info(monkeypatch):
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", F.INFO_AAPL)
    v = _val(p)
    # info, tal cual (sonda del 12-12-2026)
    assert v["pe_trailing"] == 37.71 and v["pe_forward"] == 32.03
    assert v["enterprise_value"] == 5_000_000_000_000 and v["market_cap"] == 4_920_000_000_000
    assert v["ev_ebitda"] == 29.15                       # el de info, NO el 28,70 (sintético) de la tabla
    # info no trae EV/Revenue y la tabla sí: el de la tabla tal cual
    assert v["ev_revenue"] == 13.30
    # NO: nada que info no traiga ni la tabla tenga (PEG, P/S, P/B): «—»
    for k in ("peg", "ps", "pb"):
        assert k not in v, k
    assert p["cap_currency"] == "USD"


def test_P1_banco_sin_ebitda_queda_sin_ev_ebitda(monkeypatch):
    p, _ = _perfil(monkeypatch, "banco_tabla_200", F.INFO_BANCO)
    v = _val(p)
    assert v == {"market_cap": 121_000_000_000, "pe_trailing": 9.53, "pe_forward": 8.70, "pb": 1.21, "ps": 2.05}
    # NO: ni EV/EBITDA (ni info ni la tabla lo traen), ni el P/B 1,15 de la tabla (info sí lo trae), ni un EV inventado
    assert "ev_ebitda" not in v and "enterprise_value" not in v and "ebitda" not in p


def test_P1_empresa_con_perdidas_sin_pe(monkeypatch):
    p, _ = _perfil(monkeypatch, "perdidas_tabla_200", F.INFO_PERDIDAS)
    v = _val(p)
    assert v == {"market_cap": 20_000_000_000, "enterprise_value": 22_000_000_000, "ps": 3.10, "ev_revenue": 3.40}
    # NO: ni P/E (ni de info ni de la tabla ni precio/BPA), ni forward, ni EV/EBITDA (EBITDA negativo y sin dato)
    for k in ("pe_trailing", "pe_forward", "ev_ebitda", "peg", "pb"):
        assert k not in v, k


def test_P1_ev_fuera_de_banda_no_se_publica_ni_sus_razones(monkeypatch, capsys):
    info = dict(F.INFO_AAPL, enterpriseValue=4.92e12 * 5, enterpriseToRevenue=40.0)   # EV 5x la capitalización
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    err = capsys.readouterr().err
    v = _val(p)
    assert v["pe_trailing"] == 37.71 and v["market_cap"] == 4_920_000_000_000
    # NO: ni el EV fuera de banda, ni las razones de info calculadas con él; tampoco se rellenan desde la tabla
    for k in ("enterprise_value", "ev_ebitda", "ev_revenue"):
        assert k not in v, k
    assert any("SYN" in ln and "no es creíble" in ln for ln in err.splitlines()), err


# ============================================================ Punto 1 (B): ADR (monedas distintas) -> nada de info salvo la capitalización
def test_P1B_asml_no_publica_lo_incoherente_de_info(monkeypatch, capsys):
    p, _ = _perfil(monkeypatch, "asml_tabla_200", F.INFO_ASML)
    err = capsys.readouterr().err
    v = _val(p)
    assert v == {"market_cap": 506_100_000_000, "ev_ebitda": 29.13, "ev_revenue": 12.15}
    # control negativo: ni el EV de 26,53T, ni el P/B 1127,50, ni el P/E 32,41 (= 1313,11 USD / 40,52 EUR), ni las razones de info
    assert p.get("enterprise_value") != 26_530_000_000_000 and "enterprise_value" not in p
    assert p.get("pb") != 1127.5 and p.get("pe_trailing") != 32.41 and p.get("ev_ebitda") != 1639.56 and p.get("ev_revenue") != 672.09
    assert p["cap_currency"] == "USD"
    assert any("valoración SYN: monedas distintas (cotiza en USD, reporta en EUR)" in ln for ln in err.splitlines()), err


def test_P1B_ninguna_medida_de_un_adr_sale_de_info_salvo_la_capitalizacion(monkeypatch):
    """Cada medida de info lleva un valor marcado (único, imposible en la tabla): si alguno se publica, sale de info."""
    marcado = dict(F.INFO_ASML, trailingPE=11.11, forwardPE=22.22, pegRatio=3.33, priceToSalesTrailing12Months=4.44,
                   priceToBook=5.55, enterpriseToEbitda=6.66, enterpriseToRevenue=7.77, enterpriseValue=6.0e11)  # EV en banda a propósito
    for tabla in ("asml_tabla_200", "vacio_200", "ok_200", "timeout"):
        p, _ = _perfil(monkeypatch, tabla, marcado)
        assert {11.11, 22.22, 3.33, 4.44, 5.55, 6.66, 7.77, 600_000_000_000}.isdisjoint(_val(p).values()), (tabla, _val(p))
        assert set(_val(p)) <= {"market_cap", "ev_ebitda", "ev_revenue"}, (tabla, _val(p))   # tampoco P/E ni EV de la tabla
        assert p["market_cap"] == 506_100_000_000                                          # la capitalización, la de info


def test_P1B_adr_con_tabla_sin_razones_queda_solo_con_la_capitalizacion(monkeypatch):
    p, _ = _perfil(monkeypatch, "vacio_200", F.INFO_ASML)
    assert _val(p) == {"market_cap": 506_100_000_000}


def test_P1B_adr_con_ev_de_la_tabla_absurdo_no_publica_sus_razones(monkeypatch, capsys):
    p, _ = _perfil(monkeypatch, "sin_cap_ev_absurdo_200", dict(F.INFO_ASML, marketCap=2.318e12))
    assert _val(p) == {"market_cap": 2_318_000_000_000}
    assert "EV de la tabla (54.8x la capitalización) no es creíble" in capsys.readouterr().err


def test_P1B_peniques_no_son_libras(monkeypatch):
    """«GBp» (precio en peniques) frente a «GBP» (estados en libras): unidades distintas -> se trata como monedas distintas."""
    info = dict(F.INFO_AAPL, currency="GBp", financialCurrency="GBP")
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    assert _val(p) == {"market_cap": 4_920_000_000_000, "ev_ebitda": 28.70, "ev_revenue": 13.30}
