"""IMPL2, bloque 2: historial diario propio de cripto (crypto/h/<id>.json) y altcoin season en sombra (crypto/altcoin_season.json), con un CoinGecko
falso (sin red). Cubre: historial continuo, hueco, moneda que entra/sale del top, día repetido (idempotencia), fallo de CoinGecko, 429 en el relleno,
índice suficiente/insuficiente, reglas del validador y que nada más de lo publicado cambia."""
import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone

import pytest

import crypto_history as ch
import feed_v2 as f2
import feed_v2_common as c
import fetch_market_data as fm
import sanity_check_v2 as sc
from test_sanity_check_v2 import load, pack, save
from v2_world import NOW, REG, exists, fake_chart, gen, install_world, jl

DAY = timedelta(days=1)


def coin(i, now, price=None, cid=None, sym=None, stale=False):
    upd = (now - timedelta(days=2) if stale else now - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return {"id": cid or ("bitcoin" if i == 0 else "alt-%d" % i), "symbol": sym or ("btc" if i == 0 else "a%d" % i), "name": "Coin %d" % i,
            "current_price": price if price is not None else 100.0 + i, "market_cap": 1e12 - i, "market_cap_rank": i + 1, "total_volume": 5e6,
            "price_change_percentage_24h_in_currency": 1.0, "price_change_percentage_7d_in_currency": 1.0, "last_updated": upd}


class CG:
    """CoinGecko falso: /coins/markets devuelve `rows(now)`; las categorías de exclusión, `cat` (vacío: no se excluye ninguna)."""
    def __init__(self, n=40):
        self.n = n
        self.now = NOW
        self.fail = False
        self.drop = set()
        self.stale = set()
        self.price = {}
        self.cat = []
        self.calls = []

    def rows(self):
        return [coin(i, self.now, self.price.get(i), stale=i in self.stale) for i in range(self.n) if i not in self.drop]

    def __call__(self, params, tries=3):
        self.calls.append(dict(params))
        if self.fail:
            raise TimeoutError("x")
        return list(self.cat) if "category" in params else self.rows()


@pytest.fixture()
def world(monkeypatch):
    w = install_world(monkeypatch)
    cg = CG()
    monkeypatch.setattr(fm, "_cg_markets", cg)
    w.cg = cg
    return w


def run_at(tmp_path, name, w, now, prev=None):
    w.cg.now = now
    w.end = min(w.end, (now - DAY).date())
    return gen(tmp_path, name, prev=prev, now=now)


def pts(site, cid):
    return {p[0]: (p[1], p[2]) for p in jl(site, c.crypto_hist_path(cid))["points"]}


def valid(site, prev=None, today=None):
    errs, _ = sc.check_site(str(site / "v2"), REG, str(prev / "v2") if prev else None, today=today or date(2026, 10, 27))
    return errs


# ------------------------------------------------------------------------------------------------ unidades
def ms(y, m, d, h=0, mi=0):
    return int(datetime(y, m, d, h, mi, tzinfo=timezone.utc).timestamp() * 1000)


def test_chart_points_cierre_del_dia_y_nunca_hoy():
    today = date(2026, 10, 26)
    prices = [[ms(2026, 10, 24), 1.0],          # 00:00 del 24 = cierre del 23
              [ms(2026, 10, 24, 10), 2.0], [ms(2026, 10, 24, 18), 3.0],   # el más tardío del 24 gana
              [ms(2026, 10, 25), 4.0],          # cierre del 24 (más tardío que las 18:00 del 24)
              [ms(2026, 10, 26), 5.0],          # cierre del 25
              [ms(2026, 10, 26, 11), 6.0],      # hoy: nunca (es de los runs)
              [ms(2026, 10, 22, 5), float("nan")], [ms(2026, 10, 21, 5), -1], ["x", 1], [ms(2026, 10, 20, 5)]]
    assert ch.chart_points(prices, today) == {"2026-10-23": 1.0, "2026-10-24": 4.0, "2026-10-25": 5.0}


def test_backfill_para_en_seco_con_el_primer_429_sin_reintentos():
    today = date(2026, 10, 26)
    states = {cid: {"symbol": "X", "points": {}, "backfill": None, "out_since": None} for cid in ("a", "b", "c")}
    calls, naps = [], []

    def fetch(cid):
        calls.append(cid)
        if cid == "b":
            raise ch.RateLimited()
        return fake_chart(cid, 30)
    st = ch.backfill(states, ["a", "b", "c"], today, fetch=fetch, sleep=naps.append)
    assert calls == ["a", "b"] and st == {"done": 1, "calls": 2, "stopped": "429"}
    assert naps == [ch.CRYPTO_BACKFILL_GAP_S]                     # espaciado entre llamadas; ninguno tras el 429
    assert states["a"]["backfill"] == "2026-10-26" and len(states["a"]["points"]) == 31          # 31 marcas de las 00:00 = cierres de los 31 días anteriores
    assert states["b"]["backfill"] is None and states["b"]["points"] == {}       # se reintentará en otro run, no en este


def test_backfill_tope_por_run_404_y_nunca_sustituye_un_punto(monkeypatch):
    monkeypatch.setattr(ch, "CRYPTO_BACKFILL_PER_RUN", 2)
    today = date(2026, 10, 26)
    states = {cid: {"symbol": "X", "points": {}, "backfill": None, "out_since": None} for cid in ("a", "b", "c")}
    states["a"]["points"]["2026-10-25"] = (999.0, "r")
    states["c"]["backfill"] = "2026-10-01"

    def fetch(cid):
        if cid == "b":
            raise LookupError()
        return fake_chart(cid, 10)
    st = ch.backfill(states, ["c", "a", "b"], today, fetch=fetch, sleep=lambda s: None)
    assert st == {"done": 1, "calls": 2, "stopped": None}
    assert states["a"]["points"]["2026-10-25"] == (999.0, "r")             # el punto del run se queda
    assert all(v[1] == "b" for d, v in states["a"]["points"].items() if d != "2026-10-25")
    assert states["b"]["backfill"] == "2026-10-26"                         # 404: sin serie, no se vuelve a pedir
    assert states["c"]["backfill"] == "2026-10-01"                         # ya rellenada: ni se pide


def test_backfill_error_cualquiera_sigue_con_la_siguiente_y_se_reintenta_otro_run():
    states = {cid: {"symbol": "X", "points": {}, "backfill": None, "out_since": None} for cid in ("a", "b")}

    def fetch(cid):
        if cid == "a":
            raise ConnectionError("https://api.coingecko.com/...")
        return fake_chart(cid, 5)
    st = ch.backfill(states, ["a", "b"], date(2026, 10, 26), fetch=fetch, sleep=lambda s: None)
    assert st == {"done": 1, "calls": 2, "stopped": None} and states["a"]["backfill"] is None and states["b"]["backfill"]


def test_cambio_90d_con_hueco_tolerado_como_v1():
    as_of = date(2026, 10, 25)
    base = as_of - timedelta(days=90)
    p = {as_of.isoformat(): (110.0, "r"), (base - timedelta(days=5)).isoformat(): (100.0, "b")}
    assert ch.change_90d(p, as_of) == pytest.approx(10.0)
    p = {as_of.isoformat(): (110.0, "r"), (base - timedelta(days=6)).isoformat(): (100.0, "b")}
    assert ch.change_90d(p, as_of) is None
    assert ch.change_90d({(base).isoformat(): (1.0, "b")}, as_of) is None   # sin el punto de as_of: nada


def hist(points_by_id, as_of, n_days=91, start=100.0, growth=None):
    return {cid: {"symbol": cid.upper(), "points": {(as_of - timedelta(days=k)).isoformat(): (start * (1 + (growth or {}).get(cid, 0) * (n_days - 1 - k) / (n_days - 1)), "b")
                                                     for k in range(n_days)}, "backfill": "x", "out_since": None} for cid in points_by_id}


def test_indice_suficiente_es_el_de_v1_con_nuestro_cambio_90d():
    as_of = date(2026, 10, 25)
    now = datetime(2026, 10, 26, 12, tzinfo=timezone.utc)
    rows = [coin(i, now) for i in range(60)]
    ids = [r["id"] for r in rows]
    growth = {"bitcoin": 0.10} | {"alt-%d" % i: (0.5 if i <= 20 else -0.2) for i in range(1, 60)}
    states = hist(ids, as_of, growth=growth)
    doc = ch.altcoin_index(rows, states, set(), as_of)
    assert doc == {"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 50, "beat_btc": 20, "index": 40, "status": "ok"}
    v1 = fm.compute_altcoin_season(rows, set(), change_fn=lambda s, p: ch.change_90d(states[next(r["id"] for r in rows if r["symbol"].upper() == s.upper())]["points"], as_of))
    assert (v1["value"], v1["outperforming"], v1["total"]) == (doc["index"], doc["beat_btc"], doc["n"])


def test_indice_insuficiente_por_debajo_del_minimo_de_monedas_no_lleva_index():
    as_of = date(2026, 10, 25)
    now = datetime(2026, 10, 26, 12, tzinfo=timezone.utc)
    rows = [coin(i, now) for i in range(60)]
    states = hist([r["id"] for r in rows[:fm.ALT_MIN_COINS]], as_of)        # BTC + 29 altcoins con 90 días
    doc = ch.altcoin_index(rows, states, set(), as_of)
    assert doc == {"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": fm.ALT_MIN_COINS - 1, "status": "insufficient_history"}
    states = hist([r["id"] for r in rows[:fm.ALT_MIN_COINS + 1]], as_of)    # con 30 altcoins, ya sí
    assert ch.altcoin_index(rows, states, set(), as_of)["status"] == "ok"


def test_indice_sin_btc_no_se_calcula():
    as_of = date(2026, 10, 25)
    now = datetime(2026, 10, 26, 12, tzinfo=timezone.utc)
    rows = [coin(i, now) for i in range(60)]
    states = hist([r["id"] for r in rows[1:]], as_of)
    assert ch.altcoin_index(rows, states, set(), as_of)["status"] == "insufficient_history"


def test_load_doc_un_punto_malo_invalida_el_fichero():
    good = {"schema": 2, "id": "x", "symbol": "X", "points": [["2026-10-24", 1.0, "r"], ["2026-10-25", 2.0, "b"]], "as_of": "2026-10-25"}
    assert ch.load_doc(good, "x")["points"] == {"2026-10-24": (1.0, "r"), "2026-10-25": (2.0, "b")}
    assert ch.load_doc(good, "y") is None
    for bad in (["2026-10-24", 1.0, "z"], ["2026-10-24", float("inf"), "r"], ["2026-10-25", 1.0, "r"], ["2026-13-01", 1.0, "r"], ["2026-10-24", 0, "r"]):
        doc = dict(good, points=[good["points"][0], bad] if bad[0] == "2026-10-25" else [bad, good["points"][1]])
        if bad[0] == "2026-10-25":
            doc["points"] = [["2026-10-25", 1.0, "r"], bad]
        assert ch.load_doc(doc, "x") is None, bad


# ------------------------------------------------------------------------------------------------ runs completos
def test_historial_continuo_con_relleno_y_punto_de_cada_run(world, tmp_path):
    a, _ = run_at(tmp_path, "d1", world, NOW)
    p = pts(a, "bitcoin")
    assert p["2026-10-26"] == (100.0, "r") and p["2026-10-25"][1] == "b" and len(p) == 367      # 366 días cerrados del relleno + hoy
    assert len(world.chart_calls) == ch.CRYPTO_BACKFILL_PER_RUN and world.chart_calls[0] == "bitcoin"
    world.cg.price[0] = 101.0
    b, _ = run_at(tmp_path, "d2", world, NOW + DAY, prev=a)
    p2 = pts(b, "bitcoin")
    assert p2["2026-10-27"] == (101.0, "r") and p2["2026-10-26"] == (100.0, "r") and len(p2) == 368
    assert world.chart_calls.count("bitcoin") == 1                         # ya rellenada: no se vuelve a pedir
    assert len(set(world.chart_calls)) == 2 * ch.CRYPTO_BACKFILL_PER_RUN   # el segundo run sigue con las siguientes
    assert valid(b, a, date(2026, 10, 28)) == []
    h = jl(b, "health.json")["crypto_history"]
    assert h["coins"] == 40 and h["days_min"] == 2 and h["days_median"] == 2 and h["index_status"] == "insufficient_history"


def test_dia_repetido_es_idempotente_y_gana_el_ultimo_run(world, tmp_path):
    a, _ = run_at(tmp_path, "r1", world, NOW)
    world.cg.price[0] = 123.0
    b, _ = run_at(tmp_path, "r2", world, NOW + timedelta(hours=6), prev=a)
    pa, pb = pts(a, "bitcoin"), pts(b, "bitcoin")
    assert pb["2026-10-26"] == (123.0, "r") and len(pb) == len(pa)        # un solo punto por día, el del último run
    assert {k: v for k, v in pb.items() if k != "2026-10-26"} == {k: v for k, v in pa.items() if k != "2026-10-26"}
    c_ = run_at(tmp_path, "r3", world, NOW + timedelta(hours=7), prev=b)[0]
    assert pts(c_, "bitcoin") == pb                                        # mismo día, mismo precio: mismo fichero
    assert open(os.path.join(c_, "v2", "crypto", "h", "bitcoin.json"), "rb").read() == open(os.path.join(b, "v2", "crypto", "h", "bitcoin.json"), "rb").read()


def test_hueco_sin_run_no_se_inventa_ni_se_arrastra(world, tmp_path):
    a, _ = run_at(tmp_path, "g1", world, NOW)
    b, _ = run_at(tmp_path, "g3", world, NOW + 2 * DAY, prev=a)            # el 27 no hubo run
    p = pts(b, "bitcoin")
    assert "2026-10-27" not in p and "2026-10-28" in p and "2026-10-26" in p
    assert pts(b, "alt-39").keys() == {"2026-10-26", "2026-10-28"}         # sin relleno todavía: solo los días con run


def test_precio_no_fresco_no_aporta_punto(world, tmp_path):
    world.cg.stale = {0, 20}
    a, _ = run_at(tmp_path, "s1", world, NOW)
    assert "2026-10-26" not in pts(a, "bitcoin")                           # relleno sí, punto de hoy no
    assert not exists(a, c.crypto_hist_path("alt-39")) or "2026-10-26" in pts(a, "alt-39")
    assert not exists(a, c.crypto_hist_path("alt-20"))                      # sin relleno (fuera de las 6) y sin punto de hoy: no hay fichero


def test_moneda_que_sale_se_conserva_y_se_retira_a_los_30_dias_y_la_que_entra_se_rellena(world, tmp_path, monkeypatch):
    monkeypatch.setattr(ch, "CRYPTO_HISTORY_N", 30)
    a, _ = run_at(tmp_path, "m1", world, NOW)
    assert exists(a, c.crypto_hist_path("alt-3")) and not exists(a, c.crypto_hist_path("alt-35"))
    world.cg.drop = {3}                                                    # alt-3 sale del top: entra alt-31
    b, _ = run_at(tmp_path, "m2", world, NOW + DAY, prev=a)
    d3 = jl(b, c.crypto_hist_path("alt-3"))
    assert d3["out_since"] == "2026-10-27" and pts(b, "alt-3") == pts(a, "alt-3")      # sin puntos nuevos
    assert "2026-10-27" in pts(b, "alt-31")
    d, prev = b, b
    for k in range(2, 32):
        d, _ = run_at(tmp_path, "m%d" % (k + 1), world, NOW + k * DAY, prev=prev)
        prev = d
        if k < 31:
            assert exists(d, c.crypto_hist_path("alt-3")), k
    assert not exists(d, c.crypto_hist_path("alt-3"))                     # 30 días fuera: retirada
    assert "alt-31" in set(world.chart_calls)                              # la que entró acabó rellenada
    ctx = sc.Ctx(REG, (NOW + 32 * DAY).date())                            # (el Yahoo falso no avanza 30 días: se validan los ficheros de cripto)
    for name in os.listdir(os.path.join(d, "v2", "crypto", "h")):
        sc.check_crypto_hist_doc(jl(d, "crypto/h/" + name), "crypto/h/" + name, ctx)
    assert ctx.errors == []
    world.cg.drop = set()                                                  # vuelve: empieza de nuevo (con relleno)
    e, _ = run_at(tmp_path, "m-vuelve", world, NOW + 32 * DAY, prev=d)
    back = jl(e, c.crypto_hist_path("alt-3"))
    assert "out_since" not in back and back["backfill"] == (NOW + 32 * DAY).date().isoformat() and pts(e, "alt-3")[back["as_of"]][1] == "r"


def test_fallo_de_coingecko_conserva_todo_byte_a_byte_sin_puntos_ni_llamadas(world, tmp_path):
    a, _ = run_at(tmp_path, "f1", world, NOW)
    world.cg.fail = True
    n = len(world.chart_calls)
    b, _ = run_at(tmp_path, "f2", world, NOW + DAY, prev=a)
    assert len(world.chart_calls) == n
    files = sorted(os.listdir(os.path.join(a, "v2", "crypto", "h")))
    assert files == sorted(os.listdir(os.path.join(b, "v2", "crypto", "h")))
    for rel in ["crypto/h/" + f for f in files] + [c.ALTCOIN_PATH]:
        assert open(os.path.join(a, "v2", rel), "rb").read() == open(os.path.join(b, "v2", rel), "rb").read(), rel
    assert jl(b, "health.json")["crypto_history"]["coins"] == 40
    assert valid(b, a, date(2026, 10, 28)) == []


def test_429_en_el_relleno_no_tumba_el_run(world, tmp_path, monkeypatch):
    def chart(cid, days=365):
        world.chart_calls.append(cid)
        if len(world.chart_calls) == 2:
            raise ch.RateLimited()
        return fake_chart(cid, days)
    monkeypatch.setattr(ch, "fetch_market_chart", chart)
    a, _ = run_at(tmp_path, "q1", world, NOW)
    assert world.chart_calls == ["bitcoin", "alt-1"]
    assert "backfill" in jl(a, c.crypto_hist_path("bitcoin")) and "backfill" not in jl(a, c.crypto_hist_path("alt-1"))
    assert len(pts(a, "alt-1")) == 1 and exists(a, "crypto/latest.json") and valid(a) == []


def test_altcoin_ok_con_historia_suficiente_y_una_vez_al_dia(world, tmp_path, monkeypatch):
    monkeypatch.setattr(ch, "CRYPTO_BACKFILL_PER_RUN", 100)
    world.cg.n = 70
    a, _ = run_at(tmp_path, "i1", world, NOW)
    doc = jl(a, c.ALTCOIN_PATH)
    assert doc["status"] == "ok" and doc["n"] == 50 and doc["as_of"] == "2026-10-25" and 0 <= doc["index"] <= 100
    assert sum("category" in p for p in world.cg.calls) == 4
    b, _ = run_at(tmp_path, "i2", world, NOW + timedelta(hours=6), prev=a)     # mismo día: se copia, sin las 4 llamadas
    assert sum("category" in p for p in world.cg.calls) == 4
    assert jl(b, c.ALTCOIN_PATH) == doc and jl(b, "health.json")["crypto_history"]["index_status"] == "ok"
    assert valid(b, a) == []


def test_altcoin_insuficiente_sin_historia(world, tmp_path):
    a, _ = run_at(tmp_path, "n1", world, NOW)
    doc = jl(a, c.ALTCOIN_PATH)
    assert doc["status"] == "insufficient_history" and "index" not in doc and "beat_btc" not in doc and doc["n"] < fm.ALT_MIN_COINS


def test_log_compara_con_v1_si_hay_data_json(world, tmp_path, monkeypatch, capsys):
    v1 = tmp_path / "data.json"
    v1.write_text(json.dumps({"market_mood": {"altcoin_season": {"value": 37, "total": 50, "outperforming": 18}}}))
    monkeypatch.setenv("FEED_V1_PATH", str(v1))
    run_at(tmp_path, "l1", world, NOW)
    err = capsys.readouterr().err
    assert "altcoin season (sombra" in err and "v1: 37 (n=50, superan 18)" in err
    monkeypatch.delenv("FEED_V1_PATH")
    run_at(tmp_path, "l2", world, NOW)
    assert "v1: no disponible en este run" in capsys.readouterr().err


def test_nada_mas_de_lo_publicado_cambia_con_el_historial(world, tmp_path, monkeypatch):
    """Mismo run con y sin el bloque 2: todo fichero que ya existía es idéntico byte a byte salvo los manifiestos (listan los nuevos) y health.json
    (lleva `crypto_history`, aditivo); y ni siquiera en esos cambia un campo que ya existía."""
    a, _ = run_at(tmp_path, "con", world, NOW)
    monkeypatch.setattr(f2.Run, "build_crypto_history", lambda self: None)
    b, _ = run_at(tmp_path, "sin", world, NOW)
    new_only = {c.ALTCOIN_PATH, c.CRYPTO_HIST_SHARD}

    def files(base):
        out = set()
        for root, _, names in os.walk(os.path.join(base, "v2")):
            for n in names:
                rel = os.path.relpath(os.path.join(root, n), os.path.join(base, "v2")).replace(os.sep, "/")
                out.add(rel)
        return out
    fa, fb = files(a), files(b)
    assert fa - fb == {r for r in fa if r.startswith("crypto/h/")} | new_only and fb - fa == set()
    for rel in sorted(fb):
        if rel in ("health.json", "health-root.json", "manifest.json", "manifest-root.json"):   # REQUISITO CAMBIADO: health-root.json = health.json sin `symbols`
            continue
        assert open(os.path.join(a, "v2", rel), "rb").read() == open(os.path.join(b, "v2", rel), "rb").read(), rel
    ha, hb = jl(a, "health.json"), jl(b, "health.json")
    ha.pop("crypto_history")
    ha["run"].pop("duration_s"), hb["run"].pop("duration_s")
    assert ha == hb
    ma, mb = jl(a, "manifest.json"), jl(b, "manifest.json")
    assert {k: v for k, v in ma["files"].items() if k in mb["files"] and not k.startswith("health")} == {k: v for k, v in mb["files"].items() if not k.startswith("health")}
    ra, rb = jl(a, "manifest-root.json"), jl(b, "manifest-root.json")
    assert list(ra.pop("groups")) == [c.CRYPTO_HIST_GROUP] and "groups" not in rb
    assert ra["symbols"] == rb["symbols"]


# ------------------------------------------------------------------------------------------------ validador
@pytest.fixture()
def site2(world, tmp_path):
    a, _ = run_at(tmp_path, "v1", world, NOW)
    return str(a / "v2")


def errs_of(site):
    return sc.check_site(site, REG, None, today=date(2026, 10, 27))[0]


def test_validador_acepta_el_sitio_sano(site2):
    assert errs_of(site2) == []


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["points"].append(list(d["points"][-1])), "fechas repetidas o desordenadas"),
    (lambda d: d["points"].insert(0, list(d["points"][1])), "fechas repetidas o desordenadas"),
    (lambda d: d["points"][0].__setitem__(1, -1.0), "precio no finito"),
    (lambda d: d["points"][0].__setitem__(2, "x"), "origen del punto desconocido"),
    (lambda d: d.__setitem__("as_of", "2026-10-20"), "as_of distinto"),
    (lambda d: d["points"].append(["2026-11-30", 1.0, "r"]) or d.__setitem__("as_of", "2026-11-30"), "futura|fuera de rango"),
    (lambda d: d.__setitem__("id", "ethereum"), "id no coincide con la ruta"),
    (lambda d: d.__setitem__("points", [["2026-01-01", 1.0, "b"]] * 0 + [[(date(2025, 1, 1) + timedelta(days=k)).isoformat(), 1.0, "b"] for k in range(401)]) or d.__setitem__("as_of", "2026-02-05"), "lista de 1 a 400"),
])
def test_validador_rechaza_historial_malo(site2, mutate, expect):
    doc = load(site2, "crypto/h/bitcoin.json")
    mutate(doc)
    save(site2, "crypto/h/bitcoin.json", doc)
    errs = errs_of(site2)
    assert any(re.search(expect, e) for e in errs), errs


