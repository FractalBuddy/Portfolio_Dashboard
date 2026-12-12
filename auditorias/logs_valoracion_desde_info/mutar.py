"""Mutantes: aplica UNA sustitución al fichero, ejecuta las pruebas indicadas y restaura el original pase lo que pase.
Uso, desde la raíz del repo: python auditorias/logs_valoracion_desde_info/mutar.py"""
import os
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))   # raíz del repo
FM, SC = "scripts/fetch_market_data.py", "scripts/sanity_check.py"
M = [
 ("M1 P/E = precio/BPA si info no lo trae", FM,
  "        elif 0 < v < 10000:\n            out[key] = round(float(v), 2)\n    return out",
  "        elif 0 < v < 10000:\n            out[key] = round(float(v), 2)\n"
  "    if 'pe_trailing' not in out and info.get('trailingEps') and info.get('currentPrice'):\n"
  "        out['pe_trailing'] = round(info['currentPrice'] / info['trailingEps'], 2)\n    return out"),
 ("M2 P/E = precio/BPA siempre", FM,
  "        elif 0 < v < 10000:\n            out[key] = round(float(v), 2)\n    return out",
  "        elif 0 < v < 10000:\n            out[key] = round(float(v), 2)\n"
  "    if info.get('trailingEps') and info.get('currentPrice') and info['trailingEps'] > 0:\n"
  "        out['pe_trailing'] = round(info['currentPrice'] / info['trailingEps'], 2)\n    return out"),
 ("M3 EV = EV/EBITDA x EBITDA si info no trae EV", FM,
  "        elif 0 < v < 10000:\n            out[key] = round(float(v), 2)\n    return out",
  "        elif 0 < v < 10000:\n            out[key] = round(float(v), 2)\n"
  "    if 'enterprise_value' not in out and info.get('enterpriseToEbitda') and info.get('ebitda'):\n"
  "        out['enterprise_value'] = int(info['enterpriseToEbitda'] * info['ebitda'])\n    return out"),
 ("M4 EV/EBITDA = EV / EBITDA si nadie lo trae", FM,
  "    filled = [_VALUATION_SHORT[k]",
  "    if 'ev_ebitda' not in out and out.get('enterprise_value') and isinstance(info.get('ebitda'), (int, float)) and info['ebitda'] > 0:\n"
  "        out['ev_ebitda'] = round(out['enterprise_value'] / info['ebitda'], 2)\n    filled = [_VALUATION_SHORT[k]"),
 ("M5 ADR tratado como misma moneda", FM,
  "    if quote_cur and fin_cur and quote_cur != fin_cur:", "    if False:"),
 ("M6 ADR publica además el P/E de info", FM,
  "        return out, \"mismatch\", notes",
  "        out.update({k: iv[k] for k in ('pe_trailing',) if k in iv})\n        return out, \"mismatch\", notes"),
 ("M7 ADR publica además el P/E de la tabla", FM,
  "        return out, \"mismatch\", notes",
  "        out.update({k: table[k] for k in ('pe_trailing', 'enterprise_value') if k in table})\n        return out, \"mismatch\", notes"),
 ("M8 divisas comparadas sin distinguir mayúsculas", FM,
  "    if quote_cur and fin_cur and quote_cur != fin_cur:", "    if quote_cur and fin_cur and quote_cur.upper() != fin_cur.upper():"),
 ("M9 sin banda EV/cap en misma moneda", FM,
  "    elif ev is not None and not (_EV_CAP_BAND[0] < ev / cap < _EV_CAP_BAND[1]):", "    elif False:"),
 ("M10 sin relleno desde la tabla", FM,
  "        if key not in out and key in table:", "        if False:"),
 ("M11 la tabla manda sobre info (regla antigua)", FM,
  "        if key not in out and key in table:", "        if key in table:"),
 ("M12 sin vía D (siempre decide_valuation)", FM,
  "                if any(k in info_val for k, _ in _VALUATION_LABELS if k != \"market_cap\"):", "                if True:"),
 ("M13 lo descartado por la banda se rellena desde la tabla", FM,
  "            if src.get(k) == bad:\n                out.pop(k, None)",
  "            if src.get(k) == bad:\n                out.pop(k, None)\n                if k in table and k != 'enterprise_value':\n                    out[k] = table[k]"),
 ("M14 C sin nota ni marca", FM,
  "    if quote_cur and fin_cur:\n        return out, \"info\", notes", "    if True:\n        return out, \"info\", notes"),
 ("M15 cobertura sin lo que trae info", FM,
  "+ (f\" (info {info_has[k]})\" if k in info_has else \"\")", "+ \"\""),
 ("M16 health sin valuation_from_info", FM,
  "                     \"valuation_from_info\": int(_LAST_VALUATION.get(\"from_info\", 0)),\n", ""),
 ("M17 sanity_check sin validar los recuentos nuevos", SC,
  "        if not (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= fresh):", "        if False:"),
 ("M18 schema sin las claves nuevas", SC,
  "                                    \"valuation_from_info\", \"valuation_currency_mismatch\", \"valuation_currency_unknown\",\n", ""),
]
TESTS = ["tests/test_valoracion_desde_info.py", "tests/test_tabla_sin_marketcap.py", "tests/test_tabla_valoracion_D01.py",
         "tests/test_fetch_market_data.py", "tests/test_sanity_check.py"]
for name, f, a, b in M:
    path = f"{REPO}/{f}"
    orig = open(path).read()
    assert orig.count(a) == 1, (name, orig.count(a))
    try:
        open(path, "w").write(orig.replace(a, b))
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x", *TESTS], cwd=REPO,
                           capture_output=True, text=True)
        last = r.stdout.strip().splitlines()[-1]
        first_fail = next((ln for ln in r.stdout.splitlines() if ln.startswith("FAILED")), "-")
        print(f"{name}: {'ROJO' if r.returncode else 'VERDE (¡no lo caza!)'} | {last} | {first_fail}")
    finally:
        open(path, "w").write(orig)
