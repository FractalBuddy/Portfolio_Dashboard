"""D-01c: la tabla de valoración llega sin «Market Cap» (log del 2026-12-07: 0/30, «sin cap 30»). Código REAL de yfinance 1.7.0 (Ticker,
Quote y caché lru de verdad; solo la petición HTTP es falsa, ver yf_tabla_fakes.py). Cada test afirma también lo que NO debe pasar."""
import re

import numpy as np
import pandas as pd
import pytest
import yfinance as yf
from yfinance.data import YfData

import fetch_market_data as fm
import yf_tabla_fakes as F

# info: capitalización 2.318e12, EV 2.2e12, P/E 32.48, forward 20.31, EV/EBITDA 12.0
INFO = {"marketCap": 2318000000000, "enterpriseValue": 2200000000000, "trailingPE": 32.48, "forwardPE": 20.31,
        "enterpriseToEbitda": 12.0, "currency": "USD", "financialCurrency": "USD", "sector": "Technology", "beta": 1.24}
# REQUISITO CAMBIADO (FIXES_VALORACION_DESDE_INFO): la vía de la tabla (D-01/D-01c) solo decide cuando `info` no trae ninguna medida de
# valoración salvo la capitalización (caso D). Los tests del punto 2 que prueban ESA vía usan INFO_D (el mismo INFO sin medidas); con
# medidas en info manda info (test_valoracion_desde_info.py).
INFO_D = {k: v for k, v in INFO.items() if k not in ("enterpriseValue", "trailingPE", "forwardPE", "enterpriseToEbitda")}


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fm, "_YF_429_CONSECUTIVE", 0)
    monkeypatch.setattr(fm, "_YF_429_TOTAL", 0)
    monkeypatch.setattr(fm, "_YF_ABANDONED", False)
    monkeypatch.setattr(fm, "_VAL_DIAG_DONE", False, raising=False)
    antes = yf.config.debug.hide_exceptions
    yf.config.debug.hide_exceptions = True
    yield
    YfData.cache_get.cache_clear()
    yf.config.debug.hide_exceptions = antes


def _por_simbolo(monkeypatch, tabla):
    """Escenario distinto por símbolo (símbolo -> escenario). Devuelve el mundo (cuenta peticiones reales a la tabla)."""
    mundo = F.instalar(monkeypatch, fm, ["ok_200"], INFO)
    real = F.Mundo.get
    total = [0]

    def get(yfd, url, params=None, timeout=30):
        if F.TABLA_URL in url:
            total[0] += 1
            mundo.tabla = [tabla[url.rsplit("/", 1)[-1]]]
            mundo.peticiones_tabla = 0
        return real(mundo, yfd, url, params, timeout)
    monkeypatch.setattr(YfData, "get", get)
    return total


def _medidas(texto):
    return [ln for ln in texto.splitlines() if "medidas (1 por run" in ln]


# ============================================================ Punto 1: diagnóstico por medida (nombres y sí/no, jamás cifras)
def test_P1_presencia_por_medida_es_pura_y_solo_mira_current():
    df = pd.DataFrame({"Current": [np.nan, 1.93e12, 33.67, np.inf, None, 16.8, 11.6, 13.8, 18.2],
                       "12/5/2026": [2.0e12] * 9},
                      index=["Market Cap", "Enterprise Value", "Trailing P/E", "Forward P/E", "PEG Ratio (5yr expected)",
                             "Price/Sales", "Price/Book", "Enterprise Value/Revenue", "Enterprise Value/EBITDA"])
    con = fm._valuation_present(df)
    assert con == ("enterprise_value", "pe_trailing", "ev_ebitda", "ps", "pb", "ev_revenue")   # orden fijo de _VALUATION_LABELS
    # NO: ni la capitalización (NaN en Current aunque la columna de fecha tenga valor), ni inf, ni None
    assert "market_cap" not in con and "pe_forward" not in con and "peg" not in con
    for raro in (None, pd.DataFrame(), pd.DataFrame({"Otra": [1.0]}, index=["Market Cap"]), "x"):
        assert fm._valuation_present(raro) == ()


