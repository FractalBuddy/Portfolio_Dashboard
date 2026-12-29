"""
Estadísticas de acciones del feed v2: `s/<SYM>/p.json` (IMPL2, bloque 3). Funciones puras; las usa feed_v2.Run.build_profiles.

Regla del dueño: las estadísticas de Yahoo, TAL CUAL las sirve Yahoo. Sin calcular, sin derivar, sin rellenar (ni 0.0, ni P/E = precio/BPA, ni
EV = razón x EBITDA, ni conversiones de divisa, ni 52 semanas sacadas de las barras). Campo ausente = no aparece; incoherente = no aparece.

Documento:
    {"schema": 2, "s", "as_of": "AAAA-MM-DD", "quote_type"?, "source": "info"|"table",
     "profile"?:   lo que publica fm.fetch_stock_profile (parse_stock_profile + valoración), sin divisa, con sus nombres y convenciones de v1
                   (márgenes, crecimientos, ROE e insiders en %; múltiplos tal cual); SIN el `dividend_yield` de v1 (ver DROPPED_PROFILE_KEYS),
     "valuation"?: {"currency", "market_cap", "enterprise_value"?}                       capitalización y EV, en la divisa de cotización,
     "price"?:     {"currency", "target_mean"?, "targetHighPrice"?, ..., "fiftyTwoWeekHigh"?, "fiftyTwoWeekLow"?}   por acción, divisa de cotización,
     "per_share"?: {"currency", "trailingEps"?, "forwardEps"?, "bookValue"?, "dividend_rate"?}   solo si cotización y estados van en la MISMA divisa,
     "financials"?: {"currency", "ebitda"?, "total_cash"?, "total_debt"?, "free_cashflow"?}       divisa de los estados financieros (financialCurrency),
     "stats"?:     {"heldPercentInstitutions"?, "shortPercentOfFloat"?, "payoutRatio"?, "52WeekChange"? (fracciones de Yahoo, tal cual),
                    "dividend_yield"? (`dividendYield` de Yahoo tal cual, en %: 0.52 = 0,52 %; ver yahoo_dividend_yield),
                    "sharesShort"?, "floatShares"?, "sharesOutstanding"?, "recommendationKey"?},
     "calendar"?:  {"earningsTimestamp"?, "earningsTimestampStart"?, "earningsTimestampEnd"?, "exDividendDate"?, "dividendDate"?}  (epoch s, UTC)}
Un bloque con importes sale solo con su divisa conocida (3 letras, tal cual: «GBp» no es «GBP»); sin divisa, el bloque no aparece.
Para lo que no es una acción (quoteType de Yahoo distinto de EQUITY) se publica solo {"schema", "s", "as_of", "quote_type"}: así el run recuerda
que no tiene estadísticas y no lo vuelve a pedir hasta NON_EQUITY_RECHECK_DAYS.
"""
import math
import re
from datetime import date, datetime, timezone

import feed_v2_common as c
import sanity_check_v2 as sc      # solo biblioteca estándar; el generador usa las MISMAS reglas que el validador (PROFILE_SPEC) para no publicar lo que este rechaza

PROFILE_REFRESH_DAYS = 7           # cadencia semanal
NON_EQUITY_RECHECK_DAYS = 90       # ETF, fondos...: se vuelve a mirar el tipo cada 90 días
PROFILE_MAX_PER_RUN = 60           # tope duro de acciones por run (un fetch_stock_profile cada una)
PROFILE_MAX_FAIL_STREAK = 5        # como attach_profiles de v1: tras 5 fallos seguidos, nada más de Yahoo para perfiles en este run
PROFILE_MIN_KEEP_FIELDS = 8        # «nunca peor»: con un perfil anterior de >= 8 campos, uno nuevo con menos de la mitad no lo sustituye

QUOTE_TYPES_RE = re.compile(r"^[A-Z][A-Z_]{1,19}$")
_CUR_RE = re.compile(r"^[A-Za-z]{3}$")
SOURCES = ("info", "table")

