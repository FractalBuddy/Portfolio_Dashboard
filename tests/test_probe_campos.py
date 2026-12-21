"""Sonda de campos y divisas (scripts/probe_campos.py + .github/workflows/campos-probe.yml): solo diagnóstico, solo lectura.

Sin red: un yfinance falso cuyas peticiones pasan por una clase YfData falsa (la que la sonda envuelve para contar y parar). Datos inventados."""
import os
import types

import pytest
import yaml

import probe_campos as pc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF = os.path.join(ROOT, ".github", "workflows", "campos-probe.yml")
SRC = os.path.join(ROOT, "scripts", "probe_campos.py")
HTTP_PER_INFO = 3                      # Ticker.info = quoteSummary + quote + timeseries (AX-10)


class FakeYfData:
    calls = []
    fail_with = None
    fail_after = None                  # nº de peticiones tras las que lanza fail_with

    def get(self, url, params=None, timeout=30):
        if FakeYfData.fail_with is not None and (FakeYfData.fail_after is None or len(FakeYfData.calls) >= FakeYfData.fail_after):
            raise FakeYfData.fail_with
        FakeYfData.calls.append(url)
        return types.SimpleNamespace(status_code=200)


def base_info(**kw):
    d = {"currency": "USD", "financialCurrency": "USD", "marketCap": 3.0e12, "enterpriseValue": 3.1e12, "currentPrice": 200.0,
         "bookValue": 4.0, "trailingEps": 8.0, "forwardEps": 9.0, "dividendRate": 1.0, "targetMeanPrice": 230.5,
         "fiftyTwoWeekHigh": 260.0, "fiftyTwoWeekLow": 160.0, "sharesOutstanding": 1.5e10, "priceToBook": 50.0, "trailingPE": 25.0,
         "heldPercentInstitutions": 0.62, "sharesShort": 1000000, "shortPercentOfFloat": 0.0071, "floatShares": 1.49e10, "payoutRatio": 0.15,
         "exDividendDate": 1765000000, "52WeekChange": 0.1234567890123, "earningsTimestamp": 1766000000, "earningsTimestampStart": 1766000000,
         "earningsTimestampEnd": 1766003600, "dividendDate": 1765500000, "targetHighPrice": 300.0, "targetLowPrice": 150.0,
         "targetMedianPrice": 232.0, "recommendationKey": "buy", "numberOfAnalystOpinions": 30, "campoRaro": "NO-IMPRIMIR"}
    d.update(kw)
    return d


def make_yf(infos, default=None):
    class Ticker:
        def __init__(self, sym):
            self.sym = sym

        @property
        def info(self):
            for u in ("https://query2.finance.yahoo.com/v10/finance/quoteSummary/", "https://query2.finance.yahoo.com/v7/finance/quote",
                      "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"):
                FakeYfData().get(u + self.sym, {"crumb": "CRUMB-SECRETA"})
            v = infos.get(self.sym, default)
            if isinstance(v, Exception):
                raise v
            return dict(v) if v is not None else {}

    return types.SimpleNamespace(Ticker=Ticker, __version__="9.9.9")


@pytest.fixture(autouse=True)
def _reset():
    FakeYfData.calls, FakeYfData.fail_with, FakeYfData.fail_after = [], None, None
    orig = FakeYfData.get
    yield
    FakeYfData.get = orig


def run(infos=None, default=None, registry=None, **kw):
    lines = []
    yf = make_yf({} if infos is None else infos, default if default is not None else base_info())
    rc = pc.main([], yf=yf, yfdata_cls=FakeYfData, sleep=lambda s: None, out=lines.append, registry_symbols=registry, **kw)
    return rc, "\n".join(lines)


# ------------------------------------------------------------------------------------------------ formato y valores tal cual
def test_salida_q3_q4_q7_con_valores_tal_cual():
    rc, txt = run()
    assert rc == 0
    for head in ("--- Q3:", "--- Q4:", "--- Q7:"):
        assert head in txt
    assert "AZN.L: currency=USD, financialCurrency=USD, marketCap=3000000000000, enterpriseValue=3100000000000, currentPrice=200" in txt
    assert "52WeekChange=0.1234567890123" in txt                     # sin redondear
    assert "recommendationKey=buy" in txt and "numberOfAnalystOpinions=30" in txt
    assert "RESUMEN: 16/16 símbolos con datos; peticiones HTTP a Yahoo: 48 (" in txt


