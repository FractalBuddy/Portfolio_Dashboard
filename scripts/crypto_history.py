"""
Historial diario PROPIO de las mayores criptomonedas (CoinGecko) y altcoin season calculado con él, EN SOMBRA (IMPL2, decisión P4 del dueño).
v1 (`data.json`) sigue siendo lo que lee el dashboard; esto solo añade ficheros nuevos a /v2/ y no cambia nada de lo ya publicado.

Ficheros (bajo /v2/):
  * `crypto/h/<id>.json`, uno por moneda (id de CoinGecko: único y estable; el símbolo no lo es):
        {"schema": 2, "id", "symbol", "currency": "USD", "unit": "currency", "points": [["AAAA-MM-DD", precio, "r"|"b"], ...], "as_of"}
    más, opcionales, `backfill` (fecha en que se rellenó hacia atrás con /market_chart; ya no se vuelve a pedir) y `out_since` (primer día fuera del
    conjunto seguido; se retira a los CRYPTO_HISTORY_RETIRE_DAYS). Un punto por día UTC, ordenado, sin repetidos, como mucho CRYPTO_HISTORY_MAX_DAYS
    días. Tercer elemento: de dónde sale el punto: "r" = de un run (el `current_price` de /coins/markets que el run ya pide), "b" = del relleno.
  * `crypto/altcoin_season.json`: % de las top-50 altcoins que superan a BTC en 90 días, con la definición de v1 (fm.compute_altcoin_season), sobre
    días UTC CERRADOS (as_of = ayer), una vez al día.
  * `crypto/h-manifest.json`: trozo de manifiesto (formato 2) de los ficheros de `crypto/h/` (lo escribe feed_v2.build_sharded_manifest).

Regla del punto diario: el valor del run más cercano al cierre UTC del día. Como los runs no van al cierre, se aproxima con «el ÚLTIMO run del día UTC»:
cada run sustituye el punto de hoy (idempotente dentro del día). El relleno toma, para el día D, el precio de CoinGecko con marca de tiempo más tardía
dentro de D, contando el de las 00:00 UTC de D+1 como cierre de D; nunca escribe el día de hoy (es de los runs) ni sustituye un punto que ya exista.
Si CoinGecko falla o una moneda no trae precio fresco de hoy, NO se escribe ningún punto nuevo (nunca uno inventado ni arrastrado) y se conserva lo
anterior tal cual.
"""
import math
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import requests

import feed_v2_common as c
import fetch_market_data as fm

CRYPTO_HISTORY_N = 75              # altcoins seguidas (además de BTC), tras el filtro estático de v1. El índice usa 50 tras el filtro completo (categorías);
#                                    con la lista real del 19-12-2026 unas 10 de las 75 son fondos/estables que solo excluyen las categorías: quedan ~65.
CRYPTO_HISTORY_MAX_DAYS = 400      # días que se conservan por moneda
CRYPTO_HISTORY_RETIRE_DAYS = 30    # días seguidos fuera del conjunto tras los que el fichero se retira (mientras, se conserva sin actualizar)
CRYPTO_HISTORY_MAX_FILES = 160     # tope de ficheros (75 + BTC + las que están saliendo); por encima se retiran primero las que llevan más tiempo fuera
CRYPTO_BACKFILL_DAYS = 365         # lo máximo que sirve el API público/Demo de CoinGecko hacia atrás
CRYPTO_BACKFILL_PER_RUN = 6        # monedas que se rellenan como mucho por run
CRYPTO_BACKFILL_GAP_S = 13.0       # el API sin clave admite ~5 llamadas/min por IP (compartida en los runners de GitHub): 1 cada 13 s
ALT_MAX_BASE_GAP_DAYS = 5          # como v1: el punto de referencia de hace 90 días puede estar hasta 5 días antes si falta el exacto
INDEX_STATUSES = ("ok", "insufficient_history")
SRC = ("r", "b")

MARKET_CHART_URL = "https://api.coingecko.com/api/v3/coins/{}/market_chart"


def log(msg):
    print(msg, file=sys.stderr)


def parse_day(s):
    try:
        return date.fromisoformat(str(s)) if isinstance(s, str) and len(s) == 10 else None
    except ValueError:
        return None


def _price(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 8) if math.isfinite(f) and 0 < f <= 1e10 and round(f, 8) > 0 else None


