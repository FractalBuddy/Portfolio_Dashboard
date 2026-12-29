"""Alertas a Healthchecks: solo condiciones persistentes o cambios de estado (una vez), nunca un fallo suelto repetido."""
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

import feed_v2 as f2
import feed_v2_common as c
import sanity_check_v2 as sc
from v2_world import END, NOW, REG, gen, install_world, jl, mk

ROOT = Path(__file__).resolve().parents[1]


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


# ---------------------------------------------------------------------------------------------------------------- cripto y macro
def test_cripto_caida_alerta_a_partir_de_2_dias_y_si_desaparece(world, tmp_path, monkeypatch):
    prev, _ = gen(tmp_path, "c0")

    def down(params, tries=3):
        raise OSError("boom")
    monkeypatch.setattr(f2.fm, "_cg_markets", down)
    for days, want in ((1, False), (2, False), (3, True), (9, True)):
        now = NOW + timedelta(days=days)
        world.end = END + timedelta(days=days)
        out, _ = gen(tmp_path, "c%d" % days, prev=prev, now=now)
        assert any("crypto/latest.json" in w for w in alerts(out, prev, now)) is want, days
        prev = out


def _macro(rates_since=None, cpi=None):
    ctx = sc.Ctx(REG, NOW.date())
    rates = [{"series": "DGS10", "stale": True, "stale_since": rates_since}] if rates_since else [{"series": "DGS10"}]
    sc._macro_alerts({"rates": rates, "cpi_meta": cpi or {"stale": False}}, ctx)
    return [w for w in ctx.warnings if isinstance(w, sc.Alert)]


def _ago(n):
    return (NOW.date() - timedelta(days=n)).isoformat()


def test_macro_solo_alerta_tras_7_dias_sin_refrescar():
    assert _macro() == [] and _macro(_ago(7)) == []
    assert "DGS10" in _macro(_ago(8))[0]
    assert _macro(cpi={"stale": False, "last_date": _ago(80)}) == []               # IPC mensual con su retraso normal
    assert _macro(cpi={"stale": True, "last_date": _ago(80), "stale_since": _ago(3)}) == []
    assert "IPC" in _macro(cpi={"stale": True, "last_date": _ago(80), "stale_since": _ago(8)})[0]
    assert "IPC" in _macro(cpi={"stale": True, "last_date": _ago(120)})[0]         # serie parada
    assert _macro(cpi={"stale": True, "last_date": None}) == []                    # sin clave de FRED: sección vacía a propósito


# ---------------------------------------------------------------------------------------------------------------- solo se publica site/v2
@pytest.mark.parametrize("extra,ok", [(None, True), ("index.html", False), (".oculto", False), ("v1/data.json", False), ("link", False), ("v2_is_link", False)])
def test_publish_falla_si_site_lleva_algo_mas_que_v2(tmp_path, extra, ok):
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "publish-feed-v2.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["publish"]["steps"]
    names = [s.get("name") for s in steps]
    i = names.index("Refuse anything outside site/v2")
    assert i < names.index("Add .nojekyll") < names.index("Upload Pages artifact")
    assert not steps[i].get("if") and not steps[i].get("continue-on-error")
    site = tmp_path / "site"
    if extra == "v2_is_link":
        (tmp_path / "otro").mkdir()
        site.mkdir()
        (site / "v2").symlink_to(tmp_path / "otro")
    else:
        (site / "v2").mkdir(parents=True)
        if extra == "link":
            (site / "x").symlink_to(tmp_path)
        elif extra:
            (site / extra).parent.mkdir(exist_ok=True)
            (site / extra).write_text("x")
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", steps[i]["run"]], cwd=tmp_path, capture_output=True, text=True)
    assert (r.returncode == 0) is ok, r.stdout + r.stderr


# ---------------------------------------------------------------------------------------------------------------- tope de health.json
def test_health_json_con_muchas_barras_sin_cierre_no_pasa_de_su_tope(tmp_path):
    n = c.MAX_REGISTRY_SYMBOLS
    reg = [mk("SYM%04d.XX" % i) for i in range(n)]
    run = f2.Run(reg, str(tmp_path / "v2"), None, now=NOW)
    days = ["2026-10-19", "2026-10-20", "2026-10-21"]
    run.state = {e["symbol"]: {"status": "active", "fail_streak": 0, "tier": "warm", "last_ok": "2026-10-26T12:00:00Z", "last_try": "2026-10-26T12:00:00Z",
                               "dropped": days, "dropped_why": {d: "close_missing" for d in days}} for e in reg}
    assert len(c.dumps({"symbols": run.state})) > c.MAX_BYTES["health"]          # con motivos no cabría
    run.build_health(1.0, {})
    h = jl(tmp_path, "health.json")
    assert (tmp_path / "v2" / "health.json").stat().st_size <= c.MAX_BYTES["health"]
    st = h["symbols"]["SYM0000.XX"]
    assert st["dropped"] == days and "dropped_why" not in st
    assert h["problems"]["dropped_bars"]["SYM0000.XX"]["reasons"] == {d: "close_missing" for d in days}
    assert sc.HEALTH_SPEC(h, sc.Ctx(reg, NOW.date())) is None
