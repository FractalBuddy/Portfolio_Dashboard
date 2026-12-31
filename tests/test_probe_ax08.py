"""Pruebas de la sonda AX-08 (scripts/probe_ax08.py) y de su workflow manual (.github/workflows/probe-ax08.yml).

Sin red: el comparador con series sintéticas y la sonda entera con un yfinance falso cuyas llamadas pasan por una clase YfData falsa (la que la sonda
envuelve para contar peticiones). Cada prueba dice qué control negativo la tumba."""
import os
import types
from datetime import datetime, timezone

import pandas as pd
import pytest
import yaml

import probe_ax08 as px

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF = os.path.join(ROOT, ".github", "workflows", "probe-ax08.yml")
NOW = datetime(2026, 12, 18, 21, 30, tzinfo=timezone.utc)        # viernes, tras el cierre de EE. UU.


def frame(dates, close=None, vol=1000, div=None, tz="America/New_York", flat=()):
    """DataFrame como el de history(): índice con zona, OHLC, Volume, Dividends. `flat`: fechas con barra plana de volumen 0 (fantasma)."""
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz=tz) for d in dates])
    close = close or [100.0 + i for i in range(len(dates))]
    df = pd.DataFrame({"Open": [c * 0.99 for c in close], "High": [c * 1.01 for c in close], "Low": [c * 0.98 for c in close], "Close": close,
                       "Volume": [vol] * len(dates), "Dividends": [0.0] * len(dates), "Stock Splits": [0.0] * len(dates)}, index=idx)
    for d, v in (div or {}).items():
        df.loc[pd.Timestamp(d, tz=tz), "Dividends"] = v
    for d in flat:
        ts = pd.Timestamp(d, tz=tz)
        c = df.loc[ts, "Close"]
        df.loc[ts, ["Open", "High", "Low", "Volume"]] = [c, c, c, 0]
    return df


BDAYS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-11-02", "2026-12-18")]       # días hábiles hasta el viernes 18-12
LONG = frame(BDAYS)
SHORT_8D = frame(BDAYS[-6:], close=[100.0 + i for i in range(len(BDAYS) - 6, len(BDAYS))])  # mismos números que la cola de LONG


def cmp(short, long_, **kw):
    return px.compare(px.rows(short), px.rows(long_), **kw)


# ------------------------------------------------------------------------------------------------------------ comparador
def test_identico_cuando_la_corta_es_exactamente_la_cola_de_la_larga():
    """NEG: comparar también fechas anteriores al inicio de la corta, o exigir igualdad con tolerancia 0 en una suma con ruido."""
    r = cmp(SHORT_8D, LONG)
    assert r["verdict"] == "idéntico" and r["causes"] == [] and r["max_rel"] == 0.0


def test_ruido_de_coma_flotante_por_debajo_de_la_tolerancia_es_identico():
    noisy = SHORT_8D.copy()
    noisy[["Open", "High", "Low", "Close"]] = noisy[["Open", "High", "Low", "Close"]] * (1 + 1e-12)
    assert cmp(noisy, LONG)["verdict"] == "idéntico"


def test_desfase_de_una_barra_en_el_borde_es_borde_de_ventana():
    """La corta empieza una barra antes que lo que hay en la larga recortada: la primera fecha solo está en una. NEG: no mirar fechas."""
    long_missing_first = frame(BDAYS[:-6] + BDAYS[-5:], close=[100.0 + i for i in range(len(BDAYS)) if i != len(BDAYS) - 6])
    r = cmp(SHORT_8D, long_missing_first)
    assert r["verdict"] == "difiere" and r["causes"] == ["borde de ventana"], r


def test_barra_del_dia_en_curso_distinta_o_ausente():
    """NEG: tratar la última barra como una más (saldría «valores»/«fechas»)."""
    later = SHORT_8D.copy()
    later.iloc[-1, later.columns.get_loc("Close")] *= 1.003                 # la última barra cambió entre las dos descargas
    r = cmp(later, LONG)
    assert r["verdict"] == "difiere" and r["causes"] == ["barra del día en curso"], r
    r2 = cmp(SHORT_8D.iloc[:-1], LONG)                                      # la corta aún no trae la barra de hoy
    assert r2["causes"] == ["barra del día en curso"], r2


