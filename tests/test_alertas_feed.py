"""Alertas a Healthchecks: solo condiciones persistentes o cambios de estado (una vez), nunca un fallo suelto repetido."""
from datetime import timedelta

import pytest

import feed_v2 as f2
import sanity_check_v2 as sc
from v2_world import END, NOW, REG, gen, install_world, jl, mk


@pytest.fixture
def world(monkeypatch):
    return install_world(monkeypatch)


def alerts(out, prev=None, now=NOW, registry=REG):
    errors, warnings = sc.check_site(str(out / "v2"), registry, str(prev / "v2") if prev else None, today=now.date())
    assert errors == []
    return [w for w in warnings if isinstance(w, sc.Alert)]


# ---------------------------------------------------------------------------------------------------------------- datos viejos
def _old_alerts(n_old, total=100, age=7, suffix="", status="active"):
    reg = [mk("S%d%s" % (i, suffix if i < n_old else "")) for i in range(total)]
    ctx = sc.Ctx(reg, NOW.date())
    latest = {e["symbol"]: {"as_of": (NOW.date() - timedelta(days=age if i < n_old else 3)).isoformat()} for i, e in enumerate(reg)}
    state = {e["symbol"]: {"status": status} for e in reg[:n_old]}
    sc._health_alerts({"symbols": state}, ctx, latest)
    return [w for w in ctx.warnings if isinstance(w, sc.Alert) and "datos de hace" in w]


def test_datos_viejos_alerta_solo_por_encima_del_2_por_ciento():
    assert _old_alerts(2) == []
    assert len(_old_alerts(3)) == 1
    assert _old_alerts(50, age=6) == []                       # fin de semana largo / Navidad


@pytest.mark.parametrize("suffix", [".SS", ".SZ", ".TW", ".SR"])
def test_datos_viejos_respeta_los_cierres_largos(suffix):
    assert _old_alerts(10, age=12, suffix=suffix) == []
    assert len(_old_alerts(10, age=13, suffix=suffix)) == 1


@pytest.mark.parametrize("status", ["invalid", "delisted"])
def test_datos_viejos_no_cuenta_los_rotos(status):
    assert _old_alerts(10, age=20, status=status) == []


def test_aplazados_se_marcan_stale_y_alertan(world, tmp_path, monkeypatch):
    a, _ = gen(tmp_path, "a")
    assert "stale" not in jl(a, "s/GC=F/latest.json") and alerts(a) == []
    now = NOW + timedelta(days=10)
    world.end = END + timedelta(days=10)
    monkeypatch.setattr(f2.Run, "yahoo_dead", lambda self: self.yahoo_calls >= 8)
    b, run = gen(tmp_path, "b", prev=a, now=now)
    assert "GC=F" in run.problems["deferred"]
    lat = jl(b, "s/GC=F/latest.json")
    assert lat["stale"] is True and lat["stale_since"] == lat["as_of"]
    assert any("datos de hace" in w and "GC=F" in w for w in alerts(b, a, now))


# ---------------------------------------------------------------------------------------------------------------- transición a invalid/delisted
def test_simbolo_roto_alerta_una_sola_vez_y_el_que_va_y_viene_no_repite(world, tmp_path):
    prev, _ = gen(tmp_path, "r0")
    day = 0

    def step(broken, days=1):
        nonlocal prev, day
        day += days
        now = NOW + timedelta(days=day)
        world.end = END + timedelta(days=day)
        world.fail = {"GC=F"} if broken else set()
        out, _run = gen(tmp_path, "r%d" % day, prev=prev, now=now)
        hit = [w for w in alerts(out, prev, now) if "pasan a no válidos" in w]
        prev = out
        return hit, jl(out, "health.json")["symbols"]["GC=F"]["status"]

    def break_it():
        got = [step(True) for _ in range(5)]
        assert got[-1][1] == "invalid" and all(not h for h, _s in got[:-1])
        return got[-1][0]

    first = break_it()
    assert len(first) == 1 and "GC=F" in first[0]
    assert step(True, 8) == ([], "invalid") and step(True, 8) == ([], "invalid")      # reintento semanal que sigue fallando: nada más
    assert step(False, 40) == ([], "active")
    assert break_it()                                             # más de 30 días desde la primera: avería nueva, se avisa
    assert step(False, 8) == ([], "active")
    assert break_it() == []                                       # recae a los pocos días: va y viene, no repite
    assert step(False, 60) == ([], "active")
    assert len(break_it()) == 1
