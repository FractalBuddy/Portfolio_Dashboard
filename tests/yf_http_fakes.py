"""Yahoo falso a nivel HTTP para FIXES_FETCH_FASE1: sustituye `yfinance.data.YfData.get` (lo que hace la petición real) por respuestas
sintéticas deterministas y cuenta cada petición por clase (`fetch_market_data.yahoo_http_kind`). Así se ejercita el código REAL de yfinance
1.8.0 (zona horaria, caché, parseo) sin red. Datos inventados: no son precios de nadie.

Uso en proceso (tests) o como script en un proceso NUEVO (simula un runner nuevo: caché lru y caché de zona horaria de yfinance vacías):

    python tests/yf_http_fakes.py --symbols AAA,BBB.L [--calls 8d,max,2d]   -> JSON {"http": {...}, "frames": {...}} por stdout

El directorio de la caché lo decide YF_CACHE_DIR (o, sin ella, XDG_CACHE_HOME), como en producción.
"""
import argparse
import collections
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

DAY = 86400
T0 = 1_765_000_000 - (1_765_000_000 % DAY) + 14 * 3600     # un día a las 14:00 UTC, fijo (datos deterministas)


def tz_of(symbol):
    if symbol.endswith(".L"):
        return "Europe/London"
    if symbol.endswith("=X"):
        return "Europe/London"
    if symbol.endswith(".T"):
        return "Asia/Tokyo"
    return "America/New_York"


def _price(symbol, i):
    base = 50 + int(hashlib.sha256(symbol.encode()).hexdigest()[:4], 16) % 400
    return round(base * (1 + 0.001 * ((i * 7919) % 23 - 11)), 4)


class Resp:
    def __init__(self, obj, status=200, url="https://query2.finance.yahoo.com/fake"):
        self.text = json.dumps(obj)
        self.status_code = status
        self.url = url

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %d" % self.status_code)


def chart(symbol, n, interval="1d"):
    if symbol.startswith("DEAD"):
        return {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data found, symbol may be delisted"}}}
    step = 300 if interval == "5m" else DAY
    ts = [T0 - step * (n - 1 - i) for i in range(n)]
    closes = [_price(symbol, i) for i in range(n)]
    q = {"open": closes, "high": [c * 1.01 for c in closes], "low": [c * 0.99 for c in closes], "close": closes,
         "volume": [1000 + 10 * i for i in range(n)]}
    meta = {"currency": "GBp" if symbol.endswith(".L") else "USD", "symbol": symbol, "exchangeTimezoneName": tz_of(symbol),
            "timezone": "EST", "gmtoffset": -18000, "instrumentType": "EQUITY", "regularMarketPrice": closes[-1], "priceHint": 2,
            "dataGranularity": interval, "range": "", "validRanges": ["1d", "5d", "1mo", "max"]}
    return {"chart": {"result": [{"meta": meta, "timestamp": ts, "indicators": {"quote": [q], "adjclose": [{"adjclose": closes}]}}],
                      "error": None}}


def install(counter=None):
    """Sustituye YfData.get/post y devuelve el Counter que cuenta las peticiones (por clase). Vacía la caché lru de yfinance."""
    import fetch_market_data as fm
    from yfinance.data import YfData
    counter = collections.Counter() if counter is None else counter

    def fake_get(self, url, params=None, timeout=30):
        counter[fm.yahoo_http_kind(url, params)] += 1
        u = str(url)
        sym = u.rstrip("/").split("/")[-1].split("?")[0]
        if "/v8/finance/chart/" in u:
            p = params or {}
            n = 1 if p.get("range") == "1d" else (60 if p.get("interval") == "5m" else 300)
            return Resp(chart(sym, n, p.get("interval", "1d")))
        if "quoteSummary" in u:
            return Resp({"quoteSummary": {"result": None, "error": {"code": "Not Found"}}}, 404)
        if "/v7/finance/quote" in u:
            return Resp({"quoteResponse": {"result": [], "error": None}})
        return Resp({"timeseries": {"result": [], "error": None}})

    def fake_post(self, url, body=None, params=None, timeout=30, data=None, headers=None):      # `headers`: nuevo en 1.8.0
        counter[fm.yahoo_http_kind(url, params)] += 1
        return Resp({})

    YfData.get = fake_get
    YfData.post = fake_post
    YfData.cache_get.cache_clear()
    return counter


def frame_digest(df):
    """Contenido de un DataFrame de history() reducido a algo comparable: fechas con zona, cierres y divisa."""
    return {"index": [str(i) for i in df.index], "close": [float(x) for x in df["Close"].tolist()], "currency": df.attrs.get("currency")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", required=True)
    ap.add_argument("--calls", default="1y")
    a = ap.parse_args(argv)
    import fetch_market_data as fm
    fm.YF_REQ_GAP = (0.0, 0.0)
    fm.YF_BURST_PAUSE = 0.0
    cache_dir = fm.configure_yf_cache()
    counter = install()
    frames = {}
    for sym in a.symbols.split(","):
        for period in a.calls.split(","):
            kw = {"period": period, "interval": "5m", "prepost": True} if period == "2d" else {"period": period, "interval": "1d"}
            try:
                frames["%s|%s" % (sym, period)] = frame_digest(fm.yf_history(sym, tries=1, **kw))
            except Exception as e:  # noqa: BLE001
                frames["%s|%s" % (sym, period)] = "error:%s" % type(e).__name__
    print(json.dumps({"http": dict(counter), "frames": frames, "cache_dir": bool(cache_dir), "tz_cached": fm.tz_cache_size(cache_dir)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