def test_barra_fantasma_en_una_sola_de_las_dos():
    """Una barra plana de volumen 0 que el filtro quitó en una serie (y no en la otra). NEG: no consultar la serie cruda."""
    d = BDAYS[-3]
    raw_long = frame(BDAYS, flat=[d])
    long_filtered = raw_long.drop(pd.Timestamp(d, tz="America/New_York"))
    r = px.compare(px.rows(SHORT_8D), px.rows(long_filtered), raw_long=px.rows(raw_long))
    assert r["verdict"] == "difiere" and r["causes"] == ["barra fantasma"], r


def test_barra_de_fin_de_semana():
    sat = "2026-12-12"
    short = frame(sorted(BDAYS[-6:] + [sat]))
    long_ = frame(BDAYS)
    short_rows = px.rows(short)
    long_rows = px.rows(long_)
    for d in short_rows:                                                   # mismos números en las fechas comunes
        if d in long_rows:
            short_rows[d] = dict(long_rows[d])
    r = px.compare(short_rows, long_rows)
    assert r["causes"] == ["fin de semana"], r


def test_ajuste_distinto_proporcion_constante():
    """auto_adjust con otro factor: mismas fechas, todos los precios ×k. NEG: no detectar la proporción constante (saldría «valores»)."""
    adj = SHORT_8D.copy()
    adj[["Open", "High", "Low", "Close"]] = adj[["Open", "High", "Low", "Close"]] * 0.9925
    r = cmp(adj, LONG)
    assert r["verdict"] == "difiere" and r["causes"] == ["ajuste"], r
    assert "0.99250000" in r["detail"][0]


def test_valores_distintos_sin_patron():
    bad = SHORT_8D.copy()
    bad.iloc[1, bad.columns.get_loc("Close")] *= 1.05
    bad.iloc[3, bad.columns.get_loc("Open")] *= 0.97
    r = cmp(bad, LONG)
    assert r["causes"] == ["valores"], r


def test_dividendos_y_volumen():
    d = BDAYS[-4]
    r = cmp(frame(BDAYS[-6:], close=[100.0 + i for i in range(len(BDAYS) - 6, len(BDAYS))], div={d: 0.25}), LONG)
    assert r["causes"] == ["dividendos"], r
    v = SHORT_8D.copy()
    v.iloc[2, v.columns.get_loc("Volume")] = 999
    assert cmp(v, LONG)["causes"] == ["volumen"]


def test_sin_datos():
    assert cmp(pd.DataFrame(), LONG)["verdict"] == "sin datos"
    assert cmp(SHORT_8D, pd.DataFrame())["verdict"] == "sin datos"


def test_referencia_que_empieza_despues_de_la_corta_no_cubre():
    """P-D: 90d frente a 1mo (la referencia es más corta que la ventana): `no cubre`, no «borde de ventana» ni «fechas». NEG: quitar la comprobación."""
    short_90 = frame(BDAYS[-30:], close=[100.0 + i for i in range(len(BDAYS) - 30, len(BDAYS))])
    ref_1mo = frame(BDAYS[-22:], close=[100.0 + i for i in range(len(BDAYS) - 22, len(BDAYS))])
    r = cmp(short_90, ref_1mo)
    assert r["verdict"] == "no cubre" and r["causes"] == ["no cubre"] and r["max_rel"] is None, r
    assert cmp(SHORT_8D, ref_1mo)["verdict"] == "idéntico"                  # la 8d sí cabe en la 1mo


def test_control_negativo_un_comparador_que_siempre_dice_identico_no_pasa(monkeypatch):
    """Si `compare` ignorase las diferencias, las pruebas de arriba lo cazarían: aquí se comprueba con uno así, a mano."""
    monkeypatch.setattr(px, "compare", lambda *a, **k: {"verdict": "idéntico", "causes": [], "detail": [], "max_rel": 0.0})
    adj = SHORT_8D.copy()
    adj["Close"] = adj["Close"] * 0.9
    assert px.compare(px.rows(adj), px.rows(LONG))["verdict"] == "idéntico"   # el roto dice idéntico...
    with pytest.raises(AssertionError):
        test_ajuste_distinto_proporcion_constante()                             # ...y la prueba real falla con él


def test_reglas_de_recorte():
    """«Últimos N días naturales» y «últimas K barras». NEG: invertir > y >= o contar barras en vez de días."""
    short_rows, long_rows = px.rows(SHORT_8D), px.rows(LONG)
    rules = px.cut_rules(short_rows, long_rows, 8, NOW.date())               # 18-12 - 8 = 10-12: fechas > 10-12 = 11, 14..18 = 6 barras
    assert rules == {"días >": True, "días >=": False, "barras": True}, rules
    assert px.cut_rules({}, long_rows, 8, NOW.date()) == {}


