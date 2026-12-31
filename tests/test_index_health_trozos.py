"""index.json y health.json por trozos (aditivo): los enteros no cambian, los trozos dicen lo mismo, el validador lo exige, la descarga los trae y el camino a
1.300-2.000 símbolos (sin el entero cuando no cabe) funciona de punta a punta. Sin red."""
import json
import os
import shutil
from collections import Counter
from datetime import timedelta

import pytest

import feed_v2 as f2
import feed_v2_common as c
import sanity_check_v2 as sc
import site_download as sd
from bench_escala_v2 import make_registry_real
from test_limites_escala_v2 import _getter
from test_sanity_check_v2 import load, pack, save
from v2_world import NOW, REG, exists, gen, jl

NEW = {"index-root.json", "index/000.json", "health-root.json", "health/000.json"}


def join(base, name):
    root = jl(base, c.split_root_path(name))
    return c.join_split(name, root, [jl(base, s["path"]) for s in root["shards"]])


def errs(site, reg=REG, **kw):
    return sc.check_site(str(site), reg, None, today=kw.pop("today", NOW.date()), **kw)[0]


def tree(base):
    out = {}
    for r, _d, ns in os.walk(os.path.join(base, "v2")):
        for n in ns:
            p = os.path.join(r, n)
            out[os.path.relpath(p, os.path.join(base, "v2")).replace(os.sep, "/")] = open(p, "rb").read()
    return out


@pytest.fixture()
def frozen(monkeypatch):
    import types
    monkeypatch.setattr(f2, "time", types.SimpleNamespace(monotonic=lambda: 0.0))          # duration_s = 0: bytes comparables


@pytest.fixture()
def small(monkeypatch):
    """4 símbolos por trozo: con el registro de los tests (9 filas) salen 3 trozos de índice y 2 de health (las criptos no tienen estado)."""
    monkeypatch.setattr(c, "SPLIT_ROWS", 4)


# ------------------------------------------------------------------ lo publicado no cambia; los trozos dicen lo mismo
def test_todo_lo_de_antes_es_identico_byte_a_byte_y_solo_hay_ficheros_nuevos(world, tmp_path, monkeypatch, frozen):
    a, _ = gen(tmp_path, "con")
    monkeypatch.setattr(f2.Run, "emit_split", lambda self, name, doc: self.emit(name + ".json", doc))        # el código de antes
    b, _ = gen(tmp_path, "sin")
    ta, tb = tree(a), tree(b)
    assert set(ta) - set(tb) == NEW and set(tb) <= set(ta)
    assert {r for r in tb if ta[r] != tb[r]} == {"manifest.json", "manifest-root.json"}                      # solo ganan las entradas nuevas
    for m in ("manifest.json", "manifest-root.json"):
        ma, mb = json.loads(ta[m]), json.loads(tb[m])
        assert {k: v for k, v in ma["files"].items() if k not in NEW} == mb["files"] and set(ma["files"]) - set(mb["files"]) == NEW
        assert {k: v for k, v in ma.items() if k not in ("files", "total_bytes")} == {k: v for k, v in mb.items() if k not in ("files", "total_bytes")}


def test_recompuestos_son_iguales_a_los_enteros(world, tmp_path, small):
    a, _ = gen(tmp_path, "a")
    for name, n in (("index", 3), ("health", 2)):
        root = jl(a, c.split_root_path(name))
        assert len(root["shards"]) == n and root[name + "_format"] == 2 and "symbols" not in root
        whole = jl(a, name + ".json")
        assert join(a, name) == whole and list(join(a, name)["symbols"]) == list(whole["symbols"])           # mismo contenido y mismo orden
        assert all("generated_at" not in jl(a, s["path"]) for s in root["shards"])
    assert errs(a / "v2") == []


