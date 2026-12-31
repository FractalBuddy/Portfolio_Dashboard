#!/usr/bin/env python3
"""Compara campo a campo `v2/extras.json` (+ `macro.json`) con el `data.json` de v1.

    python3 scripts/compare_extras_v1.py --v1 data.json --site site/v2

Las dos fotos no son del mismo instante: la tabla dice, por campo, cuántos valores son iguales, cuántos difieren <= 2 %, cuántos más y cuántos faltan en
cada lado, con ejemplos de lo que no casa. No decide nada (sale 0); sale 1 si algo de v1 no está en v2.
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

PRICE = {"symbol", "name", "region", "price", "change_pct", "change_pct_7d", "volume_ratio", "sparkline", "currency", "price_unit_divisor", "as_of",
         "stale", "stale_since"}
BIG = {"history", "intraday", "intraday_tz", "history_stale"}


def flatten(v, path=""):
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            out.update(flatten(x, "%s.%s" % (path, k) if path else str(k)))
        return out
    return {path: v}


def sections(v1, ex, macro, covered):
    """(sección, clave, fila v1, fila v2)."""
    for key in ("heatmap", "sector_heatmap"):
        new = {r["symbol"]: r for r in ex.get(key) or []}
        for r in v1.get(key) or []:
            yield key, r["symbol"], r, new.get(r["symbol"])
    rows = {r["symbol"]: r for r in ex.get("stocks") or []}
    for r in v1.get("stocks") or []:
        s = r["symbol"]
        yield "fundamentals", s, {k: v for k, v in r.items() if k not in PRICE | BIG}, (ex.get("fundamentals") or {}).get(s)
        if s not in covered:                                                 # las publicadas van en s/<SYM>/latest.json
            yield "stocks (precio)", s, {k: v for k, v in r.items() if k in PRICE}, rows.get(s)
    for r in v1.get("funds") or []:
        yield "funds", r["symbol"], {k: r[k] for k in ("facts", "analytics") if k in r}, (ex.get("funds") or {}).get(r["symbol"])
    for key, pts in (v1.get("benchmarks") or {}).items():
        new = {p["date"]: p for p in (ex.get("benchmarks") or {}).get(key) or []}
        for p in pts:
            if not new or p["date"] >= min(new):                              # (la ventana de 90 días avanza)
                yield "benchmarks." + key, p["date"], p, new.get(p["date"])
    for k, v in (v1.get("staking") or {}).items():
        yield "staking", k, v, (ex.get("staking") or {}).get(k)
    for k, v in (v1.get("market_mood") or {}).items():
        yield "market_mood", k, v, (macro.get("market_mood") or {}).get(k)
    yield "health", "profiles", (v1.get("health") or {}).get("profiles") or {}, (ex.get("health") or {}).get("profiles")


def compare(v1, ex, macro, covered=frozenset()):
    stats, examples = defaultdict(Counter), defaultdict(list)
    for sec, key, old, new in sections(v1, ex, macro, covered):
        a, b = flatten(old), flatten(new or {})
        for field, x in a.items():
            name = sec + ": " + (field.split(".")[0] if field.startswith("analytics.annual") else field)
            if field not in b:
                kind = "falta_en_v2"
            elif b[field] == x:
                kind = "igual"
            elif all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in (x, b[field])) and abs(b[field] - x) <= 0.02 * abs(x):
                kind = "<=2%"
            else:
                kind = "distinto"
            stats[name][kind] += 1
            if kind in ("falta_en_v2", "distinto") and len(examples[name]) < 2:
                examples[name].append((key, x if not isinstance(x, list) else x[-3:], b.get(field) if not isinstance(b.get(field), list) else b[field][-3:]))
        for field in set(b) - set(a):
            stats[sec + ": " + field]["solo_en_v2"] += 1
    return stats, examples


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--v1", required=True)
    ap.add_argument("--site", required=True)
    ap.add_argument("--registry", default="registry.json", help="para saber qué acciones de v1 ya van en s/<SYM>/latest.json")
    a = ap.parse_args(argv)

    def load(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    macro = os.path.join(a.site, "macro.json")
    stats, examples = compare(load(a.v1), load(os.path.join(a.site, "extras.json")), load(macro) if os.path.isfile(macro) else {},
                              {e["symbol"] for e in load(a.registry)["symbols"] if e["status"] == "active"})
    total = Counter()
    for name in sorted(stats):
        total.update(stats[name])
        if set(stats[name]) != {"igual"}:
            print("%-55s %s %s" % (name, dict(stats[name]), examples.get(name, "")))
    print("TOTAL", dict(total))
    return 1 if total["falta_en_v2"] else 0


if __name__ == "__main__":
    sys.exit(main())
