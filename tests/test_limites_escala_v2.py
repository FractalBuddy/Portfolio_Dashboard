"""ESCALA_V2, bloque 3: topes para 1.000 símbolos (sin añadir ninguno al registro), aviso al 80 % con la regla de parada al 90 %, descarga con el formato 2
cuando el 1 no cabe, y validador con un sitio anterior solo en formato 2. Cifras: auditorias/DISENO_ESCALA_V2.md y auditorias/FIXES_ESCALA_V2.md.

Los sitios de 1.000 y 2.000 símbolos son SINTÉTICOS: el perfil de ficheros (cuántos y de qué tamaño por símbolo) es el que midió el banco con el generador
real y la composición del registro real (tests/bench_escala_v2.py --mix real); los manifiestos sí salen del código real (Run.build_manifest), con huellas
inventadas para no escribir 166-332 MB de datos. index.json y health.json no se pueden sintetizar sin generar el sitio: se usan sus tamaños medidos."""
import hashlib
import json
import os
import shutil
from datetime import timedelta

import pytest

import feed_v2 as f2
import feed_v2_common as c
import sanity_check_v2 as sc
import site_download as sd
from bench_escala_v2 import make_registry_real
from v2_world import NOW, REG, gen, install_world

# Medido por el banco (composición real, run del día siguiente) el 20-12-2026: ver DISENO_ESCALA_V2.md § 2.3.
MEASURED = {1000: {"files": 12444, "bytes": 166_300_000, "manifest": 1_305_643, "manifest_root": 95_197, "index": 140_442, "health": 119_566},
            # PREPARAR_1500 (31-12-2026): el registro lleno (1.900) medido con el mismo banco sobre el código de hoy.
            1900: {"files": 23578, "bytes": 315_751_887, "manifest": 2_473_219, "manifest_root": 181_179, "index": 267_828, "health": 226_574},
            2000: {"files": 24804, "bytes": 332_000_000, "manifest": 2_601_737, "manifest_root": 189_517, "index": 281_982, "health": 238_459}}
# Tamaño medio por tipo (bytes) y reparto, del mismo banco: 10 años de diario por símbolo de Yahoo, latest, p.json en ~87 %, i.json en los hot.
SIZE = {"daily": 16_785, "latest": 597, "profile": 1_162, "intraday": 10_757, "crypto_hist": 11_016}
GLOBALS = {"crypto/latest.json": 48_312, "crypto/altcoin_season.json": 88, "macro.json": 228, "news.json": 78}
YEARS = range(2017, 2027)


class _Warn:
    def __init__(self):
        self.w = []

    def warn(self, m, alert=False):
        self.w.append(m)


def synthetic_written(n):
    """{ruta: bytes} de un sitio de n filas con la composición real (sin los manifiestos)."""
    out = dict(GLOBALS, **{"index.json": MEASURED[n]["index"], "health.json": MEASURED[n]["health"]})
    for i, row in enumerate(make_registry_real(n)):
        sym = row["symbol"]
        if row["kind"] == "crypto":
            continue
        for y in YEARS:
            out["s/%s/d/%d.json" % (sym, y)] = SIZE["daily"]
        out["s/%s/latest.json" % sym] = SIZE["latest"]
        if (i * 31) % 100 < 87:
            out["s/%s/p.json" % sym] = SIZE["profile"]
        if row["tier"] == "hot":
            out["s/%s/i.json" % sym] = SIZE["intraday"]
    for k in range(75):
        out["crypto/h/coin-%03d.json" % k] = SIZE["crypto_hist"]
    return out


