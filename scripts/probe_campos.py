#!/usr/bin/env python3
"""
Sonda de campos y divisas (Q3, Q4 y Q7 de auditorias/FIXES_IMPL2_CRIPTO_PERFIL.md): SOLO DIAGNÓSTICO Y SOLO LECTURA. No genera el feed, no escribe
ficheros (ni en el sitio ni en el repo), no usa secretos y no publica nada. La lanza a mano `campos-probe.yml` (workflow_dispatch, sin entradas);
también se puede correr en local:

    python scripts/probe_campos.py

Una sola petición `Ticker.info` por símbolo (los símbolos de varias preguntas se piden una vez). Responde con datos reales a:

  Q3 (subunidad `GBp`): AZN.L, ULVR.L, SHEL.L, HSBA.L y NPN.JO (este solo si está en registry.json). Por símbolo, los campos TAL CUAL y, solo para
     diagnosticar, `marketCap` frente a `sharesOutstanding x precio` (¿libras o peniques?) y los factores (precio / bookValue) / priceToBook y
     (precio / trailingEps) / trailingPE (¿`bookValue` y `trailingEps` van en la divisa de cotización o en la de los estados?).
  Q4 (ADR): 4 ADR del registro (TSM, NVO, ASML, NVS) y 2 controles con las dos divisas iguales (AAPL, MSFT): mismos campos y mismo diagnóstico.
  Q7: 17 campos de `info` en 8 acciones variadas: valores tal cual y, por campo, presencia, tipos y rango observados, y cuáles faltan en todas.

Los cálculos de diagnóstico viven SOLO aquí: nada se deriva ni se publica en el feed. Valores tal cual (sin redondear), saneados.
Ritmo: >= GAP_SECONDS entre peticiones; tope MAX_HTTP peticiones HTTP a Yahoo por run (las cuenta la propia sonda, también las internas de
yfinance); ante el primer 429 se para limpio (sin reintentos) e imprime lo ya obtenido. Nunca imprime crumb, cookies, cabeceras ni URL.
Salida: 0 = al menos un símbolo con datos y sin parada; 1 = ninguno con datos o parada por 429/tope.
"""
import argparse
import json
import math
import os
import sys
import tempfile
import time
from datetime import datetime, timezone

from probe_fetch import Counter, Stop, clean_text, counts_text, is_rate_limit

MAX_HTTP = 80                 # tope de peticiones HTTP reales del run (el encargo pide <= 80)
GAP_SECONDS = 1.5             # entre peticiones
HERE = os.path.dirname(os.path.abspath(__file__))
REGISTRY_PATH = os.path.join(HERE, "..", "registry.json")

# Símbolos (constantes). Los «opcionales» solo se piden si están en registry.json.
Q3_SYMBOLS = ("AZN.L", "ULVR.L", "SHEL.L", "HSBA.L", "NPN.JO")
Q3_OPTIONAL = frozenset({"NPN.JO"})
Q4_ADR = ("TSM", "NVO", "ASML", "NVS")
Q4_CONTROLS = ("AAPL", "MSFT")
Q7_SYMBOLS = ("AAPL", "JPM", "TSLA", "ENPH", "SAP.DE", "ORSTED.CO", "TSM", "KO")   # grande, banco, sin dividendo, pequeña, europeas, ADR, dividendo

# Campos de Q3/Q4 (los 12 pedidos, en su orden) y de apoyo al diagnóstico.
Q34_FIELDS = ("currency", "financialCurrency", "marketCap", "enterpriseValue", "currentPrice", "bookValue", "trailingEps", "forwardEps",
              "dividendRate", "targetMeanPrice", "fiftyTwoWeekHigh", "fiftyTwoWeekLow")
SUPPORT_FIELDS = ("regularMarketPrice", "sharesOutstanding", "priceToBook", "trailingPE")
Q7_FIELDS = ("heldPercentInstitutions", "sharesShort", "shortPercentOfFloat", "floatShares", "sharesOutstanding", "payoutRatio", "exDividendDate",
             "52WeekChange", "earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd", "dividendDate", "targetHighPrice",
             "targetLowPrice", "targetMedianPrice", "recommendationKey", "numberOfAnalystOpinions")


