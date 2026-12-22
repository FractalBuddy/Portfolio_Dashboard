#!/usr/bin/env python3
"""
Prepara el sitio v2 recién desplegado para guardarlo en la caché de Actions (ESCALA_V2, bloque 1). Solo biblioteca estándar: lo ejecuta el job
`cache-site` con `python3 -S`, después de un despliegue correcto, sobre el MISMO artefacto que `publish` validó y desplegó.

    python3 -S scripts/site_cache.py prepare --site site/v2 --out "$RUNNER_TEMP/site-cache" [--github-output]

Parte el sitio en dos carpetas, cada una con la estructura de v2:
  <out>/closed/v2   diarios de los años CERRADOS (año < el de generated_at): el 88 % de los bytes y casi nunca cambian. Clave de caché por contenido:
                    feed2-site-closed-v1-<sha256 de la lista ordenada «ruta sha256»>. Si nada cambió, la clave ya existe y no se vuelve a subir.
  <out>/live/v2     todo lo demás, manifiestos incluidos. Clave por run: feed2-site-live-v1-<run_id>-<intento> (la pone el workflow).

Solo copia rutas del contrato (feed_v2_common.classify_path) que sean ficheros normales: nunca enlaces ni nada de fuera de v2. La caché NO es de fiar
por sí misma: site_download.py acepta un fichero de la caché solo si su longitud y su sha256 coinciden con el manifiesto de referencia.

Con --github-output escribe en $GITHUB_OUTPUT `ok=true`, `closed_key=...` y `closed_any=true|false` (sin años cerrados no hay nada que guardar). Cualquier fallo: código 1 y nada en $GITHUB_OUTPUT (el job es
continue-on-error: un fallo aquí solo significa que el próximo run baja el sitio entero de Pages, como hoy).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys

import feed_v2_common as c

CLOSED_PREFIX = "feed2-site-closed-v1-"
_GEN_RE = re.compile(r"^(\d{4})-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class PrepareError(Exception):
    pass


def _generated_year(site):
    """Año de generated_at del sitio (manifest.json o, si no está, manifest-root.json)."""
    for name in ("manifest.json", c.MANIFEST_ROOT):
        p = os.path.join(site, name)
        if not os.path.isfile(p) or os.path.islink(p):
            continue
        try:
            with open(p, "rb") as f:
                m = json.loads(f.read(c.MAX_BYTES["manifest"] + 1).decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            raise PrepareError("%s ilegible" % name)
        g = m.get("generated_at") if isinstance(m, dict) else None
        mt = _GEN_RE.fullmatch(g) if isinstance(g, str) else None
        if not mt:
            raise PrepareError("%s sin generated_at válido" % name)
        return int(mt.group(1))
    raise PrepareError("el sitio no tiene manifiesto")


def _walk(site):
    """[(ruta relativa, ruta absoluta)] de los ficheros normales del contrato; cuenta lo que se salta."""
    out, skipped = [], 0
    for root, dirs, files in os.walk(site, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            p = os.path.join(root, name)
            rel = os.path.relpath(p, site).replace(os.sep, "/")
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode) or c.classify_path(rel) is None:
                skipped += 1
                continue
            out.append((rel, p))
    return out, skipped


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fresh(path):
    if os.path.islink(path):
        os.remove(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)
    os.makedirs(path)


def prepare(site, out):
    """Parte `site` en out/closed/v2 y out/live/v2. Devuelve un dict con la clave de closed y los contadores."""
    if not os.path.isdir(site) or os.path.islink(site):
        raise PrepareError("no existe la carpeta del sitio")
    year = _generated_year(site)
    files, skipped = _walk(site)
    if not files:
        raise PrepareError("sitio vacío")
    parts = {"closed": os.path.join(out, "closed", "v2"), "live": os.path.join(out, "live", "v2")}
    for p in parts.values():
        _fresh(p)
    stats = {"closed": [0, 0], "live": [0, 0]}
    listing = []
    for rel, p in files:
        kind, _sym, y = c.classify_path(rel)
        part = "closed" if kind == "daily" and y < year else "live"
        dst = os.path.join(parts[part], *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(p, dst, follow_symlinks=False)
        size = os.path.getsize(dst)
        stats[part][0] += 1
        stats[part][1] += size
        if part == "closed":
            listing.append("%s %s\n" % (rel, _sha(dst)))
    key = CLOSED_PREFIX + hashlib.sha256("".join(sorted(listing)).encode("utf-8")).hexdigest()
    return {"closed_key": key, "year": year, "skipped": skipped, "closed": stats["closed"], "live": stats["live"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--site", required=True, help="carpeta v2 del artefacto desplegado")
    p.add_argument("--out", required=True, help="carpeta donde dejar closed/v2 y live/v2")
    p.add_argument("--github-output", action="store_true", help="escribe ok y closed_key en $GITHUB_OUTPUT")
    a = ap.parse_args(argv)
    try:
        r = prepare(a.site, a.out)
    except (PrepareError, OSError) as e:
        print("::warning::no se prepara la caché del sitio (%s): el próximo run bajará el sitio entero de Pages, como siempre" % str(e)[:200])
        return 1
    print("site_cache: cerrados=%d ficheros %d bytes; vivos=%d ficheros %d bytes; año_corte=%d; ignorados=%d; clave_cerrados=%s" % (
        r["closed"][0], r["closed"][1], r["live"][0], r["live"][1], r["year"], r["skipped"], r["closed_key"]))
    out = os.environ.get("GITHUB_OUTPUT")
    if a.github_output and out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("ok=true\nclosed_key=%s\nclosed_any=%s\n" % (r["closed_key"], "true" if r["closed"][0] else "false"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
