#!/usr/bin/env python3
"""
Comprobación de sanidad del feed (data.json + meta.json) ANTES de publicarlo.

Solo usa la biblioteca estándar, a propósito: se ejecuta en el job `publish` (el único con permiso de
escritura), que no instala dependencias de terceros. El job `fetch` sí las instala (yfinance y sus
transitivas), así que su salida se trata como no fiable y se valida aquí, con este script sacado
del propio repositorio (checkout de `scripts/` en `publish`), no del artifact.

Dos tipos de reglas:
  * ABSOLUTAS: el estado del feed por sí solo (suficientes símbolos, histórico, precios, tamaño...).
  * DE REGRESIÓN: comparan con el feed publicado anteriormente (rama `data`). Si no hay feed
    anterior (primer run, rama borrada, descarga fallida) solo se aplican las absolutas.

Uso:
    python3 scripts/sanity_check.py --data data.json --meta meta.json [--prev prev.json]

Variables de entorno opcionales:
    FRED_KEY_SET=true             la clave de FRED está configurada: se exigen tipos e IPC.
    EXPECT_PREV=true              la rama `data` existe: si el feed anterior no se pudo bajar o leer, NO se
                                  trata como primer run (bloquea; con SANITY_ALLOW_REGRESSION=true avisa con Alert).
    SANITY_ALLOW_REGRESSION=true  las reglas de REGRESIÓN pasan a ser avisos (para cambios
                                  intencionados del universo de símbolos; las absolutas siguen
                                  bloqueando). Se activa con la entrada `allow_regression` del
                                  workflow_dispatch.

Código de salida: 0 = publicable, 1 = no publicar.
"""
import argparse
import datetime as dt
import html
import json
import math
import os
import re
import statistics
import sys

import splits                                             # solo biblioteca estándar, del propio repo

class Alert(str):
    """Aviso que merece que el dueño se entere (el feed se publica, pero con datos degradados que alguien debe corregir):
    el workflow lo manda a Healthchecks como /fail con el texto. Es un `str` normal: el resto del código y los tests no lo notan.
    Los avisos que no son Alert (un tropiezo puntual de Yahoo, información) solo quedan en el log."""


class Info(str):
    """Aviso informativo: el feed se publica con un dato de respaldo que es bueno, pero conviene que quede constancia fuera del log de
    Actions. El workflow lo manda a Healthchecks como /log (no cambia el estado del check, no manda correo). Tampoco es un Alert."""


# Listas de filas con `symbol`; solo las cuatro primeras y `funds` llevan histórico.
SYMBOL_LISTS = ("indices", "stocks", "funds", "commodities", "forex", "heatmap", "sector_heatmap")
HISTORY_LISTS = ("indices", "stocks", "funds", "commodities", "forex")

MIN_DATA_BYTES = 3_000_000       # el feed real ronda los 10 MB: por debajo de 3 MB algo se ha perdido
MAX_DATA_BYTES = 18_000_000      # jsDelivr no sirve ficheros de GitHub > 20 MB
MIN_RATIO_VS_PREV = 0.6          # el feed nuevo debe pesar >= 60 % del anterior
MAX_HISTORY_LOSS = 0.10          # tolerancia de acortamiento del histórico de un símbolo
MIN_HIST_BARS_TO_COMPARE = 250   # solo se compara el histórico de símbolos con >250 barras antes
MIN_MEDIAN_STOCK_BARS = 250      # mediana de barras del histórico de las acciones
MAX_HISTORY_AGE_DAYS = 6         # antigüedad máxima de la última barra (cubre fin de semana + festivo)
MIN_FRESH_FRACTION = 0.5         # "mayoría": al menos la mitad de los símbolos con barra reciente
STALE_REUSE_WARN_DAYS = 7        # aviso si tipos/IPC reutilizados llevan tanto sin refrescarse
MAX_STALE_ROWS_FRACTION = 0.3    # más de este % de una lista con precio antiguo (stale) = Yahoo roto, no se publica
PROFILE_WARN_DAYS = 7            # aviso si los fundamentales de las acciones llevan tanto sin refrescarse
VALUATION_TABLE_MIN_FRACTION = 0.6  # tabla de valoración / perfiles frescos, y perfiles frescos / acciones (D-03)
STALE_ALERT_DAYS = 2             # una fila con precio antiguo desde hace tanto ya no es un tropiezo puntual de Yahoo: se avisa al dueño
STALE_ALERT_FRACTION = 0.2       # ...o si una lista entera (>= 20 %) lleva precio antiguo hoy
PROFILE_COVERAGE_DROP = 0.6      # aviso si el nº de acciones con perfil cae por debajo de este % del feed anterior
# Series (BE-05). Una barra con fecha a más de «mañana» (huso horario) es imposible; antes de 1900 no hay datos de Yahoo.
MAX_FUTURE_DAYS = 1
MIN_BAR_DATE = dt.date(1900, 1, 1)
MAX_UNORDERED_SYMBOLS = 2        # fechas repetidas/desordenadas: hasta 2 símbolos solo avisan (un tropiezo de Yahoo); más, bloquea
# Salto de nivel respecto al feed anterior: un cambio de unidad (GBp<->GBP, x100) o un reescalado cae muy fuera de cualquier
# movimiento real entre dos runs. Un split (10:1) también lo dispara: solo pasa si row_continuity lo confirma con las series
# (splits.py). Sin explicación, el generador retiene ese símbolo; lo que llegue aquí es REGRESIÓN y se desbloquea a mano con allow_regression.
MAX_PRICE_JUMP = 5.0
# Divisas cotizadas en subunidad (copia a propósito de fetch_market_data.PRICE_UNIT_DIVISORS: este script es solo-stdlib; un test las compara).
SUBUNIT_CURRENCIES = frozenset({"GBp", "GBX", "ZAc", "ILA"})

# Límites de plausibilidad de los campos de perfil de las acciones (más holgados que los del parser: aquí solo se
# atrapa un fetch roto o manipulado, no un dato raro de Yahoo). El job `publish` no se fía de la salida de `fetch`.
PROFILE_NUM_BOUNDS = {
    "market_cap": (0, 1e15), "enterprise_value": (-1e15, 1e15), "employees": (0, 5e6),
    "pe_trailing": (0, 1e4), "pe_forward": (0, 1e4), "ev_ebitda": (0, 1e4),
    "profit_margin": (-5000, 500), "operating_margin": (-5000, 500), "beta": (-20, 20), "insiders_pct": (0, 100),
    "dividend_yield": (0, 30), "dividend_rate": (0, 1e5), "dividend_5y_avg": (0, 30),
    "ebitda": (-1e15, 1e15), "quarterly_earnings_growth": (-1000, 10000), "total_cash": (0, 1e15), "total_debt": (0, 1e15),
    # campos del veredicto (todos opcionales)
    "market_cap_usd": (0, 1e15), "peg": (0, 1e4), "ps": (0, 1e4), "pb": (0, 1e4), "ev_revenue": (0, 1e4),
    "gross_margin": (-5000, 500), "revenue_growth": (-100, 10000), "roe": (-3000, 3000), "free_cashflow": (-1e15, 1e15),
    "target_mean": (0, 1e8), "analyst_count": (0, 500), "recommendation_mean": (1, 5), "fcf_yield": (-100, 100),
}


