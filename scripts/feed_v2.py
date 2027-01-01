#!/usr/bin/env python3
"""
Generador del feed GENÉRICO v2 (schema 2): un fichero por símbolo, sin datos del dueño, para publicar en GitHub Pages bajo /v2/.

    python scripts/feed_v2.py --registry registry.json --out site/v2 --prev prev_site/v2

Qué hace (y qué reutiliza de `fetch_market_data.py`, la lógica probada del feed v1: ritmo y 429 de Yahoo, presupuesto de tiempo, FRED, CNN,
alternative.me, CoinGecko, RSS):

  * Lee `registry.json` (lista pública y neutra de símbolos) y el estado del run anterior (`health.json` del sitio publicado).
  * HISTÓRICO INCREMENTAL: de cada símbolo pide solo ~1 mes de barras diarias (más si lleva tiempo sin actualizarse) y las fusiona por fecha con
    lo ya publicado. Un símbolo nuevo baja 10 años una sola vez (máx. BACKFILL_MAX_PER_RUN por run). Los años cerrados no se reescriben.
  * NIVELES: hot en cada run (4 veces al día) y con intradía de 5 min, warm y cold una vez tras cada cierre de su mercado, solo con sesiones cerradas.
  * SÍMBOLOS MUERTOS NO BLOQUEAN: un símbolo que falla conserva sus últimos datos marcados `stale`; tras FAIL_STREAK_INVALID fallos seguidos pasa a
    `invalid` (se reintenta una vez a la semana); uno congelado desde hace >45 días pasa a `delisted`. Si fallan casi todos a la vez (Yahoo caído)
    no se penaliza a nadie.
  * NUNCA PRECIOS <= 0: una barra con CIERRE no finito o <= 0 (el WTI cerró en negativo el 2020-04-20) se descarta antes de escribir y se anota en
    `health.json` (problems.dropped_bars) con su MOTIVO (close_le_0, close_not_finite, close_missing). Un open/high/low malo con cierre bueno NO descarta la
    barra: se repara con el cierre (el 2020-04-21 el WTI cerró en +10,01 $ con mínimo negativo). Más de MAX_DROPPED_BARS (3) o más del 1 % de las barras
    de un símbolo descartadas = datos sospechosos: no se publica.
  * DIVISA/UNIDAD EXPLÍCITAS (BE-01): cada serie lleva `currency` y `unit`; si Yahoo informa otra divisa/escala que la declarada en el registro
    (GBp frente a GBP), el símbolo NO se publica en este run.
  * Además: cripto (CoinGecko, hasta 250 por lote), macro (FX, tipos, IPC, VIX, Fear & Greed, calendario), noticias y salud del run.

Salida (todo bajo --out): index.json, s/<SYM>/{latest.json,d/<AAAA>.json,i.json}, crypto/latest.json, macro.json, news.json, health.json,
index-root.json + index/<NNN>.json y health-root.json + health/<NNN>.json (los mismos datos que index.json y health.json, por trozos; aditivo),
crypto/h/<id>.json + crypto/altcoin_season.json (IMPL2: historial cripto propio y altcoin season en sombra, ver crypto_history.py),
manifest.json (formato 1: ruta -> bytes + sha256 de todo lo anterior) y, aditivo desde MANIFEST_ESCALA, manifest-root.json + s/<SYM>/manifest.json
(formato 2: el mismo contenido partido por símbolo). El workflow lo valida con `sanity_check_v2.py` y lo publica con deploy-pages.
"""
import argparse
import functools
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

import crypto_history as ch
import extras_v2 as ex
import profile_v2 as pf
import feed_v2_common as c
import fetch_market_data as fm
import splits as sp
import sanity_check_v2 as sc      # solo biblioteca estándar; AT-04: las MISMAS reglas que el job publish

# --- Cadencia y cupos -------------------------------------------------------------------------------------------------------------
BACKFILL_MAX_PER_RUN = 80          # descargas largas (5-10 años) por run: reparte el alta de símbolos nuevos y el riesgo de 429
FROZEN_DAYS = 45                   # última barra más vieja que esto (con Yahoo respondiendo) = deslistado o congelado
STALE_BAR_DAYS = fm.STALE_BAR_DAYS # última barra más vieja que esto = el precio se publica marcado `stale`
STALE_CARRY_MAX_DAYS = fm.STALE_CARRY_MAX_DAYS
REBASE_TOLERANCE = 0.02            # el pasado guardado difiere >2 % (mediana) del que da Yahoo ahora: split/ajuste => se baja entero otra vez
MIN_OVERLAP = 3                    # fechas comunes mínimas para juzgar el rebase
WITHDRAWN_DAYS = 20                # solo se revisan las barras guardadas de estos últimos días (lo que cubre la descarga de 1 mes)
MAX_WITHDRAWN = 2                  # más días retirados que estos = descarga rara: no se borra nada
GLOBAL_OUTAGE_RATIO = 0.5          # si falla más de la mitad de lo intentado (con ≥10 intentos) es Yahoo, no los símbolos: nadie se penaliza
MAX_DROPPED_BARS = 3               # barras descartadas (precio no finito o <= 0) que se toleran por símbolo en todo su histórico...
MAX_DROPPED_FRACTION = 0.01        # ...y como fracción de sus barras: por encima, los datos del símbolo se consideran sospechosos y NO se publica
FAIL_CLASSES = ("empty", "http_error", "timeout", "parse", "unit", "suspect")   # motivos de fallo de un símbolo en health.json (clase cerrada, nunca texto libre)
DROP_REASONS = ("close_missing", "close_not_finite", "close_le_0", "spike", "price_range", "unknown")  # motivo de una barra descartada; `unknown` = anotada antes de registrar el motivo
DROPPED_KEEP = 50                  # fechas descartadas que se recuerdan por símbolo en health.json (el tope de arriba ya las corta mucho antes)
INTRADAY_MAX_BARS = 800
V2_YAHOO_BUDGET_SECONDS = 13 * 60
V2_HARD_BUDGET_SECONDS = 17 * 60   # BE-12: tope global del run (el job tiene más margen para descargar el sitio anterior y subir el artefacto)
REALERT_QUIET_DAYS = 30            # un símbolo que vuelve a romperse antes de este plazo (va y viene) no se avisa otra vez
CRYPTO_TOP_N = 250
CRYPTO_BATCH = 250                 # CoinGecko admite hasta 250 por página
CRYPTO_MAX_CARRY_DAYS = 7
NEWS_WATCHLIST_MAX = 25            # símbolos con titulares propios (los primeros hot que sean acciones/ETF)
NEWS_PER_SYMBOL = 2
YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={}&region=US&lang=en-US"
CAL_MAX = 40
CAL_RELEASES = (                     # (release_id de FRED, etiqueta)
    (10, "US CPI"), (50, "US Employment Situation"), (53, "US GDP"),
    (54, "US Personal Income and Outlays (PCE)"), (9, "US Retail Sales"),
)
# Las decisiones de la Fed no salen de FRED (su "FOMC Press Release" trae una fecha cada día): lista oficial de federalreserve.gov (segundo día de cada
# reunión; la de octubre de 2027 no decide tipos). Ampliar cuando la Fed publique el calendario de 2028.
FOMC_DECISIONS = ("2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17", "2028-01-26")
_COIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._\-]{0,79}$")   # se usa con fullmatch: `$` aceptaría un «\n» final
_COIN_SYM_RE = re.compile(r"^[A-Za-z0-9.\-]{1,15}$")
_FX_PAIR_RE = re.compile(r"^([A-Z]{3})([A-Z]{3})=X$")


def log(msg):
    print(msg, file=sys.stderr)


