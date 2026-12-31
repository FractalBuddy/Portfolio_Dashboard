#!/usr/bin/env python3
"""
Descarga datos de mercado (índices, acciones, fondos, materias primas, divisas, tipos de EE. UU.,
un mapa de calor por países/sectores, IPC de España y noticias) y los escribe en data.json (+ meta.json)
en la raíz del repo. Lo ejecuta el workflow de GitHub Actions de forma programada; también se puede
lanzar en local:

    pip install -r requirements.txt
    export FRED_API_KEY=tu_clave   # opcional: necesaria para tipos + IPC
    python scripts/fetch_market_data.py

Qué contiene el feed PÚBLICO (la rama `data` de un repo público; cualquiera puede leerlo):
  * precios y series de mercado de símbolos públicos (índices, acciones, ETF, divisas...) y noticias generales.
No lleva NADA del dueño: ni fondos propios (`your_funds`), ni ISIN, ni la lista de criptomonedas vigiladas.
Eso vive en Supabase y lo publica `personal_v2.py` (cierre del corte, bloque H1). `news.positions` se conserva
como lista vacía para no cambiar el esquema que valida sanity_check.py.

Variable de entorno opcional PREV_FEED_PATH (por defecto `prev.json`): feed publicado anteriormente.
Si FRED falla, se reutilizan de él los tipos y el IPC marcados como `stale` (ver reuse_previous_fred).
"""
import contextlib
import html
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import random
import time
import socket
import threading
import unicodedata
import urllib.parse
import requests
import yfinance as yf
from yfinance import exceptions as yf_exceptions
import feedparser

import sanity_check                  # solo biblioteca estándar: las MISMAS reglas de continuidad que el job publish
import splits

# Red de seguridad para cualquier librería que abra sockets sin timeout propio (yfinance...). Las noticias ya no
# dependen de esto: se descargan con requests (timeout + tope de tiempo total) y se pasan a feedparser como bytes.
socket.setdefaulttimeout(25)

FRED_API_KEY = os.environ.get("FRED_API_KEY", "")

# ---------------------------------------------------------------------------
# News sources -- all free RSS feeds, no API key needed.
# ---------------------------------------------------------------------------
GENERAL_NEWS_FEEDS = [
    "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC&region=US&lang=en-US",
    "https://www.marketwatch.com/rss/topstories",
    "https://www.cnbc.com/id/20910258/device/rss/rss.html",  # CNBC Markets
    "https://www.investing.com/rss/news_25.rss",  # Investing.com economic news
]
CRYPTO_NEWS_FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
]
# ---------------------------------------------------------------------------
# Watchlists -- edit these lists to change what shows up on the dashboard.
# ---------------------------------------------------------------------------
INDICES = [
    ("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq Composite"), ("^DJI", "Dow Jones"),
    ("^RUT", "Russell 2000"), ("^FTSE", "UK 100"), ("^GDAXI", "DAX 40"),
    ("^FCHI", "CAC 40"), ("^N225", "Nikkei 225"), ("^HSI", "Hang Seng"),
    ("^STOXX50E", "Euro Stoxx 50"),
]

STOCKS = [
    ("AAPL", "Apple"), ("MSFT", "Microsoft"), ("NVDA", "NVIDIA"), ("GOOGL", "Alphabet"),
    ("AMZN", "Amazon"), ("META", "Meta"), ("TSLA", "Tesla"), ("AVGO", "Broadcom"),
    ("JPM", "JPMorgan Chase"), ("LLY", "Eli Lilly"),
    # Explore tab universe -- keep in sync with EXPLORE_UNIVERSE in the dashboard HTML
    ("COHR", "Coherent Corp."), ("LITE", "Lumentum Holdings"), ("IPGP", "IPG Photonics"),
    ("NOVT", "Novanta Inc."), ("AMS.SW", "ams OSRAM AG"),
    ("ASML", "ASML Holding"), ("TSM", "Taiwan Semiconductor"), ("AMD", "Advanced Micro Devices"),
    ("LMT", "Lockheed Martin"), ("RTX", "RTX Corporation"), ("NOC", "Northrop Grumman"), ("BA", "Boeing Co."),
    ("PLTR", "Palantir Technologies"), ("CRWD", "CrowdStrike Holdings"),
    ("NEE", "NextEra Energy"), ("ENPH", "Enphase Energy"), ("ORSTED.CO", "Ørsted A/S"),
    ("NVO", "Novo Nordisk"),
    ("AMP.MC", "Amper, S.A."), ("NXT.MC", "Nueva Expresión Textil (Nextil)"),
]

# UCITS index funds -- Yahoo Finance tickers (not ISINs; yfinance needs an exchange ticker).
FUNDS = [
    ("SWDA.L", "iShares Core MSCI World UCITS ETF"),
    ("EIMI.L", "iShares Core MSCI EM IMI UCITS ETF"),
    ("IMEU.L", "iShares Core MSCI Europe UCITS ETF"),
    ("SGLN.L", "iShares Physical Gold ETC"),
]

# Fichas de iShares de los ETF de «Explorar» (mismas etiquetas «Key Facts» que las de los fondos). Opcional: si falla el scrape
# se reutilizan los datos del feed anterior y, sin ellos, la ficha simplemente no enseña esas filas.
FUND_FACT_URLS = {
    "SWDA.L": "https://www.ishares.com/ch/individual/en/products/251882/ishares-msci-world-ucits-etf-acc-fund",
    "EIMI.L": "https://www.ishares.com/ch/individual/en/products/264659/ishares-core-msci-em-imi-ucits-etf",
    "IMEU.L": "https://www.ishares.com/ch/individual/en/products/251860/ishares-msci-europe-ucits-etf-inc-fund",
    "SGLN.L": "https://www.ishares.com/uk/individual/en/products/258441/ishares-physical-gold-etc-fund",
}

COMMODITIES = [
    ("GC=F", "Gold"), ("SI=F", "Silver"), ("CL=F", "WTI Crude Oil"), ("BZ=F", "Brent Crude Oil"),
    ("NG=F", "Natural Gas"), ("HG=F", "Copper"), ("ZW=F", "Wheat"), ("ZC=F", "Corn"),
]

FOREX = [
    ("EURUSD=X", "EUR/USD"), ("USDJPY=X", "USD/JPY"), ("GBPUSD=X", "GBP/USD"),
    ("DX-Y.NYB", "Dollar Index"), ("AUDUSD=X", "AUD/USD"), ("USDCHF=X", "USD/CHF"),
]

# Country ETFs used as proxies for a per-country heatmap (mirrors the
# gmdmarkets.com-style mosaic: symbol, display name, region).
COUNTRY_HEATMAP = [
    ("SPY", "United States", "Americas"), ("EWC", "Canada", "Americas"),
    ("EWZ", "Brazil", "Americas"), ("EWW", "Mexico", "Americas"),
    ("EWU", "United Kingdom", "Europe"), ("EWQ", "France", "Europe"),
    ("EWG", "Germany", "Europe"), ("EWL", "Switzerland", "Europe"),
    ("EWI", "Italy", "Europe"), ("EWP", "Spain", "Europe"),
    ("MCHI", "China", "Asia-Pacific"), ("EWJ", "Japan", "Asia-Pacific"),
    ("INDA", "India", "Asia-Pacific"), ("EWH", "Hong Kong", "Asia-Pacific"),
    ("EWT", "Taiwan", "Asia-Pacific"), ("EWY", "South Korea", "Asia-Pacific"),
    ("EWA", "Australia", "Asia-Pacific"),
]

# SPDR Select Sector ETFs -- the standard 11 GICS sectors (mirrors gmdmarkets.com's
# sector heatmap: symbol, display name, region left blank since it's not geographic).
SECTOR_HEATMAP = [
    ("XLK", "Technology"), ("XLI", "Industrials"), ("XLC", "Communication Services"),
    ("XLY", "Consumer Discretionary"), ("XLRE", "Real Estate"), ("XLF", "Financials"),
    ("XLB", "Materials"), ("XLP", "Consumer Staples"), ("XLE", "Energy"),
    ("XLV", "Health Care"), ("XLU", "Utilities"),
]

# FRED series id -> display name (rates/bonds). Only fetched if FRED_API_KEY is set.
RATES = [
    ("DGS10", "US 10-Year Treasury"), ("DGS2", "US 2-Year Treasury"),
    ("DGS30", "US 30-Year Treasury"), ("FEDFUNDS", "Fed Funds Rate (monthly)"),
    ("DFF", "Fed Funds Rate (daily)"),
]

# FRED series for Spain's consumer price index: Eurostat HICP (IPCA), all items, monthly,
# not seasonally adjusted, "CP0000ESM086NEST" (index 2025=100, history back to 1996).
# Used by the dashboard to show net worth adjusted for inflation ("today's euros") on the
# Overview chart. Only fetched if FRED_API_KEY is set (same secret already used for the
# Rates & Bonds section above).
# NOTE: the previous series (OECD "ESPCPIALLMINMEI") froze in March 2025 because the OECD
# stopped feeding it to FRED, so it silently stopped adjusting anything. This one is
# published by Eurostat ~mid-month for the previous month. HICP differs slightly from INE's
# national IPC (typically a few tenths of a point per year); the dashboard labels it as such.
CPI_SERIES_ID = "CP0000ESM086NEST"
CPI_SOURCE_LABEL = "Eurostat HICP (IPCA) Spain, via FRED"
CPI_STALE_DAYS = 100   # last observation older than this => flagged as stale in the feed


# --- Resilience: transient Yahoo failures (rate limits, timeouts, empty answers) used to turn into
# "no data for X" straight away, and with enough of them the whole publish was blocked by the
# workflow's sanity gate. Each history call now retries with jittered exponential backoff, but a
# circuit breaker stops retrying once Yahoo is clearly down (so the 20-minute job timeout holds).
_YF_FAIL_STREAK = 0
# --- Yahoo desde una IP compartida de runner (BE-08): ritmo contenido y 429 tratado como lo que es.
# Un 429 NO se arregla reintentando en 1-4 s: pausa larga (con jitter) y, si Yahoo sigue limitando, abandono limpio (el resto de
# símbolos arrastra la fila anterior marcada `stale` en vez de seguir martilleando y alargar el bloqueo de la IP).
YF_REQ_GAP = (0.15, 0.35)         # segundos entre dos peticiones a Yahoo (ráfaga acotada: ~4-5 peticiones/s como mucho)
YF_BURST_SIZE = 40                # cada tantas peticiones...
YF_BURST_PAUSE = 5.0              # ...una pausa, para que la ráfaga no sea continua
YF_RATE_LIMIT_PAUSE = (30.0, 60.0)  # pausa tras un 429
YF_RATE_LIMIT_MAX_CONSECUTIVE = 3   # 429 seguidos (sin ninguna respuesta buena entre medias) => se abandona Yahoo
YF_RATE_LIMIT_MAX_TOTAL = 6         # o tantos 429 en total en el run
_YF_LAST_REQ = 0.0
_YF_REQS = 0
_YF_429_CONSECUTIVE = 0
_YF_429_TOTAL = 0
_YF_ABANDONED = False
# Presupuesto de tiempo global (el job tiene timeout de 20 min): pasado este límite se deja de llamar a Yahoo y
# se falla limpio (sanity-check) en vez de morir por timeout a mitad de publicación.
_DEADLINE = time.monotonic() + 14 * 60
# Presupuesto GLOBAL del job (BE-12). `_DEADLINE` (14 min) solo manda sobre Yahoo; el resto de fases (iShares, FRED, CoinGecko, Lido, CNN)
# no tenían tope y, en el peor caso con todo fallando, sumaban ~17,8 min más: el job moría por timeout (20 min) sin publicar nada.
# Pasado `_HARD_DEADLINE` ninguna fase hace ya peticiones ni esperas: se devuelve lo que haya (o «sin dato») y el sanity-check decide.
# Quedan ~2 min de margen para escribir los ficheros y subir el artefacto.
HARD_BUDGET_SECONDS = 18 * 60
_HARD_DEADLINE = time.monotonic() + HARD_BUDGET_SECONDS
_BUDGET_HIT = False                  # alguna fase se saltó trabajo por falta de tiempo (se publica en health.budget_exhausted)


def _budget_exhausted(deadline=None):
    """True (y queda anotado) si ya pasó `deadline` (por defecto, el tope duro del job)."""
    global _BUDGET_HIT
    if time.monotonic() > (_HARD_DEADLINE if deadline is None else deadline):
        _BUDGET_HIT = True
        return True
    return False


def _net_timeout(default):
    """Timeout de una petición: el habitual, recortado a lo que queda de presupuesto (mínimo 1 s)."""
    return max(1.0, min(float(default), _HARD_DEADLINE - time.monotonic()))


def _nap(seconds):
    """Espera entre reintentos que nunca sobrepasa el presupuesto global."""
    time.sleep(max(0.0, min(seconds, _HARD_DEADLINE - time.monotonic())))
# Presupuesto propio de las noticias (secundarias): main() lo fija al empezarlas como min(_DEADLINE, ahora + 5 min).
# Pasado ese límite parse_feed() devuelve [] sin tocar la red.
NEWS_BUDGET_SECONDS = 5 * 60
_NEWS_DEADLINE = None
# Un precio cuya última barra tiene más de esta antigüedad (días naturales) se publica marcado `stale` (cubre fin de semana
# largo + festivo; un valor deslistado o congelado en Yahoo deja de pasar por "de hoy").
STALE_BAR_DAYS = 7
# Una fila arrastrada del feed anterior (el símbolo falló hoy) se deja de arrastrar pasados estos días: mejor que desaparezca
# (y lo detecte el sanity-check) que enseñar un precio de hace semanas como si fuera vivo.
STALE_CARRY_MAX_DAYS = 30
# Fundamentales de Yahoo reutilizados del feed anterior (Yahoo falla): se conservan como mucho este tiempo.
PROFILE_MAX_REUSE_DAYS = 60
# Tope por feed: tiempo total (un servidor que gotea bytes no puede alargarlo) y tamaño.
FEED_MAX_SECONDS = 20
FEED_MAX_BYTES = 3_000_000


def _drop_phantom_bars(hist, max_dev=0.15):
    """Yahoo a veces devuelve una barra 'fantasma' (volumen 0, O=H=L=C) con un salto >15 % respecto a AMBOS vecinos
    (p. ej. SWDA.L 2025-10-24: +34 %/-24 %). Contamina volatilidad y gráficos; se descarta. La primera/última barra solo
    tiene un vecino: se compara con ese."""
    try:
        if hist is None or len(hist) < 3 or not {"Open", "High", "Low", "Close", "Volume"}.issubset(hist.columns):
            return hist
        c = hist["Close"].astype(float)
        keep, n = [], len(hist)
        for i in range(n):
            row = hist.iloc[i]
            flat = (float(row["Volume"] or 0) == 0 and float(row["Open"]) == float(row["High"]) == float(row["Low"]) == float(row["Close"]))
            if flat:
                # Interior bars are compared with BOTH neighbours; the first/last bar with the single one it has (a phantom
                # LAST bar would otherwise become "today's price"). A real >15 % day never has volume 0 and O=H=L=C.
                nbrs = [float(c.iloc[j]) for j in (i - 1, i + 1) if 0 <= j < n]
                if nbrs and all(a and abs(float(c.iloc[i]) / a - 1) > max_dev for a in nbrs):
                    keep.append(False)
                    continue
            keep.append(True)
        return hist[keep] if not all(keep) else hist
    except Exception:
        return hist


# Cotizaciones en la subunidad de la divisa (peniques, centavos...): el precio es 100 veces el de la divisa mayor.
# Distingue mayúsculas a propósito: «GBp» (peniques) y «GBP» (libras) son cosas distintas.
PRICE_UNIT_DIVISORS = {"GBp": 100, "GBX": 100, "ZAc": 100, "ILA": 100}


def price_unit_divisor(currency):
    return PRICE_UNIT_DIVISORS.get(currency, 1)


def _tag_currency(hist, ticker):
    """Guarda en `hist.attrs["currency"]` la divisa de cotización TAL CUAL la da Yahoo (p. ej. «GBp»). Sale de
    `history_metadata`, que `history()` ya ha cargado: no cuesta una petición extra. Nunca lanza."""
    try:
        cur = ticker.history_metadata.get("currency")
        if isinstance(cur, str) and re.fullmatch(r"[A-Za-z]{3,4}", cur):
            hist.attrs["currency"] = cur
    except Exception:
        pass


def _is_rate_limit(exc):
    """¿Es un 429 de Yahoo? yfinance lo lanza como YFRateLimitError; si la librería cambia, se reconoce también por el texto."""
    if isinstance(exc, getattr(yf_exceptions, "YFRateLimitError", ())):
        return True
    txt = f"{type(exc).__name__} {exc}".lower()
    return "too many requests" in txt or "rate limit" in txt or "429" in txt


class YahooStop(RuntimeError):
    """No se hace (más) trabajo contra Yahoo en este run: abandonado por 429 o presupuesto de tiempo agotado."""


def _yf_pace():
    """Antes de CADA petición a Yahoo: separación mínima entre peticiones y una pausa cada YF_BURST_SIZE. Lanza si ya se abandonó
    Yahoo por 429 (no se hace ninguna petición más) o si se agotó el presupuesto de tiempo."""
    global _YF_LAST_REQ, _YF_REQS
    if _YF_ABANDONED:
        raise YahooStop("Yahoo limita (429): se abandona para el resto del run")
    if _budget_exhausted(_DEADLINE):
        raise YahooStop('presupuesto de tiempo de fetch agotado')
    wait = YF_REQ_GAP[0] + random.random() * (YF_REQ_GAP[1] - YF_REQ_GAP[0]) - (time.monotonic() - _YF_LAST_REQ)
    if wait > 0:
        time.sleep(wait)
    _YF_REQS += 1
    if _YF_REQS % YF_BURST_SIZE == 0:
        time.sleep(YF_BURST_PAUSE)
    _YF_LAST_REQ = time.monotonic()


def _yf_ok():
    """Una respuesta buena de Yahoo corta la racha de 429."""
    global _YF_429_CONSECUTIVE
    _YF_429_CONSECUTIVE = 0


def _yf_rate_limited(symbol, pause=True):
    """Registra un 429: pausa larga con jitter (recortada al presupuesto que quede) o, pasados los topes, abandona Yahoo. Devuelve True si
    se puede reintentar. `pause=False` cuando no queda ningún intento (se cuenta el 429 pero no se espera en balde)."""
    global _YF_429_CONSECUTIVE, _YF_429_TOTAL, _YF_ABANDONED
    _YF_429_CONSECUTIVE += 1
    _YF_429_TOTAL += 1
    if _YF_429_CONSECUTIVE >= YF_RATE_LIMIT_MAX_CONSECUTIVE or _YF_429_TOTAL >= YF_RATE_LIMIT_MAX_TOTAL:
        _YF_ABANDONED = True
        print(f"  ! Yahoo responde 429 ({_YF_429_CONSECUTIVE} seguidos, {_YF_429_TOTAL} en total, último en {symbol}): "
              "se abandona Yahoo en este run (las filas se arrastran del feed anterior)", file=sys.stderr)
        return False
    if pause:
        secs = min(random.uniform(*YF_RATE_LIMIT_PAUSE), max(0.0, _DEADLINE - time.monotonic()))
        print(f"  ! Yahoo responde 429 en {symbol}: pausa de {secs:.0f} s ({_YF_429_CONSECUTIVE}/{YF_RATE_LIMIT_MAX_CONSECUTIVE} seguidos)", file=sys.stderr)
        time.sleep(secs)
    return True