def _rows(d, key):
    """Filas (dict) de una lista del feed; ignora basura de otro tipo."""
    v = d.get(key, []) if isinstance(d, dict) else []
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _hist(x):
    h = x.get("history")
    return [b for b in h if isinstance(b, dict)] if isinstance(h, list) else []


def _with_hist(d, key):
    return sum(1 for x in _rows(d, key) if _hist(x))


def _last_date(x):
    """Fecha (date) de la barra más reciente de un símbolo, o None."""
    best = None
    for b in _hist(x):
        try:
            v = dt.date.fromisoformat(str(b.get("date", ""))[:10])
        except ValueError:
            continue
        if best is None or v > best:
            best = v
    return best


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _bar_date(b):
    """Fecha (date) de una barra: solo 'YYYY-MM-DD' en texto. None si falta, no es texto o no es una fecha real."""
    raw = b.get("date")
    if not (isinstance(raw, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw)):
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        return None


def _series_problems(x, today, allow_non_positive=False):
    """Revisa el histórico de un símbolo barra a barra. Devuelve (close_malo, fecha_mala, fecha_futura, desordenado).
    `close` debe ser un número finito y > 0 (en materias primas basta con finito: los futuros pueden cotizar negativo,
    el WTI cerró en -37,63 el 2020-04-20). Las fechas deben ser ISO, razonables y estrictamente crecientes."""
    bad_close = bad_date = future = unordered = False
    limit = today + dt.timedelta(days=MAX_FUTURE_DAYS)
    last = None
    for b in _hist(x):
        c = b.get("close")
        if not _num(c) or not math.isfinite(c) or (c <= 0 and not allow_non_positive):
            bad_close = True
        v = _bar_date(b)
        if v is None or v < MIN_BAR_DATE:
            bad_date = True
            continue
        if v > limit:
            future = True
        if last is not None and v <= last:
            unordered = True
        last = v
    return bad_close, bad_date, future, unordered


def _last_close(x):
    """Cierre de la barra más reciente (por fecha) con fecha legible y close finito > 0, o None."""
    best = None
    for b in _hist(x):
        v, c = _bar_date(b), b.get("close")
        if v is not None and _num(c) and math.isfinite(c) and c > 0 and (best is None or v > best[0]):
            best = (v, c)
    return best[1] if best else None


def _jumped(new, old):
    """True si el nivel cambió más de MAX_PRICE_JUMP veces (arriba o abajo). Con algún valor no utilizable no opina."""
    if not (_num(new) and _num(old) and math.isfinite(new) and math.isfinite(old) and new > 0 and old > 0):
        return False
    r = new / old
    return r > MAX_PRICE_JUMP or r < 1.0 / MAX_PRICE_JUMP


def _closes(x):
    """{fecha: cierre} del histórico de una fila, solo barras utilizables."""
    return {b["date"]: b["close"] for b in _hist(x) if _bar_date(b) and _num(b.get("close")) and math.isfinite(b["close"]) and b["close"] > 0}


def row_continuity(new, old, cands):
    """Salto de nivel de UN símbolo contra su fila publicada (`cands`: [[fecha, ratio]] candidatos): ("jump" | "split" | None, splits que lo explican). La usan check() y, antes de publicar,
    el generador (fetch_market_data.hold_jumps): una sola copia de la regla. El split corrige la comparación solo si splits.explain lo confirma."""
    a, b, used = _closes(old), _closes(new), []
    if cands:
        used = splits.explain(a, b, cands, [v for v in new.get("sparkline") or [] if _num(v)] or [v for v in [new.get("price")] if _num(v)])
        if not used and splits.pending(a, b, cands):
            return "split", []
    f = splits.factor(used, max(a)) if used else 1
    for n, o in ((new.get("price"), old.get("price")), (_last_close(new), _last_close(old))):
        if _jumped(n * f if _num(n) else n, o):
            return "jump", used
    return None, used


def _bad_price_unit(x):
    """`currency` / `price_unit_divisor` (BE-01): si una fila trae alguno, deben venir los dos y ser coherentes
    (100 para las divisas en subunidad, 1 para el resto). Su ausencia no se exige (filas arrastradas de feeds anteriores)."""
    if "currency" not in x and "price_unit_divisor" not in x:
        return False
    cur, div = x.get("currency"), x.get("price_unit_divisor")
    if not (isinstance(cur, str) and re.fullmatch(r"[A-Za-z]{3,4}", cur)):
        return True
    return not (type(div) is int and div == (100 if cur in SUBUNIT_CURRENCIES else 1))


# ---------------------------------------------------------------------------------------------------------------------------
# Esquema del feed (BE-07). El job `fetch` ejecuta dependencias de terceros: un paquete comprometido podría fabricar un data.json que
# pase las reglas numéricas de arriba y añada claves o textos nuevos (HTML, blobs) que el dashboard acabase pintando. Por eso, además de
# los números, se valida la FORMA: lista blanca de claves por sección, regex por tipo de string, tope de longitud por campo y nada que
# parezca marcado. Todo lo que no esté aquí bloquea la publicación; si el backend añade un campo, se añade también aquí (y su test).
# ---------------------------------------------------------------------------------------------------------------------------
_PRICE_ROW = frozenset({"symbol", "name", "price", "change_pct", "change_pct_7d", "volume_ratio", "sparkline", "currency",
                        "price_unit_divisor", "as_of", "region", "stale", "stale_since"})
_HISTORY_ROW = frozenset({"history", "intraday", "history_stale", "intraday_tz"})
_STOCK_EXTRA = frozenset({
    "sector", "industry", "employees", "market_cap", "enterprise_value", "cap_currency", "pe_trailing", "pe_forward", "ev_ebitda",
    "profit_margin", "operating_margin", "beta", "insiders_pct", "dividend_yield", "dividend_rate", "dividend_5y_avg", "ebitda",
    "quarterly_earnings_growth", "total_cash", "total_debt", "financial_currency", "peg", "ps", "pb", "ev_revenue", "gross_margin",
    "revenue_growth", "roe", "free_cashflow", "target_mean", "analyst_count", "recommendation_mean", "market_cap_usd", "fcf_yield",
    "profile_as_of"})
