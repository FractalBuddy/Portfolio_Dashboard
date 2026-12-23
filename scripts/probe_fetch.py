#!/usr/bin/env python3
"""
Sonda del fetch (AUD5): SOLO DIAGNÓSTICO Y SOLO LECTURA. No genera el feed, no escribe ficheros, no usa secretos, no publica nada.
La lanza a mano `fetch-probe.yml` (workflow_dispatch); también se puede correr en local:

    python scripts/probe_fetch.py                         # símbolos por defecto (DEFAULT_SYMBOLS)
    python scripts/probe_fetch.py --symbols AAPL,ASML.AS  # solo esos
    python scripts/probe_fetch.py --frankfurter           # además, 1 petición a Frankfurter (tipos del BCE)

Qué confirma (ver auditorias/AUD5_FETCH.md, sección F): por cada símbolo, compacto,

  1. `history`: cuántas peticiones HTTP REALES cuesta una llamada con la caché de zona horaria de yfinance vacía (como en un runner nuevo) y
     cuántas la segunda (AX-06, sonda AX-S01); qué columnas trae la respuesta con `auto_adjust=False` y cuántos eventos de dividendos / splits / capital
     gains hay en un año (B-01, B-02); qué claves trae `history_metadata` y el valor de unas pocas (B-03);
  2. `info`: cuántas peticiones cuesta (AX-10) y qué campos de la lista CANDIDATOS trae (solo nombres) + el valor de una lista blanca
     corta (divisas, valoración, dividendos, fechas de resultados) para decidir B-04..B-06, AX-02 (rendimiento por dividendo),
     AX-18 (capitalización de las líneas en peniques) y AX-14 (línea local frente a ADR);
  3. la tabla de valoración (`get_valuation_measures`, solo acciones): qué medidas trae (AX-07);
  4. intradía 5 min `2d` con pre/post: cuántas sesiones (fechas) distintas trae (AX-12).

Nunca imprime crumb, cookies, cabeceras ni URL con parámetros. Solo valores públicos de mercado de la lista blanca, saneados.
Ritmo: >= GAP_SECONDS entre llamadas y tope de peticiones HTTP por run; ante un 429 para limpio (sin reintentos).
Salida: 0 = alguna respuesta útil; 1 = ninguna respuesta útil o parada por 429/tope; 2 = argumentos inválidos.
"""
import argparse
import collections
import json
import math
import re
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone

DEFAULT_SYMBOLS = ("AAPL", "JPM", "ASML", "ASML.AS", "TSM", "2330.TW", "NVO", "NOVO-B.CO", "AMS.SW", "SAN.MC", "AZN.L", "SWDA.L",
                   "^GSPC", "EURUSD=X", "GC=F")
MAX_SYMBOLS = 16
MAX_HTTP = 140             # tope de peticiones HTTP reales del run (las cuenta la propia sonda)
GAP_SECONDS = 1.5
_SYMBOL_RE = re.compile(r"[A-Z0-9^][A-Z0-9.\-^=]{0,14}")
FRANKFURTER_URL = "https://api.frankfurter.dev/v1/latest?base=EUR&symbols=USD,GBP,CHF,JPY,DKK"   # a confirmar por la propia sonda

