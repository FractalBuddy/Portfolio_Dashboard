"""IMPL2, bloque 3: estadísticas de acciones en s/<SYM>/p.json, tal cual las sirve Yahoo (sin calcular, derivar ni rellenar), sin red.
Cubre: todos los campos, campos ausentes, ADR con dos divisas, subunidad (GBp), valores incoherentes, info vacío, 429 a mitad de lote, escalonado y
tope por run, nunca sustituir por vacío o peor, validador, y que latest.json y todo lo demás publicado no cambia."""
import hashlib
import json
import os
from datetime import date, timedelta

import pytest

import feed_v2 as f2
import feed_v2_common as c
import fetch_market_data as fm
import profile_v2 as pf
import sanity_check_v2 as sc
from test_sanity_check_v2 import load, save
from v2_world import NOW, REG, exists, gen, install_world, jl

TODAY = NOW.date()
DAY = timedelta(days=1)

# `info` sintético con la forma de Yahoo (claves de los módulos financialData, defaultKeyStatistics, summaryDetail, assetProfile y de /v7/quote).
INFO = {"quoteType": "EQUITY", "currency": "USD", "financialCurrency": "USD", "currentPrice": 200.0, "marketCap": 3.0e12, "enterpriseValue": 3.1e12,
        "trailingPE": 30.5, "forwardPE": 27.1, "enterpriseToEbitda": 22.3, "sector": "Technology", "industry": "Consumer Electronics",
        "fullTimeEmployees": 160000, "profitMargins": 0.25, "operatingMargins": 0.30, "beta": 1.2, "heldPercentInsiders": 0.02,
        "heldPercentInstitutions": 0.62, "ebitda": 1.3e11, "totalCash": 6.0e10, "totalDebt": 1.0e11, "freeCashflow": 1.0e11,
        "targetMeanPrice": 230.0, "targetHighPrice": 300.0, "targetLowPrice": 180.0, "targetMedianPrice": 235.0, "numberOfAnalystOpinions": 40,
        "recommendationMean": 2.0, "recommendationKey": "buy", "regularMarketPrice": 200.0, "dividendYield": 0.52, "dividendRate": 1.04, "fiveYearAvgDividendYield": 0.6, "shortPercentOfFloat": 0.008,
        "sharesShort": 120000000, "floatShares": 14800000000, "sharesOutstanding": 14900000000, "bookValue": 4.4, "payoutRatio": 0.15,
        "52WeekChange": 0.12, "fiftyTwoWeekHigh": 240.0, "fiftyTwoWeekLow": 160.0, "trailingEps": 6.5, "forwardEps": 7.4,
        "earningsTimestamp": 1795000000, "earningsTimestampStart": 1795000000, "earningsTimestampEnd": 1795400000, "exDividendDate": 1786000000,
        "dividendDate": 1787000000}
EXPECTED = {
    "schema": 2, "s": "AAPL", "as_of": "2026-10-26", "quote_type": "EQUITY", "source": "info",
    "profile": {"sector": "Technology", "industry": "Consumer Electronics", "employees": 160000, "pe_trailing": 30.5, "pe_forward": 27.1,
                "ev_ebitda": 22.3, "profit_margin": 25.0, "operating_margin": 30.0, "beta": 1.2, "insiders_pct": 2.0, "analyst_count": 40,
                "recommendation_mean": 2.0, "dividend_5y_avg": 0.6},
    "valuation": {"market_cap": 3000000000000, "enterprise_value": 3100000000000, "currency": "USD"},
    "price": {"target_mean": 230.0, "targetHighPrice": 300.0, "targetLowPrice": 180.0, "targetMedianPrice": 235.0, "fiftyTwoWeekHigh": 240.0,
              "fiftyTwoWeekLow": 160.0, "currency": "USD"},
    "per_share": {"trailingEps": 6.5, "forwardEps": 7.4, "bookValue": 4.4, "dividend_rate": 1.04, "currency": "USD"},
    "financials": {"ebitda": 130000000000, "total_cash": 60000000000, "total_debt": 100000000000, "free_cashflow": 100000000000, "currency": "USD"},
    "stats": {"heldPercentInstitutions": 0.62, "shortPercentOfFloat": 0.008, "payoutRatio": 0.15, "52WeekChange": 0.12, "dividend_yield": 0.52, "sharesShort": 120000000,
              "floatShares": 14800000000, "sharesOutstanding": 14900000000, "recommendationKey": "buy"},
    "calendar": {"earningsTimestamp": 1795000000, "earningsTimestampStart": 1795000000, "earningsTimestampEnd": 1795400000,
                 "exDividendDate": 1786000000, "dividendDate": 1787000000}}