_FACTS_KEYS = frozenset({
    "class_launch_date", "class_inception_date", "fund_launch_date", "class_aum", "fund_aum", "benchmark", "management_company",
    "morningstar_category", "ongoing_charges_pct", "management_fee_pct", "performance_fee_pct", "initial_charge_pct", "base_currency",
    "share_class_currency", "use_of_income", "structure", "methodology", "holdings", "domicile"})
_ANALYTICS_KEYS = frozenset({"annual_returns", "period_returns", "volatility"})
_NEWS_KEYS = frozenset({"title", "link", "source", "published"})
_STALE = frozenset({"stale", "stale_since"})

# (lista, claves permitidas en sus filas). `facts` y `analytics` las lleva `funds`.
_LIST_SCHEMA = {
    "indices": _PRICE_ROW | _HISTORY_ROW,
    "stocks": _PRICE_ROW | _HISTORY_ROW | _STOCK_EXTRA,
    "funds": _PRICE_ROW | _HISTORY_ROW | {"facts", "analytics"},
    "commodities": _PRICE_ROW | _HISTORY_ROW,
    "forex": _PRICE_ROW | _HISTORY_ROW,
    "heatmap": _PRICE_ROW,
    "sector_heatmap": _PRICE_ROW,
    "rates": frozenset({"series", "name", "value", "prev", "date"}) | _STALE,
    "cpi": frozenset({"date", "value"}),
}
_TOP_KEYS = frozenset(set(_LIST_SCHEMA) | {"generated_at", "cpi_meta", "news", "benchmarks", "market_mood", "staking", "fx_usd", "health"})
_BAR_KEYS = frozenset({"date", "close", "open", "high", "low", "volume"})
_DICT_SCHEMA = {   # secciones de un solo objeto: ruta -> claves permitidas
    "cpi_meta": frozenset({"source", "series", "last_date", "stale", "reused_from_previous", "stale_since"}),
    "news": frozenset({"general", "positions"}),
    "benchmarks": frozenset({"sp500", "msci_world"}),
    "market_mood": frozenset({"vix", "vix_50ma", "crypto_fear_greed", "stock_fear_greed", "market_momentum", "put_call",
                              "junk_bond_demand", "safe_haven_demand", "altcoin_season"}),
    "market_mood.vix": frozenset({"value", "change_pct"}) | _STALE,
    "market_mood.vix_50ma": frozenset({"value"}) | _STALE,
    "market_mood.crypto_fear_greed": frozenset({"value", "classification", "timestamp"}) | _STALE,
    "market_mood.stock_fear_greed": frozenset({"value", "rating", "as_of"}) | _STALE,
    "market_mood.market_momentum": frozenset({"value", "rating", "as_of"}) | _STALE,
    "market_mood.junk_bond_demand": frozenset({"value", "rating", "as_of"}) | _STALE,
    "market_mood.safe_haven_demand": frozenset({"value", "rating", "as_of"}) | _STALE,
    "market_mood.put_call": frozenset({"value", "rating", "ratio", "as_of"}) | _STALE,
    "market_mood.altcoin_season": frozenset({"value", "outperforming", "total", "window_days", "btc_change_pct", "source"}) | _STALE,
    "staking": frozenset({"eth_lido"}),
    "staking.eth_lido": frozenset({"apr", "apr_sma7", "as_of", "source"}) | _STALE,
    "health": frozenset({"stale_symbols", "history_reused", "profiles", "fx_stale", "budget_exhausted",
                         "held", "splits"}),              # opcionales: símbolos retenidos por un salto y splits aplicados
    "health.profiles": frozenset({"stocks", "with_data", "fresh", "reused", "valuation_table", "valuation_table_nocap",
                                    "valuation_from_info", "valuation_currency_mismatch", "valuation_currency_unknown",
                                    "oldest_days", "older_than_7d"}),
}
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9.^=\-]{1,15}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TZ_RE = re.compile(r"^(?:UTC|[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+){1,2})$")
_TAGLIKE_RE = re.compile(r"<\s*[/!?]?\s*[A-Za-z]")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
MAX_STR_LEN = 200                # tope por defecto de un string del feed (nombres, sectores, fichas...)
_MAX_STR_LEN = {"link": 1000, "title": 300}
_SYMBOL_FIELDS = frozenset({"symbol", "proxy_symbol"})


def _text_problem(key, v):
    """Motivo por el que un string del feed no es admisible, o None. Sin marcado (ni siquiera tras des-escapar entidades), sin
    caracteres de control y con tope de longitud por campo."""
    if len(v) > _MAX_STR_LEN.get(key, MAX_STR_LEN):
        return "demasiado largo (%d)" % len(v)
    if _CONTROL_RE.search(v):
        return "caracteres de control"
    if _TAGLIKE_RE.search(v) or _TAGLIKE_RE.search(html.unescape(v)):
        return "contiene marcado"
    return None


