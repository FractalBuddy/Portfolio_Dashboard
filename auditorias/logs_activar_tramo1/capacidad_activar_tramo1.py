"""Capacidad de la ACTIVACIÓN del tramo 1 con el REGISTRO REAL (no sintético). Tres escenarios con el mismo banco: (1) sin las 99 filas (259, lo que había antes del
tramo 1), (2) `main` d10ca79: 358 filas con las 99 `dormant`, (3) la rama: 358 filas con las 99 `active` (el registro del repo tal cual). Solo medición: no toca
ningún tope ni ningún script. Derivado de auditorias/logs_tramo1/capacidad_tramo1.py (misma metodología, mismas funciones).

Reutiliza el banco de escala (tests/bench_escala_v2.py): Yahoo y CoinGecko simulados con decimales completos (cota superior del tamaño real), red
bloqueada y el cupo de descargas largas levantado SOLO en el primer run (como el banco), para medir el sitio en régimen. Fases:
  Escenarios: main; rama con las 99 activas; rama tal cual (99 dormant).
  gen1  primer run sin sitio anterior (alta de todo);
  gen2  run del día siguiente con el sitio anterior: el run diario típico (hot + warm);
  val2  validador (scripts/sanity_check_v2.check_site) de gen2 contra gen1, con EXPECT_PREV: errores y avisos de holgura (≥ 50 % de un tope).

Uso: python auditorias/logs_activar_tramo1/capacidad_activar_tramo1.py [--ref main] [--work DIR]
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import bench_escala_v2 as b  # noqa: E402
import feed_v2 as f2  # noqa: E402
import feed_v2_common as c  # noqa: E402
import sanity_check_v2 as sc  # noqa: E402

LID = "tramo1-mcap@2026-12-04"
# El reloj del banco (octubre de 2026) es anterior al as_of de la lista top 50 (27-11) y el validador rechaza fechas futuras: se usa uno de diciembre.
b.NOW1 = b.dt.datetime(2026, 12, 14, 12, 0, tzinfo=b.dt.timezone.utc)      # lunes
b.NOW2 = b.NOW1 + b.dt.timedelta(days=1)
b.END1, b.END2 = b.dt.date(2026, 12, 11), b.dt.date(2026, 12, 14)


def site_numbers(base, rows, lists, label):
    import fetch_market_data as fm
    y = b.install_fakes(rows, b.END1)
    out = {"label": label, "filas": len(rows), "yahoo_activas": sum(e["kind"] == "yahoo" and e["status"] == "active" for e in rows),
           "hot": sum(e["kind"] == "yahoo" and e["status"] == "active" and e["tier"] == "hot" for e in rows),
           "warm": sum(e["kind"] == "yahoo" and e["status"] == "active" and e["tier"] == "warm" for e in rows)}
    s1, s2 = os.path.join(base, "run1", "v2"), os.path.join(base, "run2", "v2")
    f2.generate(rows, s1, None, now=b.NOW1, lists=lists)
    y.end, y.calls = b.END2, 0
    f2.BACKFILL_MAX_PER_RUN = 80                     # run diario: el cupo real
    fm._YF_REQS = 0
    t0 = time.perf_counter()
    run = f2.generate(rows, s2, s1, now=b.NOW2, lists=lists)
    out["gen2_segundos_simulado"] = round(time.perf_counter() - t0, 1)
    out["peticiones_yahoo_run_diario"] = y.calls
    m = b.measure_site(s2, rows, b.NOW2.year)
    out.update({k: m[k] for k in ("total_bytes", "files", "index_bytes", "manifest_bytes", "health_bytes")})
    out["manifest_root_bytes"] = os.path.getsize(os.path.join(s2, "manifest-root.json"))
    out["max_file_bytes"] = m["max_file_bytes"]
    errs, warns = sc.check_site(s2, rows, s1, today=b.NOW2.date(), expect_prev=True, lists=lists)
    out["validador_errores"] = errs[:8]
    out["validador_avisos_holgura"] = [w for w in warns if "%" in w and "de" in w][:4]
    out["stats_gen2"] = {k: run.stats.get(k, 0) for k in ("due", "updated", "failed", "deferred", "backfilled")}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="main")
    ap.add_argument("--work", default=None)
    a = ap.parse_args()
    b.block_network()
    work = a.work or tempfile.mkdtemp(prefix="capacidad_activar_tramo1_")
    os.makedirs(work, exist_ok=True)
    tmp_ref = os.path.join(work, "reg_ref.json")
    with open(tmp_ref, "w", encoding="utf-8") as fh:
        fh.write(subprocess.check_output(["git", "-C", ROOT, "show", "%s:registry.json" % a.ref]).decode("utf-8"))
    rows_ref, lists_ref = c.load_registry_doc(tmp_ref)                          # main: 358 filas, las 99 dormant
    rows_b, lists_b = c.load_registry_doc(os.path.join(ROOT, "registry.json"))   # rama: las 99 active
    sin_tramo = [r for r in rows_ref if LID not in (r.get("lists") or {})]       # 259 filas
    res = [site_numbers(os.path.join(work, "a"), sin_tramo, lists_ref, "sin el tramo 1 (259 filas)"),
           site_numbers(os.path.join(work, "d"), rows_ref, lists_ref, "main: las 99 dormant (358 filas)"),
           site_numbers(os.path.join(work, "b"), rows_b, lists_b, "rama: las 99 activas (358 filas; lo que se fusiona)")]
    d_, b_ = res[1], res[2]
    res.append({"cupo_descargas_largas": f2.BACKFILL_MAX_PER_RUN, "runs_para_dar_de_alta_99": math.ceil(99 / f2.BACKFILL_MAX_PER_RUN),
                "MAX_REGISTRY_SYMBOLS": c.MAX_REGISTRY_SYMBOLS, "margen_filas": c.MAX_REGISTRY_SYMBOLS - len(rows_b),
                "MAX_BYTES_manifest": c.MAX_BYTES["manifest"], "MAX_BYTES_index": c.MAX_BYTES["index"],
                "MAX_BYTES_health": c.MAX_BYTES["health"], "MAX_BYTES_manifest_root": c.MAX_BYTES["manifest_root"],
                "MAX_SITE_BYTES": c.MAX_SITE_BYTES, "MAX_SITE_FILES": c.MAX_SITE_FILES,
                "V2_YAHOO_BUDGET_SECONDS": f2.V2_YAHOO_BUDGET_SECONDS,
                "ratio_peticiones_activas_vs_main": round(b_["peticiones_yahoo_run_diario"] / d_["peticiones_yahoo_run_diario"], 3),
                "ratio_manifest_activas_vs_main": round(b_["manifest_bytes"] / d_["manifest_bytes"], 3)})
    print(json.dumps(res, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
