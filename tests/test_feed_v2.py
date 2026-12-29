"""Feed v2, paso 2: generador (histórico incremental, niveles, símbolos muertos, divisa/unidad, cripto, macro, noticias, salud).
Todo con datos sintéticos y Yahoo/CoinGecko/FRED simulados: ningún test sale a Internet."""
import json
import math
import os
import zlib
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

import feed_v2 as f2
import feed_v2_common as c
import fetch_market_data as fm

from v2_world import END, NOW, REG, exists, gen, jl, mk, sha


# ------------------------------------------------------------------ primer run
def test_primer_run_publica_el_contrato_v2(world, tmp_path):
    out, run = gen(tmp_path, "s1")
    for rel in ("index.json", "manifest.json", "macro.json", "news.json", "health.json", "s/AAPL/latest.json", "s/AAPL/d/2026.json",
                "s/AAPL/d/2017.json", "s/AAPL/i.json", "s/^GSPC/latest.json", "s/EURUSD=X/latest.json"):
        assert exists(out, rel), rel
    assert not exists(out, "s/EIMI.L/i.json")                                  # intradía solo hot
    assert not exists(out, "s/AAPL/d/2016.json")                               # solo HISTORY_YEARS años (2017..2026)
    lat = jl(out, "s/AAPL/latest.json")
    assert set(lat) == {"schema", "s", "kind", "name", "currency", "unit", "price_unit_divisor", "price", "change_pct", "change_pct_7d",
                        "volume_ratio", "sparkline", "as_of", "generated_at"}
    assert lat["schema"] == 2 and lat["as_of"] == "2026-10-23" and lat["generated_at"] == "2026-10-26T12:00:00Z"
    assert len(lat["sparkline"]) == 30 and lat["sparkline"][-1] == lat["price"]
    sw = jl(out, "s/SWDA.L/latest.json")                                       # BE-01: GBp explícito, nunca GBP
    assert (sw["currency"], sw["unit"], sw["price_unit_divisor"]) == ("GBp", "subunit", 100)
    assert (jl(out, "s/^GSPC/latest.json")["unit"], jl(out, "s/EURUSD=X/latest.json")["unit"]) == ("points", "rate")
    y = jl(out, "s/AAPL/d/2026.json")
    assert set(y) == {"schema", "s", "y", "currency", "unit", "d", "o", "h", "l", "c", "v"} and y["y"] == 2026 and y["s"] == "AAPL"
    assert y["d"] == sorted(set(y["d"])) and all(l <= cl <= h for l, cl, h in zip(y["l"], y["c"], y["h"]))
    ix = jl(out, "index.json")
    assert [r["s"] for r in ix["symbols"]] == [e["symbol"] for e in REG]
    assert set(ix["symbols"][0]) == {"s", "kind", "name", "currency", "unit", "tier", "as_of", "status"}
    mf = jl(out, "manifest.json")
    assert mf["total_bytes"] == run.total_bytes == sum(v["bytes"] for v in mf["files"].values())
    assert all(sha(out, rel) == v["sha256"] for rel, v in mf["files"].items()) and "manifest.json" not in mf["files"]


def test_cupo_de_descargas_largas_reparte_el_alta_y_no_penaliza(world, tmp_path, monkeypatch):
    monkeypatch.setattr(f2, "BACKFILL_MAX_PER_RUN", 3)
    out, run = gen(tmp_path, "s1")
    h = jl(out, "health.json")
    yahoo = [e["symbol"] for e in REG if e["kind"] == "yahoo"]
    done = [s for s in yahoo if exists(out, "s/%s/latest.json" % s)]
    assert done == ["^GSPC", "AAPL", "SWDA.L"]                                 # hot primero, en el orden del registro
    assert h["counts"]["backfilled"] == 3 and h["counts"]["deferred"] == 4 and h["counts"]["failed"] == 0
    assert all(h["symbols"][s]["fail_streak"] == 0 for s in yahoo)             # aplazar no cuenta como fallo
    nxt, _ = gen(tmp_path, "s2", prev=out, now=NOW + timedelta(hours=6))
    assert sum(exists(nxt, "s/%s/latest.json" % s) for s in yahoo) == 6      # los hot ya hechos se refrescan; entran 3 más (EURUSD=X, GC=F, EIMI.L)


# ------------------------------------------------------------------ incremental
def test_segundo_run_pide_solo_un_mes_y_no_reescribe_los_anos_cerrados(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    n1 = len(world.calls)
    world.calls.clear()
    world.end = date(2026, 10, 27)                                             # avanza el mercado: hay una barra nueva
    out2, run2 = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6))
    daily = [(s, p) for s, p, i in world.calls if i == "1d"]
    assert daily and all(p == "1mo" for _, p in daily)                         # histórico incremental: ~1 mes, no 10 años
    assert {s for s, _ in daily} == {"^GSPC", "AAPL", "SWDA.L", "EURUSD=X", "GC=F", "EIMI.L"}      # EIMI.L (warm) entra: Londres ha cerrado entre medias; USDJPY=X no
    assert n1 > len(world.calls)
    assert jl(out2, "s/AAPL/latest.json")["as_of"] == "2026-10-27"
    assert len(jl(out2, "s/AAPL/d/2026.json")["d"]) == len(jl(out1, "s/AAPL/d/2026.json")["d"]) + 2   # lunes y martes
    for y in range(2017, 2026):                                                # años cerrados: mismos bytes
        assert sha(out1, "s/AAPL/d/%d.json" % y) == sha(out2, "s/AAPL/d/%d.json" % y)
    assert sha(out1, "s/USDJPY=X/d/2026.json") == sha(out2, "s/USDJPY=X/d/2026.json")      # no tocaba: copia byte a byte
    assert run2.yahoo_calls == len(world.calls)


