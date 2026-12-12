#!/usr/bin/env python3
"""
Sonda de valoración (P/E, EV, capitalización): SOLO DIAGNÓSTICO Y SOLO LECTURA. No genera el feed, no escribe `data.json`, no usa secretos.
La lanza a mano el workflow `valuation-probe.yml` (se puede lanzar desde una rama sin fusionar); también se puede correr en local.

    python scripts/probe_valuation.py                          # AAPL, MSFT, NVDA, ASML y SAN.MC
    python scripts/probe_valuation.py --symbols AAPL           # solo esos

Contexto: el run real del feed ve con valor en la tabla de valoración (`fundamentals-timeseries`, tipos `trailing*`) solo EV/EBITDA y
EV/Revenue, mientras la web de Yahoo muestra las 9 medidas. Por cada símbolo imprime, compacto:

  1. la petición EXACTA de yfinance 1.7.0 para la tabla (`trailing*`, period1 = 31-12-2016): por cada tipo, nº de puntos, última fecha
     y último valor, o si Yahoo no devolvió el tipo / lo devolvió vacío;
  2. la misma petición con variantes (parámetros de la web, `period1` reciente, prefijos `quarterly`/`annual`, sin prefijo, un solo tipo);
  3. los campos de `Ticker.info` que importan (valor o «ausente») y, por separado, los módulos crudos de quoteSummary
     (`defaultKeyStatistics`, `summaryDetail`, `financialData`, `price`) y de `/v7/finance/quote`, para saber de dónde sale cada campo;
  4. `fast_info` (marketCap, shares, last_price);
  5. el DataFrame de `get_valuation_measures()` tal cual;
  6. derivados: P/E = precio / BPA diluido (`trailingEps`), P/E anticipado = precio / `forwardEps`, EV = (EV/EBITDA de la tabla) x EBITDA
     (solo si la divisa de cotización y la de los estados financieros coinciden), capitalización = precio x acciones;
  7. para AAPL, la comparación de cada fuente con los valores de la web (diferencia en %, tolerancia 3 %).

Ritmo: >= 1,5 s entre peticiones propias y pausa entre símbolos; ante un 429 se para limpio (sin reintentos). Nunca imprime la crumb,
cookies, cabeceras ni la URL con parámetros de sesión. Código de salida: 0 = se pudo preguntar a Yahoo (aunque falten datos); 1 = ninguna
respuesta útil o parada por 429; 2 = argumentos inválidos.
"""
import argparse
import json
import math
import re
import sys
import time
from datetime import datetime, timedelta, timezone

DEFAULT_SYMBOLS = ("AAPL", "MSFT", "NVDA", "ASML", "SAN.MC")
MAX_SYMBOLS = 10
GAP_SECONDS = 1.5          # entre peticiones propias de la sonda
SYMBOL_PAUSE = 4.0         # entre símbolos
TOLERANCE_PCT = 3.0
_SYMBOL_RE = re.compile(r"[A-Z0-9][A-Z0-9.\-^=]{0,14}")

# Claves de la API de series (mismas que yfinance 1.7.0, scrapers/quote.py `_VALUATION_MEASURE_LABELS`, en su orden) -> clave corta.
TS_KEYS = (("MarketCap", "market_cap"), ("EnterpriseValue", "enterprise_value"), ("PeRatio", "pe_trailing"),
           ("ForwardPeRatio", "pe_forward"), ("PegRatio", "peg"), ("PsRatio", "ps"), ("PbRatio", "pb"),
           ("EnterprisesValueRevenueRatio", "ev_revenue"), ("EnterprisesValueEBITDARatio", "ev_ebitda"))
# Etiquetas de la tabla de yfinance (filas del DataFrame) -> clave corta.
TABLE_LABELS = (("Market Cap", "market_cap"), ("Enterprise Value", "enterprise_value"), ("Trailing P/E", "pe_trailing"),
                ("Forward P/E", "pe_forward"), ("PEG Ratio (5yr expected)", "peg"), ("Price/Sales", "ps"), ("Price/Book", "pb"),
                ("Enterprise Value/Revenue", "ev_revenue"), ("Enterprise Value/EBITDA", "ev_ebitda"))

# Campos de Ticker.info que se miran (punto 3 del encargo), en este orden.
INFO_FIELDS = ("marketCap", "enterpriseValue", "trailingPE", "forwardPE", "trailingEps", "forwardEps", "epsTrailingTwelveMonths",
               "epsForward", "pegRatio", "trailingPegRatio", "priceToBook", "priceToSalesTrailing12Months", "enterpriseToEbitda",
               "enterpriseToRevenue", "ebitda", "sharesOutstanding", "currentPrice", "regularMarketPrice", "currency", "financialCurrency")
