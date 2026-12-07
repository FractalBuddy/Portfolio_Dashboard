"""Barrido de privacidad previo a cada commit de esta rama (repo PÚBLICO).

Usa las funciones de tests/privacy_guard.py (ISIN irlandés, id de ficha, símbolo 0P, huellas de la lista privada) y añade formas de
secreto (URL de Supabase o de Healthchecks, JWT, claves sb_/service_role, ISIN de cualquier país con dígito de control válido) sobre:
  * cada fichero cambiado en la rama respecto a `main` (staged o no), entero;
  * las líneas añadidas del diff.
Imprime SOLO fichero y número de coincidencias, nunca el valor. Sale con 1 si encuentra algo.
Uso: python auditorias/logs_tabla_valoracion/barrido_privacidad.py
"""
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import privacy_guard as G  # noqa: E402

EXTRA = {
    "supabase_url": re.compile(r"[a-z0-9]{12,}\.supabase\.co"),
    "hc_ping": re.compile(r"hc-ping\.com/[0-9a-f]{8}-"),
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."),
    "sb_key": re.compile(r"sb_(secret|publishable)_[A-Za-z0-9]{8,}"),
    "rol_servicio": re.compile("service" + r"_role\"?\s*[:=]"),   # partido para no casar consigo mismo
}
ISIN_ANY = re.compile(r"\b[A-Z]{2}[0-9A-Z]{9}[0-9]\b")


def _isin_validos(text):
    n = 0
    for m in ISIN_ANY.finditer(text):
        s = m.group(0)
        if s in G.ISIN_PERMITIDOS or not s[:2].isalpha():
            continue
        try:
            if G.isin_check_digit(s[:11]) == int(s[11]) and any(c.isdigit() for c in s[2:11]):
                n += 1
        except ValueError:
            pass
    return n


def scan(name, text):
    found = {}
    found["isin_IE"] = G.isin_leaks(text)
    found["isin_valido_cualquier_pais"] = _isin_validos(text)
    found["id_ficha"] = G.product_id_leaks(text)
    found["0P"] = G.zero_p_leaks(text)
    found["huella_proxy"] = len(G.hits(text, G.PROXY_HASHES))
    found["huella_cripto"] = len(G.hits(text, G.CRYPTO_HASHES))
    for k, rx in EXTRA.items():
        found[k] = len(rx.findall(text))
    return {k: v for k, v in found.items() if v}


def main():
    files = subprocess.run(["git", "diff", "--name-only", "main"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    files += subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    added = "\n".join(ln[1:] for ln in subprocess.run(["git", "diff", "main", "-U0"], cwd=ROOT, capture_output=True,
                                                     text=True).stdout.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    bad = 0
    for f in sorted(set(files)):
        p = ROOT / f
        if not p.is_file():
            continue
        r = scan(f, p.read_text(encoding="utf-8", errors="replace"))
        # El propio guardián y sus tests contienen los sintéticos permitidos y las formas a buscar: se informa, sin valor.
        if r:
            bad += 1
            print("COINCIDENCIAS %s: %s" % (f, r))
    r = scan("diff", added)
    if r:
        bad += 1
        print("COINCIDENCIAS en líneas añadidas: %s" % r)
    print("barrido: %d ficheros revisados, %d con coincidencias" % (len(set(files)), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