def test_warm_se_refresca_pasadas_20_horas(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    world.calls.clear()
    gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=21))
    assert {"EIMI.L", "USDJPY=X"} <= {s for s, _, _ in world.calls}


def test_fusion_por_fecha_la_barra_nueva_corrige_a_la_antigua(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    world.scale["AAPL"] = 1.0
    old_last = jl(out1, "s/AAPL/d/2026.json")["c"][-1]
    # Yahoo revisa el cierre de la última barra un 0,5 % (dentro de la tolerancia de rebase) y no hay barra nueva
    orig = world.price
    world.price = lambda sym, d: orig(sym, d) * (1.005 if (sym == "AAPL" and d == END) else 1.0)
    out2, _ = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6))
    y = jl(out2, "s/AAPL/d/2026.json")
    assert y["d"] == sorted(set(y["d"]))
    assert y["c"][-1] == pytest.approx(old_last * 1.005, rel=1e-5)


def test_rebase_por_split_baja_la_serie_entera_otra_vez(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    before = jl(out1, "s/AAPL/d/2020.json")["c"][0]
    world.scale["AAPL"] = 0.5                                                  # split 2:1: Yahoo reescribe todo el pasado
    world.calls.clear()
    # REQUISITO CAMBIADO (FIXES_SPLITS_AUTO): sin split anunciado, el símbolo se retiene; aquí solo se prueba la descarga entera (test_splits_e2e.py: el resto).
    out2, run = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6), allow_regression=True)
    assert ("AAPL", "1mo", "1d") in world.calls and ("AAPL", "10y", "1d") in world.calls
    assert jl(out2, "s/AAPL/d/2020.json")["c"][0] == pytest.approx(before * 0.5, rel=1e-5)
    assert jl(out2, "health.json")["problems"]["rebased"] == ["AAPL"]


def test_cambios_pequenos_no_disparan_el_rebase(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    world.scale["AAPL"] = 1.01                                                 # 1 % < tolerancia del 2 %
    world.calls.clear()
    _, run = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6))
    assert ("AAPL", "10y", "1d") not in world.calls


def test_hueco_largo_usa_un_periodo_mayor():
    assert [f2.period_for_gap(g) for g in (0, 20, 21, 80, 81, 170, 171, 350, 351, 1700, 1701)] == \
        ["1mo", "1mo", "3mo", "3mo", "6mo", "6mo", "1y", "1y", "5y", "5y", "10y"]


# ------------------------------------------------------------------ símbolos muertos y averiados
def test_un_simbolo_que_falla_conserva_lo_anterior_marcado_stale_y_no_bloquea(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    world.fail.add("AAPL")
    out2, run = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6))
    lat = jl(out2, "s/AAPL/latest.json")
    assert lat["stale"] is True and lat["stale_since"] == "2026-10-23" and lat["price"] == jl(out1, "s/AAPL/latest.json")["price"]
    assert not exists(out2, "s/AAPL/i.json")                                   # el intradía de ayer no se arrastra
    assert sha(out1, "s/AAPL/d/2024.json") == sha(out2, "s/AAPL/d/2024.json")
    h = jl(out2, "health.json")
    assert h["symbols"]["AAPL"]["fail_streak"] == 1 and h["symbols"]["AAPL"]["status"] == "active" and h["problems"]["failed"] == {"AAPL": "http_error"}
    assert exists(out2, "s/^GSPC/latest.json") and not jl(out2, "s/^GSPC/latest.json").get("stale")      # el resto sigue


def test_cinco_fallos_seguidos_dejan_el_simbolo_invalid_y_se_reintenta_cada_semana(world, tmp_path):
    prev, t = gen(tmp_path, "s0")[0], NOW
    world.fail.add("AAPL")
    for i in range(1, 6):
        t += timedelta(hours=6)
        prev, _ = gen(tmp_path, "s%d" % i, prev=prev, now=t)
    st = jl(prev, "health.json")["symbols"]["AAPL"]
    assert (st["status"], st["fail_streak"]) == ("invalid", 5)
    assert jl(prev, "index.json")["symbols"][1]["status"] == "invalid"
    world.calls.clear()
    t += timedelta(hours=6)
    prev, _ = gen(tmp_path, "s6", prev=prev, now=t)
    assert "AAPL" not in {s for s, _, _ in world.calls}                        # invalid: no se pide a diario
    world.fail.clear()
    world.end = date(2026, 10, 30)
    t += timedelta(days=7)
    prev, _ = gen(tmp_path, "s7", prev=prev, now=t)
    st = jl(prev, "health.json")["symbols"]["AAPL"]
    assert (st["status"], st["fail_streak"]) == ("active", 0)                  # se recupera solo
    assert not jl(prev, "s/AAPL/latest.json").get("stale")


def test_el_stale_caduca_a_los_30_dias_y_el_historico_se_conserva(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    world.fail.add("AAPL")
    out2, _ = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(days=35))
    assert not exists(out2, "s/AAPL/latest.json") and exists(out2, "s/AAPL/d/2026.json")
    assert jl(out2, "index.json")["symbols"][1]["as_of"] is None