# Módulos crudos de quoteSummary y campos que interesan de cada uno.
QS_MODULES = {
    "defaultKeyStatistics": ("enterpriseValue", "forwardPE", "pegRatio", "trailingEps", "forwardEps", "priceToBook",
                             "enterpriseToEbitda", "enterpriseToRevenue", "sharesOutstanding"),
    "summaryDetail": ("marketCap", "trailingPE", "forwardPE", "priceToSalesTrailing12Months", "currency"),
    "financialData": ("currentPrice", "ebitda", "totalRevenue", "financialCurrency"),
    "price": ("marketCap", "regularMarketPrice", "currency"),
}
V7_FIELDS = ("marketCap", "trailingPE", "forwardPE", "epsTrailingTwelveMonths", "epsForward", "priceToBook", "sharesOutstanding",
             "regularMarketPrice", "currency", "financialCurrency")

# Valores de la web de Yahoo para AAPL (Estadísticas -> Medidas de valoración, columna «Actual»), cierre del 10-12-2026.
WEB_REF = {
    "AAPL": {
        "date": "2026-12-10", "price": 341.43,
        "values": {"market_cap": 5.15e12, "enterprise_value": 5.17e12, "pe_trailing": 38.92, "pe_forward": 37.27, "peg": 3.94,
                   "ps": 10.74, "pb": 45.31, "ev_revenue": 10.65, "ev_ebitda": 29.55},
    },
}
REF_ORDER = tuple(k for _, k in TABLE_LABELS)
# De qué campo de `info` sale cada medida de la comparación.
INFO_FOR = {"market_cap": "marketCap", "enterprise_value": "enterpriseValue", "pe_trailing": "trailingPE", "pe_forward": "forwardPE",
            "peg": "pegRatio", "ps": "priceToSalesTrailing12Months", "pb": "priceToBook", "ev_revenue": "enterpriseToRevenue",
            "ev_ebitda": "enterpriseToEbitda"}

TS_URL = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}"
QS_URL = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}"
V7_URL = "https://query1.finance.yahoo.com/v7/finance/quote"


class RateLimited(Exception):
    """Yahoo respondió 429: la sonda para limpia."""


# ------------------------------------------------------------------------------------------------------------------------------------
# Partes puras (probadas con pytest)
# ------------------------------------------------------------------------------------------------------------------------------------
def num(v):
    """Número finito de un valor de Yahoo (número suelto o {"raw": ...}); None si no lo es. Los booleanos no son números."""
    if isinstance(v, dict):
        v = v.get("raw")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def fmt(v):
    """Valor compacto: «ausente» si falta; texto tal cual (recortado); importes grandes como Yahoo (5.15T, 171.49B, 14.53B, 1.20M);
    el resto con 4 cifras significativas como mínimo y 2 decimales."""
    if v is None:
        return "ausente"
    if isinstance(v, str):
        s = re.sub(r"[^A-Za-z0-9 .,:/+\-]", "", v).strip()[:30]
        return s or "ausente"
    x = num(v)
    if x is None:
        return "ausente"
    a = abs(x)
    for lim, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if a >= lim:
            return f"{x / lim:.2f}{suf}"
    return f"{x:.2f}" if a >= 1 else f"{x:.4g}"


def pct_diff(got, ref):
    """Diferencia porcentual de `got` respecto a `ref` (100 * (got - ref) / |ref|); None si alguno falta o `ref` es 0."""
    g, r = num(got), num(ref)
    if g is None or r is None or r == 0:
        return None
    return 100.0 * (g - r) / abs(r)


def verdict(got, ref, tol=TOLERANCE_PCT):
    """«ok» si |diferencia| <= tol %, «fuera» si no, «sin dato» si no se puede comparar."""
    d = pct_diff(got, ref)
    if d is None:
        return "sin dato"
    return "ok" if abs(d) <= tol else "fuera"


def compare_line(key, got, ref, tol=TOLERANCE_PCT):
    """Una celda de la comparación: «38.20 (-1.85 %, ok)» o «ausente (sin dato)»."""
    d = pct_diff(got, ref)
    if d is None:
        return f"{fmt(got)} (sin dato)"
    return f"{fmt(got)} ({d:+.2f} %, {verdict(got, ref, tol)})"


