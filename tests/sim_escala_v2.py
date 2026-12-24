"""Run SIMULADO de punta a punta del feed v2 con la caché del sitio anterior (ESCALA_V2; sin red real: «Pages» es un servidor HTTP local).

Reproduce los pasos del workflow con los MISMOS comandos que publish-feed-v2.yml:
  1. cache-site del run anterior:  python3 -S scripts/site_cache.py prepare --site <run1> --out <cache> --github-output
  2. fetch:   python3 scripts/site_download.py --base-url <pages> --dest prev_site/v2 --mode full --cache-dir <live> --cache-dir <closed>
              (FEED_USE_CACHE=true y, para comparar, vacía = sombra)
  3. fetch:   build del run siguiente con el Yahoo simulado del banco (tests/bench_escala_v2.py --mix real) sobre ese prev_site
  4. publish: python3 scripts/site_download.py ... --mode validate --github-env   (descarga PROPIA, sin caché)
              python3 scripts/sanity_check_v2.py --site site/v2 --registry <reg> --prev <validate>
Y comprueba que el sitio construido desde la caché es idéntico al construido desde el sitio anterior original (salvo health.json.run.duration_s y las huellas
de los dos manifiestos que lo incluyen). Además, una caché con un fichero manipulado: se rechaza ese fichero y se baja de Pages.

Uso: python tests/bench_escala_v2.py run --n 358 --mix real --work W --out W/r.json ; python tests/sim_escala_v2.py --work W --n 358
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

import bench_escala_v2 as b          # noqa: E402
import bench_fases_v2 as bf          # noqa: E402


HIDE = []                                                                  # rutas locales que no se imprimen tal cual


def clean(text):
    for path, label in HIDE:
        text = text.replace(path, label)
    return text.replace(ROOT + "/", "")


def sh(title, cmd, env=None):
    print(clean("\n$ python3 %s" % " ".join(cmd[1:])))
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ, **(env or {})), cwd=ROOT)
    out = clean((r.stdout + r.stderr).strip())
    print("\n".join("  " + x for x in out.splitlines()) or "  (sin salida)")
    print("  -> código %d (%s)" % (r.returncode, title))
    return r.returncode


def tree(d):
    t = {}
    for r, _x, fs in os.walk(d):
        for f in fs:
            p = os.path.join(r, f)
            t[os.path.relpath(p, d)] = open(p, "rb").read()
    return t


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--n", type=int, default=358)
    a = ap.parse_args(argv)
    b.block_network()
    base = os.path.join(a.work, "n%d_real" % a.n)
    run1, run2 = os.path.join(base, "run1", "v2"), os.path.join(base, "run2", "v2")
    tmp = tempfile.mkdtemp(prefix="sim_escala_")
    reg = b.registry_for(a.n, "real")
    regp = os.path.join(tmp, "registry.json")
    json.dump({"schema": 1, "symbols": reg}, open(regp, "w"))
    srv, url = bf.serve(run1)                                             # «Pages» sirve el sitio que desplegó el run anterior
    HIDE[:] = [(tmp, "<tmp>"), (os.path.abspath(a.work), "<banco>"), (url, "http://127.0.0.1:<puerto>")]
    py = sys.executable
    try:
        print("== 1. cache-site del run anterior")
        gh = os.path.join(tmp, "gh_output")
        open(gh, "w").close()
        sh("prepare", [py, "-S", "scripts/site_cache.py", "prepare", "--site", run1, "--out", os.path.join(tmp, "site-cache"), "--github-output"],
           {"GITHUB_OUTPUT": gh})
        print("  GITHUB_OUTPUT: %s" % clean(open(gh).read().strip().replace("\n", " | ")))
        live, closed = os.path.join(tmp, "site-cache", "live", "v2"), os.path.join(tmp, "site-cache", "closed", "v2")

        print("\n== 2. fetch: descarga del sitio anterior")
        prev = os.path.join(tmp, "prev_site", "v2")
        dl = [py, "scripts/site_download.py", "--base-url", url, "--mode", "full", "--cache-dir", live, "--cache-dir", closed]
        sh("sombra (FEED_USE_CACHE vacía)", dl + ["--dest", os.path.join(tmp, "prev_sombra", "v2")], {"FEED_USE_CACHE": ""})
        rc = sh("caché activada (FEED_USE_CACHE=true)", dl + ["--dest", prev], {"FEED_USE_CACHE": "true"})
        assert rc == 0
        bad = os.path.join(tmp, "site-cache-bad")
        shutil.copytree(os.path.join(tmp, "site-cache"), bad)
        victim = sorted(os.listdir(os.path.join(bad, "closed", "v2", "s")))[0]
        vf = os.path.join(bad, "closed", "v2", "s", victim, "d", sorted(os.listdir(os.path.join(bad, "closed", "v2", "s", victim, "d")))[0])
        data = open(vf, "rb").read()
        open(vf, "wb").write(data.replace(b"1", b"7", 1))
        sh("caché con un fichero manipulado", [py, "scripts/site_download.py", "--base-url", url, "--mode", "full", "--dest",
                                               os.path.join(tmp, "prev_bad", "v2"), "--cache-dir", os.path.join(bad, "live", "v2"),
                                               "--cache-dir", os.path.join(bad, "closed", "v2")], {"FEED_USE_CACHE": "true"})
        same = tree(os.path.join(tmp, "prev_bad", "v2")) == tree(prev)
        print("  sitio bajado con la caché manipulada idéntico al bueno: %s" % same)
        assert same
        sh("FEED_USE_CACHE=false", dl + ["--dest", os.path.join(tmp, "prev_off", "v2")], {"FEED_USE_CACHE": "false"})

        print("\n== 3. fetch: build del run siguiente sobre el sitio anterior bajado con caché")
        import feed_v2 as f2
        b.install_fakes(reg, b.END2)
        b.install_real_mix()
        out = os.path.join(tmp, "site", "v2")
        run = f2.generate(reg, out, prev, now=b.NOW2)
        print("  stats: %s" % dict(run.stats))
        t_new, t_ref = tree(out), tree(run2)
        diff = sorted(r for r in set(t_new) | set(t_ref) if t_new.get(r) != t_ref.get(r))
        h1, h2 = json.loads(t_new["health.json"]), json.loads(t_ref["health.json"])
        h1["run"].pop("duration_s")
        h2["run"].pop("duration_s")
        print("  frente al build desde el sitio anterior original (sin caché): %d ficheros; distintos: %s; health.json igual salvo duration_s: %s" % (
            len(t_new), diff, h1 == h2))
        assert set(diff) <= {"health.json", "health-root.json", "manifest.json", "manifest-root.json"} and h1 == h2

        print("\n== 4. publish: descarga propia (validate, sin caché) y validación")
        genv = os.path.join(tmp, "github_env")
        open(genv, "w").close()
        val = os.path.join(tmp, "publish_prev", "v2")
        sh("validate", [py, "scripts/site_download.py", "--base-url", url, "--dest", val, "--mode", "validate", "--github-env"], {"GITHUB_ENV": genv})
        print("  GITHUB_ENV: %s" % open(genv).read().strip())
        rc = sh("sanity_check_v2", [py, "scripts/sanity_check_v2.py", "--site", out, "--registry", regp, "--prev", val, "--today", b.NOW2.date().isoformat()],
                {"EXPECT_PREV": "true"})
        print("\nRESULTADO: %s" % ("OK" if rc == 0 else "FALLO"))
        return rc
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
