"""Sonda de valoración (scripts/probe_valuation.py + .github/workflows/valuation-probe.yml): solo diagnóstico, solo lectura.

Sin red: las partes puras (formato, % de diferencia, veredicto, derivados, resumen de series) se prueban directamente y la parte de red
con un cliente falso. Los valores de AAPL son los de la web de Yahoo que dio Alex (10-12-2026); el control negativo usa el «BPA (ttm)» que
NO cuadra con el P/E (32,66) para demostrar que la comparación sí detecta un valor equivocado.
"""
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import fetch_market_data as fm
import pandas as pd
import probe_valuation as pv
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "probe_valuation.py"
WFP = ROOT / ".github" / "workflows" / "valuation-probe.yml"
NOW = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ formato
@pytest.mark.parametrize("v,txt", [
    (5.15e12, "5.15T"), (171.49e9, "171.49B"), (14.53e9, "14.53B"), (1.2e6, "1.20M"), (38.917, "38.92"), (0.5, "0.5"),
    (-2.5e9, "-2.50B"), ({"raw": 3}, "3.00"), (None, "ausente"), (True, "ausente"), (float("nan"), "ausente"), ({}, "ausente"),
    ("USD", "USD"), ("a|b<c>`", "abc"), ("", "ausente"),
])
def test_fmt_compacto_y_texto_saneado(v, txt):
    assert pv.fmt(v) == txt


def test_num_no_acepta_booleanos_ni_texto():
    assert pv.num(True) is None and pv.num("38.9") is None and pv.num({"raw": 2.5}) == 2.5 and pv.num(float("inf")) is None


# ------------------------------------------------------------------------------------------------ comparación en %
def test_pct_diff_y_veredicto():
    assert pv.pct_diff(38.92, 38.92) == 0
    assert pv.pct_diff(40.0, 38.92) == pytest.approx(2.7749, abs=1e-3)
    assert pv.pct_diff(37.0, 38.92) == pytest.approx(-4.9332, abs=1e-3)
    assert pv.pct_diff(None, 1) is None and pv.pct_diff(1, None) is None and pv.pct_diff(1, 0) is None
    assert pv.verdict(38.92 * 1.0299, 38.92) == "ok" and pv.verdict(38.92 * 0.9701, 38.92) == "ok"
    assert pv.verdict(38.92 * 1.0301, 38.92) == "fuera"
    assert pv.verdict(None, 38.92) == "sin dato"
    assert pv.compare_line("pe_trailing", 40.0, 38.92) == "40.00 (+2.77 %, ok)"
    assert pv.compare_line("pe_trailing", None, 38.92) == "ausente (sin dato)"


def test_derivados_de_aapl_cuadran_con_la_web():
    ref = pv.WEB_REF["AAPL"]
    der, notes = pv.derive(ref["price"], 8.93, None, 29.55, 171.49e9, 14.53e9, "USD", "USD")
    assert notes == []
    assert der["pe_trailing"] == pytest.approx(38.234, abs=1e-3)
    assert pv.verdict(der["pe_trailing"], ref["values"]["pe_trailing"]) == "ok"           # -1.76 %
    assert pv.verdict(der["enterprise_value"], ref["values"]["enterprise_value"]) == "ok"  # 29.55 x 171.49B = 5.07T, -1.98 %
    # Precio x «acciones en circulación» de la página (14,53B) = 4,96T: -3,67 % frente a los 5,15T de la web, FUERA de la tolerancia.
    # Yahoo calcula su capitalización con otro recuento (5,15T / 341,43 = 15,08B acciones): una capitalización derivada así no vale.
    assert pv.pct_diff(der["market_cap"], ref["values"]["market_cap"]) == pytest.approx(-3.670, abs=1e-3)
    assert pv.verdict(der["market_cap"], ref["values"]["market_cap"]) == "fuera"