def ts_variants(symbol, now):
    """Peticiones a la API de series: [(nombre, tipos pedidos, params)]. La primera es la EXACTA de yfinance 1.7.0 (`freq="trailing"`):
    period1 = 31-12-2016 a medianoche LOCAL (yfinance usa datetime(2016, 12, 31).timestamp()), period2 = hoy UTC redondeado arriba."""
    p1_yf = int(time.mktime((2016, 12, 31, 0, 0, 0, 0, 0, -1)))   # == int(datetime(2016, 12, 31).timestamp()), hora local
    day = now.astimezone(timezone.utc)
    ceil = day.replace(hour=0, minute=0, second=0, microsecond=0)
    if ceil != day:
        ceil += timedelta(days=1)
    p2_yf = int(ceil.timestamp())
    keys = [k for k, _ in TS_KEYS]

    def types(prefix):
        return [f"{prefix}{k}" for k in keys]

    out = []

    def add(name, tlist, extra=None, p1=p1_yf, p2=p2_yf):
        params = {"symbol": symbol, "type": ",".join(tlist), "period1": p1, "period2": p2}
        params.update(extra or {})
        out.append((name, tlist, params))

    add("yf_exacta", types("trailing"))
    add("web", types("trailing"), {"merge": "false", "padTimeSeries": "true", "lang": "en-US", "region": "US"})
    add("p1_reciente", types("trailing"), p1=int((day - timedelta(days=60)).timestamp()), p2=int((day + timedelta(days=2)).timestamp()))
    add("quarterly", types("quarterly"))
    add("annual", types("annual"))
    add("sin_prefijo", types(""))
    add("solo_cap", ["trailingMarketCap"])
    return out


def series_summary(body, requested):
    """Resumen de una respuesta de la API de series para los tipos pedidos -> {tipo: estado}, con estado:
    («no devuelto»,) si ningún elemento de `result` lo nombra; («vacío», n_brutos) si lo nombra pero sin puntos con valor;
    («ok», n, última fecha, último valor) con el punto de `asOfDate` más reciente. Más la clave especial "_error" si Yahoo trae error."""
    out = {t: ("no devuelto",) for t in requested}
    if not isinstance(body, dict):
        out["_error"] = "cuerpo no JSON"
        return out
    ts = body.get("timeseries") if isinstance(body.get("timeseries"), dict) else {}
    err = ts.get("error")
    if not err and isinstance(body.get("finance"), dict):
        err = body["finance"].get("error")
    if err:
        out["_error"] = fmt(json.dumps(err)[:60]) if not isinstance(err, str) else fmt(err)
    for item in ts.get("result") or []:
        if not isinstance(item, dict):
            continue
        meta_types = (item.get("meta") or {}).get("type") or []
        names = set(meta_types) | {k for k in item if k not in ("meta", "timestamp")}
        for t in names:
            if t not in out:
                continue
            pts = item.get(t)
            good = []
            for p in pts if isinstance(pts, list) else ():
                if isinstance(p, dict) and p.get("asOfDate") and num((p.get("reportedValue") or {}).get("raw")) is not None:
                    good.append((str(p["asOfDate"])[:10], num(p["reportedValue"]["raw"])))
            if good:
                good.sort()
                out[t] = ("ok", len(good), good[-1][0], good[-1][1])
            else:
                prev = out[t]
                n_raw = len(pts) if isinstance(pts, list) else 0
                if prev[0] != "ok":
                    out[t] = ("vacío", max(n_raw, prev[1] if prev[0] == "vacío" else 0))
    return out


def state_text(st):
    if st[0] == "ok":
        return f"{st[1]} pts, última {st[2]}, {fmt(st[3])}"
    if st[0] == "vacío":
        return f"vacío ({st[1]} puntos sin valor)" if st[1] else "vacío"
    return "no devuelto"


def short_type(t):
    for prefix in ("trailing", "quarterly", "annual"):
        if t.startswith(prefix):
            return t[len(prefix):]
    return t


def variant_line(name, status, summ, requested):
    """Una línea por variante: HTTP y, por tipo, nº de puntos y último valor (o «-» si no hay)."""
    cells = []
    for t in requested:
        st = summ.get(t, ("no devuelto",))
        cells.append(f"{short_type(t)}=" + (f"{st[1]}@{st[2]}:{fmt(st[3])}" if st[0] == "ok" else ("vacío" if st[0] == "vacío" else "-")))
    extra = f" error={summ['_error']}" if summ.get("_error") else ""
    n_ok = sum(1 for t in requested if summ.get(t, ("",))[0] == "ok")
    return f"  [{name}] HTTP {status}, con valor {n_ok}/{len(requested)}{extra}: " + " ".join(cells)