def yf_history(symbol, tries=3, **kw):
    """yf.Ticker(symbol).history(**kw) with retries on exceptions AND on empty results.
    Returns a DataFrame (possibly empty); raises only if every attempt raised.
    Un 429 se trata aparte (pausa larga y, si persiste, abandono de Yahoo): ver _yf_rate_limited."""
    global _YF_FAIL_STREAK
    if _budget_exhausted(_DEADLINE):
        raise TimeoutError('presupuesto de tiempo de fetch agotado')
    last_exc, hist = None, None
    attempts = 1 if _YF_FAIL_STREAK >= 15 else tries
    for i in range(attempts):
        limited = False
        try:
            _yf_pace()
            tk = yf.Ticker(symbol)
            hist = raw = tk.history(**kw)
            hist = _drop_phantom_bars(hist.dropna(subset=["Close"]))
            if kw.get("keepna"):    # filas que Yahoo trae sin precio: la sesión existe (no es lo mismo que un día que ya no trae)
                hist.attrs["null_days"] = [d.strftime("%Y-%m-%d") for d in raw.index[raw["Close"].isna()]] if len(raw) else []
            _yf_ok()
            if not hist.empty:
                _YF_FAIL_STREAK = 0
                _tag_currency(hist, tk)
                return hist
        except Exception as e:  # network, rate limit, parsing...
            last_exc = e
            if isinstance(e, YahooStop):
                break               # Yahoo ya abandonado o presupuesto agotado: no hay nada que reintentar
            limited = _is_rate_limit(e)
        if limited:
            if not _yf_rate_limited(symbol, pause=i < attempts - 1):
                break
            continue
        if i < attempts - 1:
            time.sleep(random.uniform(0.5, 1.0 * 2 ** (i + 1)))
    _YF_FAIL_STREAK += 1
    if last_exc is not None and hist is None:
        raise last_exc
    return hist


# --- Eficiencia sin cambiar datos (FIXES_FETCH_FASE1) -----------------------------------------------------------------------------------
# AX-06. Antes del primer history() de cada símbolo, yfinance pide `chart?range=1d` SOLO para saber su zona horaria, salvo que ya la tenga
# en su caché local (`tkr-tz.db`). En un runner nuevo esa caché está vacía: +1 petición por símbolo y run, sin ningún dato a cambio. Con la
# variable YF_CACHE_DIR los workflows apuntan las cachés de yfinance a una carpeta de ${{ runner.temp }} y conservan entre runs SOLO
# `tkr-tz.db` (símbolo -> zona IANA de símbolos públicos; nunca cookies.db ni isin-tkr.db). yfinance valida la zona leída
# (utils.is_valid_timezone) y, si no vale, la vuelve a pedir; una base ilegible se borra aquí antes de usarla (= runner nuevo, lo de siempre).
# Sin la variable no cambia nada.
YF_CACHE_ENV = "YF_CACHE_DIR"
YF_TZ_DB = "tkr-tz.db"


def _tz_db_count(path):
    """Símbolos con zona guardada en la base `path` (sqlite de la librería estándar, solo lectura). None si no existe; lanza si no se lee."""
    import sqlite3
    if not os.path.isfile(path):
        return None
    con = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(path), uri=True)
    try:
        if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("quick_check")
        return int(con.execute("SELECT COUNT(*) FROM _tz_kv").fetchone()[0])
    finally:
        con.close()


def tz_cache_size(cache_dir):
    """Símbolos en la caché de zona horaria de `cache_dir`, o None (sin caché, o no se puede leer). Nunca lanza; no hace peticiones."""
    if not cache_dir:
        return None
    try:
        return _tz_db_count(os.path.join(cache_dir, YF_TZ_DB))
    except Exception:  # noqa: BLE001
        return None


def configure_yf_cache(environ=None):
    """Si YF_CACHE_DIR está definida, apunta ahí las cachés de yfinance (antes de crear ningún Ticker) y devuelve la carpeta; si no, None y
    yfinance sigue con su carpeta de siempre. Una `tkr-tz.db` restaurada que no se puede leer se borra (con su -wal/-shm): yfinance empieza
    de cero, como en un runner nuevo. Nunca lanza."""
    path = str((os.environ if environ is None else environ).get(YF_CACHE_ENV) or "").strip()
    if not path:
        return None
    try:
        os.makedirs(path, exist_ok=True)
        db = os.path.join(path, YF_TZ_DB)
        try:
            _tz_db_count(db)
        except Exception as e:  # noqa: BLE001
            print(f"  ! caché de zona horaria ilegible ({type(e).__name__}): se borra y se empieza de cero", file=sys.stderr)
            for suffix in ("", "-wal", "-shm"):
                with contextlib.suppress(OSError):
                    os.remove(db + suffix)
        yf.set_tz_cache_location(path)
        return path
    except Exception as e:  # noqa: BLE001 - la caché es una optimización: sin ella el run es el de siempre
        print(f"  ! caché de yfinance: no se pudo usar {YF_CACHE_ENV} ({type(e).__name__}): se sigue sin caché persistente", file=sys.stderr)
        return None


# AX-10 (solo log, NO se publica): peticiones HTTP REALES a Yahoo. `_YF_REQS` cuenta llamadas con ritmo (un history() puede costar 2
# peticiones y un `info` 3). Se cuenta envolviendo YfData.get/post de yfinance (las respuestas de su caché lru no pasan por ahí), como la
# sonda AUD5. No cuenta la obtención de cookie y crumb (1-3 por proceso, va por la sesión directamente).
def yahoo_http_kind(url, params=None):
    """Clase de una petición de yfinance por su URL (sin parámetros de sesión): chart:<rango>, quoteSummary, quote, timeseries u otro."""
    u = str(url)
    if "/v8/finance/chart/" in u:
        rng = (params or {}).get("range") if isinstance(params, dict) else None
        return "chart:" + (str(rng) if rng else "periodo")
    for key in ("quoteSummary", "timeseries", "search"):
        if key in u:
            return key
    if "/v7/finance/quote" in u:
        return "quote"
    return "otro"


class YahooHttpCount:
    """Context manager: cuenta en `by` las peticiones HTTP reales de yfinance por clase (yahoo_http_kind). Restaura los métodos al salir,
    pase lo que pase. Sin yfinance.data.YfData (otra versión) no cuenta nada y no rompe nada."""

    def __init__(self):
        from collections import Counter
        self.by = Counter()
        self._saved = []

    @property
    def total(self):
        return sum(self.by.values())

    def summary(self):
        return ", ".join(f"{k} {v}" for k, v in sorted(self.by.items())) or "ninguna"

    def __enter__(self):
        try:
            from yfinance.data import YfData
        except Exception:  # noqa: BLE001
            return self
        # posición de `params` tras `url`: get(url, params, ...) y post(url, body, params, ...)
        for name, ppos in (("get", 0), ("post", 1)):
            orig = getattr(YfData, name, None)
            if orig is None:
                continue

            def counted(self_, url, *a, _orig=orig, _ppos=ppos, **k):
                params = k["params"] if "params" in k else (a[_ppos] if len(a) > _ppos else None)
                self.by[yahoo_http_kind(url, params)] += 1
                return _orig(self_, url, *a, **k)
            self._saved.append((YfData, name, orig))
            setattr(YfData, name, counted)
        return self

    def __exit__(self, *exc):
        for cls, name, orig in reversed(self._saved):
            setattr(cls, name, orig)
        self._saved = []
        return False


def fetch_symbol(symbol):
    """Returns price / 1-day change / 7-day change / volume ratio for a yfinance symbol."""
    try:
        hist = yf_history(symbol, period="8d", interval="1d")
        _SPLITS[symbol] = splits.from_history(hist)
        currency = hist.attrs.get("currency")  # antes del dropna: así no depende de que pandas propague attrs
        hist = hist.dropna(subset=["Close"])  # a NaN last close would become null in the feed and break the charts
        if hist.empty or len(hist) < 2:
            print(f"  ! no data for {symbol}", file=sys.stderr)
            return None
        last = float(hist["Close"].iloc[-1])
        prev = float(hist["Close"].iloc[-2])
        week_ago = float(hist["Close"].iloc[0])
        if not (math.isfinite(last) and last > 0):  # un Close 0/negativo de Yahoo no es un precio: mejor «sin datos» (se arrastra la fila anterior)
            print(f"  ! {symbol}: último cierre no válido ({last}): se trata como sin datos", file=sys.stderr)
            return None
        # un cierre de referencia ≤ 0 (WTI, 2020-04-20: -37) no es base de una variación: sin dato en vez de -148 %
        change_pct = (last / prev - 1) * 100 if prev > 0 else None
        change_pct_7d = (last / week_ago - 1) * 100 if week_ago > 0 else None
        vol = float(hist["Volume"].iloc[-1]) if "Volume" in hist else None
        avg_vol = float(hist["Volume"].mean()) if "Volume" in hist else None
        vol_ratio = (vol / avg_vol) if (vol and avg_vol) else None
        out = {
            "price": round(last, 4),
            "change_pct": round(change_pct, 2) if change_pct is not None else None,
            "change_pct_7d": round(change_pct_7d, 2) if change_pct_7d is not None else None,
            "volume_ratio": round(vol_ratio, 2) if vol_ratio else None,
            "sparkline": [round(float(c), 4) for c in hist["Close"].tolist()],
        }
        if isinstance(currency, str) and re.fullmatch(r"[A-Za-z]{3,4}", currency):
            out["currency"] = currency                            # tal cual («GBp» ≠ «GBP»); el .upper() solo para consultar tipos de cambio
            out["price_unit_divisor"] = price_unit_divisor(currency)
        try:  # fecha de la última barra: permite detectar precios congelados / símbolos deslistados
            as_of = hist.index[-1].strftime("%Y-%m-%d")
            out["as_of"] = as_of
            age = (datetime.now(timezone.utc).date() - datetime.strptime(as_of, "%Y-%m-%d").date()).days
            if age > STALE_BAR_DAYS:
                out["stale"] = True
                out["stale_since"] = as_of
                print(f"  ! {symbol}: la última barra es del {as_of} ({age} días): se publica marcada como antigua", file=sys.stderr)
        except Exception:
            pass
        return out
    except Exception as e:
        print(f"  ! failed {symbol}: {e}", file=sys.stderr)
        return None


def _carry_previous_row(symbol, name, extra, old, today=None):
    """Fila del feed anterior para un símbolo que hoy ha fallado, marcada `stale` (+ `stale_since`). None si no hay fila
    anterior utilizable o lleva más de STALE_CARRY_MAX_DAYS arrastrándose. Antes el símbolo simplemente desaparecía del
    feed: el dashboard perdía la acción (y sus posiciones/Explorar) sin ningún aviso."""
    if not isinstance(old, dict) or not isinstance(old.get("price"), (int, float)) or isinstance(old.get("price"), bool):
        return None
    today = today or datetime.now(timezone.utc).date()
    since = str(old.get("stale_since") or old.get("as_of") or today.isoformat())[:10]
    try:
        if (today - datetime.strptime(since, "%Y-%m-%d").date()).days > STALE_CARRY_MAX_DAYS:
            return None
    except ValueError:
        since = today.isoformat()
    row = dict(old)
    row["name"] = name
    if extra:
        row["region"] = extra[0]
    row["stale"] = True
    row["stale_since"] = since
    row.pop("intraday", None)  # el intradía de ayer engañaría en el gráfico 1D
    return row


def build_list(items, prev_rows=None):
    prev_by = {r.get("symbol"): r for r in (prev_rows or []) if isinstance(r, dict)}
    out = []
    for entry in items:
        symbol, name = entry[0], entry[1]
        extra = entry[2:]
        data = fetch_symbol(symbol)
        if data:
            row = {"symbol": symbol, "name": name, **data}
            if extra:
                row["region"] = extra[0]
            out.append(row)
        else:
            row = _carry_previous_row(symbol, name, extra, prev_by.get(symbol))
            if row:
                print(f"  ! {symbol}: sin datos hoy, se conserva la fila del feed anterior marcada como antigua (desde {row['stale_since']})", file=sys.stderr)
                out.append(row)
    return out


def downsample_history(history, daily_years=5):
    """
    Keeps true daily resolution for the most recent `daily_years` years (enough for
    every client-side range up to and including 5Y), and collapses anything older than
    that to one point per calendar month (the last trading day of that month) for the
    ALL/MAX range. A 60-year-old daily point is visually indistinguishable from a
    monthly one on a chart that wide, but costs 20x+ more bytes -- this is what keeps
    data.json under jsDelivr's 20MB hard serving limit as "max" period history
    accumulates decades of data for long-listed symbols (added 14/Sep/2026, see the
    commit message for the size numbers that prompted this).
    """
    if not history:
        return history
    hist = sorted(history, key=lambda h: h["date"])
    cutoff = (datetime.now() - timedelta(days=daily_years * 365)).strftime("%Y-%m-%d")
    older = [h for h in hist if h["date"] < cutoff]
    recent = [h for h in hist if h["date"] >= cutoff]
    monthly = {}
    for h in older:
        monthly[h["date"][:7]] = h  # last date seen per YYYY-MM wins (hist is date-sorted)
    return list(monthly.values()) + recent


def fetch_full_history(symbol, period="max"):
    """Full available daily history for the interactive stock-detail chart (1M/6M/YTD/1Y/
    5Y/ALL are sliced client-side from this single series). "max" -- the same span Yahoo
    Finance's own "Max" button shows -- not a fixed window, so "ALL" is genuinely all of
    it (was capped at 5y, then 10y, both of which could silently equal "5Y"/"10Y" for
    long-listed symbols; "max" has no such ceiling). The raw "max" series is downsampled
    via downsample_history() before being returned -- see that function's docstring.

    Each point also carries open/high/low/volume alongside close (added so the
    dashboard's chart tooltip can show a real OHLC breakdown instead of just the
    close) -- purely additive, so older code that only reads `close` is unaffected.
    Volume is occasionally NaN for some symbols/venues; left as-is and cleaned up by
    sanitize_for_json() below rather than special-cased here."""
    try:
        hist = yf_history(symbol, period=period, interval="1d")
        hist = hist.dropna(subset=["Close"])
        if hist.empty:
            return []
        _SPLITS[symbol] = splits.from_history(hist)
        if period == "max":
            _FULL_SERIES[symbol] = hist.copy()     # AX-08 (parcial): compute_fund_analytics la reutiliza en vez de pedirla otra vez
        points = [
            {
                "date": idx.strftime("%Y-%m-%d"),
                "close": round(float(row["Close"]), 4),
                "open": round(float(row["Open"]), 4),
                "high": round(float(row["High"]), 4),
                "low": round(float(row["Low"]), 4),
                "volume": float(row["Volume"]) if row.get("Volume") is not None else None,
            }
            for idx, row in hist.iterrows()
        ]
        return downsample_history(points)
    except Exception as e:
        print(f"  ! full history failed for {symbol}: {e}", file=sys.stderr)
        return []


# Serie diaria `max` de cada símbolo tal y como la devolvió yf_history (tras quitar cierres vacíos) en ESTE run (AX-08, parte con salida
# idéntica demostrable). Hoy solo la lee compute_fund_analytics: pedía otra vez la misma serie (mismos argumentos) de los 4 ETF de `funds`
# que attach_histories ya había descargado. Solo se guarda una serie no vacía; si no está, se pide como siempre.
_FULL_SERIES = {}

_SPLITS = {}        # símbolo -> [[fecha, ratio]] de su última descarga diaria (lo lee hold_jumps)

_INTRADAY_TZ = {}   # símbolo -> zona horaria IANA de las barras de su último fetch_intraday_history (la lee attach_histories)
_TZ_NAME_RE = re.compile(r"^(?:UTC|[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+){1,2})$")


def fetch_intraday_history(symbol):
    """
    Real intraday bars for the 1D chart (5-minute bars, including pre/post market),
    the same kind of data Yahoo Finance's own 1D chart uses. Yahoo only keeps this
    granularity for a short window, so we ask for the last 2 days and keep whatever
    comes back (usually just the most recent session).
    """
    try:
        hist = yf_history(symbol, tries=2, period="2d", interval="5m", prepost=True)
        hist = hist.dropna(subset=["Close"])
        if hist.empty:
            return []
        _INTRADAY_TZ.pop(symbol, None)
        tz = str(getattr(hist.index, "tz", None) or "")      # yfinance deja el índice en la hora local del mercado
        if _TZ_NAME_RE.match(tz):
            _INTRADAY_TZ[symbol] = tz
        return [
            {"time": idx.strftime("%Y-%m-%d %H:%M"), "close": round(float(row["Close"]), 4)}
            for idx, row in hist.iterrows()
        ]
    except Exception as e:
        print(f"  ! intraday history failed for {symbol}: {e}", file=sys.stderr)
        return []


def attach_histories(items, prev_rows=None):
    """Attaches full ('max') daily history + intraday 5-min bars to any list of items
    that have a 'symbol' key (stocks, indices, forex, commodities, funds).
    If Yahoo returns no daily history for a symbol today, the previous feed's history is reused (flagged
    `history_stale`) instead of publishing an empty chart: it only lacks the latest days. Intraday is never reused
    (yesterday's 5-minute bars would pass for today's session)."""
    prev_by = {r.get("symbol"): r for r in (prev_rows or []) if isinstance(r, dict)}
    for s in items:
        h = fetch_full_history(s["symbol"])
        if not h:
            old_h = (prev_by.get(s["symbol"]) or {}).get("history")
            if isinstance(old_h, list) and old_h:
                h = old_h
                s["history_stale"] = True
                print(f"  ! {s['symbol']}: sin histórico hoy, se reutiliza el del feed anterior (history_stale)", file=sys.stderr)
        s["history"] = h
        _INTRADAY_TZ.pop(s["symbol"], None)
        s["intraday"] = fetch_intraday_history(s["symbol"])
        # `time` de cada barra es la hora local del mercado, sin zona: `intraday_tz` (IANA, p. ej. America/New_York) dice cuál, para que el
        # cliente pueda alinear mercados distintos (BE-20). Aditivo: el formato de `time` no cambia.
        if s["intraday"] and _INTRADAY_TZ.get(s["symbol"]):
            s["intraday_tz"] = _INTRADAY_TZ[s["symbol"]]
    return items


PROFILE_FIELDS = ("sector", "industry", "employees", "market_cap", "enterprise_value", "cap_currency",
                  "pe_trailing", "pe_forward", "ev_ebitda", "profit_margin", "operating_margin", "beta",
                  "insiders_pct", "dividend_yield", "dividend_rate", "dividend_5y_avg",
                  "ebitda", "quarterly_earnings_growth", "total_cash", "total_debt", "financial_currency",
                  # añadidos para el veredicto del dashboard (todos opcionales; un campo ausente simplemente no puntúa)
                  "peg", "ps", "pb", "ev_revenue", "gross_margin", "revenue_growth", "roe", "free_cashflow",
                  "target_mean", "analyst_count", "recommendation_mean")