def test_control_negativo_un_bpa_equivocado_sale_fuera():
    """La cifra «Beneficios por acción (ttm)» de la página (32,66) no es el BPA diluido: el P/E que da (~10,5) tiene que salir «fuera»."""
    ref = pv.WEB_REF["AAPL"]
    der, _ = pv.derive(ref["price"], 32.66, None, None, None, None, "USD", "USD")
    assert der["pe_trailing"] == pytest.approx(10.454, abs=1e-3)
    assert pv.verdict(der["pe_trailing"], ref["values"]["pe_trailing"]) == "fuera"
    assert "fuera" in pv.compare_line("pe_trailing", der["pe_trailing"], ref["values"]["pe_trailing"])


def test_derivados_no_mezclan_divisas_ni_dan_pe_con_perdidas():
    der, notes = pv.derive(500.0, -1.2, 10.0, 30.0, 5e9, 1e8, "USD", "EUR")
    assert der["pe_trailing"] is None and der["pe_forward"] == 50.0 and der["enterprise_value"] is None and der["market_cap"] == 5e10
    assert any("USD" in n and "EUR" in n for n in notes) and any("BPA" in n for n in notes)
    der, notes = pv.derive(None, None, None, 30.0, 5e9, None, None, "USD")
    assert der == {"pe_trailing": None, "pe_forward": None, "enterprise_value": None, "market_cap": None}
    assert any("falta la divisa" in n for n in notes)


# ------------------------------------------------------------------------------------------------ peticiones
def test_la_primera_variante_es_la_peticion_exacta_de_yfinance_y_la_del_feed():
    """Mismos tipos y periodos que yfinance 1.7.0 (`freq="trailing"`) y que `_valuation_request` del generador."""
    from yfinance.scrapers import quote as yq
    now = datetime.now(timezone.utc)
    name, types, params = pv.ts_variants("AAPL", now)[0]
    url, ref = fm._valuation_request(type("T", (), {"ticker": "AAPL"})())
    assert name == "yf_exacta" and params == ref
    assert pv.TS_URL.format(sym="AAPL") == url
    assert [k for k, _ in pv.TS_KEYS] == list(yq._VALUATION_MEASURE_LABELS)                 # mismas claves y orden que yfinance
    assert [lab for lab, _ in pv.TABLE_LABELS] == list(yq._VALUATION_MEASURE_LABELS.values())
    assert types == [f"trailing{k}" for k in yq._VALUATION_MEASURE_LABELS]


def test_variantes_cubren_lo_pedido():
    vs = {n: (t, p) for n, t, p in pv.ts_variants("AAPL", NOW)}
    assert set(vs) == {"yf_exacta", "web", "p1_reciente", "quarterly", "annual", "sin_prefijo", "solo_cap"}
    assert all(t.startswith("quarterly") for t in vs["quarterly"][0]) and all(t.startswith("annual") for t in vs["annual"][0])
    assert vs["sin_prefijo"][0][0] == "MarketCap" and vs["solo_cap"][0] == ["trailingMarketCap"]
    assert vs["web"][1]["merge"] == "false" and vs["web"][1]["padTimeSeries"] == "true"
    p1 = vs["p1_reciente"][1]
    assert p1["period1"] == int(datetime(2026, 10, 11, 15, 30, tzinfo=timezone.utc).timestamp()) and p1["period2"] > NOW.timestamp()
    assert vs["yf_exacta"][1]["period2"] == int(datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp())
    assert vs["yf_exacta"][1]["period1"] == int(time.mktime((2016, 12, 31, 0, 0, 0, 0, 0, -1)))
    for _, p in vs.values():
        assert "crumb" not in p


# ------------------------------------------------------------------------------------------------ resumen de series
def _series_body(points, meta_only=(), error=None):
    result = [{"meta": {"symbol": ["X"], "type": [t]}, "timestamp": [1], t: pts} for t, pts in points.items()]
    result += [{"meta": {"symbol": ["X"], "type": [t]}} for t in meta_only]
    return {"timeseries": {"result": result, "error": error}}