def pick_fields(d, fields):
    """[(campo, valor o None)] de un dict (info, módulo de quoteSummary o cita v7). Admite {"raw": ...}."""
    d = d if isinstance(d, dict) else {}
    out = []
    for f in fields:
        v = d.get(f)
        if isinstance(v, dict):
            v = v.get("raw")
        if isinstance(v, str):
            out.append((f, v))
        else:
            out.append((f, num(v)))
    return out


def fields_line(prefix, pairs):
    return f"  {prefix}: " + ", ".join(f"{k}={fmt(v)}" for k, v in pairs)


def table_current(df):
    """Columna «Current» del DataFrame de get_valuation_measures() -> {clave corta: valor o None}. Tolera None, vacío o sin columna."""
    out = {k: None for _, k in TABLE_LABELS}
    try:
        if df is None or getattr(df, "empty", True) or "Current" not in df.columns:
            return out
        for label, key in TABLE_LABELS:
            if label in df.index:
                out[key] = num(df["Current"][label])
    except Exception as e:  # noqa: BLE001 - diagnóstico: nunca rompe
        out["_error"] = type(e).__name__
    return out


def derive(price, trailing_eps, forward_eps, ev_ebitda, ebitda, shares, currency, financial_currency):
    """Derivados con datos que sí llegan -> ({clave: valor o None}, [notas]).
    P/E = precio / BPA diluido ttm (`trailingEps`), P/E anticipado = precio / `forwardEps` (solo BPA > 0);
    EV = (EV/EBITDA) x EBITDA, SOLO si la divisa de cotización y la de los estados coinciden (si no, mezclaría divisas);
    capitalización = precio x acciones en circulación."""
    p, te, fe, r, e, sh = map(num, (price, trailing_eps, forward_eps, ev_ebitda, ebitda, shares))
    out = {"pe_trailing": None, "pe_forward": None, "enterprise_value": None, "market_cap": None}
    notes = []
    if p is not None and te is not None and te > 0:
        out["pe_trailing"] = p / te
    elif p is not None and te is not None:
        notes.append("BPA ttm <= 0: sin P/E (como Yahoo)")
    if p is not None and fe is not None and fe > 0:
        out["pe_forward"] = p / fe
    if r is not None and e is not None:
        cur = (currency or "").upper() if isinstance(currency, str) else None
        fcur = (financial_currency or "").upper() if isinstance(financial_currency, str) else None
        if cur and fcur and cur != fcur:
            notes.append(f"EV no derivado: cotiza en {cur} y los estados están en {fcur}")
        elif not cur or not fcur:
            notes.append("EV no derivado: falta la divisa de cotización o la de los estados")
        else:
            out["enterprise_value"] = r * e
    if p is not None and sh is not None and sh > 0:
        out["market_cap"] = p * sh
    return out, notes


def reference_block(symbol, sources, price):
    """Líneas de la comparación con la web (solo símbolos con referencia). `sources` = {fuente: {clave: valor}}."""
    ref = WEB_REF.get(symbol)
    if not ref:
        return []
    lines = [f"  comparación con la web de Yahoo ({ref['date']}, precio de referencia {ref['price']}; tolerancia {TOLERANCE_PCT:g} %):"]
    dp = pct_diff(price, ref["price"])
    lines.append(f"    precio ahora {fmt(price)}" + (f" ({dp:+.2f} % frente al de referencia: las medidas que dependen del precio se mueven igual)"
                                                       if dp is not None else " (sin precio)"))
    for key in REF_ORDER:
        r = ref["values"].get(key)
        cells = [f"{src} {compare_line(key, vals.get(key), r)}" for src, vals in sources.items() if key in vals]
        lines.append(f"    {key:<16} web {fmt(r):>8} | " + " | ".join(cells))
    return lines


def parse_symbols(text):
    """Lista de símbolos válidos (mayúsculas, sin duplicados) o ValueError."""
    if not text or not text.strip():
        return list(DEFAULT_SYMBOLS)
    out = []
    for s in text.split(","):
        s = s.strip().upper()
        if not s:
            continue
        if not _SYMBOL_RE.fullmatch(s):
            raise ValueError("símbolo no válido")
        if s not in out:
            out.append(s)
    if not out or len(out) > MAX_SYMBOLS:
        raise ValueError(f"entre 1 y {MAX_SYMBOLS} símbolos")
    return out