def test_caida_global_de_yahoo_no_penaliza_a_nadie(world, tmp_path):
    reg = [mk("S%d" % i) for i in range(12)]
    world.decl.update({e["symbol"]: e for e in reg})
    out1, _ = gen(tmp_path, "s1", registry=reg)
    world.fail.update(e["symbol"] for e in reg)
    out2, run = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6), registry=reg)
    h = jl(out2, "health.json")
    assert h["counts"]["outage"] == 1 and all(v["fail_streak"] == 0 for v in h["symbols"].values())
    assert all(jl(out2, "s/S%d/latest.json" % i)["stale"] for i in range(12))


def test_429_sostenido_aplaza_el_resto_sin_penalizar(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    world.stop_after = len(world.calls) + 2
    out2, run = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6))
    h = jl(out2, "health.json")
    assert h["counts"]["deferred"] >= 1 and h["counts"]["failed"] == 0
    assert all(v["fail_streak"] == 0 for v in h["symbols"].values())
    assert all(exists(out2, "s/%s/latest.json" % e["symbol"]) for e in REG if e["kind"] == "yahoo")


def test_simbolo_dormant_del_registro_no_se_pide_nunca(world, tmp_path):
    reg = [dict(e, status="dormant") if e["symbol"] == "GC=F" else e for e in REG]
    out1, _ = gen(tmp_path, "s1", registry=reg)
    assert not any(s == "GC=F" for s, _, _ in world.calls) and not exists(out1, "s/GC=F/latest.json")
    assert [r["status"] for r in jl(out1, "index.json")["symbols"] if r["s"] == "GC=F"] == ["dormant"]


def test_el_presupuesto_de_tiempo_corta_el_run(world, tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "_DEADLINE", 0.0)                                  # ya vencido
    out, _ = gen(tmp_path, "s1")
    assert world.calls == [] and jl(out, "health.json")["run"]["budget_exhausted"] is True
    assert jl(out, "health.json")["counts"]["deferred"] == 7


# ------------------------------------------------------------------ divisa y unidad (BE-01)
@pytest.mark.parametrize("sym,observed,registro", [("SWDA.L", "GBP", "GBp/subunit"), ("AAPL", "EUR", "USD/currency"), ("SWDA.L", None, "GBp/subunit"),
                                                   ("EIMI.L", "GBp", "USD/currency")])
def test_divisa_o_unidad_distinta_a_la_declarada_no_se_publica(world, tmp_path, sym, observed, registro):
    world.currency[sym] = observed
    out, run = gen(tmp_path, "s1")
    assert not exists(out, "s/%s/latest.json" % sym) and not exists(out, "s/%s/d/2026.json" % sym)
    h = jl(out, "health.json")
    # lo que Yahoo informó (divisa de 3-4 letras o null), sin texto libre; el motivo del fallo es la clase cerrada `unit`
    assert h["problems"]["unit_mismatch"] == {sym: {"registro": registro, "yahoo": observed}} and h["problems"]["failed"] == {sym: "unit"}
    assert h["symbols"][sym]["fail_streak"] == 1
    assert exists(out, "s/^GSPC/latest.json")


def test_unit_mismatch_cuenta_como_fallo_aunque_haya_caida_global(world, tmp_path):
    reg = [mk("S%d" % i) for i in range(12)]
    world.decl.update({e["symbol"]: e for e in reg})
    for e in reg:
        world.currency[e["symbol"]] = "GBP"
    out, _ = gen(tmp_path, "s1", registry=reg)
    h = jl(out, "health.json")
    assert h["counts"]["unit_mismatch"] == 12 and all(v["fail_streak"] == 1 for v in h["symbols"].values())


def test_alias_de_la_misma_subunidad_se_acepta(world, tmp_path):
    world.currency["SWDA.L"] = "GBX"                                           # misma unidad que GBp
    out, _ = gen(tmp_path, "s1")
    assert jl(out, "s/SWDA.L/latest.json")["currency"] == "GBp"


def test_indices_y_divisas_no_se_comprueban_contra_yahoo(world, tmp_path):
    world.currency["^GSPC"] = "XXX"
    world.currency["EURUSD=X"] = None
    out, _ = gen(tmp_path, "s1")
    assert exists(out, "s/^GSPC/latest.json") and exists(out, "s/EURUSD=X/latest.json")


def test_check_unit_directo():
    assert f2.check_unit(mk("A", "subunit", "GBp"), "GBp") is None
    assert "GBP" in f2.check_unit(mk("A", "subunit", "GBp"), "GBP")
    assert f2.check_unit(mk("A", "currency", "USD"), None) is None
    assert f2.check_unit(mk("A", "subunit", "GBp"), None)


# ------------------------------------------------------------------ barras
def _df(rows, tz=None):
    idx = pd.DatetimeIndex([pd.Timestamp(r[0]) for r in rows])
    return pd.DataFrame({"Open": [r[1] for r in rows], "High": [r[2] for r in rows], "Low": [r[3] for r in rows], "Close": [r[4] for r in rows],
                         "Volume": [r[5] for r in rows]}, index=idx)


def test_bars_from_df_descarta_y_repara():
    nan = float("nan")
    today = date(2026, 10, 26)
    df = _df([("2026-10-19", 10, 11, 9, 10.5, 100),
              ("2026-10-20", 10, 10.2, 9.9, 0.0, 100),            # cierre 0: fuera
              ("2026-10-21", 10, 11, 9, nan, 100),                 # NaN: fuera
              ("2026-10-22", 10, 10.1, 10.05, 10.5, nan),          # high < close y low > open: se repara; volumen NaN -> 0
              ("2026-10-23", 5, 5, 5, -3.0, 1),                    # cierre negativo: fuera
              ("2026-10-24", 9, 12, 8, 10, 7),
              ("2026-12-31", 9, 12, 8, 10, 7)])                    # fecha futura: fuera
    bars = f2.bars_from_df(df, today)
    assert [b["d"] for b in bars] == ["2026-10-19", "2026-10-22", "2026-10-24"]
    assert all(b["l"] <= b["o"] and b["l"] <= b["c"] <= b["h"] and b["o"] <= b["h"] for b in bars) and bars[1]["v"] == 0