def doc_for(info, sym="AAPL", reg_cur="USD", marks=None):
    prof = fm.parse_stock_profile(info)
    prof = dict(prof, **(marks or {"_valuation": False, "_valuation_source": "info"})) if prof else {}
    return pf.build_doc(sym, prof, info, TODAY, reg_cur)


def ctx():
    return sc.Ctx(REG, TODAY + DAY)


def problems(doc, sym="AAPL"):
    x = ctx()
    sc.check_profile_doc(doc, sym, "s/%s/p.json" % sym, x)
    return x.errors


# ------------------------------------------------------------------------------------------------ build_doc
def test_todos_los_campos_tal_cual():
    doc = doc_for(INFO)
    assert doc == EXPECTED
    assert problems(doc) == []
    assert 700 < len(c.dumps(doc)) < 3000                                  # objetivo 1,5-3 KB con todo; nunca cerca del tope de 6 KB


def test_ningun_relleno_ni_derivado_dividend_yield_nunca():
    """parse_stock_profile pone dividend_yield = 0.0 a las que no pagan y lo deriva de tasa/precio a las que sí: ese no aparece nunca en p.json.
    REQUISITO CAMBIADO (FIXES_DIVIDEND_YIELD): el `dividendYield` de Yahoo tal cual sí sale, en `stats`; aquí se quita de `info` para ver que no se rellena."""
    payer = doc_for({k: v for k, v in INFO.items() if k != "dividendYield"})
    nonpayer = doc_for({k: v for k, v in INFO.items() if k not in ("dividendYield", "dividendRate", "fiveYearAvgDividendYield", "payoutRatio", "exDividendDate",
                                                                       "dividendDate")})
    assert fm.parse_stock_profile({k: v for k, v in INFO.items() if not k.startswith(("dividend", "five"))}).get("dividend_yield") == 0.0
    for d in (payer, nonpayer):
        assert "dividend_yield" not in json.dumps(d)
    assert "dividend_rate" not in json.dumps(nonpayer) and "payoutRatio" not in json.dumps(nonpayer)
    assert problems(dict(payer, profile=dict(payer["profile"], dividend_yield=0.0)))         # el validador lo rechaza


def test_campos_ausentes_no_aparecen():
    doc = doc_for({"quoteType": "EQUITY", "currency": "USD", "sector": "Energy"})
    assert doc == {"schema": 2, "s": "AAPL", "as_of": "2026-10-26", "quote_type": "EQUITY", "source": "info", "profile": {"sector": "Energy"}}
    assert problems(doc) == []
    doc = doc_for({"quoteType": "EQUITY", "sector": "Energy", "marketCap": 5e9, "currentPrice": 10.0, "targetMeanPrice": 12.0, "ebitda": 1e9})
    assert set(doc) == {"schema", "s", "as_of", "quote_type", "source", "profile"}           # sin divisas: ningún bloque con importes


def test_adr_dos_divisas_nunca_se_mezclan():
    info = dict(INFO, currency="USD", financialCurrency="TWD", ebitda=2.0e12, totalCash=2.5e12)
    doc = doc_for(info, "TSM")
    assert doc["valuation"]["currency"] == "USD" and doc["price"]["currency"] == "USD" and doc["financials"]["currency"] == "TWD"
    assert doc["financials"]["ebitda"] == 2000000000000
    assert "per_share" not in doc                                          # BPA, valor contable y dividendo por acción: ¿en qué divisa? No se sabe
    assert problems(doc, "TSM") == []
    bad = dict(doc, per_share={"currency": "TWD", "trailingEps": 1.0})
    assert any("otra divisa" in e for e in problems(bad, "TSM"))