# ------------------------------------------------------------------------------------------------------------------------------------
# Parte de red (yfinance). Inyectable para las pruebas: `client` tiene get_json(url, params) -> (status, body) y ticker(symbol).
# ------------------------------------------------------------------------------------------------------------------------------------
class YahooClient:
    """Acceso real a Yahoo a través de la sesión de yfinance (cookies y crumb los pone yfinance y NUNCA se imprimen)."""

    def __init__(self, gap=GAP_SECONDS):
        import yfinance as yf
        self.yf = yf
        self.gap = gap
        self._last = 0.0

    def _pace(self):
        wait = self.gap - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def get_json(self, url, params):
        from yfinance.data import YfData
        self._pace()
        try:
            resp = YfData().get(url, params=params)
        except Exception as e:
            if type(e).__name__ == "YFRateLimitError":
                raise RateLimited() from e
            raise
        if resp.status_code == 429:
            raise RateLimited()
        try:
            return resp.status_code, json.loads(resp.text)
        except ValueError:
            return resp.status_code, None

    def ticker(self, symbol):
        self._pace()
        return self.yf.Ticker(symbol)


def _try(fn, default=None):
    """(valor, None) o (default, nombre de la excepción). Un 429 se propaga."""
    try:
        return fn(), None
    except RateLimited:
        raise
    except Exception as e:
        if type(e).__name__ == "YFRateLimitError":
            raise RateLimited() from e
        return default, type(e).__name__


def probe_symbol(symbol, client, now, out=print):
    """Imprime el bloque de un símbolo. Devuelve True si al menos una respuesta de Yahoo fue útil."""
    useful = False
    out(f"=== {symbol} ===")

    # 1-2. API de series: la petición de yfinance y las variantes
    out(" serie de valoración (fundamentals-timeseries):")
    for i, (name, requested, params) in enumerate(ts_variants(symbol, now)):
        (status, body), err = _try(lambda p=params: client.get_json(TS_URL.format(sym=symbol), p), (None, None))
        if err:
            out(f"  [{name}] excepción {err}")
            continue
        summ = series_summary(body, requested)
        useful = useful or status == 200
        if i == 0:
            out(f"  [{name}] HTTP {status}, period1={params['period1']}, period2={params['period2']}" +
                (f", error={summ['_error']}" if summ.get("_error") else "") + ":")
            for t in requested:
                out(f"    {t:<40} {state_text(summ[t])}")
        else:
            out(variant_line(name, status, summ, requested))

    # 3. Ticker.info, quoteSummary crudo y v7
    t, err = _try(lambda: client.ticker(symbol))
    info = {}
    if t is not None:
        info, err = _try(lambda: t.info, {})
        info = info if isinstance(info, dict) else {}
    if err:
        out(f"  info: excepción {err}")
    else:
        useful = useful or bool(info)
    out(fields_line("info", pick_fields(info, INFO_FIELDS)))
    absent = [k for k, v in pick_fields(info, INFO_FIELDS) if v is None]
    out(f"  info ausentes ({len(absent)}/{len(INFO_FIELDS)}): " + (", ".join(absent) or "ninguno") +
        f"  [quoteType={fmt(info.get('quoteType'))}]")

    (status, body), err = _try(lambda: client.get_json(QS_URL.format(sym=symbol), {
        "modules": ",".join(QS_MODULES), "formatted": "false", "symbol": symbol, "lang": "en-US", "region": "US"}), (None, None))
    if err:
        out(f"  quoteSummary: excepción {err}")
    else:
        res = (((body or {}).get("quoteSummary") or {}).get("result") or [None])[0] if isinstance(body, dict) else None
        qerr = ((body or {}).get("quoteSummary") or {}).get("error") if isinstance(body, dict) else None
        out(f"  quoteSummary HTTP {status}" + (f", error={fmt(json.dumps(qerr)[:60])}" if qerr else ""))
        for mod, fields in QS_MODULES.items():
            m = (res or {}).get(mod)
            out(fields_line(f"  {mod}", pick_fields(m, fields)) if m is not None else f"    {mod}: módulo ausente")
        useful = useful or bool(res)

    (status, body), err = _try(lambda: client.get_json(V7_URL, {"symbols": symbol, "formatted": "false", "lang": "en-US", "region": "US"}),
                               (None, None))
    if err:
        out(f"  v7 quote: excepción {err}")
    else:
        res = (((body or {}).get("quoteResponse") or {}).get("result") or [None])[0] if isinstance(body, dict) else None
        out(f"  v7 quote HTTP {status}: " + (", ".join(f"{k}={fmt(v)}" for k, v in pick_fields(res, V7_FIELDS)) if res else "sin resultado"))

    # 4. fast_info
    fi = {}
    if t is not None:
        for key, attr in (("marketCap", "market_cap"), ("shares", "shares"), ("last_price", "last_price"), ("currency", "currency")):
            v, e = _try(lambda a=attr: getattr(t.fast_info, a))
            fi[key] = v if not e else None
            if e:
                fi[key + "_err"] = e
    out("  fast_info: " + ", ".join(f"{k}={fmt(fi.get(k))}" for k in ("marketCap", "shares", "last_price", "currency")) +
        "".join(f" ({k[:-4]}: {v})" for k, v in fi.items() if k.endswith("_err")))

    # 5. get_valuation_measures() tal cual
    df = None
    if t is not None:
        df, err = _try(lambda: t.get_valuation_measures(freq="trailing", periods=0))
        if err:
            out(f"  get_valuation_measures: excepción {err}")
        else:
            out("  get_valuation_measures(freq='trailing', periods=0):")
            text = "(DataFrame vacío)" if df is None or getattr(df, "empty", True) else df.to_string()
            for line in text.splitlines():
                out("    " + line)
            useful = useful or not (df is None or getattr(df, "empty", True))
        df_q, err = _try(lambda: t.get_valuation_measures(freq="quarterly", periods=2))
        out("  get_valuation_measures(freq='quarterly', periods=2): " + (f"excepción {err}" if err else
            ("(DataFrame vacío)" if df_q is None or getattr(df_q, "empty", True) else "")))
        if not err and df_q is not None and not getattr(df_q, "empty", True):
            for line in df_q.to_string().splitlines():
                out("    " + line)

    # 6. derivados
    tab = table_current(df)
    price = info.get("currentPrice") if num(info.get("currentPrice")) is not None else info.get("regularMarketPrice")
    if num(price) is None:
        price = fi.get("last_price")
    der, notes = derive(price, info.get("trailingEps"), info.get("forwardEps"), tab.get("ev_ebitda"), info.get("ebitda"),
                        info.get("sharesOutstanding"), info.get("currency"), info.get("financialCurrency"))
    out("  derivados: " + ", ".join(f"{k}={fmt(v)}" for k, v in der.items()) + (" | " + "; ".join(notes) if notes else ""))

    # 7. comparación con la web (solo con referencia)
    info_vals = {k: num(info.get(f)) for k, f in INFO_FOR.items()}
    sources = {"tabla": tab, "info": info_vals,
               "derivado": {k: v for k, v in der.items() if k in ("pe_trailing", "pe_forward", "enterprise_value", "market_cap")},
               "fast_info": {"market_cap": num(fi.get("marketCap"))}}
    for line in reference_block(symbol, sources, price):
        out(line)
    return useful