@pytest.fixture(scope="module", params=[1000, 1900, 2000])
def big(request, tmp_path_factory):
    """Sitio sintético de 1.000 / 1.900 / 2.000 filas: los manifiestos (formato 1 y 2) los escribe el código real del generador."""
    n = request.param
    out = tmp_path_factory.mktemp("n%d" % n)
    run = f2.Run([], str(out), None, NOW)
    written = synthetic_written(n)
    run.written = dict(written)
    real_digest = run._digest

    def digest(rel):
        if c.classify_path(rel)[0] in c.MANIFEST_KINDS:
            return real_digest(rel)
        return {"bytes": written[rel], "sha256": hashlib.sha256(rel.encode()).hexdigest()}
    run._digest = digest
    run.build_manifest()
    sizes = {rel: os.path.getsize(os.path.join(str(out), *rel.split("/"))) for rel in run.written if c.classify_path(rel)[0] in c.MANIFEST_KINDS}
    files = {rel: (c.classify_path(rel)[0], c.classify_path(rel)[1], c.classify_path(rel)[2], size) for rel, size in dict(written, **sizes).items()}
    return n, str(out), files


def test_topes_fijados():
    # REQUISITO CAMBIADO (PREPARAR_1500, 31-12-2026): topes para 1.900 filas.
    assert c.MAX_REGISTRY_SYMBOLS == 1900 and c.MAX_LIST_SIZE == c.MAX_REGISTRY_SYMBOLS
    assert c.MAX_BYTES["manifest"] == 3_200_000 and c.MAX_BYTES["index"] == 340_000 and c.MAX_BYTES["health"] == 300_000
    assert c.MAX_SITE_FILES == 30_000 and c.MAX_SITE_BYTES == 400_000_000
    assert c.MAX_BYTES["manifest_root"] == 600_000 and c.MAX_BYTES["manifest_shard"] == 4_000   # sin cambio
    assert (c.HEADROOM_WARN_FRACTION, c.HEADROOM_ALERT_FRACTION, c.HEADROOM_STOP_FRACTION) == (0.5, 0.8, 0.9)


def test_el_perfil_sintetico_reproduce_lo_medido_con_el_generador_real(big):
    """Calibración: el manifest.json sintético (código real, perfil del banco) mide lo mismo que el del generador completo (±3 %)."""
    n, out, files = big
    m = MEASURED[n]
    assert abs(files["manifest.json"][3] / m["manifest"] - 1) < 0.03
    assert abs(files["manifest-root.json"][3] / m["manifest_root"] - 1) < 0.03
    assert abs(len(files) / m["files"] - 1) < 0.03 and abs(sum(v[3] for v in files.values()) / m["bytes"] - 1) < 0.03


def _topes_escala_v2(monkeypatch):
    """Los topes de ESCALA_V2 (para 1.000 filas): las pruebas del respaldo por el formato 2 siguen demostrando lo mismo con ellos."""
    for k, v in (("index", 180_000), ("manifest", 1_700_000), ("health", 200_000)):
        monkeypatch.setitem(c.MAX_BYTES, k, v)
    monkeypatch.setattr(c, "MAX_SITE_FILES", 16_000)
    monkeypatch.setattr(c, "MAX_SITE_BYTES", 215_000_000)


def test_1900_cabe_con_holgura_todo_por_debajo_del_80(big):
    n, _out, files = big
    if n != 1900:
        pytest.skip("solo 1.900")
    biggest = {}
    for kind, _s, _y, size in files.values():
        biggest[kind] = max(biggest.get(kind, 0), size)
    for kind, size in biggest.items():
        assert size < 0.8 * c.MAX_BYTES[kind], kind
    assert len(files) < 0.8 * c.MAX_SITE_FILES and sum(v[3] for v in files.values()) < 0.8 * c.MAX_SITE_BYTES
    ctx = _Warn()
    sc._check_headroom(files, 1500, ctx)                   # 1.500 filas: el registro por debajo del 80 %; los ficheros de 1.900 tampoco lo pasan
    assert len(ctx.w) == 1 and "50 %" in ctx.w[0]
    ctx = _Warn()
    sc._check_headroom(files, 1900, ctx)                   # el registro lleno sí lo dice, con la parada
    assert len(ctx.w) == 2 and "MAX_REGISTRY_SYMBOLS 100 %" in ctx.w[1] and "PARADA ya alcanzada en MAX_REGISTRY_SYMBOLS" in ctx.w[1]