def test_resumen_distingue_ok_vacio_y_no_devuelto():
    body = _series_body({"trailingEnterprisesValueEBITDARatio": [
        {"asOfDate": "2026-06-30", "reportedValue": {"raw": 27.1}}, {"asOfDate": "2026-09-30", "reportedValue": {"raw": 29.55}}],
        "trailingPeRatio": [None, {"asOfDate": "2026-09-30", "reportedValue": {}}]}, meta_only=["trailingMarketCap"])
    req = ["trailingMarketCap", "trailingPeRatio", "trailingEnterprisesValueEBITDARatio", "trailingPegRatio"]
    s = pv.series_summary(body, req)
    assert s["trailingEnterprisesValueEBITDARatio"] == ("ok", 2, "2026-09-30", 29.55)
    assert s["trailingMarketCap"] == ("vacío", 0)
    assert s["trailingPeRatio"] == ("vacío", 2)
    assert s["trailingPegRatio"] == ("no devuelto",)
    assert "_error" not in s
    assert pv.state_text(s["trailingEnterprisesValueEBITDARatio"]) == "2 pts, última 2026-09-30, 29.55"
    assert pv.state_text(s["trailingPeRatio"]) == "vacío (2 puntos sin valor)"
    line = pv.variant_line("web", 200, s, req)
    assert line.startswith("  [web] HTTP 200, con valor 1/4:") and "EnterprisesValueEBITDARatio=2@2026-09-30:29.55" in line
    assert "MarketCap=vacío" in line and "PegRatio=-" in line


def test_resumen_con_error_y_cuerpos_raros():
    s = pv.series_summary({"finance": {"error": {"code": "Unauthorized", "description": "Invalid Crumb"}}}, ["trailingMarketCap"])
    assert s["trailingMarketCap"] == ("no devuelto",) and "Unauthorized" in s["_error"]
    assert pv.series_summary(None, ["a"])["_error"] == "cuerpo no JSON"
    assert pv.series_summary({"timeseries": {"result": ["x", {"meta": None}]}}, ["a"]) == {"a": ("no devuelto",)}


def test_table_current_y_campos():
    df = pd.DataFrame({"Current": [5.1e12, float("nan"), 29.55]}, index=["Market Cap", "Trailing P/E", "Enterprise Value/EBITDA"])
    tc = pv.table_current(df)
    assert tc["market_cap"] == 5.1e12 and tc["pe_trailing"] is None and tc["ev_ebitda"] == 29.55 and tc["peg"] is None
    assert all(v is None for v in pv.table_current(None).values()) and all(v is None for v in pv.table_current(pd.DataFrame()).values())
    assert pv.pick_fields({"a": {"raw": 2}, "b": "USD", "c": True}, ("a", "b", "c", "d")) == [("a", 2.0), ("b", "USD"), ("c", None), ("d", None)]
    assert pv.fields_line("info", [("a", 2.0), ("d", None)]) == "  info: a=2.00, d=ausente"


def test_reference_block_solo_con_referencia_y_marca_lo_que_falla():
    assert pv.reference_block("MSFT", {"tabla": {}}, 400) == []
    lines = pv.reference_block("AAPL", {"tabla": {"ev_ebitda": 29.55, "pe_trailing": None}, "derivado": {"pe_trailing": 10.45}}, 341.43)
    text = "\n".join(lines)
    assert "+0.00 %" in lines[1]                                     # precio igual al de referencia
    row = next(x for x in lines if x.strip().startswith("pe_trailing"))
    assert "tabla ausente (sin dato)" in row and "derivado 10.45 (-73.15 %, fuera)" in row
    assert "ev_ebitda" in text and "29.55 (+0.00 %, ok)" in text


@pytest.mark.parametrize("text,ok", [("", list(pv.DEFAULT_SYMBOLS)), ("aapl, AAPL ,san.mc", ["AAPL", "SAN.MC"]), ("BRK-B", ["BRK-B"])])
def test_parse_symbols(text, ok):
    assert pv.parse_symbols(text) == ok