def test_ventanas_por_simbolo_como_el_fetch():
    """8d para todos (fetch_symbol), 90d además para los benchmarks (build_benchmarks), 5d además para XXXUSD=X (fetch_fx_usd)."""
    assert px.windows_for("AAPL") == ["8d"]
    assert px.windows_for("^GSPC") == ["8d", "90d"]
    assert px.windows_for("EURUSD=X") == ["8d", "5d"]
    assert px.windows_for("USDJPY=X") == ["8d"]


def test_las_ventanas_y_parametros_son_los_del_fetch_de_hoy():
    """Si el fetch cambia sus ventanas o parámetros, esta sonda deja de medir lo que dice. NEG: cambiar `8d`/`90d`/`5d`/`max` en fetch_market_data."""
    src = open(os.path.join(ROOT, "scripts", "fetch_market_data.py"), encoding="utf-8").read()
    for call in ('yf_history(symbol, period="8d", interval="1d")', 'yf_history(symbol, period="90d", interval="1d")',
                 'yf_history(f"{c}USD=X", period="5d", interval="1d")', 'def fetch_full_history(symbol, period="max")',
                 'hist = yf_history(symbol, period=period, interval="1d")', '("sp500", "^GSPC"), ("msci_world", "URTH")',
                 'hist = _drop_phantom_bars(hist.dropna(subset=["Close"]))'):
        assert call in src, call
    assert px.LONG_PERIOD == "max" and px.BENCHMARKS == ("^GSPC", "URTH")


def test_la_referencia_1mo_es_la_del_fetch_v2_de_hoy():
    """P-D: la sonda compara también con la ventana de un refresco normal de v2: period_for_gap(<= 20 días) = "1mo", pedida con auto_adjust=False por
    fm.yf_history. NEG: quitar 1mo de las referencias, pedirla con auto_adjust por defecto o que v2 cambie su ventana o sus parámetros."""
    import feed_v2
    assert feed_v2.period_for_gap(1) == feed_v2.period_for_gap(20) == px.V2_PERIOD == "1mo"
    src = open(os.path.join(ROOT, "scripts", "feed_v2.py"), encoding="utf-8").read()
    # REQUISITO CAMBIADO (fiabilidad de datos): v2 pide además keepna=True. No cambia la petición a Yahoo, solo qué filas devuelve yfinance.
    assert 'return fm.yf_history(sym, period=period, interval="1d", auto_adjust=False, keepna=True)' in src
    assert px.REFERENCES == (("max", {}), ("1mo", {"auto_adjust": False}))


# ------------------------------------------------------------------------------------------------------------ la sonda entera, Yahoo falso
class FakeYfData:
    calls = []
    fail_with = None

    def get(self, url, params=None, timeout=30):
        if FakeYfData.fail_with is not None:
            raise FakeYfData.fail_with
        FakeYfData.calls.append((url, dict(params or {})))
        return types.SimpleNamespace(status_code=200)


def make_fake_yf(series=None, empty=()):
    """history(period=...) devuelve la cola de LONG según el periodo (8d: 6 barras; 5d: 5; 1mo: 22; 90d: 64; max: todo). Cuenta como yfinance: zona horaria la
    1.ª vez por símbolo + 1 por llamada."""
    tz_cached = set()
    seen = []
    n = {"8d": 6, "5d": 5, "90d": 64, "1mo": 22}

    class Ticker:
        def __init__(self, sym):
            self.sym = sym

        def _get(self, params):
            FakeYfData().get("https://query2.finance.yahoo.com/v8/finance/chart/" + self.sym, params)

        def history(self, period="1mo", interval="1d", **kw):
            seen.append((self.sym, period, interval, tuple(sorted(kw.items()))))
            if self.sym not in tz_cached:
                self._get({"range": "1d", "interval": "1d"})
                tz_cached.add(self.sym)
            self._get({"range": period, "interval": interval})
            if self.sym in empty:
                return pd.DataFrame()
            base = (series or {}).get(self.sym, LONG)
            return base if period == "max" else base.iloc[-n[period]:]
    return types.SimpleNamespace(Ticker=Ticker, __version__="fake"), seen


@pytest.fixture(autouse=True)
def _reset():
    FakeYfData.calls, FakeYfData.fail_with = [], None
    orig = FakeYfData.get
    yield
    FakeYfData.get = orig


