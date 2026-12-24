"""ESCALA_V2, bloque 1: sitio anterior desde la caché de Actions con respaldo a Pages (site_download --cache-dir) y su preparación (site_cache.py).
Servidor HTTP local (el de test_site_download); ninguna petición real."""
import json
import os
from datetime import date, timedelta

import pytest

import feed_v2_common as c
import site_cache as sc
import site_download as sd
from test_site_download import Site, listing
from v2_world import NOW, gen, install_world

TODAY = date(2026, 10, 27)
LATER = NOW + timedelta(days=1)


@pytest.fixture(scope="module")
def sites(tmp_path_factory):
    """Dos sitios publicados seguidos: A (el de ayer) y B (el de hoy, generado sobre A). B es más nuevo (generated_at) y comparte los años cerrados."""
    mp = pytest.MonkeyPatch()
    try:
        install_world(mp)
        root = tmp_path_factory.mktemp("pub")
        a, _ = gen(root, "A")
        b, _ = gen(root, "B", prev=a, now=LATER)
    finally:
        mp.undo()
    return a / "v2", b / "v2"


@pytest.fixture(autouse=True)
def _sin_esperas(monkeypatch):
    monkeypatch.setattr(sd.time, "sleep", lambda s: None)


@pytest.fixture()
def serve():
    opened = []

    def _s(path):
        s = Site(str(path))
        opened.append(s)
        return s
    yield _s
    for s in opened:
        s.close()


def cache_of(site, tmp_path, name="cache"):
    """Lo que guardaría el job cache-site tras desplegar `site`: (carpeta live/v2, carpeta closed/v2)."""
    out = tmp_path / name
    sc.prepare(str(site), str(out))
    return [str(out / "live" / "v2"), str(out / "closed" / "v2")]


def run(s, tmp_path, name, cache_dirs=(), mode="use", fmt="auto", dl_mode="full", now=LATER + timedelta(minutes=5)):
    client = sd.Client(4, lambda x: None)
    s.hits.clear()
    st = sd.download(s.url, str(tmp_path / name), dl_mode, workers=4, today=TODAY, sleep=lambda x: None, client=client, cache_dirs=cache_dirs,
                     cache_mode=mode, manifest_format=fmt, now=now)
    return st, client.cache_stats, dict(s.hits)


def same_tree(x, y):
    assert listing(x) == listing(y)
    for rel in listing(x):
        assert (x / rel).read_bytes() == (y / rel).read_bytes(), rel


def data_files(site):
    return [r for r in listing(site) if c.classify_path(r)[0] not in c.MANIFEST_KINDS]


# ------------------------------------------------------------------ site_cache.prepare
def test_prepare_parte_en_cerrados_y_vivos_sin_perder_ni_repetir_nada(sites, tmp_path):
    a, _b = sites
    r = sc.prepare(str(a), str(tmp_path / "out"))
    live, closed = tmp_path / "out" / "live" / "v2", tmp_path / "out" / "closed" / "v2"
    year = int(json.loads((a / "manifest.json").read_text())["generated_at"][:4])
    lc, cc = listing(live), listing(closed)
    assert cc and all(c.classify_path(x)[0] == "daily" and c.classify_path(x)[2] < year for x in cc)
    assert not any(c.classify_path(x)[0] == "daily" and c.classify_path(x)[2] < year for x in lc)
    assert sorted(lc + cc) == listing(a) and not set(lc) & set(cc)
    for rel in lc:
        assert (live / rel).read_bytes() == (a / rel).read_bytes()
    for rel in cc:
        assert (closed / rel).read_bytes() == (a / rel).read_bytes()
    assert r["closed"][0] == len(cc) and r["live"][0] == len(lc) and r["year"] == year
    assert r["closed_key"].startswith(sc.CLOSED_PREFIX) and len(r["closed_key"]) == len(sc.CLOSED_PREFIX) + 64


def test_la_clave_de_cerrados_es_por_contenido(sites, tmp_path):
    a, b = sites
    ka = sc.prepare(str(a), str(tmp_path / "a"))["closed_key"]
    assert sc.prepare(str(a), str(tmp_path / "a2"))["closed_key"] == ka              # determinista
    assert sc.prepare(str(b), str(tmp_path / "b"))["closed_key"] == ka              # B solo cambia lo vivo: misma clave, no se vuelve a subir
    # control negativo: un año cerrado distinto cambia la clave
    import shutil
    shutil.copytree(a, tmp_path / "m")
    rel = [x for x in listing(a) if c.classify_path(x)[0] == "daily"][0]
    p = tmp_path / "m" / rel
    p.write_bytes(p.read_bytes().replace(b"1", b"2", 1))
    assert sc.prepare(str(tmp_path / "m"), str(tmp_path / "m_out"))["closed_key"] != ka


