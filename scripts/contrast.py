#!/usr/bin/env python3
"""
Contraste diario del feed v2 PUBLICADO con fuentes independientes de Yahoo: cambios del BCE (Frankfurter, sin clave) e índices oficiales (FRED, con
FRED_API_KEY) y acciones/ETF de EE. UU. (Finnhub, con FINNHUB_API_KEY). No publica ni cambia nada: sale con 1 (workflow en rojo, GitHub avisa al dueño) si un dato no cuadra o va atrasado.

    python3 scripts/contrast.py --base-url https://usuario.github.io/repo/v2

Se comparan los últimos COMPARE_BARS cierres con fecha común. Las tolerancias cazan errores gruesos (unidad, par invertido, dato de otra serie o de
otro día), no diferencias de hora: el BCE fija a las 14:15 CET y Yahoo cierra la divisa por la noche.
Para no avisar por ruido, falla solo si un símbolo se desvía en 2 de esos 5 cierres, si el desvío es enorme o si va atrasado.
Solo biblioteca estándar. Los mensajes nunca incluyen URLs (la de FRED lleva la clave) ni precios de Finnhub (el log es público y su licencia es de
uso personal): de Finnhub solo sale el porcentaje de desvío.
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import feed_v2_common as c

COMPARE_BARS = 5
MIN_DEVIATIONS = 2               # un único cierre desviado es casi siempre ruido (hora de fijación, dato suelto): avisa, no falla
GROSS_FACTOR = 10                # salvo desvío enorme (10 veces la tolerancia: unidad o par equivocado), que falla a la primera
FETCH_TRIES, FETCH_WAIT = 3, 10  # un corte de red puntual no debe acabar en correo
MAX_LAG_DAYS = 4                 # la referencia tiene cierres más de 4 días posteriores al último del feed: atrasado (un puente largo cabe)
LOOKBACK_DAYS = 30
FX_TOLERANCE = 0.025
INDEX_SERIES = {"^GSPC": ("SP500", 0.005), "^DJI": ("DJIA", 0.005), "^IXIC": ("NASDAQCOM", 0.005), "^NDX": ("NASDAQ100", 0.005),
                "^N225": ("NIKKEI225", 0.005), "^VIX": ("VIXCLS", 0.02)}
MAX_BYTES = 2_000_000
STOCK_TOLERANCE = 0.01
OTC_TOLERANCE = 0.03             # ADR extrabursátil (cinco letras acabadas en Y o F): poco volumen, cada fuente cierra con un último precio distinto
FINNHUB_PAUSE = 1.1              # plan gratuito: 60 peticiones por minuto
FINNHUB_MAX_ERRORS = 10          # tantos fallos seguidos = fuente caída o clave mala: se deja de insistir
NEW_YORK = ZoneInfo("America/New_York")


def fetch_json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "portfolio-feed-contrast", **(headers or {})})
    for attempt in range(1, FETCH_TRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return json.loads(res.read(MAX_BYTES))
        except (OSError, ValueError) as exc:                # red, HTTP o respuesta cortada
            if attempt == FETCH_TRIES or getattr(exc, "code", None) == 404:      # un 404 no cambia al reintentar
                raise
            time.sleep(FETCH_WAIT)


def compare(feed, ref, tolerance, hide=False):
    """feed y ref: {fecha ISO: cierre}. -> (nº de fechas comparadas, problemas que fallan, desvíos sueltos que solo avisan)."""
    if not feed or not ref:
        return 0, [], []
    off, gross = [], False
    common = sorted(set(feed) & set(ref))[-COMPARE_BARS:]
    for d in common:
        diff = feed[d] / ref[d] - 1
        if abs(diff) > tolerance:
            off.append("%s: %+.1f %%" % (d, diff * 100) if hide else "%s: feed %g, referencia %g (%+.1f %%)" % (d, feed[d], ref[d], diff * 100))
            gross = gross or abs(diff) > tolerance * GROSS_FACTOR
    bad, loose = (off, []) if gross or len(off) >= MIN_DEVIATIONS else ([], off)
    lag = (date.fromisoformat(max(ref)) - date.fromisoformat(max(feed))).days
    if lag > MAX_LAG_DAYS:
        bad = bad + ["atrasado: último cierre %s, la referencia llega a %s" % (max(feed), max(ref))]
    return len(common), bad, loose


def feed_closes(base, sym, today, fetch):
    closes = {}
    for year in {(today - timedelta(days=LOOKBACK_DAYS)).year, today.year}:
        rel = urllib.parse.quote(c.year_path(sym, year))
        try:
            doc = fetch(base + "/" + rel)
        except Exception:                                   # noqa: BLE001 - en enero el año nuevo puede no existir todavía
            continue
        closes.update((d, v) for d, v in zip(doc["d"], doc["c"]) if v > 0)
    return closes


def ecb_rates(pairs, start, fetch):
    """{símbolo: {fecha: cambio}} para los pares XXXYYY=X (YYY por cada XXX). Una petición por divisa base."""
    by_base, out = {}, {}
    for sym in pairs:
        by_base.setdefault(sym[:3], []).append(sym)
    for base, syms in sorted(by_base.items()):
        query = urllib.parse.urlencode({"base": base, "symbols": ",".join(sorted(s[3:6] for s in syms))})
        doc = fetch("https://api.frankfurter.dev/v1/%s..?%s" % (start.isoformat(), query))
        for sym in syms:
            out[sym] = {d: r[sym[3:6]] for d, r in doc["rates"].items() if r.get(sym[3:6], 0) > 0}
    return out


def fred_closes(series, start, key, fetch):
    query = urllib.parse.urlencode({"series_id": series, "api_key": key, "file_type": "json", "observation_start": start.isoformat()})
    doc = fetch("https://api.stlouisfed.org/fred/series/observations?" + query)
    return {o["date"]: float(o["value"]) for o in doc["observations"] if o["value"] not in (".", "")}


def us_listed(row):
    """Acción o ETF cotizado en EE. UU.: en dólares y sin sufijo de mercado, índice, divisa ni futuro."""
    return row.get("currency") == "USD" and not any(ch in row["s"] for ch in ".^=")


def finnhub_closes(sym, feed, key, fetch):
    """{fecha: cierre} del último día de Finnhub y del anterior (la fecha del anterior se toma del feed: /quote no la da)."""
    query = urllib.parse.urlencode({"symbol": sym.replace("-", ".")})          # clases de acción: BRK-B en Yahoo, BRK.B en Finnhub
    doc = fetch("https://finnhub.io/api/v1/quote?" + query, headers={"X-Finnhub-Token": key})
    last, prev, stamp = doc.get("c"), doc.get("pc"), doc.get("t")
    if not last or not stamp:
        return {}
    day = datetime.fromtimestamp(stamp, NEW_YORK).date().isoformat()
    out = {day: float(last)}
    before = [d for d in feed if d < day]
    if prev and before and (date.fromisoformat(day) - date.fromisoformat(max(before))).days <= MAX_LAG_DAYS:
        out[max(before)] = float(prev)
    return out


def run(base, today, fred_key, fetch=fetch_json, log=print, finnhub_key="", pause=time.sleep):
    index = fetch(base + "/index.json")
    published = [r["s"] for r in index["symbols"] if r.get("kind") == "yahoo" and r.get("status") == "active"]
    start = today - timedelta(days=LOOKBACK_DAYS)
    refs, unavailable = {}, []
    pairs = [s for s in published if len(s) == 8 and s.endswith("=X") and s[:6].isalpha()]
    try:
        for sym, rates in ecb_rates(pairs, start, fetch).items():
            refs[sym] = (rates, FX_TOLERANCE)
    except Exception as exc:                                # noqa: BLE001
        unavailable.append("BCE (%s)" % type(exc).__name__)
    if not fred_key:
        unavailable.append("FRED (sin FRED_API_KEY)")
    else:
        for sym, (series, tolerance) in INDEX_SERIES.items():
            if sym not in published:
                continue
            try:
                refs[sym] = (fred_closes(series, start, fred_key, fetch), tolerance)
            except Exception as exc:                        # noqa: BLE001
                unavailable.append("FRED %s (%s)" % (series, type(exc).__name__))
    checked, bad, loose = 0, [], []
    stocks = sorted(r["s"] for r in index["symbols"] if r["s"] in published and us_listed(r))
    if stocks and not finnhub_key:
        unavailable.append("Finnhub (sin FINNHUB_API_KEY)")
        stocks = []
    for sym, (ref, tolerance) in sorted(refs.items()):
        n, problems, single = compare(feed_closes(base, sym, today, fetch), ref, tolerance)
        if not n:
            unavailable.append("%s (sin fechas comunes)" % sym)
        checked += bool(n)
        bad += ["%s %s" % (sym, p) for p in problems]
        loose += ["%s %s" % (sym, p) for p in single]
    n_stocks, unmatched, errors = 0, [], 0
    for sym in stocks:
        feed = feed_closes(base, sym, today, fetch)
        try:
            ref = finnhub_closes(sym, feed, finnhub_key, fetch)
            errors = 0
        except Exception as exc:                            # noqa: BLE001
            errors += 1
            unmatched.append(sym)
            if errors >= FINNHUB_MAX_ERRORS:
                unavailable.append("Finnhub (%s, %d fallos seguidos)" % (type(exc).__name__, errors))
                break
            continue
        finally:
            pause(FINNHUB_PAUSE)
        n, problems, single = compare(feed, ref, OTC_TOLERANCE if len(sym) == 5 and sym[-1] in "YF" else STOCK_TOLERANCE, hide=True)
        if not n:
            unmatched.append(sym)
        n_stocks += bool(n)
        checked += bool(n)
        bad += ["%s %s" % (sym, p) for p in problems]
        loose += ["%s %s" % (sym, p) for p in single]
    if unmatched:
        unavailable.append("%d acciones sin dato en Finnhub: %s" % (len(unmatched), ", ".join(unmatched[:10])))
    if stocks:
        log("Acciones de EE. UU. comparadas: %d de %d" % (n_stocks, len(stocks)))
    for item in unavailable:
        log("::warning::Sin contrastar: %s" % item)
    for item in loose:
        log("::warning::Desvío suelto (no falla): %s" % item)
    for item in bad:
        log("::error::No cuadra: %s" % item)
    log("Contraste: %d símbolos comparados, %d problemas, %d avisos" % (checked, len(bad), len(unavailable) + len(loose)))
    return 1 if bad or not checked else 0       # no comparar nada también es un fallo: un contraste mudo no sirve


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-url", required=True)
    args = ap.parse_args(argv)
    return run(args.base_url.rstrip("/"), datetime.now(timezone.utc).date(), os.environ.get("FRED_API_KEY", "").strip(),
               finnhub_key=os.environ.get("FINNHUB_API_KEY", "").strip())


if __name__ == "__main__":
    sys.exit(main())