def test_merge_y_rebase_ratio():
    old = [{"d": "2026-01-0%d" % i, "c": 10.0 * i} for i in range(1, 6)]
    new = [{"d": "2026-01-0%d" % i, "c": 5.0 * i} for i in range(3, 8)]
    assert f2.rebase_ratio(old, new) == 2.0 and f2.rebase_ratio(old, new[3:]) is None
    m = f2.merge_bars([{"d": "a", "c": 1}, {"d": "b", "c": 2}], [{"d": "b", "c": 3}, {"d": "c", "c": 4}])
    assert [(b["d"], b["c"]) for b in m] == [("a", 1), ("b", 3), ("c", 4)]


# ------------------------------------------------------------------ cripto
def coin(i, **kw):
    r = {"id": "coin-%d" % i, "symbol": "c%d" % i, "name": "Coin %d" % i, "current_price": 1.5 + i, "market_cap": 1e9 - i, "market_cap_rank": i + 1,
         "total_volume": 5e6, "price_change_percentage_24h_in_currency": 1.234, "price_change_percentage_7d_in_currency": -2.5,
         "last_updated": "2026-10-26T11:58:00.000Z"}
    r.update(kw)
    return r


def test_cripto_una_llamada_de_250_y_campos_validados(world, tmp_path, monkeypatch):
    seen = []

    def cg(params, tries=3):
        seen.append(dict(params))
        return [coin(i) for i in range(250)] + [coin(900, id="Bad Id!"), coin(901, current_price=0), coin(902, symbol="x/y"),
                                                 coin(903, name="<script>alert(1)</script>"), "basura", coin(904, current_price="1e500")]
    monkeypatch.setattr(fm, "_cg_markets", cg)
    out, run = gen(tmp_path, "s1")
    # REQUISITO CAMBIADO (IMPL2): el lote del top sigue siendo UNA llamada; además, una vez al día UTC, el altcoin season en sombra pide las 4 categorías
    # de exclusión de v1 (fm._alt_excluded_ids). Ninguna otra llamada a /coins/markets.
    lots = [p for p in seen if "category" not in p]
    assert len(lots) == 1 and lots[0]["per_page"] == 250 and lots[0]["vs_currency"] == "usd"
    assert sorted(p["category"] for p in seen if "category" in p) == sorted(fm.ALT_EXCLUDE_CATEGORIES)
    cr = jl(out, "crypto/latest.json")
    assert (cr["currency"], cr["unit"], cr["count"]) == ("USD", "currency", 250) and len(cr["coins"]) == 250
    assert cr["coins"][0] == {"id": "coin-0", "symbol": "C0", "name": "Coin 0", "rank": 1, "price": 1.5, "change_24h_pct": 1.23,
                              "change_7d_pct": -2.5, "market_cap": 1e9, "volume_24h": 5e6, "as_of": "2026-10-26"}
    assert not any("<" in co["name"] for co in cr["coins"])


def test_normalize_coins_descarta_lo_hostil():
    rows = [coin(1, id="../../etc"), coin(2, symbol="A" * 16), coin(3, current_price=float("nan")), coin(4, current_price=-1),
            coin(5, name="<img src=x onerror=alert(1)>"), coin(6, name=""), coin(7, price_change_percentage_24h_in_currency=1e9),
            coin(8, market_cap_rank="1"), coin(9, id=None), None, 5]
    out = f2.normalize_coins(rows, date(2026, 10, 26))
    assert [co["id"] for co in out] == ["coin-7", "coin-8"]                    # coin-5: el nombre era solo marcado y queda vacío
    assert out[0]["change_24h_pct"] is None and out[1]["rank"] is None
    assert f2.normalize_coins([coin(1, name="Ok <b>bold</b> &lt;i&gt;")], date(2026, 10, 26))[0]["name"] == "Ok bold"


def test_cripto_caida_reutiliza_el_anterior_marcado_stale_hasta_7_dias(world, tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "_cg_markets", lambda params, tries=3: [coin(i) for i in range(30)])
    out1, _ = gen(tmp_path, "s1")
    monkeypatch.setattr(fm, "_cg_markets", lambda params, tries=3: (_ for _ in ()).throw(TimeoutError("x")))
    out2, _ = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(days=2))
    assert jl(out2, "crypto/latest.json")["stale"] is True and jl(out2, "crypto/latest.json")["count"] == 30
    out3, _ = gen(tmp_path, "s3", prev=out1, now=NOW + timedelta(days=9))
    assert not exists(out3, "crypto/latest.json")