def test_las_listas_van_en_la_raiz_del_indice(world, tmp_path):
    lists = {"x@2026-01-02": {"source": "https://example.com/x", "as_of": "2026-01-02", "size": 1, "symbols": ["AAPL"]}}
    a, _ = gen(tmp_path, "a", lists=lists)
    assert jl(a, "index-root.json")["lists"] == jl(a, "index.json")["lists"] == c.index_lists(lists)
    assert errs(a / "v2", lists=lists) == []


def test_un_trozo_sin_cambios_es_identico_en_el_run_siguiente(world, tmp_path):
    a, _ = gen(tmp_path, "a")
    b, _ = gen(tmp_path, "b", prev=a, now=NOW + timedelta(hours=1))
    ta, tb = tree(a), tree(b)
    assert ta["index/000.json"] == tb["index/000.json"] and ta["index.json"] != tb["index.json"]


def test_el_run_siguiente_a_un_sitio_sin_trozos_funciona(world, tmp_path):
    a, _ = gen(tmp_path, "a")
    for r in NEW:
        os.remove(os.path.join(a, "v2", *r.split("/")))
    pack(str(a / "v2"))
    b, _ = gen(tmp_path, "b", prev=a, now=NOW + timedelta(hours=1))
    assert sc.check_site(str(b / "v2"), REG, str(a / "v2"), today=NOW.date(), expect_prev=True)[0] == []


# ------------------------------------------------------------------ validador
def edit_raw(site, rel, fn):
    doc = load(site, rel)
    fn(doc)
    with open(os.path.join(site, *rel.split("/")), "w") as f:
        f.write(c.dumps(doc))


def redigest(site, name, i=0):
    """Pone en la raíz la huella real del trozo (para ver que falla la regla que toca y no solo la huella)."""
    import hashlib
    rel = c.split_shard_path(name, i)
    data = open(os.path.join(site, *rel.split("/")), "rb").read()
    edit_raw(site, c.split_root_path(name), lambda d: d["shards"][i].update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))


@pytest.mark.parametrize("name,rel,fn,fix,expect", [
    ("index", "index/000.json", lambda d: d["symbols"][1].update(as_of="2026-10-01"), False, "la huella de index/000.json"),
    ("index", "index/000.json", lambda d: d["symbols"][1].update(as_of="2026-10-01"), True, "no dicen lo mismo"),
    ("health", "health/000.json", lambda d: d["symbols"]["AAPL"].update(fail_streak=3), True, "no dicen lo mismo"),
    ("index", "index/000.json", lambda d: d["symbols"].pop(), True, "no lleva los símbolos que dice la raíz"),
    ("index", "index/000.json", lambda d: d.update(generated_at="2026-10-26T12:00:00Z"), True, "claves no permitidas"),
    ("index", "index/000.json", lambda d: d.update(shard=1), True, "no encajan"),
    ("index", "index/000.json", lambda d: d.update(index_format=1), True, "formato != 2"),
    ("index", "index-root.json", lambda d: d.update(total=8), False, "no encajan"),
    ("index", "index-root.json", lambda d: d.update(extra=1), False, "no dicen lo mismo"),
    ("index", "index-root.json", lambda d: d["shards"].pop(), False, "no son los que hay"),
    ("index", "index-root.json", lambda d: d["shards"].reverse(), False, "no son los que hay"),
    ("index", "index-root.json", lambda d: d.update(index_format=3), False, "formato != 2"),
    ("health", "health-root.json", lambda d: d["counts"].update(published=1), False, "no dicen lo mismo"),
    ("health", "health-root.json", lambda d: d.update(note="<b>"), False, "'<'"),
])
def test_validador_rechaza_trozos_incoherentes(world, tmp_path, small, name, rel, fn, fix, expect):
    site = str(gen(tmp_path, "a")[0] / "v2")
    edit_raw(site, rel, fn)
    if fix:
        redigest(site, name)
    pack(site)                                                                   # los manifiestos, al día: quien falla es la regla de los trozos
    got = errs(site)
    assert any(expect in e for e in got), got