# Campos de parse_stock_profile/fetch_stock_profile y a qué bloque van. Lo que no figura aquí no se publica.
PROFILE_KEYS = ("sector", "industry", "employees", "pe_trailing", "pe_forward", "ev_ebitda", "peg", "ps", "pb", "ev_revenue", "profit_margin",
                "operating_margin", "gross_margin", "beta", "insiders_pct", "quarterly_earnings_growth", "revenue_growth", "roe", "analyst_count",
                "recommendation_mean", "dividend_5y_avg")
VALUATION_KEYS = ("market_cap", "enterprise_value")
FINANCIAL_KEYS = ("ebitda", "total_cash", "total_debt", "free_cashflow")
# El `dividend_yield` de parse_stock_profile NO se publica en p.json: v1 lo deriva (tasa / precio) o lo rellena con 0.0 en las que no pagan, y la regla
# del dueño prohíbe ambas cosas. El que sale en `stats` es el `dividendYield` de Yahoo tal cual (yahoo_dividend_yield). `cap_currency` y
# `financial_currency` van como `currency` de su bloque.
DROPPED_PROFILE_KEYS = ("dividend_yield", "cap_currency", "financial_currency")

STATS_FRACTIONS = {"heldPercentInstitutions": (0.0, 2.0), "shortPercentOfFloat": (0.0, 2.0), "payoutRatio": (0.0, 100.0),
                   "52WeekChange": (-1.0, 1000.0)}
DIVIDEND_YIELD_RANGE = (0.0, 100.0)   # % (no fracción)
STATS_COUNTS = ("sharesShort", "floatShares", "sharesOutstanding")
RECOMMENDATION_KEYS = ("strong_buy", "buy", "hold", "underperform", "sell")
TARGET_KEYS = ("targetHighPrice", "targetLowPrice", "targetMedianPrice")
WEEK52_KEYS = ("fiftyTwoWeekHigh", "fiftyTwoWeekLow")
PER_SHARE_KEYS = ("trailingEps", "forwardEps", "bookValue")
CALENDAR_KEYS = ("earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd", "exDividendDate", "dividendDate")
EPOCH_MIN = 946_684_800            # 2000-01-01
EPOCH_FUTURE_S = 3 * 366 * 86400   # hasta 3 años vista (fechas de resultados/dividendos anunciadas)
COUNT_MAX = 10 ** 13


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _cur(info, key):
    v = info.get(key)
    return v.strip() if isinstance(v, str) and _CUR_RE.match(v.strip()) else None


def quote_type(info):
    v = info.get("quoteType") if isinstance(info, dict) else None
    return v if isinstance(v, str) and QUOTE_TYPES_RE.fullmatch(v) else None          # fullmatch: `$` aceptaría «EQUITY\n»


def _price(info):
    """El precio con el que parse_stock_profile contrasta el precio objetivo (mismo orden): solo para descartar incoherencias, nunca se publica."""
    for k in ("currentPrice", "regularMarketPrice", "previousClose"):
        v = _num(info.get(k))
        if v is not None and v > 0:
            return v
    return None


def yahoo_dividend_yield(info, same_currency):
    """`dividendYield` de Yahoo TAL CUAL, en % (0.52 = 0,52 %), o None (el campo no aparece). Nunca se calcula, escala, redondea ni rellena.
    Yahoo usa el MISMO nombre con dos escalas: /v7/quote lo da en % y summaryDetail (quoteSummary) en fracción (0.0052); yfinance los junta y manda
    /v7/quote si respondió. Por eso solo se acepta si:
      * /v7/quote respondió (`regularMarketPrice`: ningún módulo de quoteSummary que pide yfinance lo trae), y
      * con cotización y estados en la misma divisa, no se aleja más de 20 veces de dividendRate / precio (se usa solo para detectar la escala
        equivocada, x100; nunca se publica). Con dos divisas (ADR, GBp) la tasa y el precio no son comparables y no se contrasta."""
    v = _num(info.get("dividendYield"))
    if v is None or not DIVIDEND_YIELD_RANGE[0] <= v <= DIVIDEND_YIELD_RANGE[1] or _num(info.get("regularMarketPrice")) is None:
        return None
    rate, px = _num(info.get("dividendRate")), _price(info)
    if same_currency and rate is not None and rate > 0 and px is not None:
        ref = rate / px * 100
        if not ref / 20 < v < ref * 20:
            return None
    return v