def _schema_problems(d):
    """Lista de textos (uno por defecto, sin repetir) con lo que sobra o está mal formado en el feed: claves fuera de la lista blanca,
    strings con marcado/control/longitud excesiva y campos con formato fijo (símbolo, ISIN, enlace) inválidos."""
    out, seen = [], set()

    def add(msg):
        if msg not in seen:
            seen.add(msg)
            out.append(msg)

    def keys(obj, allowed, where):
        if not isinstance(obj, dict):
            return
        extra = sorted(str(k) for k in obj if k not in allowed)
        if extra:
            add("clave(s) no permitida(s) en %s: %s" % (where, extra[:4]))

    def text(key, v, where):
        why = _text_problem(key, v)
        if why:
            add("%s.%s: %s" % (where, key, why))
        elif key in ("as_of", "stale_since") and not _DATE_RE.match(v):
            add("%s.%s no es una fecha YYYY-MM-DD" % (where, key))
        elif key == "intraday_tz" and not _TZ_RE.match(v):
            add("%s.intraday_tz no es una zona horaria IANA" % where)
        elif key in _SYMBOL_FIELDS and not _SYMBOL_RE.match(v):
            add("%s.%s con formato de símbolo inválido" % (where, key))
        elif key == "link" and not v.lower().startswith(("http://", "https://")):
            add("%s.link no es http(s)" % where)

    def scan(obj, where, depth=0):
        """Todos los strings del subárbol (claves incluidas): no hay campo del feed que pueda llevar marcado."""
        if depth > 8:
            add("%s: anidamiento excesivo" % where)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                if not isinstance(k, str) or _text_problem("key", k):
                    add("%s: clave ilegible o con marcado" % where)
                elif isinstance(v, str):
                    text(k, v, where)
                else:
                    scan(v, where, depth + 1)
        elif isinstance(obj, list):
            for v in obj:
                if isinstance(v, str):
                    text("item", v, where)
                elif isinstance(v, (dict, list)):
                    scan(v, where, depth + 1)

    keys(d, _TOP_KEYS, "raíz")
    for name, allowed in _LIST_SCHEMA.items():
        for row in _rows(d, name):
            keys(row, allowed, name)
            for b in (row.get("history") if isinstance(row.get("history"), list) else []):
                keys(b, _BAR_KEYS, "%s.history" % name)
            for b in (row.get("intraday") if isinstance(row.get("intraday"), list) else []):
                keys(b, frozenset({"time", "close"}), "%s.intraday" % name)
            if isinstance(row.get("facts"), dict):
                keys(row["facts"], _FACTS_KEYS, "%s.facts" % name)
            an = row.get("analytics")
            if isinstance(an, dict):
                keys(an, _ANALYTICS_KEYS, "%s.analytics" % name)
                keys(an.get("period_returns"), frozenset({"ytd", "1y", "2y", "3y", "5y", "10y"}), "%s.analytics.period_returns" % name)
                keys(an.get("volatility"), frozenset({"12m", "3y", "5y"}), "%s.analytics.volatility" % name)
                ar = an.get("annual_returns")
                if isinstance(ar, dict) and any(not re.fullmatch(r"\d{4}", str(k)) for k in ar):
                    add("%s.analytics.annual_returns con claves que no son años" % name)
    for path, allowed in _DICT_SCHEMA.items():
        node = d
        for part in path.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        keys(node, allowed, path)
    news = d.get("news") if isinstance(d.get("news"), dict) else {}
    for k in ("general", "positions"):
        for n in (news.get(k) if isinstance(news.get(k), list) else []):
            keys(n, _NEWS_KEYS | ({"symbol", "asset_name"} if k == "positions" else frozenset()), "news.%s" % k)
    for k in ("sp500", "msci_world"):
        for b in ((d.get("benchmarks") or {}).get(k) if isinstance(d.get("benchmarks"), dict) else None) or []:
            keys(b, frozenset({"date", "close"}), "benchmarks.%s" % k)
    fx = d.get("fx_usd")
    if isinstance(fx, dict) and any(not re.fullmatch(r"[A-Z]{3}", str(k)) for k in fx):
        add("fx_usd con claves que no son divisas")
    # Strings: solo los de las secciones de texto (no las series numéricas, que son decenas de miles de barras sin texto libre).
    for name in list(_LIST_SCHEMA) + ["cpi_meta", "news", "market_mood", "staking", "health"]:
        node = d.get(name)
        if isinstance(node, list):
            for row in node:
                if isinstance(row, dict):
                    scan({k: v for k, v in row.items() if k not in ("history", "intraday", "sparkline")}, name)
        elif isinstance(node, (dict, list)):
            scan(node, name)
    if isinstance(d.get("generated_at"), str):
        text("generated_at", d["generated_at"], "raíz")
    return out


def _profile_counts(d):
    """(acciones, frescos, reutilizados, con tabla) de `health.profiles`, o None si falta alguno o no es un entero (bool no cuenta)."""
    h = d.get("health") if isinstance(d, dict) and isinstance(d.get("health"), dict) else {}
    p = h.get("profiles") if isinstance(h.get("profiles"), dict) else {}
    vals = tuple(p.get(k) for k in ("stocks", "fresh", "reused", "valuation_table"))
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in vals):
        return None
    return vals


def _table_low(stocks, fresh, table):
    """La tabla cubre menos del 60 % de los perfiles frescos (sin perfiles frescos tampoco hay tabla: cuenta como baja)."""
    return table < VALUATION_TABLE_MIN_FRACTION * fresh if fresh else stocks > 0


def _valuation_table_warning(d, prev):
    """Aviso de la tabla de valoración (D-03) o None. Dice lo medido (tabla en N de M acciones; F frescos, R reutilizados, S sin datos)
    sin suponer la causa. El umbral de la tabla se mide sobre los perfiles FRESCOS (los únicos para los que se pide).
      * faltan perfiles frescos (< 60 % de las acciones)          -> Alert (correo): lo publicado es en parte del feed anterior;
      * perfiles frescos bien, tabla < 60 % de ellos, 2.º run seguido -> Alert (correo);
      * perfiles frescos bien, tabla < 60 % de ellos, 1.er run       -> Info (/log): lo publicado son las cifras frescas de `info`.
    Con menos de 5 acciones, o un feed sin los recuentos (anterior a este cambio), no se juzga."""
    h = d.get("health") if isinstance(d.get("health"), dict) else {}
    hp = h.get("profiles") if isinstance(h.get("profiles"), dict) else None
    counts = _profile_counts(d)
    if counts is None:
        if isinstance(hp, dict) and "valuation_table" in hp:
            return "health.profiles sin recuentos de perfiles frescos/reutilizados válidos: no se juzga la tabla de valoración"
        return None
    stocks, fresh, reused, table = counts
    # D-01c: `valuation_table` cuenta también las tablas sin capitalización (cifras de la tabla + cap de info: SÍ se usan). El desglose
    # `valuation_table_nocap` es opcional (feeds anteriores no lo traen); si está y no es un entero entre 0 y `valuation_table`, el
    # recuento no es fiable y no se juzga.
    nocap = hp.get("valuation_table_nocap", 0) if "valuation_table_nocap" in hp else 0
    if not (isinstance(nocap, int) and not isinstance(nocap, bool) and 0 <= nocap <= table):
        return "health.profiles.valuation_table_nocap no válido: no se juzga la tabla de valoración"
    # FIXES_VALORACION_DESDE_INFO: de dónde sale la valoración (opcionales: feeds anteriores no los traen). Enteros entre 0 y los perfiles
    # frescos; info + ADR no pueden pasar de los frescos y los de divisa desconocida son parte de los de info. Si no, no se juzga.
    src = {k: hp.get(k, 0) for k in ("valuation_from_info", "valuation_currency_mismatch", "valuation_currency_unknown")}
    for k, v in src.items():
        if not (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= fresh):
            return "health.profiles.%s no válido: no se juzga la tabla de valoración" % k
    if src["valuation_from_info"] + src["valuation_currency_mismatch"] > fresh or src["valuation_currency_unknown"] > src["valuation_from_info"]:
        return ("health.profiles.valuation_from_info / valuation_currency_mismatch / valuation_currency_unknown no válidos (no cuadran con "
                "los perfiles frescos): no se juzga la tabla de valoración")
    if stocks < 5:
        return None
    measured = ("tabla de valoración en %d de %d acciones (perfiles: %d frescos, %d reutilizados del feed anterior, %d sin datos)"
                % (table, stocks, fresh, reused, max(0, stocks - fresh - reused)))
    if nocap:
        measured += "; %d de ellas sin cap en la tabla (cap de info)" % nocap
    if src["valuation_from_info"] or src["valuation_currency_mismatch"]:
        measured += ("; valoración desde info en %d (sin divisa: %d), %d ADR con monedas distintas"
                     % (src["valuation_from_info"], src["valuation_currency_unknown"], src["valuation_currency_mismatch"]))
    if fresh < VALUATION_TABLE_MIN_FRACTION * stocks:
        return Alert("faltan perfiles frescos de Yahoo (info): " + measured)
    if not _table_low(stocks, fresh, table):
        return None
    pc = _profile_counts(prev) if isinstance(prev, dict) else None
    if pc is not None and pc[0] >= 5 and _table_low(pc[0], pc[1], pc[3]):
        return Alert("%s; 2 runs seguidos por debajo del %d %% (el anterior: %d de %d)"
                     % (measured, int(VALUATION_TABLE_MIN_FRACTION * 100), pc[3], pc[1]))
    return Info("%s; se publican las cifras frescas de info (correo si se repite en el siguiente run)" % measured)