@pytest.mark.parametrize("rel", sorted(NEW))
def test_falta_un_fichero_de_los_trozos(world, tmp_path, rel):
    site = str(gen(tmp_path, "a")[0] / "v2")
    os.remove(os.path.join(site, *rel.split("/")))
    pack(site)
    assert errs(site)


def test_un_trozo_de_mas_no_se_publica(world, tmp_path):
    site = str(gen(tmp_path, "a")[0] / "v2")
    save(site, "index/001.json", {"schema": 2, "index_format": 2, "shard": 1, "symbols": []})
    assert any("no son los que hay" in e for e in errs(site))


@pytest.mark.parametrize("name", c.SPLIT_NAMES)
def test_hoy_el_entero_es_obligatorio(world, tmp_path, name):
    site = str(gen(tmp_path, "a")[0] / "v2")
    assert c.MONOLITH_REQUIRED is True
    os.remove(os.path.join(site, name + ".json"))
    pack(site)
    assert "falta %s.json" % name in errs(site)


def test_hoy_si_no_cabe_se_genera_igual_y_el_validador_no_publica(world, tmp_path, monkeypatch):
    """Lo de siempre: sin la decisión del dueño, un index.json que no cabe BLOQUEA; no desaparece en silencio."""
    monkeypatch.setitem(c.MAX_BYTES, "index", 500)
    a, _ = gen(tmp_path, "a")
    assert exists(a, "index.json") and any("index.json pesa" in e for e in errs(a / "v2"))


# ------------------------------------------------------------------ sin el entero (MONOLITH_REQUIRED = False y no cabe)
@pytest.fixture()
def tight(monkeypatch, small):
    monkeypatch.setattr(c, "MONOLITH_REQUIRED", False)
    monkeypatch.setitem(c.MAX_BYTES, "index", 500)
    monkeypatch.setitem(c.MAX_BYTES, "health", 500)


def test_sin_entero_el_run_siguiente_hace_lo_mismo_que_con_el(world, tmp_path, monkeypatch, small, frozen):
    """El estado (fallos, última vez) sale de health.json o, si no está, de sus trozos: la decisión de qué refrescar y el sitio son los mismos."""
    world.fail = {"EIMI.L"}
    a, _ = gen(tmp_path, "a")
    solo = tmp_path / "solo"
    shutil.copytree(a, solo)
    for name in c.SPLIT_NAMES:
        os.remove(solo / "v2" / (name + ".json"))
    world.calls.clear()
    b1, _ = gen(tmp_path, "b1", prev=a, now=NOW + timedelta(hours=1))
    calls = list(world.calls)
    world.calls.clear()
    b2, _ = gen(tmp_path, "b2", prev=solo, now=NOW + timedelta(hours=1))
    assert world.calls == calls and tree(b1) == tree(b2)
    assert jl(b2, "health.json")["symbols"]["EIMI.L"]["fail_streak"] == 2
    (solo / "v2" / "health" / "001.json").unlink()                                 # control: con un trozo menos no hay estado (y todo toca otra vez)
    assert f2.Run(REG, str(tmp_path / "x"), str(solo / "v2"), NOW).prev_state == {}


def test_de_punta_a_punta_sin_los_enteros(world, tmp_path, tight):
    a, _ = gen(tmp_path, "a")
    site = str(a / "v2")
    assert not exists(a, "index.json") and not exists(a, "health.json") and errs(site) == []
    get, get_verified = _getter(site)
    for prefer in ("1", "2"):                                                     # la descarga (job fetch) los trae con los dos formatos de manifiesto
        t = sd.load_truth(get, get_verified, prefer, sd.Client(2))
        assert {"index-root.json", "index/002.json", "health/001.json"} <= set(t.files) and "index.json" not in t.files
    b, _ = gen(tmp_path, "b", prev=a, now=NOW + timedelta(hours=1))
    assert sc.check_site(str(b / "v2"), REG, site, today=NOW.date(), expect_prev=True)[0] == []


