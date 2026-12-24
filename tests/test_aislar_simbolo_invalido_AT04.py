"""AT-04 (auditoría técnica 23-12): un solo símbolo con un dato inválido dejaba sin publicar TODO el feed v2 (19-12-2026, `s/BRK-B/p.json: profile: pb`).
Ahora el generador pasa a cada símbolo las MISMAS reglas que el job `publish`: el inválido vuelve a lo publicado antes (o se omite), queda en health.json
(`counts.isolated`, `problems.invalid_files`) y el resto se publica. Por encima de c.isolate_limit no se aparta nada y el validador sigue bloqueando."""
import json
import os
from datetime import date, timedelta

import pytest

import feed_v2 as f2
import feed_v2_common as c
import profile_v2 as pf
import sanity_check_v2 as sc
from test_impl2_profiles import INFO
from v2_world import END, NOW, REG, exists, gen, install_world, jl, sha

LATER = NOW + timedelta(days=1)
NEXT = END + timedelta(days=3)                       # lunes: el segundo run trae una barra nueva
DAY = "s/%s/d/2026.json"


@pytest.fixture()
def world(monkeypatch):
    w = install_world(monkeypatch)
    w.infos = {"AAPL": dict(INFO)}
    return w


@pytest.fixture()
def prev(world, tmp_path):
    out, _ = gen(tmp_path, "prev")
    assert errors(out) == []
    world.end = NEXT
    return out


def errors(out, prev=None, registry=REG):
    return sc.check_site(str(out / "v2"), registry, str(prev / "v2") if prev else None, today=LATER.date())[0]


def warnings(out, prev):
    return sc.check_site(str(out / "v2"), REG, str(prev / "v2"), today=LATER.date())[1]


def break_latest(monkeypatch, *syms, **fields):
    orig = f2.Run.make_latest
    monkeypatch.setattr(f2.Run, "make_latest", lambda self, e, bars: dict(orig(self, e, bars), **(fields if e["symbol"] in syms else {})))


def break_daily(monkeypatch, *syms):
    orig = f2.year_doc

    def bad(sym, entry, year, bars):
        doc = orig(sym, entry, year, bars)
        if sym in syms and year == 2026:
            doc["v"][-1] = -5
        return doc
    monkeypatch.setattr(f2, "year_doc", bad)


def test_latest_invalido_conserva_el_anterior_marcado_stale_y_el_resto_se_publica(world, prev, tmp_path, monkeypatch):
    break_latest(monkeypatch, "AAPL", volume_ratio=-1.0)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert errors(out, prev) == []
    old, new = jl(prev, "s/AAPL/latest.json"), jl(out, "s/AAPL/latest.json")
    assert new == dict(old, stale=True, stale_since=old["as_of"])                    # tal cual lo publicado: ningún dato corregido ni nuevo
    assert sha(out, DAY % "AAPL") == sha(prev, DAY % "AAPL")                           # y el diario, el mismo (precio e histórico no se mezclan)
    assert not exists(out, "s/AAPL/i.json")
    assert jl(out, "s/GC=F/latest.json")["as_of"] == NEXT.isoformat()                  # los demás sí avanzan
    h, hp = jl(out, "health.json"), jl(prev, "health.json")
    assert h["counts"]["isolated"] == 1 and h["problems"]["invalid_files"] == {"s/AAPL/latest.json": "restored"}
    assert h["problems"]["failed"] == {"AAPL": "parse"} and h["counts"]["failed"] == 1 and h["counts"]["carried_stale"] == 1
    assert h["counts"]["updated"] == h["counts"]["due"] - 1
    st = h["symbols"]["AAPL"]
    assert st["last_ok"] == hp["symbols"]["AAPL"]["last_ok"] and st["last_try"] == h["generated_at"] and st["fail_streak"] == 1 and st["status"] == "active"
    assert jl(out, "health-root.json")["problems"] == h["problems"]
    assert any("apartados por datos inválidos" in w and "s/AAPL/latest.json" in w for w in warnings(out, prev))