def test_prepare_ignora_enlaces_y_rutas_fuera_del_contrato(sites, tmp_path):
    import shutil
    a, _b = sites
    site = tmp_path / "site"
    shutil.copytree(a, site)
    (site / "secreto.txt").write_text("x")
    target = tmp_path / "fuera.json"
    target.write_text("{}")
    os.symlink(target, site / "news.json.tmp")
    sym = [x for x in listing(a) if c.classify_path(x)[0] == "latest"][0]
    os.remove(site / sym)
    os.symlink(target, site / sym)
    r = sc.prepare(str(site), str(tmp_path / "out"))
    got = listing(tmp_path / "out" / "live" / "v2") + listing(tmp_path / "out" / "closed" / "v2")
    assert "secreto.txt" not in got and sym not in got and "news.json.tmp" not in got and r["skipped"] == 3
    for d in ("live", "closed"):
        for root, _dirs, files in os.walk(tmp_path / "out" / d):
            assert not any(os.path.islink(os.path.join(root, f)) for f in files)


def test_prepare_cli_escribe_la_salida_y_falla_limpio_sin_sitio(sites, tmp_path, monkeypatch, capsys):
    a, _b = sites
    out = tmp_path / "gh_out"
    out.write_text("")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert sc.main(["prepare", "--site", str(a), "--out", str(tmp_path / "o"), "--github-output"]) == 0
    lines = dict(x.split("=", 1) for x in out.read_text().splitlines())
    assert lines["ok"] == "true" and lines["closed_key"].startswith(sc.CLOSED_PREFIX) and lines["closed_any"] == "true"
    assert "site_cache: cerrados=" in capsys.readouterr().out
    out.write_text("")
    assert sc.main(["prepare", "--site", str(tmp_path / "no"), "--out", str(tmp_path / "o2"), "--github-output"]) == 1
    assert out.read_text() == "" and "::warning::" in capsys.readouterr().out