def test_cripto_del_registro_que_no_esta_en_el_lote_queda_dormant_not_listed_sin_bloquear(world, tmp_path, monkeypatch, capsys):
    import sanity_check_v2 as sc
    reg = REG + [mk("TON", kind="crypto", name="Toncoin", tier="warm")]                  # BTC y ETH sí están en el lote simulado; TON no
    out, _ = gen(tmp_path, "s1", registry=reg)
    h = jl(out, "health.json")
    assert h["symbols"]["TON"] == {"status": "dormant", "reason": "not_listed", "fail_streak": 0, "tier": "warm"}
    assert "BTC" not in h["symbols"] and "ETH" not in h["symbols"]
    assert {r["s"]: r["status"] for r in jl(out, "index.json")["symbols"]}["TON"] == "dormant"
    assert {r["s"]: r["status"] for r in jl(out, "index.json")["symbols"]}["BTC"] == "active"
    assert "(dormant, not_listed): ['TON']" in capsys.readouterr().err
    errs, warns = sc.check_site(str(out / "v2"), reg, None, today=date(2026, 10, 27))
    assert errs == [] and any("not_listed" in str(w) and "TON" in str(w) and not isinstance(w, sc.Alert) for w in warns)      # aviso, nunca alerta ni error
    assert exists(out, "crypto/latest.json") and exists(out, "s/AAPL/latest.json")                                              # no bloquea nada


def test_cripto_no_listada_se_recupera_sola_cuando_vuelve_al_lote(world, tmp_path, monkeypatch):
    reg = REG + [mk("TON", kind="crypto", name="Toncoin", tier="warm")]
    out1, _ = gen(tmp_path, "s1", registry=reg)
    assert jl(out1, "health.json")["symbols"]["TON"]["status"] == "dormant"
    monkeypatch.setattr(fm, "_cg_markets", lambda params, tries=3: [coin(i) for i in range(30)] + [coin(40, id="the-open-network", symbol="ton", name="Toncoin")]
                        + [coin(41, id="bitcoin", symbol="btc", name="Bitcoin"), coin(42, id="ethereum", symbol="eth", name="Ethereum")])
    out2, _ = gen(tmp_path, "s2", prev=out1, now=NOW + timedelta(hours=6), registry=reg)
    assert "TON" not in jl(out2, "health.json")["symbols"] and {r["s"]: r["status"] for r in jl(out2, "index.json")["symbols"]}["TON"] == "active"


def test_si_coingecko_falla_no_se_marca_ninguna_cripto_como_no_listada(world, tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "_cg_markets", lambda params, tries=3: (_ for _ in ()).throw(TimeoutError("x")))
    out, _ = gen(tmp_path, "s1")
    h = jl(out, "health.json")
    assert not any(v.get("reason") for v in h["symbols"].values()) and {r["status"] for r in jl(out, "index.json")["symbols"]} == {"active"}


def test_cripto_pausada_en_el_registro_no_se_marca_not_listed(world, tmp_path):
    reg = REG + [mk("TON", kind="crypto", name="Toncoin", status="dormant")]
    out, _ = gen(tmp_path, "s1", registry=reg)
    assert "TON" not in jl(out, "health.json")["symbols"]                               # ya la pausó el dueño: no hay nada que anotar


def test_cripto_con_pocas_monedas_no_se_publica(world, tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "_cg_markets", lambda params, tries=3: [coin(i) for i in range(5)])
    out, _ = gen(tmp_path, "s1")
    assert not exists(out, "crypto/latest.json")


# ------------------------------------------------------------------ macro y noticias
def test_macro_fx_usd_sale_de_los_pares_del_registro(world, tmp_path):
    out, _ = gen(tmp_path, "s1")
    m = jl(out, "macro.json")
    assert set(m) == {"schema", "generated_at", "fx_usd", "rates", "cpi", "cpi_meta", "market_mood", "calendar"}
    jpy = jl(out, "s/USDJPY=X/latest.json")["price"]
    assert m["fx_usd"]["USD"] == 1.0 and m["fx_usd"]["EUR"] == jl(out, "s/EURUSD=X/latest.json")["price"]
    assert m["fx_usd"]["JPY"] == pytest.approx(1 / jpy, rel=1e-6)
    assert m["market_mood"]["vix"]["value"] == 15.0 and m["calendar"] == []


def test_macro_no_usa_pares_stale_ni_fuera_de_rango(world, tmp_path):
    run = f2.Run(REG, str(tmp_path / "x"), None, NOW)
    run.latest = {"EURUSD=X": {"price": 1.1, "stale": True}, "USDJPY=X": {"price": 0.0}, "GBPUSD=X": {"price": 1.3}}
    reg = REG + [mk("GBPUSD=X", "rate", "USD")]
    run.registry = reg
    assert run.fx_usd() == {"USD": 1.0, "GBP": 1.3}


def test_calendario_macro_solo_con_fred_y_filtrado(world, tmp_path, monkeypatch):
    class Res:
        def raise_for_status(self): pass
        def json(self): return {"release_dates": [
            {"release_id": 10, "release_name": "Consumer Price Index", "date": "2026-11-12"},
            {"release_id": 11, "release_name": "Something Irrelevant", "date": "2026-11-13"},
            {"release_id": 50, "release_name": "Employment Situation", "date": "2026-11-06"},
            {"release_id": 10, "release_name": "Consumer Price Index", "date": "2026-10-01"},      # pasada
            {"release_id": 10, "release_name": "Consumer Price Index", "date": "mañana"},
            {"release_id": 101, "release_name": "FOMC Press Release", "date": "2026-11-12"}]}      # FRED la fecha a diario: se ignora
    seen = []
    monkeypatch.setattr(f2.requests, "get", lambda url, **k: seen.append((url, k)) or Res())
    assert f2.build_calendar(date(2026, 10, 26)) == []                          # sin clave: ni una petición
    assert seen == []
    monkeypatch.setattr(fm, "FRED_API_KEY", "clave")
    cal = f2.build_calendar(date(2026, 10, 26))
    assert cal == [{"date": "2026-11-06", "event": "US Employment Situation"}, {"date": "2026-11-12", "event": "US CPI"}]
    monkeypatch.setattr(f2.requests, "get", lambda url, **k: (_ for _ in ()).throw(RuntimeError("clave=clave")))
    assert f2.build_calendar(date(2026, 10, 26)) == []