# Campos de `info` candidatos (B): solo se imprime si están o no.
CANDIDATES = (
    "currency", "financialCurrency", "quoteType", "exchange", "fullExchangeName", "exchangeTimezoneName", "longName", "shortName",
    "marketCap", "enterpriseValue", "trailingPE", "forwardPE", "pegRatio", "trailingPegRatio", "priceToBook",
    "priceToSalesTrailing12Months", "enterpriseToEbitda", "enterpriseToRevenue", "trailingEps", "forwardEps", "epsTrailingTwelveMonths",
    "bookValue", "sharesOutstanding", "floatShares", "impliedSharesOutstanding", "shortRatio", "shortPercentOfFloat",
    "dividendYield", "trailingAnnualDividendYield", "dividendRate", "trailingAnnualDividendRate", "fiveYearAvgDividendYield",
    "payoutRatio", "exDividendDate", "dividendDate", "lastDividendValue", "lastDividendDate", "lastSplitFactor", "lastSplitDate",
    "earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd", "earningsCallTimestampStart", "isEarningsDateEstimate",
    "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "fiftyDayAverage", "twoHundredDayAverage", "52WeekChange", "SandP52WeekChange",
    "averageVolume", "averageDailyVolume10Day", "regularMarketTime", "regularMarketChangePercent", "regularMarketPreviousClose",
    "targetHighPrice", "targetLowPrice", "targetMedianPrice", "targetMeanPrice", "recommendationKey", "averageAnalystRating",
    "totalRevenue", "revenuePerShare", "operatingCashflow", "debtToEquity", "currentRatio", "quickRatio", "returnOnAssets",
    "earningsGrowth", "mostRecentQuarter", "lastFiscalYearEnd", "nextFiscalYearEnd", "country", "website", "longBusinessSummary",
    "fullTimeEmployees", "auditRisk", "overallRisk", "firstTradeDateMilliseconds", "ipoExpectedDate",
    "totalAssets", "netAssets", "fundFamily", "category", "annualReportExpenseRatio", "netExpenseRatio", "ytdReturn",
    "threeYearAverageReturn", "fiveYearAverageReturn", "beta3Year", "navPrice", "legalType",
)
# Lista blanca corta de campos de `info` cuyo VALOR se imprime (todos datos públicos de mercado).
INFO_VALUES = ("currency", "financialCurrency", "quoteType", "marketCap", "enterpriseValue", "trailingPE", "forwardPE", "pegRatio",
               "trailingPegRatio", "priceToBook", "enterpriseToEbitda", "currentPrice", "regularMarketPrice", "sharesOutstanding",
               "dividendYield", "trailingAnnualDividendYield", "dividendRate", "exDividendDate", "earningsTimestamp",
               "netExpenseRatio", "annualReportExpenseRatio")