def test_validador_rechaza_precio_no_finito_en_el_json(site2):
    p = os.path.join(site2, "crypto", "h", "bitcoin.json")
    txt = open(p, encoding="utf-8").read()
    first = json.loads(txt)["points"][0]
    open(p, "w", encoding="utf-8").write(txt.replace(json.dumps(first[1]), "NaN", 1))
    pack(site2)
    assert any("bitcoin.json" in e for e in errs_of(site2))


def test_validador_rechaza_id_inadmisible_y_ficheros_de_mas(site2, monkeypatch):
    doc = load(site2, "crypto/h/bitcoin.json")
    save(site2, "crypto/h/-mal.json", dict(doc, id="-mal"))
    assert errs_of(site2)
    os.remove(os.path.join(site2, "crypto", "h", "-mal.json"))
    pack(site2)
    monkeypatch.setattr(sc, "CRYPTO_HIST_MAX_FILES", 5)
    assert any("demasiados ficheros de historial cripto" in e for e in errs_of(site2))


def test_validador_rechaza_fichero_demasiado_grande(site2):
    doc = load(site2, "crypto/h/bitcoin.json")
    doc["symbol"] = "BTC"
    p = os.path.join(site2, "crypto", "h", "bitcoin.json")
    open(p, "w", encoding="utf-8").write(c.dumps(doc) + " " * c.MAX_BYTES["crypto_hist"])
    pack(site2)
    assert any("bitcoin.json" in e for e in errs_of(site2))