def test_las_decisiones_de_la_fed_salen_de_la_lista_oficial(monkeypatch):
    class Res:
        def raise_for_status(self): pass
        def json(self): return {"release_dates": [{"release_name": "FOMC Press Release", "date": "2027-01-%02d" % d} for d in (4, 5, 6)]}
    monkeypatch.setattr(f2.requests, "get", lambda url, **k: Res())
    monkeypatch.setattr(fm, "FRED_API_KEY", "clave")
    assert f2.build_calendar(date(2027, 1, 4)) == [{"date": "2027-01-27", "event": "FOMC decision"}]


def test_el_calendario_recorre_todas_las_paginas_de_fred(monkeypatch):
    daily = [{"release_name": "Commercial Paper", "date": "2026-12-30"}] * 1000
    last = [{"release_name": "Consumer Price Index", "date": "2027-01-13"}]
    offsets = []

    class Res:
        def __init__(self, rows): self.rows = rows
        def raise_for_status(self): pass
        def json(self): return {"release_dates": self.rows}

    def get(url, **k):
        offsets.append(k["params"]["offset"])
        return Res(daily if k["params"]["offset"] == 0 else last)

    monkeypatch.setattr(f2.requests, "get", get)
    monkeypatch.setattr(fm, "FRED_API_KEY", "clave")
    cal = f2.build_calendar(date(2026, 12, 29))
    assert {"date": "2027-01-13", "event": "US CPI"} in cal and offsets == [0, 1000]


def test_noticias_usan_simbolos_codificados_y_el_campo_watchlist(world, tmp_path, monkeypatch):
    urls = []

    def feed(url, limit=8):
        urls.append(url)
        return [{"title": "Titular %d %s" % (len(urls), url[-12:]), "link": "https://e.com/%d" % len(urls), "source": "S", "published": "p"}]
    monkeypatch.setattr(fm, "parse_feed", feed)
    reg = REG + [mk("BRK-B")]
    out, _ = gen(tmp_path, "s1", registry=reg)
    n = jl(out, "news.json")
    assert set(n) == {"schema", "generated_at", "general", "watchlist"} and "positions" not in n
    assert any("s=BRK-B&" in u for u in urls) and any("s=AAPL&" in u for u in urls)
    assert sum("s=%5EGSPC&" in u for u in urls) == 1                            # solo el feed general constante: los índices no llevan titulares propios
    assert {w["symbol"] for w in n["watchlist"]} >= {"AAPL", "BRK-B"} and all(set(w) >= {"symbol", "asset_name", "title", "link"} for w in n["watchlist"])


def test_noticias_url_de_simbolo_peligroso_no_se_construye():
    with pytest.raises(ValueError):
        c.quote_symbol("AAPL&s=EVIL")
    assert f2.YAHOO_RSS.format(c.quote_symbol("^GSPC")).count("%5EGSPC") == 1


def test_noticias_cripto_filtradas_por_el_registro_publico(world, tmp_path, monkeypatch):
    def feed(url, limit=8):
        if "coindesk" in url or "cointelegraph" in url:
            return [{"title": "Bitcoin sube", "link": "https://e.com/a", "source": "S", "published": "p"},
                    {"title": "Una moneda fuera del registro sube", "link": "https://e.com/b", "source": "S", "published": "p"}]
        return []
    monkeypatch.setattr(fm, "parse_feed", feed)
    out, _ = gen(tmp_path, "s1")
    w = jl(out, "news.json")["watchlist"]
    assert [x["symbol"] for x in w] == ["BTC"]                                  # solo lo que está en el registro neutro


# ------------------------------------------------------------------ salud y utilidades
def test_health_lleva_peticiones_estado_y_problemas(world, tmp_path):
    out, run = gen(tmp_path, "s1")
    h = jl(out, "health.json")
    # REQUISITO CAMBIADO (IMPL2): clave nueva, aditiva, `crypto_history` (resumen del historial cripto propio) al final.
    assert list(h) == ["schema", "generated_at", "run", "counts", "problems", "symbols", "crypto_history"]
    assert h["run"]["yahoo_calls"] == len(world.calls) and h["counts"]["registry"] == 9 and h["counts"]["published"] == 7
    assert set(h["symbols"]["AAPL"]) == {"status", "fail_streak", "last_ok", "last_try", "tier"}
    assert set(h["problems"]) == {"unit_mismatch", "failed", "rebased", "deferred", "frozen", "suspect", "dropped_bars"}


def test_simbolo_congelado_se_marca_delisted(world, tmp_path):
    world.end = date(2026, 8, 1)                                               # última barra de hace 86 días
    out, _ = gen(tmp_path, "s1")
    h = jl(out, "health.json")
    assert h["symbols"]["AAPL"]["status"] == "delisted" and "AAPL" in h["problems"]["frozen"]
    assert not exists(out, "s/AAPL/latest.json")


def test_generate_no_borra_un_directorio_con_contenido(world, tmp_path):
    d = tmp_path / "x" / "v2"
    d.mkdir(parents=True)
    (d / "importante.txt").write_text("no tocar")
    with pytest.raises(FileExistsError):
        f2.generate(REG, str(d), None, now=NOW)
    assert (d / "importante.txt").read_text() == "no tocar"