def test_subunidad_gbp_sin_capitalizacion_y_precios_en_peniques():
    info = dict(INFO, currency="GBp", financialCurrency="GBP", currentPrice=4500.0, targetMeanPrice=5000.0, targetHighPrice=6000.0,
                targetLowPrice=4000.0, targetMedianPrice=5100.0, fiftyTwoWeekHigh=4800.0, fiftyTwoWeekLow=3900.0)
    info.pop("sharesOutstanding", None)                                     # sin acciones no se puede comprobar la unidad de la capitalización
    doc = doc_for(info, "ULVR.L", "GBp")
    assert "valuation" not in doc and "per_share" not in doc
    assert doc["price"]["currency"] == "GBp" and doc["price"]["targetHighPrice"] == 6000.0 and doc["financials"]["currency"] == "GBP"
    assert "price" not in doc_for(info, "ULVR.L", "GBP")                    # Yahoo dice GBp y el registro GBP: incoherente, fuera


def test_subunidad_capitalizacion_solo_si_viene_en_la_divisa_mayor():
    base = dict(INFO, currency="GBp", financialCurrency="USD", currentPrice=4500.0, sharesOutstanding=2_000_000_000)   # 45 £ x 2e9 = 9e10 £
    doc = doc_for(dict(base, marketCap=90_000_000_000), "ULVR.L", "GBp")
    assert doc["valuation"]["currency"] == "GBP" and doc["valuation"]["market_cap"] == 90_000_000_000
    assert problems(doc, "ULVR.L") == []
    assert "valuation" not in doc_for(dict(base, marketCap=9_000_000_000_000), "ULVR.L", "GBp")   # en peniques: fuera
    sin = dict(base, marketCap=90_000_000_000)
    del sin["sharesOutstanding"]
    assert "valuation" not in doc_for(sin, "ULVR.L", "GBp")                                       # sin con qué comprobarlo: fuera


def test_capitalizacion_en_wones_por_encima_de_10_15():
    doc = doc_for(dict(INFO, currency="KRW", financialCurrency="KRW", currentPrice=374_500.0, marketCap=2_100_000_000_000_000), "005930.KS", "KRW")
    assert doc["valuation"]["market_cap"] == 2_100_000_000_000_000
    assert problems(doc, "005930.KS") == []


def test_incoherentes_no_aparecen():
    info = dict(INFO, targetLowPrice=240.0, fiftyTwoWeekLow=250.0, floatShares=10 ** 11, earningsTimestampStart=1795500000,
                heldPercentInstitutions=5.0, recommendationKey="none", dividendDate=2_000_000_000, sharesShort=-5, payoutRatio=float("nan"))
    doc = doc_for(info)
    assert "price" not in doc                                              # objetivos incoherentes entre sí y 52 semanas al revés: nada
    assert set(doc["stats"]) == {"shortPercentOfFloat", "52WeekChange", "dividend_yield", "sharesOutstanding"}
    assert set(doc["calendar"]) == {"earningsTimestamp", "exDividendDate"}
    assert problems(doc) == []
    doc = doc_for(dict(INFO, targetHighPrice=2000.0))                       # fuera de la banda 0,2-5x del precio: solo ese
    assert "targetHighPrice" not in doc["price"] and "target_mean" in doc["price"]


def test_info_vacio_o_sin_nada_publicable_no_escribe():
    assert pf.build_doc("AAPL", {}, {}, TODAY) is None
    assert pf.build_doc("AAPL", {}, None, TODAY) is None
    assert doc_for({"quoteType": "EQUITY", "currency": "USD"}) is None


def test_lo_que_no_es_accion_solo_lleva_el_tipo():
    doc = doc_for(dict(INFO, quoteType="ETF"), "SWDA.L")
    assert doc == {"schema": 2, "s": "SWDA.L", "as_of": "2026-10-26", "quote_type": "ETF"}
    assert problems(doc, "SWDA.L") == []
    assert problems(dict(doc, profile={"sector": "x"}, source="info"), "SWDA.L")


