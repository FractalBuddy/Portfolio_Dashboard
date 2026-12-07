"""D-01c: la tabla de valoración llega sin «Market Cap» (log del 2026-12-07: 0/30, «sin cap 30»). Código REAL de yfinance 1.7.0 (Ticker,
Quote y caché lru de verdad; solo la petición HTTP es falsa, ver yf_tabla_fakes.py). Cada test afirma también lo que NO debe pasar."""
import re

import numpy as np
import pandas as pd
import pytest
import yfinance as yf
from yfinance.data import YfData

import fetch_market_data as fm
import yf_tabla_fakes as F

# info: capitalización 2.318e12, EV 2.2e12, P/E 32.48, forward 20.31, EV/EBITDA 12.0
INFO = {"marketCap": 2318000000000, "enterpriseValue": 2200000000000, "trailingPE": 32.48, "forwardPE": 20.31,
        "enterpriseToEbitda": 12.0, "currency": "USD", "financialCurrency": "USD", "sector": "Technology", "beta": 1.24}


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fm, "_YF_429_CONSECUTIVE", 0)
    monkeypatch.setattr(fm, "_YF_429_TOTAL", 0)
    monkeypatch.setattr(fm, "_YF_ABANDONED", False)
    monkeypatch.setattr(fm, "_VAL_DIAG_DONE", False, raising=False)
    antes = yf.config.debug.hide_exceptions
    yf.config.debug.hide_exceptions = True
    yield
    YfData.cache_get.cache_clear()
    yf.config.debug.hide_exceptions = antes


def _por_simbolo(monkeypatch, tabla):
    """Escenario distinto por símbolo (símbolo -> escenario). Devuelve el mundo (cuenta peticiones reales a la tabla)."""
    mundo = F.instalar(monkeypatch, fm, ["ok_200"], INFO)
    real = F.Mundo.get
    total = [0]

    def get(yfd, url, params=None, timeout=30):
        if F.TABLA_URL in url:
            total[0] += 1
            mundo.tabla = [tabla[url.rsplit("/", 1)[-1]]]
            mundo.peticiones_tabla = 0
        return real(mundo, yfd, url, params, timeout)
    monkeypatch.setattr(YfData, "get", get)
    return total


def _medidas(texto):
    return [ln for ln in texto.splitlines() if "medidas (1 por run" in ln]


# ============================================================ Punto 1: diagnóstico por medida (nombres y sí/no, jamás cifras)
def test_P1_presencia_por_medida_es_pura_y_solo_mira_current():
    df = pd.DataFrame({"Current": [np.nan, 1.93e12, 33.67, np.inf, None, 16.8, 11.6, 13.8, 18.2],
                       "12/5/2026": [2.0e12] * 9},
                      index=["Market Cap", "Enterprise Value", "Trailing P/E", "Forward P/E", "PEG Ratio (5yr expected)",
                             "Price/Sales", "Price/Book", "Enterprise Value/Revenue", "Enterprise Value/EBITDA"])
    con = fm._valuation_present(df)
    assert con == ("enterprise_value", "pe_trailing", "ev_ebitda", "ps", "pb", "ev_revenue")   # orden fijo de _VALUATION_LABELS
    # NO: ni la capitalización (NaN en Current aunque la columna de fecha tenga valor), ni inf, ni None
    assert "market_cap" not in con and "pe_forward" not in con and "peg" not in con
    for raro in (None, pd.DataFrame(), pd.DataFrame({"Otra": [1.0]}, index=["Market Cap"]), "x"):
        assert fm._valuation_present(raro) == ()


def test_P1_linea_de_medidas_una_vez_por_run_con_el_simbolo_del_diagnostico(monkeypatch, capsys):
    _por_simbolo(monkeypatch, {"A": "sin_cap_9_series_200", "B": "ok_200", "C": "sin_cap_ps_pb_200"})
    fm.attach_profiles([{"symbol": s} for s in "ABC"], {})
    cap = capsys.readouterr()
    m = _medidas(cap.out + cap.err)
    assert len(m) == 1, cap.err                                         # una vez por run, NO una por símbolo
    assert "(1 por run, A)" in m[0]                                     # el mismo símbolo que el diagnóstico HTTP
    diag = [ln for ln in cap.err.splitlines() if "diagnóstico, 1 por run, A" in ln]
    assert len(diag) == 1
    assert re.search(r"con valor: Enterprise Value, Trailing P/E, Forward P/E, Enterprise Value/EBITDA, PEG Ratio \(5yr expected\), "
                     r"Price/Sales, Price/Book, Enterprise Value/Revenue; sin valor: Market Cap$", m[0]), m[0]
    # NO: ninguna cifra (ni las de la tabla ni las de info)
    assert not re.search(r"\d", m[0].split("1 por run, A)")[1].replace("(5yr expected)", "")), m[0]


def test_P1_linea_de_medidas_si_la_tabla_lanza(monkeypatch, capsys):
    F.instalar(monkeypatch, fm, ["timeout"], INFO)
    fm.attach_profiles([{"symbol": "A"}], {})
    m = _medidas(capsys.readouterr().err)
    assert len(m) == 1 and "sin tabla" in m[0] and "con valor" not in m[0]


def test_P1_diagnostico_de_medidas_no_hace_peticiones(monkeypatch, capsys):
    total = _por_simbolo(monkeypatch, {"A": "ok_200", "B": "ok_200"})
    fm.attach_profiles([{"symbol": "A"}, {"symbol": "B"}], {})
    assert total[0] == 2                                                # 1 por símbolo: el diagnóstico usa el DataFrame que ya hay
    assert len(_medidas(capsys.readouterr().err)) == 1


def test_P1_resumen_de_run_por_medida(monkeypatch, capsys):
    _por_simbolo(monkeypatch, {"A": "ok_200", "B": "sin_cap_9_series_200", "C": "sin_cap_ps_pb_200", "D": "vacio_200", "E": "timeout"})
    stocks = fm.attach_profiles([{"symbol": s} for s in "ABCDE"], {})
    out = capsys.readouterr().out
    res = [ln for ln in out.splitlines() if ln.strip().startswith("tabla, medidas con valor")]
    assert res == ["  tabla, medidas con valor: Market Cap 1/5, EV 2/5, P/E 2/5, Forward P/E 2/5, EV/EBITDA 2/5, PEG 2/5, P/S 3/5, "
                   "P/B 3/5, EV/Revenue 2/5"], out
    # NO: el marcador interno no se publica
    assert all("_valuation_measures" not in s for s in stocks)


def test_P1_resumen_cuenta_solo_perfiles_frescos(monkeypatch, capsys):
    # un perfil reutilizado (Yahoo no dio perfil) no pidió la tabla: no cuenta como «con valor» aunque el anterior tuviera tabla
    prev = {"stocks": [{"symbol": "B", "market_cap": 5, "pe_trailing": 3.0, "profile_as_of": fm.datetime.now(fm.timezone.utc).strftime("%Y-%m-%d")}]}
    fm.attach_profiles([{"symbol": "A"}, {"symbol": "B"}], prev,
                       fetch=lambda s: {"market_cap": 7, "_valuation": True, "_valuation_measures": ("market_cap", "pe_trailing")} if s == "A" else {})
    out = capsys.readouterr().out
    res = [ln for ln in out.splitlines() if ln.strip().startswith("tabla, medidas con valor")]
    assert res and "Market Cap 1/2" in res[0] and "P/E 1/2" in res[0] and "EV 0/2" in res[0]
