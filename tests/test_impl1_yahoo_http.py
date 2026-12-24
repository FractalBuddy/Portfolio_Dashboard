"""IMPL1 punto 1 (decisión P1 = A): `run.yahoo_http` en health.json del feed v2 = peticiones HTTP REALES a Yahoo del run, por clase.

Todo sin red: el mundo v2 simulado (tests/v2_world.py) y, debajo de cada history(), una petición al Yahoo falso a nivel HTTP (tests/yf_http_fakes.py),
para que el contador real (fm.YahooHttpCount, que envuelve YfData.get/post) vea tráfico. Cada prueba dice qué control negativo la tumba.
"""
import copy
import json
import types
from datetime import date

import pytest

import feed_v2 as f2
import fetch_market_data as fm
import sanity_check_v2 as sc
import yf_http_fakes as F
from v2_world import REG, gen, jl

TODAY = date(2026, 10, 27)
CHART = "https://query2.finance.yahoo.com/v8/finance/chart/"


@pytest.fixture()
def http_world(world, monkeypatch):
    """El mundo v2 de siempre, pero cada history() hace además UNA petición GET al Yahoo falso (rango = periodo pedido, o «periodo» si va por fechas)."""
    from yfinance.data import YfData
    monkeypatch.setattr(YfData, "get", YfData.get)          # monkeypatch restaura lo que F.install() sustituye
    monkeypatch.setattr(YfData, "post", YfData.post)
    F.install()
    inner = fm.yf_history

    def wrapped(symbol, *a, **k):
        period = k.get("period")
        YfData().get(CHART + symbol, params={"range": period} if period else {"period1": 1})
        return inner(symbol, *a, **k)
    monkeypatch.setattr(fm, "yf_history", wrapped)
    monkeypatch.setattr(f2, "time", types.SimpleNamespace(monotonic=lambda: 0.0))    # duración = 0: health.json determinista
    return world


def check_published(health, counter):
    """Lo que el campo debe cumplir. Se usa también en el control negativo (debe fallar si el campo no está o no cuadra)."""
    yh = health["run"]["yahoo_http"]
    assert set(yh) == {"total", "by_kind"}
    assert yh["by_kind"] == {k: v for k, v in sorted(counter.by.items()) if v > 0}
    assert yh["total"] == sum(yh["by_kind"].values()) == counter.total


# ------------------------------------------------------------------------------------------------------------ publicado y cuadra con el log
def test_health_publica_run_yahoo_http_igual_que_el_contador_del_log(http_world, tmp_path):
    """NEG: quitar el bloque `doc["run"]["yahoo_http"] = yh` de build_health (KeyError) o publicar otra cosa que el contador."""
    out, run = gen(tmp_path, "a")
    health = jl(out, "health.json")
    check_published(health, run.yahoo_http)
    assert health["run"]["yahoo_http"]["total"] > 0 and any(k.startswith("chart:") for k in health["run"]["yahoo_http"]["by_kind"])
    assert list(health["run"])[-1] == "yahoo_http"                       # al final de `run`: las claves de antes no se mueven
    assert sc.check_site(str(out / "v2"), REG, None, today=TODAY)[0] == []


def test_control_negativo_sin_el_campo_la_comprobacion_falla(http_world, tmp_path, monkeypatch):
    """Control negativo del anterior: con el campo quitado, `check_published` tiene que fallar (si no fallara, el test de arriba no probaría nada)."""
    monkeypatch.setattr(f2, "yahoo_http_doc", lambda counter: None)
    out, run = gen(tmp_path, "a")
    health = jl(out, "health.json")
    assert "yahoo_http" not in health["run"]
    with pytest.raises(KeyError):
        check_published(health, run.yahoo_http)
    bad = copy.deepcopy(health)
    bad["run"]["yahoo_http"] = {"total": 1, "by_kind": {"chart:1mo": 1}}  # forma válida, cifra que no es la del contador
    with pytest.raises(AssertionError):
        check_published(bad, run.yahoo_http)


# ------------------------------------------------------------------------------------------------------------ el resto de health.json, idéntico
def test_resto_de_health_json_identico_campo_a_campo_con_y_sin_el_campo(http_world, tmp_path, monkeypatch):
    """Mismo mundo, mismo instante: con el cambio y sin él (yahoo_http_doc -> None, = código anterior) health.json es igual quitando run.yahoo_http.
    NEG: cambiar o mover cualquier otra clave de health.json en build_health."""
    out_a, _ = gen(tmp_path, "con")
    with_field = jl(out_a, "health.json")
    monkeypatch.setattr(f2, "yahoo_http_doc", lambda counter: None)
    out_b, _ = gen(tmp_path, "sin")
    without = jl(out_b, "health.json")
    assert "yahoo_http" in with_field["run"] and "yahoo_http" not in without["run"]
    stripped = copy.deepcopy(with_field)
    del stripped["run"]["yahoo_http"]
    assert stripped == without                                             # campo a campo (dict ==, recursivo)
    assert list(stripped["run"]) == list(without["run"]) and list(stripped) == list(without)   # y en el mismo orden
    for rel in ("index.json", "s/AAPL/latest.json", "macro.json", "crypto/latest.json"):    # el resto del sitio, byte a byte
        assert (out_a / "v2" / rel).read_bytes() == (out_b / "v2" / rel).read_bytes(), rel