def iso_z(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_z(s):
    try:
        return datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_day_uncached(s):
    """La versión de siempre, sin memoria (la usa la prueba que exige el sitio idéntico byte a byte con y sin la optimización)."""
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


@functools.lru_cache(maxsize=1 << 16)
def _parse_day_key(key):
    return _parse_day_uncached(key)


def parse_day(s):
    """Fecha (date) de los 10 primeros caracteres de `s`, o None. ESCALA_V2, bloque 2: memorizada (es una función pura de esos 10 caracteres y las mismas
    ~520 fechas se repiten en todos los símbolos; strptime era la mitad del CPU del build). `date` es inmutable: compartir el objeto no cambia nada."""
    return _parse_day_key(str(s)[:10])


YAHOO_HTTP_KIND_RE = re.compile(r"^(?:chart:[a-z0-9]{1,12}|quoteSummary|timeseries|quote|search|otro)$")
YAHOO_HTTP_MAX_KINDS = 30


def yahoo_http_doc(counter):
    """`run.yahoo_http` de health.json (IMPL1, decisión P1 = A): peticiones HTTP REALES a Yahoo del run, por clase de fm.yahoo_http_kind.
    {"total": n, "by_kind": {clase: n}}; total = suma de by_kind. Una clase con forma inesperada (no debería pasar: las fija el código) se suma a
    "otro"; las de cuenta 0 no se escriben. Sin contador (p. ej. build_health llamado suelto) -> None y el campo no aparece."""
    if counter is None:
        return None
    by = Counter()
    for k, v in getattr(counter, "by", {}).items():
        n = int(v)
        if n > 0:
            by[k if isinstance(k, str) and YAHOO_HTTP_KIND_RE.fullmatch(k) else "otro"] += n
    kinds = sorted(by.items())
    if len(kinds) > YAHOO_HTTP_MAX_KINDS:                                       # tope de tamaño: lo que sobra va a "otro" (el total no cambia)
        keep, rest = kinds[:YAHOO_HTTP_MAX_KINDS - 1], kinds[YAHOO_HTTP_MAX_KINDS - 1:]
        by = Counter(dict(keep))
        by["otro"] += sum(v for _, v in rest)
        kinds = sorted(by.items())
    return {"total": sum(v for _, v in kinds), "by_kind": dict(kinds)}


class Counting:
    """Cuenta las peticiones HTTP de `requests.get` (CoinGecko, FRED, RSS, CNN, alternative.me...) por familia de host durante el run.
    Yahoo va por curl_cffi (yfinance) y se cuenta aparte, con los contadores del propio fetch_market_data."""
    def __init__(self):
        self.by = Counter()
        self._orig = None

    def __enter__(self):
        self._orig = requests.get

        def counted(url, *a, **k):
            host = re.sub(r"[^a-z0-9.\-:]", "", str(url).split("://", 1)[-1].split("/", 1)[0].lower())[:60] or "otro"
            self.by[host] += 1
            return self._orig(url, *a, **k)
        requests.get = counted
        return self

    def __exit__(self, *exc):
        requests.get = self._orig
        return False


# ------------------------------------------------------------------------------------------------------------------------------
# Barras
# ------------------------------------------------------------------------------------------------------------------------------
def _num(v, default):
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _field(v):
    """Valor de una celda de precio -> (estado, número). 'missing' = None/NaN, 'bad' = no numérico o infinito, 'ok' = finito."""
    if v is None:
        return "missing", None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "bad", None
    if math.isnan(f):
        return "missing", None
    return ("ok", f) if math.isfinite(f) else ("bad", None)


def split_bars(df, today, unit=None):
    """DataFrame de Yahoo -> (barras, descartadas). Barras {d,o,h,l,c,v} ordenadas, sin fechas repetidas ni futuras, con low <= close <= high
    (se reparan máximo/mínimo que no contienen apertura o cierre) y redondeo a 6 decimales. `descartadas` es {fecha: motivo}.

    El feed NUNCA lleva precios <= 0 ni no finitos (el WTI cerró en negativo el 2020-04-20). Solo se DESCARTA una barra por su CIERRE:
    `close_missing` (celda o columna vacía), `close_not_finite` (infinito o no numérico) o `close_le_0` (cero o negativo). Un open/high/low no finito
    o <= 0 con cierre bueno (el 2020-04-21 el WTI cerró en +10,01 $ con mínimo de -40,32) NO descarta la barra: ese campo se sustituye por el cierre.
    Una fila sin ningún precio (Yahoo a veces devuelve filas vacías) no es una barra ni cuenta como descartada.
    Con `unit`, un cierre fuera del rango plausible de esa unit (feed_v2_common.PLAUSIBLE_PRICE) se descarta igual (`price_range`, AU-06)."""
    limit = today + timedelta(days=1)

    def col(name):
        return df[name].tolist() if name in df.columns else None

    cols = {k: col(k) for k in ("Open", "High", "Low", "Close", "Volume")}
    days = [i.strftime("%Y-%m-%d") for i in df.index]
    out, dropped = {}, {}
    for i, day in enumerate(days):
        d = parse_day(day)
        if d is None or d > limit:
            continue
        cells = {k: _field(v[i]) if v is not None else None for k, v in cols.items() if k != "Volume"}
        present = [x for x in cells.values() if x is not None]
        if all(st == "missing" for st, _ in present):
            continue                                                        # fila vacía: no es una barra
        close = cells["Close"]
        if close is None or close[0] == "missing":
            dropped[day] = "close_missing"
            continue
        if close[0] == "bad":
            dropped[day] = "close_not_finite"
            continue
        if close[1] <= 0:
            dropped[day] = "close_le_0"
            continue
        if unit is not None and not c.price_plausible(unit, close[1]):
            dropped[day] = "price_range"
            continue
        cl = close[1]
        o, h, lo = (cells[k][1] if cells[k] is not None and cells[k][0] == "ok" and cells[k][1] > 0 else cl for k in ("Open", "High", "Low"))
        hi, lo = max(h, o, cl, lo), min(h, o, cl, lo)
        vol = _num(cols["Volume"][i] if cols["Volume"] is not None else None, 0.0)
        out[day] = {"d": day, "o": round(o, 6), "h": round(hi, 6), "l": round(lo, 6), "c": round(cl, 6), "v": int(vol) if vol > 0 else 0}
    return [out[k] for k in sorted(out)], {d: why for d, why in sorted(dropped.items()) if d not in out}


def bars_from_df(df, today):
    """Solo las barras de `split_bars` (ver allí qué se descarta)."""
    return split_bars(df, today)[0]


def closed_bars(entry, bars, now):
    """Sin la barra de una sesión que aún no ha cerrado: su «cierre» sería el precio de ese instante."""
    last = c.last_settle(entry, now).date().isoformat()
    return [b for b in bars if b["d"] <= last]


def merge_bars(old, new):
    """Fusiona por fecha: la barra nueva sustituye a la antigua de la misma fecha."""
    by = {b["d"]: b for b in old}
    by.update({b["d"]: b for b in new})
    return [by[k] for k in sorted(by)]


def rebase_ratio(old, new):
    """Mediana de cierre_guardado / cierre_nuevo en las fechas comunes. ~1 si el pasado guardado sigue valiendo; ≠1 tras un split o un ajuste.
    None si hay menos de MIN_OVERLAP fechas comunes."""
    nb = {b["d"]: b["c"] for b in new}
    ratios = [b["c"] / nb[b["d"]] for b in old if b["d"] in nb and nb[b["d"]] > 0]
    return statistics.median(ratios) if len(ratios) >= MIN_OVERLAP else None


def withdrawn_days(old, new, df, today):
    """Fechas guardadas que Yahoo dio y ya no trae de ninguna forma (p. ej. una barra inventada en un festivo). Solo dentro de la descarga (con barras
    antes y después) y recientes. Un día que viene como fila sin precio (attrs["null_days"]) sigue siendo una sesión: se conserva. Sin esa lista no se juzga."""
    blank = df.attrs.get("null_days")
    if blank is None or not new:
        return set()
    seen = set(blank) | {i.strftime("%Y-%m-%d") for i in df.index}
    since = (today - timedelta(days=WITHDRAWN_DAYS)).isoformat()
    gone = {b["d"] for b in old if max(new[0]["d"], since) < b["d"] < new[-1]["d"] and b["d"] not in seen}
    return gone if len(gone) <= MAX_WITHDRAWN else set()


def year_doc(sym, entry, year, bars):
    return {"schema": c.SCHEMA, "s": sym, "y": year, "currency": entry["currency"], "unit": entry["unit"],
            "d": [b["d"] for b in bars], "o": [b["o"] for b in bars], "h": [b["h"] for b in bars],
            "l": [b["l"] for b in bars], "c": [b["c"] for b in bars], "v": [b["v"] for b in bars]}


def bars_from_year_doc(doc):
    try:
        cols = [doc[k] for k in "dohlcv"]
        if not all(isinstance(x, list) and len(x) == len(cols[0]) for x in cols):
            return []
        return [{"d": d, "o": o, "h": h, "l": lo, "c": cl, "v": v} for d, o, h, lo, cl, v in zip(*cols)]
    except (KeyError, TypeError):
        return []


def period_for_gap(gap_days):
    """Periodo de Yahoo que cubre el hueco con solape suficiente para fusionar y comprobar el rebase."""
    for limit, period in ((20, "1mo"), (80, "3mo"), (170, "6mo"), (350, "1y"), (1700, "5y")):
        if gap_days <= limit:
            return period
    return "10y"


def fail_class_of(exc):
    """Clase cerrada (FAIL_CLASSES) de una excepción: nunca el texto de la excepción (puede llevar URLs, claves o cuerpos de respuesta)."""
    name = type(exc).__name__.lower()
    if isinstance(exc, TimeoutError) or "timeout" in name or "timedout" in name:
        return "timeout"
    if isinstance(exc, (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError)):
        return "parse"
    return "http_error"


def unit_info(entry, observed):
    """Lo que se publica de un desajuste de unidad: {registro: "GBp/subunit", yahoo: "GBP"|None}. `yahoo` es solo la divisa que informó Yahoo (3-4 letras)
    o None si no la informó o no tiene ese formato; nunca texto libre."""
    seen = observed if isinstance(observed, str) and c.CURRENCY_RE.fullmatch(observed) else None
    return {"registro": "%s/%s" % (entry["currency"], entry["unit"]), "yahoo": seen}


def check_unit(entry, observed):
    """None si la divisa/escala observada en Yahoo concuerda con la del registro; si no, el motivo (el símbolo NO se publica).
    Índices y pares de divisas (unit points/rate) no se comprueban: Yahoo no da ahí una divisa fiable. En `subunit` (GBp...) es OBLIGATORIO que
    Yahoo informe la divisa: no verificar la escala es justo el riesgo x100."""
    if entry["unit"] in ("points", "rate"):
        return None
    if observed is None:
        return "Yahoo no informa la divisa y la unidad es subunit: no se puede verificar la escala" if entry["unit"] == "subunit" else None
    if not c.same_unit(observed, entry["currency"]):
        return "divisa observada %s != declarada %s" % (observed, entry["currency"])
    return None


# ------------------------------------------------------------------------------------------------------------------------------
# Un run
# ------------------------------------------------------------------------------------------------------------------------------
class Run:
    def __init__(self, registry, out, prev, now, force_all=False, lists=None):
        self.registry = registry
        self.lists = lists or {}        # listas de la raíz del registro, ya validadas (F5); se publican en index.json
        self.out, self.prev = out, prev
        self.now = now
        self.today = now.date()
        self.force_all = force_all
        self.generated_at = iso_z(now)
        self.stats = Counter()
        self.problems = {"unit_mismatch": {}, "failed": {}, "rebased": [], "deferred": [], "frozen": [], "suspect": []}
        self.dropped_now = {}          # símbolo -> {fecha: motivo} de las barras descartadas (todo el histórico) calculadas en este run
        self.not_listed = []           # criptos del registro que no aparecen en el lote de CoinGecko de este run
        self.state = {}                # símbolo -> estado nuevo
        self.latest = {}               # símbolo -> latest.json publicado (para índice y macro)
        self.written = {}              # ruta -> bytes
        self.yahoo_calls = 0
        self.stop = False
        self.backfills = 0
        self.unit_seen = {}            # símbolo -> {registro, yahoo} del desajuste de unidad de este run
        self.crypto_rows = []          # filas crudas de /coins/markets de ESTE run ([] si CoinGecko falló): alimentan el historial cripto (IMPL2)
        self.crypto_history = None     # resumen para health.json (IMPL2); None = no se generó nada
        self.extras_spec = None        # qué publica extras.json (listas de v1); None = no se genera
        self.altcoin_v1 = None         # market_mood.altcoin_season de v1 (lo calcula extras, lo publica macro.json)
        self.profiles = Counter()      # IMPL2, bloque 3: recuento de s/<SYM>/p.json de este run (solo para el log)
        self.isolated = {}             # AT-04: símbolo o id de cripto -> {ruta inválida: "restored" | "excluded"}
        self.isolate_off = False       # AT-04: demasiados inválidos a la vez: no se aparta nada y el validador bloquea
        self.allow_regression = False  # el dueño ha lanzado el run con allow_regression: no se retiene ningún salto
        self.splits_seen = {}          # símbolo -> [[fecha, ratio]] que da Yahoo en la descarga de este run
        self.splits = {}               # símbolo -> los que explican su cambio de nivel (se declaran en health.json; el validador repite las cuentas)
        self.held = {}                 # símbolo -> regla de continuidad que incumple sin explicación
        self.prev_held = {}            # los que el run anterior dejó retenidos
        self.prev_state = self._load_prev_state()

    # -- E/S -----------------------------------------------------------------------------------------------------------------
    def prev_path(self, rel):
        return os.path.join(self.prev, *rel.split("/")) if self.prev else None

    def read_prev(self, rel):
        p = self.prev_path(rel)
        if not p or not os.path.isfile(p):
            return None
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            log("  ! %s del sitio anterior ilegible: se ignora" % rel)
            return None

    def emit(self, rel, obj):
        self.written[rel] = c.write_json(os.path.join(self.out, *rel.split("/")), obj)

    def copy_prev(self, rel):
        src = self.prev_path(rel)
        if not src or not os.path.isfile(src):
            return False
        dst = os.path.join(self.out, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        self.written[rel] = os.path.getsize(dst)
        return True

    def _load_prev_state(self):
        h = self.read_prev("health.json")
        if not isinstance(h, dict):                                            # sin health.json (ya no cabía): el mismo documento, por trozos
            h = self.read_prev_split("health")
        st = h.get("symbols") if isinstance(h, dict) else None
        held = (h.get("problems") or {}).get("held") if isinstance(h, dict) else None
        self.prev_held = {s: w for s, w in held.items() if w in sc.HELD_REASONS} if isinstance(held, dict) else {}
        return st if isinstance(st, dict) else {}

    def read_prev_split(self, name):
        """`<nombre>.json` del sitio anterior recompuesto de su raíz y sus trozos (site_download ya verificó cada fichero), o None."""
        root = self.read_prev(c.split_root_path(name))
        n = len(root["shards"]) if isinstance(root, dict) and isinstance(root.get("shards"), list) else 0
        return c.join_split(name, root, [self.read_prev(c.split_shard_path(name, i)) for i in range(n)]) if n <= c.MAX_SPLIT_SHARDS else None

    def emit_split(self, name, doc):
        """Publica `doc` entero (`<nombre>.json`, como siempre) y, aditivo, por trozos. Los trozos no llevan `generated_at`: si sus filas no cambian, son
        idénticos byte a byte y su huella en la raíz también. El entero solo se omite si no cabe en su tope Y c.MONOLITH_REQUIRED es False."""
        if c.MONOLITH_REQUIRED or len(c.dumps(doc)) <= c.MAX_BYTES[name]:
            self.emit(name + ".json", doc)
        else:
            log("  ~ %s.json no cabe en su tope (%d bytes): solo se publica por trozos" % (name, c.MAX_BYTES[name]))
        fmt = name + "_format"
        rows = doc["symbols"] if isinstance(doc["symbols"], list) else list(doc["symbols"].items())
        shards = []
        for i, k in enumerate(range(0, len(rows), c.SPLIT_ROWS)):
            part, rel = rows[k:k + c.SPLIT_ROWS], c.split_shard_path(name, i)
            self.emit(rel, {"schema": c.SCHEMA, fmt: c.SPLIT_FORMAT, "shard": i, "symbols": part if isinstance(doc["symbols"], list) else dict(part)})
            shards.append(dict({"path": rel, "n": len(part)}, **self._digest(rel)))
        root = {"schema": c.SCHEMA, fmt: c.SPLIT_FORMAT}
        root.update({k: v for k, v in doc.items() if k not in ("schema", "symbols")})
        self.emit(c.split_root_path(name), dict(root, total=len(rows), shards=shards))

    def prev_year_files(self, sym):
        d = self.prev_path("s/%s/d" % sym)
        if not d or not os.path.isdir(d):
            return []
        years = []
        for name in os.listdir(d):
            m = re.fullmatch(r"(\d{4})\.json", name)
            if m:
                years.append(int(m.group(1)))
        return sorted(years)

    # -- Yahoo ---------------------------------------------------------------------------------------------------------------
    def yf(self, sym, period):
        self.yahoo_calls += 1
        return fm.yf_history(sym, period=period, interval="1d", auto_adjust=False, keepna=True)

    def yahoo_dead(self):
        """¿Hay que dejar de pedir a Yahoo en este run? (429 sostenido, presupuesto de tiempo)"""
        return self.stop or fm._YF_ABANDONED or fm._budget_exhausted(fm._DEADLINE)

    # -- Estado y cadencia ---------------------------------------------------------------------------------------------------
    def status_of(self, entry):
        if entry["status"] != "active":
            return entry["status"]               # lo que el dueño fija en el registro manda sobre el estado automático
        s = (self.prev_state.get(entry["symbol"]) or {}).get("status")
        return s if s in ("active", "invalid", "delisted") else "active"

    def final_status(self, entry):
        """Estado con el que acaba este run (el índice lo publica): lo fijado en el registro, o el que han dejado los fallos/éxitos de hoy."""
        if entry["status"] == "active" and entry["symbol"] in self.not_listed:
            return "dormant"
        if entry["status"] != "active" or entry["kind"] != "yahoo":
            return entry["status"]
        return (self.state.get(entry["symbol"]) or {}).get("status", "active")

    def is_due(self, entry, status):
        if status == "dormant":
            return False
        st = self.prev_state.get(entry["symbol"]) or {}
        last_ok, last_try = parse_z(st.get("last_ok")), parse_z(st.get("last_try"))
        if status in ("invalid", "delisted"):
            return self.force_all or last_try is None or (self.now - last_try) >= timedelta(hours=c.RETRY_INVALID_HOURS)
        if self.force_all or last_ok is None:
            return True
        if entry["tier"] == "hot":
            return (self.now - last_ok) >= timedelta(hours=c.TIER_MIN_INTERVAL_HOURS["hot"])
        return last_ok < c.last_settle(entry, self.now)

    # -- Un símbolo ----------------------------------------------------------------------------------------------------------
    def update_symbol(self, entry):
        """Descarga, valida y escribe un símbolo. Devuelve ('ok'|'fail'|'deferred', motivo)."""
        sym = entry["symbol"]
        years = self.prev_year_files(sym)
        recent = []
        for y in years:
            if y >= self.today.year - 1:
                recent += bars_from_year_doc(self.read_prev(c.year_path(sym, y)) or {})
        recent.sort(key=lambda b: b["d"])
        if recent:
            last_old = parse_day(recent[-1]["d"])
            gap = (self.today - last_old).days if last_old else 9999
        else:
            gap = 9999
        period = period_for_gap(gap)
        heavy = period in ("5y", "10y")
        if heavy and self.backfills >= BACKFILL_MAX_PER_RUN:
            return "deferred", "cupo de descargas largas del run agotado"
        try:
            df = self.yf(sym, period)
        except (fm.YahooStop, TimeoutError) as e:
            self.stop = True
            return "deferred", "%s" % type(e).__name__
        except Exception as e:                                           # noqa: BLE001 - cualquier fallo de Yahoo = fallo de este símbolo
            return "fail", fail_class_of(e)
        if heavy:
            self.backfills += 1
        observed = df.attrs.get("currency") if df is not None else None
        why = check_unit(entry, observed)
        if why:
            self.unit_seen[sym] = unit_info(entry, observed)
            log("  ! %s: %s" % (sym, why))
            return "fail", "unit"
        new, dropped = split_bars(df, self.today, entry["unit"])
        if entry["tier"] != "hot":
            new = closed_bars(entry, new, self.now)
        if len(new) < 2:
            return "fail", "empty"
        last_day = parse_day(new[-1]["d"])
        if (self.today - last_day).days > FROZEN_DAYS:
            log("  ! %s: última barra %s" % (sym, new[-1]["d"]))
            return "fail", "frozen"
        rewrite_all = heavy or not years
        if recent and not heavy:
            r = rebase_ratio(recent, new)
            if r is not None and abs(r - 1) > REBASE_TOLERANCE:
                # El pasado guardado ya no casa con el que da Yahoo (split, ajuste de dividendos...): se baja la serie entera otra vez, una sola vez.
                if self.backfills >= BACKFILL_MAX_PER_RUN:
                    return "deferred", "rebase pendiente (cupo agotado)"
                try:
                    df2 = self.yf(sym, "10y")
                except (fm.YahooStop, TimeoutError) as e:
                    self.stop = True
                    return "deferred", "%s" % type(e).__name__
                except Exception as e:                                   # noqa: BLE001
                    return "fail", fail_class_of(e)
                self.backfills += 1
                observed2 = df2.attrs.get("currency") if df2 is not None else None
                why = check_unit(entry, observed2)
                new2, dropped2 = split_bars(df2, self.today, entry["unit"]) if not why else ([], {})
                if entry["tier"] != "hot":
                    new2 = closed_bars(entry, new2, self.now)
                if why:
                    self.unit_seen[sym] = unit_info(entry, observed2)
                    log("  ! %s: %s" % (sym, why))
                    return "fail", "unit"
                if len(new2) < 2:
                    return "fail", "empty"
                df, new, dropped, recent, rewrite_all = df2, new2, dropped2, [], True
                self.problems["rebased"].append(sym)
        self.splits_seen[sym] = sp.from_history(df)
        # En índices no se quita nada: Yahoo omite a veces sesiones reales (^STOXX y ^STOXX50E, 2026-12-24) y el día se perdería.
        gone = withdrawn_days(recent, new, df, self.today) if entry["unit"] != "points" else set()
        if gone:
            log("  ~ %s: Yahoo ya no trae %s: se quita" % (sym, ", ".join(sorted(gone))))
            recent = [b for b in recent if b["d"] not in gone]
        merged = merge_bars(recent, new)
        # AU-06: picos aislados (un tick roto que vuelve al nivel anterior) y huecos de más de un año dentro de la serie. Un pico se descarta como una barra
        # con cierre <= 0 (se anota con motivo `spike` y cuenta para el tope de abajo); así no llega nunca a un año cerrado, que luego no se reescribe.
        spikes = c.spike_indices([b["c"] for b in merged], fx=c.is_fx(sym))
        if spikes:
            for i in spikes:
                dropped[merged[i]["d"]] = "spike"
            merged = [b for i, b in enumerate(merged) if i not in set(spikes)]
        if entry["unit"] != "points":
            merged, broken = c.clean_ticks(merged, fx=c.is_fx(sym))
            dropped.update({d: "spike" for d in broken})
        if len(merged) < 2:
            return "fail", "empty"
        gap = max((parse_day(b["d"]) - parse_day(a["d"])).days for a, b in zip(merged, merged[1:]))
        if gap > c.MAX_GAP_DAYS:
            log("  ! %s: hueco de %d días dentro de la serie" % (sym, gap))
            return "fail", "suspect"
        cutoff_year = self.today.year - c.HISTORY_YEARS + 1
        # Barras descartadas (precio <= 0 o no finito): el hueco se fusiona por fecha (no cuenta como cambio para el rebase ni para la continuidad)
        # y se recuerdan las de runs anteriores, que esta descarga incremental ya no vuelve a ver, para aplicar el tope sobre todo el histórico.
        have = {b["d"] for b in merged}
        first = merged[0]["d"] if rewrite_all else "%04d-01-01" % cutoff_year
        prev_st = self.prev_state.get(sym) or {}
        before = prev_st.get("dropped")
        before = [d for d in before if isinstance(d, str) and parse_day(d)] if isinstance(before, list) else []
        before_why = prev_st.get("dropped_why") if isinstance(prev_st.get("dropped_why"), dict) else {}
        dropped_all = sorted({d for d in set(before) | set(dropped) if d >= first and d not in have})
        self.dropped_now[sym] = {d: dropped.get(d) or (before_why.get(d) if before_why.get(d) in DROP_REASONS else "unknown") for d in dropped_all}
        if dropped:
            log("  ~ %s: %d barras descartadas en este run (cierre no finito o <= 0), %d en el histórico" % (sym, len(dropped), len(dropped_all)))
        # En divisas los picos pequeños de Yahoo se repiten y ya están quitados: no cuentan para el tope fijo, solo para la fracción.
        counted = [d for d in dropped_all if not (c.is_fx(sym) and self.dropped_now[sym][d] == "spike")]
        if len(counted) > MAX_DROPPED_BARS or len(dropped_all) > MAX_DROPPED_FRACTION * (len(merged) + len(dropped_all)):
            log("  ! %s: %d barras descartadas de %d" % (sym, len(dropped_all), len(merged) + len(dropped_all)))
            return "fail", "suspect"
        by_year = {}
        for b in merged:
            y = int(b["d"][:4])
            if y >= cutoff_year:
                by_year.setdefault(y, []).append(b)
        new_years = {int(b["d"][:4]) for b in new}
        grace = self.today.month <= 2
        rewrite = set()
        for y in by_year:
            if rewrite_all or y >= self.today.year or (y == self.today.year - 1 and grace) or (y in new_years and y not in years):
                rewrite.add(y)
        # Años cerrados ya publicados con un tick roto: solo se corrigen en un run con allow_regression (si no, la continuidad no publicaría nada).
        scrubbed = self.scrub_closed_years(sym, years, merged) if self.allow_regression and entry["unit"] != "points" and not rewrite_all else {}
        for y, bars in scrubbed.items():
            log("  ~ %s: año %d corregido (ticks rotos)" % (sym, y))
            self.emit(c.year_path(sym, y), year_doc(sym, entry, y, bars))
        for y in sorted(by_year):
            if y in scrubbed:
                continue
            if y in rewrite:
                self.emit(c.year_path(sym, y), year_doc(sym, entry, y, by_year[y]))
            elif not self.copy_prev(c.year_path(sym, y)):
                self.emit(c.year_path(sym, y), year_doc(sym, entry, y, by_year[y]))
        if not rewrite_all:
            for y in years:                                                # años que este run no ha tocado
                if y >= cutoff_year and y not in by_year and y not in scrubbed:
                    self.copy_prev(c.year_path(sym, y))
        latest = self.make_latest(entry, merged)
        self.emit(c.latest_path(sym), latest)
        self.latest[sym] = latest
        if entry["tier"] == "hot":
            self.write_intraday(entry)
        return "ok", ""

    def scrub_closed_years(self, sym, years, merged):
        """{año cerrado: barras sin ticks rotos}, solo de los años publicados que cambian. Se juzga con la serie entera (vecinos de otro año)."""
        old = {y: bars_from_year_doc(self.read_prev(c.year_path(sym, y)) or {}) for y in years
               if self.today.year - c.HISTORY_YEARS + 1 <= y < self.today.year and not (y == self.today.year - 1 and self.today.month <= 2)}
        full = merge_bars([b for bars in old.values() for b in bars], merged)
        spikes = {full[i]["d"] for i in c.spike_indices([b["c"] for b in full], fx=True)} if c.is_fx(sym) else set()
        kept, broken = c.clean_ticks([b for b in full if b["d"] not in spikes], fx=c.is_fx(sym))
        gone, fixed = spikes | set(broken), {b["d"]: b for b in kept}
        out = {}
        for y, bars in old.items():
            new = [dict(b, **{k: fixed[b["d"]][k] for k in "ohl"}) if b["d"] in fixed and fixed[b["d"]]["c"] == b["c"] else b
                   for b in bars if b["d"] not in gone]
            if new != bars:
                out[y] = new
        return out

    def make_latest(self, entry, bars):
        last, prev = bars[-1], bars[-2]
        week_ref = None
        cut = (parse_day(last["d"]) - timedelta(days=7)).isoformat()
        for b in bars:
            if b["d"] <= cut:
                week_ref = b
        vols = [b["v"] for b in bars[-8:] if b["v"] > 0]
        vol_ratio = (last["v"] / (sum(vols) / len(vols))) if last["v"] > 0 and vols else None
        out = {
            "schema": c.SCHEMA, "s": entry["symbol"], "kind": entry["kind"], "name": entry["name"],
            "currency": entry["currency"], "unit": entry["unit"], "price_unit_divisor": c.price_unit_divisor(entry["currency"], entry["unit"]),
            "price": last["c"],
            "change_pct": round((last["c"] / prev["c"] - 1) * 100, 2),
            "change_pct_7d": round((last["c"] / week_ref["c"] - 1) * 100, 2) if week_ref else None,
            "volume_ratio": round(vol_ratio, 2) if vol_ratio else None,
            "sparkline": [b["c"] for b in bars[-c.LATEST_SPARKLINE_BARS:]],
            "as_of": last["d"], "generated_at": self.generated_at,
        }
        age = (self.today - parse_day(last["d"])).days
        if age > STALE_BAR_DAYS:
            out["stale"], out["stale_since"] = True, last["d"]
        return out

    def write_intraday(self, entry):
        sym = entry["symbol"]
        try:
            bars = fm.fetch_intraday_history(sym)
        except Exception:                                                # noqa: BLE001
            bars = []
        self.yahoo_calls += 1
        if not bars:
            return
        tz = fm._INTRADAY_TZ.get(sym)
        bars = [b for b in bars if isinstance(b.get("close"), (int, float)) and b["close"] > 0][-INTRADAY_MAX_BARS:]
        if len(bars) < 2:
            return
        doc = {"schema": c.SCHEMA, "s": sym, "currency": entry["currency"], "unit": entry["unit"],
               "t": [b["time"] for b in bars], "c": [round(b["close"], 6) for b in bars]}
        if tz:
            doc["tz"] = tz
        self.emit(c.intraday_path(sym), doc)

    # -- Símbolo que no se ha actualizado en este run ------------------------------------------------------------------------
    def carry(self, entry, failed):
        """Conserva los datos publicados del símbolo (los años por byte). Si falló hoy, su latest.json se marca `stale`; si lleva más de
        STALE_CARRY_MAX_DAYS así, se retira (los años de histórico se conservan), salvo que esté retenido por un salto (sigue hasta que se resuelva).
        Devuelve True si queda un latest."""
        sym = entry["symbol"]
        cutoff_year = self.today.year - c.HISTORY_YEARS + 1
        for y in self.prev_year_files(sym):
            if y >= cutoff_year:
                self.copy_prev(c.year_path(sym, y))
        old = self.read_prev(c.latest_path(sym))
        if not isinstance(old, dict) or not isinstance(old.get("price"), (int, float)):
            return False
        as_of = parse_day(old.get("as_of"))
        if as_of is None or (failed and sym not in self.held and sym not in self.prev_held and (self.today - as_of).days > STALE_CARRY_MAX_DAYS):
            return False
        if failed:
            old = dict(old)
            old["stale"] = True
            old["stale_since"] = str(old.get("stale_since") or as_of.isoformat())[:10]
            self.emit(c.latest_path(sym), old)
        else:
            if not old.get("stale") and (self.today - as_of).days > STALE_BAR_DAYS:      # aplazado run tras run: el precio viejo se marca como tal
                old = dict(old, stale=True, stale_since=as_of.isoformat())
                self.emit(c.latest_path(sym), old)
            else:
                self.copy_prev(c.latest_path(sym))
            self.carry_intraday(entry)
        self.latest[sym] = old
        return True

    def carry_intraday(self, entry):
        """Conserva el i.json de un hot que no toca en este run porque se refrescó hace menos de su intervalo (45 min): sigue siendo el de la sesión que
        Yahoo daría ahora. Más viejo (aplazado, pausado...) no se arrastra: el cliente lo pintaría como el de hoy. Si el símbolo falla, tampoco."""
        last_ok = parse_z((self.prev_state.get(entry["symbol"]) or {}).get("last_ok"))
        if entry["tier"] != "hot" or last_ok is None or self.now - last_ok >= timedelta(hours=c.TIER_MIN_INTERVAL_HOURS["hot"]):
            return
        rel = c.intraday_path(entry["symbol"])
        doc = self.read_prev(rel)
        if isinstance(doc, dict) and doc.get("currency") == entry["currency"] and doc.get("unit") == entry["unit"]:
            self.copy_prev(rel)

    # -- Todos los símbolos de Yahoo -----------------------------------------------------------------------------------------
    def run_symbols(self):
        entries = [e for e in self.registry if e["kind"] == "yahoo"]
        order = {t: i for i, t in enumerate(c.TIERS)}
        due = []
        for e in entries:
            if self.is_due(e, self.status_of(e)):
                due.append(e)
        pos = {e["symbol"]: i for i, e in enumerate(entries)}
        due.sort(key=lambda e: (order[e["tier"]], pos[e["symbol"]]))
        self.stats["due"] = len(due)
        results = {}
        for e in due:
            sym = e["symbol"]
            if self.yahoo_dead():
                results[sym] = ("deferred", "Yahoo abandonado o presupuesto de tiempo agotado")
                continue
            try:
                results[sym] = self.update_symbol(e)
            except Exception as exc:                                       # noqa: BLE001 - un símbolo con un fallo inesperado no tumba el run
                log("  ! %s: error interno (%s)" % (sym, type(exc).__name__))
                results[sym] = ("fail", "parse")
            kind, why = results[sym]
            if kind != "ok":
                log("  ! %s: %s (%s)" % (sym, kind, why))
        attempted = [s for s, (k, _) in results.items() if k != "deferred"]
        failed = [s for s in attempted if results[s][0] == "fail"]
        outage = len(attempted) >= 10 and len(failed) / len(attempted) > GLOBAL_OUTAGE_RATIO
        if outage:
            log("  ! fallan %d de %d símbolos a la vez: se trata como caída de Yahoo, no se penaliza a ninguno" % (len(failed), len(attempted)))
            self.stats["outage"] = 1
        for e in entries:
            sym = e["symbol"]
            status = self.status_of(e)
            st = dict(self.prev_state.get(sym) or {})
            st.setdefault("fail_streak", e["fail_streak"])
            res = results.get(sym)
            if res is None:
                kept = self.carry(e, failed=False)
            elif res[0] == "ok":
                st.update({"status": "active", "fail_streak": 0, "last_ok": self.generated_at, "last_try": self.generated_at})
                self.stats["updated"] += 1
                kept = True
            elif res[0] == "deferred":
                self.problems["deferred"].append(sym)
                self.stats["deferred"] += 1
                kept = self.carry(e, failed=False)
            else:
                kept = self.carry(e, failed=True)
                self.stats["failed"] += 1
                reason = res[1]                                          # clase interna: FAIL_CLASSES + `frozen` (se publica como `empty`)
                self.problems["failed"][sym] = "empty" if reason == "frozen" else reason
                if reason == "unit":
                    self.problems["unit_mismatch"][sym] = self.unit_seen.get(sym) or {"registro": "%s/%s" % (e["currency"], e["unit"]), "yahoo": None}
                    self.stats["unit_mismatch"] += 1
                if reason == "frozen":
                    self.problems["frozen"].append(sym)
                if reason == "suspect":
                    self.problems["suspect"].append(sym)
                    self.stats["suspect"] += 1
                st["last_try"] = self.generated_at
                if not outage or reason in ("unit", "frozen", "suspect"):
                    st["fail_streak"] = int(st.get("fail_streak", 0)) + 1
                    if reason == "frozen":
                        st["status"] = "delisted"
                    elif st["fail_streak"] >= c.FAIL_STREAK_INVALID:
                        st["status"] = "invalid"
            if sym in self.dropped_now and res is not None and (res[0] == "ok" or res[1] == "suspect"):
                if self.dropped_now[sym]:
                    keep = sorted(self.dropped_now[sym])[-DROPPED_KEEP:]
                    st["dropped"] = keep
                    st["dropped_why"] = {d: self.dropped_now[sym][d] for d in keep}
                else:
                    st.pop("dropped", None)
                    st.pop("dropped_why", None)
            if kept and res is not None and res[0] != "ok":
                self.stats["carried_stale"] += 1
            if res is None and status == "dormant":
                self.stats["dormant"] += 1
            st["tier"] = e["tier"]
            st["status"] = st.get("status") if st.get("status") in ("active", "invalid", "delisted") else "active"
            self.state[sym] = {k: v for k, v in st.items() if k in ("status", "fail_streak", "last_ok", "last_try", "tier", "dropped", "dropped_why", "alerted") and v is not None}
        self.stats["backfilled"] = self.backfills

    # -- Símbolos con datos inválidos (AT-04) --------------------------------------------------------------------------------
    def drop(self, rel):
        os.remove(os.path.join(self.out, *rel.split("/")))
        del self.written[rel]

    def find_invalid(self, kinds):
        """{símbolo o id de cripto: {ruta: [errores]}} de lo escrito que el validador rechazaría. Vacío si con ello se pasa del tope de símbolos
        apartados: entonces es una rotura general, no se toca nada y el job `publish` no publica (como siempre)."""
        if self.isolate_off:
            return {}
        bad = {}
        for rel, errs in sc.invalid_symbol_files(self.out, [r for r in self.written if c.classify_path(r)[0] in kinds], self.registry, self.today).items():
            bad.setdefault(c.classify_path(rel)[1] or rel[len("crypto/h/"):-len(".json")], {})[rel] = errs
        limit = c.isolate_limit(self.registry)
        if len(set(self.isolated) | set(self.held) | set(bad)) > limit:
            self.isolate_off = True
            log("  ! %d símbolos con datos inválidos (máx. %d): fallo generalizado, no se aparta ninguno y el validador bloqueará la publicación" % (
                len(set(self.isolated) | set(self.held) | set(bad)), limit))
            return {}
        for key, rels in sorted(bad.items()):
            for rel, errs in sorted(rels.items()):
                log("  ! %s: dato inválido, se aparta: %s" % (key, " | ".join(errs)[:300]))
        return bad

    def restore(self, entry):
        """El símbolo entero vuelve a lo publicado antes, marcado `stale`; si eso no valida (o no hay), se queda fuera.
        Devuelve (tenía latest en este run, conserva uno, le queda algún fichero)."""
        sym = entry["symbol"]
        mine = lambda: [r for r in self.written if c.classify_path(r)[1] == sym]                         # noqa: E731
        for rel in mine():
            self.drop(rel)
        had = self.latest.pop(sym, None) is not None
        kept = self.carry(entry, failed=True)
        if sc.invalid_symbol_files(self.out, mine(), self.registry, self.today):
            for rel in mine():
                self.drop(rel)
            self.latest.pop(sym, None)
            kept = False
        return had, kept, bool(mine())

    def isolate_prices(self):
        """Precio inválido (latest.json o diario): el símbolo entero vuelve a lo publicado antes, marcado `stale`, como si hoy hubiera fallado; si eso
        tampoco valida (o no hay), se queda fuera. Nunca se corrige un dato. Va antes de macro, que usa estos precios."""
        entries = {e["symbol"]: e for e in self.registry}
        for sym, rels in self.find_invalid(("latest", "daily", "intraday")).items():
            if all(c.classify_path(r)[0] == "intraday" for r in rels):           # el intradía malo se omite solo (como cuando Yahoo no lo da)
                for rel in rels:
                    self.drop(rel)
                self.isolated[sym] = {rel: "excluded" for rel in rels}
                continue
            had, kept, has_files = self.restore(entries[sym])
            self.isolated[sym] = {rel: "restored" if kept and rel in self.written else "excluded" for rel in rels}
            self.mark_isolated(entries[sym], had, kept, has_files)

    def mark_isolated(self, entry, had, kept, has_files):
        """Estado y contadores del símbolo apartado: un fallo más (`parse`), con el `last_ok` de antes, para que el próximo run lo vuelva a pedir."""
        sym = entry["symbol"]
        now = self.state.get(sym) or {}
        if had and (sym in self.problems["failed"] or sym in self.problems["deferred"]):
            self.stats["carried_stale"] -= 1                                     # ya se contó al conservarlo; se vuelve a contar abajo si sigue
        self.stats["carried_stale"] += 1 if kept else 0
        if sym not in self.problems["failed"]:                                   # si ya había fallado hoy, ese fallo ya está contado
            if now.get("last_ok") == self.generated_at:
                self.stats["updated"] -= 1
            self.stats["failed"] += 1
            self.problems["failed"][sym] = "parse"
            old = self.prev_state.get(sym) or {}
            now = {k: old[k] for k in ("status", "last_ok", "dropped", "dropped_why", "alerted") if old.get(k) is not None}
            now.update({"fail_streak": int(old.get("fail_streak", entry["fail_streak"])) + 1, "last_try": self.generated_at, "tier": entry["tier"]})
            if now.get("status") not in ("active", "invalid", "delisted"):
                now["status"] = "active"
            if now["fail_streak"] >= c.FAIL_STREAK_INVALID and now["status"] == "active":
                now["status"] = "invalid"
        if not has_files:
            now.pop("last_ok", None)                                             # sin nada publicado, le toca en el próximo run (alta de nuevo)
        self.state[sym] = now

    # -- Saltos de nivel: split confirmado o símbolo retenido -----------------------------------------------------------------
    def hold_jumps(self):
        """Cada símbolo actualizado pasa las MISMAS reglas de continuidad que en el job `publish`. Si las incumple, vuelve a lo publicado y se queda ahí
        (sin contar como fallo: le vuelve a tocar en cada run) hasta que un split lo explique o el dueño lance con allow_regression. Por encima del tope de
        símbolos no se retiene ninguno y el validador bloquea (counts.held). Va antes de macro, que usa estos precios."""
        entries = {e["symbol"]: e for e in self.registry}
        fresh = {s for s in self.splits_seen if (self.state.get(s) or {}).get("last_ok") == self.generated_at} if self.prev else set()
        # Un retenido que hoy falló, se aplazó o se apartó ya lleva lo publicado, pero sigue contando y avisando como retenido.
        self.held = {s: w for s, w in self.prev_held.items() if s in self.latest and s not in fresh}
        for sym in sorted(fresh):
            closed = [r for r in (c.year_path(sym, y) for y in self.prev_year_files(sym) if sc.closed_year(y, self.today))]
            bad, used = sc.symbol_continuity(
                self.out, self.prev, sym, self.latest[sym], self.splits_seen[sym], self.today, gone=any(r not in self.written for r in closed),
                rewritten=any(r in self.written and not self.same_as_prev(r) for r in closed), was_held=sym in self.prev_held)
            if used:
                self.splits[sym] = used
                log("  ~ %s: split confirmado %s%s" % (sym, used, " (pero incumple otra regla)" if bad else ""))
            if bad and not self.allow_regression:
                self.held[sym] = next(k for k in sc.HELD_REASONS if k in bad)
                log("  ! %s: salto o reescalado sin explicación %s; splits de Yahoo: %s" % (sym, bad, self.splits_seen[sym][-3:]))
        n, limit = len(set(self.isolated) | set(self.held)), c.isolate_limit(self.registry)
        if self.held and n > limit:
            log("  ! %d símbolos con un salto sin explicación o apartados (máx. %d): no se retiene ninguno y el validador bloqueará la publicación" % (n, limit))
            return
        for sym in sorted(fresh & set(self.held)):
            _had, kept, has_files = self.restore(entries[sym])
            self.splits.pop(sym, None)
            self.stats["updated"] -= 1
            self.stats["carried_stale"] += 1 if kept else 0
            old = self.prev_state.get(sym) or {}
            now = {k: old[k] for k in ("last_ok", "dropped", "dropped_why", "alerted") if old.get(k) is not None and (has_files or k != "last_ok")}
            self.state[sym] = dict(now, status="active", fail_streak=0, last_try=self.generated_at, tier=entries[sym]["tier"])

    def same_as_prev(self, rel):
        with open(os.path.join(self.out, *rel.split("/")), "rb") as a, open(self.prev_path(rel), "rb") as b:
            return a.read() == b.read()

    def isolate_files(self, kinds):
        """Fichero suelto inválido (p.json, crypto/h/<id>.json): se repone el publicado antes si valida; si no, se omite. El precio no se toca."""
        for key, rels in self.find_invalid(kinds).items():
            for rel in rels:
                self.drop(rel)
                ok = self.copy_prev(rel)
                if ok and sc.invalid_symbol_files(self.out, [rel], self.registry, self.today):
                    self.drop(rel)
                    ok = False
                self.isolated.setdefault(key, {})[rel] = "restored" if ok else "excluded"

    # -- Criptomonedas -------------------------------------------------------------------------------------------------------
    def build_crypto(self):
        rel = "crypto/latest.json"
        try:
            rows = []
            pages = -(-CRYPTO_TOP_N // CRYPTO_BATCH)
            for page in range(1, pages + 1):
                rows += fm._cg_markets({"vs_currency": "usd", "order": "market_cap_desc", "per_page": CRYPTO_BATCH, "page": page,
                                        "sparkline": "false", "price_change_percentage": "24h,7d"})
                if page < pages:
                    fm._nap(2.5)
            tiny = []
            coins = normalize_coins(rows[:CRYPTO_TOP_N], self.today, dropped=tiny)
            if tiny:
                log("  ! cripto: %d monedas descartadas por precio < %g USD (redondeado a 8 decimales sería 0): %s" % (len(tiny), CRYPTO_MIN_PRICE, tiny[:10]))
            if len(coins) < 20:
                raise ValueError("CoinGecko devolvió muy pocas monedas útiles (%d)" % len(coins))
            self.emit(rel, {"schema": c.SCHEMA, "generated_at": self.generated_at, "currency": "USD", "unit": "currency",
                            "count": len(coins), "coins": coins})
            have = {co["symbol"] for co in coins}
            miss = [e["symbol"] for e in self.registry if e["kind"] == "crypto" and e["symbol"].upper() not in have]
            self.not_listed = [s for s in miss if next(e for e in self.registry if e["symbol"] == s)["status"] == "active"]
            for e in self.registry:
                if e["symbol"] in self.not_listed:
                    # No bloquea nada: el registro no se toca; solo queda anotada en health.json (status dormant, motivo not_listed) y en el log.
                    self.state[e["symbol"]] = {"status": "dormant", "reason": "not_listed", "fail_streak": 0, "tier": e["tier"]}
            if miss:
                log("  ! cripto del registro que no aparece en el lote de CoinGecko (dormant, not_listed): %s" % miss[:10])
            self.stats["crypto"] = len(coins)
            self.crypto_coins = coins
            self.crypto_rows = [r for r in rows[:CRYPTO_TOP_N] if isinstance(r, dict)]
            return
        except Exception as e:                                               # noqa: BLE001
            log("  ! cripto: %s" % type(e).__name__)
        old = self.read_prev(rel)
        ga = parse_z(old.get("generated_at")) if isinstance(old, dict) else None
        self.crypto_coins = []
        if ga and (self.now - ga).days <= CRYPTO_MAX_CARRY_DAYS and isinstance(old.get("coins"), list):
            old = dict(old)
            old["stale"], old["stale_since"] = True, old.get("stale_since") or ga.date().isoformat()
            self.emit(rel, old)
            self.crypto_coins = old["coins"]
            self.stats["crypto_stale"] = 1

    # -- Historial cripto propio y altcoin season en sombra (IMPL2) ----------------------------------------------------------
    def prev_coin_ids(self):
        d = self.prev_path(c.CRYPTO_HIST_GROUP)
        if not d or not os.path.isdir(d):
            return []
        out = []
        for name in sorted(os.listdir(d)):
            cid = name[:-5] if name.endswith(".json") else None
            if cid and c.safe_coin_id(cid):
                out.append(cid)
        return out

    def build_crypto_history(self):
        """Alimenta crypto/h/<id>.json con el lote de /coins/markets de ESTE run (cero peticiones nuevas), rellena hacia atrás unas pocas monedas por run
        con /market_chart y calcula una vez al día crypto/altcoin_season.json. Si CoinGecko falló en este run, todo lo anterior se conserva tal cual."""
        prev_ids = self.prev_coin_ids()
        states, bad = {}, []
        for cid in prev_ids:
            st = ch.load_doc(self.read_prev(c.crypto_hist_path(cid)), cid)
            if st is None:
                bad.append(cid)
            else:
                states[cid] = st
        if bad:
            log("  ! historial cripto: %d ficheros del sitio anterior ilegibles o inválidos (se descartan): %s" % (len(bad), bad[:5]))
        rows = self.crypto_rows
        alt_status = None
        if not rows:                                                           # CoinGecko falló: nada nuevo, se copia lo anterior byte a byte
            for cid in states:
                self.copy_prev(c.crypto_hist_path(cid))
            if self.copy_prev(c.ALTCOIN_PATH):
                old = self.read_prev(c.ALTCOIN_PATH)
                alt_status = old.get("status") if isinstance(old, dict) else None
            docs = [ch.make_doc(cid, st, self.today) for cid, st in states.items()]
            self.crypto_history = dict(ch.coverage([d for d in docs if d]), index_status=alt_status if alt_status in ch.INDEX_STATUSES else "none")
            log("  ~ historial cripto: CoinGecko no respondió; se conservan %d monedas sin puntos nuevos" % len(states))
            return
        syms = {co["id"]: co["symbol"] for co in self.crypto_coins}             # ya validados por normalize_coins
        chosen = [cid for cid in ch.select(rows) if cid in syms]                 # (una fila que normalize_coins descarta no entra: no se pediría en vano)
        prices = ch.fresh_prices(self.crypto_coins, self.today)
        today = self.today.isoformat()
        added = 0
        for cid in chosen:
            st = states.setdefault(cid, {"symbol": "", "points": {}, "backfill": None, "out_since": None})
            st["out_since"] = None
            st["symbol"] = syms[cid]
            if cid in prices:
                st["points"][today] = (prices[cid][1], "r")                     # el último run del día sustituye al anterior
                added += 1
        retired = []
        for cid, st in states.items():
            if cid in chosen:
                continue
            st["out_since"] = st.get("out_since") or today
            if (self.today - ch.parse_day(st["out_since"])).days >= ch.CRYPTO_HISTORY_RETIRE_DAYS:
                retired.append(cid)
        extra = len(states) - len(retired) - ch.CRYPTO_HISTORY_MAX_FILES
        if extra > 0:
            leaving = sorted((st["out_since"], cid) for cid, st in states.items() if st.get("out_since") and cid not in retired)
            retired += [cid for _, cid in leaving[:extra]]
        for cid in retired:
            del states[cid]
        bf = ch.backfill(states, chosen, self.today)
        docs = []
        for cid in sorted(states):
            doc = ch.make_doc(cid, states[cid], self.today)
            if doc and doc["symbol"]:
                self.emit(c.crypto_hist_path(cid), doc)
                docs.append(doc)
        alt = self.build_altcoin(rows, states)
        alt_status = alt.get("status") if isinstance(alt, dict) else None
        self.crypto_history = dict(ch.coverage(docs), index_status=alt_status if alt_status in ch.INDEX_STATUSES else "none")
        log("  historial cripto: %d monedas (%d con punto de hoy), %d retiradas; relleno: %d de %d llamadas%s; cobertura mín./mediana %s/%s días" % (
            len(docs), added, len(retired), bf["done"], bf["calls"], (", parado (%s)" % bf["stopped"]) if bf["stopped"] else "",
            self.crypto_history["days_min"], self.crypto_history["days_median"]))

    def build_altcoin(self, rows, states):
        """crypto/altcoin_season.json: una vez al día UTC, sobre el último día CERRADO (ayer). Si el del sitio anterior ya es de ayer, se copia tal cual."""
        as_of = self.today - timedelta(days=1)
        old = self.read_prev(c.ALTCOIN_PATH)
        if isinstance(old, dict) and old.get("as_of") == as_of.isoformat() and old.get("status") in ch.INDEX_STATUSES and self.copy_prev(c.ALTCOIN_PATH):
            doc = old
        else:
            doc = ch.altcoin_index(rows, states, fm._alt_excluded_ids(), as_of)        # 4 llamadas a CoinGecko (categorías), una vez al día
            self.emit(c.ALTCOIN_PATH, doc)
        v1 = ch.v1_altcoin(os.environ["FEED_V1_PATH"]) if os.environ.get("FEED_V1_PATH") else None
        log("  altcoin season (sombra, 90 d a %s): propio %s (n=%s, superan a BTC %s, %s) | v1: %s" % (
            doc["as_of"], doc.get("index", "—"), doc.get("n"), doc.get("beat_btc", "—"), doc.get("status"),
            "%s (n=%s, superan %s%s)" % (v1.get("value"), v1.get("total"), v1.get("outperforming"), ", stale" if v1.get("stale") else "") if v1
            else "no disponible en este run (FEED_V1_PATH sin fijar o ilegible)"))
        return doc

    # -- Estadísticas de acciones: s/<SYM>/p.json (IMPL2, bloque 3) -----------------------------------------------------------
    def profile_candidates(self):
        """Lo que puede ser una acción: Yahoo, activo, importe en divisa (no índices, tipos de cambio ni futuros). Si es una acción lo dice Yahoo
        (quoteType); lo que no lo es se queda con un p.json de solo el tipo."""
        return [e for e in self.registry if e["kind"] == "yahoo" and e["status"] == "active" and e["unit"] in ("currency", "subunit")
                and not e["symbol"].startswith("^") and not e["symbol"].endswith(("=F", "=X"))]

    def fetch_profile(self, sym):
        """UNA llamada a fm.fetch_stock_profile (la de v1, sin tocar) y el `info` del que salió: se recoge envolviendo fm.parse_stock_profile
        durante la llamada (fetch_stock_profile la llama con el `info` de Yahoo; la envoltura solo lo guarda). -> (perfil, info o None)."""
        seen = {}
        orig = fm.parse_stock_profile

        def spy(info):
            seen["info"] = info
            return orig(info)
        fm.parse_stock_profile = spy
        try:
            prof = fm.fetch_stock_profile(sym)
        finally:
            fm.parse_stock_profile = orig
        return prof, seen.get("info")

    def build_profiles(self):
        """Cadencia semanal escalonada (pf.plan): nuevas primero, después las más antiguas, cupo diario ceil(N/7), tope duro PROFILE_MAX_PER_RUN.
        Lo que no toca, falla o vendría peor se conserva tal cual (copia del sitio anterior); un p.json nunca se sustituye por uno vacío o más pobre."""
        cands = self.profile_candidates()
        prev = {e["symbol"]: self.read_prev(c.profile_path(e["symbol"])) for e in cands}
        prev = {s: d for s, d in prev.items() if isinstance(d, dict) and d.get("s") == s and pf.parse_as_of(d)}
        todo = pf.plan([e["symbol"] for e in cands], prev, self.today)
        cur = {e["symbol"]: e["currency"] for e in cands}
        done, streak = set(), 0
        for sym in todo:
            if self.yahoo_dead():
                self.profiles["deferred"] += len(todo) - len(done) - self.profiles["failed"] - self.profiles["kept"]
                log("  ~ estadísticas: presupuesto de Yahoo agotado o Yahoo abandonado: se aplazan las que quedan (se conserva lo anterior)")
                break
            if streak >= pf.PROFILE_MAX_FAIL_STREAK:
                self.profiles["deferred"] += len(todo) - len(done) - self.profiles["failed"] - self.profiles["kept"]
                log("  ~ estadísticas: %d fallos seguidos: se aplazan las que quedan" % streak)
                break
            try:
                prof, info = self.fetch_profile(sym)
            except Exception as e:                                               # noqa: BLE001
                log("  ! estadísticas de %s: %s" % (sym, type(e).__name__))
                prof, info = {}, None
            doc = pf.build_doc(sym, prof, info, self.today, cur[sym]) if info is not None else None
            if doc is None:
                streak += 1
                self.profiles["failed"] += 1
                continue
            streak = 0
            old = prev.get(sym)
            if (old and old.get("quote_type", "EQUITY") == doc.get("quote_type", "EQUITY") and pf.n_fields(old) >= pf.PROFILE_MIN_KEEP_FIELDS
                    and pf.n_fields(doc) < 0.5 * pf.n_fields(old)):
                log("  ! estadísticas de %s: Yahoo devolvió %d campos (antes %d): se conserva el anterior" % (sym, pf.n_fields(doc), pf.n_fields(old)))
                self.profiles["kept"] += 1
                continue
            self.emit(c.profile_path(sym), doc)
            done.add(sym)
            self.profiles["equity" if doc.get("quote_type", "EQUITY") == "EQUITY" else "other"] += 1
        for sym in prev:
            if sym not in done:
                self.copy_prev(c.profile_path(sym))
        log("  estadísticas (p.json): %d candidatas, %d tocaban; %d acciones y %d no acciones escritas, %d conservadas por venir peores, %d fallidas, "
            "%d aplazadas; %d de antes sin cambios" % (len(cands), len(todo), self.profiles["equity"], self.profiles["other"], self.profiles["kept"],
                                                       self.profiles["failed"], self.profiles["deferred"], len(set(prev) - done)))

    # -- Macro ---------------------------------------------------------------------------------------------------------------
    def fx_usd(self):
        out = {"USD": 1.0}
        for e in self.registry:
            m = _FX_PAIR_RE.fullmatch(e["symbol"])
            lat = self.latest.get(e["symbol"])
            if not (m and e["unit"] == "rate" and lat and not lat.get("stale")):
                continue
            base, quote_ = m.groups()
            rate = lat["price"]
            if quote_ == "USD" and 1e-4 < rate < 1e4:
                out[base] = round(rate, 8)
            elif base == "USD" and 1e-4 < rate < 1e4:
                out[quote_] = round(1.0 / rate, 8)
        return out

    def build_macro(self):
        prev = self.read_prev("macro.json") or {}
        prev = prev if isinstance(prev, dict) else {}
        rates = fm.build_rates()
        cpi, cpi_meta = fm.fetch_cpi_history()
        if fm.FRED_API_KEY:
            rates, cpi, cpi_meta = fm.reuse_previous_fred(rates, cpi, cpi_meta, prev)
        mood = clean_mood(fm.build_market_mood(prev_feed=prev, include_altcoin=False))
        if self.altcoin_v1:
            mood["altcoin_season"] = self.altcoin_v1
        doc = {"schema": c.SCHEMA, "generated_at": self.generated_at, "fx_usd": self.fx_usd(), "rates": rates, "cpi": cpi,
               "cpi_meta": cpi_meta, "market_mood": mood, "calendar": build_calendar(self.today)}
        self.emit("macro.json", doc)

    # -- Noticias ------------------------------------------------------------------------------------------------------------
    def build_news(self):
        fm._NEWS_DEADLINE = min(fm._DEADLINE, time.monotonic() + fm.NEWS_BUDGET_SECONDS)
        general = []
        for url in fm.GENERAL_NEWS_FEEDS:
            general.extend(fm.parse_feed(url, limit=8))
        watch = []
        picks = [e for e in self.registry if e["kind"] == "yahoo" and e["tier"] == "hot" and e["unit"] in ("currency", "subunit")]
        for e in picks[:NEWS_WATCHLIST_MAX]:
            for it in fm.parse_feed(YAHOO_RSS.format(c.quote_symbol(e["symbol"])), limit=NEWS_PER_SYMBOL):
                it["symbol"], it["asset_name"] = e["symbol"], e["name"]
                watch.append(it)
        # Cripto: se filtran los feeds generales por el nombre/ticker de las mayores monedas del registro (neutral, no una lista personal).
        for url in fm.CRYPTO_NEWS_FEEDS:
            for it in fm.parse_feed(url, limit=15):
                title = it["title"].lower()
                hit = next((e for e in self.registry if e["kind"] == "crypto"
                            and any(re.search(r"\b" + re.escape(k) + r"\b", title) for k in (e["name"].lower(), e["symbol"].lower()))), None)
                if hit:
                    it["symbol"], it["asset_name"] = hit["symbol"], hit["name"]
                    watch.append(it)
        self.emit("news.json", {"schema": c.SCHEMA, "generated_at": self.generated_at, "general": dedupe(clean_items(general))[:20],
                                "watchlist": dedupe(clean_items(watch))[:40]})

    # -- Índice, salud, manifiesto -------------------------------------------------------------------------------------------
    def build_index(self):
        rows = []
        crypto = {co["symbol"] for co in getattr(self, "crypto_coins", [])}
        for e in self.registry:
            lat = self.latest.get(e["symbol"]) if e["kind"] == "yahoo" else None
            as_of = lat["as_of"] if lat else (self.today.isoformat() if e["kind"] == "crypto" and e["symbol"].upper() in crypto else None)
            rows.append({"s": e["symbol"], "kind": e["kind"], "name": e["name"], "currency": e["currency"], "unit": e["unit"],
                         "tier": e["tier"], "as_of": as_of, "status": self.final_status(e)})
        doc = {"schema": c.SCHEMA, "generated_at": self.generated_at, "symbols": rows}
        lists = c.index_lists(self.lists)              # solo listas completas, con fuente https y fecha (las valida el registro); sin listas, sin clave
        if lists:
            doc["lists"] = lists
        self.emit_split("index", doc)

    def newly_broken(self):
        """{símbolo: estado} de los que PASAN en este run a invalid/delisted: se avisa en la transición y nunca mientras sigan así. `alerted` (fecha de la
        última transición) calla a los que van y vienen."""
        out = {}
        for sym, st in self.state.items():
            if st.get("status") not in ("invalid", "delisted") or (self.prev_state.get(sym) or {}).get("status") in ("invalid", "delisted"):
                continue
            last = parse_day(st.get("alerted"))
            if last is None or (self.today - last).days > REALERT_QUIET_DAYS:
                out[sym] = st["status"]
            st["alerted"] = self.today.isoformat()
        return out

    def build_health(self, duration, http):
        broken = self.newly_broken()
        cap = lambda l: sorted(set(l))[:40]                                  # noqa: E731
        capd = lambda d: dict(sorted(d.items())[:40])                        # noqa: E731
        published = sum(1 for e in self.registry if e["kind"] == "yahoo" and e["symbol"] in self.latest)
        counts = {k: int(self.stats.get(k, 0)) for k in ("due", "updated", "failed", "carried_stale", "deferred", "backfilled",
                                                         "unit_mismatch", "crypto", "outage", "suspect")}
        dropped = {s: st["dropped"] for s, st in sorted(self.state.items()) if st.get("dropped")}
        why = {s: st.get("dropped_why") or {} for s, st in self.state.items()}
        counts.update({"registry": len(self.registry), "published": published, "rebased": len(self.problems["rebased"]),
                       "dropped_bars": sum(len(v) for v in dropped.values())})
        doc = {
            "schema": c.SCHEMA, "generated_at": self.generated_at,
            "run": {"duration_s": round(duration, 1), "yahoo_calls": self.yahoo_calls, "yahoo_requests": int(fm._YF_REQS),
                    "http_requests": dict(sorted(http.items())), "yahoo_rate_limited": int(fm._YF_429_TOTAL),
                    "yahoo_abandoned": bool(fm._YF_ABANDONED), "budget_exhausted": bool(fm._BUDGET_HIT)},
            "counts": counts,
            "problems": {**{k: (capd(v) if isinstance(v, dict) else cap(v)) for k, v in self.problems.items()},
                         "dropped_bars": {s: {"n": len(v), "dates": v[:10], "reasons": {d: why[s].get(d, "unknown") for d in v[:10]}}
                                          for s, v in list(dropped.items())[:40]}},
            "symbols": self.state,
        }
        if self.isolated:                                                      # AT-04: aditivo; sin símbolos apartados, health.json es el de siempre
            counts["isolated"] = len(self.isolated)
            doc["problems"]["invalid_files"] = capd({rel: act for rels in self.isolated.values() for rel, act in rels.items()})
        if self.held:                                                          # aditivos: solo aparecen si hay algún caso
            n = len(set(self.held) - set(self.isolated))                       # (uno que además esté apartado ya cuenta en `isolated`)
            counts.update({"held": n} if n else {})
            doc["problems"]["held"] = capd(self.held)
        if broken:                                                             # aditivo: solo en el run de la transición
            doc["problems"]["newly_broken"] = capd(broken)
        if self.splits:
            doc["problems"]["splits"] = dict(sorted(self.splits.items()))
        yh = yahoo_http_doc(getattr(self, "yahoo_http", None))
        if yh is not None:                                                     # IMPL1 (P1 = A): aditivo, al final de `run`
            doc["run"]["yahoo_http"] = yh
        if self.crypto_history is not None:                                    # IMPL2: aditivo, clave nueva al final
            doc["crypto_history"] = self.crypto_history
        if len(c.dumps(doc)) > c.MAX_BYTES["health"]:
            # Muchas barras sin cierre a la vez: pasarse del tope dejaría TODO el feed sin publicar. Se sacrifica el motivo por símbolo (las fechas se
            # quedan y `problems.dropped_bars` conserva los motivos de este run).
            doc["symbols"] = {s: {k: v for k, v in st.items() if k != "dropped_why"} for s, st in self.state.items()}
            log("  ! health.json no cabe en su tope: se publica sin dropped_why por símbolo")
        self.emit_split("health", doc)

    def _digest(self, rel):
        with open(os.path.join(self.out, *rel.split("/")), "rb") as f:
            data = f.read()
        return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    def build_manifest(self):
        """Manifiesto de formato 1 (`manifest.json`, el de siempre) y de formato 2 (`manifest-root.json` + `s/<SYM>/manifest.json`, aditivo). Los dos
        describen los mismos ficheros de DATOS; ningún manifiesto se lista a sí mismo ni a los otros."""
        files = {}
        total = 0
        for rel in sorted(self.written):
            if c.classify_path(rel)[0] in c.MANIFEST_KINDS:
                continue
            files[rel] = self._digest(rel)
            total += files[rel]["bytes"]
        self.emit("manifest.json", {"schema": c.SCHEMA, "generated_at": self.generated_at, "total_bytes": total, "files": files})
        self.build_sharded_manifest(files, total)
        return total

    def build_sharded_manifest(self, files, total):
        """Formato 2. Un trozo por símbolo con ficheros, SIN generated_at (mismos ficheros => mismos bytes => misma huella en la raíz: el cliente solo pide
        los trozos que cambiaron). La raíz lleva los ficheros globales y la huella (bytes + sha256) de cada trozo."""
        glob, by_sym, hist = {}, {}, {}
        for rel, v in files.items():                                       # `files` ya va ordenado por ruta: salida determinista
            kind, sym, _y = c.classify_path(rel)
            if kind == "crypto_hist":
                hist[rel] = v                                                  # IMPL2: grupo propio, no va a `files` de la raíz
                continue
            (by_sym.setdefault(sym, {}) if sym else glob)[rel] = v
        symbols = {}
        for sym in sorted(by_sym):
            rel = c.shard_path(sym)
            self.emit(rel, {"schema": c.SCHEMA, "manifest_format": c.MANIFEST_FORMAT, "s": sym, "files": by_sym[sym]})
            symbols[sym] = self._digest(rel)
        root = {"schema": c.SCHEMA, "manifest_format": c.MANIFEST_FORMAT, "generated_at": self.generated_at, "total_bytes": total,
                "files": glob, "symbols": symbols}
        if hist:                                                               # IMPL2: `groups` aditivo; sin historial cripto, la raíz es la de antes
            self.emit(c.CRYPTO_HIST_SHARD, {"schema": c.SCHEMA, "manifest_format": c.MANIFEST_FORMAT, "group": c.CRYPTO_HIST_GROUP, "files": hist})
            root["groups"] = {c.CRYPTO_HIST_GROUP: self._digest(c.CRYPTO_HIST_SHARD)}
        self.emit(c.MANIFEST_ROOT, root)


_LINK_OK_RE = re.compile(r"^https?://[^\s<>\"'\x00-\x1f\x7f]{1,990}$", re.I)


def clean_items(items):
    """Titulares de RSS (no fiables): se descartan los que llevan un enlace con espacios, comillas, '<', '>' o control. Un solo enlace raro NO debe
    bloquear la publicación entera (el validador exige textos sin marcado)."""
    out = []
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("link"), str) and _LINK_OK_RE.fullmatch(it["link"]) and it.get("title"):
            out.append(it)
    return out


def clean_mood(mood):
    """Textos de market_mood (CNN, alternative.me: externos) reducidos a texto plano; una cadena que queda vacía se omite."""
    def walk(v):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                y = walk(x)
                if y is not None or not isinstance(x, str):
                    out[k] = y
            return out
        if isinstance(v, str):
            return fm._plain_text(v, 60) or None
        return v
    return walk(mood)


def dedupe(items):
    seen, out = set(), []
    for it in items:
        k = it["title"].lower()
        if k and k not in seen:
            seen.add(k)
            out.append(it)
    return out


def _pct(v):
    f = _num(v, None)
    return round(f, 2) if f is not None and abs(f) <= 1000 else None


# Revisión nov-2026 (F-01): el precio se publica redondeado a 8 decimales; por debajo de 5e-9 USD quedaría en 0.0, que el validador rechaza (price > 0) y
# bloquearía TODO el sitio. Esas monedas se descartan (como las de precio <= 0) y se avisa en el log; no se publica 0.
CRYPTO_MIN_PRICE = 5e-9


def normalize_coins(rows, today, dropped=None):
    """Filas de CoinGecko /coins/markets (no fiables) -> monedas con campos validados. Descarta las que no pasan (id/símbolo/precio raros).
    `dropped` (lista opcional): ahí se añaden los ids de las descartadas por un precio que redondeado a 8 decimales sería 0."""
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        cid, sym = r.get("id"), r.get("symbol")
        price = _num(r.get("current_price"), None)
        if not (isinstance(cid, str) and _COIN_ID_RE.fullmatch(cid) and isinstance(sym, str) and _COIN_SYM_RE.fullmatch(sym)
                and price is not None and price > 0):
            continue
        name = fm._plain_text(r.get("name"), 60)
        if not name:
            continue
        if round(price, 8) <= 0:                                             # < CRYPTO_MIN_PRICE: publicarla sería un 0.0 (ver arriba)
            if dropped is not None:
                dropped.append(cid)
            continue
        rank = r.get("market_cap_rank")
        cap, vol = _num(r.get("market_cap"), None), _num(r.get("total_volume"), None)
        as_of = (parse_day(str(r.get("last_updated") or "")[:10]) or today).isoformat()
        out.append({"id": cid, "symbol": sym.upper(), "name": name, "rank": rank if type(rank) is int and 0 < rank < 100000 else None,
                    "price": round(price, 8), "change_24h_pct": _pct(r.get("price_change_percentage_24h_in_currency", r.get("price_change_percentage_24h"))),
                    "change_7d_pct": _pct(r.get("price_change_percentage_7d_in_currency")),
                    "market_cap": cap if cap is not None and cap >= 0 else None, "volume_24h": vol if vol is not None and vol >= 0 else None,
                    "as_of": as_of})
    return out


def build_calendar(today):
    """Próximas publicaciones macro de EE. UU. (FRED `release/dates`, una petición por publicación; requiere FRED_API_KEY) y decisiones de la Fed.
    Best-effort: sin clave, lista vacía; una publicación que falla no quita las demás."""
    if not fm.FRED_API_KEY or fm._budget_exhausted():
        return []
    first, end = today.isoformat(), (today + timedelta(days=60)).isoformat()
    out = [{"date": d, "event": "FOMC decision"} for d in FOMC_DECISIONS if first <= d <= end]
    for release_id, label in CAL_RELEASES:
        try:
            res = requests.get("https://api.stlouisfed.org/fred/release/dates", timeout=fm._net_timeout(15), params={
                "api_key": fm.FRED_API_KEY, "file_type": "json", "release_id": release_id, "realtime_end": "9999-12-31",
                "include_release_dates_with_no_data": "true", "sort_order": "desc", "limit": 40})
            res.raise_for_status()
            days = sorted(d for d in (parse_day(r.get("date")) for r in res.json().get("release_dates", [])) if d)
            found = [d.isoformat() for d in days if first <= d.isoformat() <= end]
            out += [{"date": d, "event": label} for d in found]
            log("  calendario macro: %s: %d fechas próximas (última en FRED: %s)" % (label, len(found), days[-1] if days else "ninguna"))
        except Exception as e:                                               # noqa: BLE001 - sin {e}: la URL de la excepción lleva la api_key
            log("  ! calendario macro: %s: %s" % (label, type(e).__name__))
    out.sort(key=lambda x: x["date"])
    return out[:CAL_MAX]


# ------------------------------------------------------------------------------------------------------------------------------
def generate(registry, out, prev=None, now=None, force_all=False, lists=None, allow_regression=False, extras=None):
    """Genera el sitio v2 en `out`. Devuelve el Run (para los tests y el resumen)."""
    now = now or datetime.now(timezone.utc)
    if os.path.exists(out) and os.listdir(out):
        raise FileExistsError("--out debe estar vacío o no existir: no se borra nada")
    os.makedirs(out, exist_ok=True)
    run = Run(registry, out, prev, now, force_all=force_all, lists=lists)
    run.allow_regression = allow_regression
    run.extras_spec = extras
    t0 = time.monotonic()
    yf0 = fm._YF_REQS
    # fm.YahooHttpCount: peticiones HTTP REALES a Yahoo (FIXES_FETCH_FASE1, AX-10). Desde IMPL1 (P1 = A) también en health.json como run.yahoo_http.
    with Counting() as http, fm.YahooHttpCount() as yhttp:
        run.run_symbols()
        run.isolate_prices()
        run.hold_jumps()
        run.build_crypto()
        run.build_crypto_history()
        ex.build(run)
        run.build_macro()
        run.build_news()
        run.build_profiles()
        run.isolate_files(("profile", "crypto_hist"))
    run.yahoo_http = yhttp
    run.build_index()
    run.build_health(time.monotonic() - t0, http.by)
    run.yahoo_paced = fm._YF_REQS - yf0
    run.total_bytes = run.build_manifest()
    return run


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--registry", default="registry.json")
    ap.add_argument("--out", default="site/v2")
    ap.add_argument("--prev", default=None, help="carpeta v2 del sitio publicado anteriormente (vacía o ausente = primer run)")
    ap.add_argument("--force-all", action="store_true", help="refrescar todos los símbolos, sea cual sea su nivel")
    a = ap.parse_args(argv)
    try:
        registry, lists = c.load_registry_doc(a.registry)
    except c.RegistryError as e:
        print("::error::registro inválido: %s" % str(e).replace("\n", " ")[:400])
        return 1
    cache_dir = fm.configure_yf_cache()                   # AX-06: caché de zona horaria conservada entre runs por el workflow (si la da)
    tz0 = fm.tz_cache_size(cache_dir)
    fm._DEADLINE = time.monotonic() + V2_YAHOO_BUDGET_SECONDS
    fm._HARD_DEADLINE = time.monotonic() + V2_HARD_BUDGET_SECONDS
    force = a.force_all or os.environ.get("FEED_V2_FORCE_ALL", "").lower() in ("1", "true", "yes")
    run = generate(registry, a.out, a.prev if a.prev and os.path.isdir(a.prev) else None, force_all=force, lists=lists, extras=ex.v1_spec(),
                   allow_regression=os.environ.get("SANITY_ALLOW_REGRESSION", "").lower() in ("1", "true", "yes", "on"))
    s = run.stats
    print("v2: %d en el registro, %d tocaban, %d actualizados, %d fallidos, %d aplazados, %d con descarga larga; %d peticiones a Yahoo (%d llamadas); "
          "%d bytes en total" % (len(registry), s["due"], s["updated"], s["failed"], s["deferred"], run.backfills, run.yahoo_paced,
                                 run.yahoo_calls, run.total_bytes))
    yh = run.yahoo_http
    tz1 = fm.tz_cache_size(cache_dir) if cache_dir else None
    print("v2: Yahoo HTTP: %d peticiones reales (%s); %s" % (
        yh.total, yh.summary(),
        "caché de zona horaria: %d -> %s símbolos" % (tz0 or 0, tz1 if tz1 is not None else "?") if cache_dir
        else "sin caché de zona horaria persistente"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
