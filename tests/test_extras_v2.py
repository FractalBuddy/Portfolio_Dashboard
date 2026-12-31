"""extras.json: paridad campo a campo con las funciones de v1 sobre el mismo Yahoo simulado, cadencia, respaldo y privacidad."""
import json
from datetime import datetime, timedelta

import pytest

import extras_v2 as ex
import feed_v2_common as c
import fetch_market_data as fm
import sanity_check_v2 as sc
from v2_world import NOW, REG, exists, gen, jl

SPEC = {"stocks": [("AAPL", "Apple"), ("IPGP", "IPG Photonics")], "funds": [("SWDA.L", "iShares Core MSCI World")],
        "heatmap": [("SPY", "United States", "Americas"), ("EWJ", "Japan", "Asia-Pacific")], "sector_heatmap": [("XLK", "Technology")]}
INFO = {"sector": "Technology", "industry": "Consumer Electronics", "marketCap": 3_000_000_000_000, "currency": "USD", "trailingPE": 30.5,
        "freeCashflow": 100_000_000_000, "financialCurrency": "USD", "currentPrice": 200.0, "dividendRate": 1.0}
FACTS = {"ongoing_charges_pct": 0.2, "domicile": "Ireland", "holdings": 1200, "fund_aum": "USD 1.00 bn"}
LIDO = {"apr": 2.3, "apr_sma7": 2.2, "as_of": int(NOW.timestamp()), "source": "lido"}
ALT = {"value": 49, "outperforming": 23, "total": 47, "window_days": 90, "btc_change_pct": -4.2, "source": "coingecko+yahoo"}


class _Clock(datetime):
    """El reloj de fetch_market_data (profile_as_of, antigüedad de las barras) a la fecha del mundo simulado."""
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture()
def v1world(world, monkeypatch):
    monkeypatch.setattr(fm, "datetime", _Clock)
    world.infos.update({"AAPL": INFO, "IPGP": dict(INFO, sector="Industrials")})
    monkeypatch.setattr(fm, "fetch_ishares_fund_facts", lambda url: dict(FACTS))
    monkeypatch.setattr(fm, "STAKING_PROVIDERS", {"eth_lido": lambda: dict(LIDO)})
    monkeypatch.setattr(fm, "build_altcoin_season", lambda prev=None: dict(ALT))
    monkeypatch.setattr(fm.time, "sleep", lambda s: None)
    world.decl.pop("IPGP", None)
    return world


def v1_reference():
    """Lo que v1 publicaría para estas listas, con sus mismas funciones (como en fm._main)."""
    stocks = fm.build_list(SPEC["stocks"])
    stocks = fm.attach_profiles(stocks, {}, fetch=fm.fetch_stock_profile)
    stocks, fx, _ = fm.attach_usd(stocks, {})
    return fm.sanitize_for_json({
        "heatmap": fm.build_list(SPEC["heatmap"]), "sector_heatmap": fm.build_list(SPEC["sector_heatmap"]), "stocks": stocks,
        "funds": fm.attach_fund_extras(fm.build_list(SPEC["funds"])), "benchmarks": fm.build_benchmarks(), "staking": fm.build_staking({}),
        "fx_usd": fx})


def site(tmp_path, name, **kw):
    out, _ = gen(tmp_path, name, extras=SPEC, **kw)
    return out


def test_paridad_con_v1(v1world, tmp_path):
    out = site(tmp_path, "a")
    doc, v1 = jl(out, "extras.json"), v1_reference()
    for key in ("heatmap", "sector_heatmap", "benchmarks", "staking", "fx_usd"):
        assert doc[key] == v1[key], key
    assert doc["heatmap"][0]["region"] == "Americas"
    price_keys = set(sc._PRICE_ROW)
    by = {r["symbol"]: r for r in v1["stocks"]}
    assert [r["symbol"] for r in doc["stocks"]] == ["IPGP"]                       # AAPL ya lo publica el registro
    assert doc["stocks"][0] == {k: v for k, v in by["IPGP"].items() if k in price_keys}
    for sym, row in by.items():
        assert doc["fundamentals"][sym] == {k: v for k, v in row.items() if k not in price_keys}, sym
    assert doc["fundamentals"]["AAPL"]["market_cap_usd"] == 3_000_000_000_000 and doc["fundamentals"]["AAPL"]["fcf_yield"] == 3.33
    fund = v1["funds"][0]
    assert doc["funds"]["SWDA.L"] == {"facts": fund["facts"], "analytics": fund["analytics"]}
    assert doc["health"]["profiles"]["with_data"] == 2 and doc["health"]["stale_symbols"] == []
    assert jl(out, "macro.json")["market_mood"]["altcoin_season"] == ALT
    assert "extras.json" in jl(out, "manifest.json")["files"] and "extras.json" in jl(out, "manifest-root.json")["files"]
    errors, _ = sc.check_site(str(out / "v2"), REG, today=NOW.date())
    assert errors == []


