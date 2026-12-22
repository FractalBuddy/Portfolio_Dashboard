"""Refresco warm escalonado (DISENO_ESCALA_V2 § 4.1): apagado por defecto (sitio idéntico byte a byte) y, encendido, reparte los warm en los runs del día sin
tocar hot, cold, altas ni reintentos, y sin que un warm envejezca de más. Sin red."""
import types
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest

import feed_v2 as f2
import feed_v2_common as c
import sanity_check_v2 as sc
from bench_escala_v2 import make_registry_real
from test_index_health_trozos import tree
from v2_world import NOW, gen, jl, mk

H = timedelta(hours=1)
WREG = [mk("HOT1"), mk("COLD1", tier="cold")] + [mk("W%02d" % i, tier="warm") for i in range(16)]      # cupo: ceil(16 / 8) = 2


@pytest.fixture(autouse=True)
def _sin_variable(monkeypatch):
    monkeypatch.delenv("FEED_WARM_STAGGER", raising=False)


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setenv("FEED_WARM_STAGGER", "true")


def asked(world):
    """Símbolos pedidos (diario) desde la última vez, en orden."""
    out = [s for s, _p, i in world.calls if i == "1d"]
    world.calls.clear()
    return out


# ------------------------------------------------------------------ apagado
def test_apagado_por_defecto():
    assert f2.WARM_STAGGER is False and f2.warm_stagger_on() is False


@pytest.mark.parametrize("v,want", [("", False), ("true", True), (" TRUE ", True), ("false", False), ("1", False), ("si", False)])
def test_la_variable(monkeypatch, v, want):
    monkeypatch.setenv("FEED_WARM_STAGGER", v)
    assert f2.warm_stagger_on() is want
    monkeypatch.setattr(f2, "WARM_STAGGER", True)
    assert f2.warm_stagger_on() is (v.strip().lower() != "false")


@pytest.mark.parametrize("value", [None, "", "false"])
def test_apagado_el_sitio_es_identico_byte_a_byte_y_no_se_llama_al_escalonado(world, tmp_path, monkeypatch, value):
    """Tres runs seguidos (alta, a la hora y al día siguiente, con un fallo) con el código de siempre y con el interruptor apagado."""
    monkeypatch.setattr(f2, "time", types.SimpleNamespace(monotonic=lambda: 0.0))
    world.fail = {"W03"}

    def tres(tag):
        prev, trees = None, []
        for k, dt in enumerate((0 * H, 1 * H, 24 * H)):
            prev, _ = gen(tmp_path, "%s%d" % (tag, k), prev=prev, now=NOW + dt, registry=WREG)
            trees.append(tree(prev))
        return trees, asked(world)
    with monkeypatch.context() as m:
        m.setattr(f2, "warm_stagger_on", lambda: False)                         # el camino de siempre, sin mirar constante ni variable
        ref = tres("ref")
    if value is not None:
        monkeypatch.setenv("FEED_WARM_STAGGER", value)
    monkeypatch.setattr(f2.Run, "stagger_warm", lambda self, due: pytest.fail("no se debe llamar"))
    assert tres("off") == ref


def test_control_encendido_si_cambia_el_sitio(world, tmp_path, monkeypatch):
    a, _ = gen(tmp_path, "a", registry=WREG)
    b, _ = gen(tmp_path, "b", prev=a, now=NOW + 24 * H, registry=WREG)
    monkeypatch.setenv("FEED_WARM_STAGGER", "true")
    d, _ = gen(tmp_path, "d", prev=a, now=NOW + 24 * H, registry=WREG)
    assert tree(b) != tree(d)


# ------------------------------------------------------------------ encendido
def test_el_alta_no_se_escalona(world, tmp_path, on):
    gen(tmp_path, "a", registry=WREG)
    assert set(asked(world)) == {e["symbol"] for e in WREG}


def test_reparte_los_warm_en_8_runs_y_cada_uno_una_vez(world, tmp_path, on):
    prev, _ = gen(tmp_path, "a", registry=WREG)
    asked(world)
    seen = []
    for k in range(9):
        prev, run = gen(tmp_path, "r%d" % k, prev=prev, now=NOW + 24 * H + k * H, registry=WREG)
        got = asked(world)
        assert got[0] == "HOT1"                                                 # hot, en cada run
        warm = [s for s in got if s.startswith("W")]
        assert len(warm) == (2 if k < 8 else 0)
        h = jl(prev, "health.json")
        assert h["counts"]["deferred"] == 0 and h["problems"]["deferred"] == [] and h["counts"]["due"] == 1 + len(warm)
        assert h["counts"]["published"] == len(WREG)                            # los que esperan conservan lo publicado, sin `stale`
        assert not any(jl(prev, c.latest_path(e["symbol"])).get("stale") for e in WREG)
        assert sc.check_site(str(prev / "v2"), WREG, None, today=date(2026, 10, 27))[0] == []
        seen += warm
    assert seen == ["W%02d" % i for i in range(16)]                             # a igualdad de antigüedad, el orden del registro


