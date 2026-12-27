"""Picos de divisas: un 5 % que se deshace al día siguiente es un tick roto."""
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import feed_v2 as f  # noqa: E402
import feed_v2_common as c  # noqa: E402
from v2_world import NOW, gen, jl  # noqa: E402


def test_umbral_de_divisas_y_de_acciones():
    pico = [18.75, 18.76, 15.43, 18.73, 18.70]
    assert c.spike_indices(pico, fx=True) == [2]
    assert c.spike_indices(pico) == []                              # en acciones un -18 % puede ser real


def test_en_divisas_no_se_borra_un_movimiento_que_se_mantiene_ni_uno_pequeno():
    assert c.spike_indices([1.0, 1.0, 1.12, 1.12, 1.11], fx=True) == []       # salto que se queda
    assert c.spike_indices([1.0, 1.04, 1.0], fx=True) == []                    # por debajo del 5 %
    assert c.spike_indices([1.0, 1.10, 1.05], fx=True) == []                   # se deshace solo a medias
    assert c.spike_indices([1.0, 1.0, 1.2], fx=True) == []                     # el último no se puede juzgar


def test_solo_los_pares_son_divisas():
    assert c.is_fx("EURGBP=X") and not c.is_fx("CC=F") and not c.is_fx("^VIX")


def _bar(d, v):
    return {"d": d, "o": v, "h": v, "l": v, "c": v, "v": 0}


def test_limpieza_de_anos_cerrados_con_vecinos_de_otro_ano():
    years = {2024: [_bar("2024-12-30", 18.0), _bar("2024-12-31", 15.0)], 2025: [_bar("2025-01-02", 18.1), _bar("2025-01-03", 18.0)],
             2023: [_bar("2023-05-02", 18.0), _bar("2023-05-03", 18.0)]}
    run = f.Run.__new__(f.Run)
    run.today = date(2026, 12, 27)
    run.read_prev = lambda rel: {k: [b[k] for b in years[int(rel[-9:-5])]] for k in "dohlcv"}
    out = run.scrub_closed_years("USDZAR=X", [2023, 2024, 2025], [_bar("2026-01-02", 18.0), _bar("2026-01-05", 18.0)])
    assert list(out) == [2024] and [b["d"] for b in out[2024]] == ["2024-12-30"]


def test_un_pico_publicado_en_un_ano_cerrado_solo_se_limpia_con_allow_regression(world, tmp_path):
    out1, _ = gen(tmp_path, "s1")
    path = out1 / "v2" / "s" / "EURUSD=X" / "d" / "2021.json"
    if not path.exists():
        path = out1 / "s" / "EURUSD=X" / "d" / "2021.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    day = doc["d"][50]
    for k in "ohlc":
        doc[k][50] *= 0.85
    path.write_text(json.dumps(doc), encoding="utf-8")
    later = NOW + timedelta(days=1)
    out2, _ = gen(tmp_path, "s2", prev=out1, now=later, force_all=True)
    assert day in jl(out2, "s/EURUSD=X/d/2021.json")["d"]                      # run normal: el año cerrado no se toca
    out3, _ = gen(tmp_path, "s3", prev=out2, now=later + timedelta(days=1), force_all=True, allow_regression=True)
    fixed = jl(out3, "s/EURUSD=X/d/2021.json")
    assert day not in fixed["d"] and len(fixed["d"]) == len(doc["d"]) - 1
    assert jl(out3, "s/EURUSD=X/latest.json")["s"] == "EURUSD=X"
