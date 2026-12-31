"""Activación del tramo 1 (14-12-2026): las 99 filas `dormant` de la lista `tramo1-mcap@2026-12-04` pasan a `active`. La sonda manual del 14-12 (sobre `main`
d10ca79: 100 símbolos, 99 OK, 1 EMPTY) las dio todas en OK con nombre, bolsa, tipo EQUITY y divisa coherentes; el único EMPTY fue `ROG.SW` (Roche, fila anterior ya
retirada), que SIGUE `dormant`. Lo único que cambia en el registro es `"status":"dormant"` → `"status":"active"` en esas 99 filas (el `tier` `warm` y todo lo
demás, igual): lo fija la huella del registro de `main` con esos 99 estados devueltos a como estaban.

Qué se prueba (informe: auditorias/FIXES_ACTIVAR_TRAMO1.md):
  (a) registro: exactamente 99 filas pasan a `active`, ROG.SW sigue `dormant`, el resto es idéntico a `main` (huella + controles negativos en memoria);
  (b) límites: 358 filas ≤ 400 (MAX_REGISTRY_SYMBOLS), cupo de altas largas BACKFILL_MAX_PER_RUN = 80 por run → el alta ocurre en 2 runs (80 + 19), sin que
      ningún run pase de su presupuesto (sitio «publicado» simulado, Yahoo simulado);
  (c) validador: sanity_check_v2.check_site pasa sin errores con el registro activado en los 3 momentos (antes del alta, tras el run 1, tras el run 2);
  (d) equivalencia: los símbolos activos anteriores publican EXACTAMENTE lo mismo antes y después (control negativo: se pone en rojo si alguno cambia).
Todo con Yahoo simulado (tests/v2_world.py): demuestra la mecánica, no el comportamiento de Yahoo real."""
import hashlib
import json
import math
import os
import pathlib
from datetime import date, datetime, timedelta, timezone

import pytest

import feed_v2 as f2
import feed_v2_common as c
from registro_base import registro_sin_top800
import sanity_check_v2 as sc
from test_tramo1 import LID, RETIRADA, TRAMO1
from v2_world import gen, install_world, jl

ROOT = pathlib.Path(__file__).resolve().parent.parent
# REQUISITO CAMBIADO (top 800): se mira el registro sin las tandas top800 (tests/registro_base.py).
REGISTRY = registro_sin_top800()

# sha256 del registro de `main` d10ca79 (json canónico: claves ordenadas, sin espacios, UTF-8), con las 99 en `dormant`. Calculado con
# `git show d10ca79:registry.json`.
HUELLA_MAIN = "49bb95d33a7be289d3fec7b580599368665689a81f090ea88e714ad15f774cc3"
FILAS = 358
SEG_POR_PETICION = 0.46          # medido en real el 19-11 (docs/AMPLIAR_UNIVERSO.md § 4); estimación, no medida de este test
T0 = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)      # lunes; fecha de la sonda
FIN_DATOS = date(2026, 12, 11)                               # última barra «de ayer» (viernes)
# REQUISITO CAMBIADO (index/health por trozos): los trozos dicen lo mismo que los enteros (lo exige el validador), que son los que se comparan fila a fila.
GLOBALES = {"index.json", "health.json", "manifest.json", c.MANIFEST_ROOT, "index-root.json", "index/000.json", "health-root.json", "health/000.json"}