def test_source_de_las_marcas_de_fetch_stock_profile():
    assert doc_for(INFO, marks={"_valuation": True, "_valuation_source": None})["source"] == "table"
    assert doc_for(INFO, marks={"_valuation": False, "_valuation_source": None})["source"] == "info"
    assert doc_for(INFO, marks={"_valuation": True, "_valuation_source": "info"})["source"] == "info"


# ------------------------------------------------------------------------------------------------ plan (cadencia)
def mkdoc(d, qt="EQUITY"):
    return {"schema": 2, "s": "X", "as_of": d.isoformat(), "quote_type": qt}


def test_plan_nuevas_primero_despues_las_mas_antiguas_con_cupo_diario():
    syms = ["S%02d" % i for i in range(21)]                                # cupo diario ceil(21/7) = 3
    prev = {s: mkdoc(TODAY - timedelta(days=7 + i)) for i, s in enumerate(syms[:18])}
    prev["S00"] = mkdoc(TODAY - timedelta(days=3))                         # no toca
    assert pf.plan(syms, prev, TODAY) == ["S18", "S19", "S20", "S17", "S16", "S15"]
    prev["S01"] = mkdoc(TODAY)                                             # ya se refrescó una hoy: quedan 2 del cupo
    assert pf.plan(syms, prev, TODAY) == ["S18", "S19", "S20", "S17", "S16"]


def test_plan_lo_que_no_es_accion_cada_90_dias_y_tope_por_run(monkeypatch):
    prev = {"E": mkdoc(TODAY - timedelta(days=60), "ETF"), "F": mkdoc(TODAY - timedelta(days=90), "ETF")}
    assert pf.plan(["E", "F"], prev, TODAY) == ["F"]
    many = ["N%03d" % i for i in range(150)]
    assert len(pf.plan(many, {}, TODAY)) == pf.PROFILE_MAX_PER_RUN == 60
    monkeypatch.setattr(pf, "PROFILE_MAX_PER_RUN", 2)
    assert pf.plan(many, {}, TODAY) == ["N000", "N001"]


# ------------------------------------------------------------------------------------------------ runs completos
@pytest.fixture()
def world(monkeypatch):
    w = install_world(monkeypatch)
    w.infos = {"AAPL": dict(INFO), "SWDA.L": dict(INFO, quoteType="ETF", currency="GBp"), "EIMI.L": dict(INFO, quoteType="ETF")}
    return w


def site_files(base):
    out = {}
    for root, _, names in os.walk(os.path.join(base, "v2")):
        for n in names:
            p = os.path.join(root, n)
            out[os.path.relpath(p, os.path.join(base, "v2")).replace(os.sep, "/")] = open(p, "rb").read()
    return out


def test_run_escribe_p_json_lo_lista_en_los_manifiestos_y_valida(world, tmp_path):
    a, _ = gen(tmp_path, "p1")
    assert jl(a, "s/AAPL/p.json") == EXPECTED
    assert jl(a, "s/SWDA.L/p.json") == {"schema": 2, "s": "SWDA.L", "as_of": "2026-10-26", "quote_type": "ETF"}
    assert not exists(a, "s/GC=F/p.json") and not exists(a, "s/EURUSD=X/p.json") and not exists(a, "s/^GSPC/p.json")
    assert sorted(world.profile_calls) == ["AAPL", "EIMI.L", "SWDA.L"]
    data = open(os.path.join(a, "v2", "s", "AAPL", "p.json"), "rb").read()
    dig = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    assert jl(a, "manifest.json")["files"]["s/AAPL/p.json"] == dig
    assert jl(a, "s/AAPL/manifest.json")["files"]["s/AAPL/p.json"] == dig
    errs, _ = sc.check_site(str(a / "v2"), REG, None, today=date(2026, 10, 27))
    assert errs == []