@pytest.mark.parametrize("doc,ok", [
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 50, "beat_btc": 20, "index": 40, "status": "ok"}, True),
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 12, "status": "insufficient_history"}, True),
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 12, "beat_btc": 3, "index": 25, "status": "insufficient_history"}, False),
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 29, "beat_btc": 3, "index": 10, "status": "ok"}, False),
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 50, "beat_btc": 20, "index": 41, "status": "ok"}, False),
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 50, "status": "ok"}, False),
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 30, "n": 50, "beat_btc": 20, "index": 40, "status": "ok"}, False),
    ({"schema": 2, "as_of": "2026-10-25", "window_days": 90, "n": 50, "beat_btc": 20, "index": 40, "status": "raro"}, False),
])
def test_validador_altcoin(site2, doc, ok):
    save(site2, c.ALTCOIN_PATH, doc)
    errs = errs_of(site2)
    assert (errs == []) is ok, errs


def test_validador_rechaza_monedas_en_el_manifiesto_raiz(site2):
    root = load(site2, "manifest-root.json")
    root["groups"] = {}
    save(site2, "manifest-root.json", root, repack=False)
    assert errs_of(site2)


def test_sin_red_real(world, tmp_path):
    """Todas las llamadas del bloque van a los falsos (la conftest bloquea la red: si algo saliera, el run fallaría)."""
    run_at(tmp_path, "red", world, NOW)
    assert world.cg.calls and world.chart_calls and math.isfinite(len(world.chart_calls))


def test_moneda_que_deja_de_tener_precio_fresco_no_arrastra_el_de_ayer(world, tmp_path):
    a, _ = run_at(tmp_path, "a1", world, NOW)
    world.cg.stale = {0, 39}                                               # BTC (con relleno) y alt-39 (solo el punto de ayer)
    b, _ = run_at(tmp_path, "a2", world, NOW + DAY, prev=a)
    assert pts(b, "bitcoin") == pts(a, "bitcoin") and pts(b, "alt-39") == pts(a, "alt-39")
    assert "2026-10-27" in pts(b, "alt-1")