def test_uno_que_falla_no_acapara_el_cupo(world, tmp_path, on):
    prev, _ = gen(tmp_path, "a", registry=WREG)
    asked(world)
    world.fail = {"W00", "W01"}
    seen = []
    for k in range(8):
        prev, _ = gen(tmp_path, "r%d" % k, prev=prev, now=NOW + 24 * H + k * H, registry=WREG)
        seen += [s for s in asked(world) if s.startswith("W")]
    assert set(seen) == {"W%02d" % i for i in range(16)}


def state_run(tmp_path, reg, ages, now=NOW, statuses=None):
    """Run sin sitio, con el estado puesto a mano: `ages` = símbolo -> horas desde last_ok (None = nunca)."""
    run = f2.Run(reg, str(tmp_path), None, now)
    run.prev_state = {s: dict({"status": (statuses or {}).get(s, "active"), "fail_streak": 0}, **({} if h is None else {
        "last_ok": f2.iso_z(now - h * H), "last_try": f2.iso_z(now - h * H)})) for s, h in ages.items()}
    return run


def test_los_muy_antiguos_entran_sin_cupo_y_lo_gastan(tmp_path):
    ages = {e["symbol"]: 30 for e in WREG}
    ages.update(W05=97, W06=200, W07=120, W08=96)
    run = state_run(tmp_path, WREG, ages)
    assert [e["symbol"] for e in run.stagger_warm(WREG)] == ["HOT1", "COLD1", "W05", "W06", "W07"]
    ages.update(W06=30, W07=30)
    assert [e["symbol"] for e in state_run(tmp_path, WREG, ages).stagger_warm(WREG)] == ["HOT1", "COLD1", "W05", "W08"]      # queda 1 de cupo: el más antiguo


def test_altas_y_reintentos_semanales_no_gastan_cupo(tmp_path):
    ages = {e["symbol"]: 30 for e in WREG}
    ages.update(W10=None, W11=300)
    run = state_run(tmp_path, WREG, ages, statuses={"W11": "invalid"})
    assert [e["symbol"] for e in run.stagger_warm(WREG)] == ["HOT1", "COLD1", "W00", "W01", "W10", "W11"]


def test_force_all_no_se_escalona(world, tmp_path, on):
    a, _ = gen(tmp_path, "a", registry=WREG)
    asked(world)
    gen(tmp_path, "b", prev=a, now=NOW + H, registry=WREG, force_all=True)
    assert set(asked(world)) == {e["symbol"] for e in WREG}


def simulate(tmp_path, n, hours, days, monkeypatch, stagger):
    """Solo la decisión de qué toca (sin red ni sitio): registro real de n filas, runs L-V a esas horas UTC. -> (warm por run tras la 1.ª semana, edad máxima)."""
    monkeypatch.setenv("FEED_WARM_STAGGER", "true" if stagger else "false")
    reg = [e for e in make_registry_real(n) if e["kind"] == "yahoo" and e["tier"] == "warm" and e["status"] == "active"]
    t0 = datetime(2026, 10, 26, tzinfo=timezone.utc)
    state = {e["symbol"]: {"status": "active", "last_ok": f2.iso_z(t0), "last_try": f2.iso_z(t0)} for e in reg}
    loads, worst = [], timedelta(0)
    for d in range(days):
        if (t0 + timedelta(days=d)).weekday() > 4:
            continue
        for h in hours:
            now = t0 + timedelta(days=d, hours=h)
            run = f2.Run(reg, str(tmp_path), None, now)
            run.prev_state = state
            got = []
            run.update_symbol = lambda e: got.append(e["symbol"]) or ("ok", "")
            run.carry = lambda e, failed: True
            run.run_symbols()
            state = {s: dict(state[s], **run.state[s]) for s in state}
            if d >= 7:
                loads.append(len(got))
                worst = max([worst] + [now - f2.parse_z(v["last_ok"]) for v in state.values()])
    return len(reg), Counter(loads), max(loads), worst


@pytest.mark.parametrize("n", [358, 1000, 2000])
def test_simulacion_de_tres_semanas(tmp_path, monkeypatch, n):
    session = range(13, 21)                                                     # 8 runs al día
    total, _c, peak_off, _w = simulate(tmp_path, n, session, 21, monkeypatch, False)
    assert peak_off == total                                                    # hoy: todos los warm en el mismo run
    total, _c, peak, worst = simulate(tmp_path, n, session, 21, monkeypatch, True)
    assert peak == -(-total // 8) and worst <= 73 * H                          # el fin de semana; entre semana, 24 h
    _t, _c, peak3, worst3 = simulate(tmp_path, n, (7, 14, 20), 21, monkeypatch, True)      # 3 runs al día (lo observado antes del disparador externo)
    assert worst3 <= 120 * H                                                    # nunca pasa de lo que admite el validador (6 días)
    print("SIM n=%d warm=%d | apagado: pico %d | 8/día: pico %d, edad máx. %s | 3/día: pico %d, edad máx. %s" % (n, total, peak_off, peak, worst, peak3, worst3))
