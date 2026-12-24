"""Medición de la descarga del sitio anterior (scripts/site_download.py) contra el manifiesto SINTÉTICO del banco de escala (solo medición).

Genera el sitio con tests/bench_escala_v2.py (registro SYN..., Yahoo y CoinGecko simulados, red bloqueada), lo sirve por HTTP local y cuenta los
ficheros, bytes y PETICIONES que hace `download()` en los modos full y validate. No mide latencia ni límites de GitHub Pages (servidor local).

Uso:
  python tests/bench_site_download.py --n 357 --work /ruta/temporal [--workers 8]
"""
import argparse
import functools
import http.server
import json
import os
import shutil
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import bench_escala_v2 as b          # noqa: E402
import feed_v2_common as c           # noqa: E402
import site_download as sd           # noqa: E402


def measure(n, work, workers):
    site = os.path.join(work, "n%d" % n, "run1", "v2")
    if not os.path.isdir(site):
        b.run_phase(n, "gen1", work)
    hits = []

    class H(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            hits.append(self.path.split("?")[0])
            super().do_GET()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=site))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    out = {"n": n}
    try:
        for mode in ("full", "validate"):
            hits.clear()
            dest = os.path.join(work, "dl_" + mode)
            shutil.rmtree(dest, ignore_errors=True)
            t = time.perf_counter()
            state, files, size = sd.download(url, dest, mode, workers=workers, today=b.NOW2.date())
            out[mode] = {"estado": state, "ficheros": files, "bytes": size, "peticiones": len(hits), "segundos_local": round(time.perf_counter() - t, 2)}
            shutil.rmtree(dest, ignore_errors=True)
    finally:
        srv.shutdown()
    with open(os.path.join(site, "manifest.json"), encoding="utf-8") as f:
        listed = json.load(f)["files"]
    syms = {r.split("/")[1] for r in listed if (c.classify_path(r) or ("",))[0] in ("latest", "daily", "intraday")}
    out["simbolos_con_ficheros"] = len(syms)
    out["peticiones_por_simbolo_full"] = round((out["full"]["peticiones"] - 6) / len(syms), 2)
    out["peticiones_por_simbolo_validate"] = round((out["validate"]["peticiones"] - 1) / len(syms), 2)
    out["peticiones_por_run"] = out["full"]["peticiones"] + out["validate"]["peticiones"]       # job fetch (full) + job publish (validate)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=357)
    ap.add_argument("--work", required=True)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)
    print(json.dumps(measure(a.n, a.work, a.workers), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