def run_probe(argv=(), yf=None, sleeps=None):
    lines = []
    yf = yf or make_fake_yf()[0]
    sleeps = [] if sleeps is None else sleeps
    rc = px.main(list(argv), yf=yf, yfdata_cls=FakeYfData, sleep=sleeps.append, out=lines.append, process=lambda df: df.dropna(subset=["Close"]),
                 now=NOW)
    return rc, lines


def test_sonda_por_defecto_presupuesto_tabla_y_veredictos():
    """11 símbolos, 36 history (11 max + 11 1mo + 11 8d + 90d de ^GSPC y URTH + 5d EURUSD=X) + 11 de zona horaria = 47 peticiones (<= MAX_HTTP 64).
    Cada corta se compara con max y con 1mo; 90d frente a 1mo «no cubre». NEG: pedir una referencia por ventana, olvidar una ventana, la referencia 1mo
    o URTH, o no imprimir la tabla/veredicto."""
    yf, seen = make_fake_yf()
    sleeps = []
    rc, lines = run_probe(yf=yf, sleeps=sleeps)
    text = "\n".join(lines)
    assert rc == 0
    assert len(FakeYfData.calls) == 47 <= px.MAX_HTTP == 64 and len(seen) == 36
    assert sum(1 for s in seen if s[1] == "max") == 11 and sum(1 for s in seen if s[1] == "1mo") == 11
    assert [s[1] for s in seen if s[0] == "URTH"] == ["max", "1mo", "8d", "90d"]
    assert all(s[2] == "1d" and s[3] == () for s in seen if s[1] != "1mo")    # interval="1d" y el resto por defecto, como el fetch v1
    assert all(s[3] == (("auto_adjust", False),) for s in seen if s[1] == "1mo")   # 1mo como v2
    assert len(sleeps) == len(seen) and min(sleeps) >= 1.5
    assert "| símbolo | ventana | referencia | resultado |" in text and text.count("| idéntico |") == 26
    assert text.count("| no cubre |") == 2 and "| ^GSPC | 90d | 1mo | no cubre |" in text and "| URTH | 90d | 1mo | no cubre |" in text
    assert "| URTH | 8d | max | idéntico |" in text and "| URTH | 90d | max | idéntico |" in text
    for w in ("8d", "90d", "5d"):
        assert "VEREDICTO %s vs max: RECORTABLE" % w in text
    for w in ("8d", "5d"):
        assert "VEREDICTO %s vs 1mo: RECORTABLE" % w in text
    assert "VEREDICTO 90d vs 1mo: NO APLICA: la referencia 1mo no cubre la ventana 90d (2 símbolos)" in text
    assert "RESUMEN: 28 comparaciones; peticiones HTTP a Yahoo: 47" in text


def test_veredicto_no_recortable_si_alguno_difiere():
    """La serie `max` de JPM trae otra última barra que su `8d` (cambió entre las dos descargas). NEG: veredicto que no mire todos los símbolos."""
    other = frame(BDAYS, close=[100.0 + i + (0.5 if i == len(BDAYS) - 1 else 0) for i in range(len(BDAYS))])
    yf, _ = make_fake_yf(series={"JPM": other})
    base = yf.Ticker

    class T(base):
        def history(self, period="1mo", interval="1d", **kw):
            df = super().history(period, interval, **kw)
            return LONG.iloc[-6:] if (self.sym == "JPM" and period == "8d") else df
    rc, lines = run_probe(yf=types.SimpleNamespace(Ticker=T, __version__="fake"))
    text = "\n".join(lines)
    assert rc == 0
    assert "| JPM | 8d | max | difiere | barra del día en curso |" in text
    assert "| JPM | 8d | 1mo | difiere | barra del día en curso |" in text     # la 1mo de JPM también trae la otra última barra
    assert "VEREDICTO 8d vs max: NO recortable tal cual: 10/11 idénticos; difiere por barra del día en curso 1" in text
    assert "VEREDICTO 8d vs 1mo: NO recortable tal cual: 10/11 idénticos; difiere por barra del día en curso 1" in text


def test_para_limpio_ante_429_sin_reintentos():
    """NEG: reintentar tras un 429 o seguir con el siguiente símbolo."""
    class RateLimit(Exception):
        pass
    yf, seen = make_fake_yf()
    FakeYfData.fail_with = RateLimit("Too Many Requests. Rate limited.")
    rc, lines = run_probe(yf=yf)
    assert rc == 1 and len(seen) == 1 and FakeYfData.calls == []
    assert "PARADA: 429 de Yahoo" in lines[-1]