def test_2000_no_cabia_en_los_topes_de_1000_filas_y_se_decia(big, monkeypatch):
    """Con los topes de ESCALA_V2, 2.000 filas no cabían y el validador lo paraba."""
    n, _out, files = big
    if n != 2000:
        pytest.skip("solo 2.000")
    _topes_escala_v2(monkeypatch)
    assert files["manifest.json"][3] > c.MAX_BYTES["manifest"] and files["index.json"][3] > c.MAX_BYTES["index"]
    assert files["health.json"][3] > c.MAX_BYTES["health"] and len(files) > c.MAX_SITE_FILES
    assert files["manifest-root.json"][3] < 0.5 * c.MAX_BYTES["manifest_root"]                 # el formato 2 sí escala


def _getter(out):
    def get(rel, limit):
        p = os.path.join(out, *rel.split("/"))
        if not os.path.isfile(p):
            raise sd.NotFound(rel)
        data = open(p, "rb").read()
        if len(data) > limit:
            raise sd.DownloadError("%s: respuesta demasiado grande" % rel)
        return data

    def get_verified(rel, meta, limit):
        data = get(rel, limit)
        assert len(data) == meta["bytes"] and hashlib.sha256(data).hexdigest() == meta["sha256"]
        return data
    return get, get_verified


def test_site_download_a_1000_usa_el_formato_1_y_tambien_sabe_el_2(big):
    n, out, files = big
    if n != 1000:
        pytest.skip("solo 1.000")
    get, get_verified = _getter(out)
    truth = sd.load_truth(get, get_verified, "auto", sd.Client(4))
    assert truth.fmt == 1 and set(truth.files) == {r for r in files if c.classify_path(r)[0] not in c.MANIFEST_KINDS}
    t2 = sd.load_truth(get, get_verified, "2", sd.Client(4))
    assert t2.fmt == 2 and t2.files == truth.files and t2.gen == truth.gen


def test_site_download_a_2000_se_niega_y_con_los_topes_del_siguiente_paso_baja_por_el_formato_2(big, monkeypatch):
    """A 2.000 la descarga falla (no publica a ciegas): index.json y health.json pasan de su tope y el sitio de MAX_SITE_FILES. Con esos tres topes
    subidos (la decisión pendiente, P6) el formato 1 sigue sin caber y `auto` baja el sitio por el formato 2: el camino hacia 2.000 está demostrado."""
    n, out, files = big
    if n != 2000:
        pytest.skip("solo 2.000")
    get, get_verified = _getter(out)
    _topes_escala_v2(monkeypatch)
    with pytest.raises(sd.DownloadError):
        sd.load_truth(get, get_verified, "auto", sd.Client(4))
    monkeypatch.setitem(c.MAX_BYTES, "index", 300_000)
    monkeypatch.setitem(c.MAX_BYTES, "health", 250_000)
    monkeypatch.setattr(c, "MAX_SITE_FILES", 32_000)
    truth = sd.load_truth(get, get_verified, "auto", sd.Client(4))
    assert truth.fmt == 2 and set(truth.files) == {r for r in files if c.classify_path(r)[0] not in c.MANIFEST_KINDS}
    with pytest.raises(sd.DownloadError, match="grande"):
        sd.load_truth(get, get_verified, "1", sd.Client(4))


def test_control_negativo_con_los_topes_viejos_1000_no_se_podia_bajar(big, monkeypatch):
    n, out, _files = big
    if n != 1000:
        pytest.skip("solo 1.000")
    get, get_verified = _getter(out)
    monkeypatch.setitem(c.MAX_BYTES, "manifest", 600_000)
    with pytest.raises(sd.DownloadError, match="grande"):
        sd.load_truth(get, get_verified, "1", sd.Client(4))
    assert sd.load_truth(get, get_verified, "auto", sd.Client(4)).fmt == 2                   # y aun así, con auto, el formato 2 lo salva


