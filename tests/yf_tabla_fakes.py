"""Mundo falso para la tabla de valoración (D-01/D-01b) con el código REAL de yfinance 1.8.0.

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


def _cuerpo(series, sin_puntos=()):
    """`series`: tipo -> valor (un punto). `sin_puntos`: tipos que vienen como elemento de `result` SIN puntos (solo `meta`), que es
    como Yahoo devuelve una serie pedida que no tiene datos (el log real de AAPL: 9 elementos en `result` y Market Cap sin valor)."""
    result = []
    for k, v in series.items():
        result.append({"meta": {"symbol": ["SYN"], "type": ["trailing" + k]}, "timestamp": [1764892800],
                       "trailing" + k: [{"asOfDate": "2026-12-05", "reportedValue": {"raw": v, "fmt": "x"}}]})
    for k in sin_puntos:
        result.append({"meta": {"symbol": ["SYN"], "type": ["trailing" + k]}})
    return json.dumps({"timeseries": {"result": result, "error": None}})


_SIN_CAP = {k: v for k, v in _SERIES_OK.items() if k != "MarketCap"}


# `info` de la sonda real del 12-12-2026 (valores EXACTOS donde la sonda los dio; lo demás, omitido o marcado como sintético).
INFO_AAPL = {"currency": "USD", "financialCurrency": "USD", "currentPrice": 338.65, "trailingEps": 8.98, "trailingPE": 37.71,
             "forwardPE": 32.03, "enterpriseValue": 5.00e12, "enterpriseToEbitda": 29.15, "marketCap": 4.92e12,
             "sector": "Technology"}
INFO_ASML = {"currency": "USD", "financialCurrency": "EUR", "currentPrice": 1313.11, "trailingEps": 40.52, "ebitda": 16.18e9,
             "enterpriseValue": 26.53e12, "priceToBook": 1127.50, "enterpriseToEbitda": 1639.56, "enterpriseToRevenue": 672.09,
             "trailingPE": 32.41, "marketCap": 506.10e9, "sector": "Technology"}
# Banco: EUR/EUR, sin `enterpriseToEbitda` ni `ebitda` (sonda). Cifras SINTÉTICAS (la sonda solo dijo «coherente»).
INFO_BANCO = {"currency": "EUR", "financialCurrency": "EUR", "currentPrice": 8.10, "trailingEps": 0.85, "trailingPE": 9.53,
              "forwardPE": 8.70, "priceToBook": 1.21, "priceToSalesTrailing12Months": 2.05, "marketCap": 1.21e11,
              "sector": "Financial Services"}
# Empresa con pérdidas (SINTÉTICA): BPA negativo, sin trailingPE ni forwardPE ni enterpriseToEbitda (Yahoo no los da).
INFO_PERDIDAS = {"currency": "USD", "financialCurrency": "USD", "currentPrice": 30.0, "trailingEps": -1.25, "ebitda": -5.0e8,
                 "marketCap": 2.0e10, "enterpriseValue": 2.2e10, "priceToSalesTrailing12Months": 3.10, "sector": "Healthcare"}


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
    # --- sin Market Cap (D-01c). INFO de los tests: marketCap 2.318e12.
    # Hipótesis del log del 2026-12-07: 9 series en `result`, Market Cap sin puntos, el resto con valor.
    "sin_cap_9_series_200": ("resp", 200, _cuerpo(_SIN_CAP, sin_puntos=("MarketCap",))),
    "sin_cap_ev_pe_200": ("resp", 200, _cuerpo({"EnterpriseValue": 1.93e12, "PeRatio": 33.67}, sin_puntos=("MarketCap",))),
    "sin_cap_ps_pb_200": ("resp", 200, _cuerpo({"PsRatio": 16.81, "PbRatio": 11.6}, sin_puntos=("MarketCap",))),
    # EV 54.8x la capitalización de info (el caso ASML del log), con P/E y EV/EBITDA/EV/Revenue de la tabla calculados con ese EV.
    "sin_cap_ev_absurdo_200": ("resp", 200, _cuerpo({"EnterpriseValue": 54.8 * 2.318e12, "PeRatio": 33.67,
                                                      "EnterprisesValueEBITDARatio": 900.0, "EnterprisesValueRevenueRatio": 700.0},
                                                     sin_puntos=("MarketCap",))),
    # Fuera de rango: P/E negativo, Forward P/E 0 y EV/EBITDA >= 10000 se descartan; EV sano y PEG se quedan.
    "sin_cap_fuera_rango_200": ("resp", 200, _cuerpo({"EnterpriseValue": 1.93e12, "PeRatio": -12.0, "ForwardPeRatio": 0.0,
                                                       "EnterprisesValueEBITDARatio": 25000.0, "PegRatio": 0.86},
                                                      sin_puntos=("MarketCap",))),
    # --- Valoración desde info (FIXES_VALORACION_DESDE_INFO). Sonda real del 12-12-2026: la tabla `trailing` solo trae EV/Revenue y
    # EV/EBITDA; Market Cap, EV, P/E, Forward P/E, PEG, P/S y P/B sin puntos.
    # ASML: valores EXACTOS de la sonda (EV/Revenue 12,15; EV/EBITDA 29,13).
    "asml_tabla_200": ("resp", 200, _cuerpo({"EnterprisesValueRevenueRatio": 12.15, "EnterprisesValueEBITDARatio": 29.13},
                                            sin_puntos=("MarketCap", "EnterpriseValue", "PeRatio", "ForwardPeRatio", "PegRatio",
                                                        "PsRatio", "PbRatio"))),
    # AAPL: la sonda NO dio las cifras de la tabla de AAPL. Valores SINTÉTICOS, distintos de los de info a propósito (EV/EBITDA 28,70 frente
    # al 29,15 de info), para ver de dónde sale cada medida publicada.
    "aapl_tabla_200": ("resp", 200, _cuerpo({"EnterprisesValueRevenueRatio": 13.30, "EnterprisesValueEBITDARatio": 28.70},
                                            sin_puntos=("MarketCap", "EnterpriseValue", "PeRatio", "ForwardPeRatio", "PegRatio",
                                                        "PsRatio", "PbRatio"))),
    # Banco (SAN.MC): la sonda midió EV/EBITDA vacío en la tabla; del resto no dio cifras. Sintético: solo P/B en la tabla.
    "banco_tabla_200": ("resp", 200, _cuerpo({"PbRatio": 1.15},
                                             sin_puntos=("MarketCap", "EnterpriseValue", "PeRatio", "ForwardPeRatio", "PegRatio",
                                                         "PsRatio", "EnterprisesValueRevenueRatio",
                                                         "EnterprisesValueEBITDARatio"))),
    # Empresa con pérdidas (sintética): ni P/E ni EV/EBITDA en la tabla; EV/Revenue sí.
    "perdidas_tabla_200": ("resp", 200, _cuerpo({"EnterprisesValueRevenueRatio": 3.40},
                                                sin_puntos=("MarketCap", "EnterpriseValue", "PeRatio", "ForwardPeRatio",
                                                            "EnterprisesValueEBITDARatio"))),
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