def test_P1_linea_de_medidas_una_vez_por_run_con_el_simbolo_del_diagnostico(monkeypatch, capsys):
    _por_simbolo(monkeypatch, {"A": "sin_cap_9_series_200", "B": "ok_200", "C": "sin_cap_ps_pb_200"})
    fm.attach_profiles([{"symbol": s} for s in "ABC"], {})
    cap = capsys.readouterr()
    m = _medidas(cap.out + cap.err)
    assert len(m) == 1, cap.err                                         # una vez por run, NO una por símbolo
    assert "(1 por run, A)" in m[0]                                     # el mismo símbolo que el diagnóstico HTTP
    diag = [ln for ln in cap.err.splitlines() if "diagnóstico, 1 por run, A" in ln]
    assert len(diag) == 1
    assert re.search(r"con valor: Enterprise Value, Trailing P/E, Forward P/E, Enterprise Value/EBITDA, PEG Ratio \(5yr expected\), "
                     r"Price/Sales, Price/Book, Enterprise Value/Revenue; sin valor: Market Cap$", m[0]), m[0]
    # NO: ninguna cifra (ni las de la tabla ni las de info)
    assert not re.search(r"\d", m[0].split("1 por run, A)")[1].replace("(5yr expected)", "")), m[0]


def test_P1_linea_de_medidas_si_la_tabla_lanza(monkeypatch, capsys):
    F.instalar(monkeypatch, fm, ["timeout"], INFO)
    fm.attach_profiles([{"symbol": "A"}], {})
    m = _medidas(capsys.readouterr().err)
    assert len(m) == 1 and "sin tabla" in m[0] and "con valor" not in m[0]


def test_P1_diagnostico_de_medidas_no_hace_peticiones(monkeypatch, capsys):
    total = _por_simbolo(monkeypatch, {"A": "ok_200", "B": "ok_200"})
    fm.attach_profiles([{"symbol": "A"}, {"symbol": "B"}], {})
    assert total[0] == 2                                                # 1 por símbolo: el diagnóstico usa el DataFrame que ya hay
    assert len(_medidas(capsys.readouterr().err)) == 1


def test_P1_resumen_de_run_por_medida(monkeypatch, capsys):
    _por_simbolo(monkeypatch, {"A": "ok_200", "B": "sin_cap_9_series_200", "C": "sin_cap_ps_pb_200", "D": "vacio_200", "E": "timeout"})
    stocks = fm.attach_profiles([{"symbol": s} for s in "ABCDE"], {})
    out = capsys.readouterr().out
    res = [ln for ln in out.splitlines() if ln.strip().startswith("tabla, medidas con valor")]
    assert res == ["  tabla, medidas con valor: Market Cap 1/5, EV 2/5, P/E 2/5, Forward P/E 2/5, EV/EBITDA 2/5, PEG 2/5, P/S 3/5, "
                   "P/B 3/5, EV/Revenue 2/5"], out
    # NO: el marcador interno no se publica
    assert all("_valuation_measures" not in s for s in stocks)


def test_P1_resumen_cuenta_solo_perfiles_frescos(monkeypatch, capsys):
    # un perfil reutilizado (Yahoo no dio perfil) no pidió la tabla: no cuenta como «con valor» aunque el anterior tuviera tabla
    prev = {"stocks": [{"symbol": "B", "market_cap": 5, "pe_trailing": 3.0, "profile_as_of": fm.datetime.now(fm.timezone.utc).strftime("%Y-%m-%d")}]}
    fm.attach_profiles([{"symbol": "A"}, {"symbol": "B"}], prev,
                       fetch=lambda s: {"market_cap": 7, "_valuation": True, "_valuation_measures": ("market_cap", "pe_trailing")} if s == "A" else {})
    out = capsys.readouterr().out
    res = [ln for ln in out.splitlines() if ln.strip().startswith("tabla, medidas con valor")]
    assert res and "Market Cap 1/2" in res[0] and "P/E 1/2" in res[0] and "EV 0/2" in res[0]


# ============================================================ Punto 2: tabla sin cap con núcleo -> cifras de la tabla + cap de info
CAP_INFO = 2318000000000


def _lineas(err, symbol="SYN"):
    return [ln for ln in err.splitlines() if ("tabla de valoración %s:" % symbol) in ln]


def _solo_info(info=INFO):
    """Lo que se publica hoy sin tabla: el perfil de info, sin marcadores (referencia de «comportamiento actual»)."""
    return fm.parse_stock_profile(dict(info))


def _publicado(p):
    return {k: v for k, v in p.items() if not k.startswith("_")}


def test_P2_parser_por_defecto_igual_que_antes_y_tolerante_a_peticion():
    df = pd.DataFrame({"Current": [np.nan, 1.93e12, 33.67, -4.0, 20000.0]},
                      index=["Market Cap", "Enterprise Value", "Trailing P/E", "Forward P/E", "Enterprise Value/EBITDA"])
    assert fm.parse_valuation_measures(df) == {}                                     # contrato de siempre: sin cap, nada
    v = fm.parse_valuation_measures(df, require_cap=False)
    assert v == {"enterprise_value": 1930000000000, "pe_trailing": 33.67}           # (c) <= 0 y >= 10000 fuera, como hoy
    assert "market_cap" not in v                                                    # NO se inventa una capitalización