def parse_stock_profile(info):
    """Pure parser of yfinance's Ticker.info (the data behind Yahoo's Profile / Statistics pages).
    Returns {sector, industry, employees, market_cap, enterprise_value, cap_currency} with ONLY the fields that
    are present and plausible (a missing/garbage field is simply omitted, never null-filled), or {} if info is
    not a dict. Market cap and EV keep Yahoo's own figures (the dashboard formats them like Yahoo: 3.21T, 52.37B)."""
    out = {}
    if not isinstance(info, dict):
        return out

    def _num(v, positive=True):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        if positive and v <= 0:
            return None
        return v

    for key, src in (("sector", "sector"), ("industry", "industry")):
        v = info.get(src)
        if isinstance(v, str) and v.strip() and len(v.strip()) <= 80:
            out[key] = v.strip()
    emp = _num(info.get("fullTimeEmployees"))
    if emp is not None and emp < 5_000_000:
        out["employees"] = int(emp)
    cap = _num(info.get("marketCap"))
    if cap is not None:
        out["market_cap"] = int(cap)
        ev = _num(info.get("enterpriseValue"), positive=False)  # a net-cash giant can have a (rare) negative EV
        if ev is not None and ev != 0:
            out["enterprise_value"] = int(ev)
    cur = info.get("currency")
    if "market_cap" in out and isinstance(cur, str) and re.fullmatch(r"[A-Za-z]{3}", cur.strip()):
        out["cap_currency"] = cur.strip().upper()

    # --- valuation / profitability / risk / ownership (Yahoo "Statistics" page). Ratios are published as Yahoo
    # shows them: multiples as plain numbers, margins / insiders / yields as PERCENT (27.04 = 27.04 %).
    # Loss-making companies have no P/E or EV/EBITDA on Yahoo: those fields are simply omitted (the dashboard shows "—").
    for key, src in (("pe_trailing", "trailingPE"), ("pe_forward", "forwardPE"), ("ev_ebitda", "enterpriseToEbitda")):
        v = _num(info.get(src))  # "Infinity" strings (a known Yahoo quirk) and non-positive values are dropped
        if v is not None and v < 10000:
            out[key] = round(float(v), 2)
    for key, src in (("profit_margin", "profitMargins"), ("operating_margin", "operatingMargins")):
        v = _num(info.get(src), positive=False)  # a fraction: 0.27 -> 27 %; negative margins are legitimate
        if v is not None and -50 <= v <= 5:
            out[key] = round(float(v) * 100, 2)
    b = _num(info.get("beta"), positive=False)
    if b is not None and abs(b) < 20:
        out["beta"] = round(float(b), 2)
    ins = _num(info.get("heldPercentInsiders"), positive=False)  # fraction 0-1
    if ins is not None and 0 <= ins <= 1:
        out["insiders_pct"] = round(float(ins) * 100, 2)

    # Income statement / balance sheet (Yahoo "Financial Highlights"). These are expressed in the company's REPORTING
    # currency (`financialCurrency`, e.g. TWD for TSM, EUR for ASML), which can differ from the quote currency, so it is
    # published next to them. EBITDA may be negative (legitimate); cash and debt are >= 0.
    eb = _num(info.get("ebitda"), positive=False)
    if eb is not None and eb != 0:
        out["ebitda"] = int(eb)
    qg = _num(info.get("earningsQuarterlyGrowth"), positive=False)  # fraction: 0.12 -> +12 % year over year
    if qg is not None and -10 <= qg <= 100:
        out["quarterly_earnings_growth"] = round(float(qg) * 100, 2)
    for key, src in (("total_cash", "totalCash"), ("total_debt", "totalDebt")):
        v = _num(info.get(src), positive=False)
        if v is not None and v >= 0:
            out[key] = int(v)
    # Crecimiento y rentabilidad (fracciones de Yahoo -> %). Los límites solo descartan basura, no datos raros pero reales.
    gm = _num(info.get("grossMargins"), positive=False)
    if gm is not None and -1 <= gm <= 1:
        out["gross_margin"] = round(float(gm) * 100, 2)
    rg = _num(info.get("revenueGrowth"), positive=False)  # trimestre a/a
    if rg is not None and -0.9 <= rg <= 10:
        out["revenue_growth"] = round(float(rg) * 100, 2)
    roe = _num(info.get("returnOnEquity"), positive=False)
    if roe is not None and -20 <= roe <= 20:
        out["roe"] = round(float(roe) * 100, 2)
    fcf = _num(info.get("freeCashflow"), positive=False)  # en la divisa de reporte, como EBITDA/caja/deuda
    if fcf is not None and fcf != 0:
        out["free_cashflow"] = int(fcf)
    # Consenso de analistas. El precio objetivo se publica solo si es coherente con el precio (0,2x-5x): en algunos ADR Yahoo
    # lo da en otra divisa y compararlo con el precio daría una "subida potencial" absurda.
    px = _num(info.get("currentPrice")) or _num(info.get("regularMarketPrice")) or _num(info.get("previousClose"))
    tgt = _num(info.get("targetMeanPrice"))
    if tgt is not None and px is not None and 0.2 < tgt / px < 5:
        out["target_mean"] = round(float(tgt), 2)
    na = _num(info.get("numberOfAnalystOpinions"))
    if na is not None and 1 <= na <= 200:
        out["analyst_count"] = int(na)
    rm = _num(info.get("recommendationMean"))
    if rm is not None and 1 <= rm <= 5:
        out["recommendation_mean"] = round(float(rm), 2)
    fcur = info.get("financialCurrency")
    if any(k in out for k in ("ebitda", "total_cash", "total_debt", "free_cashflow")) and isinstance(fcur, str) and re.fullmatch(r"[A-Za-z]{3}", fcur.strip()):
        out["financial_currency"] = fcur.strip().upper()

    # Dividends. Yahoo/yfinance have changed the scale of `dividendYield` (fraction vs percent) in the past, so the
    # current yield is derived from the annual rate and the price first (scale-proof), then from the trailing
    # fraction, and only then from `dividendYield` itself.
    rate = _num(info.get("dividendRate"))
    price = _num(info.get("currentPrice")) or _num(info.get("regularMarketPrice")) or _num(info.get("previousClose"))
    cur_yield = None
    if rate is not None and price is not None:
        cur_yield = rate / price * 100
    if cur_yield is None:
        tay = _num(info.get("trailingAnnualDividendYield"))
        if tay is not None:
            cur_yield = tay * 100
    if cur_yield is None:
        dy = _num(info.get("dividendYield"))
        if dy is not None:
            cur_yield = dy * 100 if dy <= 0.02 else dy
    if cur_yield is not None and 0 < cur_yield <= 30:
        out["dividend_yield"] = round(float(cur_yield), 2)
        if rate is not None:
            out["dividend_rate"] = round(float(rate), 4)
    elif "market_cap" in out and cur_yield is None:
        out["dividend_yield"] = 0.0  # Yahoo omits every dividend key for non-payers
    avg5 = _num(info.get("fiveYearAvgDividendYield"))  # already a percent on Yahoo (0.52 = 0.52 %)
    if avg5 is not None and avg5 <= 30:
        out["dividend_5y_avg"] = round(float(avg5), 2)
    return out


# Yahoo's own "Valuation Measures" table (Statistics page). yfinance >= 1.7 exposes it as Ticker.valuation / get_valuation_measures():
# it comes from the fundamentals-timeseries API and its "Current" column is exactly what the website shows. `Ticker.info`
# (quoteSummary) is NOT the same source: for ADRs it returns an Enterprise Value in the wrong currency (ASML 37.98T, TSM 16.4T
# vs. the 660B / 1.93T the website shows) and P/E / market cap computed at a different moment.
_VALUATION_LABELS = (("market_cap", "Market Cap"), ("enterprise_value", "Enterprise Value"), ("pe_trailing", "Trailing P/E"),
                     ("pe_forward", "Forward P/E"), ("ev_ebitda", "Enterprise Value/EBITDA"),
                     ("peg", "PEG Ratio (5yr expected)"), ("ps", "Price/Sales"), ("pb", "Price/Book"),
                     ("ev_revenue", "Enterprise Value/Revenue"))


def parse_valuation_measures(df, require_cap=True):
    """Pure parser of Ticker.get_valuation_measures(): the "Current" column -> {market_cap, enterprise_value, pe_trailing,
    pe_forward, ev_ebitda} with ONLY the plausible values present. {} when the table is missing/empty or has no market cap
    (then the caller keeps what `info` said). Never raises.
    `require_cap=False` (D-01c): sin capitalización devuelve igualmente las demás medidas plausibles (mismos filtros), SIN `market_cap`;
    decidir si eso vale es cosa de quien llama (_valuation_without_cap). Por defecto, el contrato de siempre."""
    out = {}
    try:
        if df is None or getattr(df, "empty", True) or "Current" not in df.columns:
            return out
        col = df["Current"]

        def num(label):
            if label not in df.index:
                return None
            try:
                v = float(col[label])
            except (TypeError, ValueError):
                return None
            return v if math.isfinite(v) else None

        mc = num("Market Cap")
        if mc is not None and mc > 0:
            out["market_cap"] = int(mc)
        elif require_cap:
            return out
        ev = num("Enterprise Value")
        if ev is not None and ev != 0:
            out["enterprise_value"] = int(ev)
        for key, label in (("pe_trailing", "Trailing P/E"), ("pe_forward", "Forward P/E"), ("ev_ebitda", "Enterprise Value/EBITDA"),
                           ("peg", "PEG Ratio (5yr expected)"), ("ps", "Price/Sales"), ("pb", "Price/Book"),
                           ("ev_revenue", "Enterprise Value/Revenue")):
            v = num(label)
            if v is not None and 0 < v < 10000:
                out[key] = round(v, 2)
    except Exception:
        return {}
    return out


# Nombres cortos del resumen de run por medida (D-01c), en el orden de _VALUATION_LABELS.
_VALUATION_SHORT = {"market_cap": "Market Cap", "enterprise_value": "EV", "pe_trailing": "P/E", "pe_forward": "Forward P/E",
                    "ev_ebitda": "EV/EBITDA", "peg": "PEG", "ps": "P/S", "pb": "P/B", "ev_revenue": "EV/Revenue"}


def _valuation_present(df):
    """Claves de _VALUATION_LABELS cuya fila trae un número finito en la columna `Current` (lo que yfinance 1.7.0 deja en NaN es una
    medida sin dato). Solo presencia: ni valores ni plausibilidad. () ante cualquier cosa rara. Nunca lanza."""
    try:
        if df is None or getattr(df, "empty", True) or "Current" not in df.columns:
            return ()
        col = df["Current"]
        out = []
        for key, label in _VALUATION_LABELS:
            if label not in df.index:
                continue
            try:
                v = float(col[label])
            except (TypeError, ValueError):
                continue
            if math.isfinite(v):
                out.append(key)
        return tuple(out)
    except Exception:  # noqa: BLE001
        return ()


def _valuation_measures_diag(df, symbol):
    """Una línea (la imprime quien imprimió el diagnóstico HTTP, así que sale una vez por run y con el mismo símbolo): qué medidas de la
    columna `Current` traen valor y cuáles no. Solo nombres, jamás cifras. Sin petición: usa el DataFrame que ya se tiene."""
    head = f"  tabla de valoración, medidas (1 por run, {symbol}):"
    if df is None:
        print(f"{head} sin tabla (la llamada lanzó)", file=sys.stderr)
        return
    con = set(_valuation_present(df))
    yes = [label for key, label in _VALUATION_LABELS if key in con]
    no = [label for key, label in _VALUATION_LABELS if key not in con]
    print(f"{head} con valor: {', '.join(yes) or 'ninguna'}; sin valor: {', '.join(no) or 'ninguna'}", file=sys.stderr)


_VALUATION_CORE = ("enterprise_value", "pe_trailing", "pe_forward", "ev_ebitda")


def _val_usable(val, cap=None):
    """A valuation table counts only with a market cap AND at least one of the core measures (EV, P/Es, EV/EBITDA): a reply with just
    the market cap (or only P/S, P/B...) is a partial / throttled answer, and trusting it would erase good P/E / EV figures.
    `cap` (D-01c): capitalización de `info` que sustituye a la de la tabla cuando esta no la trae; solo para decidir. Sin `cap`
    (por defecto) es la regla de siempre."""
    if not val or not any(k in val for k in _VALUATION_CORE):
        return False
    if "market_cap" in val:
        return True
    return isinstance(cap, (int, float)) and not isinstance(cap, bool) and math.isfinite(cap) and cap > 0


def merge_valuation(prof, val, cap_from_info=False):
    """Vía de la tabla (D-01/D-01c). Desde FIXES_VALORACION_DESDE_INFO SOLO se usa en el caso D: el `info` del símbolo no trae ninguna
    medida de valoración salvo, quizá, la capitalización. Cuando `info` sí las trae, decide decide_valuation (lo de `info` tal cual,
    huecos desde la tabla, ADR aparte) y esta función no interviene.
    Dentro de esa vía, sin cambios: las cifras de una tabla utilizable mandan sobre `prof`; una medida que la tabla no trae se quita (el
    dashboard muestra «—»); sin tabla utilizable (val vacío) `prof` vuelve intacto.
    `cap_from_info=True` (D-01c, tabla sin capitalización): la capitalización publicada es la de `info` (la que ya está en `prof`)."""
    cap = prof.get("market_cap") if cap_from_info else None
    if not _val_usable(val, cap):
        return prof
    merged = dict(prof)
    for key, _ in _VALUATION_LABELS:
        if key in val:
            merged[key] = val[key]
        elif key == "market_cap" and cap is not None:
            continue
        else:
            merged.pop(key, None)
    return merged


# Banda de plausibilidad EV / capitalización: la MISMA que se aplica al EV de `info` sin tabla (fetch_stock_profile) y la del aviso
# _profile_warnings (ambos con el literal; esta constante solo la usa el camino de la tabla sin cap, D-01c).
_EV_CAP_BAND = (0.25, 4)


def _valuation_without_cap(val, info_cap):
    """D-01c. Tabla que trae medidas pero no la capitalización (`val` de parse_valuation_measures(df, require_cap=False)) -> (tabla
    utilizable sin `market_cap`, o {}; nota para el log o None). Vale solo si `info` tiene capitalización y queda alguna medida núcleo.
    Plausibilidad: un EV de la tabla fuera de la banda EV/cap de `info` se descarta, y con él EV/EBITDA y EV/Revenue de la tabla (Yahoo
    los calcula con ese EV). Nunca se calcula una razón mezclando la tabla con `info`."""
    if not val or "market_cap" in val or not _val_usable(val, info_cap):
        return {}, None
    out, note = dict(val), None
    ev = out.get("enterprise_value")
    if ev is not None and not (_EV_CAP_BAND[0] < ev / info_cap < _EV_CAP_BAND[1]):
        for k in ("enterprise_value", "ev_ebitda", "ev_revenue"):
            out.pop(k, None)
        note = (f"EV de la tabla ({ev / info_cap:.1f}x la capitalización de info) no es creíble: no se publica EV, EV/EBITDA ni "
                f"EV/Revenue de la tabla")
    if not _val_usable(out, info_cap):
        return {}, note
    return out, note


# --- Valoración desde `info` (FIXES_VALORACION_DESDE_INFO). Sonda real del 12-12-2026: la tabla `trailing` solo trae EV/Revenue y
# EV/EBITDA (y con semanas de retraso); `info` trae las nueve medidas, actuales y coherentes con su propio precio, salvo en los ADR
# (cotizan en una moneda y reportan en otra: Yahoo mezcla ambas). Criterio del dueño: se publica lo que Yahoo sirve, tal cual; NUNCA se
# calcula ni se deriva una medida (ni P/E = precio/BPA, ni EV = razón x EBITDA, ni conversiones de divisa). Lo que no es coherente: «—».
_INFO_VALUATION_SRC = (("market_cap", "marketCap"), ("enterprise_value", "enterpriseValue"), ("pe_trailing", "trailingPE"),
                       ("pe_forward", "forwardPE"), ("ev_ebitda", "enterpriseToEbitda"), ("peg", "pegRatio"),
                       ("ps", "priceToSalesTrailing12Months"), ("pb", "priceToBook"), ("ev_revenue", "enterpriseToRevenue"))
_EV_RATIOS = ("ev_ebitda", "ev_revenue")


def parse_info_valuation(info):
    """Las nueve medidas de valoración de `Ticker.info`, tal cual (mismos filtros que la tabla y que parse_stock_profile: capitalización
    > 0, EV != 0, razones en (0, 10000) redondeadas a 2 decimales). Solo lectura: ninguna medida se obtiene de otras. {} si no es dict."""
    out = {}
    if not isinstance(info, dict):
        return out
    for key, src in _INFO_VALUATION_SRC:
        v = info.get(src)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            continue
        if key == "market_cap":
            if v > 0:
                out[key] = int(v)
        elif key == "enterprise_value":
            if v != 0:
                out[key] = int(v)
        elif 0 < v < 10000:
            out[key] = round(float(v), 2)
    return out


def _info_currency(info, key):
    """Código de divisa de `info[key]` TAL CUAL (3 letras; sin pasar a mayúsculas: «GBp», peniques, no es «GBP»), o None."""
    v = info.get(key) if isinstance(info, dict) else None
    if isinstance(v, str) and re.fullmatch(r"[A-Za-z]{3}", v.strip()):
        return v.strip()
    return None


def decide_valuation(info, table):
    """Medidas de valoración que se publican para un símbolo cuyo `info` trae alguna medida además de la capitalización.
    `table`: lo que parse_valuation_measures(df, require_cap=False) sacó de la tabla (puede venir vacío o a medias).
    -> (medidas publicadas, origen, notas para el log). Pura; nunca calcula una medida a partir de otras.
      * Lo que `info` trae se publica tal cual; una medida que `info` no trae y la tabla sí, la de la tabla tal cual; si ninguna la trae, «—».
      * Banda EV/capitalización (0,25-4): un EV fuera de ella no se publica, y con él las razones EV/EBITDA y EV/Revenue de la MISMA
        fuente (Yahoo las calcula con ese EV); lo descartado no se rellena desde la otra fuente. Un EV sin capitalización no se publica.
      * ADR (`currency` y `financialCurrency` presentes y distintas, sin pasar a mayúsculas: «GBp» != «GBP»): solo la capitalización
        (de `info`; de la tabla si `info` no la trae) y EV/EBITDA y EV/Revenue de la tabla (si la tabla trae un EV fuera de banda, tampoco).
      * Falta `currency` o `financialCurrency` (C): como misma moneda, con la banda y una nota.
    Origen: "info", "mismatch" (ADR) o "unknown_currency" (C)."""
    iv = parse_info_valuation(info)
    table = table if isinstance(table, dict) else {}
    notes = []
    quote_cur, fin_cur = _info_currency(info, "currency"), _info_currency(info, "financialCurrency")
    if quote_cur and fin_cur and quote_cur != fin_cur:
        # B (ADR): `info` mezcla el precio (una moneda) con los estados (otra): su P/E, P/E forward, PEG, P/S, P/B y EV no son coherentes
        # y NO se publican. Sí la capitalización (no depende de los estados) y EV/EBITDA y EV/Revenue de la tabla (Yahoo los calcula bien).
        out = {}
        if "market_cap" in iv:
            out["market_cap"] = iv["market_cap"]
        elif "market_cap" in table:
            out["market_cap"] = table["market_cap"]
        tev, cap = table.get("enterprise_value"), out.get("market_cap")
        if tev is not None and cap and not (_EV_CAP_BAND[0] < tev / cap < _EV_CAP_BAND[1]):
            notes.append(f"EV de la tabla ({tev / cap:.1f}x la capitalización) no es creíble: no se publica EV/EBITDA ni EV/Revenue")
        else:
            out.update({k: table[k] for k in _EV_RATIOS if k in table})
        notes.append(f"monedas distintas (cotiza en {quote_cur}, reporta en {fin_cur}): no se publican P/E, P/E forward, PEG, P/S, P/B "
                     f"ni EV de info; EV/EBITDA y EV/Revenue solo de la tabla")
        return out, "mismatch", notes
    out = dict(iv)
    src = {k: "info" for k in out}
    for key, _ in _VALUATION_LABELS:
        if key not in out and key in table:
            out[key], src[key] = table[key], "tabla"
    ev, cap = out.get("enterprise_value"), out.get("market_cap")
    if ev is not None and not cap:
        # Como parse_stock_profile de siempre: un EV sin capitalización no se publica (no hay con qué contrastarlo). No es prueba de
        # incoherencia, así que las razones se quedan.
        out.pop("enterprise_value")
        notes.append(f"EV de {src['enterprise_value']} sin capitalización con que contrastarlo: no se publica el EV")
    elif ev is not None and not (_EV_CAP_BAND[0] < ev / cap < _EV_CAP_BAND[1]):
        bad = src["enterprise_value"]
        for k in ("enterprise_value",) + _EV_RATIOS:
            if src.get(k) == bad:
                out.pop(k, None)
        notes.append(f"EV de {bad} ({ev / cap:.1f}x la capitalización) no es creíble: no se publica EV, EV/EBITDA ni EV/Revenue de {bad}")
    filled = [_VALUATION_SHORT[k] for k, _ in _VALUATION_LABELS if src.get(k) == "tabla" and k in out]
    if filled:
        notes.append("info no trae " + ", ".join(filled) + ": se toma de la tabla tal cual")
    if quote_cur and fin_cur:
        return out, "info", notes
    # C: falta una de las dos divisas: no se puede saber si es un ADR. Se trata como misma moneda (la banda EV/cap ya se ha aplicado).
    missing = " ni ".join(k for k, v in (("currency", quote_cur), ("financialCurrency", fin_cur)) if not v)
    notes.append(f"info sin {missing}: se trata como misma moneda (banda EV/cap activa); si es un ADR, P/E y P/B pueden mezclar monedas")
    return out, "unknown_currency", notes


# --- Diagnóstico de la tabla (D-01). yfinance 1.7.0 TRAGA las excepciones de la tabla (`YfConfig.debug.hide_exceptions = True` por
# defecto: escribe «Failed to fetch valuation measures» y devuelve una tabla vacía) y una respuesta 200 sin series útiles sale vacía sin
# ningún mensaje. Para saber por qué falla sin parchear yfinance:
# * la llamada a la tabla se hace con `hide_exceptions = False` SOLO durante esa llamada (se restaura en `finally`): un 429, un timeout o
#   un cuerpo no JSON llegan aquí como excepción y se clasifican;
# * una vez por run, el código HTTP y las claves de primer nivel de la respuesta del primer símbolo se leen de la MISMA caché lru que usa
#   yfinance (`YfData.cache_get`, misma URL y parámetros): es un acierto de caché, no una petición nueva (se comprueba con cache_info y,
#   si no lo fuese, se dice en la línea). No se imprimen valores, cuerpo, crumb, cookies ni cabeceras.
VALUATION_REASONS = ("vacía", "sin Market Cap", "sin medida núcleo")   # + "excepción:<clase>"
_VAL_DIAG_DONE = False