# ------------------------------------------------------------------------------------------------ partes puras (probadas con pytest)
def num(v):
    """Número finito (los booleanos no cuentan); None si no lo es."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def raw(v):
    """Valor TAL CUAL y saneado: enteros completos, decimales con repr (ida y vuelta exacta), texto recortado sin marcado."""
    if v is None:
        return "ausente"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            return "no finito"
        return str(int(v)) if v == int(v) and abs(v) < 1e16 else repr(v)
    if isinstance(v, str):
        return clean_text(v, 30) or "ausente"
    return "<%s>" % type(v).__name__


def type_name(v):
    """Tipo observado de un valor de `info`: int, float, str, bool, list, dict o ausente."""
    return "ausente" if v is None else type(v).__name__


def price_of(info):
    """Precio de cotización de `info`: `currentPrice`; si falta, `regularMarketPrice`."""
    p = num(info.get("currentPrice"))
    return p if p is not None else num(info.get("regularMarketPrice"))


def factor_tag(f):
    """Etiqueta de un factor de cuadre: ≈1 misma unidad, ≈100 / ≈0,01 el factor de subunidad, otro valor = otra relación (p. ej. un tipo de cambio)."""
    if f is None:
        return "sin dato"
    if 0.9 <= f <= 1.1:
        return "≈1 (misma unidad)"
    if 90 <= f <= 110:
        return "≈100"
    if 0.009 <= f <= 0.011:
        return "≈0,01"
    return "otra relación"


def cap_diagnosis(info):
    """Diagnóstico (SOLO sonda): marketCap / (sharesOutstanding x precio). ≈1: capitalización en la unidad del precio (peniques en GBp);
    ≈0,01: en la unidad principal (libras) con el precio en subunidad. Devuelve (factor o None, etiqueta)."""
    cap, sh, p = num(info.get("marketCap")), num(info.get("sharesOutstanding")), price_of(info)
    if cap is None or sh is None or p is None or sh <= 0 or p <= 0:
        return None, "sin dato"
    f = cap / (sh * p)
    return f, factor_tag(f)


def ratio_diagnosis(price, per_share, multiple):
    """Diagnóstico (SOLO sonda): (precio / dato por acción) / múltiplo de Yahoo (priceToBook con bookValue, trailingPE con trailingEps).
    ≈1: el dato por acción va en la misma unidad que el precio; ≈100: va en la unidad principal con el precio en subunidad; otro valor, p. ej.
    un tipo de cambio: va en otra divisa. Solo con los tres datos > 0."""
    p, ps, m = num(price), num(per_share), num(multiple)
    if p is None or ps is None or m is None or p <= 0 or ps <= 0 or m <= 0:
        return None, "sin dato"
    f = (p / ps) / m
    return f, factor_tag(f)


def currency_relation(info):
    """«cotiza X, estados Y (iguales|distintas)» o «sin dato de divisa»."""
    cur, fin = info.get("currency"), info.get("financialCurrency")
    if not (isinstance(cur, str) and cur and isinstance(fin, str) and fin):
        return "sin dato de divisa"
    same = cur.upper() == fin.upper()
    return "cotiza %s, estados %s (%s)" % (clean_text(cur, 8), clean_text(fin, 8), "iguales" if same else "distintas")


def field_line(info, fields):
    return ", ".join("%s=%s" % (f, raw(info.get(f))) for f in fields)


def diagnosis_lines(info):
    """Líneas de diagnóstico de un símbolo (Q3/Q4)."""
    f_cap, t_cap = cap_diagnosis(info)
    p = price_of(info)
    f_pb, t_pb = ratio_diagnosis(p, info.get("bookValue"), info.get("priceToBook"))
    f_pe, t_pe = ratio_diagnosis(p, info.get("trailingEps"), info.get("trailingPE"))
    fmt_f = lambda f: "sin dato" if f is None else repr(round(f, 6))          # noqa: E731
    return ["    divisas: " + currency_relation(info),
            "    diag marketCap/(sharesOutstanding x precio) = %s -> %s" % (fmt_f(f_cap), t_cap),
            "    diag (precio/bookValue)/priceToBook = %s -> %s" % (fmt_f(f_pb), t_pb),
            "    diag (precio/trailingEps)/trailingPE = %s -> %s" % (fmt_f(f_pe), t_pe)]


def field_summary(infos, field):
    """Resumen de un campo en varios símbolos: (n con valor, n total, tipos observados, mínimo, máximo)."""
    vals = [i.get(field) for i in infos]
    present = [v for v in vals if v is not None]
    types = sorted({type_name(v) for v in present})
    nums = [num(v) for v in present if num(v) is not None]
    return len(present), len(vals), types, (min(nums) if nums else None), (max(nums) if nums else None)


def summary_line(infos, field):
    n, total, types, lo, hi = field_summary(infos, field)
    if n == 0:
        return "  %-24s FALTA en los %d símbolos" % (field, total)
    rng = "" if lo is None else ", rango %s .. %s" % (raw(lo), raw(hi))
    vals = ""
    if "str" in types:
        vals = ", valores " + "/".join(sorted({raw(i.get(field)) for i in infos if isinstance(i.get(field), str)}))
    return "  %-24s presente %d/%d, tipos %s%s%s" % (field, n, total, "/".join(types), rng, vals)


def plan_symbols(registry_symbols):
    """Símbolos a pedir, sin duplicados y en orden, y lista de omitidos (opcionales que no están en el registro).
    `registry_symbols` = conjunto de símbolos del registro, o None si no se pudo leer (entonces se omiten los opcionales)."""
    wanted, skipped = [], []
    for s in Q3_SYMBOLS + Q4_ADR + Q4_CONTROLS + Q7_SYMBOLS:
        if s in Q3_OPTIONAL and (registry_symbols is None or s not in registry_symbols):
            if s not in skipped:
                skipped.append(s)
            continue
        if s not in wanted:
            wanted.append(s)
    return wanted, skipped


def load_registry_symbols(path=REGISTRY_PATH):
    """Conjunto de símbolos de registry.json (solo lectura) o None si no se puede leer."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return {e["symbol"] for e in data["symbols"] if isinstance(e, dict) and isinstance(e.get("symbol"), str)}
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ------------------------------------------------------------------------------------------------ informe
def print_q34(title, symbols, infos, out):
    out("--- %s ---" % title)
    for s in symbols:
        if s not in infos:
            out("  %s: no consultado (parada anterior)" % s)
            continue
        info = infos[s]
        if not info:
            out("  %s: Yahoo no devolvió datos (símbolo ausente o vacío)" % s)
            continue
        out("  %s: %s" % (s, field_line(info, Q34_FIELDS)))
        out("    apoyo: " + field_line(info, SUPPORT_FIELDS))
        for line in diagnosis_lines(info):
            out(line)


