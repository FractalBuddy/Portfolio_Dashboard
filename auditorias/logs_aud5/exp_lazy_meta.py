# Uso: python exp_lazy_meta.py <ruta a scripts/> (yfinance 1.7.0). Sin red: YfData.get falso.
"""Experimento offline: cuántas peticiones HTTP hace yfinance 1.7.0 por llamada (sin red; respuestas falsas)."""
import json, sys, os, tempfile, collections
sys.path.insert(0, sys.argv[1])
import yfinance as yf
from yfinance.data import YfData
yf.set_tz_cache_location(tempfile.mkdtemp())          # caché de zona horaria vacía, como en un runner nuevo
calls = collections.Counter()

class R:
    def __init__(self, obj, status=200): self.text = json.dumps(obj); self.status_code = status; self.url = "x"
    def json(self): return json.loads(self.text)
    def raise_for_status(self): pass

def chart(sym, n):
    ts = [1765000000 + 86400 * i for i in range(n)]
    q = {"open": [10.0]*n, "high": [11.0]*n, "low": [9.0]*n, "close": [10.5]*n, "volume": [100]*n}
    return {"chart": {"result": [{"meta": {"currency": "USD", "symbol": sym, "exchangeTimezoneName": "America/New_York",
            "timezone": "EST", "gmtoffset": -18000, "instrumentType": "EQUITY", "regularMarketPrice": 10.5, "priceHint": 2,
            "dataGranularity": "1d", "range": "1mo", "validRanges": ["1d","1mo","max"]},
            "timestamp": ts, "indicators": {"quote": [q], "adjclose": [{"adjclose": [10.4]*n}]}}], "error": None}}

def fake_get(self, url, params=None, timeout=30):
    kind = url.split("/finance/")[-1].split("/")[0] if "/finance/" in url else url
    rng = (params or {}).get("range")
    calls[f"{kind} range={rng}" if kind == "chart" else kind] += 1
    sym = url.rstrip("/").split("/")[-1].split("?")[0]
    if "chart" in url:
        return R(chart(sym, 1 if rng == "1d" else 20))
    if "quoteSummary" in url:
        return R({"quoteSummary": {"result": [{"price": {"currency": "USD"}}], "error": None}})
    if "/v7/finance/quote" in url:
        return R({"quoteResponse": {"result": [{"symbol": sym, "trailingPE": 30.0}], "error": None}})
    if "timeseries" in url:
        return R({"timeseries": {"result": [], "error": None}})
    return R({})
YfData.get = fake_get
YfData.cache_get.cache_clear()

import fetch_market_data as fm
t = yf.Ticker("EEE"); t.history(period="1mo", interval="1d", auto_adjust=False); calls.clear()
_ = t.history_metadata.get("currency")
print("tras history(), history_metadata.get('currency'):", dict(calls) or "0 peticiones"); calls.clear()
_ = list(t.history_metadata.keys())
print("tras history(), list(history_metadata.keys()):", dict(calls) or "0 peticiones"); calls.clear()
try:
    _ = dict(t.history_metadata)
except KeyError as e:
    print("  (la respuesta falsa no trae tradingPeriods: KeyError", e, ")")
print("tras history(), dict(history_metadata):", dict(calls) or "0 peticiones"); calls.clear()
u = yf.Ticker("FFF"); _ = u.history_metadata.get("currency")
print("Ticker nuevo SIN history(), history_metadata.get('currency'):", dict(calls)); calls.clear()