@contextlib.contextmanager
def _yf_raise_exceptions():
    """`yf.config.debug.hide_exceptions = False` durante el bloque y restaurado al salir, pase lo que pase. Sin `yf.config` (otra
    versión de yfinance) no hace nada."""
    dbg = getattr(getattr(yf, "config", None), "debug", None)
    if dbg is None:
        yield
        return
    prev = dbg.hide_exceptions
    dbg.hide_exceptions = False
    try:
        yield
    finally:
        dbg.hide_exceptions = prev


def _valuation_reason(df, val):
    """Motivo en clase cerrada por el que la tabla no vale, o None si vale: «vacía» (sin filas o sin columna Current), «sin Market Cap»
    (el parser no encontró una capitalización > 0) o «sin medida núcleo» (hay capitalización pero ni EV, ni P/E, ni EV/EBITDA)."""
    if _val_usable(val):
        return None
    if df is None or getattr(df, "empty", True) or "Current" not in getattr(df, "columns", ()):
        return "vacía"
    return "sin Market Cap" if not val else "sin medida núcleo"


def _valuation_request(t):
    """URL y parámetros EXACTOS con los que yfinance 1.7.0 pide la tabla `trailing` (scrapers/quote.py, _fetch_valuation_measures):
    hacen falta idénticos para que la lectura del diagnóstico sea un acierto de la caché lru y no una petición nueva."""
    import pandas as pd
    from yfinance.scrapers import quote as _yq
    keys = list(_yq._VALUATION_MEASURE_LABELS.keys())
    types = ",".join(f"trailing{k}" for k in keys)
    period1 = int(datetime(2016, 12, 31).timestamp())
    period2 = int(pd.Timestamp.now("UTC").ceil("D").timestamp())
    sym = t.ticker
    url = f"{_yq._BASE_URL_}/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}"
    return url, {"symbol": sym, "type": types, "period1": period1, "period2": period2}


def _valuation_http_diag(t, symbol, exc=None):
    """Una línea por run: código HTTP y claves de primer nivel (y del objeto `timeseries`/`finance`, más el nº de elementos de
    `result`) de la respuesta de la tabla, sin valores. Si la llamada lanzó antes de tener respuesta (429, timeout), lo dice sin leer
    nada: una excepción no queda en la caché y leerla sería una petición nueva. True si esta llamada fue la que imprimió (la del run)."""
    global _VAL_DIAG_DONE
    if _VAL_DIAG_DONE:
        return False
    _VAL_DIAG_DONE = True
    head = f"  tabla de valoración (diagnóstico, 1 por run, {symbol}):"
    if exc is not None and not isinstance(exc, ValueError):      # ValueError/JSONDecodeError = hubo respuesta (quedó en caché)
        print(f"{head} sin respuesta (excepción:{type(exc).__name__})", file=sys.stderr)
        return True
    try:
        from yfinance.data import YfData
        url, params = _valuation_request(t)
        before = YfData.cache_get.cache_info()
        resp = t._data.cache_get(url, params=params)            # mismos argumentos (posicional + params) que yfinance: misma clave
        after = YfData.cache_get.cache_info()
        hit = after.hits > before.hits and after.misses == before.misses
        parts = [f"HTTP {int(resp.status_code)}"]
        try:
            body = json.loads(resp.text)
        except (TypeError, ValueError):
            body = None
        if isinstance(body, dict):
            parts.append(f"claves {sorted(body)}")
            for k in ("timeseries", "finance"):
                inner = body.get(k)
                if isinstance(inner, dict):
                    res = inner.get("result")
                    parts.append(f"{k}: claves {sorted(inner)}, result: " + (f"{len(res)} elementos" if isinstance(res, list) else type(res).__name__))
        else:
            parts.append("cuerpo no JSON")
        parts.append("caché: sí" if hit else "caché: NO (se hizo 1 petición más)")
        print(f"{head} " + "; ".join(parts), file=sys.stderr)
    except Exception as e:  # noqa: BLE001 - el diagnóstico nunca rompe el run
        print(f"{head} no disponible ({type(e).__name__})", file=sys.stderr)
    return True


def _yf_clear_request_cache():
    """Vacía la caché lru de peticiones de yfinance (`YfData.cache_get`, compartida por todos los Ticker: YfData es un singleton).
    Sin esto, el reintento de la tabla NO pide nada (D-01b): un `Ticker` nuevo tiene su `Quote` vacío, pero la URL y los parámetros son
    idénticos y la lru devuelve la misma respuesta. True si se pudo vaciar; nunca lanza."""
    try:
        from yfinance.data import YfData
        YfData.cache_get.cache_clear()
        return True
    except Exception:  # noqa: BLE001 - otra versión de yfinance: el reintento será como antes, pero el run sigue
        return False


def fetch_stock_profile(symbol):
    """Yahoo: Ticker.info (profile, margins, balance sheet...) + the Valuation Measures table (market cap, EV, P/Es, EV/EBITDA)
    -> parse + merge. Valuation: decide_valuation when `info` carries any measure besides the market cap (FIXES_VALORACION_DESDE_INFO),
    else the table path (merge_valuation, D-01/D-01c) unchanged. {} on total failure (caller falls back to the previous feed). The valuation table failing alone is not
    fatal: `info` figures are used and the `_valuation` marker says so (popped by attach_profiles, logged, never published);
    `_valuation_reason` carries the closed-class reason of the last attempt (also popped, never published)."""
    if _budget_exhausted(_DEADLINE) or _YF_ABANDONED:
        return {}
    for i in range(2):
        try:
            _yf_pace()
            t = yf.Ticker(symbol)
            info = t.info
            prof = parse_stock_profile(info)
            _yf_ok()
            if prof:
                val, reasons, present, nocap, table = {}, [], (), False, {}
                for j in range(2):   # the table is a separate request: one retry before falling back to `info`
                    df = None
                    try:
                        if j:
                            # 2.º intento de verdad (D-01b): Ticker nuevo (Quote sin la tabla guardada) Y caché lru vacía (misma URL).
                            _yf_clear_request_cache()
                            t = yf.Ticker(symbol)
                        _yf_pace()
                        with _yf_raise_exceptions():
                            df = t.get_valuation_measures(freq="trailing", periods=0)
                        if _valuation_http_diag(t, symbol):
                            _valuation_measures_diag(df, symbol)
                        present = _valuation_present(df)
                        full = parse_valuation_measures(df, require_cap=False)
                        table = full
                        val = full if "market_cap" in full else {}     # == parse_valuation_measures(df): el motivo, como siempre
                        why = _valuation_reason(df, val)
                        if why is None:
                            break
                        if why == "sin Market Cap":
                            # D-01c: Yahoo da las medidas pero no la capitalización -> las de la tabla + la cap de info (solo para decidir)
                            nc, note = _valuation_without_cap(full, prof.get("market_cap"))
                            if note:
                                print(f"  ! {symbol}: {note}", file=sys.stderr)
                            if nc:
                                val, nocap = nc, True
                                break
                        reasons.append(why)
                        if why != "vacía":
                            # D-01c: Yahoo respondió con series (sin cap o sin núcleo): pedir lo mismo otra vez da lo mismo y cuesta una
                            # petición real por símbolo. Solo se reintenta una respuesta vacía o una excepción (salvo 429, abajo).
                            break
                    except YahooStop:
                        val, table = {}, {}
                        break
                    except Exception as e:
                        if _valuation_http_diag(t, symbol, e):
                            _valuation_measures_diag(None, symbol)
                        present, table = (), {}
                        reasons.append(f"excepción:{type(e).__name__}")
                        val = {}
                        if _is_rate_limit(e):
                            # Un 429 de la tabla cuenta para el abandono de Yahoo como cualquier otro. No se reintenta: repetir 1 s después
                            # de un 429 no sirve (BE-08) y la pausa larga (30-60 s) por una tabla que tiene respaldo (info) no compensa.
                            _yf_rate_limited(symbol, pause=False)
                            break
                    if j == 0:
                        time.sleep(random.uniform(0.5, 1.5))
                info_val = parse_info_valuation(info)
                source = None
                if any(k in info_val for k, _ in _VALUATION_LABELS if k != "market_cap"):
                    # `info` trae medidas de valoración (FIXES_VALORACION_DESDE_INFO): se publica lo que sirve Yahoo, sin calcular nada.
                    if reasons and not _val_usable(val):
                        print(f"  ! tabla de valoración {symbol}: {' / '.join(reasons)}: se usan las cifras de info", file=sys.stderr)
                    pub, source, notes = decide_valuation(info, table)
                    for n in notes:
                        print(f"  ~ valoración {symbol}: {n}", file=sys.stderr)
                    for k, _ in _VALUATION_LABELS:
                        prof.pop(k, None)
                    prof.update(pub)
                    cur = info.get("currency")
                    if "market_cap" in prof and isinstance(cur, str) and re.fullmatch(r"[A-Za-z]{3}", cur.strip()):
                        prof["cap_currency"] = cur.strip().upper()
                    else:
                        prof.pop("cap_currency", None)
                else:
                    # D: `info` no trae ninguna medida (salvo, quizá, la capitalización): la vía de siempre (D-01/D-01c), tal cual.
                    if nocap:
                        print(f"  ~ tabla de valoración {symbol}: tabla sin cap: EV/P-E de la tabla + cap de info", file=sys.stderr)
                    elif reasons and not _val_usable(val):
                        print(f"  ! tabla de valoración {symbol}: {' / '.join(reasons)}: se usan las cifras de info", file=sys.stderr)
                    if val:
                        old_ev, old_mc = prof.get("enterprise_value"), prof.get("market_cap")
                        new_ev, new_mc = val.get("enterprise_value"), val.get("market_cap")
                        if old_ev and new_ev and not (0.8 < old_ev / new_ev < 1.25):
                            print(f"  ~ {symbol}: EV de info ({old_ev:,}) != tabla de valoración ({new_ev:,}): se usa la tabla (la que muestra Yahoo)", file=sys.stderr)
                        if old_mc and new_mc and not (0.9 < old_mc / new_mc < 1.1):
                            print(f"  ~ {symbol}: capitalización de info ({old_mc:,}) != tabla de valoración ({new_mc:,}): se usa la tabla", file=sys.stderr)
                    else:
                        # No table: `info` is all there is, and its EV is known to be wrong for some ADRs. An EV (and the EV/EBITDA derived
                        # from it) that does not fit the market cap is never published.
                        mc, ev = prof.get("market_cap"), prof.get("enterprise_value")
                        if mc and ev and not (0.25 < ev / mc < 4):
                            prof.pop("enterprise_value", None)
                            prof.pop("ev_ebitda", None)
                            print(f"  ! {symbol}: sin tabla de valoración y el EV de info ({ev / mc:.1f}x la capitalización) no es creíble: no se publica EV ni EV/EBITDA", file=sys.stderr)
                    prof = merge_valuation(prof, val, cap_from_info=nocap)
                prof["_valuation"] = _val_usable(val, prof.get("market_cap") if nocap else None)
                prof["_valuation_nocap"] = bool(nocap and prof["_valuation"])   # tabla sin cap + cap de info (D-01c); nunca se publica
                prof["_valuation_reason"] = None if prof["_valuation"] else (reasons[-1] if reasons else None)
                prof["_valuation_measures"] = present   # medidas con valor en `Current` del último DataFrame (D-01c); nunca se publica
                prof["_valuation_source"] = source      # "info" o None (vía de la tabla, D); nunca se publica
                prof["_valuation_info"] = tuple(k for k, _ in _VALUATION_LABELS if k in info_val)   # lo que trajo info; nunca se publica
                return prof
        except YahooStop:
            return {}
        except Exception as e:
            print(f"  ! profile attempt {i + 1} failed for {symbol}: {type(e).__name__}: {e}", file=sys.stderr)
            if _is_rate_limit(e):
                if not _yf_rate_limited(symbol, pause=i == 0):
                    return {}
                continue
        if i == 0:
            time.sleep(random.uniform(0.5, 1.5))
    return {}


_PROFILE_CORE = tuple(k for k in PROFILE_FIELDS if k not in ("cap_currency", "financial_currency"))


def _profile_degraded(new, old):
    """True when a fresh profile has lost more than half of the metrics the previous one had (Yahoo sometimes answers a
    throttled/partial `info`: keeping it would silently erase good data). Only judged when the previous profile was rich."""
    n_old = sum(1 for k in _PROFILE_CORE if k in old)
    n_new = sum(1 for k in _PROFILE_CORE if k in new)
    return n_old >= 8 and n_new < 0.5 * n_old


def _profile_warnings(symbol, new, old):
    """Plausibility notes for the log (never blocks): a market cap that moved >60 % between two runs, or an EV that is
    not coherent with the market cap (Yahoo's currency mix-ups on ADRs)."""
    msgs = []
    try:
        mc, ev = new.get("market_cap"), new.get("enterprise_value")
        if mc and ev and not (0.25 < ev / mc < 4):
            msgs.append(f"EV/MarketCap = {ev / mc:.1f}x: EV y EV/EBITDA no son fiables (el dashboard los oculta)")
        omc = (old or {}).get("market_cap")
        if mc and omc and not (0.625 < mc / omc < 1.6):
            msgs.append(f"capitalización {mc / omc - 1:+.0%} respecto al perfil anterior: comprueba que no es un error de Yahoo")
    except Exception:
        pass
    for m in msgs:
        print(f"  ! {symbol}: {m}", file=sys.stderr)
    return msgs


_LAST_VALUATION = {"table": 0, "table_nocap": 0, "fresh": 0, "reused": 0, "from_info": 0, "mismatch": 0, "unknown_currency": 0}   # filled by attach_profiles: fresh / reused profiles and how many fresh got the table


def attach_profiles(stocks, prev=None, fetch=fetch_stock_profile, max_fail_streak=5):
    """Adds sector / industry / employees / market cap / EV (+ `profile_as_of`) to every stock. These move slowly:
    when Yahoo fails for a symbol, the previous feed's values are kept (with their OLD `profile_as_of`) instead of
    blanking the dashboard. After `max_fail_streak` consecutive failures Yahoo is skipped for the rest of the run
    (rate limit): everything else still falls back to the previous values. Never raises."""
    prev_by_sym = {s.get("symbol"): s for s in ((prev or {}).get("stocks") or []) if isinstance(s, dict)}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    global _LAST_VALUATION
    streak, fresh, kept, val_ok, val_nocap = 0, 0, 0, 0, 0
    src_n = {"info": 0, "mismatch": 0, "unknown_currency": 0}       # FIXES_VALORACION_DESDE_INFO: de dónde sale la valoración publicada
    info_has = {k: 0 for k, _ in _VALUATION_LABELS}                  # perfiles frescos cuyo `info` trae cada medida
    why = {r: 0 for r in VALUATION_REASONS}
    why["excepción"] = 0
    meas = {k: 0 for k, _ in _VALUATION_LABELS}   # D-01c: cuántos perfiles frescos traen cada medida en la tabla
    for s in stocks:
        prof = {}
        old = prev_by_sym.get(s.get("symbol")) or {}
        if streak < max_fail_streak:
            try:
                prof = fetch(s["symbol"])
            except Exception as e:
                print(f"  ! profile failed for {s.get('symbol')}: {e}", file=sys.stderr)
            if prof and _profile_degraded(prof, old):
                print(f"  ! {s.get('symbol')}: Yahoo devolvió un perfil incompleto ({sum(1 for k in _PROFILE_CORE if k in prof)} de "
                      f"{sum(1 for k in _PROFILE_CORE if k in old)} métricas): se descarta y se conserva el anterior", file=sys.stderr)
                prof = {}
            streak = 0 if prof else streak + 1
            time.sleep(0.25)
        if prof:
            if prof.pop("_valuation", None):
                val_ok += 1
            if prof.pop("_valuation_nocap", None):
                val_nocap += 1
            for k in prof.pop("_valuation_measures", None) or ():
                if k in meas:
                    meas[k] += 1
            src = prof.pop("_valuation_source", None)
            if src in src_n:
                src_n[src] += 1
            for k in prof.pop("_valuation_info", None) or ():
                if k in info_has:
                    info_has[k] += 1
            reason = prof.pop("_valuation_reason", None)
            if reason:
                why["excepción" if reason.startswith("excepción:") else reason] += 1
            _profile_warnings(s.get("symbol"), prof, old)
            s.update(prof)
            s["profile_as_of"] = today
            fresh += 1
            continue
        got = {k: old[k] for k in PROFILE_FIELDS if k in old}
        if got:
            try:  # unos fundamentales de hace meses no se presentan como vigentes: pasado el tope se omiten
                age = (datetime.now(timezone.utc).date() - datetime.strptime(str(old.get("profile_as_of"))[:10], "%Y-%m-%d").date()).days
            except ValueError:
                age = None
            if age is None or age > PROFILE_MAX_REUSE_DAYS:
                print(f"  ! {s.get('symbol')}: el perfil anterior tiene {age if age is not None else '?'} días: no se reutiliza", file=sys.stderr)
                continue
            s.update(got)
            if isinstance(old.get("profile_as_of"), str):
                s["profile_as_of"] = old["profile_as_of"]
            kept += 1
    print(f"  profiles: {fresh} fresh, {kept} reused from the previous feed, {len(stocks) - fresh - kept} without data")
    print(f"  valuation table (Yahoo's Statistics page: market cap, EV, P/E, EV/EBITDA): {val_ok} of {fresh} fresh profiles" + ("" if val_ok == fresh else "  <-- the rest have no usable table: Ticker.info and the «valoración» line below say what is published"))
    # Per-field coverage, so the log shows at a glance whether Yahoo is returning each metric (a field that drops to 0
    # across the board means Yahoo renamed it). Missing values are normal for banks / loss-makers / foreign listings.
    from_info = src_n["info"] + src_n["unknown_currency"]
    _LAST_VALUATION = {"table": val_ok, "table_nocap": val_nocap, "fresh": fresh, "reused": kept,
                       "from_info": from_info, "mismatch": src_n["mismatch"], "unknown_currency": src_n["unknown_currency"]}
    print(f"  tabla: {val_ok}/{len(stocks)} (vacías {why['vacía']}, sin cap {why['sin Market Cap']}, sin núcleo {why['sin medida núcleo']}, "
          f"excepciones {why['excepción']})"
          # FIXES_VALORACION_DESDE_INFO: «EV/P-E de la tabla + cap de info» solo es verdad en la vía D; qué se publica lo dice «valoración»
          + (f"; {val_nocap} de ellas sin cap en la tabla (qué se publica: línea «valoración»)" if val_nocap else ""))
    print("  tabla, medidas con valor: " + ", ".join(f"{_VALUATION_SHORT[k]} {n}/{len(stocks)}" for k, n in meas.items()))
    print(f"  valoración: {from_info} de {fresh} perfiles frescos desde info ({src_n['unknown_currency']} de ellos sin divisa de cotización "
          f"o de reporte); {src_n['mismatch']} ADR con monedas distintas (solo capitalización de info + EV/EBITDA y EV/Revenue de la "
          f"tabla); {fresh - from_info - src_n['mismatch']} por la vía de la tabla (info sin medidas)")
    # Cobertura de lo PUBLICADO (tras decidir, sobre todas las acciones, frescas y reutilizadas) y, para las medidas de valoración, entre
    # paréntesis cuántos perfiles frescos traían la medida en `info`: así un hueco entre lo que Yahoo sirve y lo publicado se ve aquí.
    cov = ", ".join(f"{k} {sum(1 for s in stocks if k in s)}" + (f" (info {info_has[k]})" if k in info_has else "")
                    for k in PROFILE_FIELDS if k not in ("cap_currency", "financial_currency"))
    print(f"  profile coverage (of {len(stocks)} stocks): {cov}  [valuation: published (info brought it, fresh profiles)]")
    return stocks