def print_q7(symbols, infos, out):
    out("--- Q7: campos de `info` en %d acciones ---" % len(symbols))
    got = []
    for s in symbols:
        if s not in infos:
            out("  %s: no consultado (parada anterior)" % s)
        elif not infos[s]:
            out("  %s: Yahoo no devolvió datos (símbolo ausente o vacío)" % s)
        else:
            got.append(infos[s])
            out("  %s: %s" % (s, field_line(infos[s], Q7_FIELDS)))
    out("  resumen por campo (%d símbolos con datos):" % len(got))
    if not got:
        out("  (ninguno)")
        return
    for f in Q7_FIELDS:
        out(summary_line(got, f))
    missing = [f for f in Q7_FIELDS if field_summary(got, f)[0] == 0]
    out("  faltan en todos: " + (", ".join(missing) or "ninguno"))


def fetch_info(sym, yf, counter, sleep, out):
    """`Ticker.info` de un símbolo (una petición). Devuelve dict (vacío si Yahoo no devuelve datos). Lanza Stop en 429 o al pasar el tope."""
    try:
        info = yf.Ticker(sym).info
    except Stop:
        raise
    except Exception as e:  # noqa: BLE001
        if is_rate_limit(e):
            raise Stop("429 de Yahoo en %s" % sym)
        out("  %s: excepción %s" % (sym, type(e).__name__))
        info = {}
    sleep(GAP_SECONDS)
    return info if isinstance(info, dict) else {}


def main(argv=None, yf=None, yfdata_cls=None, sleep=time.sleep, out=print, registry_symbols=False):
    ap = argparse.ArgumentParser(description="Sonda de campos y divisas (solo lectura)")
    ap.parse_args(argv)
    if registry_symbols is False:                                   # False = leer el registro; None = no legible (pruebas)
        registry_symbols = load_registry_symbols()
    symbols, skipped = plan_symbols(registry_symbols)
    if yf is None:
        import yfinance as yf                                       # noqa: PLC0415 - solo en la ejecución real
        from yfinance.data import YfData as yfdata_cls              # noqa: N813
        yf.set_tz_cache_location(tempfile.mkdtemp(prefix="probe-yf-"))
    out("sonda de campos: yfinance %s; %s UTC; %d símbolos; tope %d peticiones" % (
        clean_text(getattr(yf, "__version__", "?"), 12), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), len(symbols), MAX_HTTP))
    for s in skipped:
        out("  %s: no está en registry.json, omitido" % s)
    counter = Counter(yfdata_cls, MAX_HTTP)
    infos, stopped = {}, None
    try:
        for sym in symbols:
            try:
                infos[sym] = fetch_info(sym, yf, counter, sleep, out)
            except Stop as e:
                stopped = str(e)
                break
    finally:
        counter.restore()
    q3 = [s for s in Q3_SYMBOLS if s in symbols]
    print_q34("Q3: subunidad GBp (campos tal cual + diagnóstico solo de sonda)", q3, infos, out)
    print_q34("Q4: ADR (cuatro) y controles con divisas iguales (dos)", list(Q4_ADR + Q4_CONTROLS), infos, out)
    print_q7(list(Q7_SYMBOLS), infos, out)
    with_data = sum(1 for v in infos.values() if v)
    out("RESUMEN: %d/%d símbolos con datos; peticiones HTTP a Yahoo: %d (%s)%s" % (
        with_data, len(symbols), counter.total, counts_text(counter.by), "; PARADA: " + stopped if stopped else ""))
    return 0 if with_data and not stopped else 1


if __name__ == "__main__":
    sys.exit(main())