def _raw():
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def _huella(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def problemas_frente_a_main(doc):
    """Qué difiere del registro esperado tras la activación. Vacío = correcto. Lo usan el test y los controles negativos."""
    out = []
    by = {r["symbol"]: r for r in doc["symbols"]}
    for s in TRAMO1:
        if s not in by or by[s]["status"] != "active":
            out.append("%s no está active" % s)
    if by.get(RETIRADA, {}).get("status") != "dormant":
        out.append("%s no está dormant" % RETIRADA)
    back = json.loads(json.dumps(doc))
    for r in back["symbols"]:
        if r["symbol"] in TRAMO1:
            r["status"] = "dormant"                       # estado en `main`
    if _huella(back) != HUELLA_MAIN:
        out.append("cambia algo más que esos 99 estados")
    return out


# ------------------------------------------------------------------ (a) el registro
def test_el_registro_real_activa_las_99_mantiene_rog_sw_dormant_y_no_cambia_nada_mas():
    assert problemas_frente_a_main(_raw()) == []


def test_las_99_activas_conservan_tier_divisa_unidad_y_anotacion_y_solo_rog_sw_sigue_dormant():
    rows = c.load_registry(REGISTRY)
    by = {r["symbol"]: r for r in rows}
    assert len(rows) == FILAS and [r["symbol"] for r in rows if LID in (r.get("lists") or {})] == TRAMO1
    for s in TRAMO1:
        r = by[s]
        assert (r["kind"], r["tier"], r["unit"], r["status"], r["fail_streak"], r["lists"]) == ("yahoo", "warm", "currency", "active", 0, {LID: None}), s
    assert [r["symbol"] for r in rows if r["status"] != "active"] == [RETIRADA]            # la única no activa
    assert by[RETIRADA]["tier"] == "cold" and by[RETIRADA]["status"] == "dormant" and "lists" not in by[RETIRADA]
    assert c.registry_problems(_raw()) == []


def test_exactamente_99_filas_cambian_de_estado_frente_a_main_y_solo_el_estado():
    """Comparación fila a fila con el registro de `main` reconstruido desde la huella-base: se compara contra el propio registro con los estados devueltos."""
    doc = _raw()
    back = json.loads(json.dumps(doc))
    cambian = []
    for r in back["symbols"]:
        if r["symbol"] in TRAMO1:
            cambian.append(r["symbol"])
            r["status"] = "dormant"
    assert cambian == TRAMO1 and len(cambian) == 99
    assert _huella(back) == HUELLA_MAIN and _huella(doc) != HUELLA_MAIN


def test_la_sonda_por_defecto_ya_solo_veria_rog_sw():
    import symbol_probe as sp
    assert [e["symbol"] for e in sp.select(c.load_registry(REGISTRY))] == [RETIRADA]


def _mut(fn):
    doc = _raw()
    fn({r["symbol"]: r for r in doc["symbols"]}, doc)
    return problemas_frente_a_main(doc)


def test_control_negativo_rog_sw_se_activa():
    # ROG.SW está `dormant` también en `main`, así que además cambia la huella: salen las dos reglas.
    assert _mut(lambda by, d: by[RETIRADA].update(status="active")) == ["%s no está dormant" % RETIRADA, "cambia algo más que esos 99 estados"]


def test_control_negativo_una_de_las_99_sin_activar():
    assert _mut(lambda by, d: by["ANET"].update(status="dormant")) == ["ANET no está active"]
    assert _mut(lambda by, d: by["PNC"].update(status="dormant")) == ["PNC no está active"]


def test_control_negativo_una_fila_de_mas_o_un_campo_cambiado():
    nueva = dict(_raw()["symbols"][0], symbol="ZZZ", name="Fila de mas")
    assert _mut(lambda by, d: d["symbols"].append(nueva)) == ["cambia algo más que esos 99 estados"]
    assert _mut(lambda by, d: by["GOOGL"].update(status="dormant")) == ["cambia algo más que esos 99 estados"]
    assert _mut(lambda by, d: by["ANET"].update(tier="hot")) == ["cambia algo más que esos 99 estados"]
    assert _mut(lambda by, d: by["CBA.AX"].update(currency="USD")) == ["cambia algo más que esos 99 estados"]
    assert _mut(lambda by, d: by["KKR"].update(name="KKR & Co.")) == ["cambia algo más que esos 99 estados"]
    assert _mut(lambda by, d: by["8306.T"].update(lists={LID: 3})) == ["cambia algo más que esos 99 estados"]
    assert _mut(lambda by, d: d["lists"]["top50-mcap@2026-11-27"].update(source="https://example.com/")) == ["cambia algo más que esos 99 estados"]
    assert _mut(lambda by, d: d["symbols"].reverse()) == ["cambia algo más que esos 99 estados"]


def test_control_la_huella_es_la_del_registro_de_main_y_no_la_de_la_rama():
    """La huella base debe ser la de `git show d10ca79:registry.json`; si alguien la recalcula sobre un registro ya estropeado, esto no lo detecta (por eso
    el informe la cruza con `git show`, independiente de este fichero)."""
    assert len(HUELLA_MAIN) == 64 and _huella(_raw()) != HUELLA_MAIN


# ------------------------------------------------------------------ (b)(c)(d) de extremo a extremo (Yahoo simulado)
def _ficheros(out):
    base = pathlib.Path(out) / "v2"
    return {os.path.relpath(os.path.join(d, f), base).replace(os.sep, "/"): os.path.join(d, f) for d, _s, fs in os.walk(base) for f in fs}


def _sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _propio(rel, nuevas):
    """¿El fichero es de uno de los símbolos nuevos (s/<SYM>/…)? Los demás son los «anteriores» (y los globales, que se tratan aparte)."""
    p = rel.split("/")
    return len(p) > 1 and p[0] == "s" and p[1] in nuevas


def diferencias(antes, despues, nuevas):
    """Compara dos sitios v2 («antes» = registro de main; «después» = registro con las 99 activas) y devuelve lo que difiere en lo que NO es de las `nuevas`.
    Vacío = los símbolos anteriores (y crypto, macro, news) publican EXACTAMENTE lo mismo, byte a byte. Lo único que se deja distinto, a propósito: lo que
    es de las `nuevas` y los 4 ficheros globales de contabilidad (index, health, manifest, manifest-root), que se comparan fila a fila sin las `nuevas`."""
    nuevas = set(nuevas)
    out = []
    fa, fd = _ficheros(antes), _ficheros(despues)
    ra = {r for r in fa if r not in GLOBALES and not _propio(r, nuevas)}
    rd = {r for r in fd if r not in GLOBALES and not _propio(r, nuevas)}
    out += ["solo antes: %s" % r for r in sorted(ra - rd)] + ["solo después: %s" % r for r in sorted(rd - ra)]
    out += ["distinto: %s" % r for r in sorted(ra & rd) if _sha(fa[r]) != _sha(fd[r])]

    def j(sitio, rel):
        with open(os.path.join(sitio, "v2", *rel.split("/")), encoding="utf-8") as fh:
            return json.load(fh)

    ia, idd = j(antes, "index.json"), j(despues, "index.json")
    if {k: v for k, v in ia.items() if k != "symbols"} != {k: v for k, v in idd.items() if k != "symbols"}:
        out.append("index.json: cambia algo más que las filas")
    if [r for r in ia["symbols"] if r["s"] not in nuevas] != [r for r in idd["symbols"] if r["s"] not in nuevas]:
        out.append("index.json: cambia una fila de un símbolo anterior")
    ha, hd = j(antes, "health.json"), j(despues, "health.json")
    if {s: v for s, v in ha["symbols"].items() if s not in nuevas} != {s: v for s, v in hd["symbols"].items() if s not in nuevas}:
        out.append("health.json: cambia el estado de un símbolo anterior")
    ma, md = j(antes, "manifest.json"), j(despues, "manifest.json")
    if {r: v for r, v in ma["files"].items() if not _propio(r, nuevas) and r not in GLOBALES} != \
            {r: v for r, v in md["files"].items() if not _propio(r, nuevas) and r not in GLOBALES}:
        out.append("manifest.json: cambia la huella de un fichero anterior")
    qa, qd = j(antes, c.MANIFEST_ROOT), j(despues, c.MANIFEST_ROOT)
    pa = {r: v for r, v in qa["files"].items() if r not in GLOBALES}
    pd = {r: v for r, v in qd["files"].items() if r not in GLOBALES}
    if pa != pd or {s: v for s, v in qa["symbols"].items() if s not in nuevas} != {s: v for s, v in qd["symbols"].items() if s not in nuevas}:
        out.append("manifest-root.json: cambia la huella de un trozo o fichero anterior")
    return out


def _largas(calls):
    return [s for s, p, i in calls if i == "1d" and p in ("5y", "10y")]


@pytest.fixture(scope="module")
def escenario(tmp_path_factory):
    """El mismo mundo simulado, tres historias desde el mismo sitio «publicado» hoy (P: registro de `main`, 3 runs de alta de los 240 activos de entonces):
      antes  = registro de `main` (las 99 `dormant`), runs 1-3 de la rama de «lo que pasaría sin activar»;
      despues = registro activado: run 1 (80 altas largas), run 2 (las 19 restantes), run 3 (régimen);
      malo   = control negativo: como el run 1 de `despues` pero con el precio de AAPL ×1,3 (un símbolo anterior cambia)."""
    tmp = tmp_path_factory.mktemp("tramo1")
    mp = pytest.MonkeyPatch()
    try:
        w = install_world(mp)
        rows, lists = c.load_registry_doc(REGISTRY)
        main_rows = [dict(r, status="dormant") if r["symbol"] in TRAMO1 else r for r in rows]
        w.decl = {e["symbol"]: e for e in rows}
        w.end = FIN_DATOS
        w.fail.add(RETIRADA)                                           # como en Yahoo real: 404 (aquí no se pide, está dormant)
        d = {"rows": rows, "main_rows": main_rows, "lists": lists, "calls": {}, "runs": {}, "dirs": {}}

        def run(nombre, reg, prev, t):
            w.calls.clear()
            out, r = gen(tmp, nombre, prev=prev, now=t, registry=reg, lists=lists)
            d["calls"][nombre], d["runs"][nombre], d["dirs"][nombre] = list(w.calls), r, out
            return out

        prev, t = None, T0
        for k in range(3):                                             # sitio publicado hoy: 240 activos = 3 runs de 80
            prev = run("P%d" % k, main_rows, prev, t)
            t += timedelta(hours=1)
        d["P"], d["t1"] = prev, t + timedelta(hours=20)
        d["t2"], d["t3"] = d["t1"] + timedelta(hours=21), d["t1"] + timedelta(hours=42)
        for lado, reg in (("B", main_rows), ("A", rows)):
            p = prev
            for k, tk in enumerate((d["t1"], d["t2"], d["t3"]), 1):
                p = run("%s%d" % (lado, k), reg, p, tk)
        # «Dos veces seguidas», como las lanzará el dueño a mano: el run 2 una hora después del run 1 (los 80 ya dados de alta, `warm`, aún no tocan).
        d["t2r"] = d["t1"] + timedelta(hours=1)
        run("A2r", rows, d["dirs"]["A1"], d["t2r"])
        w.scale["AAPL"] = 1.3                                          # control negativo: un símbolo anterior publica otra cosa
        run("X1", rows, prev, d["t1"])
        w.scale.clear()
        yield d
    finally:
        mp.undo()


def test_limites_registro_cupo_y_alta_en_dos_runs_sin_pasar_del_presupuesto(escenario):
    d = escenario
    rows = d["rows"]
    # REQUISITO CAMBIADO (ESCALA_V2, bloque 3): el tope pasa de 400 a 1.000 (antes: 42 filas de margen, un tramo 2 no cabía). El registro no cambia; un
    # tramo 2 sigue necesitando decisión del dueño por la regla de parada y el tiempo de Yahoo (docs/AMPLIAR_UNIVERSO.md § 5).
    assert len(rows) == FILAS <= c.MAX_REGISTRY_SYMBOLS == 1900 and c.MAX_REGISTRY_SYMBOLS - len(rows) == 1542
    assert f2.BACKFILL_MAX_PER_RUN == 80 and math.ceil(len(TRAMO1) / f2.BACKFILL_MAX_PER_RUN) == 2
    nuevas = set(TRAMO1)
    l1, l2, l3 = (_largas(d["calls"][k]) for k in ("A1", "A2", "A3"))
    # Run 1: exactamente el cupo, todo de las 99 (los demás ya estaban publicados). Run 2: las 19 restantes. Run 3: nada que dar de alta.
    assert len(l1) == 80 and set(l1) <= nuevas and len(set(l1)) == 80
    assert len(l2) == 19 and set(l2) <= nuevas and not set(l1) & set(l2)
    assert set(l1) | set(l2) == nuevas and l3 == []
    assert [d["runs"][k].stats["backfilled"] for k in ("A1", "A2", "A3")] == [80, 19, 0]
    assert [d["runs"][k].stats["deferred"] for k in ("A1", "A2", "A3")] == [19, 0, 0]          # en el run 1 quedan aplazadas 19 por el cupo
    assert [d["runs"][k].stats["failed"] for k in ("A1", "A2", "A3")] == [0, 0, 0]
    # Sin activar (mismo mundo, misma hora) no hay ninguna descarga larga: el efecto es exactamente el de las 99.
    assert all(_largas(d["calls"][k]) == [] for k in ("B1", "B2", "B3"))
    # Peticiones: run 1 = +80 (altas); runs 2 y 3 = +99 (las 80 ya publicadas y las 19 del alta, o las 99 en régimen: 1 diaria por warm).
    extra = [len(d["calls"]["A%d" % k]) - len(d["calls"]["B%d" % k]) for k in (1, 2, 3)]
    assert extra == [80, 97, 94]                                # solo las que han tenido un cierre desde su última descarga
    assert not [x for x in d["calls"]["A3"] if x[0] == RETIRADA]                                # ROG.SW (dormant) nunca se pide
    pico = max(len(d["calls"]["A%d" % k]) for k in (1, 2, 3))
    assert pico * SEG_POR_PETICION < f2.V2_YAHOO_BUDGET_SECONDS * 0.25                          # ≈ 170 s frente a 780 s: muy por debajo del presupuesto
    for k in ("A1", "A2", "A3"):                                                                # el generador no se quedó sin presupuesto ni abandonó Yahoo
        h = jl(d["dirs"][k], "health.json")["run"]
        assert h["budget_exhausted"] is False and h["yahoo_abandoned"] is False and h["yahoo_rate_limited"] == 0, k
    # Tamaños (cota superior: serie sintética con 6 decimales).
    mani = os.path.getsize(os.path.join(d["dirs"]["A3"], "v2", "manifest.json"))
    tot = d["runs"]["A3"].total_bytes
    assert mani < 0.8 * c.MAX_BYTES["manifest"] and tot < 0.8 * c.MAX_SITE_BYTES and len(_ficheros(d["dirs"]["A3"])) < 0.8 * c.MAX_SITE_FILES
    if os.environ.get("V2_MEASURE"):
        print("\n  peticiones: antes %s | después %s ; largas %s ; manifest.json %d B (%.1f %%); sitio %d B; ficheros %d" % (
            [len(d["calls"]["B%d" % k]) for k in (1, 2, 3)], [len(d["calls"]["A%d" % k]) for k in (1, 2, 3)], [len(_largas(d["calls"]["A%d" % k])) for k in (1, 2, 3)],
            mani, 100 * mani / c.MAX_BYTES["manifest"], tot, len(_ficheros(d["dirs"]["A3"]))))


def test_lanzados_dos_veces_seguidas_el_run_2_da_de_alta_exactamente_las_19_restantes_sin_repetir_nada(escenario):
    """El dueño lanza el workflow a mano dos veces seguidas: el run 2 (una hora después) solo baja las 19 que el cupo aplazó, y solo esas."""
    import sanity_check_v2 as sc
    d = escenario
    l1, l2r = _largas(d["calls"]["A1"]), _largas(d["calls"]["A2r"])
    assert len(l2r) == 19 and set(l2r) == set(TRAMO1) - set(l1) and d["runs"]["A2r"].stats["backfilled"] == 19
    # las 80 del run 1 son `warm` y aún no tocan: no se vuelven a pedir ni de forma corta
    pedidas = {s for s, _p, _i in d["calls"]["A2r"]}
    assert not (set(l1) & pedidas), sorted(set(l1) & pedidas)[:5]
    assert d["runs"]["A2r"].stats["deferred"] == 0 and d["runs"]["A2r"].stats["failed"] == 0
    assert all((pathlib.Path(d["dirs"]["A2r"]) / "v2" / "s" / s / "latest.json").is_file() for s in TRAMO1)
    errs, _w = sc.check_site(os.path.join(d["dirs"]["A2r"], "v2"), d["rows"], os.path.join(d["dirs"]["A1"], "v2"), today=d["t2r"].date(), expect_prev=True, lists=d["lists"])
    assert errs == []


def test_el_run_1_publica_80_de_las_99_el_run_2_las_19_restantes_y_el_indice_lo_refleja(escenario):
    d = escenario
    nuevas = set(TRAMO1)

    def estado(k):
        idx = {r["s"]: r for r in jl(d["dirs"][k], "index.json")["symbols"]}
        pub = {s for s in nuevas if (pathlib.Path(d["dirs"][k]) / "v2" / "s" / s / "latest.json").is_file()}
        return idx, pub

    idx0, pub0 = estado("P2")
    assert pub0 == set() and all(idx0[s]["status"] == "dormant" and idx0[s]["as_of"] is None for s in nuevas)          # hoy: las 99 sin publicar
    idx1, pub1 = estado("A1")
    assert len(pub1) == 80 and pub1 == set(_largas(d["calls"]["A1"]))
    assert all(idx1[s]["status"] == "active" and idx1[s]["as_of"] for s in pub1)
    assert all(idx1[s]["as_of"] is None for s in nuevas - pub1)                                                         # las 19 aplazadas, aún sin datos
    idx2, pub2 = estado("A2")
    assert pub2 == nuevas and all(idx2[s]["status"] == "active" and idx2[s]["as_of"] for s in nuevas)
    assert idx2[RETIRADA]["status"] == "dormant" and idx2[RETIRADA]["as_of"] is None
    assert not (pathlib.Path(d["dirs"]["A2"]) / "v2" / "s" / RETIRADA).exists()
    for s in sorted(nuevas)[:5]:                                                                                        # una muestra con contenido, no solo existencia
        assert jl(d["dirs"]["A2"], "s/%s/latest.json" % s)["price"] > 0


def test_validador_acepta_el_sitio_con_el_registro_activado_antes_del_alta_y_tras_el_run_1_y_el_run_2(escenario):
    d = escenario
    rows, lists = d["rows"], d["lists"]
    sitio = lambda k: os.path.join(d["dirs"][k], "v2")                                              # noqa: E731
    # 1) antes del alta: el sitio publicado hoy (P) visto con el registro ya activado.
    e0, w0 = sc.check_site(sitio("P2"), rows, None, today=d["t1"].date(), lists=lists)
    # 2) tras el run 1 (con el sitio anterior y la regla EXPECT_PREV del workflow) y 3) tras el run 2.
    e1, w1 = sc.check_site(sitio("A1"), rows, sitio("P2"), today=d["t1"].date(), expect_prev=True, lists=lists)
    e2, w2 = sc.check_site(sitio("A2"), rows, sitio("A1"), today=d["t2"].date(), expect_prev=True, lists=lists)
    e3, w3 = sc.check_site(sitio("A3"), rows, sitio("A2"), today=d["t3"].date(), expect_prev=True, lists=lists)
    assert (e0, e1, e2, e3) == ([], [], [], [])
    # Los avisos cuentan lo que falta (informativo; ningún error). En el mundo simulado hay una base de 16 criptos del registro que el CoinGecko falso no lista
    # (`not_listed`; en real están listadas), que cuentan como «sin publicar» en los tres: se mide lo que añade el tramo 1 sobre esa base (la del run 2, régimen).
    def sin_publicar(w):
        t = [x for x in w if "sin publicar" in x]
        return int(t[0].split()[0]) if t else 0, t

    n0, t0 = sin_publicar(w0)
    n1, t1 = sin_publicar(w1)
    n2, _ = sin_publicar(w2)
    n3, _ = sin_publicar(w3)
    activos = sum(r["status"] == "active" for r in rows)
    assert n3 == n2 and n0 - n2 == 99 and n1 - n2 == 19, (n0, n1, n2, n3)         # 99 sin publicar hoy, 19 tras el run 1, ninguna del tramo tras el run 2
    # Hoy (sitio publicado visto con el registro activado) pasaría del 10 % (aviso con alerta); no es un run real, el validador no corre sobre ese sitio.
    assert t0[0].startswith("%d de %d símbolos activos" % (n0, activos)) and n0 > sc.UNPUBLISHED_ALERT_FRACTION * activos
    # Tras el run 1, incluso con la base pesimista del simulador, quedan por debajo del 10 % de los activos: solo `::warning::`, sin alerta a Healthchecks.
    assert t1[0].startswith("%d símbolos sin publicar en este run" % n1) and n1 <= sc.UNPUBLISHED_ALERT_FRACTION * activos


# ------------------------------------------------------------------ (d) equivalencia
def test_los_simbolos_anteriores_publican_exactamente_lo_mismo_antes_y_despues_en_los_3_runs(escenario):
    d = escenario
    for k in (1, 2, 3):
        assert diferencias(d["dirs"]["B%d" % k], d["dirs"]["A%d" % k], TRAMO1) == [], k
    # No es una comparación vacía: hay miles de ficheros de símbolos anteriores y las nuevas sí hacen distintos los globales.
    assert len([r for r in _ficheros(d["dirs"]["A1"]) if r.startswith("s/") and not _propio(r, set(TRAMO1))]) > 2000
    assert _sha(os.path.join(d["dirs"]["B1"], "v2", "index.json")) != _sha(os.path.join(d["dirs"]["A1"], "v2", "index.json"))


def test_control_negativo_si_un_simbolo_anterior_publica_otra_cosa_la_comparacion_se_pone_en_rojo(escenario):
    d = escenario
    dif = diferencias(d["dirs"]["B1"], d["dirs"]["X1"], TRAMO1)
    assert dif and any("AAPL" in x for x in dif), dif[:5]                                     # el precio cambia en sus ficheros, en su manifiesto y su huella
    assert any(x.startswith("distinto: s/AAPL/") for x in dif)
    assert "manifest.json: cambia la huella de un fichero anterior" in dif


def test_control_negativo_de_la_propia_comparacion_con_sitios_minimos(tmp_path):
    """Sitios de dos ficheros: la comparación detecta cada tipo de diferencia en un símbolo anterior y deja pasar lo que es de las nuevas."""
    def sitio(nombre, a="1", extra=None, indice=("AAPL", "ANET"), estado="ok", hash_="h"):
        base = tmp_path / nombre / "v2"
        (base / "s" / "AAPL").mkdir(parents=True)
        (base / "s" / "AAPL" / "latest.json").write_text(a)
        if extra:
            (base / "s" / extra[0]).mkdir(parents=True, exist_ok=True)
            (base / "s" / extra[0] / "latest.json").write_text(extra[1])
        (base / "index.json").write_text(json.dumps({"symbols": [{"s": s, "as_of": None} for s in indice]}))
        (base / "health.json").write_text(json.dumps({"symbols": {"AAPL": {"st": estado}}}))
        (base / "manifest.json").write_text(json.dumps({"files": {"s/AAPL/latest.json": {"sha256": hash_}}}))
        (base / c.MANIFEST_ROOT).write_text(json.dumps({"files": {}, "symbols": {"AAPL": {"sha256": hash_}}}))
        return str(tmp_path / nombre)

    base = sitio("base")
    assert diferencias(base, sitio("igual"), ["ANET"]) == []
    assert diferencias(base, sitio("con_nueva", extra=("ANET", "x"), indice=("AAPL", "ANET", "ZZZ")), ["ANET", "ZZZ"]) == []     # lo de las nuevas no cuenta
    assert diferencias(base, sitio("byte", a="2"), ["ANET"]) == ["distinto: s/AAPL/latest.json"]
    assert diferencias(base, sitio("extra", extra=("MSFT", "x")), ["ANET"]) == ["solo después: s/MSFT/latest.json"]
    assert diferencias(base, sitio("fila", indice=("AAPL",)), ["ANET"]) == []                                            # falta una fila de una NUEVA: permitido
    assert diferencias(base, sitio("fila2", indice=("ANET",)), ["ANET"]) == ["index.json: cambia una fila de un símbolo anterior"]
    assert diferencias(base, sitio("salud", estado="stale"), ["ANET"]) == ["health.json: cambia el estado de un símbolo anterior"]
    assert "manifest.json: cambia la huella de un fichero anterior" in diferencias(base, sitio("huella", hash_="otra"), ["ANET"])