def fetch_fx_usd(currencies, prev_fx=None):
    """USD por 1 unidad de cada divisa (Yahoo `XXXUSD=X`), para convertir capitalizaciones/flujos de caja de acciones que cotizan o
    reportan en otra moneda (DKK, CHF, EUR, TWD, JPY...) a una unidad común. Invisible en el dashboard: solo se usa para comparar.
    Una divisa que falla (o salta >30 % en un día, que no es real) reutiliza la del feed anterior y se devuelve en `stale`.
    Devuelve ({divisa: tipo}, [divisas con tipo reutilizado]). Nunca lanza."""
    out, stale = {}, []
    prev_fx = prev_fx if isinstance(prev_fx, dict) else {}
    for c in sorted({str(c).upper() for c in currencies if isinstance(c, str) and re.fullmatch(r"[A-Za-z]{3}", c)}):
        if c == "USD":
            out[c] = 1.0
            continue
        rate = None
        try:
            h = yf_history(f"{c}USD=X", period="5d", interval="1d")
            if h is not None and not h.empty:
                rate = float(h["Close"].iloc[-1])
        except Exception as e:
            print(f"  ! tipo de cambio {c}USD falló: {type(e).__name__}: {e}", file=sys.stderr)
        old = prev_fx.get(c)
        old = old if isinstance(old, (int, float)) and not isinstance(old, bool) and math.isfinite(old) and old > 0 else None
        if rate is not None and not (math.isfinite(rate) and 1e-4 < rate < 1e4):
            rate = None
        if rate is not None and old is not None and not (0.7 < rate / old < 1.43):
            print(f"  ! {c}USD: salto de {old} a {rate} en un run: se descarta y se reutiliza el anterior", file=sys.stderr)
            rate = None
        if rate is None and old is not None:
            rate = old
            stale.append(c)
        if rate is not None:
            out[c] = round(rate, 8)
    return out, stale


def attach_usd(stocks, prev=None, fetch_fx=fetch_fx_usd):
    """Añade a cada acción `market_cap_usd` y `fcf_yield` (flujo de caja libre / capitalización, en %, ya con ambas magnitudes en USD:
    el flujo de caja viene en la divisa de reporte y la capitalización en la de cotización, que pueden diferir) y devuelve
    (stocks, fx_usd, divisas_con_tipo_reutilizado). Sin tipo para una divisa, el campo simplemente no se publica. Nunca lanza."""
    try:
        ccys = [s.get(k) for s in stocks for k in ("cap_currency", "financial_currency")]
        fx, stale = fetch_fx(ccys, (prev or {}).get("fx_usd"))
        for s in stocks:
            mc, cc = s.get("market_cap"), s.get("cap_currency")
            s.pop("market_cap_usd", None)
            s.pop("fcf_yield", None)
            if isinstance(mc, (int, float)) and not isinstance(mc, bool) and mc > 0 and cc in fx:
                mc_usd = mc * fx[cc]
                s["market_cap_usd"] = int(mc_usd)
                fcf, fc = s.get("free_cashflow"), s.get("financial_currency") or cc
                if isinstance(fcf, (int, float)) and not isinstance(fcf, bool) and fc in fx and mc_usd > 0:
                    y = fcf * fx[fc] / mc_usd * 100
                    if -100 <= y <= 100:
                        s["fcf_yield"] = round(y, 2)
        missing = sorted({s.get("symbol") for s in stocks if s.get("market_cap") and "market_cap_usd" not in s})
        if missing:
            print(f"  ! sin tipo de cambio a USD para: {missing[:8]}", file=sys.stderr)
        print(f"  fx_usd: {len(fx)} divisas ({', '.join(f'{k} {v}' for k, v in fx.items() if k != 'USD') or 'solo USD'}); reutilizadas del feed anterior: {stale or 'ninguna'}")
        return stocks, fx, stale
    except Exception as e:
        print(f"  ! attach_usd falló: {type(e).__name__}: {e}", file=sys.stderr)
        return stocks, {}, []


def _fred_get(params, tries=3):
    """GET a FRED observations con reintentos (5xx/429/timeout transitorios). Lanza la última excepción si todos fallan."""
    last = None
    for i in range(tries):
        if _budget_exhausted():
            raise TimeoutError("presupuesto de tiempo del job agotado")
        try:
            res = requests.get("https://api.stlouisfed.org/fred/series/observations", params=params, timeout=_net_timeout(15))
            if res.status_code in (429, 500, 502, 503, 504) and i < tries - 1:
                _nap(2 * (i + 1)); continue
            res.raise_for_status()
            return res
        except requests.RequestException as e:
            last = e
            if i < tries - 1:
                _nap(2 * (i + 1))
    raise last


def fetch_fred_series(series_id):
    if not FRED_API_KEY:
        return None
    try:
        res = _fred_get({"series_id": series_id, "api_key": FRED_API_KEY, "file_type": "json", "sort_order": "desc", "limit": 10})
        obs = [o for o in res.json().get("observations", []) if o["value"] not in (".", "")]
        if not obs:
            return None
        latest = float(obs[0]["value"])
        prev = float(obs[1]["value"]) if len(obs) > 1 else latest
        return {"value": latest, "prev": prev, "date": obs[0]["date"]}
    except Exception as e:
        print(f"  ! FRED {series_id} failed: {type(e).__name__}", file=sys.stderr)  # sin {e}: la URL de la excepción lleva la api_key
        return None


def build_rates():
    if not FRED_API_KEY:
        print("  (FRED_API_KEY not set -- skipping rates section)", file=sys.stderr)
        return []
    out = []
    for series_id, name in RATES:
        d = fetch_fred_series(series_id)
        if d:
            out.append({"series": series_id, "name": name, **d})
    return out


def fetch_cpi_history():
    """Full monthly history of Spain's HICP index (FRED series CP0000ESM086NEST, base
    2025=100), used to show net worth in inflation-adjusted ("today's euros") terms on the
    dashboard's Overview chart. Only fetched if FRED_API_KEY is set -- returns ([], meta)
    otherwise, same graceful-degradation pattern as the Rates & Bonds section above.

    Returns (points, meta). meta = {source, series, last_date, stale} so the dashboard can
    tell the user when the data stops being fresh instead of silently using an old value."""
    meta = {"source": CPI_SOURCE_LABEL, "series": CPI_SERIES_ID, "last_date": None, "stale": True}
    if not FRED_API_KEY:
        print("  (FRED_API_KEY not set -- skipping CPI/inflation section)", file=sys.stderr)
        return [], meta
    try:
        res = _fred_get({"series_id": CPI_SERIES_ID, "api_key": FRED_API_KEY, "file_type": "json", "sort_order": "asc"})
        obs = res.json().get("observations", [])
        pts = []
        for o in obs:
            v = _parse_num(str(o.get("value") or ""))
            # plausibility: a consumer price index level; discards "." and junk
            if v is None or not (10 < v < 1000):
                continue
            pts.append({"date": o["date"], "value": v})
        if pts:
            meta["last_date"] = pts[-1]["date"]
            try:
                age = (datetime.now(timezone.utc).date() - datetime.strptime(pts[-1]["date"], "%Y-%m-%d").date()).days
                meta["stale"] = age > CPI_STALE_DAYS
                if meta["stale"]:
                    print(f"  ! CPI series looks STALE: last observation {pts[-1]['date']} ({age} days old)", file=sys.stderr)
            except Exception:
                pass
        return pts, meta
    except Exception as e:
        print(f"  ! CPI history fetch failed: {type(e).__name__}", file=sys.stderr)  # sin {e}: la URL lleva la api_key
        return [], meta


def _download_feed(url, stop):
    """Descarga con requests (timeout=(5, 10)) con tope de tamaño. `stop` (threading.Event) corta el bucle si el
    llamador ya se ha rendido."""
    headers = {"User-Agent": getattr(feedparser, "USER_AGENT", "feedparser"),  # el mismo UA que usaba feedparser.parse(url)
               "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.1"}
    with requests.get(url, headers=headers, timeout=(5, 10), stream=True) as res:
        res.raise_for_status()
        chunks, size = [], 0
        for chunk in res.iter_content(chunk_size=16384):
            if stop.is_set():
                raise TimeoutError("descarga abandonada")
            chunks.append(chunk)
            size += len(chunk)
            if size > FEED_MAX_BYTES:
                raise ValueError("feed demasiado grande")
        return b"".join(chunks)