# ------------------------------------------------------------------ aviso del 80 % y parada del 90 %
@pytest.mark.parametrize("n,want", [(949, 0), (950, 1), (1519, 1), (1520, 2), (1709, 2), (1710, 2), (1900, 2)])
def test_avisos_del_registro_al_50_80_y_parada_al_90(n, want):
    ctx = _Warn()
    sc._check_headroom({}, n, ctx)
    assert len(ctx.w) == want
    if want == 2:
        assert "NO ampliar el registro sin decisión del dueño (parada al 90 %)" in ctx.w[1]
        assert ("PARADA ya alcanzada" in ctx.w[1]) == (n >= 1710)


def test_el_aviso_del_80_no_es_alerta_de_healthchecks():
    class Ctx(_Warn):
        def warn(self, m, alert=False):
            assert alert is False
            super().warn(m)
    sc._check_headroom({}, 1800, Ctx())


def test_por_encima_del_tope_el_registro_es_invalido():
    rows = make_registry_real(1901)
    assert any("demasiados símbolos (1901 > 1900)" in p for p in c.registry_problems({"schema": 1, "symbols": rows}))
    assert not any("demasiados" in p for p in c.registry_problems({"schema": 1, "symbols": rows[:1900]}))


# ------------------------------------------------------------------ validador con un sitio anterior solo en formato 2
@pytest.fixture(scope="module")
def two_sites(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    try:
        install_world(mp)
        root = tmp_path_factory.mktemp("cont")
        a, _ = gen(root, "A")
        b, _ = gen(root, "B", prev=a, now=NOW + timedelta(days=1))
    finally:
        mp.undo()
    return a / "v2", b / "v2"


def _check(site, prev, **kw):
    return sc.check_site(str(site), REG, str(prev) if prev else None, today=(NOW + timedelta(days=1)).date(), **kw)


def test_continuidad_igual_con_el_sitio_anterior_en_formato_1_o_2(two_sites, tmp_path):
    a, b = two_sites
    only2 = tmp_path / "prev2"
    shutil.copytree(a, only2)
    os.remove(only2 / "manifest.json")
    e1, w1 = _check(b, a, expect_prev=True)
    e2, w2 = _check(b, only2, expect_prev=True)
    assert e1 == [] and e2 == [] and w1 == w2
    assert sc._prev_manifest(str(only2))["files"] == json.loads((a / "manifest.json").read_text())["files"]
    assert sc._prev_manifest(str(only2))["generated_at"] == json.loads((a / "manifest.json").read_text())["generated_at"]


def test_continuidad_en_formato_2_detecta_una_regresion(two_sites, tmp_path):
    """Control negativo: la comparación de verdad se hace (un sitio anterior más pesado hace saltar «el sitio encoge»)."""
    a, b = two_sites
    only2 = tmp_path / "prev2"
    shutil.copytree(a, only2)
    os.remove(only2 / "manifest.json")
    root = json.loads((only2 / c.MANIFEST_ROOT).read_text())
    root["files"]["index.json"]["bytes"] *= 1000                       # la raíz de un sitio anterior enorme (la huella de los trozos sigue valiendo)
    (only2 / c.MANIFEST_ROOT).write_text(json.dumps(root))
    errors, _w = _check(b, only2, expect_prev=True)
    assert any("menos del" in e for e in errors)


def test_un_trozo_que_no_casa_con_la_raiz_deja_el_sitio_anterior_inutilizable(two_sites, tmp_path):
    a, b = two_sites
    only2 = tmp_path / "prev2"
    shutil.copytree(a, only2)
    os.remove(only2 / "manifest.json")
    shard = next(p for p in (only2 / "s").iterdir() if (p / "manifest.json").exists()) / "manifest.json"
    shard.write_bytes(shard.read_bytes() + b" ")
    assert sc._prev_manifest(str(only2)) is None
    errors, _w = _check(b, only2, expect_prev=True)
    assert any("se esperaba un sitio anterior" in e for e in errors)
    errors, warnings = _check(b, only2, expect_prev=False)
    assert errors == [] and any("primer run" in w for w in warnings)