def test_nunca_crumb_url_ni_campos_fuera_de_lista():
    _, txt = run()
    assert "NO-IMPRIMIR" not in txt and "campoRaro" not in txt
    assert "CRUMB" not in txt and "crumb" not in txt and "http" not in txt


def test_subunidad_marketcap_en_libras_se_distingue_de_peniques():
    en_libras = base_info(currency="GBp", financialCurrency="GBP", marketCap=1.5e10 * 200.0 / 100)   # precio en peniques, cap en libras
    en_peniques = base_info(currency="GBp", financialCurrency="GBP", marketCap=1.5e10 * 200.0)
    _, a = run({"AZN.L": en_libras})
    _, b = run({"AZN.L": en_peniques})
    assert "AZN.L:" in a and "= 0.01 -> ≈0,01" in a.split("AZN.L:")[1].split("ULVR.L:")[0]
    assert "= 1.0 -> ≈1 (misma unidad)" in b.split("AZN.L:")[1].split("ULVR.L:")[0]


def test_adr_book_y_eps_en_otra_divisa_dan_otra_relacion_y_control_da_uno():
    # ADR: precio 100 USD; bookValue en TWD (x32) -> (precio/book)/PB = 1/32
    adr = base_info(currency="USD", financialCurrency="TWD", currentPrice=100.0, bookValue=3200.0, priceToBook=100 / 100.0,
                    trailingEps=3200.0 / 20, trailingPE=100.0 / 5.0)
    _, txt = run({"TSM": adr})
    blk = txt.split("--- Q4:")[1].split("--- Q7:")[0].split("TSM:")[1].split("NVO:")[0]
    assert "cotiza USD, estados TWD (distintas)" in blk
    assert "(precio/bookValue)/priceToBook = 0.03125 -> otra relación" in blk
    ctl = txt.split("--- Q4:")[1].split("--- Q7:")[0].split("AAPL:")[1].split("MSFT:")[0]
    assert "(iguales)" in ctl and "(precio/bookValue)/priceToBook = 1.0 -> ≈1 (misma unidad)" in ctl


def test_resumen_q7_presencia_tipo_rango_y_faltan_en_todos():
    sin_corto = {k: v for k, v in base_info().items() if k not in ("sharesShort", "shortPercentOfFloat")}
    infos = {s: dict(sin_corto) for s in pc.Q7_SYMBOLS}
    infos["TSLA"] = dict(sin_corto, payoutRatio=None, numberOfAnalystOpinions=45)      # sin dividendo: payoutRatio ausente
    infos["KO"] = dict(sin_corto, recommendationKey="hold")
    _, txt = run(infos)
    assert "sharesShort              FALTA en los 8 símbolos" in txt
    assert "faltan en todos: sharesShort, shortPercentOfFloat" in txt
    assert "payoutRatio              presente 7/8, tipos float, rango 0.15 .. 0.15" in txt
    assert "numberOfAnalystOpinions  presente 8/8, tipos int, rango 30 .. 45" in txt
    assert "recommendationKey        presente 8/8, tipos str, valores buy/hold" in txt


# ------------------------------------------------------------------------------------------------ parada, tope y ausentes
def test_para_limpio_ante_el_primer_429_y_enseña_lo_obtenido():
    class RateLimit(Exception):
        pass
    FakeYfData.fail_with = RateLimit("Too Many Requests. Rate limited.")
    FakeYfData.fail_after = 2 * HTTP_PER_INFO                                   # dos símbolos bien y el tercero falla
    rc, txt = run()
    assert rc == 1
    assert "PARADA: 429 de Yahoo en SHEL.L" in txt
    assert "AZN.L: currency=USD" in txt and "ULVR.L: currency=USD" in txt
    assert "SHEL.L: no consultado (parada anterior)" in txt
    assert len(FakeYfData.calls) == 2 * HTTP_PER_INFO                           # ni una petición más tras el 429


def test_tope_de_peticiones(monkeypatch):
    monkeypatch.setattr(pc, "MAX_HTTP", 7)                                      # 2 símbolos (6 peticiones); el 3.º ya no cabe entero
    rc, txt = run()
    assert rc == 1
    assert "PARADA: tope de 7 peticiones HTTP alcanzado" in txt
    assert len(FakeYfData.calls) <= 7


