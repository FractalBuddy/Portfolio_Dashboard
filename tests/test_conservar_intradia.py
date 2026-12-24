"""Un run en el que un símbolo hot no toca (refrescado hace < 45 min) borraba su s/<SYM>/i.json: carry() copiaba latest.json y el diario, pero no el intradía.
Pasó el 22-12-2026 a las 15:49 UTC: 0 símbolos tocaban y se perdieron los 49 i.json (4393 -> 4344 ficheros). El contrato solo manda quitarlo si el símbolo
FALLA. Se conserva únicamente el de un hot refrescado dentro de su intervalo; nunca uno más viejo (el cliente lo pintaría como la sesión de hoy)."""
from datetime import timedelta

import pytest

import sanity_check_v2 as sc
from v2_world import NOW, REG, exists, gen, install_world, jl, mk, sha

HOT = [e["symbol"] for e in REG if e["kind"] == "yahoo" and e["tier"] == "hot"]
I = "s/%s/i.json"


@pytest.fixture()
def world(monkeypatch):
    return install_world(monkeypatch)


@pytest.fixture()
def prev(world, tmp_path):
    out, _ = gen(tmp_path, "s1")
    assert all(exists(out, I % s) for s in HOT) and len(HOT) == 5
    world.calls.clear()
    return out


def errors(out, prev, registry=REG):
    return sc.check_site(str(out / "v2"), registry, str(prev / "v2"), today=NOW.date())[0]


def files(out):
    return set(jl(out, "manifest.json")["files"])


def test_run_sin_nada_que_refrescar_no_pierde_ningun_fichero(world, prev, tmp_path):
    out, run = gen(tmp_path, "s2", prev=prev, now=NOW + timedelta(minutes=32))         # lo del 22-12: 15:17 -> 15:49
    assert run.stats["due"] == 0 and world.calls == []
    assert files(prev) - files(out) == set()
    assert all(sha(out, I % s) == sha(prev, I % s) for s in HOT)                       # byte a byte: mismas horas, nada que parezca más nuevo
    assert all((I % s) in jl(out, "s/%s/manifest.json" % s)["files"] for s in HOT)
    assert errors(out, prev) == []


def test_dos_runs_seguidos_sin_refrescar_tambien_lo_conservan(world, prev, tmp_path):
    a, _ = gen(tmp_path, "s2", prev=prev, now=NOW + timedelta(minutes=15))
    b, _ = gen(tmp_path, "s3", prev=a, now=NOW + timedelta(minutes=40))
    assert all(sha(b, I % s) == sha(prev, I % s) for s in HOT)


# ------------------------------------------------------------------ controles negativos: nunca un intradía caducado
def test_control_negativo_si_el_simbolo_falla_no_se_arrastra(world, prev, tmp_path):
    world.fail.add("AAPL")
    out, _ = gen(tmp_path, "s2", prev=prev, now=NOW + timedelta(hours=1))
    assert not exists(out, I % "AAPL") and exists(out, "s/AAPL/latest.json") and exists(out, I % "^GSPC")


def test_control_negativo_aplazado_con_yahoo_limitando_no_se_arrastra(world, prev, tmp_path):
    world.stop_after = 0
    out, run = gen(tmp_path, "s2", prev=prev, now=NOW + timedelta(hours=1))
    assert run.stats["deferred"] >= 1 and not any(exists(out, I % s) for s in HOT)


def test_control_negativo_si_se_refresca_y_yahoo_no_da_intradia_no_vuelve_el_viejo(world, prev, tmp_path, monkeypatch):
    import fetch_market_data as fm
    monkeypatch.setattr(fm, "fetch_intraday_history", lambda sym: [])
    out, run = gen(tmp_path, "s2", prev=prev, now=NOW + timedelta(hours=1))
    assert run.stats["updated"] >= 5 and not any(exists(out, I % s) for s in HOT)


@pytest.mark.parametrize("change", [{"status": "dormant"}, {"tier": "warm"}, {"unit": "subunit", "currency": "GBp"}], ids=["dormant", "warm", "divisa"])
def test_control_negativo_pausado_ya_no_hot_o_con_otra_divisa(world, prev, tmp_path, change):
    reg = [dict(e, **change) if e["symbol"] == "AAPL" else e for e in REG]
    hours = 20 if change.get("status") else 0.5                                      # pausado: al día siguiente ya no puede quedar el de ayer
    out, _ = gen(tmp_path, "s2", prev=prev, now=NOW + timedelta(hours=hours), registry=reg)
    assert not exists(out, I % "AAPL")


def test_warm_nunca_lleva_intradia(world, tmp_path):
    out, _ = gen(tmp_path, "s1", registry=[mk("EIMI.L", tier="warm")] + REG[:2])
    assert not exists(out, I % "EIMI.L")
