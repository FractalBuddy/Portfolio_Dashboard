#!/usr/bin/env python3
"""
Validador del sitio v2 ANTES de publicarlo (BE-05, BE-06, BE-07).

Solo usa la biblioteca estándar, a propósito: se ejecuta en el job `publish`, el único con permisos de publicación, que no instala dependencias
de terceros. El job `fetch` sí las instala (yfinance y sus transitivas), así que su salida se trata como NO fiable y se valida aquí con este
script sacado del propio repo (no del artefacto).

    python3 scripts/sanity_check_v2.py --site site/v2 --registry registry.json [--prev prev_site/v2] [--alerts-out alerts.txt]

Qué comprueba:
  * FICHEROS: solo rutas del contrato (lista blanca), símbolos que existen en registry.json, sin enlaces simbólicos, tope de bytes por fichero y
    del sitio entero, manifest.json coherente con lo que hay en disco (bytes y sha256).
  * ESQUEMA estricto por fichero: lista blanca de claves, regex y topes por campo, ningún texto con '<' ni '>' ni caracteres de control.
    `currency`, `unit` y `name` de cada serie deben COINCIDIR con el registro (un fetch comprometido no puede cambiar la unidad).
  * SERIES: fechas ISO estrictamente crecientes y no futuras, close finito > 0, low <= close <= high, latest.json coherente con la última barra.
  * CONTINUIDAD contra el sitio anterior (--prev): 0,5 < precio_nuevo/precio_anterior < 2 por símbolo, mediana de cierres nuevo/anterior en las
    fechas solapadas ≈ 1 (detecta un rescalado x100 aunque cambie todo el histórico a la vez), años cerrados sin tocar, símbolos que no
    desaparecen, el sitio no encoge, generated_at no retrocede. Un split declarado en health.json (problems.splits) se acepta solo si las cuentas
    repetidas aquí sobre las series lo confirman (splits.py).

Variables de entorno opcionales:
    EXPECT_PREV=true              el sitio anterior debería existir (no es el primer run): si falta o no se pudo bajar, NO se trata como primer run (BE-06).
    SANITY_ALLOW_REGRESSION=true  las reglas de CONTINUIDAD pasan a ser avisos (cambio intencionado: un símbolo retirado, un salto comprobado a mano...). Las absolutas
                                  siguen bloqueando.

Código de salida: 0 = publicable, 1 = no publicar.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import sys
from math import ceil

import feed_v2_common as c
import splits as sp


class Alert(str):
    """Aviso que merece que el dueño se entere (el sitio se publica, pero con datos degradados): el workflow lo manda a Healthchecks como /fail."""


MIN_PUBLISHED = 20               # símbolos de Yahoo con datos publicados, como mínimo (con registros pequeños, la mitad de los activos)
MIN_FRESH_FRACTION = 0.5         # al menos la mitad de lo publicado con última barra de los últimos MAX_BAR_AGE_DAYS
MAX_BAR_AGE_DAYS = 6             # cubre fin de semana + festivo
MAX_FUTURE_DAYS = 1              # una barra con fecha a más de «mañana» (huso horario) es imposible
MIN_DATE = dt.date(1900, 1, 1)
MAX_ABS_CHANGE_PCT = 60.0
MAX_EXTREME_CHANGE_SYMBOLS = 2
PRICE_RATIO_LIMITS = (0.5, 2.0)  # precio_nuevo / precio_anterior por símbolo
MEDIAN_RATIO_TOLERANCE = 0.05    # mediana de cierres solapados nuevo/anterior: 1 ± 5 %
MIN_OVERLAP = 3
MAX_COMPARE_GAP_DAYS = 10        # entre dos precios más separados que esto no se aplica el límite de salto (movimientos reales)
MIN_SIZE_RATIO_VS_PREV = 0.9     # el sitio nuevo debe pesar >= 90 % del anterior (solo crece; los años podados son pocos KB)
MAX_LOST_SYMBOLS_FRACTION = 0.03
MIN_LOST_SYMBOLS_TOLERATED = 2
MAX_ERRORS_SHOWN = 40
MAX_BARS_PER_YEAR_FILE = 400
MAX_INTRADAY_BARS = 800
UNPUBLISHED_ALERT_FRACTION = 0.10  # más de este % de los símbolos activos del registro sin publicar = aviso a Healthchecks (menos: solo ::warning::)
OLD_DATA_ALERT_FRACTION = 0.02    # más de este % de los símbolos activos PUBLICADOS con datos viejos = aviso a Healthchecks
OLD_DATA_DAYS = 6                 # días naturales: cubre fin de semana (también el del Golfo), Navidad/Año Nuevo y la Golden Week japonesa
OLD_DATA_DAYS_LONG = 12           # bolsas que cierran semana y pico seguida (Año Nuevo lunar, Golden Week china, Tet, Eid)
LONG_HOLIDAY_SUFFIXES = (".SS", ".SZ", ".TW", ".TWO", ".VN", ".SR", ".QA", ".KW")
CRYPTO_STALE_ALERT_DAYS = 2       # crypto/latest.json reutilizado desde hace más días = aviso a Healthchecks (también si falta)
MACRO_STALE_ALERT_DAYS = 7        # tipos / IPC reutilizados desde hace más días (se cuenta desde que FRED dejó de responder, no desde la fecha del dato)
FAIL_CLASSES = ("empty", "http_error", "timeout", "parse", "unit", "suspect")      # = feed_v2.FAIL_CLASSES (el validador no importa el generador)
DROP_REASONS = ("close_missing", "close_not_finite", "close_le_0", "spike", "price_range", "unknown")      # = feed_v2.DROP_REASONS
# IMPL2 (= crypto_history.py, que el validador no importa): historial cripto propio y altcoin season en sombra
CRYPTO_HIST_MAX_POINTS = 400     # = CRYPTO_HISTORY_MAX_DAYS
CRYPTO_HIST_MAX_FILES = 160      # = CRYPTO_HISTORY_MAX_FILES
ALT_WINDOW_DAYS = 90             # = fm.ALT_WINDOW_DAYS
ALT_TOP_N = 50                   # = fm.ALT_TOP_N
ALT_MIN_COINS = 30               # = fm.ALT_MIN_COINS
INDEX_STATUSES = ("ok", "insufficient_history")
HELD_REASONS = ("split", "jump", "rescaled", "closed_years")   # reglas de continuidad por símbolo (symbol_continuity)

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MINUTE_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
_TZ_RE = re.compile(r"^(?:UTC|[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+){1,2})$")
_COIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._\-]{0,79}$")
_COIN_SYM_RE = re.compile(r"^[A-Za-z0-9.\-]{1,15}$")
_FX_CCY_RE = re.compile(r"^[A-Z]{3}$")
_SERIES_RE = re.compile(r"^[A-Za-z0-9_]{1,30}$")
_HOST_RE = re.compile(r"^[a-z0-9.\-:]{1,60}$")
_YAHOO_KIND_RE = re.compile(r"^(?:chart:[a-z0-9]{1,12}|quoteSummary|timeseries|quote|search|otro)$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def _line(s):
    return str(s).replace("\r", " ").replace("\n", " ")


class Ctx:
    def __init__(self, registry, today, allow_regression=False, lists=None):
        self.reg = {e["symbol"]: e for e in registry}
        self.lists = lists or {}
        self.today = today
        self.allow_regression = allow_regression
        self.errors, self.warnings, self.regressions = [], [], []
        self.spikes = {}                       # AU-06: ruta del fichero diario -> fechas de los picos aislados que contiene

    def err(self, msg):
        if msg not in self.errors:
            self.errors.append(msg)

    def warn(self, msg, alert=False):
        msg = Alert(msg) if alert else msg
        if msg not in self.warnings:
            self.warnings.append(msg)

    def regress(self, msg):
        """Fallo de continuidad: error, salvo con allow_regression (entonces, aviso)."""
        if msg not in self.regressions:
            self.regressions.append(msg)

    @property
    def limit_day(self):
        return self.today + dt.timedelta(days=MAX_FUTURE_DAYS)


# ------------------------------------------------------------------------------------------------------------------------------
# Comprobadores de campo: devuelven None si está bien o el motivo
# ------------------------------------------------------------------------------------------------------------------------------
def text(maxlen=200, rx=None, nullable=False):
    def chk(v, ctx):
        if v is None and nullable:
            return None
        if not isinstance(v, str):
            return "no es texto"
        if len(v) > maxlen:
            return "demasiado largo (%d)" % len(v)
        if "<" in v or ">" in v:
            return "contiene '<' o '>'"
        if _CONTROL_RE.search(v):
            return "caracteres de control"
        if rx is not None and not rx.match(v):
            return "formato inválido"
        return None
    return chk


def enum(*values):
    return lambda v, ctx: None if (isinstance(v, str) and v in values) else "valor no permitido"


def number(lo=None, hi=None, nullable=False, positive=False):
    def chk(v, ctx):
        if v is None and nullable:
            return None
        if not c.finite(v):
            return "no es un número finito"
        if positive and v <= 0:
            return "debe ser > 0"
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            return "fuera de rango"
        return None
    return chk


def integer(lo=0, hi=10**9, nullable=False):
    def chk(v, ctx):
        if v is None and nullable:
            return None
        if type(v) is not int or not (lo <= v <= hi):
            return "no es un entero en rango"
        return None
    return chk


def boolean(v, ctx):
    return None if isinstance(v, bool) else "no es booleano"


def day(nullable=False, future_ok=False):
    def chk(v, ctx):
        if v is None and nullable:
            return None
        d = _parse_day(v)
        if d is None:
            return "no es una fecha YYYY-MM-DD"
        if d < MIN_DATE or (d > ctx.limit_day and not future_ok):
            return "fecha fuera de rango"
        return None
    return chk


def stamp(v, ctx):
    if not (isinstance(v, str) and _TS_RE.match(v)):
        return "no es una marca de tiempo ISO Z"
    d = _parse_day(v[:10])
    if d is None or d < MIN_DATE or d > ctx.limit_day:
        return "marca de tiempo fuera de rango"
    return None


def symbol(v, ctx):
    return None if c.safe_symbol(v) else "símbolo no admisible"


def link(v, ctx):
    bad = text(1000)(v, ctx)
    if bad:
        return bad
    return None if v.lower().startswith(("http://", "https://")) else "no es http(s)"


def seq(item, maxlen):
    def chk(v, ctx):
        if not isinstance(v, list) or len(v) > maxlen:
            return "no es una lista o es demasiado larga"
        for x in v:
            bad = item(x, ctx)
            if bad:
                return "elemento: " + bad
        return None
    return chk


def obj(spec, required=None):
    """Objeto con lista blanca de claves. `spec`: clave -> comprobador. `required`: claves obligatorias (por defecto, todas)."""
    req = set(spec) if required is None else set(required)

    def chk(v, ctx):
        if not isinstance(v, dict):
            return "no es un objeto"
        extra = sorted(str(k) for k in v if k not in spec)
        if extra:
            return "claves no permitidas %s" % extra[:4]
        missing = sorted(k for k in req if k not in v)
        if missing:
            return "faltan claves %s" % missing[:4]
        for k, f in spec.items():
            if k in v:
                bad = f(v[k], ctx)
                if bad:
                    return "%s: %s" % (k, bad)
        return None
    return chk


def mapping(key_rx, value, maxlen):
    def chk(v, ctx):
        if not isinstance(v, dict) or len(v) > maxlen:
            return "no es un objeto o es demasiado grande"
        for k, x in v.items():
            if not (isinstance(k, str) and key_rx.match(k)):
                return "clave no permitida"
            bad = value(x, ctx)
            if bad:
                return "%s: %s" % (k, bad)
        return None
    return chk


def _parse_day(s):
    if not (isinstance(s, str) and _DATE_RE.match(s)):
        return None
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------------------------------------
# Esquemas por fichero
# ------------------------------------------------------------------------------------------------------------------------------
SCHEMA_V = lambda v, ctx: None if v == c.SCHEMA else "schema != %d" % c.SCHEMA                          # noqa: E731
_STALE = {"stale": boolean, "stale_since": day()}
_STALE_N = {"stale": boolean, "stale_since": day(nullable=True)}      # macro: fetch_market_data puede dejar stale_since a null si el feed anterior no traía fecha
_ITEM_NEWS = {"title": text(300), "link": link, "source": text(120), "published": text(100)}
_MOOD_SUB = {"value": number(-1e6, 1e6), "rating": text(60, nullable=True), "as_of": day(), **_STALE_N}

INDEX_SPEC = obj({
    "schema": SCHEMA_V, "generated_at": stamp,
    "symbols": seq(obj({"s": symbol, "kind": enum(*c.KINDS), "name": text(c.MAX_NAME_LEN), "currency": text(4, c.CURRENCY_RE),
                        "unit": enum(*c.UNITS), "tier": enum(*c.TIERS), "as_of": day(nullable=True), "status": enum(*c.STATUSES)}),
                   c.MAX_REGISTRY_SYMBOLS),
    # F5: opcional. Contenido exacto = c.index_lists(listas del registro); lo comprueba _check_index (aquí solo la forma).
    "lists": mapping(c.LIST_ID_RE, obj({"id": text(60, c.LIST_ID_RE), "source": text(c.MAX_LIST_SOURCE_LEN, re.compile(r"^https://")),
                                       "as_of": day(), "symbols": seq(symbol, c.MAX_LIST_SIZE)}), c.MAX_LISTS)},
    required={"schema", "generated_at", "symbols"})
LATEST_SPEC = obj({
    "schema": SCHEMA_V, "s": symbol, "kind": enum(*c.KINDS), "name": text(c.MAX_NAME_LEN), "currency": text(4, c.CURRENCY_RE), "unit": enum(*c.UNITS),
    "price_unit_divisor": integer(1, 100), "price": number(1e-9, 1e9, positive=True), "change_pct": number(-1000, 100000, nullable=True),
    "change_pct_7d": number(-1000, 100000, nullable=True), "volume_ratio": number(0, 1e7, nullable=True),
    "sparkline": seq(number(1e-9, 1e9, positive=True), c.LATEST_SPARKLINE_BARS), "as_of": day(), "generated_at": stamp, **_STALE},
    required={"schema", "s", "kind", "name", "currency", "unit", "price_unit_divisor", "price", "change_pct", "change_pct_7d", "volume_ratio",
              "sparkline", "as_of", "generated_at"})
CRYPTO_SPEC = obj({
    "schema": SCHEMA_V, "generated_at": stamp, "currency": enum("USD"), "unit": enum("currency"), "count": integer(0, 250),
    "coins": seq(obj({"id": text(80, _COIN_ID_RE), "symbol": text(15, _COIN_SYM_RE), "name": text(60), "rank": integer(1, 99999, nullable=True),
                      "price": number(1e-12, 1e10, positive=True), "change_24h_pct": number(-1000, 1000, nullable=True),
                      "change_7d_pct": number(-1000, 1000, nullable=True), "market_cap": number(0, 1e15, nullable=True),
                      "volume_24h": number(0, 1e15, nullable=True), "as_of": day()}), 250),
    **_STALE}, required={"schema", "generated_at", "currency", "unit", "count", "coins"})
MACRO_SPEC = obj({
    "schema": SCHEMA_V, "generated_at": stamp,
    "fx_usd": mapping(_FX_CCY_RE, number(1e-4, 1e4, positive=True), 40),
    "rates": seq(obj({"series": text(30, _SERIES_RE), "name": text(80), "value": number(-100, 1000), "prev": number(-100, 1000), "date": day(), **_STALE_N},
                     required={"series", "name", "value", "prev", "date"}), 20),
    "cpi": seq(obj({"date": day(), "value": number(0, 100000)}), 1500),
    "cpi_meta": obj({"source": text(120), "series": text(30, _SERIES_RE), "last_date": day(nullable=True), "stale": boolean,
                     "reused_from_previous": boolean, "stale_since": day(nullable=True)}, required={"source", "series", "last_date", "stale"}),
    "market_mood": obj({
        "vix": obj({"value": number(0, 1000), "change_pct": number(-1000, 100000), **_STALE_N}, required={"value"}),
        "vix_50ma": obj({"value": number(0, 1000), **_STALE_N}, required={"value"}),
        "crypto_fear_greed": obj({"value": number(0, 100), "classification": text(40, nullable=True), "timestamp": integer(0, 4_102_444_800), **_STALE_N},
                                 required={"value"}),
        "stock_fear_greed": obj(_MOOD_SUB, required={"value"}), "market_momentum": obj(_MOOD_SUB, required={"value"}),
        "junk_bond_demand": obj(_MOOD_SUB, required={"value"}), "safe_haven_demand": obj(_MOOD_SUB, required={"value"}),
        "put_call": obj({**_MOOD_SUB, "ratio": number(0, 100)}, required={"value"}),
        "altcoin_season": lambda v, ctx: ALTCOIN_V1(v, ctx)}, required=set()),
    "calendar": seq(obj({"date": day(future_ok=True), "event": text(80)}), 40)})
NEWS_SPEC = obj({
    "schema": SCHEMA_V, "generated_at": stamp, "general": seq(obj(_ITEM_NEWS), 30),
    "watchlist": seq(obj({**_ITEM_NEWS, "symbol": symbol, "asset_name": text(80)}), 60)})
_COUNTS = ("due", "updated", "failed", "carried_stale", "deferred", "backfilled", "unit_mismatch", "crypto", "outage", "registry", "published", "rebased",
           "suspect", "dropped_bars")
_PROBLEMS = ("rebased", "deferred", "frozen", "suspect", "unit_mismatch", "failed", "dropped_bars")
HEALTH_SPEC = obj({
    "schema": SCHEMA_V, "generated_at": stamp,
    "run": obj({"duration_s": number(0, 100000), "yahoo_calls": integer(0, 10**6), "yahoo_requests": integer(0, 10**6),
                "http_requests": mapping(_HOST_RE, integer(0, 10**6), 30), "yahoo_rate_limited": integer(0, 10**6),
                "yahoo_abandoned": boolean, "budget_exhausted": boolean,
                # IMPL1 (P1 = A): aditivo y opcional (los health.json anteriores no lo llevan)
                "yahoo_http": obj({"total": integer(0, 10**6), "by_kind": mapping(_YAHOO_KIND_RE, integer(0, 10**6), 30)})},
               required={"duration_s", "yahoo_calls", "yahoo_requests", "http_requests", "yahoo_rate_limited", "yahoo_abandoned", "budget_exhausted"}),
    # IMPL2: aditivo y opcional. Resumen del historial cripto propio (sin la comparación con v1, que va solo al log).
    "crypto_history": obj({"coins": integer(0, CRYPTO_HIST_MAX_FILES), "days_min": integer(0, CRYPTO_HIST_MAX_POINTS, nullable=True),
                           "days_median": integer(0, CRYPTO_HIST_MAX_POINTS, nullable=True), "index_status": enum(*INDEX_STATUSES, "none")}),
    "counts": obj({**{k: integer(0, 10**6) for k in _COUNTS}, "isolated": integer(1, 10**6), "held": integer(1, 10**6)},
                  required=set(_COUNTS)),                                        # `isolated` (AT-04) y `held` (splits), opcionales
    "problems": obj({**{k: seq(symbol, 40) for k in ("rebased", "deferred", "frozen", "suspect")},
                     "unit_mismatch": mapping(c.SYMBOL_RE, obj({"registro": text(20, re.compile(r"^[A-Za-z]{3,4}/[a-z]{4,8}$")),
                                                                "yahoo": text(4, re.compile(r"^[A-Za-z]{3,4}$"), nullable=True)}), 40),
                     "failed": mapping(c.SYMBOL_RE, enum(*FAIL_CLASSES), 40),
                     "dropped_bars": mapping(c.SYMBOL_RE, obj({"n": integer(1, 10**6), "dates": seq(day(), 10),
                                                               "reasons": mapping(_DATE_RE, enum(*DROP_REASONS), 10)}), 40),
                     # AT-04: aditivo y opcional; ruta del fichero inválido -> qué se hizo con él
                     "invalid_files": mapping(re.compile(r"^(?:s|crypto/h)/[A-Za-z0-9._^=/\-]{1,100}\.json$"), enum("restored", "excluded"), 40),
                     # Splits: aditivos y opcionales. held: símbolo retenido en lo publicado -> regla que incumplía; splits: [[fecha, ratio]] aplicados
                     "held": mapping(c.SYMBOL_RE, enum(*HELD_REASONS), 40),
                     # aditivo y opcional: símbolos que pasan a invalid/delisted en ESTE run
                     "newly_broken": mapping(c.SYMBOL_RE, enum("invalid", "delisted"), 40),
                     "splits": mapping(c.SYMBOL_RE, lambda v, ctx: None if sp.valid(v) else "no es una lista [[fecha, ratio]]", c.MAX_REGISTRY_SYMBOLS)},
                    required=set(_PROBLEMS)),
    "symbols": mapping(c.SYMBOL_RE, obj({"status": enum("active", "dormant", "invalid", "delisted"), "reason": enum("not_listed"), "fail_streak": integer(0, 1000),
                                          "last_ok": stamp, "last_try": stamp, "tier": enum(*c.TIERS), "dropped": seq(day(), 50),
                                          "dropped_why": mapping(_DATE_RE, enum(*DROP_REASONS), 50), "alerted": day()},
                                         required={"status", "fail_streak", "tier"}),
                       c.MAX_REGISTRY_SYMBOLS)},
    required={"schema", "generated_at", "run", "counts", "problems", "symbols"})
_PATH_KEY_RE = re.compile(r"^[A-Za-z0-9._^=/\-]{1,120}$")
_DIGEST = obj({"bytes": integer(0, 10**9), "sha256": text(64, _SHA_RE)})
MANIFEST_SPEC = obj({
    "schema": SCHEMA_V, "generated_at": stamp, "total_bytes": integer(0, 10**10),
    "files": mapping(_PATH_KEY_RE, _DIGEST, c.MAX_SITE_FILES)})
# Formato de manifiesto 2 (aditivo, ver feed_v2_common): raíz + un trozo por símbolo. El trozo NO lleva generated_at (lista blanca estricta).
MANIFEST_FORMAT_V = lambda v, ctx: None if v == c.MANIFEST_FORMAT else "manifest_format != %d" % c.MANIFEST_FORMAT      # noqa: E731
MAX_FILES_PER_SHARD = 16                                              # 10 años + latest + intradía = 12; margen sin dejar pasar un trozo desbocado
MANIFEST_ROOT_SPEC = obj({
    "schema": SCHEMA_V, "manifest_format": MANIFEST_FORMAT_V, "generated_at": stamp, "total_bytes": integer(0, 10**10),
    "files": mapping(_PATH_KEY_RE, _DIGEST, 20), "symbols": mapping(c.SYMBOL_RE, _DIGEST, c.MAX_REGISTRY_SYMBOLS),
    # IMPL2: aditivo y opcional; hoy un solo grupo, el historial cripto (crypto/h/ -> crypto/h-manifest.json)
    "groups": mapping(re.compile(r"^%s$" % re.escape(c.CRYPTO_HIST_GROUP)), _DIGEST, 1)},
    required={"schema", "manifest_format", "generated_at", "total_bytes", "files", "symbols"})
MANIFEST_SHARD_SPEC = obj({
    "schema": SCHEMA_V, "manifest_format": MANIFEST_FORMAT_V, "s": symbol, "files": mapping(_PATH_KEY_RE, _DIGEST, MAX_FILES_PER_SHARD)})
CRYPTO_HIST_SHARD_SPEC = obj({
    "schema": SCHEMA_V, "manifest_format": MANIFEST_FORMAT_V, "group": enum(c.CRYPTO_HIST_GROUP),
    "files": mapping(re.compile(r"^crypto/h/[a-z0-9][a-z0-9._\-]{0,79}\.json$"), _DIGEST, CRYPTO_HIST_MAX_FILES)})
_POINT_SRC = ("r", "b")
CRYPTO_HIST_SPEC = obj({
    "schema": SCHEMA_V, "id": text(80, _COIN_ID_RE), "symbol": text(15, _COIN_SYM_RE), "currency": enum("USD"), "unit": enum("currency"),
    "points": lambda v, ctx: None if isinstance(v, list) and 0 < len(v) <= CRYPTO_HIST_MAX_POINTS else "no es una lista de 1 a %d puntos" % CRYPTO_HIST_MAX_POINTS,
    "as_of": day(), "backfill": day(), "out_since": day()},
    required={"schema", "id", "symbol", "currency", "unit", "points", "as_of"})
ALTCOIN_SPEC = obj({
    "schema": SCHEMA_V, "as_of": day(), "window_days": integer(ALT_WINDOW_DAYS, ALT_WINDOW_DAYS), "n": integer(0, ALT_TOP_N),
    "beat_btc": integer(0, ALT_TOP_N), "index": integer(0, 100), "status": enum(*INDEX_STATUSES)},
    required={"schema", "as_of", "window_days", "n", "status"})
# IMPL2, bloque 3: s/<SYM>/p.json (estadísticas de una acción, tal cual las sirve Yahoo; ver profile_v2.py). Cada bloque con importes lleva su divisa.
_CUR3 = re.compile(r"^[A-Za-z]{3}$")
_PROFILE_STATS_FRACTIONS = {"heldPercentInstitutions": (0.0, 2.0), "shortPercentOfFloat": (0.0, 2.0), "payoutRatio": (0.0, 100.0), "52WeekChange": (-1.0, 1000.0)}
PROFILE_EPOCH_MIN = 946_684_800
PROFILE_BLOCKS = ("profile", "valuation", "price", "per_share", "financials", "stats", "calendar")
_ratio = number(-1e6, 1e6)
PROFILE_SPEC = obj({
    "schema": SCHEMA_V, "s": symbol, "as_of": day(), "quote_type": text(20, re.compile(r"^[A-Z][A-Z_]{1,19}$")), "source": enum("info", "table"),
    "profile": obj({"sector": text(80), "industry": text(80), "employees": integer(1, 5_000_000), "pe_trailing": number(0, 10000, positive=True),
                    "pe_forward": number(0, 10000, positive=True), "ev_ebitda": number(0, 10000, positive=True), "peg": number(0, 10000, positive=True),
                    "ps": number(0, 10000, positive=True), "pb": number(0, 10000, positive=True), "ev_revenue": number(0, 10000, positive=True),
                    "profit_margin": _ratio, "operating_margin": _ratio, "gross_margin": _ratio, "beta": number(-20, 20), "insiders_pct": number(0, 100),
                    "quarterly_earnings_growth": _ratio, "revenue_growth": _ratio, "roe": _ratio, "analyst_count": integer(1, 200),
                    "recommendation_mean": number(1, 5), "dividend_5y_avg": number(0, 30, positive=True)}, required=set()),
    # En wones o dongs las cifras de una gran empresa pasan de 10^15 (Samsung: ~2·10^15 KRW): el tope es 10^17.
    "valuation": obj({"currency": text(3, _CUR3), "market_cap": integer(1, 10**17), "enterprise_value": integer(-10**17, 10**17)},
                     required={"currency", "market_cap"}),
    "price": obj({"currency": text(3, _CUR3), "target_mean": number(positive=True, hi=1e7), "targetHighPrice": number(positive=True, hi=1e7),
                  "targetLowPrice": number(positive=True, hi=1e7), "targetMedianPrice": number(positive=True, hi=1e7),
                  "fiftyTwoWeekHigh": number(positive=True, hi=1e7), "fiftyTwoWeekLow": number(positive=True, hi=1e7)}, required={"currency"}),
    "per_share": obj({"currency": text(3, _CUR3), "trailingEps": number(-1e7, 1e7), "forwardEps": number(-1e7, 1e7), "bookValue": number(-1e7, 1e7),
                      "dividend_rate": number(positive=True, hi=1e7)}, required={"currency"}),
    "financials": obj({"currency": text(3, _CUR3), "ebitda": integer(-10**17, 10**17), "total_cash": integer(0, 10**17),
                       "total_debt": integer(0, 10**17), "free_cashflow": integer(-10**17, 10**17)}, required={"currency"}),
    "stats": obj(dict({k: number(lo, hi) for k, (lo, hi) in _PROFILE_STATS_FRACTIONS.items()},
                      dividend_yield=number(0, 100),                             # `dividendYield` de Yahoo tal cual, en % (no fracción)
                      sharesShort=integer(1, 10**13), floatShares=integer(1, 10**13), sharesOutstanding=integer(1, 10**13),
                      recommendationKey=enum("strong_buy", "buy", "hold", "underperform", "sell")), required=set()),
    "calendar": obj({k: integer(PROFILE_EPOCH_MIN, 2**40) for k in ("earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd",
                                                                    "exDividendDate", "dividendDate")}, required=set())},
    required={"schema", "s", "as_of"})
# extras.json: lo que hasta ahora solo daba el feed v1 (data.json), con la MISMA forma y los mismos cálculos (extras_v2.py llama a las funciones de v1).
# El generador valida cada entrada con estos mismos comprobadores antes de escribirla.
_PCTS = number(-1e7, 1e7, nullable=True)
_PRICE_ROW = {"symbol": symbol, "name": text(c.MAX_NAME_LEN), "region": text(40), "price": number(1e-9, 1e9, positive=True), "change_pct": _PCTS,
              "change_pct_7d": _PCTS, "volume_ratio": number(0, 1e7, nullable=True), "sparkline": seq(number(-1e9, 1e9), 12),
              "currency": text(4, c.CURRENCY_RE), "price_unit_divisor": integer(1, 100), "as_of": day(), **_STALE_N}
EXTRA_ROW = obj(_PRICE_ROW, required={"symbol", "name", "price", "sparkline"})
_BIG = number(-1e17, 1e17)
FUNDAMENTALS = obj({
    "sector": text(80), "industry": text(80), "cap_currency": text(3, _FX_CCY_RE), "financial_currency": text(3, _FX_CCY_RE), "profile_as_of": day(),
    "employees": integer(0, 10**7), "analyst_count": integer(0, 1000),
    **{k: _BIG for k in ("market_cap", "enterprise_value", "ebitda", "total_cash", "total_debt", "free_cashflow", "market_cap_usd")},
    **{k: number(-1e9, 1e9) for k in ("pe_trailing", "pe_forward", "ev_ebitda", "peg", "ps", "pb", "ev_revenue", "profit_margin", "operating_margin",
                                      "gross_margin", "revenue_growth", "roe", "quarterly_earnings_growth", "beta", "insiders_pct",
                                      "dividend_yield", "dividend_rate", "dividend_5y_avg", "target_mean", "recommendation_mean", "fcf_yield")}},
    required=set())
_RETURNS = mapping(re.compile(r"^(?:\d{4}|ytd|\d{1,2}y|12m)$"), number(-1e6, 1e6, nullable=True), 16)
FUND_EXTRA = obj({
    "facts": obj({**{k: text(160) for k in ("class_launch_date", "class_inception_date", "fund_launch_date", "class_aum", "fund_aum", "benchmark",
                                            "management_company", "morningstar_category", "base_currency", "share_class_currency", "use_of_income",
                                            "structure", "methodology", "domicile")},
                  **{k: number(0, 100) for k in ("ongoing_charges_pct", "management_fee_pct", "performance_fee_pct", "initial_charge_pct")},
                  "holdings": integer(0, 10**6)}, required=set()),
    "analytics": obj({"annual_returns": _RETURNS, "period_returns": _RETURNS, "volatility": _RETURNS}, required=set())}, required=set())
BENCH_POINT = obj({"date": day(), "close": number(1e-9, 1e9, positive=True)})
STAKING_ENTRY = obj({"apr": number(0, 50, positive=True), "apr_sma7": number(0, 50, positive=True), "as_of": integer(0, 4_102_444_800),
                     "source": text(20), **_STALE_N}, required={"apr", "as_of", "source"})
ALTCOIN_V1 = obj({"value": integer(0, 100), "outperforming": integer(0, 100), "total": integer(0, 100), "window_days": integer(1, 366),
                  "btc_change_pct": number(-1000, 1e6), "source": text(30), **_STALE_N}, required={"value", "outperforming", "total"})
_opt_stamp = lambda v, ctx: None if v is None else stamp(v, ctx)                                             # noqa: E731
EXTRAS_SPEC = obj({
    "schema": SCHEMA_V, "generated_at": stamp,
    "refreshed": obj({"profiles": _opt_stamp, "funds": _opt_stamp, "altcoin": _opt_stamp}),
    "heatmap": seq(EXTRA_ROW, 40), "sector_heatmap": seq(EXTRA_ROW, 20), "stocks": seq(EXTRA_ROW, 60),
    "benchmarks": obj({"sp500": seq(BENCH_POINT, 120), "msci_world": seq(BENCH_POINT, 120)}, required=set()),
    "staking": obj({"eth_lido": STAKING_ENTRY}, required=set()),
    "fundamentals": mapping(c.SYMBOL_RE, FUNDAMENTALS, 80),
    "fx_usd": mapping(_FX_CCY_RE, number(1e-4, 1e4, positive=True), 40),
    "funds": mapping(c.SYMBOL_RE, FUND_EXTRA, 20),
    "health": obj({"stale_symbols": seq(symbol, 100), "fx_stale": seq(text(3, _FX_CCY_RE), 40), "held": seq(symbol, 60),
                   "profiles": obj({k: integer(0, 10**6, nullable=True) for k in (
                       "stocks", "with_data", "fresh", "reused", "valuation_table", "valuation_table_nocap", "valuation_from_info",
                       "valuation_currency_mismatch", "valuation_currency_unknown", "oldest_days", "older_than_7d")}, required=set())},
                  required={"stale_symbols", "fx_stale", "profiles"})})


SPECS = {"extras": EXTRAS_SPEC, "index": INDEX_SPEC, "latest": LATEST_SPEC, "crypto": CRYPTO_SPEC, "macro": MACRO_SPEC, "news": NEWS_SPEC, "health": HEALTH_SPEC,
         "manifest": MANIFEST_SPEC, "manifest_root": MANIFEST_ROOT_SPEC, "manifest_shard": MANIFEST_SHARD_SPEC,
         "crypto_hist_shard": CRYPTO_HIST_SHARD_SPEC, "altcoin": ALTCOIN_SPEC}


def _no_constant(name):
    raise ValueError("constante no válida en JSON: %s" % name)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f, parse_constant=_no_constant)


# ------------------------------------------------------------------------------------------------------------------------------
# Ficheros
# ------------------------------------------------------------------------------------------------------------------------------
def scan_files(site, ctx):
    """{ruta relativa: (clase, símbolo, año, tamaño)} de los ficheros del sitio. Todo lo que no sea del contrato es un error."""
    files, total = {}, 0
    for root, dirs, names in os.walk(site, followlinks=False):
        for d in list(dirs):
            if os.path.islink(os.path.join(root, d)):
                ctx.err("enlace simbólico no permitido: %s" % _line(os.path.relpath(os.path.join(root, d), site))[:80])
                dirs.remove(d)
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, site).replace(os.sep, "/")
            cls = c.classify_path(rel)
            if os.path.islink(p):
                ctx.err("enlace simbólico no permitido: %s" % _line(rel)[:80])
                continue
            if cls is None:
                ctx.err("fichero fuera del contrato: %s" % _line(rel)[:80])
                continue
            kind, sym, year = cls
            size = os.path.getsize(p)
            total += size
            if size > c.MAX_BYTES[kind]:
                ctx.err("%s pesa %d bytes (máx. %d)" % (_line(rel)[:80], size, c.MAX_BYTES[kind]))
            if sym is not None and sym not in ctx.reg:
                ctx.err("símbolo fuera del registro: %s" % _line(sym)[:20])
            elif sym is not None and ctx.reg[sym]["kind"] != "yahoo":
                ctx.err("el símbolo %s no es de Yahoo y no lleva ficheros propios" % _line(sym)[:20])
            files[rel] = (kind, sym, year, size)
    if len(files) > c.MAX_SITE_FILES:
        ctx.err("demasiados ficheros (%d > %d)" % (len(files), c.MAX_SITE_FILES))
    n_hist = sum(1 for v in files.values() if v[0] == "crypto_hist")
    if n_hist > CRYPTO_HIST_MAX_FILES:
        ctx.err("demasiados ficheros de historial cripto (%d > %d)" % (n_hist, CRYPTO_HIST_MAX_FILES))
    if total > c.MAX_SITE_BYTES:
        ctx.err("el sitio pesa %d bytes (máx. %d)" % (total, c.MAX_SITE_BYTES))
    return files, total


def _scan_strings(v, where, ctx, depth=0):
    """Ningún string del documento (claves incluidas) con '<', '>' o caracteres de control, con independencia de su campo."""
    if depth > 8:
        ctx.err("%s: anidamiento excesivo" % where)
    elif isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str) or "<" in k or ">" in k or _CONTROL_RE.search(k):
                ctx.err("%s: clave ilegible o con marcado" % where)
            else:
                _scan_strings(x, where, ctx, depth + 1)
    elif isinstance(v, list):
        for x in v:
            _scan_strings(x, where, ctx, depth + 1)
    elif isinstance(v, str) and ("<" in v or ">" in v or _CONTROL_RE.search(v)):
        ctx.err("%s: texto con '<', '>' o caracteres de control" % where)


# ------------------------------------------------------------------------------------------------------------------------------
# Series
# ------------------------------------------------------------------------------------------------------------------------------
def check_year_doc(doc, sym, year, ctx, where):
    """Fichero diario de un año. Devuelve las barras (lista de tuplas) o None si el fichero no es utilizable."""
    entry = ctx.reg[sym]
    bad = obj({"schema": SCHEMA_V, "s": symbol, "y": integer(c.YEAR_MIN, c.YEAR_MAX), "currency": text(4, c.CURRENCY_RE), "unit": enum(*c.UNITS),
               "d": lambda v, x: None, "o": lambda v, x: None, "h": lambda v, x: None, "l": lambda v, x: None, "c": lambda v, x: None,
               "v": lambda v, x: None})(doc, ctx)
    if bad:
        ctx.err("%s: %s" % (where, bad))
        return None
    if doc["s"] != sym or doc["y"] != year:
        ctx.err("%s: s/y no coinciden con la ruta" % where)
    if doc["currency"] != entry["currency"] or doc["unit"] != entry["unit"]:
        ctx.err("%s: currency/unit (%s/%s) distintos de los del registro (%s/%s)" % (where, doc["currency"], doc["unit"], entry["currency"], entry["unit"]))
    cols = [doc[k] for k in "dohlcv"]
    n = len(cols[0]) if isinstance(cols[0], list) else -1
    if not all(isinstance(x, list) and len(x) == n for x in cols) or not (0 < n <= MAX_BARS_PER_YEAR_FILE):
        ctx.err("%s: columnas con longitudes distintas, vacías o demasiado largas" % where)
        return None
    bars, last, problems = [], None, set()
    for d, o, h, lo, cl, v in zip(*cols):
        dd = _parse_day(d)
        if dd is None or dd < MIN_DATE:
            problems.add("fecha ilegible")
            continue
        if dd.year != year:
            problems.add("fecha de otro año")
        if dd > ctx.limit_day:
            problems.add("fecha futura")
        if last is not None and dd <= last:
            problems.add("fechas repetidas o desordenadas")
        last = dd
        if not all(c.finite(x) and x > 0 for x in (o, h, lo, cl)):
            problems.add("precio no finito o no positivo")
            continue
        if not c.price_plausible(entry["unit"], cl):
            problems.add("cierre fuera del rango plausible de su unit (%s)" % entry["unit"])
        if not (lo <= cl <= h and lo <= o <= h):
            problems.add("low <= open/close <= high incumplido")
        if type(v) is not int or v < 0:
            problems.add("volumen inválido")
        bars.append((dd, cl))
    for p in sorted(problems):
        ctx.err("%s: %s" % (where, p))
    return bars


def check_intraday_doc(doc, sym, ctx, where):
    entry = ctx.reg[sym]
    bad = obj({"schema": SCHEMA_V, "s": symbol, "currency": text(4, c.CURRENCY_RE), "unit": enum(*c.UNITS),
               "t": seq(text(16, _MINUTE_RE), MAX_INTRADAY_BARS), "c": seq(number(1e-9, 1e9, positive=True), MAX_INTRADAY_BARS),
               "tz": text(40, _TZ_RE)}, required={"schema", "s", "currency", "unit", "t", "c"})(doc, ctx)
    if bad:
        ctx.err("%s: %s" % (where, bad))
        return
    if doc["s"] != sym or doc["currency"] != entry["currency"] or doc["unit"] != entry["unit"]:
        ctx.err("%s: s/currency/unit distintos de los esperados" % where)
    if len(doc["t"]) != len(doc["c"]) or len(doc["t"]) < 2:
        ctx.err("%s: t y c con longitudes distintas o demasiado cortas" % where)
    elif any(a >= b for a, b in zip(doc["t"], doc["t"][1:])):
        ctx.err("%s: horas repetidas o desordenadas" % where)
    elif max(doc["t"])[:10] > (ctx.today + dt.timedelta(days=MAX_FUTURE_DAYS)).isoformat():
        ctx.err("%s: barras con fecha futura" % where)


def check_profile_doc(doc, sym, rel, ctx):
    """s/<SYM>/p.json (IMPL2, bloque 3): esquema cerrado; `s` = el de la ruta; lo que no es una acción (quote_type != EQUITY) solo lleva el tipo; una
    acción lleva `source` y algún bloque, ningún bloque vacío; per_share solo en la misma divisa que los demás bloques con importes (nunca se mezclan
    divisas); precios objetivo y 52 semanas coherentes entre sí; fechas del calendario no más allá de 3 años."""
    bad = PROFILE_SPEC(doc, ctx)
    if bad:
        ctx.err("%s: %s" % (rel, bad))
        return
    if doc["s"] != sym:
        ctx.err("%s: s no coincide con la ruta" % rel)
    blocks = [k for k in PROFILE_BLOCKS if k in doc]
    if doc.get("quote_type", "EQUITY") != "EQUITY":
        if blocks or "source" in doc:
            ctx.err("%s: lo que no es una acción solo lleva quote_type" % rel)
        return
    if not blocks or "source" not in doc:
        ctx.err("%s: una acción sin source o sin ningún bloque" % rel)
    for k in blocks:
        if not [x for x in doc[k] if x != "currency"]:
            ctx.err("%s: bloque %s vacío" % (rel, k))
    ps = doc.get("per_share")
    if ps and any(doc[k]["currency"] != ps["currency"] for k in ("valuation", "price", "financials") if k in doc):
        ctx.err("%s: per_share en otra divisa que los demás bloques (no se mezclan divisas)" % rel)
    pr = doc.get("price") or {}
    ts = [pr[k] for k in ("targetLowPrice", "target_mean", "targetMedianPrice", "targetHighPrice") if k in pr]
    if ("targetLowPrice" in pr and min(ts) < pr["targetLowPrice"]) or ("targetHighPrice" in pr and max(ts) > pr["targetHighPrice"]):
        ctx.err("%s: precios objetivo incoherentes entre sí" % rel)
    if ("fiftyTwoWeekHigh" in pr) != ("fiftyTwoWeekLow" in pr) or pr.get("fiftyTwoWeekLow", 0) > pr.get("fiftyTwoWeekHigh", 1e99):
        ctx.err("%s: máximo/mínimo de 52 semanas incoherentes" % rel)
    cal = doc.get("calendar") or {}
    lim = int(dt.datetime(ctx.today.year, ctx.today.month, ctx.today.day, tzinfo=dt.timezone.utc).timestamp()) + 3 * 366 * 86400
    if any(v > lim for v in cal.values()):
        ctx.err("%s: fecha del calendario a más de 3 años vista" % rel)
    if cal.get("earningsTimestampStart", 0) > cal.get("earningsTimestampEnd", 2**41):
        ctx.err("%s: earningsTimestampStart posterior a earningsTimestampEnd" % rel)


def check_crypto_hist_doc(doc, rel, ctx):
    """crypto/h/<id>.json (IMPL2): esquema, id = el de la ruta, puntos [fecha, precio finito > 0, "r"|"b"] con fechas estrictamente crecientes (sin
    repetidas ni desordenadas), no futuras, y as_of = la última."""
    bad = CRYPTO_HIST_SPEC(doc, ctx)
    if bad:
        ctx.err("%s: %s" % (rel, bad))
        return
    if rel != "crypto/h/%s.json" % doc["id"] or not c.safe_coin_id(doc["id"]):
        ctx.err("%s: id no coincide con la ruta o no es admisible" % rel)
    last, problems = None, set()
    for p in doc["points"]:
        if not (isinstance(p, list) and len(p) == 3):
            problems.add("punto con forma inválida")
            continue
        d = _parse_day(p[0])
        if d is None or d < MIN_DATE:
            problems.add("fecha ilegible")
            continue
        if d > ctx.limit_day:
            problems.add("fecha futura")
        if last is not None and d <= last:
            problems.add("fechas repetidas o desordenadas")
        last = d
        if not (c.finite(p[1]) and 1e-12 <= p[1] <= 1e10):
            problems.add("precio no finito, no positivo o fuera de rango")
        if p[2] not in _POINT_SRC:
            problems.add("origen del punto desconocido")
    if last is not None and doc["as_of"] != last.isoformat():
        problems.add("as_of distinto de la fecha del último punto")
    for p in sorted(problems):
        ctx.err("%s: %s" % (rel, p))


def check_altcoin_doc(doc, ctx):
    """crypto/altcoin_season.json (IMPL2): `index` y `beat_btc` solo con status ok (y entonces n >= ALT_MIN_COINS e index = round(100·beat/n))."""
    rel = c.ALTCOIN_PATH
    if doc.get("status") == "ok":
        if not all(k in doc for k in ("index", "beat_btc")) or doc["n"] < ALT_MIN_COINS or doc["beat_btc"] > doc["n"]:
            ctx.err("%s: status ok sin index/beat_btc o con n < %d" % (rel, ALT_MIN_COINS))
        elif doc["index"] != int(round(doc["beat_btc"] / doc["n"] * 100)):
            ctx.err("%s: index no es el %% de beat_btc sobre n" % rel)
    elif "index" in doc or "beat_btc" in doc:
        ctx.err("%s: sin historia suficiente no se publica index ni beat_btc" % rel)


def check_latest_doc(doc, sym, ctx, where):
    bad = LATEST_SPEC(doc, ctx)
    if bad:
        ctx.err("%s: %s" % (where, bad))
        return False
    e = ctx.reg[sym]
    if doc["s"] != sym:
        ctx.err("%s: s no coincide con la ruta" % where)
    for k in ("kind", "name", "currency", "unit"):
        if doc[k] != e[k]:
            ctx.err("%s: %s (%s) distinto del registro (%s)" % (where, k, _line(doc[k])[:20], _line(e[k])[:20]))
    if doc["price_unit_divisor"] != c.price_unit_divisor(e["currency"], e["unit"]):
        ctx.err("%s: price_unit_divisor %s incoherente con %s/%s" % (where, doc["price_unit_divisor"], e["currency"], e["unit"]))
    if not all(c.price_plausible(e["unit"], x) for x in [doc["price"]] + list(doc["sparkline"])):
        ctx.err("%s: precio o sparkline fuera del rango plausible de su unit (%s)" % (where, e["unit"]))
    if doc["sparkline"] and abs(doc["sparkline"][-1] - doc["price"]) > 1e-6 * doc["price"]:
        ctx.err("%s: la última cotización de sparkline no es el precio" % where)
    if ("stale" in doc) != ("stale_since" in doc):
        ctx.err("%s: stale y stale_since van juntos" % where)
    return True


def check_symbol_doc(kind, sym, year, doc, rel, ctx):
    """Reglas ABSOLUTAS de un fichero de un símbolo (latest, daily, intraday, profile) o de una cripto (crypto_hist). La usan check_site y, antes de
    publicar, el generador (invalid_symbol_files): una sola copia de las reglas. Devuelve True/False en latest, las barras en daily y None en el resto."""
    if kind == "daily":
        return check_year_doc(doc, sym, year, ctx, rel)
    out = None
    if kind == "latest":
        out = check_latest_doc(doc, sym, ctx, rel)
    elif kind == "intraday":
        check_intraday_doc(doc, sym, ctx, rel)
        if ctx.reg[sym]["tier"] != "hot":
            ctx.err("%s: solo los símbolos hot llevan intradía" % rel)
        return None
    elif kind == "profile":
        check_profile_doc(doc, sym, rel, ctx)
    elif kind == "crypto_hist":
        check_crypto_hist_doc(doc, rel, ctx)
    _scan_strings(doc, rel, ctx)
    return out


def invalid_symbol_files(site, rels, registry, today):
    """AT-04: {ruta: [errores]} de los ficheros por símbolo o por cripto de `rels` que check_site rechazaría por sí solos (tamaño, JSON, esquema, reglas
    del fichero y latest.json frente al último diario). Para que el generador aparte ese símbolo en vez de dejar sin publicar todo el sitio. Solo reglas
    absolutas: la continuidad con el sitio anterior la sigue juzgando el job `publish` y sigue bloqueando."""
    bad, latest, daily = {}, {}, {}
    for rel in sorted(rels):
        cls = c.classify_path(rel)
        if cls is None or cls[0] not in c.ISOLATE_KINDS:
            continue
        kind, sym, year = cls
        ctx = Ctx(registry, today)
        path = os.path.join(site, *rel.split("/"))
        size, res = os.path.getsize(path), None
        if size > c.MAX_BYTES[kind]:
            ctx.err("%s pesa %d bytes (máx. %d)" % (rel, size, c.MAX_BYTES[kind]))
        try:
            res = check_symbol_doc(kind, sym, year, read_json(path), rel, ctx)
            if kind == "latest" and res:
                latest[sym] = (rel, read_json(path))
        except Exception as e:                                                   # noqa: BLE001 - un tipo inesperado es un fichero inválido, no un run caído
            ctx.err("%s ilegible (%s)" % (rel, type(e).__name__))
        if kind == "daily":
            daily.setdefault(sym, {})[year] = res
        if ctx.errors:
            bad[rel] = ctx.errors
    for sym, (rel, doc) in latest.items():
        years = daily.get(sym)
        last = years[max(years)] if years else None
        why = "sin histórico diario" if not years else _latest_vs_daily(doc, last[-1]) if last else None
        if why:
            bad.setdefault(rel, []).append("%s: %s" % (rel, why))
    return bad


# ------------------------------------------------------------------------------------------------------------------------------
# Continuidad con el sitio anterior
# ------------------------------------------------------------------------------------------------------------------------------
def _try_json(path):
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def _prev_manifest(prev):
    """Manifiesto del sitio anterior como {"files": {ruta: huella}, "generated_at": ...}: manifest.json (formato 1) si está; si no (ESCALA_V2, bloque 3:
    el sitio anterior se bajó en formato 2 porque el 1 ya no existe o no cabe), la raíz y sus trozos, cada trozo con la huella que da la raíz. None si
    no hay ninguno utilizable."""
    pm = _try_json(os.path.join(prev, "manifest.json"))
    if isinstance(pm, dict) and isinstance(pm.get("files"), dict):
        return pm
    root = _try_json(os.path.join(prev, c.MANIFEST_ROOT))
    if not (isinstance(root, dict) and isinstance(root.get("files"), dict) and isinstance(root.get("symbols"), dict)):
        return None
    files = dict(root["files"])
    parts = [(c.shard_path(sym), dig) for sym, dig in root["symbols"].items() if c.safe_symbol(sym)]
    groups = root.get("groups") if isinstance(root.get("groups"), dict) else {}
    parts += [(c.CRYPTO_HIST_SHARD, dig) for g, dig in groups.items() if g == c.CRYPTO_HIST_GROUP]
    if len(parts) != len(root["symbols"]) + len(groups):
        return None
    for rel, dig in parts:
        p = os.path.join(prev, *rel.split("/"))
        try:
            with open(p, "rb") as f:
                raw = f.read(c.MAX_BYTES[c.classify_path(rel)[0]] + 1)
        except OSError:
            return None
        if not isinstance(dig, dict) or len(raw) != dig.get("bytes") or hashlib.sha256(raw).hexdigest() != dig.get("sha256"):
            return None
        sh = _try_json(p)
        if not (isinstance(sh, dict) and isinstance(sh.get("files"), dict)):
            return None
        files.update(sh["files"])
    return {"files": files, "generated_at": root.get("generated_at")}


def closed_year(year, today):
    """¿Año cerrado que no se puede reescribir? (dentro de la ventana de c.HISTORY_YEARS; el anterior aún se asienta en enero-febrero)"""
    return today.year - c.HISTORY_YEARS + 1 <= year < today.year and not (year == today.year - 1 and today.month <= 2)


def _closes(root, sym, years=None):
    """{fecha: cierre} del diario de un símbolo en la carpeta `root` (todos los años que haya, o los de `years`). Lo ilegible se omite."""
    d = os.path.join(root, "s", sym, "d")
    names = ["%04d.json" % y for y in years] if years is not None else sorted(os.listdir(d)) if os.path.isdir(d) else []
    out = {}
    for n in names:
        doc = _try_json(os.path.join(d, n))
        if isinstance(doc, dict) and isinstance(doc.get("d"), list) and isinstance(doc.get("c"), list):
            out.update((x, v) for x, v in zip(doc["d"], doc["c"]) if _parse_day(x) and c.finite(v) and v > 0)
    return out


def symbol_continuity(site, prev, sym, new, splits, today, rewritten=False, gone=False, was_held=False):
    """Reglas de continuidad de UN símbolo contra lo publicado: ({regla de HELD_REASONS: detalle}, splits que explican el cambio). `new`: su latest.json;
    `splits`: [[fecha, ratio]] candidatos; `rewritten` / `gone`: algún año cerrado cambia / falta; `was_held`: ya estaba
    retenido, y entonces el límite de salto se aplica aunque lo publicado sea viejo (si no, se soltaría solo por el paso de los días). La usan check_continuity y, antes de publicar, el
    generador (feed_v2.Run.hold_jumps): una sola copia de las reglas. Las series se corrigen por el split solo si splits.explain lo confirma."""
    out, used, near = {}, [], (today.year, today.year - 1)
    if splits:
        a = _closes(prev, sym)
        # (`near`: el job publish solo baja esos dos años del sitio anterior; el generador, que los tiene todos, no debe aceptar más que él)
        if a and int(max(a)[:4]) in near:
            b = _closes(site, sym)
            used = sp.explain(a, b, splits, new["sparkline"])
            if not used and sp.pending(a, b, splits):
                out["split"] = "anunciado y la serie no lo refleja bien"
    if gone or (rewritten and not used):
        out["closed_years"] = "años cerrados reescritos o desaparecidos"
    old = _try_json(os.path.join(prev, "s", sym, "latest.json"))
    if not isinstance(old, dict) or not c.finite(old.get("price")) or old["price"] <= 0:
        return out, used
    nd, od = _parse_day(new.get("as_of")), _parse_day(old.get("as_of"))
    if nd and od and 0 <= (nd - od).days and (was_held or (nd - od).days <= MAX_COMPARE_GAP_DAYS):
        r = new["price"] / old["price"] * sp.factor(used, old["as_of"])
        if not (PRICE_RATIO_LIMITS[0] < r < PRICE_RATIO_LIMITS[1]):
            out["jump"] = "x%.3g" % r
    for y in near:
        a, b = _closes(prev, sym, [y]), _closes(site, sym, [y])
        ratios = [b[d] / pc * sp.factor(used, d) for d, pc in a.items() if d in b]
        if len(ratios) >= MIN_OVERLAP:
            m = statistics.median(ratios)
            if abs(m - 1) > MEDIAN_RATIO_TOLERANCE:
                out["rescaled"] = "x%.3g" % m
                break
    return out, used


def check_continuity(site, prev, new_manifest_files, latest_new, ctx, splits=None):
    """Reglas de REGRESIÓN contra el sitio publicado anteriormente (carpeta v2 con su manifiesto, formato 1 o 2, latest.json por símbolo y el diario
    del año actual). Cada fallo va a ctx.regress (error, o aviso con allow_regression)."""
    pm = _prev_manifest(prev)
    prev_files = pm.get("files", {}) if isinstance(pm, dict) and isinstance(pm.get("files"), dict) else {}
    # generated_at no retrocede
    pg = (pm or {}).get("generated_at") if isinstance(pm, dict) else None
    ng = (_try_json(os.path.join(site, "manifest.json")) or {}).get("generated_at")
    if isinstance(pg, str) and isinstance(ng, str) and ng < pg:
        ctx.regress("generated_at (%s) anterior al del sitio publicado (%s): ¿se está re-publicando un run viejo?" % (ng, pg))
    # el sitio no encoge
    new_total = sum(v["bytes"] for v in new_manifest_files.values())
    # El 1 de enero la ventana avanza y se poda el año más antiguo entero (~9 % del sitio): lo que sale de la ventana no cuenta como encogimiento.
    first_year = ctx.today.year - c.HISTORY_YEARS + 1

    def pruned(rel):
        cls = c.classify_path(rel)
        return cls is not None and cls[0] == "daily" and cls[2] < first_year and rel not in new_manifest_files

    prev_total = sum(v.get("bytes", 0) for rel, v in prev_files.items() if isinstance(v, dict) and not pruned(rel))
    if prev_total and new_total < MIN_SIZE_RATIO_VS_PREV * prev_total:
        ctx.regress("el sitio pesa %d bytes, menos del %d %% del anterior (%d)" % (new_total, int(MIN_SIZE_RATIO_VS_PREV * 100), prev_total))
    # extras.json (lo que el dashboard ya no baja de v1) no desaparece una vez publicado; se mira en el manifiesto (el job publish no lo descarga)
    if "extras.json" in prev_files and "extras.json" not in new_manifest_files:
        ctx.regress("extras.json estaba publicado y ha desaparecido")
    # símbolos que desaparecen
    prev_syms = {m.group(1) for rel in prev_files for m in [c.PATH_RES["latest"].match(rel)] if m}
    index = getattr(ctx, "index", None) or _try_json(os.path.join(site, "index.json")) or {}
    status = {r.get("s"): r.get("status") for r in index.get("symbols", []) if isinstance(r, dict)}
    lost = sorted(s for s in prev_syms if s not in latest_new and status.get(s, "active") == "active")
    tol = max(MIN_LOST_SYMBOLS_TOLERATED, int(MAX_LOST_SYMBOLS_FRACTION * len(prev_syms)))
    if len(lost) > tol:
        ctx.regress("desaparecen %d símbolos activos que estaban publicados (tolerancia %d): %s" % (len(lost), tol, ", ".join(lost[:8])))
    elif lost:
        ctx.warn("desaparecen %d símbolos publicados antes: %s" % (len(lost), ", ".join(lost[:8])))
    # años cerrados sin tocar
    changed, gone = [], []
    for rel, v in prev_files.items():
        cls = c.classify_path(rel)
        if cls is None or cls[0] != "daily" or not isinstance(v, dict):
            continue
        if not closed_year(cls[2], ctx.today):
            continue
        nv = new_manifest_files.get(rel)
        if nv is None:
            if cls[1] in latest_new:
                gone.append(rel)
        elif nv.get("sha256") != v.get("sha256"):
            changed.append(rel)
    # saltos de nivel por símbolo y mediana de cierres solapados; un split declarado solo cuenta si symbol_continuity lo confirma
    splits = splits or {}
    jumped, rescaled, applied, false_split = [], [], [], []
    for sym, new in latest_new.items():
        bad, used = symbol_continuity(site, prev, sym, new, splits.get(sym), ctx.today)
        if used:
            applied.append(sym)
        if "split" in bad or (sym in splits and not used):
            false_split.append(sym)
        if "jump" in bad:
            jumped.append("%s %s" % (sym, bad["jump"]))
        if "rescaled" in bad:
            rescaled.append("%s %s" % (sym, bad["rescaled"]))
    changed = [rel for rel in changed if c.classify_path(rel)[1] not in applied]
    if changed:
        ctx.regress("años cerrados reescritos (%d): %s" % (len(changed), ", ".join(changed[:4])))
    if gone:
        ctx.regress("años cerrados desaparecidos (%d): %s" % (len(gone), ", ".join(gone[:4])))
    if false_split:
        ctx.regress("split declarado que no cuadra con las series en %d símbolos: %s" % (len(false_split), ", ".join(false_split[:6])))
    if applied:
        ctx.warn("splits confirmados y publicados en %d símbolos: %s" % (
            len(applied), ", ".join("%s %s" % (s, " ".join("%s x%g" % tuple(x) for x in splits[s])) for s in applied[:8])))
    if len(applied) > c.isolate_limit(ctx.reg.values()):
        ctx.regress("splits en %d símbolos a la vez (máx. %d): no es creíble, no se publica" % (len(applied), c.isolate_limit(ctx.reg.values())))
    if jumped:
        ctx.regress("salto de nivel (precio nuevo / anterior fuera de %s) en %d símbolos: %s" % (PRICE_RATIO_LIMITS, len(jumped), ", ".join(jumped[:6])))
    if rescaled:
        ctx.regress("continuidad: la mediana de cierres solapados nuevo/anterior se aleja de 1 en %d símbolos (rescalado): %s" % (len(rescaled), ", ".join(rescaled[:6])))
    # AU-06: picos aislados en ficheros diarios NUEVOS o CAMBIADOS respecto al sitio anterior (un fichero idéntico al ya publicado no se vuelve a juzgar: no se
    # bloquea cada run por un pico que ya estaba antes de este control; el generador es quien los descarta).
    spiked = sorted(rel for rel in ctx.spikes
                    if not (isinstance(prev_files.get(rel), dict) and (new_manifest_files.get(rel) or {}).get("sha256") == prev_files[rel].get("sha256")))
    if spiked:
        ctx.regress("picos aislados (cierre que salta más de ±50 %% y vuelve al nivel anterior) en %d ficheros diarios nuevos o cambiados: %s" % (
            len(spiked), ", ".join("%s (%s)" % (r, ctx.spikes[r][0]) for r in spiked[:4])))


# ------------------------------------------------------------------------------------------------------------------------------
# Comprobación completa
# ------------------------------------------------------------------------------------------------------------------------------
def check_site(site, registry, prev=None, *, today=None, allow_regression=False, expect_prev=False, lists=None, expect_fred=False):
    """Devuelve (errores, avisos): listas de textos de una línea. Sin errores = publicable."""
    ctx = Ctx(registry, today or dt.datetime.now(dt.timezone.utc).date(), allow_regression, lists)
    ctx.site = site
    if not os.path.isdir(site):
        return ["el sitio %s no existe" % _line(site)[:80]], []
    files, _total = scan_files(site, ctx)
    if not files:
        return ctx.errors + ["el sitio está vacío"], []
    split_req = tuple(c.split_root_path(n) for n in c.SPLIT_NAMES) + (tuple(n + ".json" for n in c.SPLIT_NAMES) if c.MONOLITH_REQUIRED else ())
    for req in split_req + ("manifest.json", c.MANIFEST_ROOT, "macro.json", "news.json"):
        if req not in files:
            ctx.err("falta %s" % req)

    docs, latest_new, daily_last, daily_years, shards, split = {}, {}, {}, {}, {}, {}
    for rel, (kind, sym, year, _size) in sorted(files.items()):
        if sym is not None and sym not in ctx.reg:
            continue                                                            # ya es un error (scan_files): no se sigue con un símbolo desconocido
        try:
            doc = read_json(os.path.join(site, *rel.split("/")))
        except (OSError, ValueError) as e:
            ctx.err("%s ilegible (%s)" % (_line(rel)[:80], type(e).__name__))
            continue
        if kind in SPECS:
            if kind == "latest":
                if check_symbol_doc(kind, sym, year, doc, rel, ctx):
                    latest_new[sym] = doc
            else:
                bad = SPECS[kind](doc, ctx)
                if bad:
                    ctx.err("%s: %s" % (rel, bad))
                elif kind == "manifest_shard":
                    shards[sym] = doc
                elif kind == "altcoin":
                    check_altcoin_doc(doc, ctx)
            if kind not in c.MANIFEST_KINDS and kind != "latest":                # (latest: ya lo hace check_symbol_doc)
                _scan_strings(doc, rel, ctx)
            if kind != "manifest_shard":
                docs[kind] = doc if kind not in docs else docs[kind]
        elif kind == "daily":
            bars = check_symbol_doc(kind, sym, year, doc, rel, ctx)
            if bars:
                found = c.spike_indices([cl for _d, cl in bars])
                if found:
                    ctx.spikes[rel] = [bars[i][0].isoformat() for i in found]
                daily_years.setdefault(sym, set()).add(year)
                if year == max(daily_years[sym]):
                    daily_last[sym] = bars[-1]
        elif kind in ("profile", "crypto_hist", "intraday"):
            check_symbol_doc(kind, sym, year, doc, rel, ctx)
        elif kind.endswith(("_root", "_shard")):                                # index/health por trozos (los manifiestos ya están en SPECS)
            split[rel] = doc
            _scan_strings(doc, rel, ctx)

    digests = _digests(site, files)
    for name in c.SPLIT_NAMES:
        _check_split(name, docs, split, files, digests, ctx)
    ctx.index = docs.get("index") if isinstance(docs.get("index"), dict) else None
    _check_index(docs.get("index"), ctx)
    _check_health(docs.get("health"), ctx)
    _check_manifest(docs.get("manifest"), files, digests, ctx)
    _check_manifest_v2(docs.get("manifest_root"), shards, docs.get("manifest"), files, digests, ctx)
    _check_headroom(files, len(registry), ctx)
    _check_symbols(files, latest_new, daily_last, ctx)
    yahoo = [e for e in registry if e["kind"] == "yahoo" and e["status"] == "active"]
    # Mínimo absoluto bajo a propósito: el alta de un registro grande se reparte en varios runs (cupo de descargas largas) y Yahoo puede limitar durante
    # el primero. Con sitio anterior, que no desaparezcan símbolos lo vigilan las reglas de continuidad.
    need = min(MIN_PUBLISHED, ceil(0.5 * len(yahoo)))
    pub = [e["symbol"] for e in yahoo if e["symbol"] in latest_new]
    if len(pub) < need:
        ctx.err("solo %d de %d símbolos activos con datos publicados (mínimo %d)" % (len(pub), len(yahoo), need))
    fresh = [s for s in pub if (ctx.today - _parse_day(latest_new[s]["as_of"])).days <= MAX_BAR_AGE_DAYS]
    if pub and len(fresh) < MIN_FRESH_FRACTION * len(pub):
        ctx.err("solo %d de %d símbolos tienen una barra de los últimos %d días: histórico congelado" % (len(fresh), len(pub), MAX_BAR_AGE_DAYS))
    extreme = [s for s in pub if latest_new[s]["change_pct"] is not None and abs(latest_new[s]["change_pct"]) > MAX_ABS_CHANGE_PCT]
    if len(extreme) > MAX_EXTREME_CHANGE_SYMBOLS:
        ctx.err("variación diaria > %d %% en %d símbolos: %s" % (MAX_ABS_CHANGE_PCT, len(extreme), ", ".join(extreme[:6])))
    stale = [s for s in pub if latest_new[s].get("stale")]
    if stale:
        ctx.warn("%d de %d símbolos con precio antiguo (stale): %s" % (len(stale), len(pub), ", ".join(sorted(stale)[:8])))
    _health_alerts(docs.get("health"), ctx, latest_new)
    _crypto_alerts(docs.get("crypto"), "crypto/latest.json" in files, ctx)
    _macro_alerts(docs.get("macro"), ctx, expect_fred=expect_fred)

    # REQUISITO CAMBIADO (ESCALA_V2, bloque 3): un sitio anterior bajado solo en formato 2 (sin manifest.json) también sirve para la continuidad.
    prev_ok = bool(prev) and (os.path.isfile(os.path.join(prev, "manifest.json")) or _prev_manifest(prev) is not None)
    if prev_ok:
        nm = docs.get("manifest")
        if isinstance(nm, dict) and isinstance(nm.get("files"), dict):
            decl = (docs["health"].get("problems") or {}).get("splits") if isinstance(docs.get("health"), dict) else None
            decl = {s: v for s, v in decl.items() if sp.valid(v)} if isinstance(decl, dict) else {}      # (lo mal formado ya es error de esquema)
            check_continuity(site, prev, nm["files"], latest_new, ctx, decl)
    elif expect_prev:
        ctx.regress("se esperaba un sitio anterior (EXPECT_PREV) y no hay ninguno utilizable: no se trata como primer run")
    else:
        ctx.warn("sin sitio anterior: primer run, solo reglas absolutas")
    if ctx.spikes and not prev_ok:
        ctx.warn("picos aislados (cierre que salta más de ±50 %% y vuelve al nivel anterior) en %d ficheros diarios: %s" % (len(ctx.spikes), ", ".join(sorted(ctx.spikes)[:4])))

    errors = list(ctx.errors)
    warnings = list(ctx.warnings)
    for r in ctx.regressions:
        if allow_regression:
            warnings.append(Alert("[regresión permitida] " + r))
        else:
            errors.append(r)
    return errors, warnings


def _check_split(name, docs, split, files, digests, ctx):
    """`<nombre>-root.json` + `<nombre>/<NNN>.json` (contrato §3), contra el DISCO: la raíz lista exactamente los trozos que hay, en orden, con su huella real y
    su número de símbolos (todos llenos menos el último); recompuestos son IGUALES al fichero entero. Si este no se publica
    (solo con c.MONOLITH_REQUIRED = False), tiene que ser porque no cabe, y el documento recompuesto cumple su esquema y pasa a ser `docs[nombre]`."""
    rroot, fmt = c.split_root_path(name), name + "_format"
    root = split.get(rroot)
    if rroot not in files or root is None:
        return                                                              # falta o ilegible: ya es error
    keys = (fmt, "total", "shards")
    fmt_v = lambda v, x: None if v == c.SPLIT_FORMAT and type(v) is int else "formato != %d" % c.SPLIT_FORMAT      # noqa: E731
    bad = "no es un objeto" if not isinstance(root, dict) else obj({
        fmt: fmt_v, "total": integer(0, c.SPLIT_ROWS * c.MAX_SPLIT_SHARDS),
        "shards": seq(obj({"path": text(20), "n": integer(1, c.SPLIT_ROWS), "bytes": integer(1, 10**9), "sha256": text(64, _SHA_RE)}),
                      c.MAX_SPLIT_SHARDS)})({k: root[k] for k in keys if k in root}, ctx)
    if bad:
        ctx.err("%s: %s" % (rroot, bad))
        return
    want = [c.split_shard_path(name, i) for i in range(len(root["shards"]))]
    disk = sorted(r for r, v in files.items() if v[0] == name + "_shard")
    if [s["path"] for s in root["shards"]] != want or disk != want:
        ctx.err("%s: los trozos listados no son los que hay en %s/" % (rroot, name))
        return
    parts = []
    shard_spec = obj({"schema": SCHEMA_V, fmt: fmt_v, "shard": integer(0, c.MAX_SPLIT_SHARDS - 1), "symbols": lambda v, x: None})
    for i, s in enumerate(root["shards"]):
        doc = split.get(s["path"])
        if doc is None:
            return                                                          # ilegible: ya es error
        bad = shard_spec(doc, ctx)
        if bad:
            ctx.err("%s: %s" % (s["path"], bad))
            return
        if digests[s["path"]] != {"bytes": s["bytes"], "sha256": s["sha256"]}:
            ctx.err("%s: la huella de %s no coincide con el trozo publicado" % (rroot, s["path"]))
        n = len(doc["symbols"]) if isinstance(doc["symbols"], (list, dict)) else -1
        if n != s["n"] or (i < len(root["shards"]) - 1 and n != c.SPLIT_ROWS):
            ctx.err("%s: %s no lleva los símbolos que dice la raíz" % (rroot, s["path"]))
        parts.append(doc)
    whole = c.join_split(name, root, parts)
    if whole is None:
        ctx.err("%s y sus trozos: no encajan (número de símbolos, repetidos u orden)" % rroot)
    elif name + ".json" in files:                                          # el entero ya pasa (o no) su esquema: basta con que sean iguales
        if docs.get(name) != whole:
            ctx.err("%s.json y sus trozos no dicen lo mismo" % name)
    elif not c.MONOLITH_REQUIRED:
        bad = SPECS[name](whole, ctx)
        if bad:
            ctx.err("%s y sus trozos: %s" % (rroot, bad))
            return
        if len(c.dumps(whole)) <= c.MAX_BYTES[name]:
            ctx.err("falta %s.json, que cabe en su tope: solo se puede omitir si no cabe" % name)
        docs[name] = whole


def _check_index(idx, ctx):
    if not isinstance(idx, dict) or not isinstance(idx.get("symbols"), list):
        return
    rows = {r.get("s"): r for r in idx["symbols"] if isinstance(r, dict)}
    if len(rows) != len(idx["symbols"]) or set(rows) != set(ctx.reg):
        ctx.err("index.json: los símbolos no coinciden con los del registro")
        return
    for s, r in rows.items():
        e = ctx.reg[s]
        for k in ("kind", "name", "currency", "unit", "tier"):
            if r.get(k) != e[k]:
                ctx.err("index.json: %s.%s distinto del registro" % (_line(s)[:15], k))
        if e["status"] != "active" and r.get("status") != e["status"]:
            ctx.err("index.json: %s tiene un estado distinto del fijado en el registro" % _line(s)[:15])
    # F5: `lists` publicado = EXACTAMENTE las listas que valida el registro del repo (completas, fuente https, fecha). Ni más, ni menos, ni cambiadas:
    # el index.json lo escribe el job `fetch`, que ejecuta código de terceros.
    if idx.get("lists") != c.index_lists(ctx.lists):
        ctx.err("index.json: lists no coincide con las listas validadas del registro")


def _check_health(h, ctx):
    if not isinstance(h, dict) or not isinstance(h.get("symbols"), dict):
        return
    extra = sorted(s for s in h["symbols"] if s not in ctx.reg)
    if extra:
        ctx.err("health.json: símbolos fuera del registro %s" % extra[:4])
    # AT-04: apartar unos pocos símbolos no puede tapar una rotura general (el generador ya no aparta por encima del tope; aquí se vuelve a exigir).
    n, lim = (h.get("counts") or {}).get("isolated", 0), c.isolate_limit(ctx.reg.values())
    if isinstance(n, int) and n > lim:
        ctx.err("health.json: %d símbolos apartados por datos inválidos (máx. %d): fallo generalizado, no se publica" % (n, lim))
    held = (h.get("counts") or {}).get("held", 0)
    if isinstance(n, int) and isinstance(held, int) and held and n + held > lim:
        ctx.regress("health.json: %d símbolos con un salto sin explicación y %d apartados (máx. %d en total): fallo generalizado, no se publica" % (held, n, lim))


def _health_alerts(h, ctx, latest_new=None):
    """Avisos del run. Solo son `alert` (Healthchecks /fail) los que merecen que el dueño se entere YA:
      (ii) quedan sin publicar más del UNPUBLISHED_ALERT_FRACTION de los símbolos activos del registro, o
      (iii) caída global de Yahoo (fallan la mayoría a la vez, o Yahoo limita con 429 y se abandona el run).
    (i) —fallo de fetch, de publish o del propio validador— ya hace fallar el job. Un símbolo suelto sin publicar (unit_mismatch, failed, suspect, un solo
    cold que falla...), el presupuesto de tiempo agotado o una cripto no listada son un ::warning:: en el log; el detalle está en health.json."""
    if not isinstance(h, dict):
        return
    run, counts = h.get("run") or {}, h.get("counts") or {}
    problems = h.get("problems") if isinstance(h.get("problems"), dict) else {}
    failed = problems.get("failed") if isinstance(problems.get("failed"), dict) else {}
    unit = problems.get("unit_mismatch") if isinstance(problems.get("unit_mismatch"), dict) else {}
    syms = h.get("symbols") if isinstance(h.get("symbols"), dict) else {}
    not_listed = sorted(s for s, v in syms.items() if isinstance(v, dict) and v.get("reason") == "not_listed")

    # (iii) caída global de Yahoo
    if run.get("yahoo_abandoned"):
        ctx.warn("Yahoo limitó (429) y se abandonó en este run; los símbolos pendientes siguen con sus datos anteriores", alert=True)
    if counts.get("outage"):
        ctx.warn("fallaron la mayoría de los símbolos a la vez (caída de Yahoo): datos anteriores conservados", alert=True)

    # (ii) demasiados símbolos activos sin publicar
    active = [s for s, e in ctx.reg.items() if e["status"] == "active"]
    latest_new = latest_new if latest_new is not None else {}
    unpub = sorted(s for s in active if s in failed or s in not_listed or (ctx.reg[s]["kind"] == "yahoo" and s not in latest_new))
    n_unpub = max(len(unpub), min(int(counts.get("failed") or 0), len(active)) if isinstance(counts.get("failed"), int) else 0)
    if active and n_unpub > UNPUBLISHED_ALERT_FRACTION * len(active):
        ctx.warn("%d de %d símbolos activos del registro sin publicar (más del %d %%): %s" % (
            n_unpub, len(active), round(UNPUBLISHED_ALERT_FRACTION * 100), ", ".join(unpub[:8])), alert=True)
    elif unpub:
        why = lambda s: failed.get(s) or ("not_listed" if s in not_listed else "sin datos")      # noqa: E731
        ctx.warn("%d símbolos sin publicar en este run (detalle en health.json): %s" % (len(unpub), ", ".join("%s (%s)" % (s, why(s)) for s in unpub[:8])))

    # (iv) datos viejos persistentes (aplazados run tras run, mercado sin barras nuevas): sin fallo ni `stale` nadie se enteraría. Los invalid/delisted
    # no cuentan: su aviso es el de la transición (una vez), y uno roto para siempre no puede dejar el check en rojo.
    pub = [s for s in active if ctx.reg[s]["kind"] == "yahoo" and s in latest_new
           and (syms.get(s) or {}).get("status") not in ("invalid", "delisted")]
    old = sorted(s for s in pub if latest_new[s].get("as_of") and (ctx.today - _parse_day(latest_new[s]["as_of"])).days
                 > (OLD_DATA_DAYS_LONG if s.endswith(LONG_HOLIDAY_SUFFIXES) else OLD_DATA_DAYS))
    if len(old) > OLD_DATA_ALERT_FRACTION * len(pub):
        ctx.warn("%d de %d símbolos activos publicados con datos de hace más de %d días: %s" % (
            len(old), len(pub), OLD_DATA_DAYS, ", ".join(old[:8])), alert=True)

    # (v) un símbolo se acaba de romper del todo: una vez, en la transición
    broken = problems.get("newly_broken") if isinstance(problems.get("newly_broken"), dict) else {}
    if broken:
        ctx.warn("%d símbolos pasan a no válidos en este run (aviso único): %s" % (
            len(broken), ", ".join("%s (%s)" % (s, w) for s, w in sorted(broken.items())[:8])), alert=True)

    # el resto: solo ::warning::
    if unit:
        ctx.warn("%d símbolos no publicados por divisa/unidad distinta de la del registro: %s" % (
            len(unit), ", ".join("%s (registro %s, Yahoo %s)" % (s, v.get("registro"), v.get("yahoo") or "sin divisa") for s, v in sorted(unit.items())[:8]
                                 if isinstance(v, dict))))
    if run.get("budget_exhausted"):
        ctx.warn("presupuesto de tiempo del run agotado: se saltó trabajo")
    suspect = problems.get("suspect") or []
    if suspect:
        ctx.warn("%d símbolos no publicados por tener demasiadas barras con cierre <= 0 o no finito (datos sospechosos): %s" % (
            len(suspect), ", ".join(str(s) for s in suspect[:8])))
    if not_listed:
        ctx.warn("criptos del registro que no aparecen en el lote de CoinGecko (dormant, not_listed): %s" % ", ".join(not_listed[:8]))
    invalid = problems.get("invalid_files") or {}
    if invalid:                                                                  # AT-04
        ctx.warn("%s símbolos apartados por datos inválidos, el resto se publica: %s" % (
            counts.get("isolated"), ", ".join("%s (%s)" % (r, a) for r, a in sorted(invalid.items())[:8])))
    held = problems.get("held") or {}
    if held:
        ctx.warn("%d símbolos RETENIDOS en lo publicado por un salto o reescalado que Yahoo no explica con un split; se sueltan solos si se confirma, o con "
                 "allow_regression tras comprobarlo: %s" % (len(held), ", ".join("%s (%s)" % (s, w) for s, w in sorted(held.items())[:8])), alert=True)
    rebased = problems.get("rebased") or []
    if rebased:
        ctx.warn("series bajadas enteras otra vez por rebase (split/ajuste): %s" % ", ".join(str(s) for s in rebased[:8]))


def _older_than(value, days, ctx):
    d = _parse_day(value) if isinstance(value, str) else None
    return d is not None and (ctx.today - d).days > days


def _crypto_alerts(doc, present, ctx):
    if not any(e["kind"] == "crypto" and e["status"] == "active" for e in ctx.reg.values()):
        return
    if not present:
        ctx.warn("sin crypto/latest.json en este run: la cripto ha desaparecido del sitio", alert=True)
    elif isinstance(doc, dict) and doc.get("stale"):
        ctx.warn("crypto/latest.json reutilizado del run anterior (CoinGecko no respondió; sin datos nuevos desde %s)" % _line(doc.get("stale_since"))[:10],
                 alert=_older_than(doc.get("stale_since"), CRYPTO_STALE_ALERT_DAYS, ctx))


def _macro_alerts(doc, ctx, expect_fred=False):
    """Tipos e IPC persistentemente sin refrescar (clave de FRED caducada, serie retirada). Un dato mensual publicado con su retraso normal no es `stale`."""
    if not isinstance(doc, dict):
        return
    if expect_fred and not (doc.get("rates") and doc.get("cpi")):
        ctx.warn("macro sin tipos o sin IPC: comprueba que el secreto FRED_API_KEY existe y es válido", alert=True)
    old = [str(r.get("series")) for r in doc.get("rates") or [] if isinstance(r, dict) and r.get("stale") and _older_than(r.get("stale_since"), MACRO_STALE_ALERT_DAYS, ctx)]
    meta = doc.get("cpi_meta") if isinstance(doc.get("cpi_meta"), dict) else {}
    if meta.get("stale"):
        since = meta.get("stale_since")
        # sin stale_since pero con datos: FRED responde y la última observación tiene ya más de CPI_STALE_DAYS (serie parada)
        if _older_than(since, MACRO_STALE_ALERT_DAYS, ctx) if since else bool(meta.get("last_date")):
            old.append("IPC")
    if old:
        ctx.warn("macro sin refrescar desde hace más de %d días (FRED): %s" % (MACRO_STALE_ALERT_DAYS, ", ".join(old[:8])), alert=True)


def _digests(site, files):
    """{ruta: {bytes, sha256}} de todos los ficheros del sitio (manifiestos incluidos), leídos UNA vez del disco."""
    out = {}
    for rel in files:
        with open(os.path.join(site, *rel.split("/")), "rb") as f:
            data = f.read()
        out[rel] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return out


def _data_files(files):
    """Ficheros de DATOS: todos menos los manifiestos (formato 1 y 2). Es lo que describen los dos formatos."""
    return {r for r, v in files.items() if v[0] not in c.MANIFEST_KINDS}


def _check_manifest(mf, files, digests, ctx):
    """Formato 1 (`manifest.json`): exactamente los ficheros de datos, con bytes y sha256 del disco."""
    if not isinstance(mf, dict) or not isinstance(mf.get("files"), dict):
        return
    want = _data_files(files)
    if set(mf["files"]) != want:
        miss, extra = sorted(want - set(mf["files"])), sorted(set(mf["files"]) - want)
        ctx.err("manifest.json no coincide con los ficheros del sitio (sin listar: %s; sobran: %s)" % (miss[:3], extra[:3]))
        return
    for rel, v in mf["files"].items():
        if digests[rel] != {"bytes": v.get("bytes"), "sha256": v.get("sha256")}:
            ctx.err("manifest.json: %s no coincide (bytes o sha256)" % _line(rel)[:80])
    if mf.get("total_bytes") != sum(digests[r]["bytes"] for r in want):
        ctx.err("manifest.json: total_bytes no coincide")


def _check_manifest_v2(root, shards, mf, files, digests, ctx):
    """Formato 2 (`manifest-root.json` + `s/<SYM>/manifest.json`), comprobado contra el DISCO (no contra el formato 1 ni regenerándolo con el código del
    generador): la raíz lista exactamente los ficheros globales y un trozo por cada símbolo con ficheros, con la huella real de cada trozo; cada trozo lista
    exactamente los ficheros de su símbolo con su huella real. Errores agregados (como mucho uno por regla) para no inundar el log a 3.000 símbolos."""
    if not isinstance(root, dict) or not isinstance(root.get("files"), dict) or not isinstance(root.get("symbols"), dict):
        return                                                              # falta (error aparte) o esquema inválido (ya es error)
    data = _data_files(files)
    hist = {r for r in data if files[r][0] == "crypto_hist"}
    want_glob = {r for r in data if files[r][1] is None and r not in hist}
    _check_hist_group(root, hist, files, digests, ctx)
    by_sym = {}
    for r in data:
        if files[r][1] is not None:
            by_sym.setdefault(files[r][1], set()).add(r)
    if set(root["files"]) != want_glob:
        ctx.err("manifest-root.json: los ficheros globales no coinciden con el sitio (sin listar: %s; sobran: %s)" % (
            sorted(want_glob - set(root["files"]))[:3], sorted(set(root["files"]) - want_glob)[:3]))
    else:
        bad = sorted(r for r, v in root["files"].items() if digests[r] != v)
        if bad:
            ctx.err("manifest-root.json: %d ficheros globales no coinciden (bytes o sha256): %s" % (len(bad), ", ".join(bad[:3])))
    if set(root["symbols"]) != set(by_sym):
        ctx.err("manifest-root.json: los símbolos no coinciden con los que tienen ficheros (sin listar: %s; sobran: %s)" % (
            sorted(set(by_sym) - set(root["symbols"]))[:3], sorted(set(root["symbols"]) - set(by_sym))[:3]))
    missing = sorted(s for s in by_sym if c.shard_path(s) not in files)
    orphan = sorted(s for (k, s, _y, _z) in files.values() if k == "manifest_shard" and s not in by_sym)
    if missing:
        ctx.err("%d símbolos con ficheros sin trozo de manifiesto (s/<SYM>/manifest.json): %s" % (len(missing), ", ".join(missing[:4])))
    if orphan:
        ctx.err("%d trozos de manifiesto de símbolos sin ficheros: %s" % (len(orphan), ", ".join(orphan[:4])))
    stale_root, wrong_sym, wrong_set, wrong_digest = [], [], [], []
    for sym, rels in sorted(by_sym.items()):
        srel = c.shard_path(sym)
        if srel not in files:
            continue
        if sym in root["symbols"] and digests[srel] != root["symbols"][sym]:
            stale_root.append(sym)
        sh = shards.get(sym)
        if sh is None:
            continue                                                        # trozo ilegible o con esquema inválido: ya es error
        if sh["s"] != sym:
            wrong_sym.append(sym)
        if set(sh["files"]) != rels:
            wrong_set.append(sym)
        elif any(digests[r] != v for r, v in sh["files"].items()):
            wrong_digest.append(sym)
    if stale_root:
        ctx.err("manifest-root.json: la huella de %d trozos no coincide con el trozo publicado: %s" % (len(stale_root), ", ".join(stale_root[:4])))
    if wrong_sym:
        ctx.err("%d trozos de manifiesto cuyo símbolo `s` no es el de su ruta: %s" % (len(wrong_sym), ", ".join(wrong_sym[:4])))
    if wrong_set:
        ctx.err("%d trozos de manifiesto que no listan exactamente los ficheros de su símbolo: %s" % (len(wrong_set), ", ".join(wrong_set[:4])))
    if wrong_digest:
        ctx.err("%d trozos de manifiesto con ficheros que no coinciden (bytes o sha256): %s" % (len(wrong_digest), ", ".join(wrong_digest[:4])))
    if root.get("total_bytes") != sum(digests[r]["bytes"] for r in data):
        ctx.err("manifest-root.json: total_bytes no coincide con los ficheros de datos")
    if isinstance(mf, dict) and root.get("generated_at") != mf.get("generated_at"):
        ctx.err("manifest-root.json: generated_at distinto del de manifest.json (los dos formatos deben ser del mismo run)")


def _check_hist_group(root, hist, files, digests, ctx):
    """IMPL2: con ficheros en crypto/h/, la raíz lleva `groups` = {"crypto/h": huella real de crypto/h-manifest.json} y ese trozo lista exactamente esos
    ficheros con su huella real; sin ellos, ni `groups` ni trozo."""
    groups = root.get("groups")
    has_shard = c.CRYPTO_HIST_SHARD in files
    if not hist:
        if groups or has_shard:
            ctx.err("manifest-root.json: grupo del historial cripto sin ficheros en crypto/h/")
        return
    if not has_shard or not isinstance(groups, dict) or set(groups) != {c.CRYPTO_HIST_GROUP}:
        ctx.err("manifest-root.json: falta el grupo %s o su trozo %s" % (c.CRYPTO_HIST_GROUP, c.CRYPTO_HIST_SHARD))
        return
    if digests[c.CRYPTO_HIST_SHARD] != groups[c.CRYPTO_HIST_GROUP]:
        ctx.err("manifest-root.json: la huella del grupo %s no coincide con su trozo" % c.CRYPTO_HIST_GROUP)
    try:
        sh = read_json(os.path.join(ctx.site, *c.CRYPTO_HIST_SHARD.split("/")))
    except (OSError, ValueError):
        return                                                              # ilegible: ya es error
    if not isinstance(sh, dict) or not isinstance(sh.get("files"), dict):
        return
    if set(sh["files"]) != hist:
        ctx.err("%s no lista exactamente los ficheros de crypto/h/" % c.CRYPTO_HIST_SHARD)
    elif any(digests[r] != v for r, v in sh["files"].items()):
        ctx.err("%s: ficheros que no coinciden (bytes o sha256)" % c.CRYPTO_HIST_SHARD)


def _check_headroom(files, n_registry, ctx):
    """Aviso (::warning::, no bloquea ni es /fail de Healthchecks) cuando un tope pasa de HEADROOM_WARN_FRACTION (50 %), y un segundo aviso desde
    HEADROOM_ALERT_FRACTION (80 %) con la regla de parada al 90 %. Pasarlo es un error aparte (scan_files / registro): aquí solo se avisa en la franja
    [50 %, 100 %]."""
    biggest = {}
    for kind, _s, _y, size in files.values():
        biggest[kind] = max(biggest.get(kind, 0), size)
    pairs = [("MAX_BYTES[%s]" % k, biggest[k], c.MAX_BYTES[k]) for k in sorted(biggest)]
    pairs += [("MAX_SITE_FILES", len(files), c.MAX_SITE_FILES), ("MAX_SITE_BYTES", sum(v[3] for v in files.values()), c.MAX_SITE_BYTES),
              ("MAX_REGISTRY_SYMBOLS", n_registry, c.MAX_REGISTRY_SYMBOLS)]
    hits = ["%s %d %% (%d de %d)" % (name, round(100 * val / cap), val, cap) for name, val, cap in pairs
            if c.HEADROOM_WARN_FRACTION * cap <= val <= cap]
    if hits:
        extra = ""
        if any(h.startswith("MAX_BYTES[manifest] ") for h in hits):
            extra = ("; manifest.json (formato 1) crece ~1,3 KB por símbolo: el cliente debería pasar a manifest-root.json + s/<SYM>/manifest.json "
                     "(formato 2, contrato §3) antes de que llegue al tope; site_download.py tampoco puede bajarlo por encima")
        ctx.warn("topes por encima del %d %% (aviso, no bloquea): %s%s" % (round(100 * c.HEADROOM_WARN_FRACTION), "; ".join(hits), extra))
    # ESCALA_V2 (bloque 3): aviso aparte al 80 % y regla de parada al 90 % (no se amplía el registro sin una decisión nueva del dueño). Sigue sin bloquear.
    high = [(name, val, cap) for name, val, cap in pairs if c.HEADROOM_ALERT_FRACTION * cap <= val <= cap]
    if high:
        stop = [name for name, val, cap in high if val >= c.HEADROOM_STOP_FRACTION * cap]
        ctx.warn("topes por encima del %d %%: NO ampliar el registro sin decisión del dueño (parada al %d %%)%s: %s" % (
            round(100 * c.HEADROOM_ALERT_FRACTION), round(100 * c.HEADROOM_STOP_FRACTION),
            "; PARADA ya alcanzada en %s" % ", ".join(stop) if stop else "",
            "; ".join("%s %d %% (%d de %d)" % (name, round(100 * val / cap), val, cap) for name, val, cap in high)))


def _latest_vs_daily(lat, last_bar):
    """None, o el motivo si latest.json no es la última barra diaria (fecha, cierre)."""
    d, cl = last_bar
    return "no coincide con la última barra diaria" if lat["as_of"] != d.isoformat() or abs(lat["price"] - cl) > 1e-6 * cl else None


def _check_symbols(files, latest_new, daily_last, ctx):
    syms = {s for (_k, s, _y, _sz) in files.values() if s}
    for s in sorted(syms):
        has_daily = any(k == "daily" and sym == s for (k, sym, _y, _sz) in files.values())
        if s in latest_new and not has_daily:
            ctx.err("s/%s: latest.json sin histórico diario" % _line(s)[:15])
        if s in latest_new and s in daily_last:
            why = _latest_vs_daily(latest_new[s], daily_last[s])
            if why:
                ctx.err("s/%s: latest.json %s" % (_line(s)[:15], why))
        if s not in latest_new and has_daily and ctx.reg[s]["status"] == "active":
            ctx.warn("s/%s: histórico sin latest.json (símbolo caducado)" % _line(s)[:15])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--site", default="site/v2")
    ap.add_argument("--registry", default="registry.json")
    ap.add_argument("--prev", default=None, help="carpeta v2 del sitio publicado anteriormente (opcional)")
    ap.add_argument("--alerts-out", default=None, help="fichero donde escribir, en UNA línea, los avisos que merecen que el dueño se entere")
    ap.add_argument("--today", default=None, help=argparse.SUPPRESS)          # solo para los tests: fecha de «hoy» (YYYY-MM-DD)
    a = ap.parse_args(argv)
    try:
        registry, lists = c.load_registry_doc(a.registry)
    except c.RegistryError as e:
        print("::error::registro inválido: %s" % _line(e)[:300])
        return 1
    truthy = ("1", "true", "yes", "on")
    try:
        errors, warnings = check_site(
            a.site, registry, a.prev, today=dt.date.fromisoformat(a.today) if a.today else None,
            allow_regression=os.environ.get("SANITY_ALLOW_REGRESSION", "").lower() in truthy,
            expect_prev=os.environ.get("EXPECT_PREV", "").lower() in truthy, lists=lists,
            expect_fred=os.environ.get("EXPECT_FRED", "").lower() in truthy)
    except Exception as e:                                                       # noqa: BLE001 - sitio con tipos inesperados = no publicable
        print("::error::sitio malformado: %s" % _line(type(e).__name__))
        return 1
    alerts = [w for w in warnings if isinstance(w, Alert)]
    for w in warnings:
        print("::warning::" + _line(w))
    if a.alerts_out:
        try:
            with open(a.alerts_out, "w", encoding="utf-8") as f:
                f.write(" | ".join(_line(w) for w in alerts)[:900])
        except OSError as e:
            print("::warning::no se pudo escribir %s (%s)" % (_line(a.alerts_out)[:80], _line(type(e).__name__)))
    for e in errors[:MAX_ERRORS_SHOWN]:
        print("::error::" + _line(e))
    if errors:
        print("Sanity-check v2 FALLIDO (%d errores%s): no se publica." % (len(errors), "" if len(errors) <= MAX_ERRORS_SHOWN else ", se muestran %d" % MAX_ERRORS_SHOWN))
        return 1
    print("OK v2: %d ficheros, %d avisos%s" % (sum(len(fs) for _r, _d, fs in os.walk(a.site)), len(warnings),
                                              "" if a.prev else " (sin comparación con sitio anterior)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