def test_tamano_que_anade_el_campo(http_world, tmp_path, monkeypatch):
    """Lo que añade a health.json (tope 200 KB). Con 7 símbolos Yahoo del mundo; el informe da la cifra real esperada (~15 clases)."""
    out_a, _ = gen(tmp_path, "con")
    monkeypatch.setattr(f2, "yahoo_http_doc", lambda counter: None)
    out_b, _ = gen(tmp_path, "sin")
    added = (out_a / "v2" / "health.json").stat().st_size - (out_b / "v2" / "health.json").stat().st_size
    worst = len(json.dumps({"yahoo_http": {"total": 10**6, "by_kind": {"chart:%010d" % i: 10**6 for i in range(30)}}}, separators=(",", ":")))
    print("bytes añadidos: %d (peor caso con 30 clases: %d)" % (added, worst))
    assert 0 < added < 600 and worst < 1200


# ------------------------------------------------------------------------------------------------------------ forma del campo
def test_yahoo_http_doc_forma_y_saneado():
    """NEG: dejar pasar clases con forma rara, escribir clases a 0, o que total != suma."""
    c = types.SimpleNamespace(by={"chart:8d": 3, "quoteSummary": 2, "chart:1d": 0, "<rara>": 4, "chart:periodo": 1})
    assert f2.yahoo_http_doc(c) == {"total": 10, "by_kind": {"chart:8d": 3, "chart:periodo": 1, "otro": 4, "quoteSummary": 2}}
    assert f2.yahoo_http_doc(None) is None
    assert f2.yahoo_http_doc(types.SimpleNamespace(by={})) == {"total": 0, "by_kind": {}}
    many = types.SimpleNamespace(by={"chart:r%02d" % i: 1 for i in range(40)})
    d = f2.yahoo_http_doc(many)
    assert d["total"] == 40 == sum(d["by_kind"].values()) and len(d["by_kind"]) <= f2.YAHOO_HTTP_MAX_KINDS
    for k in ("chart:1d", "chart:8d", "chart:max", "chart:periodo", "quoteSummary", "timeseries", "quote", "search", "otro"):
        assert f2.YAHOO_HTTP_KIND_RE.match(k) and sc._YAHOO_KIND_RE.match(k)   # productor y validador aceptan las mismas clases


# ------------------------------------------------------------------------------------------------------------ validador
def _health_with(world_out, value):
    h = jl(world_out, "health.json")
    if value is ...:
        h["run"].pop("yahoo_http", None)
    else:
        h["run"]["yahoo_http"] = value
    return h


@pytest.mark.parametrize("value,ok", [
    (..., True),                                                             # health.json anteriores (sin el campo): válidos
    ({"total": 0, "by_kind": {}}, True),
    ({"total": 5, "by_kind": {"chart:8d": 3, "quoteSummary": 2}}, True),
    ({"total": -1, "by_kind": {}}, False),                                   # negativo
    ({"total": 1.5, "by_kind": {}}, False),                                  # no entero
    ({"total": True, "by_kind": {}}, False),                                 # bool no es entero
    ({"total": 1, "by_kind": {"chart:8d": -1}}, False),
    ({"total": 1, "by_kind": {"Chart 8d": 1}}, False),                       # clase con forma no permitida
    ({"total": 1}, False),                                                   # falta by_kind
    ({"total": 1, "by_kind": {}, "extra": 1}, False),                        # lista blanca
    ([1, 2], False),
])
def test_validador_tolera_el_campo_ausente_y_valida_su_forma(world, tmp_path, value, ok):
    """NEG: quitar `yahoo_http` del HEALTH_SPEC (todo health.json nuevo falla), hacerlo obligatorio (los anteriores fallan) o aflojar sus tipos."""
    out, _ = gen(tmp_path, "a")
    bad = sc.HEALTH_SPEC(_health_with(out, value), sc.Ctx(REG, TODAY))
    assert (bad is None) == ok, bad


def test_el_validador_sin_el_campo_en_la_lista_blanca_rechazaria_lo_nuevo(world, tmp_path):
    """Control negativo del anterior: la lista blanca de `run` es estricta; con el HEALTH_SPEC sin `yahoo_http` el health.json nuevo NO pasaría."""
    out, _ = gen(tmp_path, "a")
    old_run = sc.obj({"duration_s": sc.number(0, 100000), "yahoo_calls": sc.integer(0, 10**6), "yahoo_requests": sc.integer(0, 10**6),
                      "http_requests": sc.mapping(sc._HOST_RE, sc.integer(0, 10**6), 30), "yahoo_rate_limited": sc.integer(0, 10**6),
                      "yahoo_abandoned": sc.boolean, "budget_exhausted": sc.boolean})
    h = _health_with(out, {"total": 0, "by_kind": {}})
    assert "claves no permitidas" in (old_run(h["run"], None) or "")