def test_sin_spec_no_hay_extras(v1world, tmp_path):
    out, _ = gen(tmp_path, "a")
    assert not exists(out, "extras.json") and "altcoin_season" not in jl(out, "macro.json")["market_mood"]


def test_cadencia_lo_caro_no_se_repite(v1world, tmp_path, monkeypatch):
    a = site(tmp_path, "a")
    calls = []
    monkeypatch.setattr(fm, "build_altcoin_season", lambda prev=None: calls.append("alt") or dict(ALT, value=1))
    n = v1world.profile_calls.count("IPGP")          # IPGP solo lo pide extras (no está en el registro)
    b = site(tmp_path, "b", prev=a, now=NOW + timedelta(hours=1))
    assert v1world.profile_calls.count("IPGP") == n and calls == []
    assert jl(b, "extras.json")["fundamentals"] == jl(a, "extras.json")["fundamentals"]
    assert jl(b, "extras.json")["funds"] == jl(a, "extras.json")["funds"]
    assert jl(b, "macro.json")["market_mood"]["altcoin_season"] == ALT
    d = site(tmp_path, "c", prev=b, now=NOW + timedelta(hours=7))
    assert v1world.profile_calls.count("IPGP") == n + 1 and calls == ["alt"]
    assert jl(d, "macro.json")["market_mood"]["altcoin_season"]["value"] == 1


def test_fallo_de_las_fuentes_conserva_lo_anterior(v1world, tmp_path, monkeypatch):
    a = site(tmp_path, "a")
    v1world.fail.update({"SPY", "IPGP", "^GSPC", "URTH"})
    v1world.infos.clear()

    def boom(*a, **k):
        raise RuntimeError("caído")
    monkeypatch.setattr(fm, "STAKING_PROVIDERS", {"eth_lido": boom})
    monkeypatch.setattr(fm, "build_altcoin_season", boom)
    monkeypatch.setattr(fm, "fetch_ishares_fund_facts", lambda url: {})
    b = site(tmp_path, "b", prev=a, now=NOW + timedelta(hours=7))
    old, new = jl(a, "extras.json"), jl(b, "extras.json")
    assert new["heatmap"][0] == dict(old["heatmap"][0], stale=True, stale_since=old["heatmap"][0]["as_of"])
    assert new["stocks"][0]["stale"] and new["health"]["stale_symbols"] == ["IPGP", "SPY"]
    assert new["benchmarks"] == old["benchmarks"]
    assert new["staking"]["eth_lido"]["stale"] is True and new["staking"]["eth_lido"]["apr"] == 2.3
    assert new["fundamentals"] == old["fundamentals"] and new["funds"]["SWDA.L"]["facts"] == FACTS
    assert new["refreshed"]["profiles"] == old["refreshed"]["profiles"]             # nada fresco: se reintenta en el run siguiente


def test_una_entrada_invalida_no_bloquea_el_feed(v1world, tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "fetch_ishares_fund_facts", lambda url: dict(FACTS, benchmark="<b>x</b>"))
    out = site(tmp_path, "a")
    doc = jl(out, "extras.json")
    assert "SWDA.L" not in doc["funds"] and doc["heatmap"]
    errors, _ = sc.check_site(str(out / "v2"), REG, today=NOW.date())
    assert errors == []


def test_el_validador_rechaza_claves_nuevas_y_la_desaparicion(v1world, tmp_path):
    a = site(tmp_path, "a")
    doc = jl(a, "extras.json")
    ctx = sc.Ctx(REG, NOW.date())
    assert sc.EXTRAS_SPEC(doc, ctx) is None
    assert sc.EXTRAS_SPEC(dict(doc, isin="x"), ctx)
    bad = json.loads(json.dumps(doc))
    bad["funds"]["SWDA.L"]["facts"]["url"] = "https://example.com"
    assert sc.EXTRAS_SPEC(bad, ctx)
    b, _ = gen(tmp_path, "b", prev=a, now=NOW + timedelta(hours=1))
    errors, _ = sc.check_site(str(b / "v2"), REG, str(a / "v2"), today=NOW.date())
    assert any("extras.json" in e for e in errors)


def test_main_publica_extras(v1world, tmp_path, monkeypatch):
    import feed_v2 as f2
    monkeypatch.setattr(ex, "v1_spec", lambda: SPEC)
    monkeypatch.setattr(c, "load_registry_doc", lambda path: (REG, {}))
    monkeypatch.setattr(fm, "configure_yf_cache", lambda: None)
    assert f2.main(["--out", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "extras.json").is_file()


def test_las_listas_de_v1_caben():
    spec = ex.v1_spec()
    assert len(spec["heatmap"]) <= 40 and len(spec["sector_heatmap"]) <= 20 and len(spec["stocks"]) <= 60 and len(spec["funds"]) <= 20
    assert c.classify_path("extras.json") == ("extras", None, None)
