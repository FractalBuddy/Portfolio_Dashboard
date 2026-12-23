"""Equivalencia del tramo 1: ¿qué cambia en lo PUBLICADO al añadir filas `dormant` al registro? (sin red: Yahoo/CoinGecko simulados, los de tests/v2_world.py)

Genera el sitio v2 con el registro de una referencia git (por defecto `main`) y con el registro del árbol de trabajo, en la MISMA secuencia de runs y con
los mismos relojes (3 runs de alta, porque el cupo de descargas largas es 80 por run, y 1 run diario de hot + warm), y compara fichero a fichero, byte a byte.

Veredicto esperado con N filas `dormant` nuevas (equivalencia acotada, decidida por el dueño el 13-12-2026):
  * todos los ficheros de datos (s/**, crypto, macro, news) idénticos byte a byte; ningún fichero nuevo ni retirado;
  * index.json: idéntico salvo las N filas nuevas, todas con status "dormant" y as_of null;
  * health.json: idéntico salvo counts.registry (+N) y N entradas nuevas en `symbols` (estado inicial, sin last_ok/last_try);
  * manifest.json / manifest-root.json: solo cambian las huellas de index.json y health.json (y total_bytes por su tamaño).
Control negativo (--activar SYM): con una fila activada la comparación DEBE fallar (aparecen ficheros s/SYM/** y cambian los datos de su fila).

Uso:  python auditorias/logs_tramo1/equivalencia_tramo1.py [--ref main] [--activar ANET]
Sale con 0 si el veredicto es «equivalente (acotada)» y con 1 si no.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import pytest  # noqa: E402

import feed_v2 as f2  # noqa: E402
import feed_v2_common as c  # noqa: E402
import v2_world  # noqa: E402

RUNS = (("alta1", 0), ("alta2", 1), ("alta3", 1), ("alta4", 1), ("diario_hot_warm", 21))
GLOBAL_OK = {"index.json", "health.json", "manifest.json", "manifest-root.json"}


def registry_from_text(text, path):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return c.load_registry_doc(path)


def run_sequence(rows, lists, base):
    mp = pytest.MonkeyPatch()
    try:
        world = v2_world.install_world(mp)
        world.decl = {e["symbol"]: e for e in rows}
        mp.setattr(c, "MAX_REGISTRY_SYMBOLS", c.MAX_REGISTRY_SYMBOLS)
        prev, t, outs, calls = None, v2_world.NOW, [], []
        for name, hours in RUNS:
            t += timedelta(hours=hours)
            world.calls.clear()
            out = os.path.join(base, name)
            f2.generate(rows, os.path.join(out, "v2"), os.path.join(prev, "v2") if prev else None, now=t, lists=lists)
            outs.append(out)
            calls.append(len(world.calls))
            prev = out
        return outs, calls
    finally:
        mp.undo()


def files(root):
    res = {}
    base = os.path.join(root, "v2")
    for d, _, fs in os.walk(base):
        for f in fs:
            p = os.path.join(d, f)
            with open(p, "rb") as fh:
                res[os.path.relpath(p, base).replace(os.sep, "/")] = hashlib.sha256(fh.read()).hexdigest()
    return res


def load(root, rel):
    with open(os.path.join(root, "v2", *rel.split("/")), encoding="utf-8") as fh:
        return json.load(fh)


def compare(a_root, b_root, added):
    """Lista de violaciones de la equivalencia acotada (vacía = equivalente) y resumen de qué difiere."""
    fa, fb = files(a_root), files(b_root)
    bad, diff = [], sorted(r for r in set(fa) | set(fb) if fa.get(r) != fb.get(r))
    for r in diff:
        if r not in fa or r not in fb:
            bad.append("fichero %s: %s" % ("nuevo" if r not in fa else "retirado", r))
        elif r not in GLOBAL_OK:
            bad.append("datos distintos: %s" % r)
    ia, ib = load(a_root, "index.json"), load(b_root, "index.json")
    rest = [x for x in ib["symbols"] if x["s"] not in added]
    new = [x for x in ib["symbols"] if x["s"] in added]
    if dict(ib, symbols=rest) != ia:
        bad.append("index.json cambia algo más que las filas nuevas")
    if sorted(x["s"] for x in new) != sorted(added):
        bad.append("index.json no lleva exactamente las filas nuevas")
    if any(x["status"] != "dormant" or x["as_of"] is not None for x in new):
        bad.append("index.json: alguna fila nueva no es dormant con as_of null")
    ha, hb = load(a_root, "health.json"), load(b_root, "health.json")
    hb2 = json.loads(json.dumps(hb))
    hb2["counts"]["registry"] -= len(added)
    for s in added:
        hb2["symbols"].pop(s, None)
    ha2 = json.loads(json.dumps(ha))
    for d in (ha2, hb2):
        d["run"].pop("duration_s", None)                 # reloj de pared: distinto en cada run aunque no cambie nada
    if hb2 != ha2:
        bad.append("health.json cambia algo más que counts.registry y las entradas nuevas")
    if any(set(hb["symbols"].get(s, {})) & {"last_ok", "last_try"} for s in added):
        bad.append("health.json: alguna fila nueva se ha pedido a Yahoo")
    ma, mb = load(a_root, "manifest.json"), load(b_root, "manifest.json")
    mfa = {k: v for k, v in ma["files"].items() if k not in GLOBAL_OK}
    mfb = {k: v for k, v in mb["files"].items() if k not in GLOBAL_OK}
    if mfa != mfb or set(ma["files"]) != set(mb["files"]):
        bad.append("manifest.json cambia huellas de ficheros de datos")
    ra, rb = load(a_root, "manifest-root.json"), load(b_root, "manifest-root.json")
    if ra["symbols"] != rb["symbols"] or {k: v for k, v in ra["files"].items() if k not in GLOBAL_OK} != \
            {k: v for k, v in rb["files"].items() if k not in GLOBAL_OK} or set(ra["files"]) != set(rb["files"]):
        bad.append("manifest-root.json cambia huellas de trozos o de ficheros de datos")
    return bad, diff


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="main")
    ap.add_argument("--activar", default=None, help="control negativo: activa esta fila en una copia en memoria del registro nuevo")
    a = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="equiv_tramo1_")
    old_text = subprocess.check_output(["git", "-C", ROOT, "show", "%s:registry.json" % a.ref]).decode("utf-8")
    new_text = open(os.path.join(ROOT, "registry.json"), encoding="utf-8").read()
    rows_a, lists_a = registry_from_text(old_text, os.path.join(tmp, "reg_ref.json"))
    rows_b, lists_b = registry_from_text(new_text, os.path.join(tmp, "reg_new.json"))
    if a.activar:
        rows_b = [dict(r, status="active") if r["symbol"] == a.activar else r for r in rows_b]
    added = sorted({r["symbol"] for r in rows_b} - {r["symbol"] for r in rows_a})
    print("registro %s: %d filas; registro nuevo: %d filas (%d nuevas, %d dormant entre las nuevas)%s" % (
        a.ref, len(rows_a), len(rows_b), len(added), sum(1 for r in rows_b if r["symbol"] in added and r["status"] == "dormant"),
        "; CONTROL NEGATIVO: activada 1 fila" if a.activar else ""))
    outs_a, calls_a = run_sequence(rows_a, lists_a, os.path.join(tmp, "a"))
    outs_b, calls_b = run_sequence(rows_b, lists_b, os.path.join(tmp, "b"))
    ok = True
    for (name, _), oa, ob, ca, cb in zip(RUNS, outs_a, outs_b, calls_a, calls_b):
        bad, diff = compare(oa, ob, added)
        fa = files(oa)
        same = len(fa) - len([r for r in diff if r in fa])
        print("run %-16s ficheros %d -> %d | idénticos byte a byte %d | distintos %d %s | peticiones a Yahoo %d -> %d | %s" % (
            name, len(fa), len(files(ob)), same, len(diff), (diff if len(diff) <= 6 else diff[:6] + ["..."]), ca, cb,
            "EQUIVALENTE (acotada)" if not bad else "DIFIERE: " + "; ".join(bad[:4])))
        ok = ok and not bad
    print("VEREDICTO:", "equivalente (acotada)" if ok else "NO equivalente")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
