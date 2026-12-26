"""FIXES_FETCH_FASE1: eficiencia del fetch SIN cambiar ningún dato publicado.

* AX-06: caché de zona horaria de yfinance conservada entre runs (YF_CACHE_DIR + actions/cache solo de tkr-tz.db).
* AX-10: recuento de peticiones HTTP reales a Yahoo, SOLO en el log (health.json no cambia de esquema).
* AX-08 (parte demostrable): compute_fund_analytics reutiliza la serie `max` que attach_histories ya descargó en el run.
* Guardia: `info` (3 peticiones) solo se pide para las acciones de v1; v2 no lo pide nunca.

Todo sin red: Yahoo falso a nivel HTTP (tests/yf_http_fakes.py) o `yf.Ticker` falso. Cada prueba dice qué control negativo la tumba.
"""
import ast
import json
import os
import pathlib
import sqlite3
import subprocess
import sys

import pandas as pd
import pytest

import fetch_market_data as fm

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAKES = ROOT / "tests" / "yf_http_fakes.py"
WF = ROOT / ".github" / "workflows"
CACHE_SHA = "actions/cache/{}@55cc8345863c7cc4c66a329aec7e433d2d1c52a9"


# ------------------------------------------------------------------------------------------------------------ AX-06: caché de zona horaria
def _fresh_process(tmp_path, symbols, calls, cache_dir=None):
    """Un proceso Python NUEVO (como un runner nuevo: cachés de yfinance en memoria vacías) contra el Yahoo falso. La caché de disco por
    defecto de yfinance se aísla con XDG_CACHE_HOME para que nada de la máquina se cuele en la medida."""
    env = {k: v for k, v in os.environ.items() if k not in ("YF_CACHE_DIR",)}
    env.update({"XDG_CACHE_HOME": str(tmp_path / "xdg"), "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9",
                "NO_PROXY": "", "PYTHONDONTWRITEBYTECODE": "1"})
    if cache_dir:
        env["YF_CACHE_DIR"] = str(cache_dir)
    out = subprocess.run([sys.executable, str(FAKES), "--symbols", ",".join(symbols), "--calls", ",".join(calls)],
                         capture_output=True, text=True, env=env, timeout=120, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


SYMS = ["AAA", "BBB.L", "CCC", "EURXXX=X"]


def test_ax06_con_cache_persistente_el_segundo_run_no_pide_la_zona_horaria_y_los_datos_son_identicos(tmp_path):
    cache = tmp_path / "yf-cache"
    cold = _fresh_process(tmp_path, SYMS, ["8d", "max"], cache)
    warm = _fresh_process(tmp_path, SYMS, ["8d", "max"], cache)
    assert cold["http"]["chart:1d"] == len(SYMS)            # runner nuevo: 1 petición de zona horaria por símbolo (lo medido en la sonda)
    assert warm["http"].get("chart:1d", 0) == 0             # con la caché restaurada: ninguna
    assert warm["tz_cached"] == len(SYMS)
    # el resto de peticiones (las de datos) no cambia, y lo devuelto es idéntico (fechas con su zona, cierres, divisa)
    assert {k: v for k, v in cold["http"].items() if k != "chart:1d"} == warm["http"]
    assert cold["frames"] == warm["frames"]
    # Control negativo: sin YF_CACHE_DIR cada proceso vuelve a pagar la zona horaria (es lo que pasa hoy en Actions).
    a = _fresh_process(tmp_path / "n1", SYMS, ["8d"])
    b = _fresh_process(tmp_path / "n2", SYMS, ["8d"])
    assert a["http"]["chart:1d"] == b["http"]["chart:1d"] == len(SYMS)
    assert a["frames"] == {k: v for k, v in cold["frames"].items() if k.endswith("|8d")}


def test_ax06_un_ticker_sin_datos_no_se_guarda_y_se_sigue_preguntando(tmp_path):
    """yfinance solo guarda zonas válidas: la caché no ahorra nada con los tickers muertos (AX-09 queda para la Parte 3) ni les inventa zona."""
    cache = tmp_path / "c"
    _fresh_process(tmp_path, ["AAA", "DEADZ"], ["8d"], cache)
    warm = _fresh_process(tmp_path, ["AAA", "DEADZ"], ["8d"], cache)
    assert warm["tz_cached"] == 1 and warm["http"]["chart:1d"] == 1
    assert warm["frames"]["DEADZ|8d"].startswith("error:")


def test_configure_yf_cache_sin_variable_no_toca_yfinance(monkeypatch):
    called = []
    monkeypatch.setattr(fm.yf, "set_tz_cache_location", lambda p: called.append(p))
    assert fm.configure_yf_cache({}) is None and fm.configure_yf_cache({"YF_CACHE_DIR": "  "}) is None
    assert called == []


def test_configure_yf_cache_conserva_una_base_valida_y_borra_una_ilegible(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(fm.yf, "set_tz_cache_location", lambda p: called.append(p))
    good = tmp_path / "good"
    good.mkdir()
    con = sqlite3.connect(good / "tkr-tz.db")
    con.execute("CREATE TABLE _tz_kv (key VARCHAR(255) PRIMARY KEY, value VARCHAR(255)) WITHOUT ROWID")
    con.executemany("INSERT INTO _tz_kv VALUES (?, ?)", [("AAA", "America/New_York"), ("BBB.L", "Europe/London")])
    con.commit()
    con.close()
    assert fm.configure_yf_cache({"YF_CACHE_DIR": str(good)}) == str(good)
    assert (good / "tkr-tz.db").exists() and fm.tz_cache_size(str(good)) == 2
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "tkr-tz.db").write_bytes(b"esto no es sqlite" * 100)
    (bad / "tkr-tz.db-wal").write_bytes(b"x")
    assert fm.configure_yf_cache({"YF_CACHE_DIR": str(bad)}) == str(bad)
    assert not (bad / "tkr-tz.db").exists() and not (bad / "tkr-tz.db-wal").exists()     # se empieza de cero, como un runner nuevo
    assert called == [str(good), str(bad)]
    assert fm.tz_cache_size(str(bad)) is None and fm.tz_cache_size(None) is None


def test_configure_yf_cache_si_yfinance_falla_sigue_sin_cache(tmp_path, monkeypatch, capsys):
    def boom(p):
        raise OSError("solo lectura")
    monkeypatch.setattr(fm.yf, "set_tz_cache_location", boom)
    assert fm.configure_yf_cache({"YF_CACHE_DIR": str(tmp_path / "x")}) is None
    assert "sin caché persistente" in capsys.readouterr().err


def _wf(name):
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("wf_name,job,build_step,feed", [("update-data.yml", "fetch", "Fetch market data", "feed1"),
                                                         ("publish-feed-v2.yml", "fetch", "Build feed v2", "feed2")])
def test_ax06_workflows_conservan_solo_tkr_tz_db_sin_permisos_nuevos(wf_name, job, build_step, feed):
    wf = _wf(wf_name)
    steps = wf["jobs"][job]["steps"]
    names = [s.get("name") for s in steps]
    i_key, i_res = names.index("yfinance timezone cache key"), names.index("Restore yfinance timezone cache")
    i_build, i_save = names.index(build_step), names.index("Save yfinance timezone cache")
    assert i_key < i_res < i_build < i_save
    res, save, build = steps[i_res], steps[i_save], steps[i_build]
    assert res["uses"].startswith(CACHE_SHA.format("restore")) and save["uses"].startswith(CACHE_SHA.format("save"))
    want = ["${{ runner.temp }}/yf-cache/tkr-tz.db", "${{ runner.temp }}/yf-cache/tkr-tz.db-wal"]
    for s in (res, save):
        assert s["with"]["path"].strip().splitlines() == want                     # SOLO la base de zonas: nunca cookies.db ni isin-tkr.db ni la carpeta
        assert s["with"]["key"] == "yf-tz-v1-%s-${{ steps.tzkey.outputs.month }}-${{ github.run_id }}-${{ github.run_attempt }}" % feed
        assert s["continue-on-error"] is True and s["timeout-minutes"] <= 2
        assert "env" not in s and "secrets" not in json.dumps(s)
    assert res["with"]["restore-keys"] == "yf-tz-v1-%s-${{ steps.tzkey.outputs.month }}-" % feed
    assert save["if"] == "${{ !cancelled() }}"
    assert build["env"]["YF_CACHE_DIR"] == "${{ runner.temp }}/yf-cache"
    assert steps[i_key]["run"].strip() == 'echo "month=$(date -u +%Y-%m)" >> "$GITHUB_OUTPUT"'
    # permisos del job sin cambios (mínimos)
    assert wf["jobs"][job]["permissions"] == {"contents": "read"}


# Huella (sha256 del JSON ordenado, como tests/test_deploy_reintento.py) de cada job `fetch` en main ANTES de esta fase: quitando lo añadido aquí
# (los 3 pasos de caché y la variable YF_CACHE_DIR) el job tiene que volver a ser idéntico, byte a byte.
FETCH_BEFORE = {"publish-feed-v2.yml": ("Build feed v2", "b354dbdfe6853c77ebe3d00c6180931b1e12297e35b4bcb4a995047aaac642bd"),
                "update-data.yml": ("Fetch market data", "60be0645799777646d453551e0b91f50769fad51ff3c34186dae8c73f7c02a6b")}


@pytest.mark.parametrize("wf_name", sorted(FETCH_BEFORE))
def test_ax06_el_job_fetch_sin_la_cache_es_identico_al_de_antes(wf_name):
    import copy
    import hashlib
    build_step, before = FETCH_BEFORE[wf_name]
    job = copy.deepcopy(_wf(wf_name)["jobs"]["fetch"])
    if wf_name == "publish-feed-v2.yml":
        # REQUISITO CAMBIADO (ESCALA_V2, bloque 1): también se quita lo añadido después (caché del sitio anterior, tests/test_workflow_cache_v2.py).
        from test_workflow_cache_v2 import fetch_sin_cache_sitio
        job = fetch_sin_cache_sitio(job)
    added = ("yfinance timezone cache key", "Restore yfinance timezone cache", "Save yfinance timezone cache")
    assert sum(1 for s in job["steps"] if s.get("name") in added) == 3
    job["steps"] = [s for s in job["steps"] if s.get("name") not in added]
    build = next(s for s in job["steps"] if s.get("name") == build_step)
    assert build["env"].pop("YF_CACHE_DIR") == "${{ runner.temp }}/yf-cache"
    if wf_name == "update-data.yml":
        # REQUISITO CAMBIADO (FIXES_SPLITS_AUTO): el generador recibe allow_regression (en v2 lo quita fetch_sin_cache_sitio).
        assert build["env"].pop("SANITY_ALLOW_REGRESSION") == "${{ inputs.allow_regression }}"
    assert hashlib.sha256(json.dumps(job, sort_keys=True).encode()).hexdigest() == before


def test_ax06_la_cache_vive_fuera_del_arbol_publicado():
    """Ni el artefacto del v1 (data.json, meta.json) ni el sitio v2 (site/) incluyen ${{ runner.temp }}: la caché no se publica."""
    for wf_name, job, step_name in (("update-data.yml", "fetch", "Upload feed artifact"), ("publish-feed-v2.yml", "fetch", "Upload site artifact")):
        s = next(x for x in _wf(wf_name)["jobs"][job]["steps"] if x.get("name") == step_name)
        assert "runner.temp" not in s["with"]["path"] and "yf-cache" not in s["with"]["path"]


# ------------------------------------------------------------------------------------------------------------ AX-10: recuento HTTP (log)
def test_ax10_cuenta_peticiones_reales_por_clase_y_restaura_yfinance():
    from yfinance.data import YfData
    orig_get, orig_post = YfData.get, YfData.post
    seen = []

    def fake_get(self, url, params=None, timeout=30):
        seen.append(url)
        return "r"
    YfData.get = fake_get
    try:
        with fm.YahooHttpCount() as c:
            d = YfData()
            d.get("https://query2.finance.yahoo.com/v8/finance/chart/AAA", params={"range": "1d"})
            d.get("https://query2.finance.yahoo.com/v8/finance/chart/AAA", {"period1": 1})
            d.get("https://query2.finance.yahoo.com/v10/finance/quoteSummary/AAA")
            d.get("https://query1.finance.yahoo.com/v7/finance/quote?symbols=AAA")
            d.get("https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/AAA")
        assert dict(c.by) == {"chart:1d": 1, "chart:periodo": 1, "quoteSummary": 1, "quote": 1, "timeseries": 1} and c.total == 5
        assert len(seen) == 5                                           # pasa la llamada tal cual a lo que había debajo
        assert YfData.get is fake_get                                   # restaurado al salir
        with pytest.raises(ZeroDivisionError):
            with fm.YahooHttpCount():
                1 / 0
        assert YfData.get is fake_get and YfData.post is orig_post      # restaurado también si el bloque lanza
    finally:
        YfData.get, YfData.post = orig_get, orig_post


def test_ax10_v2_lo_cuenta_y_health_json_solo_gana_run_yahoo_http(world, tmp_path):
    # REQUISITO CAMBIADO (FIXES_IMPL1_YAHOO_HTTP_SONDA, decisión P1 = A): antes el contador NO iba a health.json; ahora va como `run.yahoo_http`
    # (aditivo). Se mantiene lo demás: las claves de antes de `run` siguen todas, en su orden, y no aparece nada más. Detalle en test_impl1_yahoo_http.py.
    from datetime import date

    import sanity_check_v2 as sc
    from v2_world import REG, gen, jl
    out, run = gen(tmp_path, "a")
    assert isinstance(run.yahoo_http, fm.YahooHttpCount)
    health = jl(out, "health.json")
    assert list(health["run"]) == ["duration_s", "yahoo_calls", "yahoo_requests", "http_requests", "yahoo_rate_limited",
                                   "yahoo_abandoned", "budget_exhausted", "yahoo_http"]
    assert json.dumps(health).count("yahoo_http") == 1
    assert sc.check_site(str(out / "v2"), REG, None, today=date(2026, 10, 27))[0] == []


# ------------------------------------------------------------------------------------------------------------ AX-08: `max` de los fondos
class _FakeTicker:
    """yf.Ticker falso: serie diaria larga (5 años) determinista por símbolo; cuenta cada history() por (símbolo, periodo)."""
    calls = []

    def __init__(self, symbol):
        self.ticker = symbol
        self.history_metadata = {"currency": "GBp"}

    def history(self, period=None, interval="1d", **kw):
        _FakeTicker.calls.append((self.ticker, period, interval))
        n = {"max": 1400, "8d": 6, "2d": 40}.get(period, 30)
        freq = "5min" if interval == "5m" else "B"
        idx = pd.date_range(end="2026-12-17", periods=n, freq=freq, tz="Europe/London")
        base = 100 + sum(map(ord, self.ticker)) % 50
        close = [base * (1 + 0.0004 * i + 0.01 * ((i * 37) % 11 - 5) / 5) for i in range(n)]
        return pd.DataFrame({"Open": close, "High": [c * 1.01 for c in close], "Low": [c * 0.99 for c in close], "Close": close,
                             "Volume": [1000.0 + i for i in range(n)]}, index=idx)


def _funds_pipeline(monkeypatch, reuse=True):
    _FakeTicker.calls = []
    monkeypatch.setattr(fm.yf, "Ticker", _FakeTicker)
    monkeypatch.setattr(fm, "YF_REQ_GAP", (0.0, 0.0))
    monkeypatch.setattr(fm, "_FULL_SERIES", {} if reuse else _NoMemo())
    funds = fm.build_list(fm.FUNDS, [])
    funds = fm.attach_histories(funds, [])
    funds = fm.attach_fund_extras(funds, [], fetch_facts=lambda url: {"a": 1, "b": 2, "c": 3})
    return json.loads(json.dumps(fm.sanitize_for_json(funds))), list(_FakeTicker.calls)


class _NoMemo(dict):
    """Simula el código anterior: nada se guarda, así que compute_fund_analytics pide su propia serie."""
    def __setitem__(self, k, v):
        pass


def test_ax08_analytics_de_fondos_reutiliza_la_serie_max_y_lo_publicado_es_identico(monkeypatch):
    new, calls_new = _funds_pipeline(monkeypatch, reuse=True)
    old, calls_old = _funds_pipeline(monkeypatch, reuse=False)
    assert new == old                                                    # fila completa de cada fondo, campo a campo (history, analytics...)
    assert all(f.get("analytics", {}).get("period_returns") for f in new)  # el caso no es trivial: hay analytics de verdad
    syms = [f[0] for f in fm.FUNDS]
    for s in syms:
        assert calls_new.count((s, "max", "1d")) == 1                    # antes 2 (gráfico + analytics)
        assert calls_old.count((s, "max", "1d")) == 2
    assert len(calls_old) - len(calls_new) == len(syms)


def test_ax08_sin_serie_del_run_analytics_la_pide_como_siempre(monkeypatch):
    _FakeTicker.calls = []
    monkeypatch.setattr(fm.yf, "Ticker", _FakeTicker)
    monkeypatch.setattr(fm, "YF_REQ_GAP", (0.0, 0.0))
    out = fm.compute_fund_analytics("SWDA.L")
    assert out["period_returns"] and _FakeTicker.calls == [("SWDA.L", "max", "1d")]


def test_ax08_solo_se_guarda_la_serie_max_no_vacia(monkeypatch):
    monkeypatch.setattr(fm.yf, "Ticker", _FakeTicker)
    monkeypatch.setattr(fm, "YF_REQ_GAP", (0.0, 0.0))
    fm.fetch_full_history("AAA", period="10y")
    assert "AAA" not in fm._FULL_SERIES
    fm.fetch_full_history("AAA")
    assert "AAA" in fm._FULL_SERIES and len(fm._FULL_SERIES["AAA"]) == 1400


# ------------------------------------------------------------------------------------------------------------ guardia de `info`
def _attr_users(path, attr):
    """Funciones (nombre) de `path` que leen `<algo>.<attr>`."""
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    out = set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for n in ast.walk(fn):
                if isinstance(n, ast.Attribute) and n.attr == attr and isinstance(n.ctx, ast.Load):
                    out.add(fn.name)
    return out


def test_info_solo_se_pide_para_las_acciones_de_v1_y_nunca_en_v2():
    """`Ticker.info` cuesta 3 peticiones y en divisas/futuros/índices casi no trae nada (sonda AUD5). Hoy solo lo pide fetch_stock_profile,
    que solo recibe `stocks`. Si alguien lo añade en otro sitio (o en v2), esta prueba lo dice."""
    assert _attr_users(ROOT / "scripts" / "fetch_market_data.py", "info") == {"fetch_stock_profile"}
    for name in ("feed_v2.py", "feed_v2_common.py"):
        assert _attr_users(ROOT / "scripts" / name, "info") == set(), name
    src = (ROOT / "scripts" / "fetch_market_data.py").read_text(encoding="utf-8")
    assert src.count("attach_profiles(") == 2 and "stocks = attach_profiles(stocks, prev)" in src   # definición + única llamada
    for sym, *_ in fm.STOCKS:
        assert not (sym.startswith("^") or sym.endswith("=X") or sym.endswith("=F")), sym


# ---- los tests no dependen de lo que lleve abierto el proceso de pytest (el presupuesto del módulo cuenta desde su importación)
def _pytest_envejecido(tmp_path, extra=""):
    """Corre un test que necesita presupuesto en un pytest aparte cuyo módulo «se importó hace una hora»."""
    tests = os.path.dirname(os.path.abspath(__file__))
    (tmp_path / "envejece.py").write_text("import fetch_market_data as fm\nfm._DEADLINE -= 3600\nfm._HARD_DEADLINE -= 3600\n" + extra)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path), os.path.join(tests, "..", "scripts")]))
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "envejece", "-p", "no:cacheprovider", "--basetemp=%s" % (tmp_path / "bt"),
                           os.path.join(tests, "test_fetch_fase1.py") + "::test_ax08_solo_se_guarda_la_serie_max_no_vacia"], env=env, capture_output=True, text=True, timeout=300)


def test_un_proceso_de_pytest_largo_no_agota_el_presupuesto_de_los_tests(tmp_path):
    r = _pytest_envejecido(tmp_path)
    assert r.returncode == 0, r.stdout[-2000:]


def test_control_negativo_sin_renovar_el_presupuesto_ese_test_falla(tmp_path):
    # anula solo la renovación de conftest: los presupuestos se quedan como estaban al importar
    r = _pytest_envejecido(tmp_path, """import pytest
_set = pytest.MonkeyPatch.setattr
def _sin_renovar(self, target, name, *a, **k):
    if name not in ("_DEADLINE", "_HARD_DEADLINE"):
        _set(self, target, name, *a, **k)
pytest.MonkeyPatch.setattr = _sin_renovar
""")
    assert r.returncode == 1 and "1 failed" in r.stdout
