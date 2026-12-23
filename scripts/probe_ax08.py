#!/usr/bin/env python3
"""
Sonda AX-08 (FIXES_FETCH_FASE1, decisión P5 = A): SOLO DIAGNÓSTICO Y SOLO LECTURA. No genera el feed, no escribe ficheros (salvo la caché de zona
horaria de yfinance en un directorio temporal), no usa secretos, no publica nada. La lanza a mano `probe-ax08.yml` (workflow_dispatch); en local:

    python scripts/probe_ax08.py                          # símbolos por defecto (DEFAULT_SYMBOLS)
    python scripts/probe_ax08.py --symbols AAPL,SWDA.L    # solo esos (máx. 16)

Pregunta que responde: ¿puede el fetch pedir SOLO la serie larga que ya descarga (`max`) y recortarla, en vez de pedir además la ventana corta?
Ventanas cortas que pide hoy el fetch v1 (scripts/fetch_market_data.py), todas con `yf_history(symbol, period=X, interval="1d")`, es decir
`yf.Ticker(s).history(period=X, interval="1d")` con el resto de parámetros por defecto de yfinance (auto_adjust=True, actions=True,
prepost=False) y después `dropna(subset=["Close"])` + `_drop_phantom_bars`:

  * `8d`  — fetch_symbol (precio, % día, % 7d, ratio de volumen) de TODOS los símbolos de v1;
  * `90d` — build_benchmarks (^GSPC y URTH);
  * `5d`  — fetch_fx_usd (`XXXUSD=X`, p. ej. EURUSD=X).

Cada ventana corta se compara con DOS series de referencia (P-D de FIXES_IMPL1):
  * `max` — la de attach_histories (fetch_full_history) de v1: `period="max"`, misma interval y mismos parámetros por defecto;
  * `1mo` — la que pide hoy el fetch v2 en un refresco normal (feed_v2.Run.yf con period_for_gap(<= 20 días) = "1mo"): `period="1mo"`,
    interval "1d" y `auto_adjust=False` (precios sin ajustar por dividendos, como publica v2), con el mismo post-proceso (fm.yf_history).
    Una ventana más larga que la referencia (90d frente a 1mo) sale `no cubre`: no se puede recortar de ella.
Se compara la ventana corta con el recorte de cada referencia, por fechas: qué fechas tiene cada una, OHLC, volumen y dividendos; y se prueban dos
reglas de recorte que el fetch podría usar sin la llamada corta: «los últimos N días naturales» (N = 8/90/5, hasta hoy UTC) y «las últimas K barras»
(K = barras de la corta).

Clasificación por ventana: `idéntico`, o `difiere` con la causa: `borde de ventana` (la primera barra), `barra del día en curso` (la última),
`barra fantasma` (vol 0 y O=H=L=C), `fin de semana`, `ajuste` (mismas fechas, precios distintos en proporción constante: auto_adjust),
`dividendos`, `volumen`, `valores` (otra diferencia) o `fechas` (falta o sobra una barra interior).

Ritmo: >= GAP_SECONDS entre llamadas y tope de MAX_HTTP peticiones HTTP reales por run; ante un 429 para limpio (sin reintentos).
Salida: solo el log: un bloque por símbolo, una tabla final y una línea de veredicto por ventana y referencia.
Código de salida: 0 = alguna comparación hecha; 1 = ninguna o parada por 429/tope; 2 = argumentos inválidos.
"""
import argparse
import collections
import math
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

