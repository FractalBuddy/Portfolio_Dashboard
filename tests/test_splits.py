"""scripts/splits.py: las cuentas que deciden si un split explica un cambio de nivel."""
import math
from datetime import date, timedelta

import pytest

import feed_v2 as f2
import feed_v2_common as c
import splits as sp

DAYS = [d.isoformat() for d in (date(2025, 9, 1) + timedelta(days=i) for i in range(300)) if d.weekday() < 5]
D = DAYS[-2]


def pair(ratio, day=D, move=1.0, cut=-2):
    """(publicado hasta antes del split, serie nueva ajustada); `move`: movimiento real del día del split."""
    base = {d: 50 * (1 + 0.1 * math.sin(i / 9)) * (move if d >= day else 1) for i, d in enumerate(DAYS)}
    return {d: v * ratio for d, v in list(base.items())[:cut]}, base


def tail(new):
    return [new[d] for d in DAYS[-5:]]


@pytest.mark.parametrize("ratio", [50.0, 4.0, 1.5, 1.1, 1.05, 0.5, 0.1, 0.001])
def test_split_bien_aplicado_se_explica(ratio):
    old, new = pair(ratio)
    assert sp.explain(old, new, [[D, ratio]], tail(new)) == [[D, ratio]]


def test_ratio_parecido_no_sirve():
    old, new = pair(2.0)
    assert sp.explain(old, new, [[D, 2.1]], tail(new)) == [] and sp.pending(old, new, [[D, 2.1]])


def test_movimiento_real_del_dia_del_split_cabe_y_uno_del_tamano_del_split_no():
    for move, ok in ((0.85, True), (1.15, True), (1.4, False)):
        old, new = pair(1.5, move=move)
        assert bool(sp.explain(old, new, [[D, 1.5]], tail(new))) is ok


def test_hasta_dos_barras_retocadas_por_ano_y_no_mas():
    old, new = pair(4.0)
    days = [d for d in old if d.startswith("2026")]
    for n, ok in ((2, True), (3, False)):
        odd = dict(old, **{d: old[d] * 1.05 for d in days[-n:]})
        assert bool(sp.explain(odd, new, [[D, 4.0]], tail(new))) is ok


def test_dos_splits_uno_ya_publicado():
    first = DAYS[-6]
    old, new = pair(2.0)                                                                 # lo publicado ya lleva el primero
    assert sp.explain(old, new, [[first, 3.0], [D, 2.0]], tail(new)) == [[D, 2.0]]
    raw = {d: v * (3.0 if d < first else 1) for d, v in old.items()}                     # ninguno de los dos
    assert sp.explain(raw, new, [[first, 3.0], [D, 2.0]], tail(new)) == [[first, 3.0], [D, 2.0]]


def test_un_split_posterior_a_lo_publicado_no_se_puede_ignorar():
    old, new = pair(2.0)
    assert sp.explain(old, new, [[DAYS[-2], 3.0], [DAYS[-1], 2.0]], tail(new)) == []


def test_pendiente_solo_si_la_serie_no_lo_refleja():
    old, new = pair(1.0)
    assert not sp.pending(old, new, [[D, 2.0]])                                          # lo publicado ya venía ajustado: sin escalón
    raw = {d: v * (2.0 if d < D else 1) for d, v in new.items()}
    assert sp.pending({d: raw[d] for d in old}, raw, [[D, 2.0]])
    assert not sp.pending(old, new, [["2025-10-01", 2.0]])                                # antiguo


def test_sin_fechas_comunes_o_sin_barra_del_dia_no_hay_explicacion():
    old, new = pair(4.0)
    assert sp.explain(dict(list(old.items())[-2:]), new, [[D, 4.0]], tail(new)) == []
    assert sp.explain(old, {d: v for d, v in new.items() if d < D}, [[D, 4.0]], ()) == []
    assert sp.explain({}, new, [[D, 4.0]]) == [] and sp.explain(old, new, []) == []


def test_un_ratio_dentro_de_la_tolerancia_se_ignora():
    old, new = pair(1.01)
    assert sp.explain(old, new, [[D, 1.01]], tail(new)) == [] and not sp.pending(old, new, [[D, 1.01]])


def test_constantes_comunes():
    assert sp.TOLERANCE == f2.REBASE_TOLERANCE and sp.MIN_OVERLAP == f2.MIN_OVERLAP
    for n in (5, 100, 230, 3000):
        assert sp.limit(n) == c.isolate_limit([{"kind": "yahoo"}] * n)
