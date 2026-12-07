"""D-01 / D-01b / D-09: tabla de valoración con el código REAL de yfinance 1.7.0 (Ticker, Quote y caché lru de verdad; solo la petición
HTTP es falsa, ver yf_tabla_fakes.py). Cada test afirma también lo que NO debe pasar."""
import re

import pytest
import yfinance as yf
from yfinance.data import YfData

import fetch_market_data as fm
import yf_tabla_fakes as F

INFO = {"marketCap": 2318000000000, "enterpriseValue": 2200000000000, "trailingPE": 32.48, "forwardPE": 20.31,
        "enterpriseToEbitda": 12.0, "currency": "USD", "financialCurrency": "USD", "sector": "Technology", "beta": 1.24}


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fm, "_YF_429_CONSECUTIVE", 0)
    monkeypatch.setattr(fm, "_YF_429_TOTAL", 0)
    monkeypatch.setattr(fm, "_YF_ABANDONED", False)
    monkeypatch.setattr(fm, "_VAL_DIAG_DONE", False, raising=False)
    yield
    YfData.cache_get.cache_clear()
    assert yf.config.debug.hide_exceptions is True      # nunca se queda cambiada la configuración global de yfinance


def _lineas_tabla(err, symbol="SYN"):
    return [ln for ln in err.splitlines() if ("tabla de valoración %s:" % symbol) in ln]


# ============================================================ Punto 1: motivo por símbolo en clase cerrada
@pytest.mark.parametrize("esc, motivo", [
    ("vacio_200", "vacía"),
    ("crumb_401_json", "vacía"),
    ("sin_marketcap_200", "sin Market Cap"),
    ("sin_nucleo_200", "sin medida núcleo"),
    ("html_200", "excepción:JSONDecodeError"),
    ("timeout", "excepción:TimeoutError"),
    ("429", "excepción:YFRateLimitError"),
])
def test_P1_una_linea_por_simbolo_con_el_motivo(monkeypatch, capsys, esc, motivo):
    F.instalar(monkeypatch, fm, [esc], INFO)
    p = fm.fetch_stock_profile("SYN")
    err = capsys.readouterr().err
    lineas = _lineas_tabla(err)
    assert len(lineas) == 1, err                                    # UNA línea por símbolo, no una por intento
    assert motivo in lineas[0]
    assert p["_valuation"] is False and p["market_cap"] == 2318000000000   # se publica lo de info
    # NO: ni cuerpo de la respuesta ni el mensaje que yfinance tragaba ni la línea vieja por intento
    for prohibido in ("consent", "Expecting value", "Failed to fetch valuation", "Unauthorized", "valuation table attempt"):
        assert prohibido not in err


def test_P1_motivos_son_clase_cerrada():
    assert fm._valuation_reason(None, {}) == "vacía"
    import pandas as pd
    assert fm._valuation_reason(pd.DataFrame(), {}) == "vacía"
    assert fm._valuation_reason(pd.DataFrame({"Current": [1.0]}, index=["Market Cap"]), {}) == "sin Market Cap"
    assert fm._valuation_reason(pd.DataFrame({"Current": [1.0]}, index=["Market Cap"]), {"market_cap": 1}) == "sin medida núcleo"
    assert fm._valuation_reason(pd.DataFrame({"Current": [1.0]}, index=["Market Cap"]), {"market_cap": 1, "pe_forward": 3}) is None


def test_P1_tabla_buena_no_imprime_motivo(monkeypatch, capsys):
    F.instalar(monkeypatch, fm, ["ok_200"], INFO)
    p = fm.fetch_stock_profile("SYN")
    assert p["_valuation"] is True and p["market_cap"] == 2010000000000
    assert _lineas_tabla(capsys.readouterr().err) == []


def test_P1_hide_exceptions_se_restaura_aunque_falle(monkeypatch):
    F.instalar(monkeypatch, fm, ["timeout"], INFO)
    fm.fetch_stock_profile("SYN")
    assert yf.config.debug.hide_exceptions is True
    # control: dentro de la llamada sí está a False (si no, la excepción no llegaría y el motivo sería «vacía»)
    visto = []
    real = F.Mundo.get

    def espia(self, *a, **k):
        visto.append(yf.config.debug.hide_exceptions)
        return real(self, *a, **k)
    monkeypatch.setattr(F.Mundo, "get", espia)
    F.instalar(monkeypatch, fm, ["ok_200"], INFO)
    fm.fetch_stock_profile("SYN")
    assert visto and all(v is False for v in visto)
    assert yf.config.debug.hide_exceptions is True


