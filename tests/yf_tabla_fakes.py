"""Mundo falso para la tabla de valoración (D-01/D-01b) con el código REAL de yfinance 1.7.0.

A diferencia del `_FakeTicker` de test_fetch_market_data.py (que lanza excepciones que yfinance nunca deja salir), aquí se usan el
`Ticker`, el `Quote` y la caché `lru_cache` de `YfData.cache_get` de verdad; solo se sustituye `YfData.get` (la petición HTTP) por un
enrutador que cuenta peticiones y devuelve, para el endpoint de la tabla (`query2 …/fundamentals-timeseries/…`), la respuesta del
escenario que toque. `info` se sirve desde un diccionario (no es lo que se prueba). Sin red: todo es local.
"""
import json

import yfinance as yf
from yfinance import exceptions as yf_exceptions
from yfinance.data import YfData

TABLA_URL = "query2.finance.yahoo.com/ws/fundamentals-timeseries/"

# Valores sintéticos (forma de Yahoo: `trailing<Tipo>` con puntos {asOfDate, reportedValue.raw}).
_SERIES_OK = {"MarketCap": 2.01e12, "EnterpriseValue": 1.93e12, "PeRatio": 33.67, "ForwardPeRatio": 21.41, "PegRatio": 0.86,
              "PsRatio": 16.81, "PbRatio": 11.6, "EnterprisesValueRevenueRatio": 13.8, "EnterprisesValueEBITDARatio": 18.19}


def _cuerpo(series):
    result = []
    for k, v in series.items():
        result.append({"meta": {"symbol": ["SYN"], "type": ["trailing" + k]}, "timestamp": [1764892800],
                       "trailing" + k: [{"asOfDate": "2026-12-05", "reportedValue": {"raw": v, "fmt": "x"}}]})
    return json.dumps({"timeseries": {"result": result, "error": None}})


class Resp:
    """Lo mínimo que usan `_fetch_valuation_measures` y el diagnóstico: status_code, text, url."""

    def __init__(self, text, status=200):
        self.text, self.status_code, self.url = text, status, "https://query2.finance.yahoo.com/"


# Escenarios: ("resp", status, cuerpo) o ("raise", excepción).
ESCENARIOS = {
    "ok_200": ("resp", 200, _cuerpo(_SERIES_OK)),
    "vacio_200": ("resp", 200, json.dumps({"timeseries": {"result": [], "error": None}})),
    "sin_marketcap_200": ("resp", 200, _cuerpo({k: v for k, v in _SERIES_OK.items() if k != "MarketCap"})),
    "sin_nucleo_200": ("resp", 200, _cuerpo({"MarketCap": 2.01e12, "PsRatio": 16.81, "PbRatio": 11.6})),
    "crumb_401_json": ("resp", 401, json.dumps({"finance": {"result": None, "error": {"code": "Unauthorized", "description": "x"}}})),
    "html_200": ("resp", 200, "<html><body>consent</body></html>"),
    "429": ("raise", yf_exceptions.YFRateLimitError),
    "timeout": ("raise", TimeoutError),
}


class Mundo:
    """Enrutador de `YfData.get`. `tabla` = lista de escenarios, uno por petición REAL a la tabla (el último se repite)."""

    def __init__(self, tabla, info=None):
        self.tabla = list(tabla)
        self.info = info or {}
        self.peticiones_tabla = 0
        self.otras = 0

    def get(self, _yfdata, url, params=None, timeout=30):
        if TABLA_URL in url:
            esc = self.tabla[min(self.peticiones_tabla, len(self.tabla) - 1)]
            self.peticiones_tabla += 1
            kind, *rest = ESCENARIOS[esc]
            if kind == "raise":
                raise rest[0]()
            return Resp(rest[1], rest[0])
        self.otras += 1
        return Resp("{}", 404)


def instalar(monkeypatch, fm, tabla, info):
    """Parchea YfData.get (la petición) y `yf.Ticker` (solo para que `info` venga del diccionario). Vacía la caché lru antes."""
    mundo = Mundo(tabla, info)
    YfData.cache_get.cache_clear()
    monkeypatch.setattr(YfData, "get", lambda self, url, params=None, timeout=30: mundo.get(self, url, params, timeout))

    class TickerConInfo(yf.Ticker):
        @property
        def info(self):
            return dict(mundo.info)

    monkeypatch.setattr(fm.yf, "Ticker", TickerConInfo)
    return mundo