def check(d, m, prev=None, *, data_bytes, prev_bytes=0, fred_key_set=False, today=None,
          allow_regression=False, expect_prev=False, expect_fred=False):
    """Devuelve (errores, avisos): listas de textos de una línea. Sin errores = publicable."""
    errors, warnings = [], []
    today = today or dt.datetime.now(dt.timezone.utc).date()
    # Los fallos de regresión van a `reg` y, según allow_regression, se tratan como error o aviso.
    reg = []

    # ------------------------------------------------------------------ reglas ABSOLUTAS
    def need(cond, msg):
        if not cond:
            errors.append(msg)

    need(len(_rows(d, "indices")) >= 5, "pocos índices")
    need(len(_rows(d, "stocks")) >= 10, "pocas acciones")
    for k in ("indices", "stocks"):
        need(_with_hist(d, k) >= 0.7 * len(_rows(d, k)),
             "la mayoría de %s no tiene histórico (¿Yahoo limitando?) (%d/%d)" % (k, _with_hist(d, k), len(_rows(d, k))))
    # funds/commodities/forex también: antes nadie miraba si venían sin histórico.
    for k in ("funds", "commodities", "forex"):
        need(_with_hist(d, k) >= 0.7 * len(_rows(d, k)),
             "la mayoría de %s no tiene histórico (%d/%d)" % (k, _with_hist(d, k), len(_rows(d, k))))

    stocks = _rows(d, "stocks")
    priced = sum(1 for x in stocks if x.get("price") is not None)
    need(priced >= 0.7 * len(stocks), "la mayoría de las acciones no tiene precio (%d/%d)" % (priced, len(stocks)))
    bm = d.get("benchmarks", {}) if isinstance(d.get("benchmarks", {}), dict) else {}
    need(len(bm.get("sp500", []) or []) >= 30, "benchmark S&P 500 demasiado corto")
    need(len(_rows(d, "commodities")) >= 3 and len(_rows(d, "forex")) >= 3, "materias primas/divisas demasiado pequeñas")

    # market_mood: antes bastaba 1 clave (p. ej. solo el Fear & Greed cripto con VIX y CNN caídos).
    mood = d.get("market_mood", {}) if isinstance(d.get("market_mood", {}), dict) else {}
    need(len(mood) >= 2 and ("vix" in mood or "stock_fear_greed" in mood),
         "market_mood sin VIX ni Fear & Greed de bolsa (claves: %s)" % sorted(mood)[:6])

    news = d.get("news", {}) if isinstance(d.get("news", {}), dict) else {}
    need(any(news.get(k) for k in ("general", "positions")), "no hay noticias")

    need(len(_rows(d, "heatmap")) >= 10, "mapa de países demasiado pequeño")
    need(len(_rows(d, "sector_heatmap")) >= 8, "mapa de sectores demasiado pequeño")

    # FRED: con clave configurada se exigen tipos e IPC (el script reutiliza los del feed anterior si FRED cae).
    if fred_key_set:
        need(len(_rows(d, "rates")) >= 1, "clave de FRED definida pero sin tipos")
        cpi = d.get("cpi", []) if isinstance(d.get("cpi", []), list) else []
        need(len(cpi) >= 12, "clave de FRED definida pero la serie de IPC está vacía")
        if cpi and isinstance(cpi[-1], dict):
            try:
                last = dt.date.fromisoformat(str(cpi[-1].get("date")))
                if (today - last).days > 120:
                    warnings.append("La serie de IPC termina en %s: el modo 'real' del dashboard usa ese último valor para fechas posteriores" % last)
            except ValueError:
                warnings.append("fecha de IPC ilegible")
    elif expect_fred and not (_rows(d, "rates") and d.get("cpi")):
        warnings.append(Alert("feed sin tipos o sin IPC: comprueba que el secreto FRED_API_KEY existe"))
    # Datos reutilizados del feed anterior (FRED caído): se publican, pero se avisa.
    for r in _rows(d, "rates"):
        if r.get("stale"):
            warnings.append("tipos de FRED reutilizados del feed anterior (%s, stale_since=%s)" % (r.get("series"), r.get("stale_since")))
            break
    cm = d.get("cpi_meta", {}) if isinstance(d.get("cpi_meta", {}), dict) else {}
    if cm.get("reused_from_previous"):
        warnings.append("IPC reutilizado del feed anterior (FRED caído; stale_since=%s)" % cm.get("stale_since"))
    for since in [r.get("stale_since") for r in _rows(d, "rates")] + [cm.get("stale_since")]:
        try:
            if since and (today - dt.date.fromisoformat(str(since)[:10])).days > STALE_REUSE_WARN_DAYS:
                warnings.append(Alert("FRED lleva más de %d días sin refrescarse (desde %s): revisa la clave o las series" % (STALE_REUSE_WARN_DAYS, since)))
                break
        except ValueError:
            pass

    # Plausibilidad: Yahoo degradado/congelado no debe pisar el último feed bueno.
    sp = next((x for x in _rows(d, "indices") if x.get("symbol") == "^GSPC"), None)
    need(sp is not None and bool(_hist(sp)), "falta ^GSPC o no tiene histórico")
    if sp is not None and _last_date(sp):
        need((today - _last_date(sp)).days <= MAX_HISTORY_AGE_DAYS, "histórico de ^GSPC antiguo (¿Yahoo congelado?)")
    bad = [x.get("symbol") for k in ("indices", "stocks", "commodities", "forex") for x in _rows(d, k)
           if not (x.get("price") or 0) > 0 or abs(x.get("change_pct") or 0) > 60]
    need(len(bad) <= 2, "precio/variación inverosímil: %s" % bad[:5])
    need(len(stocks) >= 25 and len(_rows(d, "funds")) >= 3, "el universo se ha encogido")

    # ---- Fundamentales de las acciones (Yahoo Ticker.info) y filas con precio antiguo
    bad_prof = []
    for x in stocks:
        for k, (lo, hi) in PROFILE_NUM_BOUNDS.items():
            if k in x and not (_num(x[k]) and lo <= x[k] <= hi):
                bad_prof.append("%s.%s" % (x.get("symbol"), k))
        for k in ("sector", "industry"):
            if k in x and not (isinstance(x[k], str) and len(x[k]) <= 80):
                bad_prof.append("%s.%s" % (x.get("symbol"), k))
        for k in ("cap_currency", "financial_currency"):
            if k in x and not (isinstance(x[k], str) and len(x[k]) == 3 and x[k].isalpha() and x[k].isupper()):
                bad_prof.append("%s.%s" % (x.get("symbol"), k))
        if "profile_as_of" in x:
            try:
                dt.date.fromisoformat(str(x["profile_as_of"])[:10])
            except ValueError:
                bad_prof.append("%s.profile_as_of" % x.get("symbol"))
    bad_unit = [x.get("symbol") for k in SYMBOL_LISTS for x in _rows(d, k) if _bad_price_unit(x)]
    need(not bad_unit, "currency/price_unit_divisor incoherentes o malformados: %s" % bad_unit[:6])
    need(not bad_prof, "perfil de acción con campos inverosímiles o de tipo erróneo: %s" % bad_prof[:6])
    # Tipos de cambio a USD (backend: comparar capitalizaciones y flujos de caja de acciones en distintas divisas).
    fx = d.get("fx_usd")
    if fx is not None:
        need(isinstance(fx, dict) and all(isinstance(k, str) and len(k) == 3 and _num(v) and 1e-4 < v < 1e4 for k, v in fx.items()),
             "fx_usd malformado (divisa o tipo fuera de rango)")
        if isinstance(fx, dict):
            no_usd = [x.get("symbol") for x in stocks if _num(x.get("market_cap")) and x.get("market_cap") > 0 and "market_cap_usd" not in x]
            if no_usd:
                warnings.append(Alert("sin capitalización en USD (falta el tipo de cambio de su divisa): %s" % no_usd[:8]))
            h_fx = (d.get("health") or {}).get("fx_stale") if isinstance(d.get("health"), dict) else None
            if isinstance(h_fx, list) and h_fx:
                warnings.append("tipos de cambio a USD reutilizados del feed anterior (Yahoo no los dio hoy): %s" % h_fx[:8])
    ages_p = []
    for x in stocks:
        try:
            ages_p.append((today - dt.date.fromisoformat(str(x.get("profile_as_of"))[:10])).days)
        except ValueError:
            pass
    if ages_p and sum(1 for a in ages_p if a > PROFILE_WARN_DAYS) >= 0.5 * len(ages_p):
        warnings.append(Alert("fundamentales de acciones desactualizados: %d de %d perfiles con más de %d días (Yahoo .info falla; el más antiguo, %d días)"
                        % (sum(1 for a in ages_p if a > PROFILE_WARN_DAYS), len(ages_p), PROFILE_WARN_DAYS, max(ages_p))))
    # Market cap / EV / P/E / EV/EBITDA come from Yahoo's Valuation Measures table; `info` (the fallback) has a wrong EV for some ADRs.
    # D-03: la tabla solo se pide para perfiles FRESCOS (los reutilizados del feed anterior no la piden), así que se compara con ellos.
    table_msg = _valuation_table_warning(d, prev)
    if table_msg is not None:
        warnings.append(table_msg)
    # BE-15: market_mood / staking con datos antiguos o arrastrados del feed anterior (VIX, Fear & Greed, tasa de Lido...).
    stale_mood = []
    for sec in ("market_mood", "staking"):
        node = d.get(sec) if isinstance(d.get(sec), dict) else {}
        for k, v in node.items():
            if isinstance(v, dict) and v.get("stale"):
                stale_mood.append((sec + "." + k, v.get("stale_since")))
    if stale_mood:
        old_m = []
        for name_m, since in stale_mood:
            try:
                if (today - dt.date.fromisoformat(str(since)[:10])).days >= STALE_ALERT_DAYS:
                    old_m.append(name_m)
            except ValueError:
                old_m.append(name_m)         # sin fecha de origen utilizable no se puede saber cuánto lleva así: se avisa
        msg = "datos antiguos o reutilizados del feed anterior: %s" % [n for n, _ in stale_mood][:8]
        warnings.append(Alert(msg + " — desde hace %d+ días: %s" % (STALE_ALERT_DAYS, old_m[:8])) if old_m else msg)
    # BE-12: el backend anota si alguna fase se saltó trabajo porque se acabó el presupuesto de tiempo del job.
    hl = d.get("health") if isinstance(d.get("health"), dict) else {}
    need(not ("budget_exhausted" in hl and not isinstance(hl["budget_exhausted"], bool)), "health.budget_exhausted debe ser booleano")
    if hl.get("budget_exhausted") is True:
        warnings.append(Alert("se agotó el presupuesto de tiempo del job: alguna fase (Yahoo, iShares, FRED, CoinGecko...) se saltó peticiones; el feed está incompleto o con datos arrastrados"))
    # Splits: `held` = retenidos en lo publicado por un salto sin explicación; `splits` = {símbolo: [[fecha, ratio]]} aplicados. Opcionales.
    held, declared = hl.get("held", []), hl.get("splits", {})
    split_ok = isinstance(held, list) and all(isinstance(s, str) for s in held) and isinstance(declared, dict) and all(splits.valid(v) for v in declared.values())
    need(split_ok, "health.held / health.splits mal formados")
    held, declared = (held, declared) if split_ok else ([], {})
    split_limit = splits.limit(sum(len(_rows(d, k)) for k in HISTORY_LISTS))
    if len(held) > split_limit:
        reg.append("%d símbolos con un salto de nivel sin explicación (máx. %d): fallo generalizado: %s" % (len(held), split_limit, held[:6]))
    elif held:
        warnings.append(Alert("símbolos RETENIDOS en lo publicado por un salto de nivel que Yahoo no explica con un split; se sueltan solos si se confirma, o con "
                              "allow_regression tras comprobarlo: %s" % held))
    odd_ev = []
    for x in stocks:
        mc, ev = x.get("market_cap"), x.get("enterprise_value")
        if isinstance(mc, (int, float)) and isinstance(ev, (int, float)) and not isinstance(mc, bool) and not isinstance(ev, bool) and mc > 0 and ev > 0 \
                and not (0.25 < ev / mc < 4):
            odd_ev.append("%s (%.1fx)" % (x.get("symbol"), ev / mc))
    if odd_ev:
        warnings.append(Alert("EV incoherente con la capitalización (el dashboard lo oculta): %s" % odd_ev[:8]))
    for k in ("indices", "stocks", "funds", "commodities", "forex"):
        rows_k = _rows(d, k)
        stale_k = [x.get("symbol") for x in rows_k if x.get("stale")]
        if stale_k:
            old_k = []
            for x in rows_k:
                if x.get("stale"):
                    try:
                        if (today - dt.date.fromisoformat(str(x.get("stale_since"))[:10])).days >= STALE_ALERT_DAYS:
                            old_k.append(x.get("symbol"))
                    except ValueError:
                        pass
            msg = "%s con precio antiguo (Yahoo no devolvió datos nuevos): %s" % (k, stale_k[:8])
            if old_k:
                msg += " — desde hace %d+ días: %s" % (STALE_ALERT_DAYS, old_k[:8])
            persistent = bool(old_k) or (len(rows_k) >= 3 and len(stale_k) >= STALE_ALERT_FRACTION * len(rows_k))
            warnings.append(Alert(msg) if persistent else msg)
            need(len(rows_k) < 3 or len(stale_k) <= MAX_STALE_ROWS_FRACTION * len(rows_k),
                 "%s: %d de %d filas con precio antiguo (¿Yahoo caído?)" % (k, len(stale_k), len(rows_k)))
    hist_reused = [x.get("symbol") for k in HISTORY_LISTS for x in _rows(d, k) if x.get("history_stale")]
    if hist_reused:
        warnings.append("histórico reutilizado del feed anterior: %s" % hist_reused[:8])

    links_ok = all(str(n.get("link", "")).startswith(("http://", "https://"))
                   for k in news for n in news[k] if isinstance(n, dict)) if news else True
    need(links_ok, "enlace de noticia no http(s)")
    schema_bad = _schema_problems(d)
    need(not schema_bad, "feed fuera del esquema (%d problemas): %s" % (len(schema_bad), "; ".join(schema_bad[:5])))
    need(m.get("generated_at") == d.get("generated_at"), "meta.json y data.json no coinciden (generated_at)")
    need(m.get("data_bytes") == data_bytes, "meta.data_bytes (%s) no coincide con el tamaño real (%s)" % (m.get("data_bytes"), data_bytes))
    need(data_bytes < MAX_DATA_BYTES, "data.json demasiado grande para jsDelivr (%s bytes)" % data_bytes)
    need(data_bytes >= MIN_DATA_BYTES, "data.json sospechosamente pequeño (%s bytes < %s)" % (data_bytes, MIN_DATA_BYTES))

    # Series barra a barra (BE-05): close finito > 0, fechas ISO razonables y crecientes. Sin esto un 0/None/-5 o una barra a +400 días
    # llegaban al dashboard con luz verde (y la barra futura además enmascaraba un histórico congelado).
    bad_close, bad_date, future_bar, unordered = [], [], [], []
    for k in HISTORY_LISTS:
        for x in _rows(d, k):
            c_, d_, f_, o_ = _series_problems(x, today, allow_non_positive=(k == "commodities"))
            sym = x.get("symbol")
            for flag, lst in ((c_, bad_close), (d_, bad_date), (f_, future_bar), (o_, unordered)):
                if flag:
                    lst.append(sym)
    need(not bad_close, "histórico con close nulo, no numérico o no positivo: %s" % bad_close[:6])
    need(not bad_date, "histórico con fecha de barra ilegible o anterior a %d: %s" % (MIN_BAR_DATE.year, bad_date[:6]))
    need(not future_bar, "histórico con barra de fecha futura (> hoy+%d): %s" % (MAX_FUTURE_DAYS, future_bar[:6]))
    if unordered:
        msg = "histórico con fechas repetidas o fuera de orden en %d símbolos: %s" % (len(unordered), unordered[:6])
        if len(unordered) > MAX_UNORDERED_SYMBOLS:
            errors.append(msg)
        else:
            warnings.append(msg)

    # Histórico congelado: la última barra de la MAYORÍA de símbolos no puede tener > 6 días.
    # Tolerante con fines de semana y festivos (por eso 6 días y "mayoría", no todos).
    ages = []
    for k in HISTORY_LISTS:
        for x in _rows(d, k):
            ld = _last_date(x)
            if ld is not None:
                ages.append((today - ld).days)
    if ages:
        fresh = sum(1 for a in ages if a <= MAX_HISTORY_AGE_DAYS)
        need(fresh >= MIN_FRESH_FRACTION * len(ages),
             "histórico congelado: solo %d de %d símbolos tienen una barra de los últimos %d días" % (fresh, len(ages), MAX_HISTORY_AGE_DAYS))
    # Mediana del histórico de acciones (con 1 sola barra por símbolo antes "pasaba").
    if stocks:
        med = statistics.median(len(_hist(x)) for x in stocks)
        need(med >= MIN_MEDIAN_STOCK_BARS, "histórico mediano de las acciones demasiado corto (%s barras < %d)" % (med, MIN_MEDIAN_STOCK_BARS))
    # Índices: misma idea, con umbral más laxo (hay índices recientes en la lista).
    idx_rows = _rows(d, "indices")
    if idx_rows:
        med_i = statistics.median(len(_hist(x)) for x in idx_rows)
        need(med_i >= MIN_MEDIAN_STOCK_BARS, "histórico mediano de los índices demasiado corto (%s barras)" % med_i)

    # ------------------------------------------------------------------ reglas de REGRESIÓN
    has_prev = isinstance(prev, dict) and any(_rows(prev, k) for k in ("indices", "stocks"))
    if has_prev:
        for k in SYMBOL_LISTS:
            ps = {x.get("symbol"): x for x in _rows(prev, k) if x.get("symbol")}
            ns = {x.get("symbol"): x for x in _rows(d, k) if x.get("symbol")}
            if not ps:
                continue
            tol = max(1, int(0.05 * len(ps)))
            gone = sorted(set(ps) - set(ns))
            if len(gone) > tol:
                reg.append("%s: han desaparecido %d símbolos respecto al feed anterior (tolerancia %d): %s" % (k, len(gone), tol, gone[:6]))
            if k in HISTORY_LISTS:
                short = sorted(s for s, x in ps.items()
                               if s in ns and len(_hist(x)) > MIN_HIST_BARS_TO_COMPARE
                               and len(_hist(ns[s])) < (1 - MAX_HISTORY_LOSS) * len(_hist(x)))
                if len(short) > tol:
                    reg.append("%s: histórico acortado >%d %% en %d símbolos (tolerancia %d): %s" % (k, int(MAX_HISTORY_LOSS * 100), len(short), tol, short[:6]))
        # Salto de nivel (BE-05): ×10/×100 respecto al feed anterior = cambio de unidad o reescalado, no un movimiento de mercado.
        # Se mira el precio de la fila y el último cierre del histórico (este último, por si solo se reescala la serie).
        applied = []
        for k in HISTORY_LISTS:
            ps = {x.get("symbol"): x for x in _rows(prev, k) if x.get("symbol")}
            jumps, false_split = [], []
            for x in _rows(d, k):
                sym = x.get("symbol")
                if sym not in ps:
                    continue
                why, used = row_continuity(x, ps[sym], declared.get(sym))
                if why == "jump":
                    jumps.append(str(sym))
                elif why or (sym in declared and not used):
                    false_split.append(str(sym))
                if used:
                    applied.append("%s %s" % (sym, " ".join("%s x%g" % tuple(u) for u in used)))
            if false_split:
                reg.append("%s: split declarado que no cuadra con las series: %s" % (k, sorted(false_split)[:6]))
            if jumps:
                reg.append("%s: salto de nivel (>×%g) respecto al feed anterior, ¿cambio de unidad, reescalado o split?: %s" % (k, MAX_PRICE_JUMP, sorted(jumps)[:6]))
        if applied:
            warnings.append("splits confirmados y publicados: %s" % applied[:8])
        if len(applied) > split_limit:
            reg.append("splits en %d símbolos a la vez (máx. %d): no es creíble" % (len(applied), split_limit))
        # Perfiles: si de golpe muchas menos acciones traen fundamentales, Yahoo .info está fallando (solo aviso: los
        # precios y gráficos no dependen de ello y el dashboard conserva el último perfil bueno).
        n_prev = sum(1 for x in _rows(prev, "stocks") if "market_cap" in x)
        n_new = sum(1 for x in stocks if "market_cap" in x)
        if n_prev >= 10 and n_new < PROFILE_COVERAGE_DROP * n_prev:
            warnings.append(Alert("perfiles de acciones: solo %d con capitalización frente a %d en el feed anterior (¿Yahoo .info limitando?)" % (n_new, n_prev)))
        if prev_bytes:
            if data_bytes < MIN_RATIO_VS_PREV * prev_bytes:
                reg.append("el feed nuevo pesa %s bytes, menos del %d %% del anterior (%s)" % (data_bytes, int(MIN_RATIO_VS_PREV * 100), prev_bytes))
    elif expect_prev:
        # BE-06: la rama `data` existe (el workflow bajó un 200 o falló la descarga), así que la falta de anterior NO es un primer run:
        # sin esto, una descarga fallida desactivaba en silencio las reglas de regresión justo cuando Yahoo va peor.
        msg = "feed anterior esperado pero no utilizable (descarga fallida o ilegible): las reglas de regresión no se pueden aplicar"
        if allow_regression:
            warnings.append(Alert(msg + " [allow_regression: se publica igualmente]"))
        else:
            errors.append(msg)
    else:
        warnings.append("sin feed anterior utilizable: solo se aplican las reglas absolutas")

    (warnings if allow_regression else errors).extend(
        ("[regresión permitida] " if allow_regression else "") + r for r in reg)
    return errors, warnings