# URTH (P-E de FIXES_IMPL1): ETF MSCI World en USD con dividendos frecuentes (caso delicado para auto_adjust / Adj Close) y el otro benchmark de 90d.
DEFAULT_SYMBOLS = ("AAPL", "JPM", "AMS.SW", "ORSTED.CO", "NVO", "^GSPC", "URTH", "EURUSD=X", "GC=F", "SWDA.L", "IMEU.L")
# ventanas cortas por símbolo, como en fetch_market_data.py: 8d para todos; 90d además para los benchmarks; 5d además para los XXXUSD=X
BENCHMARKS = ("^GSPC", "URTH")
LONG_PERIOD = "max"
V2_PERIOD = "1mo"          # P-D: la ventana de un refresco normal del fetch v2 (feed_v2.period_for_gap(<= 20) y Run.yf con auto_adjust=False)
# Series de referencia y sus parámetros de history() además de period/interval: max como v1 (por defecto: auto_adjust=True); 1mo como v2.
REFERENCES = ((LONG_PERIOD, {}), (V2_PERIOD, {"auto_adjust": False}))
MAX_SYMBOLS = 16
# Tope duro de peticiones HTTP reales. Por símbolo: 1 de zona horaria + max + 1mo + cada ventana corta. Con la lista por defecto (11 símbolos)
# son 47: 36 history (11 max + 11 1mo + 11 8d + 2 90d + 1 5d) + 11 de zona horaria; la comparación con 1mo añade 1 por símbolo (+11). Con 16
# símbolos a medida se puede llegar al tope y la sonda para limpia.
MAX_HTTP = 64
GAP_SECONDS = 1.5
REL_TOL = 1e-9             # «idéntico»: diferencia relativa <= 1e-9 (mismos números de Yahoo; solo ruido de coma flotante)
_SYMBOL_RE = re.compile(r"[A-Z0-9^][A-Z0-9.\-^=]{0,14}")
PRICE_COLS = ("Open", "High", "Low", "Close")


class Stop(Exception):
    """Fin limpio del run: 429 de Yahoo o tope de peticiones alcanzado."""


# ------------------------------------------------------------------------------------------------ utilidades puras
def clean_text(v, limit=40):
    return re.sub(r"[^\w .,:/+\-%()&'=^]", "", str(v))[:limit]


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


def windows_for(sym):
    """Ventanas cortas que pide hoy el fetch v1 para este símbolo (ver docstring)."""
    w = ["8d"]
    if sym in BENCHMARKS:
        w.append("90d")
    if sym.endswith("USD=X") and len(sym) == 8:
        w.append("5d")
    return w


def classify(url, params):
    u = str(url)
    if "/v8/finance/chart/" in u:
        rng = (params or {}).get("range") if isinstance(params, dict) else None
        return "chart:" + (str(rng) if rng else "periodo")
    for key in ("quoteSummary", "timeseries", "search"):
        if key in u:
            return key
    return "quote" if "/v7/finance/quote" in u else "otro"


def counts_text(c):
    return ", ".join("%s %d" % (k, v) for k, v in sorted(c.items())) or "ninguna"