META_VALUES = ("currency", "instrumentType", "exchangeName", "fullExchangeName", "exchangeTimezoneName", "firstTradeDate",
               "regularMarketTime", "regularMarketPrice", "chartPreviousClose", "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "longName")
EVENT_COLS = ("Dividends", "Stock Splits", "Capital Gains")


class Stop(Exception):
    """Fin limpio del run: 429 de Yahoo o tope de peticiones alcanzado."""


# ------------------------------------------------------------------------------------------------ utilidades puras
def clean_text(v, limit=40):
    s = re.sub(r"[^\w .,:/+\-%()&']", "", str(v))
    return s[:limit]


def fmt(v):
    """Valor compacto y saneado: números con 4 cifras significativas (o T/B/M), fechas tal cual, texto sin marcado."""
    if v is None or isinstance(v, bool):
        return "ausente" if v is None else str(v)
    if hasattr(v, "isoformat"):
        return clean_text(v.isoformat(), 32)
    if isinstance(v, (int, float)):
        f = float(v)
        if not math.isfinite(f):
            return "no finito"
        for lim, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
            if abs(f) >= lim:
                return "%.2f%s" % (f / lim, suf)
        return "%.4g" % f
    return clean_text(v) or "ausente"


def classify(url, params):
    """Tipo de petición de yfinance por su URL (sin parámetros de sesión): chart(range), quoteSummary, quote, timeseries, otro."""
    u = str(url)
    if "/v8/finance/chart/" in u:
        rng = (params or {}).get("range")
        return "chart:" + (str(rng) if rng else "periodo")
    for key in ("quoteSummary", "timeseries", "getcrumb", "search"):
        if key in u:
            return key
    if "/v7/finance/quote" in u:
        return "quote"
    return "otro"


def parse_symbols(text):
    if not text or not text.strip():
        return list(DEFAULT_SYMBOLS)
    out = []
    for raw in text.split(","):
        s = raw.strip().upper()
        if not s:
            continue
        if not _SYMBOL_RE.fullmatch(s) or ".." in s:
            raise ValueError("símbolo no válido: %r" % clean_text(s, 20))
        if s not in out:
            out.append(s)
    if not out or len(out) > MAX_SYMBOLS:
        raise ValueError("entre 1 y %d símbolos" % MAX_SYMBOLS)
    return out


def counts_text(c):
    return ", ".join("%s %d" % (k, v) for k, v in sorted(c.items())) or "ninguna"


def event_counts(df):
    out = {}
    for col in EVENT_COLS:
        if col in getattr(df, "columns", ()):
            try:
                out[col] = int((df[col].fillna(0) != 0).sum())
            except Exception:  # noqa: BLE001
                out[col] = -1
    return out


def sessions(df):
    try:
        return len({i.strftime("%Y-%m-%d") for i in df.index})
    except Exception:  # noqa: BLE001
        return 0


# ------------------------------------------------------------------------------------------------ red (yfinance) con contador
class Counter:
    """Envuelve YfData.get a nivel de clase: cuenta cada petición de datos por tipo, incluida la interna de zona horaria. NO cuenta la
    cookie y la crumb (1-3 por proceso: yfinance las pide directamente a la sesión). Lanza Stop al pasar el tope, antes de pedir."""
    def __init__(self, yfdata_cls, cap=MAX_HTTP):
        self.by = collections.Counter()
        self.total, self.cap = 0, cap
        self._cls = yfdata_cls
        self._orig_get = yfdata_cls.get
        counter = self

        def get(this, url, params=None, timeout=30, *a, **k):
            counter._tick(url, params)
            return counter._orig_get(this, url, params, timeout, *a, **k)
        yfdata_cls.get = get

    def _tick(self, url, params):
        if self.total >= self.cap:
            raise Stop("tope de %d peticiones HTTP alcanzado" % self.cap)
        self.total += 1
        self.by[classify(url, params)] += 1

    def snapshot(self):
        return collections.Counter(self.by)

    def delta(self, before):
        return collections.Counter({k: v - before.get(k, 0) for k, v in self.by.items() if v - before.get(k, 0)})

    def restore(self):
        self._cls.get = self._orig_get


def is_rate_limit(exc):
    name = type(exc).__name__.lower()
    txt = str(exc).lower()
    return "ratelimit" in name or "too many requests" in txt or " 429" in txt


def probe_symbol(sym, yf, counter, out, sleep):
    useful = False
    out("=== %s ===" % sym)

    def step(label, fn):
        nonlocal useful
        before = counter.snapshot()
        try:
            res = fn()
        except Stop:
            raise
        except Exception as e:  # noqa: BLE001
            if is_rate_limit(e):
                raise Stop("429 de Yahoo en %s (%s)" % (sym, label))
            out("  %s: excepción %s; peticiones: %s" % (label, type(e).__name__, counts_text(counter.delta(before))))
            sleep(GAP_SECONDS)
            return None
        sleep(GAP_SECONDS)
        out("  %s: peticiones HTTP: %s" % (label, counts_text(counter.delta(before))))
        if res is not None and not getattr(res, "empty", False) and not (isinstance(res, dict) and not res):
            useful = True
        return res

    t = yf.Ticker(sym)
    df = step("history 1y diario auto_adjust=False (1.ª llamada, caché tz vacía)",
              lambda: t.history(period="1y", interval="1d", auto_adjust=False))
    if df is not None and not getattr(df, "empty", True):
        out("    columnas: %s" % ", ".join(str(c) for c in df.columns))
        ev = event_counts(df)
        out("    eventos en 1 año: " + (", ".join("%s %d" % kv for kv in ev.items()) or "ninguna columna de eventos"))
        # Nunca dict(...) ni iterar valores: en yfinance 1.7 `tradingPeriods` es perezosa y leerla dispara otra petición intradía.
        before = counter.snapshot()
        try:
            md = t.history_metadata or {}
            keys = sorted(clean_text(k, 30) for k in md.keys())
            vals = {k: md.get(k) for k in META_VALUES}
        except Exception:  # noqa: BLE001
            keys, vals = [], {}
        out("    history_metadata, claves: %s" % ", ".join(keys))
        out("    history_metadata, valores: " + "; ".join("%s=%s" % (k, fmt(vals.get(k))) for k in META_VALUES))
        out("    history_metadata, peticiones HTTP extra al leerla: %s" % counts_text(counter.delta(before)))
        if "Adj Close" in df.columns and "Close" in df.columns:
            try:
                r = float(df["Adj Close"].iloc[0]) / float(df["Close"].iloc[0])
                out("    Adj Close / Close de la primera barra (1 año atrás): %s" % fmt(r))
            except Exception:  # noqa: BLE001
                pass
    step("history 1mo (2.ª llamada, Ticker nuevo, misma caché)",
         lambda: yf.Ticker(sym).history(period="1mo", interval="1d", auto_adjust=False))
    info = step("info", lambda: yf.Ticker(sym).info)
    qtype = None
    if isinstance(info, dict) and info:
        have = [k for k in CANDIDATES if info.get(k) is not None]
        miss = [k for k in CANDIDATES if info.get(k) is None]
        out("    info trae %d de %d candidatos: %s" % (len(have), len(CANDIDATES), ", ".join(have)))
        out("    info NO trae: %s" % ", ".join(miss))
        out("    info, valores: " + "; ".join("%s=%s" % (k, fmt(info.get(k))) for k in INFO_VALUES))
        qtype = info.get("quoteType")
    if qtype == "EQUITY":
        tab = step("tabla de valoración (trailing)", lambda: yf.Ticker(sym).get_valuation_measures(freq="trailing", periods=0))
        if tab is not None and not getattr(tab, "empty", True) and "Current" in tab.columns:
            con = [str(i) for i in tab.index if isinstance(tab["Current"][i], (int, float)) and math.isfinite(float(tab["Current"][i]))]
            out("    tabla, medidas con valor: %s" % (", ".join(con) or "ninguna"))
    intr = step("intradía 5m 2d prepost", lambda: yf.Ticker(sym).history(period="2d", interval="5m", prepost=True))
    if intr is not None and not getattr(intr, "empty", True):
        out("    intradía: %d barras, %d sesiones (fechas) distintas" % (len(intr), sessions(intr)))
    return useful


def probe_frankfurter(out, opener=urllib.request.urlopen):
    """1 petición a Frankfurter (tipos de referencia del BCE): código, fecha y tipos. Nunca lanza."""
    try:
        with opener(urllib.request.Request(FRANKFURTER_URL, headers={"User-Agent": "portfolio-feed-probe/1.0"}), timeout=20) as r:
            body = json.loads(r.read(200_000).decode("utf-8"))
        rates = body.get("rates") if isinstance(body, dict) else None
        if not isinstance(rates, dict):
            out("frankfurter: respuesta sin 'rates'")
            return False
        out("frankfurter: fecha %s, base %s; %s" % (fmt(body.get("date")), fmt(body.get("base")),
                                                   ", ".join("%s=%s" % (clean_text(k, 3), fmt(v)) for k, v in sorted(rates.items()))))
        return True
    except Exception as e:  # noqa: BLE001
        out("frankfurter: excepción %s" % type(e).__name__)
        return False


def main(argv=None, yf=None, yfdata_cls=None, sleep=time.sleep, out=print, opener=urllib.request.urlopen):
    ap = argparse.ArgumentParser(description="Sonda del fetch (solo lectura)")
    ap.add_argument("--symbols", default="")
    ap.add_argument("--frankfurter", action="store_true")
    args = ap.parse_args(argv)
    try:
        symbols = parse_symbols(args.symbols)
    except ValueError as e:
        out("argumentos: %s" % e)
        return 2
    if yf is None:
        import yfinance as yf                                       # noqa: PLC0415 - solo en la ejecución real
        from yfinance.data import YfData as yfdata_cls              # noqa: N813
        yf.set_tz_cache_location(tempfile.mkdtemp(prefix="probe-yf-"))   # caché vacía, como en un runner nuevo
    out("sonda del fetch: yfinance %s; %s UTC; %d símbolos" % (clean_text(getattr(yf, "__version__", "?"), 12),
                                                              datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), len(symbols)))
    counter = Counter(yfdata_cls, MAX_HTTP)
    useful, stopped = 0, None
    try:
        for sym in symbols:
            try:
                if probe_symbol(sym, yf, counter, out, sleep):
                    useful += 1
            except Stop as e:
                stopped = str(e)
                break
    finally:
        counter.restore()
    if args.frankfurter:
        probe_frankfurter(out, opener)
    out("RESUMEN: %d/%d símbolos con respuesta útil; peticiones HTTP a Yahoo: %d (%s)%s" % (
        useful, len(symbols), counter.total, counts_text(counter.by), "; PARADA: " + stopped if stopped else ""))
    return 0 if useful and not stopped else 1


if __name__ == "__main__":
    sys.exit(main())
