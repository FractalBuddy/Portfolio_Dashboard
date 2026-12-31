"""
`v2/extras.json`: lo que hasta ahora solo daba el feed v1 (`data.json`), para que el dashboard pueda dejar de bajarlo.

Aquí no hay fuentes ni cálculos propios: cada sección sale de la MISMA función de `fetch_market_data.py` que usa v1 y conserva sus nombres de campo.
Lo caro (perfiles, ficha y analítica de los ETF, altcoin season) se rehace como mucho cada REFRESH_HOURS, la cadencia de v1 (4 al día); entre medias se
conserva lo publicado. Mapas de calor, índices de referencia, staking y precios se piden en cada run. Cada entrada se valida con el comprobador del job
`publish` antes de escribirla: una mala se sustituye por la anterior (o se omite) y nunca bloquea la publicación del resto del feed.
"""
import time
from datetime import timedelta

import fetch_market_data as fm
import feed_v2_common as c
import sanity_check_v2 as sc

PATH = "extras.json"
REFRESH_HOURS = 5.5


def v1_spec():
    """Las listas de v1, tal cual (ya son públicas en fetch_market_data.py)."""
    return {"stocks": fm.STOCKS, "funds": fm.FUNDS, "heatmap": fm.COUNTRY_HEATMAP, "sector_heatmap": fm.SECTOR_HEATMAP}


def _log(msg):
    print(msg, flush=True)


def _dict(v):
    return v if isinstance(v, dict) else {}


def _list(v):
    return v if isinstance(v, list) else []