def test_latest_y_todo_lo_demas_identico_con_y_sin_p_json(world, tmp_path, monkeypatch):
    a, _ = gen(tmp_path, "con")
    monkeypatch.setattr(f2.Run, "build_profiles", lambda self: None)
    b, _ = gen(tmp_path, "sin")
    fa, fb = site_files(a), site_files(b)
    extra = {r for r in fa if r.endswith("/p.json")}
    assert set(fa) - set(fb) == extra == {"s/AAPL/p.json", "s/SWDA.L/p.json", "s/EIMI.L/p.json"} and set(fb) <= set(fa)
    for rel in fb:
        if rel in ("health.json", "health-root.json", "manifest.json", "manifest-root.json") or rel.endswith("/manifest.json"):
            continue
        assert fa[rel] == fb[rel], rel                                      # latest.json, d/, i.json, index, crypto, macro, news: byte a byte
    ha, hb = json.loads(fa["health.json"]), json.loads(fb["health.json"])
    ha["run"].pop("duration_s"), hb["run"].pop("duration_s")
    assert ha == hb
    ma, mb = json.loads(fa["manifest.json"]), json.loads(fb["manifest.json"])
    assert {k: v for k, v in ma["files"].items() if k not in extra and not k.startswith("health")} == {k: v for k, v in mb["files"].items() if not k.startswith("health")}
    for sym in ("AAPL", "SWDA.L", "EIMI.L"):
        sa, sb = json.loads(fa["s/%s/manifest.json" % sym]), json.loads(fb["s/%s/manifest.json" % sym])
        assert set(sa["files"]) - set(sb["files"]) == {"s/%s/p.json" % sym}
        assert {k: v for k, v in sa["files"].items() if k in sb["files"]} == sb["files"]


def test_429_a_mitad_de_lote_aplaza_y_conserva_lo_anterior(world, tmp_path, monkeypatch):
    world.infos["EIMI.L"] = dict(INFO)                                      # dos acciones que tocan a la vez en el 2.º run
    monkeypatch.setattr(pf, "PROFILE_REFRESH_DAYS", 1)                      # (cupo diario ceil(3/1) = 3: con 7 sería 1 y solo tocaría AAPL)
    a, _ = gen(tmp_path, "q1")
    old = site_files(a)

    def throttled():
        monkeypatch.setattr(fm, "_YF_ABANDONED", True)                     # lo que hace fm al 2.º 429 seguido: Yahoo abandonado en este run
        return None
    world.infos["AAPL"] = throttled
    world.profile_calls.clear()
    b, run = gen(tmp_path, "q2", prev=a, now=NOW + 8 * DAY)
    assert world.profile_calls == ["AAPL"]                                  # nada más tras el abandono
    for rel in ("s/AAPL/p.json", "s/SWDA.L/p.json", "s/EIMI.L/p.json"):
        assert site_files(b)[rel] == old[rel], rel
    assert run.profiles["failed"] == 1 and run.profiles["deferred"] == 1    # EIMI.L aplazada (SWDA.L no tocaba: ETF, cada 90 días)


def test_escalonado_y_tope_por_run(world, tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "PROFILE_MAX_PER_RUN", 1)
    a, _ = gen(tmp_path, "e1")
    assert world.profile_calls == ["AAPL"] and exists(a, "s/AAPL/p.json") and not exists(a, "s/SWDA.L/p.json")
    b, _ = gen(tmp_path, "e2", prev=a, now=NOW + timedelta(hours=1))
    assert world.profile_calls == ["AAPL", "SWDA.L"] and exists(b, "s/AAPL/p.json") and exists(b, "s/SWDA.L/p.json")
    c_, _ = gen(tmp_path, "e3", prev=b, now=NOW + timedelta(hours=2))
    d, _ = gen(tmp_path, "e4", prev=c_, now=NOW + timedelta(hours=3))       # todas hechas hoy: nadie más
    assert world.profile_calls == ["AAPL", "SWDA.L", "EIMI.L"] and exists(d, "s/EIMI.L/p.json")