def _line(s):
    """Una sola línea: evita que un texto del feed (no fiable) inyecte comandos de workflow."""
    return str(s).replace("\r", " ").replace("\n", " ")


def _no_constant(name):
    raise ValueError("constante no válida en JSON: %s" % name)


def _load_json(path):
    # json.load acepta NaN/Infinity (no son JSON válido): JSON.parse del navegador los rechaza y rompe TODO el feed.
    with open(path, encoding="utf-8") as f:
        return json.load(f, parse_constant=_no_constant)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--data", default="data.json")
    ap.add_argument("--meta", default="meta.json")
    ap.add_argument("--prev", default=None, help="feed publicado anteriormente (opcional)")
    ap.add_argument("--alerts-out", default=None,
                    help="fichero donde escribir, en UNA línea, los avisos que merecen que el dueño se entere (vacío = todo bien)")
    ap.add_argument("--info-out", default=None,
                    help="fichero donde escribir, en UNA línea, los avisos informativos (Healthchecks /log, sin correo; vacío = ninguno)")
    a = ap.parse_args(argv)

    try:
        d, m = _load_json(a.data), _load_json(a.meta)
        if not isinstance(d, dict) or not isinstance(m, dict):
            raise ValueError("raíz no es un objeto")
    except Exception as e:  # noqa: BLE001 - cualquier fallo de lectura = no publicable
        print("::error::feed ilegible: %s" % _line(type(e).__name__))
        return 1

    prev, prev_bytes = None, 0
    if a.prev and os.path.exists(a.prev):
        try:
            prev = _load_json(a.prev)
            prev_bytes = os.path.getsize(a.prev)
        except Exception as e:  # noqa: BLE001
            print("::warning::feed anterior ilegible (%s): se ignora la comparación" % _line(type(e).__name__))
            prev = None

    truthy = ("1", "true", "yes", "on")
    try:
        errors, warnings = check(
            d, m, prev,
            data_bytes=os.path.getsize(a.data), prev_bytes=prev_bytes,
            fred_key_set=os.environ.get("FRED_KEY_SET", "").lower() in truthy,
            allow_regression=os.environ.get("SANITY_ALLOW_REGRESSION", "").lower() in truthy,
            expect_prev=os.environ.get("EXPECT_PREV", "").lower() in truthy,
            expect_fred=os.environ.get("EXPECT_FRED", "").lower() in truthy,
        )
    except Exception as e:  # noqa: BLE001 - feed con tipos inesperados = no publicable
        print("::error::feed malformado: %s" % _line(type(e).__name__))
        return 1

    alerts = [w for w in warnings if isinstance(w, Alert)]
    for w in warnings:
        print("::warning::" + _line(w))
    if a.alerts_out:
        try:
            with open(a.alerts_out, "w", encoding="utf-8") as f:
                f.write(" | ".join(_line(w) for w in alerts)[:900])
        except OSError as e:
            print("::warning::no se pudo escribir %s (%s)" % (_line(a.alerts_out), _line(type(e).__name__)))
    if a.info_out:
        try:
            with open(a.info_out, "w", encoding="utf-8") as f:
                f.write(" | ".join(_line(w) for w in warnings if isinstance(w, Info))[:900])
        except OSError as e:
            print("::warning::no se pudo escribir %s (%s)" % (_line(a.info_out), _line(type(e).__name__)))
    for e in errors:
        print("::error::" + _line(e))
    if errors:
        print("Sanity-check FALLIDO (%d errores): no se publica." % len(errors))
        return 1
    print("OK: %d índices, %d acciones, %d bytes%s" % (
        len(_rows(d, "indices")), len(_rows(d, "stocks")), os.path.getsize(a.data),
        "" if prev else " (sin comparación con feed anterior)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