def _diag(out_err):
    return [ln for ln in out_err.splitlines() if "diagnóstico" in ln and "tabla de valoración" in ln]


def test_P1_diagnostico_una_vez_por_run_sin_valores_ni_peticion_extra(monkeypatch, capsys):
    mundo = F.instalar(monkeypatch, fm, ["ok_200"], INFO)
    fm.attach_profiles([{"symbol": "A"}, {"symbol": "B"}, {"symbol": "C"}], {})
    cap = capsys.readouterr()
    todo = cap.out + cap.err
    d = _diag(todo)
    assert len(d) == 1, todo                                         # una vez por run, no por símbolo
    assert "A" in d[0] and "HTTP 200" in d[0] and "['timeseries']" in d[0] and "caché: sí" in d[0]
    assert mundo.peticiones_tabla == 3                               # leer la caché no hace ninguna petición más
    # NO: ni valores, ni crumb, ni cookies, ni cabeceras
    for prohibido in ("2010000000000", "2.01e+12", "33.67", "crumb", "cookie", "Cookie", "User-Agent", "asOfDate", "reportedValue"):
        assert prohibido not in d[0]


def test_P1_diagnostico_de_un_401_con_cuerpo_json(monkeypatch, capsys):
    F.instalar(monkeypatch, fm, ["crumb_401_json"], INFO)
    fm.attach_profiles([{"symbol": "A"}], {})
    d = _diag(capsys.readouterr().err + "")
    assert len(d) == 1 and "HTTP 401" in d[0] and "['finance']" in d[0] and "Unauthorized" not in d[0]


def test_P1_diagnostico_si_la_primera_tabla_lanza(monkeypatch, capsys):
    mundo = F.instalar(monkeypatch, fm, ["timeout"], INFO)
    fm.attach_profiles([{"symbol": "A"}, {"symbol": "B"}], {})
    cap = capsys.readouterr()
    d = _diag(cap.out + cap.err)
    assert len(d) == 1 and "sin respuesta" in d[0] and "excepción:TimeoutError" in d[0]
    # 2 símbolos x 2 intentos (una excepción no se guarda en caché): ninguna petición extra por el diagnóstico
    assert mundo.peticiones_tabla == 4


def test_P1_diagnostico_con_cuerpo_no_json_lee_la_cache(monkeypatch, capsys):
    mundo = F.instalar(monkeypatch, fm, ["html_200", "ok_200"], INFO)
    fm.attach_profiles([{"symbol": "A"}], {})
    cap = capsys.readouterr()
    d = _diag(cap.out + cap.err)
    assert len(d) == 1 and "HTTP 200" in d[0] and "no JSON" in d[0] and "html" not in d[0].lower()
    assert mundo.peticiones_tabla <= 2


def test_P1_resumen_de_run(monkeypatch, capsys):
    tabla = {"A": "ok_200", "B": "vacio_200", "C": "sin_marketcap_200", "D": "sin_nucleo_200", "E": "timeout"}
    mundo = F.instalar(monkeypatch, fm, ["ok_200"], INFO)
    real = F.Mundo.get

    def por_simbolo(self, yfd, url, params=None, timeout=30):
        if F.TABLA_URL in url:
            sym = url.rsplit("/", 1)[-1]
            self.tabla = [tabla[sym]]
            self.peticiones_tabla = 0
        return real(self, yfd, url, params, timeout)
    monkeypatch.setattr(YfData, "get", lambda yfd, url, params=None, timeout=30: por_simbolo(mundo, yfd, url, params, timeout))
    fm.attach_profiles([{"symbol": s} for s in "ABCDE"], {})
    out = capsys.readouterr().out
    res = [ln for ln in out.splitlines() if re.search(r"^\s*tabla: \d+/\d+", ln)]
    assert res == ["  tabla: 1/5 (vacías 1, sin cap 1, sin núcleo 1, excepciones 1)"], out