def test_P2_val_usable_y_merge_por_defecto_igual_que_antes():
    info = _solo_info()
    assert not fm._val_usable({"pe_forward": 3}) and fm.merge_valuation(info, {"pe_forward": 3}) == info
    assert fm._val_usable({"pe_forward": 3}, CAP_INFO) and not fm._val_usable({"ps": 3}, CAP_INFO)
    assert not fm._val_usable({"pe_forward": 3}, 0) and not fm._val_usable({"pe_forward": 3}, None)
    m = fm.merge_valuation(info, {"enterprise_value": 1930000000000, "pe_trailing": 33.67}, cap_from_info=True)
    assert m["market_cap"] == CAP_INFO and m["enterprise_value"] == 1930000000000 and m["pe_trailing"] == 33.67
    # (a) lo que la tabla no trae NO se completa con info: ni forward P/E ni EV/EBITDA de info junto al EV de la tabla
    assert "pe_forward" not in m and "ev_ebitda" not in m


def test_P2_tabla_completa_manda_la_cap_de_la_tabla(monkeypatch, capsys):     # (d)
    mundo = F.instalar(monkeypatch, fm, ["ok_200"], INFO_D)   # vía D (ver INFO_D)
    p = fm.fetch_stock_profile("SYN")
    assert p["_valuation"] is True and p["_valuation_nocap"] is False
    assert p["market_cap"] == 2010000000000 and p["market_cap"] != CAP_INFO and p["enterprise_value"] == 1930000000000
    assert mundo.peticiones_tabla == 1
    assert not [ln for ln in _lineas(capsys.readouterr().err) if "sin cap" in ln]


@pytest.mark.parametrize("esc", ["sin_cap_9_series_200", "sin_cap_ev_pe_200"])
def test_P2_sin_cap_con_ev_y_pe_usa_la_tabla_y_la_cap_de_info(monkeypatch, capsys, esc):
    F.instalar(monkeypatch, fm, [esc], INFO_D)   # vía D (ver INFO_D)
    p = fm.fetch_stock_profile("SYN")
    err = capsys.readouterr().err
    assert p["_valuation"] is True and p["_valuation_nocap"] is True and p["_valuation_reason"] is None
    assert p["market_cap"] == CAP_INFO                                   # cap de info (la tabla no la trae)
    assert p["enterprise_value"] == 1930000000000 and p["pe_trailing"] == 33.67   # cifras de la tabla, no las de info
    assert p["enterprise_value"] != 2200000000000 and p["pe_trailing"] != 32.48
    lineas = _lineas(err)
    assert lineas == ["  ~ tabla de valoración SYN: tabla sin cap: EV/P-E de la tabla + cap de info"], err
    assert "se usan las cifras de info" not in err
    if esc == "sin_cap_ev_pe_200":
        # (a) la tabla no trae forward P/E ni EV/EBITDA: NO se publica el de info (ni un EV/EBITDA calculado mezclando fuentes)
        for k in ("pe_forward", "ev_ebitda", "peg", "ps", "pb", "ev_revenue"):
            assert k not in p, k
    else:
        assert p["ev_ebitda"] == 18.19 and p["pe_forward"] == 21.41 and p["ps"] == 16.81


def test_P2_sin_cap_con_solo_ps_y_pb_no_es_nucleo_sigue_siendo_info(monkeypatch, capsys):   # (e)
    F.instalar(monkeypatch, fm, ["sin_cap_ps_pb_200"], INFO_D)   # vía D (ver INFO_D)
    p = fm.fetch_stock_profile("SYN")
    err = capsys.readouterr().err
    assert p["_valuation"] is False and p["_valuation_nocap"] is False and p["_valuation_reason"] == "sin Market Cap"
    assert _publicado(p) == _solo_info(INFO_D)                                 # exactamente lo de hoy (info)
    assert "ps" not in p and "pb" not in p                               # NO: P/S y P/B sueltos de la tabla
    assert "tabla sin cap" not in err and "se usan las cifras de info" in err


