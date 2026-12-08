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
    "P2": [
        ("(b) sin plausibilidad del EV de la tabla contra la cap de info", FM,
         "    if ev is not None and not (_EV_CAP_BAND[0] < ev / info_cap < _EV_CAP_BAND[1]):",
         "    if False:", T2),
        ("(b) banda ensanchada (0.01-100)", FM, "_EV_CAP_BAND = (0.25, 4)", "_EV_CAP_BAND = (0.01, 100)", T2),
        ("(b) se quita el EV absurdo pero se dejan EV/EBITDA y EV/Revenue de la tabla", FM,
         '        for k in ("enterprise_value", "ev_ebitda", "ev_revenue"):\n            out.pop(k, None)',
         '        for k in ("enterprise_value",):\n            out.pop(k, None)', T2),
        ("(a) lo que la tabla sin cap no trae se completa con info", FM,
         "        elif key == \"market_cap\" and cap is not None:\n            continue",
         "        elif cap is not None:\n            continue", T2),
        ("tabla sin cap aceptada aunque info no tenga cap", FM,
         "    return isinstance(cap, (int, float)) and not isinstance(cap, bool) and math.isfinite(cap) and cap > 0",
         "    return True", T2),
        ("(e) tabla sin cap y sin núcleo (P/S, P/B) aceptada", FM,
         "    if not val or \"market_cap\" in val or not _val_usable(val, info_cap):\n        return {}, None",
         "    if not val or \"market_cap\" in val:\n        return {}, None", T2),
        ("(d) con cap en la tabla se prefiere la de info", FM, "        if key in val:\n            merged[key] = val[key]",
         "        if key in val and not (key == \"market_cap\" and \"market_cap\" in prof):\n            merged[key] = val[key]", T2),
        ("(c) sin filtro de rango (<= 0 o >= 10000)", FM, "            if v is not None and 0 < v < 10000:\n                out[key] = round(v, 2)",
         "            if v is not None:\n                out[key] = round(v, 2)", T2),
        ("parser tolerante por defecto (contrato de siempre roto)", FM, "def parse_valuation_measures(df, require_cap=True):",
         "def parse_valuation_measures(df, require_cap=False):", T2),
        ("la tabla sin cap no cuenta como tabla (_valuation sin la cap de info)", FM,
         '                prof["_valuation"] = _val_usable(val, prof.get("market_cap") if nocap else None)',
         '                prof["_valuation"] = _val_usable(val)', T2),
        ("valuation_table_nocap fuera del esquema del sanity-check", SC,
         '"valuation_table", "valuation_table_nocap",', '"valuation_table",', T2),
        ("el sanity-check resta las tablas sin cap (avisaría de tabla baja)", SC,
         "    stocks, fresh, reused, table = counts\n", "    stocks, fresh, reused, table = counts\n    table -= (hp or {}).get('valuation_table_nocap', 0) or 0\n", T2),
        ("el sanity-check no valida valuation_table_nocap", SC,
         "    if not (isinstance(nocap, int) and not isinstance(nocap, bool) and 0 <= nocap <= table):",
         "    if False:", T2),
    ],
    "P3": [
        ("se reintenta todo motivo (como antes)", FM,
         '                        if why != "vacía":\n', '                        if False:\n', T2),
        ("no se reintenta nunca", FM,
         '                        if why != "vacía":\n', '                        if True:\n', T2),
        ("se reintenta solo «sin Market Cap» (al revés)", FM,
         '                        if why != "vacía":\n', '                        if why != "sin Market Cap":\n', T2),
        ("un 429 de la tabla se reintenta", FM,
         "                            _yf_rate_limited(symbol, pause=False)\n                            break",
         "                            _yf_rate_limited(symbol, pause=False)", T2),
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
