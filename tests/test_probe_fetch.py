"""Pruebas de la sonda del fetch (scripts/probe_fetch.py) y de su workflow manual (.github/workflows/fetch-probe.yml).

Sin red: un yfinance falso cuyas llamadas pasan por una clase YfData falsa (la que la sonda envuelve para contar peticiones)."""
import os
import types

import pandas as pd
import pytest
import yaml

import probe_fetch as pf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF = os.path.join(ROOT, ".github", "workflows", "fetch-probe.yml")


class FakeYfData:
    calls = []
    fail_with = None          # excepción que lanza la próxima petición (para simular un 429)

    def get(self, url, params=None, timeout=30):
        if FakeYfData.fail_with is not None:
            raise FakeYfData.fail_with
        FakeYfData.calls.append((url, dict(params or {})))
        return types.SimpleNamespace(status_code=200)


def _df(n=5, events=False):
    idx = pd.date_range("2026-12-01", periods=n, freq="D", tz="America/New_York")
    d = {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 2.0, "Adj Close": 1.9, "Volume": 10, "Dividends": 0.0, "Stock Splits": 0.0}
    df = pd.DataFrame(d, index=idx)
    if events:
        df.iloc[1, df.columns.get_loc("Dividends")] = 0.25
    return df


def make_fake_yf(tz_cached=None, info=None, empty=()):
    tz_cached = set() if tz_cached is None else tz_cached

    class Ticker:
        def __init__(self, sym):
            self.sym = sym
            self.history_metadata = {}

        def _get(self, url, params=None):
            FakeYfData().get(url, params)

        def history(self, period="1mo", interval="1d", auto_adjust=True, prepost=False):
            if self.sym not in tz_cached:                      # como yfinance: 1.ª vez pide la zona horaria
                self._get("https://query2.finance.yahoo.com/v8/finance/chart/" + self.sym, {"range": "1d", "interval": "1d"})
                tz_cached.add(self.sym)
            self._get("https://query2.finance.yahoo.com/v8/finance/chart/" + self.sym, {"range": period, "interval": interval})
            if self.sym in empty:
                return pd.DataFrame()
            self.history_metadata = {"currency": "USD", "instrumentType": "EQUITY", "regularMarketPrice": 123.456,
                                     "exchangeTimezoneName": "America/New_York", "secretoNoListado": "NO-IMPRIMIR"}
            if interval == "5m":
                idx = pd.date_range("2026-12-10 09:30", periods=4, freq="12h", tz="America/New_York")
                return pd.DataFrame({"Close": 1.0}, index=idx)
            return _df(events=True)

        @property
        def info(self):
            self._get("https://query2.finance.yahoo.com/v10/finance/quoteSummary/" + self.sym, {"crumb": "CRUMB-SECRETA"})
            self._get("https://query2.finance.yahoo.com/v7/finance/quote", {"symbols": self.sym, "crumb": "CRUMB-SECRETA"})
            self._get("https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/" + self.sym, {})
            base = {"quoteType": "EQUITY", "currency": "USD", "financialCurrency": "USD", "marketCap": 3.2e12, "trailingPE": 31.5,
                    "pegRatio": None, "campoRaro": "NO-IMPRIMIR"}
            return dict(base if info is None else info)

        def get_valuation_measures(self, freq="trailing", periods=0):
            self._get("https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/" + self.sym, {})
            return pd.DataFrame({"Current": [2.5e12, float("nan")]}, index=["Market Cap", "PEG Ratio"])

    return types.SimpleNamespace(Ticker=Ticker, __version__="9.9.9")


@pytest.fixture(autouse=True)
def _reset():
    FakeYfData.calls = []
    FakeYfData.fail_with = None
    orig = FakeYfData.get
    yield
    FakeYfData.get = orig


def run(argv, **kw):
    lines = []
    kw.setdefault("yf", make_fake_yf())
    rc = pf.main(argv, yfdata_cls=FakeYfData, sleep=lambda s: None, out=lines.append, **kw)
    return rc, "\n".join(lines)


def test_cuenta_peticiones_y_ahorro_de_cache_tz():
    rc, txt = run(["--symbols", "PRBAAA"])
    assert rc == 0
    assert "(1.ª llamada, caché tz vacía): peticiones HTTP: chart:1d 1, chart:1y 1" in txt
    assert "(2.ª llamada, Ticker nuevo, misma caché): peticiones HTTP: chart:1mo 1" in txt
    assert "info: peticiones HTTP: quote 1, quoteSummary 1, timeseries 1" in txt
    assert "tabla de valoración (trailing): peticiones HTTP: timeseries 1" in txt
    assert "tabla, medidas con valor: Market Cap" in txt and "PEG Ratio" not in txt.split("tabla, medidas con valor:")[1].split("\n")[0]
    assert "intradía: 4 barras, 2 sesiones (fechas) distintas" in txt
    assert "Dividends 1, Stock Splits 0" in txt
    assert "history_metadata, peticiones HTTP extra al leerla: ninguna" in txt
    assert "RESUMEN: 1/1 símbolos con respuesta útil; peticiones HTTP a Yahoo: 8" in txt


def test_solo_lista_blanca_nunca_crumb_ni_url():
    _, txt = run(["--symbols", "PRBAAB"])
    assert "NO-IMPRIMIR" not in txt
    assert "CRUMB" not in txt and "crumb" not in txt
    assert "http" not in txt
    assert "regularMarketPrice=123.5" in txt          # valor de la lista blanca, compacto
    assert "marketCap=3.20T" in txt and "pegRatio=ausente" in txt
    assert "campoRaro" not in txt