def _fetch_feed_bytes(url):
    """Descarga un feed RSS con un tope de tiempo TOTAL (FEED_MAX_SECONDS) y de tamaño (FEED_MAX_BYTES).
    El timeout de requests es por operación de socket: un servidor que gotea bytes lo esquiva (y iter_content
    espera a llenar el chunk), así que la descarga corre en un hilo daemon al que se espera como máximo
    FEED_MAX_SECONDS; si no termina, se abandona (el hilo muere solo al cortar el socket o al acabar el proceso).
    Lanza una excepción si falla o se pasa de tiempo/tamaño."""
    box, stop = {}, threading.Event()

    def work():
        try:
            box["data"] = _download_feed(url, stop)
        except Exception as e:  # noqa: BLE001 - se relanza en el hilo principal
            box["err"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(FEED_MAX_SECONDS)
    if t.is_alive():
        stop.set()
        raise TimeoutError("feed demasiado lento (>%d s)" % FEED_MAX_SECONDS)
    if "err" in box:
        raise box["err"]
    return box["data"]


def _load_prev_feed():
    """Feed publicado anteriormente (PREV_FEED_PATH, por defecto prev.json). {} si no existe o no es un JSON válido."""
    path = os.environ.get("PREV_FEED_PATH", "prev.json")
    try:
        with open(path, encoding="utf-8") as f:
            prev = json.load(f)
        return prev if isinstance(prev, dict) else {}
    except Exception:
        return {}


def reuse_previous_fred(rates, cpi, cpi_meta, prev):
    """
    Si FRED falla (clave caducada, caída, serie cambiada) NO se bloquea la publicación de los precios de bolsa:
    se reutilizan del feed anterior los tipos que falten y, si no hay IPC, el IPC y su cpi_meta, todo marcado
    `stale: true` (+ `stale_since`: desde cuándo no se refresca; se conserva entre reutilizaciones sucesivas).
    Sin feed anterior no hay nada que reutilizar y todo queda como estaba (el sanity-check exige lo mínimo).
    Solo se llama con FRED_API_KEY definida. Devuelve (rates, cpi, cpi_meta).
    """
    if not isinstance(prev, dict):
        return rates, cpi, cpi_meta
    since_default = str(prev.get("generated_at", ""))[:10] or None

    # Tipos: por serie, conservando el orden de RATES.
    try:
        have = {r.get("series") for r in rates}
        prev_rates = {r.get("series"): r for r in prev.get("rates", []) if isinstance(r, dict)}
        merged = []
        for series_id, _name in RATES:
            if series_id in have:
                merged.extend(r for r in rates if r.get("series") == series_id)
            elif isinstance(prev_rates.get(series_id), dict) and isinstance(prev_rates[series_id].get("value"), (int, float)):
                r = dict(prev_rates[series_id])
                r["stale"] = True
                r["stale_since"] = r.get("stale_since") or since_default
                merged.append(r)
                print(f"  ! FRED {series_id}: se reutiliza el valor del feed anterior (stale)", file=sys.stderr)
        rates = merged
    except Exception as e:
        print(f"  ! no se pudieron reutilizar los tipos anteriores: {type(e).__name__}", file=sys.stderr)

    # IPC: solo si la descarga nueva ha salido vacía.
    try:
        if not cpi:
            pts = [p for p in prev.get("cpi", []) if isinstance(p, dict) and isinstance(p.get("value"), (int, float)) and p.get("date")]
            if len(pts) >= 12:
                pm = prev.get("cpi_meta") if isinstance(prev.get("cpi_meta"), dict) else {}
                cpi = pts
                cpi_meta = dict(cpi_meta)
                cpi_meta.update({k: pm[k] for k in ("source", "series") if k in pm})
                cpi_meta["last_date"] = pts[-1]["date"]
                cpi_meta["stale"] = True
                cpi_meta["reused_from_previous"] = True
                cpi_meta["stale_since"] = pm.get("stale_since") or since_default
                print("  ! IPC de FRED no disponible: se reutiliza el del feed anterior (stale)", file=sys.stderr)
    except Exception as e:
        print(f"  ! no se pudo reutilizar el IPC anterior: {type(e).__name__}", file=sys.stderr)
    return rates, cpi, cpi_meta


def _plain_text(value, limit):
    """Texto de un feed RSS (no fiable) reducido a texto plano: se des-escapan las entidades (hasta 3 pasadas, por si vienen doblemente
    codificadas: `&amp;lt;img&amp;gt;` => `&lt;img&gt;` => `<img>`), se quitan las etiquetas, se descartan los `<` `>` sueltos y los
    caracteres de control y se recorta (BE-14). Lo que sale ya no contiene marcado ni entidades de marcado, con independencia de cómo
    lo pinte el dashboard (textContent o innerHTML)."""
    t = str(value or "")
    for _ in range(3):
        u = html.unescape(t)
        if u == t:
            break
        t = u
    t = re.sub(r"<[^>]*>", "", t)
    t = re.sub(r"[<>]", "", t)
    t = re.sub(r"[\x00-\x1f\x7f]+", " ", t)
    # AU-15: U+202E (RLO), U+200B (ancho cero), U+FEFF... (categoría Cf) se quitan; U+2028/U+2029 (Zl/Zp, separadores de línea y párrafo) pasan a espacio.
    t = "".join(" " if unicodedata.category(ch) in ("Zl", "Zp") else ch for ch in t if unicodedata.category(ch) != "Cf")
    return re.sub(r" {2,}", " ", t).strip()[:limit]


def parse_feed(url, limit=8):
    # Presupuesto global: pasado _NEWS_DEADLINE (o _DEADLINE) no se hace ninguna petición más.
    if _budget_exhausted(_NEWS_DEADLINE or _DEADLINE):
        print(f"  ! presupuesto de tiempo agotado, se omite el feed {url}", file=sys.stderr)
        return []
    try:
        parsed = feedparser.parse(_fetch_feed_bytes(url))
        items = []
        for entry in parsed.entries[:limit]:
            link = str(entry.get("link", "") or "")
            if not link.lower().startswith(("http://", "https://")):
                continue  # nunca publicar javascript:/data: etc. (el dashboard ya lo filtra; defensa en profundidad)
            items.append({
                "title": _plain_text(entry.get("title", ""), 300),
                "link": link[:1000],
                "source": _plain_text(parsed.feed.get("title", url), 120),
                "published": _plain_text(entry.get("published", entry.get("updated", "")), 100),
            })
        return items
    except Exception as e:
        print(f"  ! failed feed {url}: {e}", file=sys.stderr)
        return []


def build_general_news():
    """Top general market/finance headlines from a few free RSS feeds."""
    items = []
    for url in GENERAL_NEWS_FEEDS:
        items.extend(parse_feed(url, limit=8))
    # de-dupe by title, keep first 20
    seen = set()
    deduped = []
    for it in items:
        key = it["title"].lower()
        if key and key not in seen:
            seen.add(key)
            deduped.append(it)
    return deduped[:20]


_THOUSANDS_APOS = "’'ʼ"     # la ficha suiza (/ch/) agrupa miles con apóstrofo tipográfico: «1’296’938’547», «EUR 1’234.56»
_NUM_CHARS = r"[\d.,%s]+" % _THOUSANDS_APOS


def _parse_num(txt):
    """'1,234.56' -> 1234.56 ; '1’234.56' (ficha suiza) -> 1234.56 ; '1.234,56' -> 1234.56 ; '12,3000' (decimal comma) -> 12.3 ; '12.30' -> 12.3.
    None if ambiguous/invalid."""
    t = txt.strip()
    if re.fullmatch(r"\d{1,3}(?:[%s]\d{3})+(\.\d+)?" % _THOUSANDS_APOS, t):
        return float(re.sub("[%s]" % _THOUSANDS_APOS, "", t))
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+", t):
        return float(t.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", t):
        return float(t.replace(",", ""))
    if re.fullmatch(r"\d+,\d+", t):
        return float(t.replace(",", "."))
    if re.fullmatch(r"\d+(\.\d+)?", t):
        return float(t)
    return None


def _num_decimals(raw):
    """Decimales con los que está ESCRITO un número ya aceptado por _parse_num: '12.48' -> 2, '12,3000' -> 4, '1,234' (miles) -> 0."""
    t = raw.strip()
    m = re.search(r"[.,](\d+)$", t)
    if not m or re.fullmatch(r"\d{1,3}(?:,\d{3})+", t):
        return 0
    return len(m.group(1))


# Meses en inglés y español (nombre completo): se acepta cualquier prefijo de >= 3 letras («Sep», «Sept», «Sept.», «septiembre»).
_MES_NOMBRES = {
    1: ("january", "enero"), 2: ("february", "febrero"), 3: ("march", "marzo"), 4: ("april", "abril"),
    5: ("may", "mayo"), 6: ("june", "junio"), 7: ("july", "julio"), 8: ("august", "agosto"),
    9: ("september", "septiembre", "setiembre"), 10: ("october", "octubre"), 11: ("november", "noviembre"),
    12: ("december", "diciembre"),
}
# Calibrado con un calendario de días hábiles irlandés/UK (Año Nuevo, Viernes Santo, Lunes de Pascua, Navidad, S. Esteban + sustitutos)
# y los 4 cron diarios: con la página 1-2 días hábiles por detrás (lo visto en el feed real: SWDA 1, EM 2) la edad máxima del NAV es de 5 y 6 días
# (Martes de Pascua, 29-dic). Con >5 habría falsos «antiguo» ~3 días al año en el fondo EM; con >6 no hay ninguno. Ver F_nav/INFORME.md.
NAV_STALE_DAYS = 6          # un NAV con más antigüedad (>= 7 días naturales) se marca nav_stale
NAV_FUTURE_DAYS = 1         # tolerancia a una fecha «de mañana» (huso horario); más allá la fecha no es creíble
CHANGE_PCT_MAX = 20.0       # una variación diaria de un fondo indexado mayor que esto es un parseo erróneo


def _parse_signed(txt):
    """Como _parse_num pero acepta signo inicial: '-0.85' -> -0.85. None si no es un número limpio."""
    t = txt.strip()
    sign = -1.0 if t.startswith("-") else 1.0
    v = _parse_num(t.lstrip("+-"))
    return None if v is None else sign * v


def _month_from_token(tok):
    """'Oct' / 'Sept' / 'sept.' / 'septiembre' / 'ene' -> 1..12; None si no es un mes (o es ambiguo)."""
    t = tok.strip().strip(".").lower()
    if len(t) < 3 or not t.isalpha():
        return None
    hits = {m for m, names in _MES_NOMBRES.items() for n in names if n.startswith(t)}
    return hits.pop() if len(hits) == 1 else None


def _parse_nav_date(txt):
    """Fecha del NAV -> date, o None si no se entiende de forma inequívoca. Sin depender del locale.
    Admite '03/Oct/2026', '3-oct-2026', '03 Oct 2026', 'Oct 03, 2026', '26/Sept/2026', '03/Octubre/2026', ISO '2026-10-03' y numéricas
    'dd/mm/yyyy' o 'dd.mm.yyyy' SOLO si no son ambiguas (un campo > 12): '03/10/2026' (¿3 oct o 10 mar?) -> None."""
    t = str(txt).strip()
    try:
        m = re.fullmatch(r"(\d{1,2})[/\-. ]+([A-Za-z]{3,10})\.?[/\-. ]+(\d{4})", t)
        if m:
            mo = _month_from_token(m.group(2))
            return datetime(int(m.group(3)), mo, int(m.group(1))).date() if mo else None
        m = re.fullmatch(r"([A-Za-z]{3,10})\.?\s+(\d{1,2}),?\s+(\d{4})", t)        # estilo US: «Oct 03, 2026»
        if m:
            mo = _month_from_token(m.group(1))
            return datetime(int(m.group(3)), mo, int(m.group(2))).date() if mo else None
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?", t)
        if m:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        m = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", t)
        if m:
            a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if a > 12 >= b:
                return datetime(y, b, a).date()
            if b > 12 >= a:
                return datetime(y, a, b).date()
        return None
    except ValueError:
        return None


def _clip(value, n=40):
    """repr de un texto de una página (no fiable) recortado a n caracteres para los logs: con 200 000 cifras seguidas no se vuelcan 200 KB (AU-14)."""
    r = repr(value)
    return r if len(r) <= n else r[:n - 1] + "…"


def parse_ishares_nav(plain, isin, today=None):
    """
    Extrae el NAV del texto plano (sin etiquetas) de la página de producto de iShares.
    Devuelve un dict {price, nav_date, nav_decimals, [nav_multi], [nav_date_iso, nav_stale], [change_pct], [wk52_low, wk52_high]} o None si no hay
    un NAV fiable (patrón ausente, ISIN ausente o precio inverosímil). Los campos secundarios
    (variación, rango 52 semanas) se parsean cada uno en su propio try: si uno viene malformado
    se descarta ese campo, pero NO se pierde el NAV válido.
    `nav_decimals`: decimales con los que la ficha escribe el NAV (la de iShares da 2: «EUR 12.48»; el precio se redondea a 4 solo por prudencia).
    `nav_multi`: nº de «NAV as of» DISTINTOS de la página (solo si > 1; se usa el primero): contador para los logs sin datos personales.
    El ISIN va DESPUÉS del NAV en la ficha real, así que una página cortada a mitad del número no tiene ISIN y se rechaza (probado en cada punto de
    corte de las fichas reales de tests/fixtures_fund_facts.json).
    """
    plain = html.unescape(plain)            # «EUR&nbsp;12.48» o «1&#8217;234.56» si la ficha llega sin pasar por el quitaetiquetas del fetch
    nav_re = (r'NAV as of\s+(\d{1,2}\s+[A-Za-z]{3,10}\.?\s+\d{4}|[A-Za-z]{3,10}\.?\s+\d{1,2},?\s+\d{4}|[\w/.\-]+)\s+EUR\s*(%s)(?![\d.,%s]|\s*WK)' % (_NUM_CHARS, _THOUSANDS_APOS))   # sin cifra tras EUR no se «roba» el 52 de «52 WK»
    nav_match = re.search(nav_re, plain)
    # El ISIN debe aparecer como token entero (no dentro de otro código más largo), no como simple subcadena.
    isin_ok = bool(isin) and re.search(r'(?<![A-Za-z0-9])' + re.escape(isin) + r'(?![A-Za-z0-9])', plain) is not None
    if not (nav_match and isin_ok):
        print(f"  ! could not find expected NAV pattern for {isin} -- falling back to proxy", file=sys.stderr)
        return None
    price = _parse_num(nav_match.group(2))
    # plausibility: a mis-parsed number (decimal comma read as thousands, 0.0001...) must not reach the dashboard
    if price is None or not (0.1 < price < 10000):
        print(f"  ! implausible NAV {_clip(nav_match.group(2))} for {isin} -- falling back to proxy", file=sys.stderr)
        return None
    result = {"price": round(price, 4), "nav_date": nav_match.group(1), "nav_decimals": _num_decimals(nav_match.group(2))}
    others = {(m.group(1), m.group(2)) for m in re.finditer(nav_re, plain)} - {(nav_match.group(1), nav_match.group(2))}
    if others:   # una página con varios «NAV as of» distintos (¿varias clases?): se sigue usando el primero (decisión previa), pero se deja rastro
        result["nav_multi"] = len(others) + 1
        print(f"  ! {isin}: la página trae {len(others) + 1} «NAV as of» distintos; se usa el primero ({_clip(nav_match.group(1))} EUR {_clip(nav_match.group(2))})", file=sys.stderr)

    # Antigüedad del NAV: si iShares congela la página, el NAV de hace días no debe pasar por "de hoy".
    # Sin fecha creíble (ilegible, imposible o futura) NO se inventa ni nav_stale ni nav_date_iso: el sanity-check lo avisa.
    try:
        nav_day = _parse_nav_date(nav_match.group(1))
        today = today or datetime.now(timezone.utc).date()
        if nav_day is None:
            print(f"  ! nav_date ilegible para {isin}: {_clip(nav_match.group(1))}", file=sys.stderr)
        elif (nav_day - today).days > NAV_FUTURE_DAYS:
            print(f"  ! nav_date de {isin} en el futuro: {_clip(nav_match.group(1))} (hoy {today})", file=sys.stderr)
        else:
            result["nav_date_iso"] = nav_day.isoformat()
            result["nav_stale"] = (today - nav_day).days > NAV_STALE_DAYS
            if result["nav_stale"]:
                print(f"  ! NAV de {isin} con fecha {_clip(nav_match.group(1))} (> {NAV_STALE_DAYS} días)", file=sys.stderr)
    except Exception as e:
        print(f"  ! nav_date ilegible para {isin}: {e}", file=sys.stderr)

    try:
        cm = re.search(r'1 Day NAV Change.*?EUR\s*(-?%s)\s*\(?\s*(-?%s)%%\s*\)?' % (_NUM_CHARS, _NUM_CHARS), plain)
        if cm:
            chg = _parse_signed(cm.group(2))
            if chg is not None and abs(chg) <= CHANGE_PCT_MAX:
                result["change_pct"] = chg
            else:
                print(f"  ! variación diaria descartada para {isin}: {_clip(cm.group(2))}", file=sys.stderr)
    except Exception as e:
        print(f"  ! variación diaria no parseable para {isin}: {e}", file=sys.stderr)

    try:
        wm = re.search(r'52\s*WK:\s*(%s)\s*-\s*(%s)' % (_NUM_CHARS, _NUM_CHARS), plain)
        if wm:
            lo, hi = _parse_num(wm.group(1)), _parse_num(wm.group(2))
            if lo is not None and hi is not None and 0 < lo <= hi and lo * 0.8 <= price <= hi * 1.2:
                result["wk52_low"], result["wk52_high"] = lo, hi
            else:
                print(f"  ! rango 52 semanas descartado para {isin}: {_clip(wm.group(0))}", file=sys.stderr)
    except Exception as e:
        print(f"  ! rango 52 semanas no parseable para {isin}: {e}", file=sys.stderr)
    return result


ISHARES_TRIES = 2           # un fallo transitorio (timeout, 5xx, corte de red) se reintenta una vez; 403/404/captcha no
ISHARES_RETRY_WAIT = 4      # segundos entre intentos


_ISHARES_PAGES = {}   # url (variante «base») o (url, variante) -> texto plano de la ficha, o la excepción con la que falló: UNA descarga por URL, variante y run (BE-17)

ISHARES_UA = "Mozilla/5.0 (compatible; personal-portfolio-dashboard/1.0)"
# Solo para DIAGNÓSTICO (nav_probe.py) y para decidir con datos; NO es la variante por defecto: hacerse pasar por un navegador ante la protección anti-bots de un sitio es
# una decisión del dueño (términos de uso), no una mejora técnica gratuita.
ISHARES_UA_BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
ISHARES_VARIANTS = ("base", "nocache", "bust", "fresh", "browser", "browser_fresh", "passthrough")
# Variantes que usa el scraper de datos propios. Solo la base: el dashboard ya mostraba la fecha y los valores exactos de la ficha tras lanzar el workflow, así que el desfase venía de un dato
# guardado en la app y no de una caché del HTML; con ("base", "fresh") se doblarían las peticiones a iShares sin ganar nada. fetch_ishares_nav_freshest y nav_probe.py siguen disponibles.
NAV_FETCH_VARIANTS = ("base",)


def ishares_request(product_url, variant="base", now_ms=None):
    """(url, cabeceras) de una variante de la petición a la ficha. Cada variante prueba una hipótesis de por qué el scraper ve un NAV más viejo que el navegador:
    nocache (Cache-Control/Pragma: no-cache), bust (parámetro `cb` único: salta cachés por URL), fresh (ambas), browser* (User-Agent y cabeceras de navegador),
    passthrough (`siteEntryPassthrough=true`, el parámetro que usa iShares para saltar su pantalla de entrada). `base` es exactamente la petición de siempre."""
    if variant not in ISHARES_VARIANTS:
        raise ValueError("variante desconocida: %r" % (variant,))
    headers = {"User-Agent": ISHARES_UA}
    url = product_url
    if variant.startswith("browser"):
        headers = {"User-Agent": ISHARES_UA_BROWSER, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}
    if variant in ("nocache", "fresh", "browser_fresh"):
        headers.update({"Cache-Control": "no-cache", "Pragma": "no-cache"})
    extra = None
    if variant in ("bust", "fresh", "browser_fresh"):
        extra = "cb=%d" % (now_ms if now_ms is not None else int(time.time() * 1000))
    elif variant == "passthrough":
        extra = "siteEntryPassthrough=true"
    if extra:
        url = product_url + ("&" if "?" in product_url else "?") + extra
    return url, headers


ISHARES_MAX_BYTES = 4_000_000   # tope del cuerpo de una ficha (AU-04). Las fichas de iShares son HTML pesado: es un tope holgado, no el tamaño típico
ISHARES_MAX_REDIRECTS = 3


def _ishares_hop_ok(url):
    """Destino admisible para un salto de redirección (AU-04): https a ishares.com o *.ishares.com, sin credenciales, sin puerto distinto del
    443 y sin caracteres raros. (La URL inicial la valida quien llama —personal_v2.ishares_url_ok—; aquí solo se juzga a dónde nos mandan.)"""
    try:
        if not isinstance(url, str) or re.search(r"[\x00-\x20\\\x7f]", url):
            return False
        p = urllib.parse.urlsplit(url)
        host = (p.hostname or "").lower()
        host.encode("ascii")
        return (p.scheme == "https" and (host == "ishares.com" or host.endswith(".ishares.com")) and not p.username and not p.password
                and p.port in (None, 443))
    except (ValueError, UnicodeError, AttributeError):
        return False


def _ishares_get_text(url, headers):
    """GET de una ficha SIN dejar que requests siga redirecciones (cada salto se valida con _ishares_hop_ok, máximo ISHARES_MAX_REDIRECTS) y
    con el cuerpo en streaming y tope ISHARES_MAX_BYTES: si se pasa se aborta con ValueError, no se parsea una página cortada.
    Antes: requests.get(url) seguía cualquier redirección y leía el cuerpo entero (SSRF a otro host/puerto y memoria sin límite)."""
    for _ in range(ISHARES_MAX_REDIRECTS + 1):
        res = requests.get(url, headers=headers, timeout=_net_timeout(20), stream=True, allow_redirects=False)
        try:
            code = getattr(res, "status_code", 200)
            if isinstance(code, int) and 300 <= code < 400:
                nxt = urllib.parse.urljoin(url, str((getattr(res, "headers", None) or {}).get("Location") or ""))
                if not _ishares_hop_ok(nxt):
                    raise ValueError("redirección de iShares a un destino no permitido")
                url = nxt
                continue
            res.raise_for_status()
            chunks, size = [], 0
            for chunk in res.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > ISHARES_MAX_BYTES:
                    raise ValueError("ficha de iShares demasiado grande (> %d bytes)" % ISHARES_MAX_BYTES)
                chunks.append(chunk)
            enc = getattr(res, "encoding", None) or "utf-8"
            return b"".join(chunks).decode(enc, "replace")
        finally:
            close = getattr(res, "close", None)
            if close:
                close()
    raise ValueError("demasiadas redirecciones de iShares")


def _ishares_plain(product_url, label="ficha", variant="base"):
    """Texto plano (sin etiquetas) de la ficha de producto de iShares, con UNA sola descarga por URL y por run: el NAV y la ficha de
    «Key Facts» salen de la misma página y antes la bajaban dos veces (el doble de peticiones a ishares.com, y los facts sin reintento).
    Reintenta UNA vez solo ante fallos transitorios (timeout, error de conexión, HTTP 5xx/429): un 403/404 o una página de captcha
    (200 sin el patrón) no se arreglan reintentando. El fallo también se recuerda (no se vuelve a pedir una página que ya ha fallado).
    `variant`: ver ishares_request (por defecto la petición de siempre). Lanza la excepción si no se pudo."""
    key = product_url if variant == "base" else (product_url, variant)
    hit = _ISHARES_PAGES.get(key)
    if isinstance(hit, Exception):
        raise hit
    if hit is not None:
        return hit
    url, headers = ishares_request(product_url, variant)
    err = None
    for attempt in range(ISHARES_TRIES):
        if _budget_exhausted():
            err = TimeoutError("presupuesto de tiempo del job agotado")
            break
        try:
            text = _ishares_get_text(url, headers)
            # Strip tags to plain text so we don't depend on exact HTML structure/classes.
            plain = re.sub(r'<[^>]+>', ' ', text)
            plain = re.sub(r'\s+', ' ', plain)
            _ISHARES_PAGES[key] = plain
            return plain
        except Exception as e:
            err = e
            code = getattr(getattr(e, "response", None), "status_code", None)
            transient = isinstance(e, (requests.Timeout, requests.ConnectionError)) or (code is not None and (code >= 500 or code == 429))
            if transient and attempt < ISHARES_TRIES - 1:
                print(f"  ! ishares scrape {label}: {type(e).__name__} transitorio, reintento", file=sys.stderr)
                _nap(ISHARES_RETRY_WAIT)
                continue
            break
    if not isinstance(err, TimeoutError):      # un fallo por falta de presupuesto no es de la página: no se recuerda
        _ISHARES_PAGES[key] = err
    raise err


def fetch_ishares_nav(product_url, isin):
    """
    Scrapes the exact Class S NAV straight off the fund's public ishares.com product
    page. Returns None (never raises) if the page layout doesn't match what we expect,
    so callers can fall back to the proxy-ETF approximation instead of crashing.
    """
    try:
        return parse_ishares_nav(_ishares_plain(product_url, isin), isin)
    except Exception as e:
        print(f"  ! ishares scrape failed for {isin}: {e} -- falling back to proxy", file=sys.stderr)
        return None


def fetch_ishares_nav_freshest(product_url, isin, variants=NAV_FETCH_VARIANTS):
    """Como fetch_ishares_nav, pero pide la ficha con cada variante de la petición (ver ishares_request) y se queda con el NAV de fecha MÁS RECIENTE
    (empate: la última variante, la «fresca»). Defensa contra una copia en caché más vieja que la que ve un navegador. Añade al resultado `nav_variant`
    (qué variante ganó) y, si una variante distinta de `base` supera a `base`, `nav_gain_days` (días de ventaja). La ficha ganadora pasa a ser la que
    usa fetch_ishares_fund_facts (una sola ficha por URL). Nunca lanza: None si ninguna variante da un NAV fiable."""
    found = []
    for v in variants:
        try:
            r = parse_ishares_nav(_ishares_plain(product_url, isin, v), isin)
        except Exception as e:
            print(f"  ! ishares scrape failed for {isin} ({v}): {e}", file=sys.stderr)
            r = None
        if r:
            found.append((v, r))
    if not found:
        print(f"  ! ishares scrape failed for {isin} (todas las variantes) -- falling back to proxy", file=sys.stderr)
        return None
    best = found[0]
    for cand in found[1:]:
        if (cand[1].get("nav_date_iso") or "") >= (best[1].get("nav_date_iso") or ""):
            best = cand
    out = dict(best[1], nav_variant=best[0])
    base = dict(found).get("base")
    if best[0] != "base" and base and base.get("nav_date_iso") and out.get("nav_date_iso") and out["nav_date_iso"] > base["nav_date_iso"]:
        out["nav_gain_days"] = (datetime.strptime(out["nav_date_iso"], "%Y-%m-%d") - datetime.strptime(base["nav_date_iso"], "%Y-%m-%d")).days
    if best[0] != "base" and (product_url, best[0]) in _ISHARES_PAGES:
        _ISHARES_PAGES[product_url] = _ISHARES_PAGES[(product_url, best[0])]
    return out


# La unidad viene en cualquier capitalización ("EUR 1.20 B", "USD 29.5 bn", "EUR 820.50 M"). Sin unidad, iShares escribe el número
# agrupado con comas ("EUR 1,293,192,323") o, en la web suiza que scrapeamos, con apóstrofo tipográfico ("EUR 1’296’938’547"):
# antes solo se aceptaban comas y el AUM de las clases S salía vacío. Se admiten también apóstrofo recto y espacios finos.
_SEP = "’'\u2019\u202f\u00a0,"
_NUM_AUM = r"(\d{1,3}(?:[" + _SEP + r"]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_AUM_RE = r'([A-Z]{3})\s*' + _NUM_AUM + r'\s*((?i:bn|mn|mm|k|m|b))?\b'
_AUM_U = {"k": "k", "m": "m", "mn": "m", "mm": "m", "bn": "bn", "b": "bn"}


def _fmt_aum(m):
    """'EUR', '809.12', 'M' -> 'EUR 809.12 m'; sin unidad se compacta ('EUR 1’296’938’547' -> 'EUR 1.30 bn'); sin unidad y < 1000 es ambiguo -> None."""
    ccy, num, unit = m.group(1), re.sub("[" + _SEP + "]", "", m.group(2)), (m.group(3) or "").lower()
    if unit:
        return f"{ccy} {num} {_AUM_U[unit]}"
    try:
        v = float(num)
    except ValueError:
        return None
    if v < 1000:
        return None
    if v >= 1e9:
        return f"{ccy} {v / 1e9:.2f} bn"
    if v >= 1e6:
        return f"{ccy} {v / 1e6:.2f} m"
    return f"{ccy} {v:,.0f}"


def _pct(txt, lo=0.0, hi=10.0):
    """Porcentaje de comisión del texto plano de iShares -> float o None (fuera de rango = basura, no se publica)."""
    try:
        v = float(txt)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def scan_fund_facts(plain):
    """
    Lee el bloque «Key Facts» del texto plano (sin etiquetas) de una ficha de iShares: la de las clases S (fondos indexados) y la de
    los ETF (SWDA, EIMI, IMEU) y ETC (SGLN), cuyas etiquetas cambian un poco («Total Expense Ratio», «Net Assets of Share Class»,
    «Fund Manager»/«Arranger»...). Cada campo va en su propio try: uno malformado se descarta sin perder los demás.
    """
    facts = {}

    def put(key, fn):
        try:
            v = fn()
            if v is not None and v != "":
                facts[key] = v
        except Exception as e:
            print(f"  ! fund fact {key} no parseable: {e}", file=sys.stderr)

    def rx(pattern, grp=1, flags=0):
        m = re.search(pattern, plain, flags)
        return m.group(grp).strip() if m else None

    _D = r'[\d/A-Za-z]+'
    put("class_launch_date", lambda: rx(r'Share Class [Ll]aunch [Dd]ate\s+(' + _D + ')'))
    put("class_inception_date", lambda: rx(r'Inception Date\s+(' + _D + ')'))
    put("fund_launch_date", lambda: rx(r'Fund Launch Date\s+(' + _D + ')'))
    # number WITH decimals and its unit (k / m / bn): "EUR 809.12 m", not "EUR 809"
    put("class_aum", lambda: (lambda m: _fmt_aum(m) if m else None)(re.search(r'Net Assets(?: of Share Class)?\s+as of\s+' + _D + r'\s+' + _AUM_RE, plain)))
    put("fund_aum", lambda: (lambda m: _fmt_aum(m) if m else None)(re.search(r'Net Assets of Fund\s+as of\s+' + _D + r'\s+' + _AUM_RE, plain)))
    put("benchmark", lambda: rx(r'Benchmark Index\s+([A-Za-z0-9 ,()%.\-]{1,120}?)\s+(?:Initial Charge|Management Fee|Shares Outstanding)')
        or rx(r'Base Currency\s+[A-Z]{3}\s+Index\s+([A-Za-z0-9 ,()%.\-]{1,120}?)\s+(?:Tonnes in Trust|Ounces in Trust)'))
    put("management_company", lambda: rx(r'Management Company\s+([A-Za-z0-9 .,()]{1,120}?)\s+(?:Dealing Settlement|Bloomberg Ticker)')
        or rx(r'Fund Manager\s+([A-Za-z0-9 .,()]{1,120}?)\s+Custodian') or rx(r'Arranger\s+([A-Za-z0-9 .,()]{1,120}?)\s+Custodian'))
    put("morningstar_category", lambda: rx(r'Morningstar Category\s+([A-Za-z0-9 &\-]{1,120}?)\s+Dealing Frequency'))
    put("ongoing_charges_pct", lambda: _pct(rx(r'(?:Ongoing Charges Figures|Total Expense Ratio)\s+(\d+(?:\.\d+)?)\s*%')))
    put("management_fee_pct", lambda: _pct(rx(r'Management Fee\s+(\d+(?:\.\d+)?)\s*%')))
    # en la ficha de las clases S estos dos vienen como «0.00%» / «0.00» (sin %) o como «-» (= no hay): el «-» no se publica
    put("performance_fee_pct", lambda: _pct(rx(r'Performance Fee\s+(\d+(?:\.\d+)?)(?:\s*%|(?=\s))'), hi=50.0))
    put("initial_charge_pct", lambda: _pct(rx(r'Initial Charge\s+(\d+(?:\.\d+)?)(?:\s*%|(?=\s))')))
    put("base_currency", lambda: rx(r'Base Currency\s+([A-Z]{3})\b'))
    put("share_class_currency", lambda: rx(r'Share Class Currency\s+([A-Z]{3})\b'))
    put("use_of_income", lambda: rx(r'Use of Income\s+(Accumulating|Distributing|No Income)\b'))
    # «Product Structure … Methodology …»: UNA sola búsqueda para los dos campos (con cotas {1,120}: sin retroceso cúbico, AU-05)
    struct = re.search(r'Product Structure\s+([A-Za-z ]{1,120}?)\s+Methodology\s+([A-Za-z ]{1,120}?)\s+(?:Issuing Company|UCITS Eligible|Administrator|Arranger)', plain)
    put("structure", lambda: struct.group(1).strip() if struct else None)
    put("methodology", lambda: struct.group(2).strip() if struct else None)
    put("holdings", lambda: (lambda v: int(re.sub("[" + _SEP + "]", "", v)) if v else None)(rx(r'Number of Holdings\s+as of\s+' + _D + r'\s+(\d[\d’\',\u2019]*)')))
    put("domicile", lambda: rx(r'Domicile\s+([A-Z][a-z]+)\b'))
    return facts


def fetch_ishares_fund_facts(product_url):
    """
    Scrapes the 'Key Facts' block of the fund's ishares.com product page (scan_fund_facts). Best-effort and resilient --
    any field that isn't found (or if the page structure changes) is simply left out, never raises.
    """
    try:
        return scan_fund_facts(_ishares_plain(product_url, product_url))
    except Exception as e:
        print(f"  ! fund facts scrape failed for {product_url}: {e}", file=sys.stderr)
        return {}


def compute_fund_analytics(proxy_symbol):
    """
    Computes annual returns (per calendar year), period returns (YTD/1Y/2Y/3Y/5Y/10Y),
    and annualized volatility (12m/3y/5y) from the proxy ETF's own long-term daily
    price history. This is an approximation of your actual Class S fund (same index,
    slightly different fee drag), used because the exact fund has no yfinance ticker
    and iShares doesn't publish these tables in scrapable form (their site renders
    them client-side via JS, empty in the raw HTML).
    """
    try:
        # "max" y no "10y": con "10y" Yahoo devuelve unos días MENOS de 10 años y la rentabilidad a 10 años salía vacía (nearest_price
        # no encuentra precio anterior a la fecha objetivo). Luego se recortan las rentabilidades anuales a los últimos 10 años naturales.
        # La misma serie (mismos argumentos de yf_history) que attach_histories descargó en este run para el gráfico: se reutiliza (AX-08).
        hist = _FULL_SERIES.get(proxy_symbol)
        if hist is None:
            hist = yf_history(proxy_symbol, period="max", interval="1d")
        hist = hist.dropna(subset=["Close"])
        if hist.empty or len(hist) < 30:
            return {}
        dates = [d.date() for d in hist.index]
        closes = [float(c) for c in hist["Close"].tolist()]

        annual_returns = {}
        for y in sorted(set(d.year for d in dates if d.year >= dates[-1].year - 9)):
            idxs = [i for i, d in enumerate(dates) if d.year == y]
            prev = [i for i, d in enumerate(dates) if d.year == y - 1]
            if not idxs or not prev:
                continue  # sin cierre del año anterior (primer año parcial) no hay rentabilidad anual real
            annual_returns[str(y)] = round((closes[idxs[-1]] / closes[prev[-1]] - 1) * 100, 2)

        last_price = closes[-1]
        last_date = dates[-1]

        def nearest_price_on_or_before(target_date):
            best = None
            for i, d in enumerate(dates):
                if d <= target_date:
                    best = i
                else:
                    break
            return closes[best] if best is not None else None

        period_returns = {}
        from datetime import date as _date
        jan1 = _date(last_date.year, 1, 1)
        p = nearest_price_on_or_before(jan1) or closes[0]
        period_returns["ytd"] = round((last_price / p - 1) * 100, 2)
        for label, n in [("1y", 1), ("2y", 2), ("3y", 3), ("5y", 5), ("10y", 10)]:
            try:
                target = last_date.replace(year=last_date.year - n)
            except ValueError:
                target = last_date.replace(year=last_date.year - n, day=28)
            p = nearest_price_on_or_before(target)
            if p:
                period_returns[label] = round((last_price / p - 1) * 100, 2)

        def volatility_over(days_back):
            sub = closes[-days_back:] if len(closes) > days_back else closes
            if len(sub) < 10:
                return None
            rets = [math.log(sub[i] / sub[i-1]) for i in range(1, len(sub))]
            mean = sum(rets) / len(rets)
            variance = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
            return round((variance ** 0.5) * (252 ** 0.5) * 100, 2)

        volatility = {"12m": volatility_over(252), "3y": volatility_over(252*3), "5y": volatility_over(252*5)}

        return {"annual_returns": annual_returns, "period_returns": period_returns, "volatility": volatility}
    except Exception as e:
        print(f"  ! fund analytics failed for {proxy_symbol}: {e}", file=sys.stderr)
        return {}


def _prev_by(rows, key):
    """Filas del feed anterior indexadas por `key` (isin/symbol); tolera feed ausente o con formato raro."""
    try:
        return {r[key]: r for r in (rows or []) if isinstance(r, dict) and r.get(key)}
    except Exception:
        return {}


def attach_fund_extras(funds, prev=None, fetch_facts=None, fetch_analytics=None):
    """
    A los ETF de «Explorar» (FUNDS) les añade lo mismo que llevan tus fondos: `facts` (ficha de iShares: TER, patrimonio, índice...)
    y `analytics` (rentabilidad por años/periodos y volatilidad, calculadas sobre su propia cotización, en su divisa).
    Si el scrape o el cálculo fallan se reutiliza lo del feed anterior; si tampoco hay, el campo se omite (la ficha no enseña la fila).
    """
    fetch_facts = fetch_facts or fetch_ishares_fund_facts
    fetch_analytics = fetch_analytics or compute_fund_analytics
    old = _prev_by(prev, "symbol")
    for f in funds:
        try:
            sym, url = f.get("symbol"), FUND_FACT_URLS.get(f.get("symbol"))
            if url:
                facts = fetch_facts(url)
                if not (facts and len(facts) >= 3):          # menos de 3 campos = página rota/captcha: mejor lo de antes
                    facts = (old.get(sym) or {}).get("facts") or facts
                if facts:
                    f["facts"] = facts
            an = fetch_analytics(f.get("symbol"))
            if not an:
                an = (old.get(f.get("symbol")) or {}).get("analytics")
            if an:
                f["analytics"] = an
        except Exception as e:
            print(f"  ! extras de {f.get('symbol')}: {e}", file=sys.stderr)
    return funds


# ---------------------------------------------------------------------------
# Altcoin Season Index: % of the top-N altcoins that beat Bitcoin over the last 90 days.
# Same rule as blockchaincenter.net: stablecoins and wrapped / staked / asset-backed tokens
# are NOT altcoins for this purpose (they track something else, so counting them skews it).
# Computed here (not in the browser) because CoinGecko's API has no 90-day change field:
# `price_change_percentage` only accepts 1h/24h/7d/14d/30d/200d/1y, so the old client-side
# calculation always came back empty. The coin list + market caps come from CoinGecko
# (1 + a few category calls, no key), the 90-day prices from Yahoo (`SYM-USD`), which the
# rest of this script already uses.
# ---------------------------------------------------------------------------
ALT_WINDOW_DAYS = 90
ALT_TOP_N = 50            # altcoins counted (BTC is the yardstick, not part of the count)
ALT_MIN_COINS = 30        # fewer usable coins than this => no index (better "—" than a noisy number)
ALT_MAX_TRIES = 90        # cap on Yahoo lookups (each failed ticker costs a request)
ALT_PRICE_TOLERANCE = 0.15  # Yahoo's last close must be within 15 % of CoinGecko's price, else the ticker is a different coin
ALT_EXCLUDE_CATEGORIES = ("stablecoins", "wrapped-tokens", "liquid-staking-tokens", "tokenized-gold")
_ALT_EXCLUDE_SYMBOLS = {
    # stablecoins
    "USDT", "USDC", "DAI", "USDE", "USDS", "FDUSD", "PYUSD", "TUSD", "USD1", "USDD", "USDG", "RLUSD", "FRAX",
    "GUSD", "USDP", "LUSD", "USDTB", "BUIDL", "USYC", "BFUSD", "USDF", "USDY", "EURC", "EURS", "CRVUSD", "GHO",
    "SUSDS", "SUSDE", "USDC.E", "BSC-USD", "USDX", "USDT0", "USD0",
    # wrapped / staked / bridged / asset-backed
    "WBTC", "WETH", "STETH", "WSTETH", "WEETH", "CBBTC", "CBETH", "RETH", "WBETH", "BTCB", "EETH", "LBTC",
    "SOLVBTC", "XAUT", "PAXG", "JITOSOL", "MSOL", "BNSOL", "WSOL", "METH", "OSETH", "ETHX", "SWETH", "TBTC",
}
_ALT_EXCLUDE_NAME_RE = re.compile(r"\b(wrapped|staked|bridged|restaked)\b|stablecoin", re.I)
_CG_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal-portfolio-dashboard/1.0)", "Accept": "application/json"}


def _cg_markets(params, tries=3):
    """GET CoinGecko /coins/markets (public, no key) with retries on 429/5xx. Returns the JSON list or raises."""
    last = None
    for i in range(tries):
        if _budget_exhausted():
            raise TimeoutError("presupuesto de tiempo del job agotado")
        try:
            res = requests.get("https://api.coingecko.com/api/v3/coins/markets", params=params,
                               headers=_CG_HEADERS, timeout=_net_timeout(20))
            if res.status_code in (429, 500, 502, 503, 504) and i < tries - 1:
                _nap(8 * (i + 1)); continue
            res.raise_for_status()
            data = res.json()
            if not isinstance(data, list):
                raise ValueError("respuesta inesperada de CoinGecko")
            return data
        except (requests.RequestException, ValueError) as e:
            last = e
            if i < tries - 1:
                _nap(4 * (i + 1))
    raise last


def _alt_excluded_ids():
    """Ids of coins CoinGecko files under stablecoins / wrapped / liquid-staking / tokenized-gold. Best-effort:
    a category call that fails just contributes nothing (the static symbol list still covers the big ones)."""
    ids = set()
    for cat in ALT_EXCLUDE_CATEGORIES:
        if _budget_exhausted():
            break
        try:
            rows = _cg_markets({"vs_currency": "usd", "category": cat, "order": "market_cap_desc", "per_page": 250, "page": 1})
            ids.update(str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("id"))
        except Exception as e:
            print(f"  ! altcoin season: categoría {cat} no disponible ({type(e).__name__})", file=sys.stderr)
        _nap(2.5)  # sin clave el límite de CoinGecko es bajo: no se le martillea
    return ids


def _alt_is_excluded(coin, excluded_ids):
    sym = str(coin.get("symbol") or "").upper()
    return (str(coin.get("id")) in excluded_ids or sym in _ALT_EXCLUDE_SYMBOLS
            or bool(_ALT_EXCLUDE_NAME_RE.search(str(coin.get("name") or ""))))


def _alt_change_pct(symbol, cg_price=None, window=ALT_WINDOW_DAYS):
    """% change of `symbol`-USD over `window` days from Yahoo daily closes, or None when it can't be trusted:
    no data, listed less than `window` days ago, or the Yahoo ticker is a different coin than CoinGecko's
    (last close further than ALT_PRICE_TOLERANCE from CoinGecko's current price)."""
    hist = yf_history(f"{symbol.upper()}-USD", tries=1, period="130d", interval="1d")
    hist = hist.dropna(subset=["Close"]) if hist is not None else None
    if hist is None or hist.empty or len(hist) < window // 2:
        return None
    last = float(hist["Close"].iloc[-1])
    if last <= 0:
        return None
    if cg_price:
        ratio = last / float(cg_price)
        if not (1 - ALT_PRICE_TOLERANCE <= ratio <= 1 + ALT_PRICE_TOLERANCE):
            return None
    cutoff = hist.index[-1] - timedelta(days=window)
    ref = hist[hist.index <= cutoff]
    if ref.empty:
        return None
    if (cutoff - ref.index[-1]).days > 5:  # the nearest bar is too far from the cutoff: gap in the data
        return None
    base = float(ref["Close"].iloc[-1])
    return (last / base - 1) * 100 if base > 0 else None


def compute_altcoin_season(coins, excluded_ids, change_fn=_alt_change_pct):
    """coins: CoinGecko /coins/markets rows (market-cap order). Returns the index dict or None.
    Bitcoin is the yardstick; the first ALT_TOP_N non-excluded coins with a trustworthy 90-day change are counted
    (a coin whose Yahoo ticker doesn't check out is skipped and the next one takes its place)."""
    btc = next((c for c in coins if str(c.get("id")) == "bitcoin"), None)
    if not btc:
        return None
    btc_change = change_fn("BTC", btc.get("current_price"))
    if btc_change is None:
        return None
    changes, tries = [], 0
    for c in coins:
        if len(changes) >= ALT_TOP_N or tries >= ALT_MAX_TRIES:
            break
        if str(c.get("id")) == "bitcoin" or _alt_is_excluded(c, excluded_ids):
            continue
        sym = str(c.get("symbol") or "").strip()
        if not sym:
            continue
        tries += 1
        try:
            ch = change_fn(sym, c.get("current_price"))
        except TimeoutError:
            break  # presupuesto de tiempo agotado: con lo que haya
        except Exception:
            ch = None
        if ch is not None and math.isfinite(ch):
            changes.append(ch)
    if len(changes) < ALT_MIN_COINS:
        print(f"  ! altcoin season: solo {len(changes)} monedas utilizables (mínimo {ALT_MIN_COINS}); no se publica", file=sys.stderr)
        return None
    beating = sum(1 for ch in changes if ch > btc_change)
    return {
        "value": int(round(beating / len(changes) * 100)),
        "outperforming": beating,
        "total": len(changes),
        "window_days": ALT_WINDOW_DAYS,
        "btc_change_pct": round(btc_change, 1),
        "source": "coingecko+yahoo",
    }


def build_altcoin_season(prev=None):
    """Altcoin Season Index for the feed, or None. If today's calculation fails and the previous feed has one, that
    one is reused flagged `stale` (it moves slowly; better than blanking the card)."""
    global _YF_FAIL_STREAK
    streak = _YF_FAIL_STREAK  # many unmapped tickers would trip the Yahoo circuit breaker for the rest of the run
    try:
        coins = _cg_markets({"vs_currency": "usd", "order": "market_cap_desc", "per_page": 100, "page": 1})
        _nap(2.5)
        result = compute_altcoin_season(coins, _alt_excluded_ids())
        if result:
            return result
    except Exception as e:
        print(f"  ! altcoin season failed: {type(e).__name__}: {e}", file=sys.stderr)
    finally:
        _YF_FAIL_STREAK = streak
    try:
        old = (prev or {}).get("market_mood", {}).get("altcoin_season")
        if isinstance(old, dict) and isinstance(old.get("value"), (int, float)):
            old = dict(old)
            old["stale"] = True
            old["stale_since"] = old.get("stale_since") or (str((prev or {}).get("generated_at", ""))[:10] or None)
            print("  ! altcoin season: se reutiliza el valor del feed anterior (stale)", file=sys.stderr)
            return old
    except Exception:
        pass
    return None


def cnn_put_call_ratio(block):
    """CNN's `put_call_options` block carries a 0-100 score (what `value` holds) AND a daily series whose `y` is the
    actual put/call ratio (~0.5-1.5). Returns the latest ratio, or None if the series is missing/implausible
    (undocumented endpoint: best-effort, never raises)."""
    try:
        y = float(block["data"][-1]["y"])
        return round(y, 3) if 0 < y < 5 else None
    except Exception:
        return None


# --- Frescura de market_mood y staking (BE-15). Un endpoint «congelado» (CNN no está documentado, alternative.me y Lido guardan
# un timestamp que nadie miraba) pasaba por actual. Si la fuente trae fecha y es más vieja que esto, la entrada se publica `stale`.
MOOD_MAX_AGE_DAYS = 3
# Una entrada de market_mood que falla hoy se arrastra del feed anterior (marcada `stale`) solo si lleva como mucho este tiempo así:
# pasado, mejor que desaparezca (y lo vea el sanity-check) que enseñar un VIX de hace una semana como vigente.
MOOD_MAX_CARRY_DAYS = 3
_MOOD_KEYS = ("vix", "vix_50ma", "stock_fear_greed", "market_momentum", "put_call", "junk_bond_demand", "safe_haven_demand",
              "crypto_fear_greed")


def _source_date(ts):
    """Fecha (date, UTC) de un timestamp de una fuente externa: epoch en segundos o milisegundos, o ISO 8601. None si no se entiende."""
    try:
        if isinstance(ts, bool):
            return None
        if isinstance(ts, (int, float)) or (isinstance(ts, str) and re.fullmatch(r"\d{9,13}(\.\d+)?", ts.strip())):
            v = float(ts)
            if v > 1e11:        # milisegundos
                v /= 1000.0
            d = datetime.fromtimestamp(v, tz=timezone.utc).date()
        elif isinstance(ts, str):
            d = datetime.fromisoformat(ts.strip().replace("Z", "+00:00")).date()
        else:
            return None
        return d if datetime(2000, 1, 1).date() <= d <= datetime.now(timezone.utc).date() + timedelta(days=2) else None
    except (ValueError, OverflowError, OSError):
        return None


def _stamp_freshness(entry, ts, today=None, publish_date=False):
    """Si `ts` se entiende, y es más vieja que MOOD_MAX_AGE_DAYS, marca la entrada `stale` (+ `stale_since`). Con publish_date, además
    publica `as_of` (YYYY-MM-DD). Sin fecha utilizable no toca nada (no se inventa ni frescura ni antigüedad). Devuelve la entrada."""
    d = _source_date(ts)
    if d is None or not isinstance(entry, dict):
        return entry
    today = today or datetime.now(timezone.utc).date()
    if publish_date:
        entry["as_of"] = d.isoformat()
    if (today - d).days > MOOD_MAX_AGE_DAYS:
        entry["stale"] = True
        entry["stale_since"] = d.isoformat()
        print(f"  ! dato de {d.isoformat()} ({(today - d).days} días): se publica marcado como antiguo", file=sys.stderr)
    return entry


def carry_previous_mood(mood, prev, today=None):
    """Para cada indicador de `market_mood` que hoy ha fallado (VIX, Fear & Greed de bolsa y sus componentes, Fear & Greed cripto) y que
    el feed anterior sí tenía, reutiliza el anterior marcado `stale` (+ `stale_since`, que se conserva entre reutilizaciones). Como el
    resto de secciones (tipos, IPC, altcoin season, staking): antes, si VIX y CNN fallaban a la vez, `market_mood` quedaba sin VIX ni Fear
    & Greed de bolsa y el sanity-check bloqueaba TODA la publicación. Pasados MOOD_MAX_CARRY_DAYS no se arrastra. Devuelve `mood`."""
    today = today or datetime.now(timezone.utc).date()
    try:
        old_mood = (prev or {}).get("market_mood")
        old_mood = old_mood if isinstance(old_mood, dict) else {}
        since_default = str((prev or {}).get("generated_at", ""))[:10] or None
        for key in _MOOD_KEYS:
            old = old_mood.get(key)
            if key in mood or not (isinstance(old, dict) and isinstance(old.get("value"), (int, float)) and not isinstance(old.get("value"), bool)):
                continue
            since = old.get("stale_since") or since_default
            try:
                if (today - datetime.strptime(str(since)[:10], "%Y-%m-%d").date()).days > MOOD_MAX_CARRY_DAYS:
                    continue
            except ValueError:
                continue
            row = dict(old)
            row["stale"] = True
            row["stale_since"] = since
            mood[key] = row
            print(f"  ! market_mood.{key}: se reutiliza el valor del feed anterior (stale desde {since})", file=sys.stderr)
    except Exception as e:  # noqa: BLE001 - nunca debe tirar el run
        print(f"  ! no se pudo reutilizar el market_mood anterior: {type(e).__name__}", file=sys.stderr)
    return mood


LIDO_API = "https://eth-api.lido.fi/v1/protocol/steth/apr"
_STAKING_HEADERS = {"User-Agent": "personal-portfolio-dashboard/1.0"}


def parse_lido_apr(last_json, sma_json):
    """Lido's /apr/last and /apr/sma responses -> feed dict, or None if `last` is missing/implausible.
    `apr` is Lido's own figure (linear annualisation of the latest oracle rebase), in %; the SMA is the 7-day mean.
    Pure function (no network) so it can be tested; never raises."""
    try:
        d = last_json["data"]
        apr = float(d["apr"])
        if not (0 < apr < 50):
            return None
        out = {"apr": round(apr, 3), "as_of": int(d["timeUnix"]), "source": "lido"}
    except Exception:
        return None
    try:
        sma = float(sma_json["data"]["smaApr"])
        if 0 < sma < 50:
            out["apr_sma7"] = round(sma, 3)
    except Exception:
        pass
    return out


def fetch_lido_apr():
    """Keyless public API. Returns the parsed dict or None (the caller handles the stale fallback)."""
    if _budget_exhausted():
        raise TimeoutError("presupuesto de tiempo del job agotado")
    last = requests.get(f"{LIDO_API}/last", headers=_STAKING_HEADERS, timeout=_net_timeout(15))
    last.raise_for_status()
    sma_json = None
    try:
        sma = requests.get(f"{LIDO_API}/sma", headers=_STAKING_HEADERS, timeout=_net_timeout(15))
        sma.raise_for_status()
        sma_json = sma.json()
    except Exception as e:
        print(f"  ! lido apr/sma failed (se sigue solo con apr/last): {e}", file=sys.stderr)
    parsed = parse_lido_apr(last.json(), sma_json)
    if not parsed:
        print("  ! lido apr: respuesta inesperada o fuera de rango", file=sys.stderr)
    return parsed


# Staking rates published in the public feed (rates only: NEVER amounts or balances), keyed by the name the
# dashboard looks up (see STAKING_FEED in portfolio.html). To add another coin with a keyless public API: write a
# `fetch_xxx()` returning {"apr": <percent>, "as_of": <unix>, "source": "<name>", "apr_sma7": <optional>} or None,
# register it here, and map the coin's CoinGecko id to the key in the dashboard. Coins without a public source
# are handled in the dashboard with a manual APR instead.
STAKING_PROVIDERS = {
    "eth_lido": fetch_lido_apr,
}


def build_staking(prev=None):
    """`staking` section of the feed: {key: rate dict}. A provider that fails keeps the previous feed's value
    flagged `stale` (it moves slowly; better than blanking the panel); with no previous value it is omitted."""
    staking = {}
    for key, fetch in STAKING_PROVIDERS.items():
        try:
            parsed = fetch()
            if parsed:
                staking[key] = _stamp_freshness(parsed, parsed.get("as_of"))
        except Exception as e:
            print(f"  ! staking {key} failed: {type(e).__name__}: {e}", file=sys.stderr)
        if key in staking:
            continue
        try:
            old = ((prev or {}).get("staking") or {}).get(key)
            if isinstance(old, dict) and isinstance(old.get("apr"), (int, float)):
                old = dict(old)
                old["stale"] = True
                old["stale_since"] = old.get("stale_since") or (str((prev or {}).get("generated_at", ""))[:10] or None)
                staking[key] = old
                print(f"  ! staking {key}: se reutiliza el valor del feed anterior (stale)", file=sys.stderr)
        except Exception:
            pass
    return staking


def build_market_mood(prev_feed=None, include_altcoin=True):
    """`prev_feed`: feed anterior (por defecto el de PREV_FEED_PATH); `include_altcoin=False` omite el índice de altcoins (hasta ~90 peticiones a
    Yahoo; el feed v2 no lo publica).

    VIX (volatility) + its 50-day moving average via yfinance, the crypto Fear & Greed
    Index via alternative.me (free, public, no key), and CNN's stock-market Fear & Greed
    Index (including its sub-components: momentum, breadth/strength, put/call, junk bond
    and safe-haven demand) via CNN's own public dataviz endpoint that powers their site's
    widget. That last one is undocumented/unofficial -- best-effort, and simply omitted
    if CNN ever changes it, same as everything else scraped in this script."""
    mood = {}
    try:
        hist = yf_history("^VIX", period="3mo", interval="1d")
        if not hist.empty:
            closes = hist["Close"].tolist()
            last = float(closes[-1])
            prev = float(closes[-2]) if len(closes) > 1 else last
            change_pct = (last / prev - 1) * 100 if prev else 0.0
            sma_window = closes[-50:] if len(closes) >= 50 else closes
            sma50 = sum(float(c) for c in sma_window) / len(sma_window)
            mood["vix"] = {"value": round(last, 2), "change_pct": round(change_pct, 2)}
            mood["vix_50ma"] = {"value": round(sma50, 2)}
    except Exception as e:
        print(f"  ! VIX fetch failed: {e}", file=sys.stderr)

    try:
        if _budget_exhausted():
            raise TimeoutError("presupuesto de tiempo del job agotado")
        res = requests.get("https://api.alternative.me/fng/?limit=1", timeout=_net_timeout(15))
        res.raise_for_status()
        d = res.json()["data"][0]
        mood["crypto_fear_greed"] = {"value": int(d["value"]), "classification": d["value_classification"]}
        try:
            mood["crypto_fear_greed"]["timestamp"] = int(d["timestamp"])  # unix, 00:00 UTC del día de la lectura (alternative.me)
            _stamp_freshness(mood["crypto_fear_greed"], mood["crypto_fear_greed"]["timestamp"])
        except (KeyError, TypeError, ValueError):
            pass
    except Exception as e:
        print(f"  ! fear & greed fetch failed: {e}", file=sys.stderr)

    try:
        if _budget_exhausted():
            raise TimeoutError("presupuesto de tiempo del job agotado")
        headers = {"User-Agent": "Mozilla/5.0 (compatible; personal-portfolio-dashboard/1.0)"}
        res = requests.get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata", headers=headers, timeout=_net_timeout(15))
        res.raise_for_status()
        d = res.json()
        def sub(key):
            try:
                v = d[key]
                out = {"value": round(float(v.get("score")), 1), "rating": v.get("rating")}
            except Exception:
                return None
            # CNN trae `timestamp` en el bloque (endpoint no documentado: si no se entiende, no se publica ni se juzga la frescura)
            return _stamp_freshness(out, v.get("timestamp"), publish_date=True)
        fg = sub("fear_and_greed")
        if fg: mood["stock_fear_greed"] = fg
        mom = sub("market_momentum_sp500")
        if mom: mood["market_momentum"] = mom
        pc = sub("put_call_options")
        if pc:
            ratio = cnn_put_call_ratio(d.get("put_call_options"))
            if ratio is not None:
                pc["ratio"] = ratio  # the real put/call ratio; `value` is CNN's 0-100 score for that component
            mood["put_call"] = pc
        junk = sub("junk_bond_demand")
        if junk: mood["junk_bond_demand"] = junk
        safe = sub("safe_haven_demand")
        if safe: mood["safe_haven_demand"] = safe
    except Exception as e:
        print(f"  ! CNN fear & greed fetch failed (unofficial endpoint, best-effort): {e}", file=sys.stderr)

    prev_feed = _load_prev_feed() if prev_feed is None else prev_feed       # (`prev` de arriba es el cierre anterior del VIX)
    alt = build_altcoin_season(prev_feed) if include_altcoin else None
    if alt:
        mood["altcoin_season"] = alt

    return carry_previous_mood(mood, prev_feed)


def build_benchmarks():
    """90-day daily closes for S&P 500 and an MSCI World proxy, for portfolio comparison charts."""
    benchmarks = {}
    for key, symbol in [("sp500", "^GSPC"), ("msci_world", "URTH")]:
        try:
            hist = yf_history(symbol, period="90d", interval="1d").dropna(subset=["Close"])
            benchmarks[key] = [
                {"date": idx.strftime("%Y-%m-%d"), "close": round(float(row["Close"]), 4)}
                for idx, row in hist.iterrows()
            ]
        except Exception as e:
            print(f"  ! benchmark {symbol} failed: {e}", file=sys.stderr)
            benchmarks[key] = []
    return benchmarks


def sanitize_for_json(obj):
    """
    Recursively replaces NaN/Infinity floats with None (JSON null).
    Python's json.dump writes bare NaN/Infinity tokens by default, which is
    NOT valid JSON per spec -- browsers' JSON.parse() rejects it outright,
    silently breaking the whole feed for a single bad value anywhere in it.
    """
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_for_json(v) for v in obj]
    return obj