def test_tope_de_peticiones(monkeypatch):
    """NEG: comprobar el tope después de pedir (se pasaría en 1)."""
    monkeypatch.setattr(px, "MAX_HTTP", 5)
    rc, lines = run_probe()
    assert rc == 1 and len(FakeYfData.calls) == 5 and "PARADA: tope de 5 peticiones" in lines[-1]


def test_restaura_yfdata_get_aunque_pare():
    orig = FakeYfData.get
    FakeYfData.fail_with = RuntimeError("too many requests 429")
    run_probe()
    assert FakeYfData.get is orig


def test_simbolo_vacio_no_cuenta_como_comparacion_util():
    yf, _ = make_fake_yf(empty={"AAPL"})
    rc, lines = run_probe(["--symbols", "AAPL"], yf=yf)
    assert rc == 1 and any("| AAPL | 8d | max | sin datos |" in x for x in lines) and any("| AAPL | 8d | 1mo | sin datos |" in x for x in lines)


@pytest.mark.parametrize("bad", ["AAPL;rm", "../x", ",".join("S%d" % i for i in range(17)), "a b", "A..B"])
def test_argumentos_invalidos_salen_2(bad):
    rc, lines = run_probe(["--symbols", bad])
    assert rc == 2 and FakeYfData.calls == []


def test_simbolos_por_defecto_y_normalizacion():
    assert px.parse_symbols("") == list(px.DEFAULT_SYMBOLS) and len(px.DEFAULT_SYMBOLS) == 11
    assert "URTH" in px.DEFAULT_SYMBOLS and px.windows_for("URTH") == ["8d", "90d"]       # P-E: el otro benchmark de 90d (dividendos frecuentes)
    assert px.MAX_SYMBOLS == 16
    assert px.parse_symbols(" aapl, swda.l ,AAPL") == ["AAPL", "SWDA.L"]
    kinds = px.DEFAULT_SYMBOLS
    assert {"^GSPC", "EURUSD=X", "GC=F"} <= set(kinds) and sum(1 for s in kinds if s.endswith(".L")) == 2


def test_no_escribe_ficheros(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run_probe()
    assert list(tmp_path.iterdir()) == []


def test_el_post_proceso_por_defecto_es_el_del_fetch():
    """default_process = dropna(Close) + fm._drop_phantom_bars (lo que hace yf_history). NEG: cambiar el post-proceso de la sonda."""
    import fetch_market_data as fm
    raw = frame(BDAYS[-8:], close=[100, 101, 102, 140, 103, 104, 105, 106], flat=[BDAYS[-5]])
    raw.iloc[0, raw.columns.get_loc("Close")] = float("nan")
    got = px.default_process(raw)
    want = fm._drop_phantom_bars(raw.dropna(subset=["Close"]))
    assert got.equals(want) and len(got) == 6


# ------------------------------------------------------------------------------------------------------------ workflow
def _wf():
    with open(WF, encoding="utf-8") as f:
        return yaml.load(f, Loader=yaml.BaseLoader)


def test_workflow_solo_manual_y_solo_lectura():
    """NEG: añadir schedule/push, permisos de escritura, secretos, artefactos o commits."""
    wf = _wf()
    assert set(wf["on"].keys()) == {"workflow_dispatch"}
    assert wf["permissions"] == {"contents": "read"} and wf["jobs"]["probe"]["permissions"] == {"contents": "read"}
    assert wf["concurrency"]["group"] == "probe-ax08"
    assert int(wf["jobs"]["probe"]["timeout-minutes"]) <= 15
    text = open(WF, encoding="utf-8").read()
    for bad in ("secrets.", "schedule", "upload-artifact", "git push", "git commit", "deploy-pages", "SUPABASE", "write"):
        assert bad not in text, bad


def test_workflow_mismos_sha_y_simbolos_por_env():
    text = open(WF, encoding="utf-8").read()
    ref = open(os.path.join(ROOT, ".github", "workflows", "fetch-probe.yml"), encoding="utf-8").read()
    uses = [ln.strip().split("uses:")[1].split("#")[0].strip() for ln in text.splitlines() if "uses:" in ln]
    assert uses and all(u in ref for u in uses)
    steps = _wf()["jobs"]["probe"]["steps"]
    run_steps = [s.get("run", "") for s in steps]
    assert any("scripts/probe_ax08.py" in r for r in run_steps)
    assert all("${{" not in r for r in run_steps)
    probe = next(s for s in steps if "probe_ax08" in s.get("run", ""))
    assert probe["env"] == {"SYMBOLS": "${{ inputs.symbols }}"}