def test_P2_sin_cap_con_ev_absurdo_descarta_el_ev_y_conserva_el_pe(monkeypatch, capsys):   # (b)
    F.instalar(monkeypatch, fm, ["sin_cap_ev_absurdo_200"], INFO_D)   # vía D (ver INFO_D)
    p = fm.fetch_stock_profile("SYN")
    err = capsys.readouterr().err
    assert p["_valuation"] is True and p["_valuation_nocap"] is True
    assert p["pe_trailing"] == 33.67 and p["market_cap"] == CAP_INFO
    # NO: ni el EV absurdo, ni los ratios de la tabla calculados con él, ni el EV / EV/EBITDA de info
    for k in ("enterprise_value", "ev_ebitda", "ev_revenue"):
        assert k not in p, k
    assert any("EV de la tabla (54.8x la capitalización de info) no es creíble" in ln for ln in err.splitlines()), err
    assert not re.search(r"\d{9,}", err.replace(",", ""))               # la línea no imprime cifras absolutas


def test_P2_sin_cap_fuera_de_rango_se_descartan_como_hoy(monkeypatch):   # (c)
    F.instalar(monkeypatch, fm, ["sin_cap_fuera_rango_200"], INFO_D)   # vía D (ver INFO_D)
    p = fm.fetch_stock_profile("SYN")
    assert p["_valuation"] is True and p["_valuation_nocap"] is True
    assert p["enterprise_value"] == 1930000000000 and p["peg"] == 0.86
    for k in ("pe_trailing", "pe_forward", "ev_ebitda"):                 # ni el de la tabla (fuera de rango) ni el de info
        assert k not in p, k


def test_P2_sin_cap_y_sin_cap_en_info_sigue_siendo_info(monkeypatch):
    # REQUISITO CAMBIADO (FIXES_VALORACION_DESDE_INFO). Antes: `_publicado(p) == parse_stock_profile(info)`. Ahora (A): lo que trae info,
    # tal cual (P/E 32,48, forward 20,31, EV/EBITDA 12,0); lo que info no trae y la tabla sí, de la tabla (PEG, P/S, P/B, EV/Revenue);
    # el EV de info sin capitalización no se publica (como siempre). Sigue sin inventarse una capitalización.
    info = {k: v for k, v in INFO.items() if k != "marketCap"}
    F.instalar(monkeypatch, fm, ["sin_cap_9_series_200"], info)
    p = fm.fetch_stock_profile("SYN")
    assert p["_valuation"] is False and p["_valuation_nocap"] is False and p["_valuation_reason"] == "sin Market Cap"
    assert p["pe_trailing"] == 32.48 and p["pe_forward"] == 20.31 and p["ev_ebitda"] == 12.0
    assert p["peg"] == 0.86 and p["ps"] == 16.81 and p["pb"] == 11.6 and p["ev_revenue"] == 13.8
    assert "market_cap" not in p and "enterprise_value" not in p and "cap_currency" not in p
    # vía D (info sin medidas ni capitalización): la tabla sin cap no vale y se publica info tal cual, como antes
    info_d = {k: v for k, v in INFO_D.items() if k != "marketCap"}
    F.instalar(monkeypatch, fm, ["sin_cap_9_series_200"], info_d)
    p = fm.fetch_stock_profile("SYN")
    assert p["_valuation"] is False and _publicado(p) == fm.parse_stock_profile(info_d)
    assert not any(k in p for k in ("market_cap", "enterprise_value", "pe_trailing", "ev_ebitda", "ps"))


@pytest.mark.parametrize("esc", ["vacio_200", "timeout", "html_200"])
def test_P2_tabla_vacia_o_excepcion_es_el_comportamiento_de_hoy(monkeypatch, esc):   # (e)
    F.instalar(monkeypatch, fm, [esc], INFO)
    p = fm.fetch_stock_profile("SYN")
    assert p["_valuation"] is False and p["_valuation_nocap"] is False
    assert _publicado(p) == _solo_info()


def test_P2_recuentos_y_resumen_con_tabla_sin_cap(monkeypatch, capsys):
    _por_simbolo(monkeypatch, {"A": "ok_200", "B": "sin_cap_9_series_200", "C": "sin_cap_ev_pe_200", "D": "sin_cap_ps_pb_200",
                               "E": "vacio_200"})
    monkeypatch.setattr(fm, "_LAST_VALUATION", dict(fm._LAST_VALUATION))
    stocks = fm.attach_profiles([{"symbol": s} for s in "ABCDE"], {})
    out = capsys.readouterr().out
    # REQUISITO CAMBIADO (FIXES_VALORACION_DESDE_INFO): + de dónde sale la valoración (INFO trae medidas: los 5 desde info, misma moneda)
    assert fm._LAST_VALUATION == {"table": 3, "table_nocap": 2, "fresh": 5, "reused": 0, "from_info": 5, "mismatch": 0, "unknown_currency": 0}
    res = [ln for ln in out.splitlines() if re.search(r"^\s*tabla: \d+/\d+", ln)]
    # REQUISITO CAMBIADO (FIXES_VALORACION_DESDE_INFO): antes «…: EV/P-E de la tabla + cap de info», que con info con medidas ya no es
    # verdad (la tabla solo rellena huecos); el recuento es el mismo y qué se publica lo dice la línea «valoración».
    assert res == ["  tabla: 3/5 (vacías 1, sin cap 1, sin núcleo 0, excepciones 0); 2 de ellas sin cap en la tabla "
                   "(qué se publica: línea «valoración»)"], out
    assert not any("EV/P-E de la tabla + cap de info" in ln for ln in res)          # NO: el texto que ya no es verdad
    assert all(not any(k.startswith("_valuation") for k in s) for s in stocks)      # NO se publican los marcadores
    h = fm.compute_health({"stocks": stocks})["profiles"]
    assert h["valuation_table"] == 3 and h["valuation_table_nocap"] == 2


