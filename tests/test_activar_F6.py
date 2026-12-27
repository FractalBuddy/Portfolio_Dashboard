"""Activación F6 (29-11-2026): las 10 filas `dormant` que dieron OK en la sonda manual del 29-11 (sobre `main` a3009dd) pasan a `active`, y `ROG.SW`
(Roche, Genussschein; `EMPTY`: Yahoo 404 «Quote not found», también el 20-11) deja de estar activa: vuelve a `dormant` («el dueño lo pausó»,
docs/CONTRATO_FEED_V2.md §2; `invalid` no se escribe a mano, docs/AMPLIAR_UNIVERSO.md §1). Roche se queda con `RO.SW` (puesto 33 del top 50).
Nada más cambia en el registro: lo fija la huella del registro de `main` con esos 11 estados devueltos a como estaban.
Informe: auditorias/FIXES_ACTIVAR_F6.md."""
import hashlib
import json
import os
import pathlib
from datetime import datetime, timezone

import feed_v2_common as c
from registro_base import registro_sin_top800

ROOT = pathlib.Path(__file__).resolve().parent.parent
# REQUISITO CAMBIADO (top 800): se mira el registro sin las tandas top800 (tests/registro_base.py).
REGISTRY = registro_sin_top800()

# Las 10 de la sonda del 29-11 (todas `warm`; el tier no cambia).
ACTIVADAS = ("ENPH", "ORSTED.CO", "GOOG", "ANT", "601939.SS", "RO.SW", "TCEHY", "688825.SS", "NVS", "AZN")
RETIRADA = "ROG.SW"
# Estados en `main` a3009dd de las 11 filas que cambian.
ESTADO_EN_MAIN = dict({s: "dormant" for s in ACTIVADAS}, **{RETIRADA: "active"})
# sha256 del registro de `main` a3009dd (json canónico: claves ordenadas, sin espacios, UTF-8). Calculado con `git show a3009dd:registry.json`.
HUELLA_MAIN = "2b5e42beb434fe583bd6969fe3e362880eb3640e0e3684ee9dab60ef7d9b0e6a"
# Parejas que la decisión A del dueño (29-11) mantiene con las dos líneas activas.
PAREJAS = {"GOOG": "GOOGL", "TCEHY": "0700.HK", "NVS": "NOVN.SW", "AZN": "AZN.L"}
LID = "top50-mcap@2026-11-27"
NOW_F6 = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
# REQUISITO CAMBIADO (tramo 1, auditorias/FIXES_TRAMO1.md): el registro gana 99 filas `dormant` anotadas con esta lista (sin publicarla). Las aserciones
# de este fichero se hacen sobre el registro SIN esas filas (igual de estrictas que antes); las 99 las fija tests/test_tramo1.py.
TRAMO1_LID = "tramo1-mcap@2026-12-04"


def _sin_tramo1(doc):
    return dict(doc, symbols=[r for r in doc["symbols"] if TRAMO1_LID not in (r.get("lists") or {})])


