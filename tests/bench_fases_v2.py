"""Banco de las FASES del job `fetch` del feed v2 (ESCALA_V2; solo medición, sin red real).

Sobre un par de sitios generados por tests/bench_escala_v2.py (`run1` = sitio publicado antes, `run2` = sitio nuevo del run siguiente) mide en local:

  descarga   site_download.py en modo full contra un servidor HTTP local que sirve `run1` (cota inferior: sin la latencia ni el límite de Pages) y, si
             site_download ya tiene caché (ESCALA_V2, bloque 1), lo mismo completando desde una caché con el sitio anterior entero y con solo los años cerrados.
  artefacto  zip con deflate 6 del sitio nuevo (lo que hace actions/upload-artifact por defecto): bytes y segundos.
  caché      tar.gz (gzip 6) de las dos partes que guarda la caché del sitio (años cerrados / resto): bytes y segundos. actions/cache usa zstd, que en
             JSON comprime parecido o algo mejor: es una cota superior razonable.
  reparto    peticiones de cada modo (full, validate, con caché) a partir del manifiesto, sin descargar.

Uso:
  python tests/bench_escala_v2.py run --n 1000 --mix real --work W --out W/r.json     # genera W/n1000_real/run1 y run2
  python tests/bench_fases_v2.py --site-dir W/n1000_real --out W/fases1000.json
"""
import argparse
import functools
import http.server
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import bench_escala_v2 as b          # noqa: E402
import feed_v2_common as c           # noqa: E402
import site_download as sd           # noqa: E402


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve(site):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=site))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def timed_download(base, dest, today, **kw):
    if os.path.exists(dest):
        shutil.rmtree(dest)
    client = sd.Client(sd.DEFAULT_WORKERS)
    t0 = time.perf_counter()
    try:
        state, nfiles, nbytes = sd.download(base, dest, mode="full", today=today, client=client, **kw)
    except sd.DownloadError as e:                        # con los topes de hoy, a 1.000 símbolos la descarga falla: se registra (hallazgo), no se oculta
        return {"error": str(e)[:200], "segundos": round(time.perf_counter() - t0, 2), "peticiones": client.stats()["requests"]}
    secs = time.perf_counter() - t0
    st = client.stats()
    out = {"segundos": round(secs, 2), "ficheros": nfiles, "bytes": nbytes, "peticiones": st["requests"], "reutilizados": st["reused"]}
    cache = getattr(client, "cache_stats", None)
    if cache:
        out["cache"] = dict(cache)
    return out


def closed_live(site, year):
    """Rutas de los años cerrados (diario < año del sitio) y del resto."""
    closed, live = [], []
    for root, _d, names in os.walk(site):
        for n in names:
            rel = os.path.relpath(os.path.join(root, n), site).replace(os.sep, "/")
            cl = c.classify_path(rel)
            (closed if cl and cl[0] == "daily" and cl[2] < year else live).append(rel)
    return sorted(closed), sorted(live)


def tgz(site, rels):
    buf = io.BytesIO()
    t0 = time.perf_counter()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
        for r in rels:
            tf.add(os.path.join(site, *r.split("/")), arcname="v2/" + r)
    return {"ficheros": len(rels), "bytes_crudos": sum(os.path.getsize(os.path.join(site, *r.split("/"))) for r in rels),
            "bytes_tgz": buf.tell(), "segundos": round(time.perf_counter() - t0, 2)}


def zip_site(site):
    buf = io.BytesIO()
    t0 = time.perf_counter()
    n = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, _d, names in os.walk(site):
            for nm in names:
                p = os.path.join(root, nm)
                zf.write(p, os.path.relpath(p, site))
                n += 1
    return {"ficheros": n, "bytes_zip": buf.tell(), "segundos": round(time.perf_counter() - t0, 2)}


def requests_by_mode(site, today):
    with open(os.path.join(site, "manifest.json"), encoding="utf-8") as f:
        files = json.load(f)["files"]                    # sin validar contra los topes: con los topes de hoy un sitio de 1.000 ya no pasa parse_manifest
    full = len(sd.wanted(files, "full", today)) + 1
    val = len(sd.wanted(files, "validate", today)) + 1
    root = os.path.join(site, c.MANIFEST_ROOT)
    shards = 0
    if os.path.isfile(root):
        with open(root, encoding="utf-8") as f:
            r = json.load(f)
        shards = len(r.get("symbols", {})) + len(r.get("groups", {}) or {})
    return {"full_formato1": full, "validate_formato1": val, "trozos_formato2": shards,
            "full_formato2_sin_cache": full + shards, "validate_formato2": val + shards}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--site-dir", required=True, help="carpeta con run1/v2 (sitio anterior) y run2/v2 (sitio nuevo) de bench_escala_v2")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    b.block_network()
    prev, new = os.path.join(a.site_dir, "run1", "v2"), os.path.join(a.site_dir, "run2", "v2")
    today = b.NOW2.date()
    res = {"site_dir": os.path.basename(a.site_dir.rstrip("/")), "peticiones": requests_by_mode(prev, today)}
    work = tempfile.mkdtemp(prefix="fases-")
    srv, base = serve(prev)
    try:
        res["descarga_sin_cache"] = timed_download(base, os.path.join(work, "d0"), today)
        if "cache_dirs" in sd.download.__code__.co_varnames:
            res["descarga_cache_entera"] = timed_download(base, os.path.join(work, "d1"), today, cache_dirs=[prev], cache_mode="use")
            closed, _live = closed_live(prev, today.year)
            only = os.path.join(work, "closed_only")
            for r in closed:
                dst = os.path.join(only, *r.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(os.path.join(prev, *r.split("/")), dst)
            res["descarga_cache_solo_cerrados"] = timed_download(base, os.path.join(work, "d2"), today, cache_dirs=[only], cache_mode="use")
    finally:
        srv.shutdown()
        shutil.rmtree(work, ignore_errors=True)
    res["artefacto_zip"] = zip_site(os.path.dirname(new))
    closed, live = closed_live(new, today.year)
    res["cache_cerrados"] = tgz(new, closed)
    res["cache_resto"] = tgz(new, live)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