def test_info_de_etf_no_pide_tabla():
    yf = make_fake_yf(info={"quoteType": "ETF", "currency": "GBp"})
    _, txt = run(["--symbols", "PRBAAC"], yf=yf)
    assert "tabla de valoración" not in txt
    assert "currency=GBp" in txt


def test_para_limpio_ante_429():
    class RateLimit(Exception):
        pass
    FakeYfData.fail_with = RateLimit("Too Many Requests. Rate limited. Try after a while.")
    rc, txt = run(["--symbols", "PRBAAD,PRBAAE"])
    assert rc == 1
    assert "PARADA: 429 de Yahoo en PRBAAD" in txt
    assert "=== PRBAAE ===" not in txt


def test_tope_de_peticiones(monkeypatch):
    monkeypatch.setattr(pf, "MAX_HTTP", 3)
    rc, txt = run(["--symbols", "PRBAAF,PRBAAG"])
    assert rc == 1
    assert "PARADA: tope de 3 peticiones HTTP alcanzado" in txt
    assert "peticiones HTTP a Yahoo: 3" in txt
    assert len(FakeYfData.calls) == 3


def test_restaura_yfdata_get():
    orig = FakeYfData.get
    run(["--symbols", "PRBAAH"])
    assert FakeYfData.get is orig


def test_sin_respuesta_util_sale_1():
    rc, txt = run(["--symbols", "PRBAAI"], yf=make_fake_yf(info={}, empty={"PRBAAI"}))
    assert rc == 1
    assert "0/1 símbolos" in txt


@pytest.mark.parametrize("bad", ["AAPL;rm", "A B", "$(x)", "..X", ",".join("S%d" % i for i in range(20)), "a/b"])
def test_argumentos_invalidos_salen_2(bad):
    rc, txt = run(["--symbols", bad])
    assert rc == 2
    assert FakeYfData.calls == []


def test_simbolos_por_defecto_y_normalizacion():
    assert pf.parse_symbols("") == list(pf.DEFAULT_SYMBOLS)
    assert pf.parse_symbols(" asml.as , 2330.tw,asml.as,^gspc,EURUSD=X,novo-b.co") == ["ASML.AS", "2330.TW", "^GSPC", "EURUSD=X",
                                                                                        "NOVO-B.CO"]
    assert len(pf.DEFAULT_SYMBOLS) <= pf.MAX_SYMBOLS
    for s in pf.DEFAULT_SYMBOLS:
        assert pf.parse_symbols(s) == [s]


def test_no_escribe_ficheros(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run(["--symbols", "PRBAAJ"])
    assert list(tmp_path.iterdir()) == []


def test_fmt_y_classify():
    assert pf.fmt(None) == "ausente" and pf.fmt(float("nan")) == "no finito" and pf.fmt(1.5e9) == "1.50B"
    assert pf.fmt("<script>x</script>") == "scriptx/script"
    assert pf.classify("https://h/v8/finance/chart/X", {"range": "max"}) == "chart:max"
    assert pf.classify("https://h/v8/finance/chart/X", {"period1": 1}) == "chart:periodo"
    assert pf.classify("https://h/v7/finance/quote", {}) == "quote"


def test_frankfurter_con_respuesta_falsa():
    import io
    import json

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    body = json.dumps({"base": "EUR", "date": "2026-12-11", "rates": {"USD": 1.0523, "GBP": 0.8291}}).encode()
    rc, txt = run(["--symbols", "PRBAAK", "--frankfurter"], opener=lambda req, timeout: R(body))
    assert "frankfurter: fecha 2026-12-11, base EUR; GBP=0.8291, USD=1.052" in txt

    def boom(req, timeout):
        raise OSError("sin red")
    _, txt = run(["--symbols", "PRBAAL", "--frankfurter"], opener=boom)
    assert "frankfurter: excepción OSError" in txt


# ------------------------------------------------------------------------------------------------ workflow
def _wf():
    with open(WF, encoding="utf-8") as f:
        return yaml.load(f, Loader=yaml.BaseLoader)       # BaseLoader: 'on' queda como clave de texto


def test_workflow_solo_manual_y_solo_lectura():
    wf = _wf()
    assert set(wf["on"].keys()) == {"workflow_dispatch"}
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["probe"]
    assert int(job["timeout-minutes"]) <= 15
    text = open(WF, encoding="utf-8").read()
    assert "secrets." not in text and "schedule" not in text and "push" not in text.split("on:")[1].split("permissions")[0]
    assert "upload-artifact" not in text and "git push" not in text


def test_workflow_mismos_sha_y_simbolos_por_env():
    text = open(WF, encoding="utf-8").read()
    ref = open(os.path.join(ROOT, ".github", "workflows", "valuation-probe.yml"), encoding="utf-8").read()
    for line in text.splitlines():
        if "uses:" in line:
            assert line.strip().split("uses:")[1].split("#")[0].strip() in ref
    run_steps = [s.get("run", "") for s in _wf()["jobs"]["probe"]["steps"]]
    assert any("scripts/probe_fetch.py" in r for r in run_steps)
    assert all("${{" not in r for r in run_steps)          # el input llega por env, nunca interpolado en el script