def main(argv=None, client=None, now=None, sleep=time.sleep, out=print):
    ap = argparse.ArgumentParser(description="Sonda de valoración (solo lectura, no escribe data.json).")
    ap.add_argument("--symbols", default="", help=f"Símbolos separados por comas (máx. {MAX_SYMBOLS}). Vacío = {','.join(DEFAULT_SYMBOLS)}.")
    ap.add_argument("--pause", type=float, default=SYMBOL_PAUSE, help="Segundos entre símbolos (>= 1).")
    args = ap.parse_args(argv)
    try:
        symbols = parse_symbols(args.symbols)
    except ValueError as e:
        out(f"argumentos inválidos: {e}")
        return 2
    pause = max(1.0, args.pause)
    now = now or datetime.now(timezone.utc)
    if client is None:
        client = YahooClient()
        out(f"yfinance {getattr(client.yf, '__version__', '?')}; {now.strftime('%Y-%m-%d %H:%M')} UTC; símbolos: {', '.join(symbols)}")
    useful = 0
    for i, s in enumerate(symbols):
        if i:
            sleep(pause)
        try:
            useful += bool(probe_symbol(s, client, now, out))
        except RateLimited:
            out(f"!! 429 de Yahoo en {s}: la sonda para aquí (sin reintentos). Vuelve a lanzarla más tarde.")
            return 1
    out(f"FIN: {useful}/{len(symbols)} símbolos con alguna respuesta útil de Yahoo.")
    return 0 if useful else 1


if __name__ == "__main__":
    sys.exit(main())