class _Builder:
    def __init__(self, run):
        self.run, self.spec = run, run.extras_spec
        self.ctx = sc.Ctx(run.registry, run.today)
        prev = _dict(run.read_prev(PATH))
        self.prev = prev if sc.EXTRAS_SPEC(prev, self.ctx) is None else {}
        self.refreshed = {k: _dict(self.prev.get("refreshed")).get(k) for k in ("profiles", "funds", "altcoin")}

    def ok(self, check, value, what):
        bad = check(value, self.ctx)
        if bad:
            _log("  ! extras: %s descartado: %s" % (what, bad[:200]))
        return bad is None

    def due(self, key):
        last = self.refreshed.get(key)
        limit = (self.run.now - timedelta(hours=REFRESH_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self.run.force_all or not last or last <= limit

    def step(self, what, fn, fallback):
        """Una sección que revienta conserva la publicada antes: nunca tumba el run."""
        try:
            return fn()
        except Exception as e:                                           # noqa: BLE001
            _log("  ! extras: %s: %s (se conserva lo anterior)" % (what, type(e).__name__))
            return fallback

    def rows(self, items, key):
        prev = _list(self.prev.get(key))
        rows = fm.build_list(items, prev) if items else []
        rows = fm.sanitize_for_json(rows)
        old = {r["symbol"]: r for r in prev}
        out = []
        for r in rows:
            r["name"] = str(r["name"])[:c.MAX_NAME_LEN]
            if self.ok(sc.EXTRA_ROW, r, "%s %s" % (key, r.get("symbol"))):
                out.append(r)
            elif r.get("symbol") in old:
                out.append(old[r["symbol"]])
        return out

    def stocks(self):
        """Precio de las acciones de v1 que el registro no publica (fuera de él o en pausa). Con la misma retención de saltos que v1."""
        active = {e["symbol"] for e in self.run.registry if e["status"] == "active"}
        rows = self.rows([s for s in self.spec["stocks"] if s[0] not in active], "stocks")
        data = {k: [] for k in fm.sanity_check.HISTORY_LISTS}
        data["stocks"] = rows
        held = fm.hold_jumps(data, {"stocks": _list(self.prev.get("stocks"))}, self.run.allow_regression).get("held", [])
        return data["stocks"], held

    def fundamentals(self):
        old = _dict(self.prev.get("fundamentals"))
        fx = _dict(self.prev.get("fx_usd"))
        health = _dict(_dict(self.prev.get("health")).get("profiles"))
        fx_stale = _list(_dict(self.prev.get("health")).get("fx_stale"))
        if not self.spec["stocks"] or not self.due("profiles"):
            return old, fx, health, fx_stale
        stubs = [{"symbol": s[0]} for s in self.spec["stocks"]]
        prev = {"stocks": [dict(v, symbol=s) for s, v in old.items()], "fx_usd": fx}
        fm.attach_profiles(stubs, prev, fetch=fm.fetch_stock_profile)
        stubs, fx, fx_stale = fm.attach_usd(stubs, prev)
        health = fm.compute_health({"stocks": stubs}, today=self.run.today)["profiles"]
        out = {}
        for row in fm.sanitize_for_json(stubs):
            sym = row.pop("symbol")
            if row and self.ok(sc.FUNDAMENTALS, row, "perfil de %s" % sym):
                out[sym] = row
            elif sym in old:
                out[sym] = old[sym]
        if health.get("fresh"):
            self.refreshed["profiles"] = self.run.generated_at
        return out, fx, health, fx_stale

    def funds(self):
        old = _dict(self.prev.get("funds"))
        if not self.spec["funds"] or not self.due("funds"):
            return old
        rows = [{"symbol": f[0]} for f in self.spec["funds"]]
        fm.attach_fund_extras(rows, [dict(v, symbol=s) for s, v in old.items()])
        out = {}
        for row in fm.sanitize_for_json(rows):
            sym = row.pop("symbol")
            if row and self.ok(sc.FUND_EXTRA, row, "ficha de %s" % sym):
                out[sym] = row
            elif sym in old:
                out[sym] = old[sym]
        if out:                                                          # sin nada todavía, se reintenta en cada run
            self.refreshed["funds"] = self.run.generated_at
        return out

    def benchmarks(self):
        old = _dict(self.prev.get("benchmarks"))
        new = fm.sanitize_for_json(fm.build_benchmarks())
        out = {}
        for key in ("sp500", "msci_world"):
            pts = [p for p in _list(new.get(key)) if sc.BENCH_POINT(p, self.ctx) is None]
            pts = pts if len(pts) >= 2 else _list(old.get(key))
            if pts:
                out[key] = pts[-120:]
        return out

    def staking(self):
        old = _dict(self.prev.get("staking"))
        new = fm.build_staking({"staking": old, "generated_at": self.prev.get("generated_at")})
        return {k: v for k, v in new.items() if self.ok(sc.STAKING_ENTRY, v, "staking %s" % k)}

    def altcoin(self):
        """El de v1 (CoinGecko + cambio a 90 días de Yahoo). No es el `crypto/altcoin_season.json` en sombra, que usa historial propio."""
        macro = _dict(self.run.read_prev("macro.json"))
        old = _dict(macro.get("market_mood")).get("altcoin_season")
        old = old if sc.ALTCOIN_V1(old, self.ctx) is None else None
        if old and not self.due("altcoin"):
            return old
        new = fm.build_altcoin_season({"market_mood": {"altcoin_season": old} if old else {}, "generated_at": macro.get("generated_at")})
        if not new or not self.ok(sc.ALTCOIN_V1, new, "altcoin season"):
            return old
        if not new.get("stale"):
            self.refreshed["altcoin"] = self.run.generated_at
        return new

    def build(self):
        p = self.prev
        t0 = time.monotonic()
        heatmap = self.step("heatmap", lambda: self.rows(self.spec["heatmap"], "heatmap"), _list(p.get("heatmap")))
        sector = self.step("sector_heatmap", lambda: self.rows(self.spec["sector_heatmap"], "sector_heatmap"), _list(p.get("sector_heatmap")))
        stocks, held = self.step("stocks", self.stocks, (_list(p.get("stocks")), []))
        benchmarks = self.step("benchmarks", self.benchmarks, _dict(p.get("benchmarks")))
        staking = self.step("staking", self.staking, _dict(p.get("staking")))
        funds = self.step("funds", self.funds, _dict(p.get("funds")))
        prof_prev = (_dict(p.get("fundamentals")), _dict(p.get("fx_usd")), _dict(_dict(p.get("health")).get("profiles")), [])
        fundamentals, fx, profiles, fx_stale = self.step("fundamentals", self.fundamentals, prof_prev)
        self.run.altcoin_v1 = self.step("altcoin season", self.altcoin, None)
        stale = sorted({r["symbol"] for r in heatmap + sector + stocks if r.get("stale")})
        health = {"stale_symbols": stale[:100], "fx_stale": fx_stale, "profiles": profiles}
        if held:
            health["held"] = held
        doc = {"schema": c.SCHEMA, "generated_at": self.run.generated_at, "refreshed": self.refreshed, "heatmap": heatmap,
               "sector_heatmap": sector, "stocks": stocks, "benchmarks": benchmarks, "staking": staking, "fundamentals": fundamentals,
               "fx_usd": fx, "funds": funds, "health": health}
        if self.ok(sc.EXTRAS_SPEC, doc, "documento entero") and len(c.dumps(doc)) <= c.MAX_BYTES["extras"]:
            self.run.emit(PATH, doc)
        else:
            self.run.copy_prev(PATH)
        _log("  extras.json: %d+%d mapas, %d acciones fuera del registro, %d perfiles, %d ETF (%.1f s)" % (
            len(heatmap), len(sector), len(stocks), len(fundamentals), len(funds), time.monotonic() - t0))


def build(run):
    if run.extras_spec is not None:
        _Builder(run).build()
