"""Control negativo: aplica cada mutante (sustitución exacta de texto en un fichero), pasa los tests indicados y restaura el fichero
pase lo que pase. Uso: python auditorias/logs_tabla_sin_marketcap/mutantes.py P1|P2|P3"""
import subprocess
import sys

FM = "scripts/fetch_market_data.py"
SC = "scripts/sanity_check.py"
T1 = ["tests/test_tabla_sin_marketcap.py", "tests/test_tabla_valoracion_D01.py", "tests/test_fetch_market_data.py"]
T2 = T1 + ["tests/test_tabla_valoracion_D03.py", "tests/test_sanity_check.py"]

MUT = {
    "P1": [
        ("línea de medidas en cada símbolo (sin ligarla al diagnóstico HTTP)", FM,
         "                        if _valuation_http_diag(t, symbol):\n                            _valuation_measures_diag(df, symbol)",
         "                        _valuation_http_diag(t, symbol)\n                        _valuation_measures_diag(df, symbol)", T1),
        ("la línea de medidas imprime la cifra", FM,
         "    yes = [label for key, label in _VALUATION_LABELS if key in con]",
         "    yes = [f'{label}={df[\"Current\"][label]}' for key, label in _VALUATION_LABELS if key in con]", T1),
        ("NaN cuenta como valor", FM, "            if math.isfinite(v):\n                out.append(key)",
         "            if v == v or True:\n                out.append(key)", T1),
        ("el marcador _valuation_measures no se quita (se publicaría)", FM,
         '            for k in prof.pop("_valuation_measures", None) or ():', '            for k in prof.get("_valuation_measures", None) or ():', T1),
        ("el resumen divide por los frescos en vez de por las acciones", FM,
         'f"{_VALUATION_SHORT[k]} {n}/{len(stocks)}"', 'f"{_VALUATION_SHORT[k]} {n}/{fresh}"', T1),
    ],
}


def main(which):
    for name, path, old, new, tests in MUT[which]:
        src = open(path, encoding="utf-8").read()
        assert src.count(old) == 1, ("el mutante no aplica", name)
        try:
            open(path, "w", encoding="utf-8").write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x", *tests],
                               capture_output=True, text=True)
            last = [ln for ln in r.stdout.splitlines() if ln.strip()][-1]
            print(f"MUTANTE {name}: {'CAZADO' if r.returncode else 'NO CAZADO'} -> {last}")
        finally:
            open(path, "w", encoding="utf-8").write(src)


if __name__ == "__main__":
    main(sys.argv[1])
