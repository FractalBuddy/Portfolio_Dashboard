"""Banco (sin red) de la tabla de valoración con el código REAL de yfinance 1.7.0: cuenta peticiones reales a la tabla, 429 contados por
el feed, tiempo de espera añadido y lo que sale por stderr, para cada escenario de respuesta de Yahoo. Sirve para comparar antes y
después del reintento (D-01b): `python tests/bench_tabla_valoracion.py`.

No es un test (no lo recoge pytest): imprime una tabla para el informe. El tiempo es VIRTUAL (time.sleep sumado, no dormido) y no
incluye la latencia de red real (~0,45 s por petición medida en los logs de v2, §4.4 de la revisión de diciembre).
"""
import contextlib
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import fetch_market_data as fm  # noqa: E402
import yf_tabla_fakes as F  # noqa: E402

INFO = {"marketCap": 2318000000000, "enterpriseValue": 2200000000000, "trailingPE": 32.48, "forwardPE": 20.31,
        "enterpriseToEbitda": 12.0, "currency": "USD", "financialCurrency": "USD", "sector": "Technology", "beta": 1.24}


class _MP:
    """monkeypatch mínimo (setattr con deshacer) para usar instalar() fuera de pytest."""

    def __init__(self):
        self._undo = []

    def setattr(self, obj, name, value):
        self._undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def undo(self):
        for obj, name, old in reversed(self._undo):
            setattr(obj, name, old)
        self._undo.clear()


def _reset_fm():
    fm._YF_429_CONSECUTIVE = fm._YF_429_TOTAL = 0
    fm._YF_ABANDONED = False
    fm._YF_REQS = 0
    if hasattr(fm, "_VAL_DIAG_DONE"):
        fm._VAL_DIAG_DONE = False


def un_simbolo(tabla, symbol="SYN"):
    mp = _MP()
    dormido = [0.0]
    mp.setattr(fm.time, "sleep", lambda s: dormido.__setitem__(0, dormido[0] + max(0.0, s)))
    _reset_fm()
    mundo = F.instalar(mp, fm, tabla, INFO)
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            p = fm.fetch_stock_profile(symbol)
    finally:
        mp.undo()
    return {"peticiones_tabla": mundo.peticiones_tabla, "_valuation": p.get("_valuation"), "429_contados": fm._YF_429_TOTAL,
            "espera_s": round(dormido[0], 2), "stderr": [ln for ln in err.getvalue().splitlines() if ln.strip()]}


def run_30(tabla_por_simbolo, n=30):
    """attach_profiles sobre n acciones: peticiones totales a Yahoo (contador _YF_REQS del feed) y tiempo virtual dormido."""
    mp = _MP()
    dormido = [0.0]
    mp.setattr(fm.time, "sleep", lambda s: dormido.__setitem__(0, dormido[0] + max(0.0, s)))
    _reset_fm()
    mundo = F.instalar(mp, fm, tabla_por_simbolo, INFO)
    out = io.StringIO()
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(out):
            fm.attach_profiles([{"symbol": "S%02d" % i} for i in range(n)], {})
    finally:
        mp.undo()
    return {"peticiones_yahoo": fm._YF_REQS, "peticiones_tabla": mundo.peticiones_tabla, "espera_s": round(dormido[0], 1),
            "abandonado": fm._YF_ABANDONED, "429_contados": fm._YF_429_TOTAL,
            "resumen": [ln for ln in out.getvalue().splitlines() if "tabla" in ln or "valuation" in ln]}


def main():
    print("%-22s %-17s %-11s %-13s %-9s %s" % ("escenario", "peticiones_tabla", "_valuation", "429_contados", "espera_s", "stderr"))
    for esc in ("ok_200", "vacio_200", "sin_marketcap_200", "sin_nucleo_200", "crumb_401_json", "html_200", "429", "timeout",
                "sin_cap_9_series_200", "sin_cap_ps_pb_200"):
        if esc not in F.ESCENARIOS:
            continue
        r = un_simbolo([esc])
        print("%-22s %-17s %-11s %-13s %-9s %s" % (esc, r["peticiones_tabla"], r["_valuation"], r["429_contados"], r["espera_s"], r["stderr"]))
    r = un_simbolo(["vacio_200", "ok_200"])
    print("%-22s %-17s %-11s %-13s %-9s %s" % ("vacio_200 -> ok_200", r["peticiones_tabla"], r["_valuation"], r["429_contados"], r["espera_s"], r["stderr"]))
    print()
    # D-01c: «tabla sin cap» = la hipótesis del log del 2026-12-07 (9 series, Market Cap sin puntos); «sin cap ni núcleo» = solo P/S, P/B.
    for nombre, tabla in (("30 acciones, tabla OK", ["ok_200"]), ("30 acciones, tabla sin cap", ["sin_cap_9_series_200"]),
                          ("30 acciones, tabla sin cap ni núcleo", ["sin_cap_ps_pb_200"]), ("30 acciones, tabla vacía", ["vacio_200"]),
                          ("30 acciones, 429 en la tabla", ["429"])):
        if any(t not in F.ESCENARIOS for t in tabla):
            continue
        r = run_30(tabla)
        print("%s: peticiones a Yahoo (contador del feed) %d, peticiones reales a la tabla %d, espera virtual %.1f s, 429 contados %d, "
              "Yahoo abandonado %s" % (nombre, r["peticiones_yahoo"], r["peticiones_tabla"], r["espera_s"], r["429_contados"], r["abandonado"]))
        for ln in r["resumen"]:
            print("    " + ln.strip())


if __name__ == "__main__":
    main()