@pytest.mark.parametrize("text", ["AAPL;rm -rf", "A" * 20, ",".join(f"S{i}" for i in range(11)), " , "])
def test_parse_symbols_rechaza(text):
    with pytest.raises(ValueError):
        pv.parse_symbols(text)


# ------------------------------------------------------------------------------------------------ ejecución completa con un cliente falso
class FakeFast:
    market_cap = 4.9e12
    shares = 14.53e9
    last_price = 341.43
    currency = "USD"


class FakeTicker:
    def __init__(self, info, df):
        self.info, self._df, self.fast_info = info, df, FakeFast()

    def get_valuation_measures(self, freq="quarterly", periods=5):
        return self._df if freq == "trailing" else pd.DataFrame()


AAPL_INFO = {"marketCap": 5.1e12, "currentPrice": 341.43, "trailingEps": 8.93, "forwardEps": 9.16, "ebitda": 171.49e9,
             "sharesOutstanding": 14.53e9, "currency": "USD", "financialCurrency": "USD", "enterpriseToEbitda": 29.5, "quoteType": "EQUITY"}


class FakeClient:
    def __init__(self, rate_limit_on=None, broken=False):
        self.calls, self.rate_limit_on, self.broken = [], rate_limit_on, broken

    def get_json(self, url, params):
        sym = params.get("symbol") or params.get("symbols")
        self.calls.append((url, dict(params)))
        if sym == self.rate_limit_on:
            raise pv.RateLimited()
        if self.broken:
            raise ConnectionError("x")
        if "timeseries" in url:
            types = params["type"].split(",")
            pts = {t: [{"asOfDate": "2026-09-30", "reportedValue": {"raw": 29.55}}] for t in types if t.endswith("EBITDARatio")}
            return 200, _series_body(pts, meta_only=[t for t in types if not t.endswith("EBITDARatio")])
        if "quoteSummary" in url:
            return 200, {"quoteSummary": {"result": [{"defaultKeyStatistics": {"trailingEps": {"raw": 8.93}}, "price": {"currency": "USD"}}],
                                          "error": None}}
        return 200, {"quoteResponse": {"result": [{"trailingPE": 38.2, "currency": "USD"}]}}

    def ticker(self, symbol):
        if self.broken:
            raise ConnectionError("x")
        df = pd.DataFrame({"Current": [float("nan"), 29.55]}, index=["Market Cap", "Enterprise Value/EBITDA"])
        return FakeTicker(dict(AAPL_INFO), df)


def _run(argv, client):
    lines = []
    rc = pv.main(argv, client=client, now=NOW, sleep=lambda s: None, out=lines.append)
    return rc, "\n".join(lines)


def test_ejecucion_completa_imprime_todos_los_bloques():
    client = FakeClient()
    rc, text = _run(["--symbols", "AAPL,MSFT"], client)
    assert rc == 0
    assert text.count("=== ") == 2 and "FIN: 2/2" in text
    assert "trailingMarketCap                        vacío" in text
    assert "trailingEnterprisesValueEBITDARatio      1 pts, última 2026-09-30, 29.55" in text
    for v in ("[web] HTTP 200", "[p1_reciente]", "[quarterly]", "[annual]", "[sin_prefijo]", "[solo_cap]"):
        assert v in text
    assert "info: marketCap=5.10T" in text and "trailingPE=ausente" in text and "info ausentes" in text
    assert "defaultKeyStatistics: enterpriseValue=ausente" in text and "summaryDetail: módulo ausente" in text
    assert "v7 quote HTTP 200: marketCap=ausente, trailingPE=38.20" in text
    assert "fast_info: marketCap=4.90T, shares=14.53B, last_price=341.43" in text
    assert "get_valuation_measures(freq='trailing', periods=0):" in text and "Enterprise Value/EBITDA" in text
    assert "derivados: pe_trailing=38.23" in text and "enterprise_value=5.07T" in text
    assert text.count("comparación con la web") == 1                                         # solo AAPL tiene referencia
    assert re.search(r"pe_trailing .*derivado 38\.23 \(-1\.76 %, ok\)", text)
    assert re.search(r"enterprise_value .*derivado 5\.07T \(-1\.98 %, ok\)", text)
    assert len(client.calls) == 2 * (7 + 2)                                                  # 7 variantes + quoteSummary + v7 por símbolo
    assert "crumb" not in text.lower() and "cookie" not in text.lower()