def test_sin_entero_las_reglas_del_indice_y_de_health_siguen_valiendo(world, tmp_path, tight):
    site = str(gen(tmp_path, "a")[0] / "v2")
    edit_raw(site, "index/000.json", lambda d: d["symbols"][1].update(currency="EUR"))
    redigest(site, "index")
    pack(site)
    assert any("AAPL.currency distinto del registro" in e for e in errs(site))


def test_omitir_un_entero_que_cabe_es_un_error(world, tmp_path, monkeypatch):
    monkeypatch.setattr(c, "MONOLITH_REQUIRED", False)
    a, _ = gen(tmp_path, "a")
    assert exists(a, "index.json") and errs(a / "v2") == []                         # si cabe, se publica igual
    os.remove(a / "v2" / "index.json")
    pack(str(a / "v2"))
    assert any("que cabe en su tope" in e for e in errs(a / "v2"))


# ------------------------------------------------------------------ 1.300 y 2.000 símbolos
def big_run(tmp_path, n):
    """Índice y salud de n símbolos (composición real) escritos por el código real, sin generar sus series."""
    reg = make_registry_real(n)
    os.makedirs(tmp_path / "v2")
    run = f2.Run(reg, str(tmp_path / "v2"), None, NOW)
    for e in reg:
        if e["kind"] == "yahoo":
            run.latest[e["symbol"]] = {"as_of": "2026-10-23"}
            run.state[e["symbol"]] = {"status": "active", "fail_streak": 0, "last_ok": run.generated_at, "last_try": run.generated_at, "tier": e["tier"]}
    run.build_index()
    run.build_health(1.0, Counter())
    return reg, run


@pytest.mark.parametrize("n", [1000, 1300, 2000])
def test_los_trozos_caben_por_debajo_de_la_mitad_de_su_tope(tmp_path, monkeypatch, n):
    monkeypatch.setattr(c, "MONOLITH_REQUIRED", False)
    monkeypatch.setitem(c.MAX_BYTES, "index", 180_000)                              # topes de ESCALA_V2 (PREPARAR_1500 los subió):
    monkeypatch.setitem(c.MAX_BYTES, "health", 200_000)                             # aquí se prueba qué pasa cuando el entero no cabe
    monkeypatch.setattr(c, "MAX_REGISTRY_SYMBOLS", 2000)
    monkeypatch.setitem(sc.SPECS, "index", lambda d, x: None)                      # (los SPEC fijan el tope de 1.000 filas al importar)
    monkeypatch.setitem(sc.SPECS, "health", lambda d, x: None)
    reg, run = big_run(tmp_path, n)
    assert ("index.json" in run.written) == (n == 1000)
    for rel, size in run.written.items():
        kind = c.classify_path(rel)[0]
        assert size < (0.5 if kind.endswith(("_root", "_shard")) else 1) * c.MAX_BYTES[kind], (rel, size)
    assert 6 + len(run.written) <= 20                                             # caben entre los ficheros globales de manifest-root.json
    ctx = sc.Ctx(reg, NOW.date())
    files = {r: c.classify_path(r) + (s,) for r, s in run.written.items()}
    split = {r: jl(tmp_path, r) for r in files if files[r][0].endswith(("_root", "_shard"))}
    docs = {k: jl(tmp_path, k + ".json") for k in c.SPLIT_NAMES if k + ".json" in files}
    for name in c.SPLIT_NAMES:
        sc._check_split(name, docs, split, files, sc._digests(str(tmp_path / "v2"), files), ctx)
    assert ctx.errors == [] and [r["s"] for r in docs["index"]["symbols"]] == [e["symbol"] for e in reg]
    assert f2.Run(reg, str(tmp_path / "o"), str(tmp_path / "v2"), NOW).prev_state == run.state
    print("TAMANOS n=%d: %s" % (n, {r: s for r, s in run.written.items()}))