def test_diario_invalido_repone_el_simbolo_entero(world, prev, tmp_path, monkeypatch):
    break_daily(monkeypatch, "GC=F")
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert errors(out, prev) == []
    assert sha(out, DAY % "GC=F") == sha(prev, DAY % "GC=F") and jl(out, "s/GC=F/latest.json")["stale"] is True
    assert jl(out, "health.json")["problems"]["invalid_files"] == {DAY % "GC=F": "restored"}


def test_simbolo_nuevo_invalido_se_excluye_y_le_vuelve_a_tocar(world, tmp_path, monkeypatch):
    break_latest(monkeypatch, "AAPL", volume_ratio=-1.0)
    out, _ = gen(tmp_path, "new", now=LATER)
    assert errors(out) == []
    assert not exists(out, "s/AAPL/latest.json") and not exists(out, DAY % "AAPL")
    h = jl(out, "health.json")
    assert h["problems"]["invalid_files"] == {"s/AAPL/latest.json": "excluded"} and "last_ok" not in h["symbols"]["AAPL"]
    assert next(r for r in jl(out, "index.json")["symbols"] if r["s"] == "AAPL")["as_of"] is None
    monkeypatch.undo()
    install_world(monkeypatch)
    out2, _ = gen(tmp_path, "new2", prev=out, now=LATER + timedelta(hours=1))
    assert exists(out2, "s/AAPL/latest.json") and "isolated" not in jl(out2, "health.json")["counts"]


def test_si_lo_anterior_tampoco_valida_se_excluye(world, prev, tmp_path, monkeypatch):
    p = prev / "v2" / "s" / "AAPL" / "latest.json"
    p.write_text(json.dumps(dict(json.loads(p.read_text()), volume_ratio=-2.0)))
    break_latest(monkeypatch, "AAPL", volume_ratio=-1.0)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert errors(out) == [] and not exists(out, "s/AAPL/latest.json")
    h = jl(out, "health.json")
    assert h["problems"]["invalid_files"] == {"s/AAPL/latest.json": "excluded"} and h["counts"]["carried_stale"] == 0


def test_un_tipo_de_cambio_invalido_no_llega_a_macro(world, prev, tmp_path, monkeypatch):
    before = jl(prev, "macro.json")["fx_usd"]
    break_latest(monkeypatch, "EURUSD=X", price=9000.0)                              # entraría en fx_usd (1e-4 < x < 1e4) pero no es el último cierre
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert errors(out, prev) == [] and "EUR" in before
    assert "EUR" not in jl(out, "macro.json")["fx_usd"]                              # un cambio `stale` no se publica en macro (regla de siempre)


def bad_profile(world, monkeypatch):
    """El caso real del 19-12: Yahoo da priceToBook 0,004, el redondeo de v1 lo deja en 0.0 (sin el hotfix #33, que lo quita antes)."""
    orig = pf.build_doc

    def build(*a):
        doc = orig(*a)
        return dict(doc, profile=dict(doc["profile"], pb=0.0)) if doc else doc
    monkeypatch.setattr(pf, "build_doc", build)


def test_perfil_invalido_del_19_12_repone_solo_ese_fichero(world, prev, tmp_path, monkeypatch):
    bad_profile(world, monkeypatch)
    later = NOW + timedelta(days=8)                                                  # le toca otra vez (cadencia semanal)
    world.end = date(2026, 11, 2)
    out, _ = gen(tmp_path, "new", prev=prev, now=later)
    assert sc.check_site(str(out / "v2"), REG, str(prev / "v2"), today=later.date())[0] == []
    assert sha(out, "s/AAPL/p.json") == sha(prev, "s/AAPL/p.json")
    assert jl(out, "s/AAPL/latest.json")["as_of"] == "2026-11-02" and "stale" not in jl(out, "s/AAPL/latest.json")     # el precio no se toca
    h = jl(out, "health.json")
    assert h["problems"]["invalid_files"] == {"s/AAPL/p.json": "restored"} and h["problems"]["failed"] == {} and h["counts"]["isolated"] == 1


def test_perfil_invalido_sin_anterior_se_omite(world, tmp_path, monkeypatch):
    bad_profile(world, monkeypatch)
    out, _ = gen(tmp_path, "new", now=LATER)
    assert errors(out) == [] and not exists(out, "s/AAPL/p.json") and exists(out, "s/AAPL/latest.json")
    assert jl(out, "health.json")["problems"]["invalid_files"] == {"s/AAPL/p.json": "excluded"}