def _drop_orphan_52w(doc):
    """Máximo y mínimo de 52 semanas van en pareja (el validador exige las dos o ninguna): si el filtro quitó una, la otra tampoco sale."""
    pr = doc.get("price")
    if isinstance(pr, dict) and (("fiftyTwoWeekHigh" in pr) != ("fiftyTwoWeekLow" in pr)):
        pr.pop("fiftyTwoWeekHigh", None)
        pr.pop("fiftyTwoWeekLow", None)
        if not [k for k in pr if k != "currency"]:
            del doc["price"]


def drop_invalid_fields(doc, today):
    """Quita de `doc` cada campo que `sanity_check_v2.PROFILE_SPEC` rechazaría (rango, positividad, tipo, no finito), usando el propio validador: no hay
    rangos duplicados aquí, así que generador y validador no pueden divergir. Criterio del dueño: dato incoherente -> el campo no aparece (nunca se
    corrige, se redondea hacia arriba ni se rellena). El bloque que se queda sin campos (o sin una clave obligatoria, p. ej. market_cap) no se publica.
    Un error que no apunta a un campo de un bloque (cabecera: schema, s, as_of...) no se toca: el validador lo seguirá parando. Modifica `doc`."""
    ctx = sc.Ctx([], today)
    for _ in range(sum(len(v) for v in doc.values() if isinstance(v, dict)) + len(doc) + 1):         # cada vuelta quita algo: termina siempre
        bad = sc.PROFILE_SPEC(doc, ctx)
        if not bad:
            _drop_orphan_52w(doc)
            return doc
        parts = bad.split(": ", 2)
        blk = parts[0]
        if blk not in sc.PROFILE_BLOCKS or not isinstance(doc.get(blk), dict):
            return doc
        if len(parts) == 3 and parts[1] in doc[blk] and parts[1] != "currency":
            del doc[blk][parts[1]]
            if not [k for k in doc[blk] if k != "currency"]:
                del doc[blk]
        else:
            del doc[blk]                                                         # falta una clave obligatoria (divisa, capitalización) o es ilegible
    return doc


def cap_in_major_unit(cap, info, px, quote_cur):
    """¿La capitalización de un valor que cotiza en subunidad viene en la divisa mayor (libras, no peniques)? Solo comprueba, no calcula nada que
    se publique: capitalización / (precio en la mayor × acciones) ronda 1 si viene en la mayor (algo más con varias clases de acciones) y 100 si
    viene en la subunidad. Sin precio o sin número de acciones no se puede saber -> False."""
    shares = _num(info.get("sharesOutstanding"))
    if px is None or shares is None or shares <= 0:
        return False
    return 0.3 < cap / (px / c.SUBUNIT_FAMILIES[quote_cur][1] * shares) < 5


