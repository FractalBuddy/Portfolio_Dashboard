"""Banco (sin red) de FIXES_FETCH_FASE1: peticiones HTTP REALES a Yahoo antes y después, con el código real de yfinance 1.7.0 y del feed
contra el Yahoo falso de tests/yf_http_fakes.py. Cada escenario corre en un proceso NUEVO (como un runner nuevo de Actions).

    python tests/bench_fetch_fase1.py            -> tabla para el informe + comprobación de salida idéntica

Escenarios:
  * v1: la parte Yahoo de fetch_market_data.main() salvo los perfiles (info + tabla, que esta fase no toca): listas de precios (8d), histórico
    `max` + intradía de índices/acciones/fondos/materias primas/divisas, mapas de calor, analytics de los 4 ETF, tipos de cambio a USD (CHF,
    DKK, EUR, TWD), VIX y benchmarks. «antes» = sin caché persistente y sin reutilizar la serie `max`; «después, frío» = primer run del mes
    (caché vacía); «después, caliente» = resto de runs (caché restaurada).
  * v2: un run de régimen (todos los símbolos Yahoo activos de registry.json con una descarga corta; los hot, además, intradía).

No es un test (no lo recoge pytest). Los datos son inventados y deterministas; lo que se compara es que lo PUBLICABLE sea idéntico campo a campo
entre «antes» y «después». El tiempo real no se puede medir sin red: el informe lo estima con la latencia medida en los logs de v2.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


class _NoMemo(dict):
    def __setitem__(self, k, v):
        pass


def child(kind, memo, out_path):
    import time

    import fetch_market_data as fm
    import yf_http_fakes as F
    time.sleep = lambda s: None                     # sin esperas reales (el ritmo no cambia el recuento)
    fm.YF_REQ_GAP = (0.0, 0.0)
    cache_dir = fm.configure_yf_cache()
    tz0 = fm.tz_cache_size(cache_dir)
    http = F.install()
    if not memo:
        fm._FULL_SERIES = _NoMemo()
    out = {}
    if kind == "v1":
        for key, items in (("indices", fm.INDICES), ("stocks", fm.STOCKS), ("funds", fm.FUNDS), ("commodities", fm.COMMODITIES),
                           ("forex", fm.FOREX)):
            rows = fm.build_list(items, [])
            out[key] = fm.attach_histories(rows, [])
        out["funds"] = fm.attach_fund_extras(out["funds"], [], fetch_facts=lambda url: {"a": 1, "b": 2, "c": 3})
        out["heatmap"] = fm.build_list(fm.COUNTRY_HEATMAP, [])
        out["sector_heatmap"] = fm.build_list(fm.SECTOR_HEATMAP, [])
        out["fx_usd"] = fm.fetch_fx_usd(["CHF", "DKK", "EUR", "TWD", "USD"])[0]
        out["benchmarks"] = fm.build_benchmarks()
        vix = fm.yf_history("^VIX", period="3mo", interval="1d")
        out["vix_last"] = float(vix["Close"].iloc[-1])
    else:
        with open(os.path.join(ROOT, "registry.json"), encoding="utf-8") as f:
            reg = [e for e in json.load(f)["symbols"] if e["kind"] == "yahoo" and e["status"] == "active"]
        for e in reg:
            df = fm.yf_history(e["symbol"], period="1mo", interval="1d", auto_adjust=False)
            out[e["symbol"]] = F.frame_digest(df)
            if e["tier"] == "hot":
                out[e["symbol"] + "|i"] = fm.fetch_intraday_history(e["symbol"])
        out["_n"] = {"symbols": len(reg), "hot": sum(1 for e in reg if e["tier"] == "hot")}
    for k in ("indices", "stocks", "funds", "commodities", "forex"):
        for r in out.get(k, []):
            r.pop("as_of", None)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(fm.sanitize_for_json(out), f, sort_keys=True, default=str)
    print(json.dumps({"http": dict(http), "total": sum(http.values()), "paced": fm._YF_REQS, "tz0": tz0, "tz1": fm.tz_cache_size(cache_dir)}))


def run_child(kind, cache_dir, memo, out_path, xdg):
    env = {k: v for k, v in os.environ.items() if k != "YF_CACHE_DIR"}
    env.update({"XDG_CACHE_HOME": xdg, "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""})
    if cache_dir:
        env["YF_CACHE_DIR"] = cache_dir
    args = [sys.executable, os.path.abspath(__file__), "--child", kind, "--out", out_path] + ([] if memo else ["--no-memo"])
    res = subprocess.run(args, capture_output=True, text=True, env=env, timeout=900, check=True)
    return json.loads(res.stdout.strip().splitlines()[-1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--child")
    ap.add_argument("--out")
    ap.add_argument("--no-memo", action="store_true")
    a = ap.parse_args()
    if a.child:
        return child(a.child, not a.no_memo, a.out)
    tmp = tempfile.mkdtemp(prefix="bench_fase1_")
    rows, same = [], {}
    for kind in ("v1", "v2"):
        cache = os.path.join(tmp, "yf-cache-" + kind)
        res = {}
        for label, cdir, memo, xdg in (("antes", None, False, "x-a"), ("después, frío", cache, True, "x-b"),
                                       ("después, caliente", cache, True, "x-c")):
            p = os.path.join(tmp, "%s-%s.json" % (kind, label.replace(", ", "-").replace("é", "e").replace("í", "i")))
            res[label] = (run_child(kind, cdir, memo, p, os.path.join(tmp, kind + xdg)), p)
        base = json.load(open(res["antes"][1], encoding="utf-8"))
        same[kind] = all(json.load(open(p, encoding="utf-8")) == base for _, p in res.values())
        for label, (r, _) in res.items():
            rows.append((kind, label, r["total"], r["http"].get("chart:1d", 0), r["paced"], r["tz0"], r["tz1"], ", ".join(
                "%s %d" % kv for kv in sorted(r["http"].items()))))
    print("| feed | escenario | HTTP Yahoo | de ellas `chart:1d` (zona horaria) | llamadas con ritmo | caché al empezar | caché al acabar | desglose |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        print("| %s | %s | %d | %d | %d | %s | %s | %s |" % r)
    print()
    for kind, ok in same.items():
        print("%s: salida publicable idéntica en los tres escenarios (campo a campo): %s" % (kind, "SÍ" if ok else "NO"))
    return 0 if all(same.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