def test_salida_determinista_para_lo_que_no_cambia(world, tmp_path):
    a, _ = gen(tmp_path, "a")
    b, _ = gen(tmp_path, "b")
    assert sha(a, "s/AAPL/d/2024.json") == sha(b, "s/AAPL/d/2024.json") and sha(a, "s/AAPL/d/2026.json") == sha(b, "s/AAPL/d/2026.json")


def test_main_registro_invalido_sale_con_error(tmp_path, capsys):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"schema": 1, "symbols": [mk("A", "currency", "GBp")]}))
    assert f2.main(["--registry", str(p), "--out", str(tmp_path / "o")]) == 1
    assert "::error::registro inválido" in capsys.readouterr().out


def test_main_de_extremo_a_extremo(world, tmp_path, capsys, monkeypatch):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"schema": 1, "symbols": REG}))
    assert f2.main(["--registry", str(p), "--out", str(tmp_path / "o" / "v2"), "--prev", str(tmp_path / "no_existe")]) == 0
    assert "v2: 9 en el registro" in capsys.readouterr().out
    assert (tmp_path / "o" / "v2" / "manifest.json").is_file()


# ------------------------------------------------------------------ mediciones con el registro REAL (peticiones por run y tamaño total)
def test_medicion_de_peticiones_y_tamano_con_el_registro_real(world, tmp_path, capsys):
    """Cifras que se documentan en auditorias/FIXES_FEED_V2.md. Se imprimen con `pytest -s tests/test_feed_v2.py -k medicion`.
    OJO: la serie sintética lleva 6 decimales en todos los precios (más bytes que los precios reales de Yahoo, que casi siempre tienen 2-4),
    así que el tamaño es una cota superior razonable."""
    reg = c.load_registry(os.path.join(os.path.dirname(__file__), "..", "registry.json"))
    world.decl = {e["symbol"]: e for e in reg}
    yahoo = [e for e in reg if e["kind"] == "yahoo"]
    hot = [e for e in yahoo if e["tier"] == "hot"]
    rows, prev, t = [], None, NOW
    # REQUISITO CAMBIADO (activación del tramo 1, auditorias/FIXES_ACTIVAR_TRAMO1.md): con las 99 filas nuevas activas hay 339 símbolos de Yahoo activos y el cupo
    # de 80 descargas largas por run exige 5 runs de alta (80+80+80+80+19), no 3 (antes: 240 activos = 3 × 80). Las aserciones no cambian: el cupo reparte el alta
    # (las dos primeras altas, 80 cada una), y los runs de «solo hot» siguen sin descargas largas y con ≤ 2 peticiones por símbolo hot.
    # REQUISITO CAMBIADO (top 800): el número de runs de alta sale del registro (antes, 5 fijos: valía hasta 400 símbolos de Yahoo activos).
    activos = sum(e["status"] == "active" for e in yahoo)
    altas = math.ceil(activos / f2.BACKFILL_MAX_PER_RUN)
    plan = [("alta %d" % (i + 1), 1 if i else 0) for i in range(altas)] + [("solo hot (+6 h)", 6), ("hot + warm (+21 h)", 21), ("hot (+6 h)", 6)]
    for label, hours in plan:
        t += timedelta(hours=hours)
        world.calls.clear()
        out, run = gen(tmp_path, label.replace(" ", "_").replace("+", "p").replace("(", "").replace(")", ""), prev=prev, now=t, registry=reg)
        daily = sum(1 for _, p, i in world.calls if i == "1d")
        intra = sum(1 for _, p, i in world.calls if i == "5m")
        long_ = sum(1 for _, p, i in world.calls if i == "1d" and p in ("5y", "10y"))
        rows.append((label, len(world.calls), daily, intra, long_, run.total_bytes, len(run.written)))
        prev = out
    mf = jl(prev, "manifest.json")
    by_kind, gz = {}, 0
    for rel, v in mf["files"].items():
        by_kind.setdefault(c.classify_path(rel)[0], []).append(v["bytes"])
        gz += len(zlib.compress(open(os.path.join(prev, "v2", *rel.split("/")), "rb").read(), 6))
    if os.environ.get("V2_MEASURE"):                                            # V2_MEASURE=1 pytest -s tests/test_feed_v2.py -k medicion
        with capsys.disabled():
            print("\n  run                      llamadas  diarias  intradía  largas   bytes totales   ficheros")
            for r in rows:
                print("  %-24s %8d %8d %9d %7d %15d %10d" % r)
            print("  tamaño por tipo (máx / medio): " + ", ".join("%s %d/%d" % (k, max(v), sum(v) // len(v)) for k, v in sorted(by_kind.items())))
            print("  total del sitio: %d bytes (%d comprimido con zlib -6, fichero a fichero) en %d ficheros (+ manifest.json de %d bytes); símbolos hot %d, warm %d, cold %d" % (
                mf["total_bytes"], gz, len(mf["files"]), os.path.getsize(os.path.join(prev, "v2", "manifest.json")), len(hot),
                sum(e["tier"] == "warm" for e in yahoo), sum(e["tier"] == "cold" for e in yahoo)))
    assert rows[0][4] == f2.BACKFILL_MAX_PER_RUN and rows[1][4] == f2.BACKFILL_MAX_PER_RUN         # el cupo reparte el alta
    assert rows[altas - 1][4] == activos - (altas - 1) * f2.BACKFILL_MAX_PER_RUN                          # la última alta es el resto
    hot1, hot2 = rows[altas], rows[altas + 2]
    assert hot1[3] <= len(hot) and hot1[4] == 0 and hot2[3] <= len(hot)                                   # intradía solo de hot; ninguna descarga larga
    assert max(hot1[1], hot2[1]) <= len(yahoo) + len(hot)                                       # como mucho una diaria por símbolo (cierres pasados) + intradía hot
    # REQUISITO CAMBIADO (universo top 50): las filas `dormant` (pendientes de la sonda) no se piden; «todos» = todos los ACTIVOS. Que las dormant
    # no tengan ficheros también se comprueba (si se pidieran, aquí se vería).
    assert all(jl(prev, "s/%s/latest.json" % e["symbol"]) for e in yahoo if e["status"] == "active")  # tras el alta, todos los activos publicados
    assert not any(exists(prev, "s/%s/latest.json" % e["symbol"]) for e in yahoo if e["status"] == "dormant")
    assert mf["total_bytes"] <= c.MAX_SITE_BYTES and len(mf["files"]) <= c.MAX_SITE_FILES
    for rel, v in mf["files"].items():
        assert v["bytes"] <= c.MAX_BYTES[c.classify_path(rel)[0]], rel


def test_build_market_mood_acepta_prev_feed_y_omite_altcoin(monkeypatch):
    """Regresión: el parámetro se llamó `prev` y lo pisaba el cierre anterior del VIX (un float), con lo que el arrastre fallaba en silencio."""
    monkeypatch.setattr(fm, "yf_history", lambda *a, **k: pd.DataFrame({"Close": [15.0, 16.0]}))
    monkeypatch.setattr(fm.requests, "get", lambda *a, **k: (_ for _ in ()).throw(fm.requests.ConnectionError("caído")))
    monkeypatch.setattr(fm, "build_altcoin_season", lambda prev=None: (_ for _ in ()).throw(AssertionError("no debe llamarse")))
    prev = {"generated_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), "market_mood": {"stock_fear_greed": {"value": 55.0}}}
    mood = fm.build_market_mood(prev_feed=prev, include_altcoin=False)
    assert mood["vix"]["value"] == 16.0 and mood["stock_fear_greed"]["stale"] is True and "altcoin_season" not in mood


# ------------------------------------------------------------------ robustez ante lo externo: un dato raro no debe bloquear la publicación entera
def test_enlaces_rss_raros_se_descartan_y_el_sitio_sigue_siendo_valido(world, tmp_path, monkeypatch):
    import sanity_check_v2 as sc
    bad = ["https://e.com/a b", "https://e.com/<x>", 'https://e.com/"q"', "javascript:alert(1)", "https://e.com/\x07", "ftp://e.com/x", "", None, 5]
    good = {"title": "Bueno", "link": "https://e.com/ok?a=1&b=2", "source": "S", "published": "p"}
    monkeypatch.setattr(fm, "parse_feed", lambda url, limit=8: [{"title": "t%d" % i, "link": l, "source": "S", "published": "p"} for i, l in enumerate(bad)] + [dict(good)])
    out, _ = gen(tmp_path, "s1")
    n = jl(out, "news.json")
    assert [x["link"] for x in n["general"]] == [good["link"]] and all(x["link"] == good["link"] for x in n["watchlist"])
    assert sc.check_site(str(out / "v2"), REG, None, today=date(2026, 10, 27))[0] == []


def test_textos_de_market_mood_se_limpian_y_un_rating_nulo_no_bloquea(world, tmp_path, monkeypatch):
    import sanity_check_v2 as sc
    monkeypatch.setattr(fm, "build_market_mood", lambda prev_feed=None, include_altcoin=True: {
        "vix": {"value": 15.0, "change_pct": 1.0, "stale": True, "stale_since": None},
        "stock_fear_greed": {"value": 61.0, "rating": None, "as_of": "2026-10-26"},
        "crypto_fear_greed": {"value": 54, "classification": "<b>Neutral</b>", "timestamp": 1792972800},
        "put_call": {"value": 40.0, "rating": "<<>>", "ratio": 0.8, "as_of": "2026-10-26"}})
    out, _ = gen(tmp_path, "s1")
    mood = jl(out, "macro.json")["market_mood"]
    assert mood["crypto_fear_greed"]["classification"] == "Neutral" and "rating" not in mood["put_call"] and mood["stock_fear_greed"]["rating"] is None
    assert sc.check_site(str(out / "v2"), REG, None, today=date(2026, 10, 27))[0] == []


def test_un_fallo_interno_en_un_simbolo_no_tumba_el_run(world, tmp_path, monkeypatch):
    real = f2.check_unit
    monkeypatch.setattr(f2, "check_unit", lambda e, o: (_ for _ in ()).throw(KeyError("bug")) if e["symbol"] == "AAPL" else real(e, o))
    out, _ = gen(tmp_path, "s1")
    h = jl(out, "health.json")
    assert h["problems"]["failed"] == {"AAPL": "parse"} and exists(out, "s/^GSPC/latest.json") and not exists(out, "s/AAPL/latest.json")


def test_contador_de_peticiones_normaliza_el_host(monkeypatch):
    seen = []
    monkeypatch.setattr(f2.requests, "get", lambda url, **k: seen.append(url) or None)
    with f2.Counting() as cnt:
        f2.requests.get("https://API.CoinGecko.com:443/x")
        f2.requests.get("https://usér@exa mple.com/x")
        f2.requests.get("https://feeds.finance.yahoo.com/rss?s=%5EGSPC")
    assert set(cnt.by) >= {"api.coingecko.com:443", "feeds.finance.yahoo.com"}
    assert all(__import__("re").fullmatch(r"[a-z0-9.\-:]{1,60}", k) for k in cnt.by) and len(seen) == 3