# ------------------------------------------------------------------------------------------------ ficheros de moneda
def load_doc(doc, cid):
    """Documento anterior (no fiable: viene del sitio publicado) -> {"symbol", "points": {fecha: (precio, src)}, "backfill", "out_since"} o None si no
    vale. Un punto malo invalida el fichero entero (no se mezcla historial dudoso con el nuevo)."""
    if not isinstance(doc, dict) or doc.get("id") != cid or doc.get("schema") != c.SCHEMA or not isinstance(doc.get("points"), list):
        return None
    pts, last = {}, None
    for p in doc["points"]:
        if not (isinstance(p, list) and len(p) == 3 and p[2] in SRC):
            return None
        d, v = parse_day(p[0]), _price(p[1])
        if d is None or v is None or (last is not None and d <= last):
            return None
        last = d
        pts[p[0]] = (v, p[2])
    sym = doc.get("symbol")
    return {"symbol": sym if isinstance(sym, str) else "", "points": pts,
            "backfill": doc.get("backfill") if parse_day(doc.get("backfill")) else None,
            "out_since": doc.get("out_since") if parse_day(doc.get("out_since")) else None}


def make_doc(cid, st, today):
    """Documento a publicar. Recorta a CRYPTO_HISTORY_MAX_DAYS días. None si no queda ningún punto."""
    first = (today - timedelta(days=CRYPTO_HISTORY_MAX_DAYS - 1)).isoformat()
    days = sorted(d for d in st["points"] if first <= d <= today.isoformat())
    if not days:
        return None
    doc = {"schema": c.SCHEMA, "id": cid, "symbol": st["symbol"], "currency": "USD", "unit": "currency",
           "points": [[d, st["points"][d][0], st["points"][d][1]] for d in days], "as_of": days[-1]}
    if st.get("backfill"):
        doc["backfill"] = st["backfill"]
    if st.get("out_since"):
        doc["out_since"] = st["out_since"]
    return doc


def select(rows):
    """Conjunto seguido: BTC + las CRYPTO_HISTORY_N primeras por capitalización que pasan el filtro ESTÁTICO de v1 (símbolos y nombre). Las que solo excluye
    el filtro por categorías (4 llamadas) ocupan hueco aquí, pero el índice las excluye igual que v1; el margen sobre 50 lo cubre."""
    out = []
    for r in rows:
        cid = r.get("id")
        if not c.safe_coin_id(cid):
            continue
        if cid == "bitcoin":
            out.insert(0, cid)
        elif len([x for x in out if x != "bitcoin"]) < CRYPTO_HISTORY_N and not fm._alt_is_excluded(r, set()):
            out.append(cid)
    return out


def fresh_prices(coins, today):
    """id -> (símbolo, precio) de las monedas cuyo precio es de HOY (CoinGecko `last_updated`); el resto no aporta punto (nada arrastrado)."""
    out = {}
    for co in coins:
        if co.get("as_of") == today.isoformat() and c.safe_coin_id(co.get("id")):
            p = _price(co.get("price"))
            if p is not None:
                out[co["id"]] = (co.get("symbol") or "", p)
    return out


# ------------------------------------------------------------------------------------------------ relleno (backfill)
class RateLimited(Exception):
    """429 de CoinGecko: se para el relleno del run, sin reintentos."""


def fetch_market_chart(cid, days=CRYPTO_BACKFILL_DAYS):
    """GET /coins/{id}/market_chart?vs_currency=usd&days=N&interval=daily, sin clave (como _cg_markets) y UNA sola vez: [[ms, precio], ...].
    Lanza RateLimited con un 429; LookupError con un 404 (la moneda no tiene serie: no se vuelve a pedir); otra excepción en cualquier otro fallo."""
    res = requests.get(MARKET_CHART_URL.format(quote(cid, safe="")), params={"vs_currency": "usd", "days": str(days), "interval": "daily"},
                       headers=fm._CG_HEADERS, timeout=fm._net_timeout(20))
    if res.status_code == 429:
        raise RateLimited()
    if res.status_code == 404:
        raise LookupError()
    res.raise_for_status()
    data = res.json()
    prices = data.get("prices") if isinstance(data, dict) else None
    if not isinstance(prices, list):
        raise ValueError("respuesta inesperada de CoinGecko")
    return prices


def chart_points(prices, today):
    """[[ms, precio], ...] -> {fecha: precio} de días CERRADOS (< hoy) y dentro de la ventana que se guarda. Para cada día UTC D, el precio con la marca más
    tardía dentro de D; una marca exacta de las 00:00 UTC cuenta como cierre del día anterior. Descarta lo no finito o <= 0."""
    best = {}
    first = today - timedelta(days=CRYPTO_HISTORY_MAX_DAYS - 1)
    for item in prices:
        if not (isinstance(item, (list, tuple)) and len(item) == 2) or isinstance(item[0], bool):
            continue
        try:
            ms = int(item[0])
            t = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        p = _price(item[1])
        if p is None:
            continue
        d = (t - timedelta(days=1)).date() if (t.hour, t.minute, t.second, t.microsecond) == (0, 0, 0, 0) else t.date()
        if not (first <= d < today):
            continue
        if d not in best or ms > best[d][0]:
            best[d] = (ms, p)
    return {d.isoformat(): v[1] for d, v in best.items()}