def test_P2_resumen_sin_tablas_sin_cap_no_cambia_la_linea(monkeypatch, capsys):
    _por_simbolo(monkeypatch, {"A": "ok_200", "B": "vacio_200"})
    fm.attach_profiles([{"symbol": s} for s in "AB"], {})
    res = [ln for ln in capsys.readouterr().out.splitlines() if re.search(r"^\s*tabla: \d+/\d+", ln)]
    assert res == ["  tabla: 1/2 (vacías 1, sin cap 0, sin núcleo 0, excepciones 0)"]   # idéntica a la de main


def test_P2_health_con_nocap_pasa_el_esquema_del_sanity_check(monkeypatch):
    import sanity_check as sc
    monkeypatch.setattr(fm, "_LAST_VALUATION", {"table": 30, "table_nocap": 30, "fresh": 30, "reused": 0})
    h = fm.compute_health({"stocks": [{"symbol": "S%d" % i, "market_cap": 1} for i in range(30)]})
    assert sc._schema_problems({"health": h}) == []
    assert set(h["profiles"]) <= sc._DICT_SCHEMA["health.profiles"]


# ============================================================ Punto 3: el 2.º intento solo cuando puede servir
@pytest.mark.parametrize("esc, peticiones, motivo", [
    ("vacio_200", 2, "vacía / vacía"),                                   # respuesta vacía: sí se reintenta
    ("crumb_401_json", 2, "vacía / vacía"),
    ("timeout", 2, "excepción:TimeoutError / excepción:TimeoutError"),   # red/excepción: sí
    ("html_200", 2, "excepción:JSONDecodeError / excepción:JSONDecodeError"),
    ("429", 1, "excepción:YFRateLimitError:"),                           # 429: nunca (ya era así)
    ("sin_cap_ps_pb_200", 1, "sin Market Cap:"),                         # respuesta válida sin cap: NO
    ("sin_nucleo_200", 1, "sin medida núcleo:"),                         # respuesta válida sin núcleo: NO
])
def test_P3_reintento_solo_si_excepcion_o_vacia(monkeypatch, capsys, esc, peticiones, motivo):
    mundo = F.instalar(monkeypatch, fm, [esc], INFO)
    p = fm.fetch_stock_profile("SYN")
    lineas = _lineas(capsys.readouterr().err)
    assert mundo.peticiones_tabla == peticiones, (esc, mundo.peticiones_tabla)
    assert p["_valuation"] is False and len(lineas) == 1 and motivo in lineas[0], lineas


def test_P3_sin_cap_valida_pero_info_sin_cap_no_reintenta(monkeypatch):
    info = {k: v for k, v in INFO.items() if k != "marketCap"}
    mundo = F.instalar(monkeypatch, fm, ["sin_cap_9_series_200", "ok_200"], info)
    p = fm.fetch_stock_profile("SYN")
    assert mundo.peticiones_tabla == 1 and p["_valuation"] is False      # NO pide otra vez aunque la 2.ª fuese buena


def test_P3_vacia_y_luego_buena_se_sigue_recuperando(monkeypatch):
    mundo = F.instalar(monkeypatch, fm, ["vacio_200", "sin_cap_9_series_200"], INFO)
    p = fm.fetch_stock_profile("SYN")
    assert mundo.peticiones_tabla == 2 and p["_valuation"] is True and p["_valuation_nocap"] is True


def test_P3_30_acciones_sin_cap_ni_nucleo_son_30_peticiones_no_60(monkeypatch):
    mundo = F.instalar(monkeypatch, fm, ["sin_cap_ps_pb_200"], INFO)
    fm.attach_profiles([{"symbol": "S%02d" % i} for i in range(30)], {})
    assert mundo.peticiones_tabla == 30