def test_el_plan_completo_cabe_en_el_presupuesto_incluso_con_npn():
    syms, skipped = pc.plan_symbols({"NPN.JO"})
    assert "NPN.JO" in syms and not skipped
    assert len(syms) * HTTP_PER_INFO <= pc.MAX_HTTP <= 80
    syms2, _ = pc.plan_symbols(None)
    assert len(set(syms2)) == len(syms2)


def test_simbolo_ausente_no_rompe_y_se_dice():
    rc, txt = run({"NVS": {}})
    assert rc == 0
    assert "NVS: Yahoo no devolvió datos" in txt
    assert "RESUMEN: 15/16 símbolos con datos" in txt


def test_excepcion_de_un_simbolo_no_para_los_demas():
    rc, txt = run({"ULVR.L": ValueError("boom")})
    assert rc == 0
    assert "ULVR.L: excepción ValueError" in txt and "SHEL.L: currency=USD" in txt


def test_npn_solo_si_esta_en_el_registro():
    _, sin = run(registry={"AZN.L"})
    _, con = run(registry={"NPN.JO"})
    _, ilegible = run(registry=None)
    assert "NPN.JO: no está en registry.json, omitido" in sin and "NPN.JO: currency" not in sin
    assert "NPN.JO: currency=USD" in con
    assert "NPN.JO: no está en registry.json, omitido" in ilegible


def test_todos_ausentes_sale_con_1():
    rc, txt = run(default={})
    assert rc == 1 and "RESUMEN: 0/16 símbolos con datos" in txt


# ------------------------------------------------------------------------------------------------ puras y controles negativos
@pytest.mark.parametrize("v,txt", [(None, "ausente"), (True, "True"), (3, "3"), (2.0e12, "2000000000000"), (0.1 + 0.2, "0.30000000000000004"),
                                   (float("nan"), "no finito"), ("buy|<b>", "buyb"), ("", "ausente"), ([1], "<list>")])
def test_raw(v, txt):
    assert pc.raw(v) == txt


def test_diagnosticos_sin_datos_o_con_datos_invalidos_son_sin_dato():
    assert pc.cap_diagnosis({}) == (None, "sin dato")
    assert pc.cap_diagnosis({"marketCap": 1e9, "sharesOutstanding": 0, "currentPrice": 5}) == (None, "sin dato")
    assert pc.ratio_diagnosis(10, -1, 2) == (None, "sin dato")                 # BPA <= 0: sin factor
    assert pc.ratio_diagnosis(10, 2, None) == (None, "sin dato")
    assert pc.ratio_diagnosis(True, 2, 2) == (None, "sin dato")
    assert pc.cap_diagnosis({"marketCap": 5e9, "sharesOutstanding": 1e9, "regularMarketPrice": 5.0})[1].startswith("≈1")   # precio de reserva


def test_la_sonda_no_escribe_nada_ni_la_usa_el_feed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run()
    assert list(tmp_path.iterdir()) == []
    src = open(SRC, encoding="utf-8").read()
    assert "'w'" not in src and '"w"' not in src and "write_text" not in src and "os.environ" not in src
    for mod in ("feed_v2.py", "profile_v2.py", "fetch_market_data.py", "crypto_history.py", "publish_feed.py"):
        p = os.path.join(ROOT, "scripts", mod)
        if os.path.exists(p):
            assert "probe_campos" not in open(p, encoding="utf-8").read()


# ------------------------------------------------------------------------------------------------ workflow
def test_workflow_manual_sin_permisos_ni_secretos():
    raw_txt = open(WF, encoding="utf-8").read()
    wf = yaml.safe_load(raw_txt)
    on = wf.get("on", wf.get(True))
    assert list(on) == ["workflow_dispatch"] and not (on["workflow_dispatch"] or {}).get("inputs")
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["probe"]
    assert job["permissions"] == {"contents": "read"} and job["timeout-minutes"] <= 15
    for bad in ("secrets.", "git push", "git commit", "upload-artifact", "deploy", "SUPABASE", "contents: write", "id-token", "${{ inputs"):
        assert bad not in raw_txt
    assert "refs/heads/main" not in raw_txt.replace("SIN la condición de refs/heads/main", "")
    steps = job["steps"]
    assert steps[0]["with"]["persist-credentials"] is False
    assert any("scripts/probe_campos.py" in s.get("run", "") for s in steps)
    assert any("GITHUB_STEP_SUMMARY" in s.get("run", "") and s.get("if") == "always()" for s in steps)
