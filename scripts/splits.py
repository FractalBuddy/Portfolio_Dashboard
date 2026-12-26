#!/usr/bin/env python3
"""
Splits y contrasplits: ¿explica un split anunciado por Yahoo el cambio de nivel de UN símbolo respecto a lo publicado?

Funciones puras, SOLO biblioteca estándar: las usan los generadores (v1 y v2) y, con sus propios datos, los validadores del job `publish`. El validador
no se fía de que `fetch` diga «es un split»: recibe fecha y ratio y repite aquí las cuentas sobre las series.

Convención de Yahoo: ratio 4.0 = split 4:1, 1.5 = 3:2, 0.1 = contrasplit 1:10. Al aplicarlo, los cierres ANTERIORES a la fecha se dividen por el ratio;
los de la fecha en adelante no cambian. Un split está bien aplicado si se cumple todo:
  * en las fechas comunes, nuevo / publicado = 1 / ratio antes de la fecha y 1 desde ella (TOLERANCE, por año, con MAX_ODD_BARS excepciones);
  * la serie nueva no conserva el escalón del split (ni en la fecha ni entre dos años);
  * el precio y el minigráfico (`tail`) están en la misma escala que la serie.
Si no (sin ajustar todavía, a medias, otro ratio), no hay explicación y el símbolo se retiene.
"""
import math
import re
import statistics
from datetime import date

import feed_v2_common as c

TOLERANCE = 0.02         # = feed_v2.REBASE_TOLERANCE: lo que Yahoo retoca un cierre ya publicado; separa ratios parecidos (2:1 de 21:10)
MAX_ODD_BARS = 2         # por año: la última barra publicada suele ser parcial (sesión abierta) y Yahoo corrige alguna suelta
MIN_OVERLAP = 3          # fechas comunes mínimas para juzgar
STEP_MIN_RATIO = 1.4     # por debajo, el escalón del split se confunde con un movimiento diario normal: basta con las fechas comunes
LOOKBACK_DAYS = 10       # un split de hasta tantos días antes de lo publicado también cuenta: Yahoo a veces ajusta el pasado días después
MAX_YEAR_GAP_DAYS = 10   # entre dos años solo se mira el escalón si las barras son contiguas (v1 guarda una barra al mes en lo antiguo)
MAX_SPLITS = 10
RATIO_LIMITS = (1e-4, 1e4)
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def limit(n_symbols):
    """Símbolos con salto que se toleran en un run: el mismo tope que AT-04 (c.isolate_limit), a partir del número de símbolos."""
    return max(c.ISOLATE_MIN_TOLERATED, int(c.ISOLATE_MAX_FRACTION * n_symbols))


def from_history(df):
    """[[fecha, ratio]] de la columna «Stock Splits» de history(). [] si no viene."""
    if df is None or "Stock Splits" not in df.columns:
        return []
    return [[i.strftime("%Y-%m-%d"), round(float(r), 8)] for i, r in zip(df.index, df["Stock Splits"].tolist()) if c.finite(r) and r > 0 and r != 1]


def valid(splits):
    """¿Es una lista [[fecha, ratio]] bien formada? (el validador recibe esto de un job no fiable)"""
    if not isinstance(splits, list) or not 0 < len(splits) <= MAX_SPLITS:
        return False
    for s in splits:
        if not (isinstance(s, list) and len(s) == 2 and isinstance(s[0], str) and _DAY_RE.fullmatch(s[0]) and c.finite(s[1])
                and RATIO_LIMITS[0] <= s[1] <= RATIO_LIMITS[1]):
            return False
        try:
            date.fromisoformat(s[0])
        except ValueError:
            return False
    return True


def factor(splits, day):
    """Producto de los ratios con fecha posterior a `day`: por cuánto se ha dividido lo publicado ese día."""
    return math.prod(r for d, r in splits if d > day)


def _days(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _same_scale(a, b, ratio):
    """¿b está en la escala de a? Falso si b/a queda más cerca del ratio (o de su inverso) que de 1."""
    return a > 0 and b > 0 and abs(math.log(b / a)) < abs(math.log(ratio)) / 2


def _recent(old, splits):
    """(candidatos, fecha de la última barra publicada). Un ratio dentro de la tolerancia no se distingue de un retoque: se ignora."""
    last = max(old)
    return sorted([d, r] for d, r in splits if _days(d, last) <= LOOKBACK_DAYS and abs(r - 1) > TOLERANCE), last


def _overlap_ok(old, new, splits):
    """nuevo / publicado, corregido por los splits, es 1 en las fechas comunes de cada año."""
    years = {}
    for d, pc in old.items():
        if d in new and pc > 0:
            years.setdefault(d[:4], []).append((d, new[d] / pc * factor(splits, d)))
    judged = [v for v in years.values() if len(v) >= MIN_OVERLAP]
    if splits and sum(1 for v in judged for d, _r in v if factor(splits, d) != 1) < MIN_OVERLAP:
        return False                                                            # ninguna fecha común anterior al split: no demuestra nada
    return bool(judged) and all(abs(statistics.median(r for _d, r in v) - 1) <= TOLERANCE
                                and sum(1 for _d, r in v if abs(r - 1) > TOLERANCE) <= MAX_ODD_BARS for v in judged)


def _step_ok(new, day, ratio):
    """La serie nueva cruza la fecha del split sin su escalón. Falso si aún no hay barra a los dos lados."""
    before, after = [d for d in new if d < day], [d for d in new if d >= day]
    return bool(before and after) and _same_scale(new[max(before)], new[min(after)], ratio)


def explain(old, new, splits, tail=()):
    """Los splits que explican por completo el paso de `old` (publicado) a `new`, {fecha: cierre}, o []. `tail`: últimos cierres del minigráfico."""
    if not old or not new or not splits:
        return []
    cands, last = _recent(old, splits)
    days = sorted(new)
    joins = [(a, b) for a, b in zip(days, days[1:]) if a[:4] != b[:4] and _days(a, b) <= MAX_YEAR_GAP_DAYS]
    for i in range(len(cands)):
        if i and cands[i - 1][0] > last:
            break                                                               # uno posterior a lo publicado no puede estar ya aplicado: no se descarta
        used = cands[i:]
        big = [(d, r) for d, r in used if max(r, 1 / r) >= STEP_MIN_RATIO]
        if (_overlap_ok(old, new, used)
                and all(_step_ok(new, d, r) for d, r in big)
                and all(_same_scale(new[a], new[b], r) for _d, r in big for a, b in joins)
                and all(_same_scale(new[d], p, r) for _d, r in used for d, p in zip(reversed(days), reversed(list(tail))))):
            return used
    return []


def pending(old, new, splits):
    """¿Hay un split posterior a lo publicado que la serie nueva todavía no refleja bien? (solo tiene sentido si explain() no lo explica)"""
    if not old or not new or not splits:
        return False
    cands, last = _recent(old, splits)
    fresh = [(d, r) for d, r in cands if d > last]
    # Si el pasado no cambia y la serie cruza la fecha sin escalón, lo publicado ya venía ajustado (Yahoo ajustó antes de la primera barra).
    return bool(fresh) and not (_overlap_ok(old, new, []) and all(_step_ok(new, d, r) for d, r in fresh if max(r, 1 / r) >= STEP_MIN_RATIO))