def _f(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def rows(df):
    """DataFrame de history() -> {fecha 'AAAA-MM-DD' (hora local del mercado): {Open, High, Low, Close, Volume, Dividends}}. Una fecha repetida se
    queda con la última barra (y se cuenta aparte)."""
    out = {}
    if df is None or getattr(df, "empty", True):
        return out
    cols = set(df.columns)
    for idx, r in df.iterrows():
        d = idx.strftime("%Y-%m-%d")
        out[d] = {k: _f(r[k]) if k in cols else None for k in PRICE_COLS + ("Volume", "Dividends")}
    return out


def is_flat(bar):
    """Barra «fantasma» según el fetch: volumen 0 y O=H=L=C."""
    if not bar:
        return False
    o, h, lo, c, v = (bar.get(k) for k in PRICE_COLS + ("Volume",))
    return (v or 0) == 0 and o is not None and o == h == lo == c


def is_weekend(d):
    return datetime.strptime(d, "%Y-%m-%d").weekday() >= 5


def _rel(a, b):
    if a is None or b is None:
        return 0.0 if a is None and b is None else math.inf
    if a == b:
        return 0.0
    return abs(a - b) / max(abs(a), abs(b), 1e-300)


def compare(short_rows, long_rows, raw_short=None, raw_long=None):
    """Compara la ventana corta con el recorte de la larga a partir de la PRIMERA fecha de la corta. Devuelve
    {"verdict": "idéntico"|"difiere"|"sin datos", "causes": [...], "detail": [...], "max_rel": float}. `raw_*` (sin dropna ni filtro) solo sirven para
    explicar una fecha que falta: si en la serie cruda esa barra era plana, la causa es `barra fantasma`."""
    if not short_rows or not long_rows:
        return {"verdict": "sin datos", "causes": ["sin datos"], "detail": ["corta %d barras, larga %d" % (len(short_rows), len(long_rows))],
                "max_rel": None}
    sd = sorted(short_rows)
    first, last_s = sd[0], sd[-1]
    if min(long_rows) > first:
        # La referencia empieza después que la ventana corta (90d frente a 1mo): no se puede sacar la corta recortándola.
        return {"verdict": "no cubre", "causes": ["no cubre"], "detail": ["la referencia empieza el %s, después que la corta (%s)" % (min(long_rows), first)],
                "max_rel": None}
    cut = {d: v for d, v in long_rows.items() if d >= first}
    ld = sorted(cut)
    causes, detail = [], []

    def add(cause, text):
        if cause not in causes:
            causes.append(cause)
        detail.append(text)

    only_s, only_l = sorted(set(sd) - set(ld)), sorted(set(ld) - set(sd))
    for d in only_s + only_l:
        where = "solo en la corta" if d in only_s else "solo en la larga"
        raw = (raw_long or {}).get(d) if d in only_s else (raw_short or {}).get(d)
        mine = short_rows.get(d) if d in only_s else cut.get(d)
        if is_flat(mine) or is_flat(raw):
            add("barra fantasma", "%s %s (vol 0, O=H=L=C)" % (d, where))
        elif is_weekend(d):
            add("fin de semana", "%s %s (sábado/domingo)" % (d, where))
        elif d == max(last_s, ld[-1] if ld else last_s):
            add("barra del día en curso", "%s %s (última barra)" % (d, where))
        elif d == first:
            add("borde de ventana", "%s %s (primera barra)" % (d, where))
        else:
            add("fechas", "%s %s" % (d, where))

    common = [d for d in sd if d in cut]
    max_rel = 0.0
    ratios = []
    for d in common:
        a, b = short_rows[d], cut[d]
        rel_p = max(_rel(a[k], b[k]) for k in PRICE_COLS)
        max_rel = max(max_rel, rel_p)
        if rel_p > REL_TOL:
            ratios.append((d, a["Close"] / b["Close"] if a["Close"] and b["Close"] else None))
        if _rel(a["Volume"], b["Volume"]) > REL_TOL:
            what = "volumen %s vs %s" % (_num(a["Volume"]), _num(b["Volume"]))
            add("barra del día en curso" if d == common[-1] else "volumen", "%s: %s" % (d, what))
        if _rel(a["Dividends"] or 0.0, b["Dividends"] or 0.0) > REL_TOL:
            add("dividendos", "%s: dividendo %s vs %s" % (d, _num(a["Dividends"]), _num(b["Dividends"])))
    if ratios:
        last_only = len(ratios) == 1 and ratios[0][0] == common[-1]
        vals = [r for _, r in ratios if r is not None]
        constant = len(vals) >= 2 and len(ratios) == len(common) and max(vals) - min(vals) <= 1e-6 * max(abs(x) for x in vals)
        if last_only:
            add("barra del día en curso", "%s: OHLC distinto solo en la última barra (máx. %.2e)" % (common[-1], max_rel))
        elif constant:
            add("ajuste", "%d barras con precios en proporción constante %.8f (auto_adjust)" % (len(ratios), vals[0]))
        else:
            add("valores", "%d de %d barras con OHLC distinto (máx. diferencia relativa %.2e; primera %s)" % (
                len(ratios), len(common), max_rel, ratios[0][0]))
    return {"verdict": "difiere" if causes else "idéntico", "causes": causes, "detail": detail, "max_rel": max_rel}


def _num(v):
    return "ausente" if v is None else ("%.6g" % v)


def cut_rules(short_rows, long_rows, days, today):
    """¿Qué regla de recorte reproduce las FECHAS de la ventana corta a partir de la larga, sin pedir la corta?
    `días`: fechas > hoy - N días (y la variante >=); `barras`: las últimas K = len(corta). Devuelve {regla: bool}."""
    sd = sorted(short_rows)
    ld = sorted(long_rows)
    if not sd or not ld:
        return {}
    start = (today - timedelta(days=days)).isoformat()
    return {"días >": [d for d in ld if d > start] == sd, "días >=": [d for d in ld if d >= start] == sd, "barras": ld[-len(sd):] == sd}


# ------------------------------------------------------------------------------------------------ red (yfinance) con contador
class Counter:
    """Envuelve YfData.get a nivel de clase: cuenta cada petición de datos por tipo, incluida la interna de zona horaria. NO cuenta la cookie y
    la crumb (1-3 por proceso: yfinance las pide directamente a la sesión). Lanza Stop al pasar el tope, ANTES de pedir."""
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

    def restore(self):
        self._cls.get = self._orig_get


def is_rate_limit(exc):
    name = type(exc).__name__.lower()
    txt = str(exc).lower()
    return "ratelimit" in name or "too many requests" in txt or " 429" in txt


def default_process(df):
    """El mismo post-proceso que yf_history del fetch: dropna(Close) y el filtro de barras fantasma del propio fetch."""
    import fetch_market_data as fm                                          # noqa: PLC0415 - solo en la ejecución real
    return fm._drop_phantom_bars(df.dropna(subset=["Close"]))


def fetch_pair(sym, period, yf, sleep, process, **kw):
    """(crudo, procesado) de history(period=..., interval="1d", **kw): sin kw, los parámetros por defecto (los del fetch v1); `1mo` con los de v2."""
    try:
        raw = yf.Ticker(sym).history(period=period, interval="1d", **kw)
    except Stop:
        raise
    except Exception as e:  # noqa: BLE001
        if is_rate_limit(e):
            raise Stop("429 de Yahoo en %s (%s)" % (sym, period))
        sleep(GAP_SECONDS)
        return None, None, type(e).__name__
    sleep(GAP_SECONDS)
    if raw is None or getattr(raw, "empty", True):
        return {}, {}, None
    return rows(raw), rows(process(raw)), None


NO_DATA = {"verdict": "sin datos", "causes": ["sin datos"], "detail": [], "max_rel": None}


def probe_symbol(sym, yf, out, sleep, process, today):
    """Pide cada referencia (max, 1mo) una vez y cada ventana corta justo después; compara cada corta con cada referencia.
    Devuelve [(símbolo, ventana, referencia, resultado, reglas)]."""
    out("=== %s ===" % sym)
    refs = []
    for ref, kw in REFERENCES:
        raw_l, long_rows, err = fetch_pair(sym, ref, yf, sleep, process, **kw)
        if err or not long_rows:
            out("  %s: %s" % (ref, "excepción " + err if err else "vacía"))
            refs.append((ref, None, None))
            continue
        ld = sorted(long_rows)
        out("  %s%s: %d barras, de %s a %s" % (ref, " (auto_adjust=False, como v2)" if kw else "", len(ld), ld[0], ld[-1]))
        refs.append((ref, raw_l, long_rows))
    if not any(r[2] for r in refs):
        return [(sym, w, ref, dict(NO_DATA), {}) for w in windows_for(sym) for ref, _, _ in refs]
    results = []
    for w in windows_for(sym):
        raw_s, short_rows, err = fetch_pair(sym, w, yf, sleep, process)
        if err or not short_rows:
            out("  %s: %s" % (w, "excepción " + err if err else "vacía"))
            results.extend((sym, w, ref, dict(NO_DATA), {}) for ref, _, _ in refs)
            continue
        sd = sorted(short_rows)
        out("  %s: %d barras, de %s a %s" % (w, len(sd), sd[0], sd[-1]))
        for ref, raw_l, long_rows in refs:
            if not long_rows:
                results.append((sym, w, ref, dict(NO_DATA), {}))
                continue
            res = compare(short_rows, long_rows, raw_s, raw_l)
            rules = cut_rules(short_rows, long_rows, int(w[:-1]), today) if res["verdict"] != "no cubre" else {}
            out("    vs %s -> %s%s" % (ref, res["verdict"],
                                     (" (" + ", ".join(res["causes"]) + ")") if res["causes"] and res["verdict"] not in ("idéntico", "no cubre") else ""))
            for line in res["detail"][:8]:
                out("      - " + line)
            if rules:
                out("      reglas de recorte sin la corta: " + "; ".join("%s %s" % (k, "sí" if v else "no") for k, v in rules.items()))
            results.append((sym, w, ref, res, rules))
    return results


def report(results, out):
    """Tabla final y una línea de veredicto por ventana y referencia (`VEREDICTO 8d vs max`, `VEREDICTO 8d vs 1mo`...)."""
    out("")
    out("| símbolo | ventana | referencia | resultado | causas | máx. dif. relativa | recorte por días (> / >=) | por barras |")
    out("|---|---|---|---|---|---|---|---|")
    for sym, w, ref, res, rules in results:
        mr = res.get("max_rel")
        out("| %s | %s | %s | %s | %s | %s | %s / %s | %s |" % (
            sym, w, ref, res["verdict"], ", ".join(c for c in res["causes"] if res["verdict"] not in ("idéntico", "no cubre")) or "—",
            "—" if mr is None else "%.1e" % mr, _yn(rules.get("días >")), _yn(rules.get("días >=")), _yn(rules.get("barras"))))
    out("")
    by_w = collections.OrderedDict()
    for sym, w, ref, res, rules in results:
        by_w.setdefault((w, ref), []).append((sym, res, rules))
    for (w, ref), items in by_w.items():
        uncovered = [s for s, r, _ in items if r["verdict"] == "no cubre"]
        done = [(s, r, ru) for s, r, ru in items if r["verdict"] not in ("sin datos", "no cubre")]
        same = [s for s, r, _ in done if r["verdict"] == "idéntico"]
        causes = collections.Counter(c for _, r, _ in done for c in r["causes"] if r["verdict"] == "difiere")
        rule_ok = [k for k in ("días >", "días >=", "barras") if done and all(ru.get(k) for _, _, ru in done)]
        if not done and uncovered:
            v = "NO APLICA: la referencia %s no cubre la ventana %s (%d símbolos)" % (ref, w, len(uncovered))
        elif not done:
            v = "sin datos: no se puede decidir"
        elif len(same) == len(done) and rule_ok:
            v = "RECORTABLE: %d/%d idénticos y la regla «%s» reproduce las fechas en todos" % (len(same), len(done), rule_ok[0])
        elif len(same) == len(done):
            v = "valores idénticos en %d/%d, pero NINGUNA regla de recorte reproduce las fechas en todos" % (len(same), len(done))
        else:
            v = "NO recortable tal cual: %d/%d idénticos; difiere por %s" % (len(same), len(done), counts_text(causes))
        rest = len(items) - len(done) - len(uncovered)
        out("VEREDICTO %s vs %s: %s%s%s" % (w, ref, v, " (%d sin datos)" % rest if rest else "",
                                          " (%d no cubiertos)" % len(uncovered) if uncovered and done else ""))


def _yn(v):
    return "—" if v is None else ("sí" if v else "no")


def main(argv=None, yf=None, yfdata_cls=None, sleep=time.sleep, out=print, process=None, now=None):
    ap = argparse.ArgumentParser(description="Sonda AX-08 (solo lectura)")
    ap.add_argument("--symbols", default="")
    args = ap.parse_args(argv)
    try:
        symbols = parse_symbols(args.symbols)
    except ValueError as e:
        out("argumentos: %s" % e)
        return 2
    if yf is None:
        import yfinance as yf                                       # noqa: PLC0415 - solo en la ejecución real
        from yfinance.data import YfData as yfdata_cls              # noqa: N813
        yf.set_tz_cache_location(tempfile.mkdtemp(prefix="probe-ax08-"))   # caché vacía, como en un runner nuevo
    process = process or default_process
    now = now or datetime.now(timezone.utc)
    out("sonda AX-08: yfinance %s; %s UTC (%s); %d símbolos; referencias %s" % (
        clean_text(getattr(yf, "__version__", "?"), 12), now.strftime("%Y-%m-%d %H:%M"), now.strftime("%A"), len(symbols),
        " y ".join("%s%s" % (r, " (auto_adjust=False)" if kw else "") for r, kw in REFERENCES)))
    counter = Counter(yfdata_cls, MAX_HTTP)
    results, stopped = [], None
    try:
        for sym in symbols:
            try:
                results.extend(probe_symbol(sym, yf, out, sleep, process, now.date()))
            except Stop as e:
                stopped = str(e)
                break
    finally:
        counter.restore()
    report(results, out)
    out("RESUMEN: %d comparaciones; peticiones HTTP a Yahoo: %d (%s)%s" % (
        len(results), counter.total, counts_text(counter.by), "; PARADA: " + stopped if stopped else ""))
    return 0 if any(r["verdict"] not in ("sin datos", "no cubre") for _, _, _, r, _ in results) and not stopped else 1


if __name__ == "__main__":
    sys.exit(main())