def build_doc(sym, prof, info, today, registry_currency=None):
    """fetch_stock_profile (`prof`, con sus marcas `_...`) + el `info` del que salió -> documento p.json, o None si no hay nada publicable.
    `registry_currency`: divisa del registro; si la de `info` no coincide (tal cual), los bloques en divisa de cotización no se publican."""
    if not isinstance(info, dict):
        return None
    qt = quote_type(info)
    doc = {"schema": c.SCHEMA, "s": sym, "as_of": today.isoformat()}
    if qt:
        doc["quote_type"] = qt
    if qt is not None and qt != "EQUITY":
        return doc                                                               # no es una acción: solo el tipo (marca para no volver a pedir)
    doc["source"] = source_of(prof)
    prof = {k: v for k, v in prof.items() if not k.startswith("_")} if isinstance(prof, dict) else {}
    quote_cur, fin_cur = _cur(info, "currency"), _cur(info, "financialCurrency")
    if registry_currency is not None and quote_cur is not None and not c.same_unit(quote_cur, registry_currency):
        quote_cur = None                                                         # Yahoo dice otra divisa que el registro: incoherente
    px = _price(info)

    block = {k: prof[k] for k in PROFILE_KEYS if k in prof}
    for k in ("gross_margin", "operating_margin", "profit_margin"):            # un 0 exacto es el «no aplica» de Yahoo (bancos sin margen bruto)
        if block.get(k) == 0:
            del block[k]
    fwd, trail = _num(info.get("forwardEps")), _num(info.get("trailingEps"))
    broken_forward = bool(fwd and trail and 0 < fwd < 0.1 * trail and block.get("pe_forward", 0) > 200)   # 9433.T: BPA futuro sin ajustar al split
    if broken_forward:
        del block["pe_forward"]
    if block:
        doc["profile"] = block
    # Capitalización y EV: en la divisa de cotización. Si cotiza en una subunidad (GBp, ZAc, ILA), solo se publica si la propia respuesta de Yahoo
    # demuestra que la cifra viene en la divisa mayor (`cap_in_major_unit`); en caso de duda, no se publica.
    if quote_cur:
        block = {k: prof[k] for k in VALUATION_KEYS if k in prof}
        if "market_cap" in block:
            if quote_cur not in c.SUBUNIT_FAMILIES:
                doc["valuation"] = dict(block, currency=quote_cur)
            elif fin_cur != quote_cur and cap_in_major_unit(block["market_cap"], info, px, quote_cur):
                doc["valuation"] = dict(block, currency=c.SUBUNIT_FAMILIES[quote_cur][0])
    if quote_cur and px is not None:
        block = {}
        if "target_mean" in prof:
            block["target_mean"] = prof["target_mean"]
        for k in TARGET_KEYS:
            v = _num(info.get(k))
            if v is not None and 0.2 < v / px < 5:                               # la misma banda que parse_stock_profile usa con targetMeanPrice
                block[k] = round(v, 4)
        ts = [block[k] for k in ("targetLowPrice", "target_mean", "targetMedianPrice", "targetHighPrice") if k in block]
        lo, hi = block.get("targetLowPrice"), block.get("targetHighPrice")
        if (lo is not None and any(t < lo for t in ts)) or (hi is not None and any(t > hi for t in ts)):
            for k in ("target_mean",) + TARGET_KEYS:                             # incoherentes entre sí: ninguno
                block.pop(k, None)
        hi52, lo52 = _num(info.get("fiftyTwoWeekHigh")), _num(info.get("fiftyTwoWeekLow"))
        if hi52 is not None and lo52 is not None and 0 < lo52 <= hi52 and lo52 <= px * 1.1 and hi52 >= px * 0.9:
            block["fiftyTwoWeekHigh"], block["fiftyTwoWeekLow"] = round(hi52, 4), round(lo52, 4)
        if block:
            doc["price"] = dict(block, currency=quote_cur)
    if quote_cur and fin_cur and quote_cur == fin_cur:
        block = {}
        for k in PER_SHARE_KEYS:
            v = _num(info.get(k))
            if v is not None and abs(v) < 1e7 and not (broken_forward and k == "forwardEps"):
                block[k] = round(v, 4)
        if "dividend_rate" in prof:
            block["dividend_rate"] = prof["dividend_rate"]
        if block:
            doc["per_share"] = dict(block, currency=quote_cur)
    if fin_cur:
        block = {k: prof[k] for k in FINANCIAL_KEYS if k in prof}
        if block:
            doc["financials"] = dict(block, currency=fin_cur)
    block = {}
    for k, (lo, hi) in STATS_FRACTIONS.items():
        v = _num(info.get(k))
        if v is not None and lo <= v <= hi:
            block[k] = round(v, 6)
    dy = yahoo_dividend_yield(info, bool(quote_cur and quote_cur == fin_cur))
    if dy is not None:
        block["dividend_yield"] = dy
    for k in STATS_COUNTS:
        v = info.get(k)
        if type(v) is int and 0 < v < COUNT_MAX:
            block[k] = v
    so, fl = block.get("sharesOutstanding"), block.get("floatShares")
    if so and fl and fl > so * 1.5:
        block.pop("floatShares")                                                 # más «free float» que acciones: incoherente
    rk = info.get("recommendationKey")
    if rk in RECOMMENDATION_KEYS:
        block["recommendationKey"] = rk
    if block:
        doc["stats"] = block
    now_s = int(datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp())
    block = {}
    for k in CALENDAR_KEYS:
        v = info.get(k)
        if type(v) is int and EPOCH_MIN <= v <= now_s + EPOCH_FUTURE_S:
            block[k] = v
    s0, s1 = block.get("earningsTimestampStart"), block.get("earningsTimestampEnd")
    if s0 is not None and s1 is not None and s0 > s1:
        block.pop("earningsTimestampStart")
        block.pop("earningsTimestampEnd")
    if block:
        doc["calendar"] = block
    drop_invalid_fields(doc, today)                                              # lo que PROFILE_SPEC rechazaría (p. ej. pb 0.004 -> 0.0 tras round) no sale
    if not any(k in doc for k in ("profile", "valuation", "price", "per_share", "financials", "stats", "calendar")):
        return None                                                              # una acción sin nada publicable: no se escribe (se conserva lo anterior)
    return doc