def test_nunca_se_sustituye_por_vacio_ni_por_peor(world, tmp_path):
    a, _ = gen(tmp_path, "w1")
    old = site_files(a)["s/AAPL/p.json"]
    world.infos["AAPL"] = {}                                                # info vacío
    b, _ = gen(tmp_path, "w2", prev=a, now=NOW + 8 * DAY)
    assert site_files(b)["s/AAPL/p.json"] == old
    world.infos["AAPL"] = {"quoteType": "EQUITY", "currency": "USD", "sector": "Technology", "marketCap": 3e12}   # 3 campos frente a ~45
    c_, _ = gen(tmp_path, "w3", prev=b, now=NOW + 9 * DAY)
    assert site_files(c_)["s/AAPL/p.json"] == old
    world.infos["AAPL"] = dict(INFO, beta=1.3)                              # completo: sí sustituye
    d, _ = gen(tmp_path, "w4", prev=c_, now=NOW + 10 * DAY)
    assert jl(d, "s/AAPL/p.json")["profile"]["beta"] == 1.3 and jl(d, "s/AAPL/p.json")["as_of"] == "2026-11-05"


def test_un_p_json_anterior_invalido_se_trata_como_nuevo(world, tmp_path):
    a, _ = gen(tmp_path, "i1")
    p = os.path.join(a, "v2", "s", "AAPL", "p.json")
    open(p, "w").write('{"schema": 2, "s": "MSFT", "as_of": "2026-10-26"}')
    world.profile_calls.clear()
    gen(tmp_path, "i2", prev=a, now=NOW + timedelta(hours=1))
    assert world.profile_calls == ["AAPL"]


# ------------------------------------------------------------------------------------------------ validador sobre el sitio
@pytest.fixture()
def site(world, tmp_path):
    a, _ = gen(tmp_path, "v")
    return str(a / "v2")


def errs_of(site):
    return sc.check_site(site, REG, None, today=date(2026, 10, 27))[0]


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d.__setitem__("s", "MSFT"), "s no coincide"),
    (lambda d: d["profile"].__setitem__("pe_trailing", 0.0), "pe_trailing"),
    (lambda d: d["valuation"].pop("currency"), "faltan claves"),
    (lambda d: d["price"].__setitem__("targetLowPrice", 250.0), "objetivo incoherentes"),
    (lambda d: d["price"].pop("fiftyTwoWeekLow"), "52 semanas"),
    (lambda d: d["per_share"].__setitem__("currency", "EUR"), "otra divisa"),
    (lambda d: d["stats"].__setitem__("heldPercentInstitutions", 3.0), "heldPercentInstitutions"),
    (lambda d: d["calendar"].__setitem__("earningsTimestamp", 2_000_000_000), "3 años"),
    (lambda d: d.__setitem__("stats", {}), "vacío"),
    (lambda d: d.pop("source"), "sin source"),
    (lambda d: d.__setitem__("extra", 1), "claves no permitidas"),
    (lambda d: d["profile"].__setitem__("sector", "<b>x</b>"), "'<'"),
])
def test_validador_rechaza_p_json_malo(site, mutate, expect):
    doc = load(site, "s/AAPL/p.json")
    mutate(doc)
    save(site, "s/AAPL/p.json", doc)
    errs = errs_of(site)
    assert any(expect in e for e in errs), errs


def test_validador_rechaza_p_json_de_simbolo_sin_ficheros_de_yahoo(site):
    save(site, "s/BTC/p.json", {"schema": 2, "s": "BTC", "as_of": "2026-10-26", "quote_type": "CRYPTOCURRENCY"})
    assert any("no es de Yahoo" in e for e in errs_of(site))


def test_validador_rechaza_p_json_demasiado_grande(site):
    p = os.path.join(site, "s", "AAPL", "p.json")
    open(p, "a").write(" " * c.MAX_BYTES["profile"])
    from test_sanity_check_v2 import pack
    pack(site)
    assert any("p.json pesa" in e for e in errs_of(site))


def test_no_publica_cifras_de_relleno_ni_un_per_futuro_roto():
    prof = {"gross_margin": 0.0, "operating_margin": 0.0, "profit_margin": 12.0, "pe_forward": 1242.0, "beta": 1.0}
    info = {"quoteType": "EQUITY", "currency": "JPY", "financialCurrency": "JPY", "trailingEps": 188.0, "forwardEps": 2.33}
    doc = pf.build_doc("9433.T", prof, info, date(2026, 12, 29), "JPY")
    assert doc["profile"] == {"profit_margin": 12.0, "beta": 1.0}
    assert doc["per_share"] == {"trailingEps": 188.0, "currency": "JPY"}