def test_intradia_invalido_se_omite_sin_tocar_el_precio(world, prev, tmp_path, monkeypatch):
    orig = f2.Run.emit
    monkeypatch.setattr(f2.Run, "emit", lambda self, rel, o: orig(self, rel, dict(o, tz="??") if rel == "s/AAPL/i.json" else o))
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert errors(out, prev) == [] and not exists(out, "s/AAPL/i.json") and jl(out, "s/AAPL/latest.json")["as_of"] == NEXT.isoformat()


def test_historial_cripto_invalido_repone_el_anterior(world, prev, tmp_path, monkeypatch):
    orig, rel = f2.Run.emit, "crypto/h/ethereum.json"
    monkeypatch.setattr(f2.Run, "emit", lambda self, r, o: orig(self, r, dict(o, as_of="2020-01-01") if r == rel else o))
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert errors(out, prev) == [] and sha(out, rel) == sha(prev, rel)
    assert jl(out, "health.json")["problems"]["invalid_files"] == {rel: "restored"}


# ------------------------------------------------------------------ controles negativos: lo generalizado y lo no aislable siguen bloqueando
def test_control_negativo_por_encima_del_tope_no_se_aparta_nada_y_bloquea(world, prev, tmp_path, monkeypatch, capsys):
    assert c.isolate_limit(REG) == 2
    break_latest(monkeypatch, "AAPL", "GC=F", "^GSPC", volume_ratio=-1.0)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    errs = errors(out, prev)
    assert len([e for e in errs if "volume_ratio" in e]) == 3
    assert "isolated" not in jl(out, "health.json")["counts"] and "fallo generalizado" in capsys.readouterr().err


def test_justo_en_el_tope_se_publica(world, prev, tmp_path, monkeypatch):
    break_latest(monkeypatch, "AAPL", "GC=F", volume_ratio=-1.0)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert errors(out, prev) == [] and jl(out, "health.json")["counts"]["isolated"] == 2


def test_control_negativo_el_tope_suma_precios_perfiles_e_historial_cripto(world, prev, tmp_path, monkeypatch):
    break_latest(monkeypatch, "GC=F", "^GSPC", volume_ratio=-1.0)
    orig, rel = f2.Run.emit, "crypto/h/ethereum.json"
    monkeypatch.setattr(f2.Run, "emit", lambda self, r, o: orig(self, r, dict(o, as_of="2020-01-01") if r == rel else o))
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert any(rel in e for e in errors(out, prev))


def test_control_negativo_un_fichero_global_invalido_sigue_bloqueando(world, prev, tmp_path, monkeypatch):
    orig = f2.Run.emit
    monkeypatch.setattr(f2.Run, "emit", lambda self, r, o: orig(self, r, dict(o, currency="EUR") if r == "crypto/latest.json" else o))
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert any(e.startswith("crypto/latest.json") for e in errors(out, prev))


def test_control_negativo_el_validador_no_se_ha_relajado(world, prev):
    p = prev / "v2" / "s" / "AAPL" / "latest.json"
    p.write_text(json.dumps(dict(json.loads(p.read_text()), volume_ratio=-1.0)))
    assert any("s/AAPL/latest.json: volume_ratio" in e for e in errors(prev))


@pytest.mark.parametrize("n,blocks", [(2, False), (3, True)])
def test_el_validador_exige_el_tope_por_su_cuenta(n, blocks):
    ctx = sc.Ctx(REG, LATER.date())
    sc._check_health({"symbols": {}, "counts": {"isolated": n}}, ctx)
    assert bool(ctx.errors) is blocks


def test_sin_invalidos_health_es_el_de_siempre(world, prev):
    h = jl(prev, "health.json")
    assert "isolated" not in h["counts"] and "invalid_files" not in h["problems"]


def test_tope_con_el_registro_real():
    reg, _ = c.load_registry_doc(os.path.join(os.path.dirname(__file__), "..", "registry.json"))
    n = sum(1 for e in reg if e["kind"] == "yahoo")
    assert c.isolate_limit(reg) == max(2, int(0.03 * n)) < 0.05 * n