def hold_jumps(data, prev, allow_regression=False):
    """Compara cada símbolo con su fila publicada (la MISMA regla que el job publish: sanity_check.row_continuity). Un salto que explica un split de
    Yahoo se publica; uno sin explicación, o un split que la serie aún no refleja, deja SOLO ese símbolo en su fila publicada, marcada `stale`, y así en
    cada run hasta que se confirme o el dueño lance con allow_regression. Por encima del tope (splits.limit) no se toca nada y el validador bloquea.
    Devuelve lo que se añade a `health` ({} si no hay casos)."""
    held, applied, n = {}, {}, 0
    for key in sanity_check.HISTORY_LISTS:
        prev_by = _prev_by(prev.get(key), "symbol")
        for i, row in enumerate(data[key]):
            n += 1
            sym, old = row["symbol"], prev_by.get(row["symbol"])
            if not old:
                continue
            why, used = sanity_check.row_continuity(row, old, [list(s) for s in _SPLITS.get(sym, [])])
            if why and not allow_regression:
                held[sym] = (key, i, old)
                print(f"  ! {sym}: salto de nivel sin explicación ({why}): se retiene lo publicado; splits de Yahoo: {_SPLITS.get(sym, [])[-3:]}", file=sys.stderr)
            elif used:
                applied[sym] = used
                print(f"  {sym}: split confirmado {used}")
    if len(held) > splits.limit(n):
        print(f"  ! {len(held)} símbolos con un salto sin explicación (máx. {splits.limit(n)}): no se retiene ninguno y el validador bloqueará", file=sys.stderr)
    else:
        for key, i, old in held.values():
            row = {k: v for k, v in old.items() if k not in ("intraday", "intraday_tz")}      # el intradía de otro día engañaría en el gráfico 1D
            row.update(stale=True, stale_since=str(old.get("stale_since") or old.get("as_of") or datetime.now(timezone.utc).date().isoformat())[:10])
            data[key][i] = row
    return {**({"held": sorted(held)} if held else {}), **({"splits": applied} if applied else {})}


