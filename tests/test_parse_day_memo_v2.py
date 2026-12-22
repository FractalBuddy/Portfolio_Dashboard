"""ESCALA_V2, bloque 2: parse_day memorizado en feed_v2. Exigido: el sitio publicado es idéntico byte a byte con y sin la optimización (con el reloj del
run fijado: health.json.run.duration_s es el tiempo real del run y cambia de una ejecución a otra con o sin ella). Ninguna petición real (v2_world)."""
import os
import time
from datetime import date, timedelta

import pytest

import feed_v2 as f2
from v2_world import NOW, gen, install_world


class _FixedClock:
    """El módulo time de feed_v2 con monotonic() fijo: duration_s = 0 en los dos sitios."""
    def __getattr__(self, k):
        return getattr(time, k)

    @staticmethod
    def monotonic():
        return 1000.0


def _tree(d):
    out = {}
    for root, _dirs, files in os.walk(d):
        for n in files:
            p = os.path.join(root, n)
            out[os.path.relpath(p, d)] = open(p, "rb").read()
    return out


def _two_runs(tmp_path, monkeypatch, name, parse):
    monkeypatch.setattr(f2, "parse_day", parse)
    monkeypatch.setattr(f2, "time", _FixedClock())
    w = install_world(monkeypatch)
    a, _ = gen(tmp_path, name + "_1")
    w.end = w.end + timedelta(days=3)                       # el run siguiente: barras nuevas, años cerrados copiados del anterior
    b, _ = gen(tmp_path, name + "_2", prev=a, now=NOW + timedelta(days=3))
    return _tree(a), _tree(b)


@pytest.mark.parametrize("value", ["2026-10-26", "2026-10-26T12:00:00Z", "2024-02-29", "2026-02-30", "26-10-2026", "", None, 20261026, "2026-1-5",
                                   "0001-01-01", "9999-12-31", "2026-10-26 extra", " 2026-10-26", date(2026, 1, 2)])
def test_misma_respuesta_que_sin_memoria(value):
    assert f2.parse_day(value) == f2._parse_day_uncached(value)
    assert f2.parse_day(value) == f2.parse_day(value)                      # la segunda vez sale de la memoria


def test_la_memoria_esta_acotada():
    assert f2._parse_day_key.cache_info().maxsize == 1 << 16


def test_sitio_identico_byte_a_byte_con_y_sin_la_optimizacion(tmp_path, monkeypatch):
    f2._parse_day_key.cache_clear()
    memo = _two_runs(tmp_path, monkeypatch, "memo", f2.parse_day)
    assert f2._parse_day_key.cache_info().hits > 0                        # la optimización se ha usado de verdad
    plain = _two_runs(tmp_path, monkeypatch, "plain", f2._parse_day_uncached)
    for a, b in zip(memo, plain):
        assert len(a) > 20 and sorted(a) == sorted(b)
        for rel in a:
            assert a[rel] == b[rel], rel


def test_control_negativo_la_comparacion_detecta_un_cambio(tmp_path, monkeypatch):
    """Con un parse_day que se equivoca en un día el sitio cambia: la comparación de arriba no pasaría por casualidad."""
    def off_by_one(s):
        d = f2._parse_day_uncached(s)
        return d + timedelta(days=1) if d and d.weekday() == 0 else d
    good = _two_runs(tmp_path, monkeypatch, "good", f2._parse_day_uncached)
    bad = _two_runs(tmp_path, monkeypatch, "bad", off_by_one)
    assert any(good[1].get(rel) != data for rel, data in bad[1].items())