def source_of(prof):
    """`source` a partir de las marcas de fetch_stock_profile (que se descartan después): "info" si la valoración sale de info
    (FIXES_VALORACION_DESDE_INFO) o si la tabla no fue utilizable; "table" si sale de la tabla de valoración."""
    if not isinstance(prof, dict):
        return "info"
    if prof.get("_valuation_source") == "info":
        return "info"
    return "table" if prof.get("_valuation") else "info"


def n_fields(doc):
    """Campos con dato de un p.json (sin las cabeceras ni las `currency`): para la regla «nunca peor»."""
    if not isinstance(doc, dict):
        return 0
    return sum(len([k for k in v if k != "currency"]) for k, v in doc.items() if isinstance(v, dict))


def parse_as_of(doc):
    v = doc.get("as_of") if isinstance(doc, dict) else None
    try:
        return date.fromisoformat(v) if isinstance(v, str) and len(v) == 10 else None
    except ValueError:
        return None


def plan(candidates, prev_docs, today):
    """Qué acciones se piden en este run. `candidates`: símbolos en orden del registro; `prev_docs`: símbolo -> p.json anterior (o None).
    Nuevas primero (sin p.json válido), después las vencidas (>= 7 días; las que no son acción, >= 90) de la más antigua a la más nueva, con un cupo
    DIARIO de ceil(N/7) refrescos de vencidas (contando las ya refrescadas hoy en runs anteriores) para repartirlas en la semana. Tope duro por run.
    -> lista de símbolos."""
    new, due, done_today = [], [], 0
    for sym in candidates:
        doc = prev_docs.get(sym)
        d = parse_as_of(doc)
        if d is None:
            new.append(sym)
            continue
        if d >= today:
            done_today += 1
            continue
        age = (today - d).days
        limit = PROFILE_REFRESH_DAYS if doc.get("quote_type", "EQUITY") == "EQUITY" else NON_EQUITY_RECHECK_DAYS
        if age >= limit:
            due.append((d, sym))
    quota = max(0, -(-len(candidates) // PROFILE_REFRESH_DAYS) - done_today)
    due.sort()
    return (new + [s for _d, s in due[:quota]])[:PROFILE_MAX_PER_RUN]