def compute_health(data, today=None):
    """Resumen de fiabilidad del feed, para el log y para el dashboard (`health` en data.json): qué símbolos llevan precio
    antiguo (Yahoo falló hoy y se conserva la fila anterior, o su última barra es vieja), qué históricos se han reutilizado
    y cuántos perfiles de fundamentales están al día. Pura (no toca la red) y nunca lanza."""
    today = today or datetime.now(timezone.utc).date()
    data = data if isinstance(data, dict) else {}
    stale, hist_reused = [], []
    try:
        for key in ("indices", "stocks", "funds", "commodities", "forex", "heatmap", "sector_heatmap"):
            for r in (data.get(key) or []):
                if not isinstance(r, dict):
                    continue
                if r.get("stale"):
                    stale.append(str(r.get("symbol")))
                if r.get("history_stale"):
                    hist_reused.append(str(r.get("symbol")))
    except Exception:
        pass
    ages = []
    with_profile = 0
    stocks = [r for r in (data.get("stocks") if isinstance(data.get("stocks"), list) else []) if isinstance(r, dict)]
    for r in stocks:
        if "market_cap" in r or "pe_forward" in r:
            with_profile += 1
        try:
            ages.append((today - datetime.strptime(str(r.get("profile_as_of"))[:10], "%Y-%m-%d").date()).days)
        except ValueError:
            pass
    return {
        "stale_symbols": sorted(set(stale))[:40],
        "history_reused": sorted(set(hist_reused))[:40],
        # fresh/reused (D-03): el sanity-check compara la tabla con los perfiles FRESCOS (los reutilizados no la piden).
        "profiles": {"stocks": len(stocks), "with_data": with_profile,
                     "fresh": int(_LAST_VALUATION.get("fresh", 0)), "reused": int(_LAST_VALUATION.get("reused", 0)),
                     "valuation_table": int(_LAST_VALUATION.get("table", 0)),
                     # D-01c: de esas, cuántas sin capitalización en la tabla (cifras de la tabla + capitalización de info)
                     "valuation_table_nocap": int(_LAST_VALUATION.get("table_nocap", 0)),
                     # FIXES_VALORACION_DESDE_INFO: perfiles frescos con la valoración de info (incluye los de divisa desconocida), ADR con
                     # monedas distintas (solo cap + razones EV de la tabla) y, de los de info, los que no traían alguna de las dos divisas
                     "valuation_from_info": int(_LAST_VALUATION.get("from_info", 0)),
                     "valuation_currency_mismatch": int(_LAST_VALUATION.get("mismatch", 0)),
                     "valuation_currency_unknown": int(_LAST_VALUATION.get("unknown_currency", 0)),
                     "oldest_days": max(ages) if ages else None,
                     "older_than_7d": sum(1 for a in ages if a > 7)},
    }


def main():
    # FIXES_FETCH_FASE1 (AX-06/AX-10): caché de zona horaria persistente (si el workflow la da) y recuento de peticiones HTTP reales a Yahoo.
    # Ninguna de las dos cambia lo publicado: la primera ahorra peticiones, la segunda solo escribe una línea en el log.
    cache_dir = configure_yf_cache()
    tz0 = tz_cache_size(cache_dir)
    if cache_dir:
        print(f"Caché de zona horaria de yfinance: {tz0 if tz0 is not None else 0} símbolos al empezar")
    with YahooHttpCount() as yhttp:
        _main()
    tz1 = tz_cache_size(cache_dir) if cache_dir else None
    print(f"Yahoo HTTP: {yhttp.total} peticiones reales ({yhttp.summary()}); {_YF_REQS} llamadas con ritmo"
          + (f"; caché de zona horaria: {tz0 or 0} -> {tz1 if tz1 is not None else '?'} símbolos" if cache_dir else "; sin caché de zona horaria persistente"))


def _main():
    prev = _load_prev_feed()
    print("Fetching indices...")
    indices = build_list(INDICES, prev.get("indices"))
    print("Fetching full ('max') + intraday history for each index...")
    indices = attach_histories(indices, prev.get("indices"))
    print("Fetching stocks...")
    stocks = build_list(STOCKS, prev.get("stocks"))
    print("Fetching full ('max') + intraday history for each stock (for the detail chart)...")
    stocks = attach_histories(stocks, prev.get("stocks"))
    print("Fetching company profile + market cap / EV for each stock...")
    stocks = attach_profiles(stocks, prev)
    print("Fetching FX rates to USD (for comparing market caps / free cash flow across currencies)...")
    stocks, fx_usd, fx_stale = attach_usd(stocks, prev)
    print("Fetching funds...")
    funds = build_list(FUNDS, prev.get("funds"))
    print("Fetching full ('max') + intraday history for each fund (Explore detail chart)...")
    funds = attach_histories(funds, prev.get("funds"))
    print("Fetching key facts + returns/volatility for the Explore funds...")
    funds = attach_fund_extras(funds, prev.get("funds"))
    print("Fetching commodities...")
    commodities = build_list(COMMODITIES, prev.get("commodities"))
    print("Fetching full ('max') + intraday history for each commodity...")
    commodities = attach_histories(commodities, prev.get("commodities"))
    print("Fetching forex...")
    forex = build_list(FOREX, prev.get("forex"))
    print("Fetching full ('max') + intraday history for each forex pair...")
    forex = attach_histories(forex, prev.get("forex"))
    print("Fetching country heatmap...")
    heatmap = build_list(COUNTRY_HEATMAP, prev.get("heatmap"))
    print("Fetching sector heatmap...")
    sector_heatmap = build_list(SECTOR_HEATMAP, prev.get("sector_heatmap"))
    print("Fetching FRED rates...")
    rates = build_rates()
    print("Fetching Spain CPI (inflation) history...")
    cpi, cpi_meta = fetch_cpi_history()
    if FRED_API_KEY:
        rates, cpi, cpi_meta = reuse_previous_fred(rates, cpi, cpi_meta, prev)
    global _NEWS_DEADLINE
    _NEWS_DEADLINE = min(_DEADLINE, time.monotonic() + NEWS_BUDGET_SECONDS)
    print("Fetching general news...")
    general_news = build_general_news()
    print("Fetching benchmark history...")
    benchmarks = build_benchmarks()
    print("Fetching market mood (VIX, Fear & Greed)...")
    market_mood = build_market_mood()
    print("Fetching staking rates (Lido)...")
    staking = build_staking(prev)

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "indices": indices,
        "stocks": stocks,
        "funds": funds,
        "commodities": commodities,
        "forex": forex,
        "rates": rates,
        "cpi": cpi,
        "cpi_meta": cpi_meta,
        "heatmap": heatmap,
        "sector_heatmap": sector_heatmap,
        "news": {
            "general": general_news,
            "positions": [],        # vacío a propósito (cierre del corte): antes llevaba titulares de la cartera del dueño
        },
        "benchmarks": benchmarks,
        "market_mood": market_mood,
        "staking": staking,
        "fx_usd": fx_usd,
    }
    jumps = hold_jumps(data, prev, os.environ.get("SANITY_ALLOW_REGRESSION", "").lower() in ("1", "true", "yes", "on"))
    data["health"] = compute_health(data)
    data["health"].update(jumps)
    data["health"]["fx_stale"] = fx_stale
    data["health"]["budget_exhausted"] = bool(_BUDGET_HIT)     # alguna fase se saltó trabajo por falta de tiempo (BE-12)
    h = data["health"]
    print(f"HEALTH: {len(h['stale_symbols'])} símbolos con precio antiguo {h['stale_symbols'] or ''}; "
          f"{len(h['history_reused'])} con histórico reutilizado {h['history_reused'] or ''}; "
          f"perfiles: {h['profiles']['with_data']}/{h['profiles']['stocks']} con datos, el más antiguo de {h['profiles']['oldest_days']} días, "
          f"{h['profiles']['older_than_7d']} con más de 7 días; "
          f"tabla de valoración de Yahoo: {h['profiles']['valuation_table']}/{h['profiles']['with_data']} "
          f"(sin cap en la tabla: {h['profiles']['valuation_table_nocap']}); valoración desde info: "
          f"{h['profiles']['valuation_from_info']} (sin divisa: {h['profiles']['valuation_currency_unknown']}), ADR con monedas distintas: "
          f"{h['profiles']['valuation_currency_mismatch']}")
    data = sanitize_for_json(data)

    with open("data.json", "w") as f:
        # Minified (no indent): with "max"-period history for ~40 symbols this is the
        # difference between a file jsDelivr will serve and one it silently rejects for
        # being over its 20MB cap. Paste into any JSON formatter if you need to read it
        # by eye -- see downsample_history()'s docstring for the other half of the fix.
        json.dump(data, f, separators=(",", ":"), allow_nan=False)

    # Tiny sidecar the dashboard polls every few minutes instead of re-downloading the
    # whole (~10MB, ~2MB gzipped) data.json: it only fetches the big file when
    # `generated_at` here differs from the one it already has. Written AFTER data.json
    # so a crash halfway can never advertise a data.json that doesn't exist yet.
    data_bytes = os.path.getsize("data.json")
    with open("meta.json", "w") as f:
        json.dump({"generated_at": data["generated_at"], "data_bytes": data_bytes, "schema": 1}, f, separators=(",", ":"))

    print(
        f"Wrote data.json: {len(indices)} indices, {len(stocks)} stocks, {len(funds)} funds, "
        f"{len(commodities)} commodities, {len(forex)} forex, {len(rates)} rates, {len(cpi)} CPI points, "
        f"{len(heatmap)} heatmap entries, {len(general_news)} general news, "
        f"{len(benchmarks.get('sp500',[]))} sp500 / {len(benchmarks.get('msci_world',[]))} msci_world benchmark points."
    )


if __name__ == "__main__":
    main()