def test_un_429_para_la_sonda_limpia():
    client = FakeClient(rate_limit_on="MSFT")
    rc, text = _run(["--symbols", "AAPL,MSFT,NVDA"], client)
    assert rc == 1 and "429" in text and "=== NVDA" not in text and "FIN" not in text
    assert not any(p.get("symbol") == "NVDA" for _, p in client.calls)


def test_sin_respuestas_utiles_sale_en_rojo_y_argumentos_malos_con_2():
    rc, text = _run(["--symbols", "AAPL"], FakeClient(broken=True))
    assert rc == 1 and "FIN: 0/1" in text and "excepción ConnectionError" in text
    rc, text = _run(["--symbols", "AAPL;x"], FakeClient())
    assert rc == 2 and "argumentos inválidos" in text


def test_la_sonda_no_escribe_ficheros_ni_toca_el_feed():
    src = SCRIPT.read_text(encoding="utf-8")
    assert "open(" not in src and ".write" not in src and "to_csv" not in src and "to_json" not in src
    assert not re.search(r"^\s*(?:import|from)\s+(?:fetch_market_data|feed_v2|personal_v2)", src, re.MULTILINE)


def test_el_script_arranca_sin_red_y_con_ayuda():
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--help"], capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == 0 and "--symbols" in r.stdout


# ------------------------------------------------------------------------------------------------ workflow
def _wf():
    return yaml.safe_load(WFP.read_text(encoding="utf-8"))


def _triggers(wf):
    return wf.get("on", wf.get(True))


def test_wf_manual_solo_lectura_sin_secretos_ni_commits():
    wf, text = _wf(), WFP.read_text(encoding="utf-8")
    assert set(_triggers(wf)) == {"workflow_dispatch"}
    assert wf["permissions"] == {"contents": "read"} and wf["jobs"]["probe"]["permissions"] == {"contents": "read"}
    assert "secrets." not in text and "vars." not in text and "SUPABASE" not in text
    assert not re.search(r"\bgit\s+(?:push|commit)\b|deploy-pages|upload-pages-artifact|contents:\s*write", text)
    assert "data.json" not in text


def test_wf_se_puede_lanzar_desde_la_rama():
    """A diferencia de symbol-probe.yml, ningún job exige refs/heads/main: se ejecuta desde la rama sin fusionar."""
    wf = _wf()
    assert all("if" not in job for job in wf["jobs"].values())
    assert "refs/heads/main" not in WFP.read_text(encoding="utf-8").split("jobs:")[1]


def test_wf_mismos_pasos_de_instalacion_que_symbol_probe():
    sp = yaml.safe_load((WFP.parent / "symbol-probe.yml").read_text(encoding="utf-8"))["jobs"]["probe"]["steps"]
    vp = _wf()["jobs"]["probe"]["steps"]
    assert [json.dumps(s, sort_keys=True) for s in sp[:3]] == [json.dumps(s, sort_keys=True) for s in vp[:3]]
    run = vp[3]
    assert run["run"] == 'python scripts/probe_valuation.py --symbols "$SYMBOLS"' and run["env"] == {"SYMBOLS": "${{ inputs.symbols }}"}


def test_ningun_otro_workflow_llama_a_la_sonda():
    for p in WFP.parent.glob("*.yml"):
        if p.name != WFP.name:
            assert "probe_valuation" not in p.read_text(encoding="utf-8"), p.name