def backfill(states, order, today, fetch=None, sleep=None):
    """Rellena hacia atrás como mucho CRYPTO_BACKFILL_PER_RUN monedas de `order` (orden de capitalización) que no tengan `backfill`. Solo añade días que
    faltan (nunca sustituye un punto). Para en seco ante el primer 429 o si se acaba el presupuesto de tiempo. Devuelve {"done", "calls", "stopped"}."""
    fetch = fetch or fetch_market_chart
    sleep = sleep or fm._nap
    todo = [cid for cid in order if cid in states and not states[cid].get("backfill")][:CRYPTO_BACKFILL_PER_RUN]
    stats = {"done": 0, "calls": 0, "stopped": None}
    for i, cid in enumerate(todo):
        if fm._budget_exhausted():
            stats["stopped"] = "presupuesto"
            break
        if i:
            sleep(CRYPTO_BACKFILL_GAP_S)
        stats["calls"] += 1
        try:
            prices = fetch(cid)
        except RateLimited:
            stats["stopped"] = "429"
            log("  ! historial cripto: 429 de CoinGecko en el relleno; se para hasta el próximo run")
            break
        except LookupError:
            states[cid]["backfill"] = today.isoformat()                          # sin serie en CoinGecko: no se vuelve a pedir
            continue
        except Exception as e:                                                   # noqa: BLE001 - sin el texto: puede llevar la URL
            log("  ! historial cripto: relleno de %s fallido (%s); se reintentará otro run" % (cid, type(e).__name__))
            continue
        pts = states[cid]["points"]
        for d, p in chart_points(prices, today).items():
            pts.setdefault(d, (p, "b"))
        states[cid]["backfill"] = today.isoformat()
        stats["done"] += 1
    return stats


# ------------------------------------------------------------------------------------------------ índice en sombra
def change_90d(points, as_of):
    """% de cambio entre el punto de `as_of` y el de as_of - 90 días (o el más cercano anterior, hasta ALT_MAX_BASE_GAP_DAYS). None sin ventana completa."""
    end = points.get(as_of.isoformat())
    if end is None:
        return None
    target = as_of - timedelta(days=fm.ALT_WINDOW_DAYS)
    for k in range(ALT_MAX_BASE_GAP_DAYS + 1):
        base = points.get((target - timedelta(days=k)).isoformat())
        if base is not None:
            return (end[0] / base[0] - 1) * 100
    return None


def altcoin_index(rows, states, excluded_ids, as_of):
    """Índice con la definición de v1 (fm.compute_altcoin_season: top-50 altcoins no excluidas por orden de capitalización, BTC como vara de medir, mínimo
    ALT_MIN_COINS), con el cambio a 90 días sacado del historial propio en vez de Yahoo. Devuelve el documento de crypto/altcoin_season.json."""
    by_key, dup = {}, set()
    for r in rows:
        key = (str(r.get("symbol") or "").strip().upper(), r.get("current_price"))
        if key in by_key:
            dup.add(key)
        by_key[key] = r.get("id")
    usable = {"n": 0}

    def change_fn(sym, price):
        key = (str(sym).strip().upper(), price)
        cid = by_key.get(key) if key not in dup else None
        st = states.get(cid) if cid else None
        ch = change_90d(st["points"], as_of) if st else None
        if ch is not None and cid != "bitcoin":
            usable["n"] += 1
        return ch

    doc = {"schema": c.SCHEMA, "as_of": as_of.isoformat(), "window_days": fm.ALT_WINDOW_DAYS}
    res = fm.compute_altcoin_season(rows, excluded_ids, change_fn=change_fn)
    if res:
        doc.update({"n": res["total"], "beat_btc": res["outperforming"], "index": res["value"], "status": "ok"})
    else:
        doc.update({"n": min(usable["n"], fm.ALT_TOP_N), "status": "insufficient_history"})
    return doc


def coverage(docs):
    """Resumen para health.json: monedas en el conjunto (sin las que están saliendo) y sus días con punto (mínimo y mediana)."""
    days = [len(d["points"]) for d in docs if not d.get("out_since")]
    return {"coins": len(days), "days_min": min(days) if days else None, "days_median": int(statistics.median(days)) if days else None}


def v1_altcoin(path):
    """Valor de v1 (market_mood.altcoin_season de un data.json local) para el log de comparación, o None."""
    import json
    try:
        with open(path, encoding="utf-8") as f:
            alt = json.load(f).get("market_mood", {}).get("altcoin_season")
        return alt if isinstance(alt, dict) and isinstance(alt.get("value"), (int, float)) else None
    except (OSError, ValueError, AttributeError):
        return None