def _raw():
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def _huella(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def problemas_frente_a_main(doc):
    """Qué difiere del registro esperado tras la activación. Vacío = correcto. Lo usan el test y los controles negativos."""
    out = []
    by = {r["symbol"]: r for r in doc["symbols"]}
    for s in ACTIVADAS:
        if s not in by or by[s]["status"] != "active":
            out.append("%s no está active" % s)
    if RETIRADA not in by or by[RETIRADA]["status"] != "dormant":
        out.append("%s no está dormant" % RETIRADA)
    back = _sin_tramo1(json.loads(json.dumps(doc)))       # REQUISITO CAMBIADO (tramo 1): antes, `doc` entero
    for r in back["symbols"]:
        if r["symbol"] in ESTADO_EN_MAIN:
            r["status"] = ESTADO_EN_MAIN[r["symbol"]]
    if _huella(back) != HUELLA_MAIN:
        out.append("cambia algo más que esos 11 estados")
    return out


# ------------------------------------------------------------------ el registro
def test_el_registro_real_activa_las_10_retira_rog_sw_y_no_cambia_nada_mas():
    assert problemas_frente_a_main(_raw()) == []


def test_las_10_activas_conservan_tier_divisa_y_unidad_y_no_queda_ninguna_otra_dormant():
    # REQUISITO CAMBIADO (tramo 1): sobre el registro sin las 99 filas del tramo 1 (antes, el registro entero; 259 filas).
    rows = [r for r in c.load_registry(REGISTRY) if TRAMO1_LID not in (r.get("lists") or {})]
    by = {r["symbol"]: r for r in rows}
    for s in ACTIVADAS:
        assert (by[s]["kind"], by[s]["tier"], by[s]["status"], by[s]["fail_streak"]) == ("yahoo", "warm", "active", 0), s
    assert [r["symbol"] for r in rows if r["status"] != "active"] == [RETIRADA]
    assert by[RETIRADA]["tier"] == "cold" and "lists" not in by[RETIRADA]
    assert len(rows) == 259


def test_roche_se_queda_con_ro_sw_en_el_puesto_33_y_la_lista_sigue_valida():
    rows, lists = c.load_registry_doc(REGISTRY)
    by = {r["symbol"]: r for r in rows}
    assert lists[LID]["symbols"][32] == "RO.SW" and by["RO.SW"]["lists"] == {LID: 33}
    assert RETIRADA not in lists[LID]["symbols"]
    assert c.list_problems(lists, rows) == [] and c.registry_problems(_raw()) == []


def test_las_parejas_que_se_mantienen_quedan_con_las_dos_lineas_activas():
    by = {r["symbol"]: r for r in c.load_registry(REGISTRY)}
    for a, b in PAREJAS.items():
        assert by[a]["status"] == "active" and by[b]["status"] == "active", (a, b)


def test_la_sonda_por_defecto_ya_solo_veria_rog_sw():
    import symbol_probe as sp
    # REQUISITO CAMBIADO (tramo 1): sin las 99 filas del tramo 1 (con ellas, la sonda prueba ROG.SW + las 99: tests/test_tramo1.py).
    rows = [r for r in c.load_registry(REGISTRY) if TRAMO1_LID not in (r.get("lists") or {})]
    assert [e["symbol"] for e in sp.select(rows)] == [RETIRADA]


# ------------------------------------------------------------------ controles negativos (mutantes del registro, en memoria)
def _mut(fn):
    doc = _raw()
    fn({r["symbol"]: r for r in doc["symbols"]}, doc)
    return problemas_frente_a_main(doc)


def test_control_negativo_rog_sw_sigue_activa():
    assert _mut(lambda by, d: by[RETIRADA].update(status="active")) == ["%s no está dormant" % RETIRADA]          # la huella devuelve esos 11 estados a los de main: solo salta la regla de estado


def test_control_negativo_una_de_las_10_sin_activar():
    assert _mut(lambda by, d: by["TCEHY"].update(status="dormant")) == ["TCEHY no está active"]


def test_control_negativo_una_fila_de_mas_activada_o_cambiada():
    # Tras activar, ya no queda ninguna otra fila `dormant` que se pudiera activar de más; los equivalentes son: una fila nueva activa, un estado
    # distinto en otra fila o un cambio de tier al activar.
    nueva = dict(_raw()["symbols"][0], symbol="ROG2.SW", name="Fila de mas")
    assert _mut(lambda by, d: d["symbols"].append(nueva)) == ["cambia algo más que esos 11 estados"]
    assert _mut(lambda by, d: by["GOOGL"].update(status="dormant")) == ["cambia algo más que esos 11 estados"]
    assert _mut(lambda by, d: by["ANT"].update(tier="hot")) == ["cambia algo más que esos 11 estados"]
    assert _mut(lambda by, d: by["ENPH"].update(name="Enphase Energy, Inc.")) == ["cambia algo más que esos 11 estados"]


def test_control_la_huella_es_la_del_registro_de_main_con_los_estados_de_main():
    doc = _sin_tramo1(_raw())                                                                # REQUISITO CAMBIADO (tramo 1): antes, `_raw()`
    for r in doc["symbols"]:
        if r["symbol"] in ESTADO_EN_MAIN:
            r["status"] = ESTADO_EN_MAIN[r["symbol"]]
    assert _huella(doc) == HUELLA_MAIN
    assert _huella(_raw()) != HUELLA_MAIN                                                   # el registro de la rama sí es distinto


# ------------------------------------------------------------------ de extremo a extremo (Yahoo simulado)
def _sitio_de_main(world, tmp_path):
    """Sitio «publicado» con el registro de `main` (estados de antes): 3 runs de alta (el cupo de descargas largas es de 80 por run). ROG.SW falla
    siempre (como en Yahoo real: 404), así que no tiene ficheros. Devuelve (filas de la rama, listas, filas de main, carpeta, hora del último run)."""
    from datetime import timedelta

    from v2_world import gen
    rows, lists = c.load_registry_doc(REGISTRY)
    # REQUISITO CAMBIADO (activación del tramo 1, auditorias/FIXES_ACTIVAR_TRAMO1.md): este test mide la activación F6; las 99 filas del tramo 1 (hoy `active`) se
    # devuelven a `dormant` en los DOS lados, como estaban cuando se hizo F6 (antes: `rows` tal cual). Su propia activación la mide tests/test_activar_tramo1.py.
    rows = [dict(r, status="dormant") if TRAMO1_LID in (r.get("lists") or {}) else r for r in rows]
    antes = [dict(r, status=ESTADO_EN_MAIN.get(r["symbol"], r["status"])) for r in rows]
    world.decl = {e["symbol"]: e for e in rows}
    world.end = NOW_F6.date()
    world.fail.add(RETIRADA)
    prev, t = None, NOW_F6
    for k in range(3):
        prev, _ = gen(tmp_path, "alta%d" % k, prev=prev, now=t, registry=antes, lists=lists)
        t += timedelta(hours=1)
    assert not (prev / "v2" / "s" / RETIRADA).exists()
    return rows, lists, antes, prev, t + timedelta(hours=20)


def _ficheros(out):
    base = out / "v2"
    return {os.path.relpath(os.path.join(d, f), base).replace(os.sep, "/") for d, _s, fs in os.walk(base) for f in fs}


def test_e2e_el_siguiente_run_pide_y_publica_las_10_no_pide_rog_sw_y_el_validador_acepta(world, tmp_path):
    import sanity_check_v2 as sc
    from v2_world import gen, jl
    rows, lists, _antes, prev, t = _sitio_de_main(world, tmp_path)
    world.calls.clear()
    out, _ = gen(tmp_path, "rama", prev=prev, now=t, registry=rows, lists=lists)
    pedidos = [s for s, _p, _i in world.calls]
    assert set(ACTIVADAS) <= set(pedidos) and RETIRADA not in pedidos
    idx = {r["s"]: r for r in jl(out, "index.json")["symbols"]}
    for s in ACTIVADAS:
        assert idx[s]["status"] == "active" and idx[s]["as_of"], s
        assert jl(out, "s/%s/latest.json" % s)["price"] > 0, s
    assert idx[RETIRADA]["status"] == "dormant" and idx[RETIRADA]["as_of"] is None
    assert not (out / "v2" / "s" / RETIRADA).exists()
    errs, _w = sc.check_site(os.path.join(out, "v2"), rows, os.path.join(prev, "v2"), today=t.date(), lists=lists)
    assert errs == []


def test_limites_antes_y_despues_con_el_mismo_mundo(world, tmp_path):
    """Mismo sitio publicado, mismo Yahoo simulado, misma hora (run diario hot + warm): siguiente run con el registro de `main` frente al de la rama.
    `V2_MEASURE=1 pytest -s tests/test_activar_F6.py -k limites` imprime las cifras del informe."""
    from v2_world import gen
    rows, lists, antes, prev, t = _sitio_de_main(world, tmp_path)
    res = {}
    for label, reg in (("antes", antes), ("despues", rows)):
        world.calls.clear()
        out, run = gen(tmp_path, label, prev=prev, now=t, registry=reg, lists=lists)
        files = _ficheros(out)
        res[label] = (list(world.calls), files, os.path.getsize(out / "v2" / "manifest.json"), run.total_bytes)
    (ca, fa, ma, ba), (cd, fd, md, bd) = res["antes"], res["despues"]
    nuevos = fd - fa
    assert {p.split("/")[1] for p in nuevos} == set(ACTIVADAS)                               # solo aparecen ficheros de las 10
    assert fa - fd == set()                                                                  # no desaparece nada (ROG.SW no tenía ficheros)
    de_las_10 = [x for x in cd if x[0] in ACTIVADAS]
    assert len(de_las_10) == len(ACTIVADAS) and all(p == "10y" for _s, p, _i in de_las_10)  # una descarga larga por símbolo, una sola vez
    rog = sum(x[0] == RETIRADA for x in ca)
    assert len(cd) - len(ca) == len(ACTIVADAS) - rog and not any(x[0] == RETIRADA for x in cd)
    assert md < 0.8 * c.MAX_BYTES["manifest"]
    if os.environ.get("V2_MEASURE"):
        tope = c.MAX_BYTES["manifest"]
        print("\n  peticiones %d -> %d (+%d de las 10, -%d de ROG.SW); ficheros %d -> %d (+%d); bytes %d -> %d; manifest.json %d -> %d B (tope %d: %.1f %% -> %.1f %%)" % (
            len(ca), len(cd), len(de_las_10), rog, len(fa), len(fd), len(nuevos), ba, bd, ma, md, tope, 100 * ma / tope, 100 * md / tope))
        print("  nuevos por símbolo: " + ", ".join("%s %d" % (s, sum(p.split("/")[1] == s for p in nuevos)) for s in ACTIVADAS))