def test_prepare_sin_generated_at_no_prepara_nada(sites, tmp_path):
    import shutil
    a, _b = sites
    shutil.copytree(a, tmp_path / "s")
    m = json.loads((tmp_path / "s" / "manifest.json").read_text())
    m["generated_at"] = "ayer"
    (tmp_path / "s" / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(sc.PrepareError):
        sc.prepare(str(tmp_path / "s"), str(tmp_path / "o"))


# ------------------------------------------------------------------ modo use
def test_cache_completa_y_al_dia_solo_pide_el_manifiesto(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    ref, _, hits_ref = run(s, tmp_path, "ref", mode="off")
    got, st, hits = run(s, tmp_path, "got", cache_of(b, tmp_path))
    assert got == ref and ref[0] == "ok"
    same_tree(tmp_path / "ref", tmp_path / "got")
    assert hits == {"manifest.json": 1} and len(hits_ref) > 50                       # nada más de Pages
    assert st["estado"] == "al_dia" and st["manifiesto"] == "pages" and st["respaldo"] == "no"
    assert st["aciertos"] == len(data_files(tmp_path / "ref")) and st["bajados"] == st["rechazados"] == st["ausentes"] == 0


def test_cache_parcial_baja_de_pages_solo_lo_que_falta(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    run(s, tmp_path, "ref", mode="off")
    dirs = cache_of(b, tmp_path)
    gone = [x for x in listing(dirs[1])][::2] + ["health.json"]
    for rel in gone:
        os.remove(os.path.join(dirs[1] if rel != "health.json" else dirs[0], rel))
    _got, st, hits = run(s, tmp_path, "got", dirs)
    same_tree(tmp_path / "ref", tmp_path / "got")
    assert set(hits) == {"manifest.json"} | set(gone) and st["ausentes"] == st["bajados"] == len(gone) and st["rechazados"] == 0


@pytest.mark.parametrize("damage", ["mismo_tamano", "otro_tamano", "enlace"])
def test_cache_manipulada_se_rechaza_y_se_baja_de_pages(sites, tmp_path, serve, damage):
    _a, b = sites
    s = serve(b)
    run(s, tmp_path, "ref", mode="off")
    dirs = cache_of(b, tmp_path)
    rel = [x for x in listing(dirs[1]) if c.classify_path(x)[0] == "daily"][0]
    p = os.path.join(dirs[1], rel)
    good = open(p, "rb").read()
    bad = good.replace(b"1", b"7", 1) if damage == "mismo_tamano" else good + b" "
    assert bad != good
    if damage == "enlace":
        target = tmp_path / "fuera.json"
        target.write_bytes(good)                        # mismo contenido: aun así un enlace nunca se acepta ni se sigue
        os.remove(p)
        os.symlink(target, p)
    else:
        open(p, "wb").write(bad)
    _got, st, hits = run(s, tmp_path, "got", dirs)
    same_tree(tmp_path / "ref", tmp_path / "got")
    assert hits.get(rel) == 1 and st["rechazados"] == 1 and st["bajados"] == 1 and st["estado"] == "al_dia"


def test_control_negativo_sin_verificar_la_huella_la_manipulacion_pasaria(sites, tmp_path, serve, monkeypatch):
    """La prueba anterior detecta de verdad un fichero manipulado: si la caché se aceptase sin comprobar el sha256, el sitio bajado sería otro."""
    _a, b = sites
    s = serve(b)
    run(s, tmp_path, "ref", mode="off")
    dirs = cache_of(b, tmp_path)
    rel = [x for x in listing(dirs[1]) if c.classify_path(x)[0] == "daily"][0]
    p = os.path.join(dirs[1], rel)
    open(p, "wb").write(open(p, "rb").read().replace(b"1", b"7", 1))

    def sin_huella(path, meta):
        try:
            return open(path, "rb").read()
        except OSError:
            return None
    monkeypatch.setattr(sd, "_read_verified", sin_huella)
    run(s, tmp_path, "got", dirs)
    assert (tmp_path / "got" / rel).read_bytes() != (tmp_path / "ref" / rel).read_bytes()


@pytest.mark.parametrize("how", ["json_roto", "del_futuro", "sin_fecha", "misma_fecha_otro_contenido"])
def test_cache_corrupta_no_se_usa_nada(sites, tmp_path, serve, how):
    _a, b = sites
    s = serve(b)
    run(s, tmp_path, "ref", mode="off")
    dirs = cache_of(b, tmp_path)
    mp = os.path.join(dirs[0], "manifest.json")
    m = json.loads(open(mp).read())
    if how == "json_roto":
        open(mp, "w").write("{roto")
    elif how == "del_futuro":
        m["generated_at"] = (LATER + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        open(mp, "w").write(json.dumps(m))
    elif how == "sin_fecha":
        del m["generated_at"]
        open(mp, "w").write(json.dumps(m))
    else:
        k = sorted(m["files"])[0]
        m["files"][k] = dict(m["files"][k], sha256="0" * 64)
        open(mp, "w").write(json.dumps(m))
    _got, st, hits = run(s, tmp_path, "got", dirs)
    same_tree(tmp_path / "ref", tmp_path / "got")
    assert st["estado"] == "corrupta" and st["aciertos"] == 0 and len(hits) > 50


def test_cache_ausente_es_el_camino_de_siempre(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    ref, _, hits_ref = run(s, tmp_path, "ref", mode="off")
    got, st, hits = run(s, tmp_path, "got", [str(tmp_path / "no" / "live"), str(tmp_path / "no" / "closed")])
    same_tree(tmp_path / "ref", tmp_path / "got")
    assert got == ref and hits == hits_ref and st["estado"] == "ausente" and st["aciertos"] == 0


def test_cdn_desfasado_manda_la_cache_mas_nueva(sites, tmp_path, serve):
    """Pages (CDN, max-age=600) aún sirve A pero el último despliegue fue B: la caché (B, guardada tras desplegar) es la referencia."""
    a, b = sites
    sb = serve(b)
    run(sb, tmp_path, "ref_b", mode="off")
    sa = serve(a)
    got, st, hits = run(sa, tmp_path, "got", cache_of(b, tmp_path))
    assert got[0] == "ok" and st["estado"] == "cdn_desfasado" and st["manifiesto"] == "cache" and st["respaldo"] == "no"
    same_tree(tmp_path / "ref_b", tmp_path / "got")                                      # el sitio de verdad desplegado, no el del CDN
    assert hits == {"manifest.json": 1}


def test_cdn_desfasado_con_hueco_en_la_cache_repite_todo_desde_pages(sites, tmp_path, serve, capsys):
    """Caché más nueva pero incompleta y Pages sirve otra versión del fichero que falta: respaldo entero al camino de siempre (nunca peor que hoy)."""
    a, b = sites
    sa = serve(a)
    run(sa, tmp_path, "ref_a", mode="off")
    dirs = cache_of(b, tmp_path)
    changed = [r for r in data_files(b) if (a / r).exists() and (a / r).read_bytes() != (b / r).read_bytes()]
    assert changed
    rel = changed[0]
    os.remove(os.path.join(dirs[0] if os.path.exists(os.path.join(dirs[0], rel)) else dirs[1], rel))
    got, st, _hits = run(sa, tmp_path, "got", dirs)
    assert got[0] == "ok" and st["respaldo"] == "si"
    same_tree(tmp_path / "ref_a", tmp_path / "got")
    assert "::warning::caché del sitio anterior descartada" in capsys.readouterr().out


def test_cache_vieja_solo_aprovecha_lo_que_coincide_con_pages(sites, tmp_path, serve):
    a, b = sites
    sb = serve(b)
    run(sb, tmp_path, "ref", mode="off")
    _got, st, hits = run(sb, tmp_path, "got", cache_of(a, tmp_path))
    same_tree(tmp_path / "ref", tmp_path / "got")
    changed = {r for r in data_files(b) if not (a / r).exists() or (a / r).read_bytes() != (b / r).read_bytes()}
    assert changed and len(changed) < len(data_files(b))
    assert st["estado"] == "vieja" and st["manifiesto"] == "pages"
    assert set(hits) == {"manifest.json"} | changed and st["bajados"] == len(changed) and st["aciertos"] == len(data_files(tmp_path / "ref")) - len(changed)


def test_404_en_pages_sigue_siendo_primer_run_aunque_haya_cache(sites, tmp_path):
    _a, b = sites
    s = Site(str(tmp_path / "vacio"))
    try:
        got, st, _ = run(s, tmp_path, "got", cache_of(b, tmp_path))
    finally:
        s.close()
    assert got == ("first_run", 0, 0) and st["respaldo"] == "no"


def test_fallo_de_red_con_la_referencia_de_pages_no_se_tapa(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    dirs = cache_of(b, tmp_path)
    rel = [x for x in listing(dirs[1])][0]
    os.remove(os.path.join(dirs[1], rel))
    s.rules[rel] = lambda n: (500, b"")
    with pytest.raises(sd.DownloadError):
        run(s, tmp_path, "got", dirs)


def test_error_inesperado_del_camino_de_la_cache_cae_al_de_siempre(sites, tmp_path, serve, monkeypatch, capsys):
    _a, b = sites
    s = serve(b)
    run(s, tmp_path, "ref", mode="off")

    def boom(*a, **k):
        raise KeyError("x")
    monkeypatch.setattr(sd, "_cache_truth", boom)
    got, st, _hits = run(s, tmp_path, "got", cache_of(b, tmp_path))
    assert got[0] == "ok" and st["respaldo"] == "si"
    same_tree(tmp_path / "ref", tmp_path / "got")


# ------------------------------------------------------------------ sombra, off y CLI
def test_sombra_baja_todo_de_pages_y_cuenta_lo_que_habria_ahorrado(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    ref, _, hits_ref = run(s, tmp_path, "ref", mode="off")
    got, st, hits = run(s, tmp_path, "got", cache_of(b, tmp_path), mode="shadow")
    assert got == ref and hits == hits_ref
    same_tree(tmp_path / "ref", tmp_path / "got")
    assert st["modo"] == "shadow" and st["estado"] == "al_dia" and st["aciertos"] == len(data_files(tmp_path / "ref")) and st["bajados"] == 0


def test_sombra_nunca_rompe_la_descarga(sites, tmp_path, serve, monkeypatch):
    _a, b = sites
    s = serve(b)
    monkeypatch.setattr(sd, "_cache_truth", lambda *a: 1 / 0)
    got, st, _ = run(s, tmp_path, "got", cache_of(b, tmp_path), mode="shadow")
    assert got[0] == "ok" and st["estado"].startswith("error_sombra")


@pytest.mark.parametrize("value,want", [("", "shadow"), (None, "shadow"), ("true", "use"), ("TRUE", "use"), ("false", "off"), ("0", "off"),
                                        ("quizás", "shadow")])
def test_feed_use_cache(value, want):
    assert sd.cache_mode_from_env(value) == want


def test_cli_linea_cache_y_sin_cache_dir_no_hay_cache(sites, tmp_path, serve, monkeypatch, capsys):
    _a, b = sites
    s = serve(b)
    dirs = cache_of(b, tmp_path)
    monkeypatch.setenv("FEED_USE_CACHE", "true")
    argv = ["--base-url", s.url, "--dest", str(tmp_path / "d1"), "--mode", "full"]
    assert sd.main(argv + ["--cache-dir", dirs[0], "--cache-dir", dirs[1]], sleep=lambda x: None) == 0
    out = capsys.readouterr().out
    line = [x for x in out.splitlines() if x.startswith("cache: ")]
    assert line and "modo=use estado=al_dia manifiesto=pages" in line[0] and "respaldo=no" in line[0]
    assert sd.main(argv[:3] + [str(tmp_path / "d2"), "--mode", "full"], sleep=lambda x: None) == 0
    assert "cache: " not in capsys.readouterr().out                                      # sin --cache-dir: off
    monkeypatch.setenv("FEED_USE_CACHE", "false")
    s.hits.clear()
    assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d3"), "--cache-dir", dirs[0]], sleep=lambda x: None) == 0
    assert "cache: " not in capsys.readouterr().out and len(s.hits) > 50


# ------------------------------------------------------------------ formato 2 del manifiesto
class NoV1:
    """Pages sin manifest.json (404) pero con el formato 2: lo que pasará cuando el formato 1 deje de caber."""
    def __init__(self, s):
        s.rules["manifest.json"] = lambda n: (404, b"")


@pytest.mark.parametrize("dl_mode", ["full", "validate"])
def test_formato_2_baja_lo_mismo_que_el_formato_1(sites, tmp_path, serve, dl_mode):
    _a, b = sites
    s = serve(b)
    run(s, tmp_path, "v1", mode="off", dl_mode=dl_mode)
    NoV1(s)
    got, _st, hits = run(s, tmp_path, "v2", mode="off", dl_mode=dl_mode)
    assert got[0] == "ok" and hits.get("manifest.json") == 1 and c.MANIFEST_ROOT in hits
    v1 = [r for r in listing(tmp_path / "v1") if c.classify_path(r)[0] not in c.MANIFEST_KINDS]
    v2 = [r for r in listing(tmp_path / "v2") if c.classify_path(r)[0] not in c.MANIFEST_KINDS]
    assert v1 == v2
    for r in v1:
        assert (tmp_path / "v1" / r).read_bytes() == (tmp_path / "v2" / r).read_bytes()


def test_formato_2_preferido_y_formato_1_estricto(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    _got, _st, hits = run(s, tmp_path, "p2", mode="off", fmt="2")
    assert "manifest.json" not in hits and c.MANIFEST_ROOT in hits
    NoV1(s)
    got, _st, _hits = run(s, tmp_path, "p1", mode="off", fmt="1")
    assert got == ("first_run", 0, 0)                                                    # «1»: solo manifest.json, como hasta ahora


def test_formato_1_demasiado_grande_cae_al_2_en_auto(sites, tmp_path, serve, monkeypatch):
    _a, b = sites
    s = serve(b)
    monkeypatch.setitem(c.MAX_BYTES, "manifest", 100)
    got, _st, hits = run(s, tmp_path, "g", mode="off")
    assert got[0] == "ok" and c.MANIFEST_ROOT in hits
    with pytest.raises(sd.DownloadError, match="grande"):
        run(s, tmp_path, "g1", mode="off", fmt="1")


def test_formato_2_un_trozo_con_404_es_error_nunca_primer_run(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    NoV1(s)
    shard = [r for r in listing(b) if c.classify_path(r)[0] == "manifest_shard"][0]
    s.rules[shard] = lambda n: (404, b"")
    with pytest.raises(sd.DownloadError, match="inconsistente"):
        run(s, tmp_path, "g", mode="off")


def test_formato_2_un_trozo_manipulado_es_error(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    NoV1(s)
    shard = [r for r in listing(b) if c.classify_path(r)[0] == "manifest_shard"][0]
    s.rules[shard] = lambda n: (200, (b / shard).read_bytes().replace(b"1", b"2", 1))
    with pytest.raises(sd.DownloadError, match="huella"):
        run(s, tmp_path, "g", mode="off")


def test_formato_2_con_cache_completa_solo_pide_la_raiz(sites, tmp_path, serve):
    _a, b = sites
    s = serve(b)
    run(s, tmp_path, "ref", mode="off")
    NoV1(s)
    got, st, hits = run(s, tmp_path, "got", cache_of(b, tmp_path))
    assert got[0] == "ok" and set(hits) == {"manifest.json", c.MANIFEST_ROOT} and st["estado"] == "al_dia"

