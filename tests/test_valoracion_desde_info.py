"""Valoración desde `info` (FIXES_VALORACION_DESDE_INFO). Criterio del dueño: los datos de valoración se sacan de Yahoo tal como Yahoo
los sirve; no se calculan ni se derivan. Código REAL de yfinance 1.8.0 (Ticker, Quote y caché lru de verdad; solo la petición HTTP es
falsa, ver yf_tabla_fakes.py). Cada test afirma también lo que NO debe pasar."""
import re

import pytest
import yfinance as yf
from yfinance.data import YfData

import fetch_market_data as fm
import yf_tabla_fakes as F

VAL_KEYS = ("market_cap", "enterprise_value", "pe_trailing", "pe_forward", "ev_ebitda", "peg", "ps", "pb", "ev_revenue")


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fm, "_YF_429_CONSECUTIVE", 0)
    monkeypatch.setattr(fm, "_YF_429_TOTAL", 0)
    monkeypatch.setattr(fm, "_YF_ABANDONED", False)
    monkeypatch.setattr(fm, "_VAL_DIAG_DONE", False, raising=False)
    monkeypatch.setattr(fm, "_LAST_VALUATION", dict(fm._LAST_VALUATION))
    antes = yf.config.debug.hide_exceptions
    yf.config.debug.hide_exceptions = True
    yield
    YfData.cache_get.cache_clear()
    yf.config.debug.hide_exceptions = antes


def _val(p):
    return {k: p[k] for k in VAL_KEYS if k in p}


def _perfil(monkeypatch, tabla, info):
    mundo = F.instalar(monkeypatch, fm, tabla if isinstance(tabla, list) else [tabla], info)
    return fm.fetch_stock_profile("SYN"), mundo


# ============================================================ Punto 1: misma moneda -> lo que sirve info, tal cual
def test_P1_aapl_misma_moneda_publica_lo_de_info(monkeypatch):
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", F.INFO_AAPL)
    v = _val(p)
    # info, tal cual (sonda del 12-12-2026)
    assert v["pe_trailing"] == 37.71 and v["pe_forward"] == 32.03
    assert v["enterprise_value"] == 5_000_000_000_000 and v["market_cap"] == 4_920_000_000_000
    assert v["ev_ebitda"] == 29.15                       # el de info, NO el 28,70 (sintético) de la tabla
    # info no trae EV/Revenue y la tabla sí: el de la tabla tal cual
    assert v["ev_revenue"] == 13.30
    # NO: nada que info no traiga ni la tabla tenga (PEG, P/S, P/B): «—»
    for k in ("peg", "ps", "pb"):
        assert k not in v, k
    assert p["cap_currency"] == "USD"


def test_P1_banco_sin_ebitda_queda_sin_ev_ebitda(monkeypatch):
    p, _ = _perfil(monkeypatch, "banco_tabla_200", F.INFO_BANCO)
    v = _val(p)
    assert v == {"market_cap": 121_000_000_000, "pe_trailing": 9.53, "pe_forward": 8.70, "pb": 1.21, "ps": 2.05}
    # NO: ni EV/EBITDA (ni info ni la tabla lo traen), ni el P/B 1,15 de la tabla (info sí lo trae), ni un EV inventado
    assert "ev_ebitda" not in v and "enterprise_value" not in v and "ebitda" not in p


def test_P1_empresa_con_perdidas_sin_pe(monkeypatch):
    p, _ = _perfil(monkeypatch, "perdidas_tabla_200", F.INFO_PERDIDAS)
    v = _val(p)
    assert v == {"market_cap": 20_000_000_000, "enterprise_value": 22_000_000_000, "ps": 3.10, "ev_revenue": 3.40}
    # NO: ni P/E (ni de info ni de la tabla ni precio/BPA), ni forward, ni EV/EBITDA (EBITDA negativo y sin dato)
    for k in ("pe_trailing", "pe_forward", "ev_ebitda", "peg", "pb"):
        assert k not in v, k


def test_P1_ev_fuera_de_banda_no_se_publica_ni_sus_razones(monkeypatch, capsys):
    info = dict(F.INFO_AAPL, enterpriseValue=4.92e12 * 5, enterpriseToRevenue=40.0)   # EV 5x la capitalización
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    err = capsys.readouterr().err
    v = _val(p)
    assert v["pe_trailing"] == 37.71 and v["market_cap"] == 4_920_000_000_000
    # NO: ni el EV fuera de banda, ni las razones de info calculadas con él; tampoco se rellenan desde la tabla
    for k in ("enterprise_value", "ev_ebitda", "ev_revenue"):
        assert k not in v, k
    assert any("SYN" in ln and "no es creíble" in ln for ln in err.splitlines()), err


# ============================================================ Punto 1 (B): ADR (monedas distintas) -> nada de info salvo la capitalización
def test_P1B_asml_no_publica_lo_incoherente_de_info(monkeypatch, capsys):
    p, _ = _perfil(monkeypatch, "asml_tabla_200", F.INFO_ASML)
    err = capsys.readouterr().err
    v = _val(p)
    assert v == {"market_cap": 506_100_000_000, "ev_ebitda": 29.13, "ev_revenue": 12.15}
    # control negativo: ni el EV de 26,53T, ni el P/B 1127,50, ni el P/E 32,41 (= 1313,11 USD / 40,52 EUR), ni las razones de info
    assert p.get("enterprise_value") != 26_530_000_000_000 and "enterprise_value" not in p
    assert p.get("pb") != 1127.5 and p.get("pe_trailing") != 32.41 and p.get("ev_ebitda") != 1639.56 and p.get("ev_revenue") != 672.09
    assert p["cap_currency"] == "USD"
    assert any("valoración SYN: monedas distintas (cotiza en USD, reporta en EUR)" in ln for ln in err.splitlines()), err


def test_P1B_ninguna_medida_de_un_adr_sale_de_info_salvo_la_capitalizacion(monkeypatch):
    """Cada medida de info lleva un valor marcado (único, imposible en la tabla): si alguno se publica, sale de info."""
    marcado = dict(F.INFO_ASML, trailingPE=11.11, forwardPE=22.22, pegRatio=3.33, priceToSalesTrailing12Months=4.44,
                   priceToBook=5.55, enterpriseToEbitda=6.66, enterpriseToRevenue=7.77, enterpriseValue=6.0e11)  # EV en banda a propósito
    for tabla in ("asml_tabla_200", "vacio_200", "ok_200", "timeout"):
        p, _ = _perfil(monkeypatch, tabla, marcado)
        assert {11.11, 22.22, 3.33, 4.44, 5.55, 6.66, 7.77, 600_000_000_000}.isdisjoint(_val(p).values()), (tabla, _val(p))
        assert set(_val(p)) <= {"market_cap", "ev_ebitda", "ev_revenue"}, (tabla, _val(p))   # tampoco P/E ni EV de la tabla
        assert p["market_cap"] == 506_100_000_000                                          # la capitalización, la de info


def test_P1B_adr_con_tabla_sin_razones_queda_solo_con_la_capitalizacion(monkeypatch):
    p, _ = _perfil(monkeypatch, "vacio_200", F.INFO_ASML)
    assert _val(p) == {"market_cap": 506_100_000_000}


def test_P1B_adr_con_ev_de_la_tabla_absurdo_no_publica_sus_razones(monkeypatch, capsys):
    p, _ = _perfil(monkeypatch, "sin_cap_ev_absurdo_200", dict(F.INFO_ASML, marketCap=2.318e12))
    assert _val(p) == {"market_cap": 2_318_000_000_000}
    assert "EV de la tabla (54.8x la capitalización) no es creíble" in capsys.readouterr().err


def test_P1B_peniques_no_son_libras(monkeypatch):
    """«GBp» (precio en peniques) frente a «GBP» (estados en libras): unidades distintas -> se trata como monedas distintas."""
    info = dict(F.INFO_AAPL, currency="GBp", financialCurrency="GBP")
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    assert _val(p) == {"market_cap": 4_920_000_000_000, "ev_ebitda": 28.70, "ev_revenue": 13.30}


# ============================================================ Punto 2 (C): sin financialCurrency -> como misma moneda, banda activa y nota
def test_P2C_sin_financial_currency_es_misma_moneda_con_nota(monkeypatch, capsys):
    info = {k: v for k, v in F.INFO_AAPL.items() if k != "financialCurrency"}
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    err = capsys.readouterr().err
    assert _val(p) == {"market_cap": 4_920_000_000_000, "enterprise_value": 5_000_000_000_000, "pe_trailing": 37.71,
                       "pe_forward": 32.03, "ev_ebitda": 29.15, "ev_revenue": 13.30}
    assert p["_valuation_source"] == "unknown_currency"
    assert any("valoración SYN: info sin financialCurrency" in ln for ln in err.splitlines()), err


def test_P2C_sin_financial_currency_la_banda_sigue_activa(monkeypatch, capsys):
    """Un ADR al que Yahoo no le pone financialCurrency: la banda es lo que impide publicar su EV absurdo (y sus razones de info)."""
    info = {k: v for k, v in F.INFO_ASML.items() if k != "financialCurrency"}
    p, _ = _perfil(monkeypatch, "asml_tabla_200", info)
    v = _val(p)
    assert "enterprise_value" not in v and v.get("ev_ebitda") != 1639.56 and v.get("ev_revenue") != 672.09
    assert "ev_ebitda" not in v and "ev_revenue" not in v       # las de info se descartan con su EV y NO se rellenan desde la tabla
    assert v["market_cap"] == 506_100_000_000
    assert v["pe_trailing"] == 32.41 and v["pb"] == 1127.5      # supuesto C: sin financialCurrency no hay forma de saberlo (informe)
    err = capsys.readouterr().err
    assert "no es creíble" in err and "info sin financialCurrency" in err


def test_P2C_sin_currency_de_cotizacion_tambien_es_desconocida(monkeypatch):
    info = {k: v for k, v in F.INFO_AAPL.items() if k != "currency"}
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    assert p["_valuation_source"] == "unknown_currency" and p["pe_trailing"] == 37.71 and "cap_currency" not in p


def test_P2C_misma_moneda_no_lleva_nota_de_divisa(monkeypatch, capsys):
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", F.INFO_AAPL)
    assert p["_valuation_source"] == "info" and "financialCurrency" not in capsys.readouterr().err


# ============================================================ Punto 2 (D): info sin medidas -> la vía de la tabla, tal cual
@pytest.mark.parametrize("tabla", ["ok_200", "sin_cap_9_series_200", "sin_cap_ev_absurdo_200", "sin_cap_ps_pb_200", "vacio_200", "timeout"])
def test_P2D_info_solo_con_capitalizacion_sigue_la_via_de_la_tabla(monkeypatch, tabla):
    info = {"marketCap": 2.318e12, "currency": "USD", "financialCurrency": "EUR", "sector": "Technology", "beta": 1.1}
    p, _ = _perfil(monkeypatch, tabla, info)
    assert p["_valuation_source"] is None
    esperado = {"ok_200": {"market_cap": 2_010_000_000_000, "enterprise_value": 1_930_000_000_000, "pe_trailing": 33.67},
                "sin_cap_9_series_200": {"market_cap": 2_318_000_000_000, "enterprise_value": 1_930_000_000_000, "pe_trailing": 33.67},
                "sin_cap_ev_absurdo_200": {"market_cap": 2_318_000_000_000, "pe_trailing": 33.67},
                }.get(tabla, {"market_cap": 2_318_000_000_000})
    for k, val in esperado.items():
        assert p.get(k) == val, (tabla, k, p.get(k))
    if tabla in ("sin_cap_ps_pb_200", "vacio_200", "timeout"):
        assert _val(p) == {"market_cap": 2_318_000_000_000}         # NO: P/S y P/B sueltos de la tabla (como en main)


def test_P2D_info_vacio_no_hay_perfil_como_hoy(monkeypatch):
    p, mundo = _perfil(monkeypatch, "ok_200", {})
    assert p == {} and mundo.peticiones_tabla == 0                 # como siempre: sin info no se pide la tabla y se reutiliza el anterior


def test_P2D_info_que_lanza_no_hay_perfil_como_hoy(monkeypatch):
    mundo = F.instalar(monkeypatch, fm, ["ok_200"], {})

    class Roto(fm.yf.Ticker):
        @property
        def info(self):
            raise RuntimeError("info caído")
    monkeypatch.setattr(fm.yf, "Ticker", Roto)
    assert fm.fetch_stock_profile("SYN") == {} and mundo.peticiones_tabla == 0


# ============================================================ Punto 2: control negativo de «no calcular»
def test_P2_no_se_calcula_pe_de_precio_y_bpa(monkeypatch):
    # info con precio y BPA pero SIN trailingPE ni forwardPE (y la tabla tampoco los trae): P/E «—», no 338,65/8,98
    info = {k: v for k, v in F.INFO_AAPL.items() if k not in ("trailingPE", "forwardPE")}
    info["forwardEps"] = 10.57
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    assert "pe_trailing" not in p and "pe_forward" not in p
    # y cuando info sí lo trae, se publica SU número aunque no coincida con precio/BPA (precio movido después; Yahoo manda)
    info = dict(F.INFO_AAPL, currentPrice=350.00)                 # 350/8,98 = 38,98; info dice 37,71
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    assert p["pe_trailing"] == 37.71


def test_P2_no_se_calcula_ev_de_razon_por_ebitda_ni_razones_de_ev(monkeypatch):
    # info con EV/EBITDA y EBITDA pero sin enterpriseValue: EV «—», no 29,15 x EBITDA
    info = dict({k: v for k, v in F.INFO_AAPL.items() if k != "enterpriseValue"}, ebitda=171.5e9, totalRevenue=4.1e11)
    p, _ = _perfil(monkeypatch, "aapl_tabla_200", info)
    assert "enterprise_value" not in p
    # info con EV y EBITDA pero sin enterpriseToEbitda, y la tabla sin EV/EBITDA: EV/EBITDA «—», no EV/EBITDA calculado
    info = dict({k: v for k, v in F.INFO_AAPL.items() if k != "enterpriseToEbitda"}, ebitda=171.5e9)
    p, _ = _perfil(monkeypatch, "vacio_200", info)
    assert "ev_ebitda" not in p and p["enterprise_value"] == 5_000_000_000_000


def test_P2_adr_no_convierte_con_fx(monkeypatch):
    """ASML: ningún valor publicado es una conversión del de info con un tipo de cambio (ni siquiera con el FX del feed)."""
    p, _ = _perfil(monkeypatch, "asml_tabla_200", F.INFO_ASML)
    assert set(_val(p).values()) == {506_100_000_000, 29.13, 12.15}


# ============================================================ Punto 3 (E): diagnóstico (log, health, sanity_check)
def _por_simbolo(monkeypatch, plan):
    """símbolo -> (escenario de la tabla, info). El símbolo va en la URL de la tabla; info se sirve según el símbolo del Ticker."""
    mundo = F.instalar(monkeypatch, fm, ["vacio_200"], {})
    real = F.Mundo.get

    def get(yfd, url, params=None, timeout=30):
        if F.TABLA_URL in url:
            mundo.tabla, mundo.peticiones_tabla = [plan[url.rsplit("/", 1)[-1]][0]], 0
        return real(mundo, yfd, url, params, timeout)
    monkeypatch.setattr(YfData, "get", get)

    class T(fm.yf.Ticker.__mro__[1]):          # el yf.Ticker real, con info según el símbolo
        @property
        def info(self):
            return dict(plan[self.ticker][1])
    monkeypatch.setattr(fm.yf, "Ticker", T)


PLAN = {"AAPL": ("aapl_tabla_200", F.INFO_AAPL), "ASML": ("asml_tabla_200", F.INFO_ASML), "BANK": ("banco_tabla_200", F.INFO_BANCO),
        "LOSS": ("perdidas_tabla_200", F.INFO_PERDIDAS),
        "NOFC": ("aapl_tabla_200", {k: v for k, v in F.INFO_AAPL.items() if k != "financialCurrency"}),
        "ONLYCAP": ("sin_cap_9_series_200", {"marketCap": 2.318e12, "currency": "USD", "financialCurrency": "USD", "sector": "X"})}


def _correr(monkeypatch, capsys, plan=PLAN):
    _por_simbolo(monkeypatch, plan)
    stocks = fm.attach_profiles([{"symbol": s} for s in plan], {})
    cap = capsys.readouterr()
    return stocks, cap.out, cap.err


def test_P3_recuentos_y_linea_de_valoracion(monkeypatch, capsys):
    stocks, out, _ = _correr(monkeypatch, capsys)
    assert fm._LAST_VALUATION["from_info"] == 4 and fm._LAST_VALUATION["mismatch"] == 1 and fm._LAST_VALUATION["unknown_currency"] == 1
    lin = [ln for ln in out.splitlines() if ln.startswith("  valoración: ")]
    assert lin == ["  valoración: 4 de 6 perfiles frescos desde info (1 de ellos sin divisa de cotización o de reporte); 1 ADR con "
                   "monedas distintas (solo capitalización de info + EV/EBITDA y EV/Revenue de la tabla); 1 por la vía de la tabla "
                   "(info sin medidas)"], out
    # NO: ningún marcador interno publicado
    assert all(not any(k.startswith("_") for k in s) for s in stocks)


def test_P3_cobertura_separa_lo_que_trae_info_de_lo_publicado(monkeypatch, capsys):
    _, out, _ = _correr(monkeypatch, capsys)
    cov = [ln for ln in out.splitlines() if "profile coverage" in ln]
    assert len(cov) == 1, out
    c = cov[0]
    # P/E: info lo trae en AAPL, ASML, BANK, NOFC (4); se publica en AAPL, BANK, NOFC y ONLYCAP (de la tabla, vía D) (4): el ADR no
    assert "pe_trailing 4 (info 4)" in c
    # EV/Revenue: info solo en ASML (1); publicado (de la tabla) en AAPL, ASML, LOSS, NOFC y ONLYCAP (5). P/S: info 2, publicado 3.
    assert "ev_revenue 5 (info 1)" in c and "ps 3 (info 2)" in c
    # EV: info lo trae en AAPL, ASML, LOSS, NOFC (4); se publica en AAPL, LOSS, NOFC y ONLYCAP (vía de la tabla) (4)
    assert "enterprise_value 4 (info 4)" in c
    # EV/EBITDA: info en AAPL, ASML, NOFC (3); publicado AAPL, ASML (de la tabla), NOFC, ONLYCAP (tabla) (4)
    assert "ev_ebitda 4 (info 3)" in c
    assert "market_cap 6 (info 6)" in c and "pb 2 (info 2)" in c
    # lo que no es valoración, sin «(info …)»
    assert re.search(r"\bbeta 0(,|$)", c) and "beta 0 (info" not in c
    assert c.startswith("  profile coverage (of 6 stocks): ") and c.endswith("[valuation: published (info brought it, fresh profiles)]")


def test_P3_cobertura_el_hueco_de_un_adr_se_ve(monkeypatch, capsys):
    _, out, _ = _correr(monkeypatch, capsys, {k: v for k, v in PLAN.items() if k != "ONLYCAP"})
    c = [ln for ln in out.splitlines() if "profile coverage" in ln][0]
    assert "pe_trailing 3 (info 4)" in c and "pb 1 (info 2)" in c and "enterprise_value 3 (info 4)" in c   # lo del ADR no se publica


def test_P3_health_lleva_los_recuentos_y_pasa_el_esquema(monkeypatch, capsys):
    import sanity_check as sc
    stocks, _, _ = _correr(monkeypatch, capsys)
    h = fm.compute_health({"stocks": stocks})
    assert h["profiles"]["valuation_from_info"] == 4 and h["profiles"]["valuation_currency_mismatch"] == 1
    assert h["profiles"]["valuation_currency_unknown"] == 1
    assert sc._schema_problems({"health": h}) == []
    assert set(h["profiles"]) <= sc._DICT_SCHEMA["health.profiles"]


def test_P3_sin_perfiles_frescos_los_recuentos_son_cero(monkeypatch):
    monkeypatch.setattr(fm, "_LAST_VALUATION", {"table": 0, "fresh": 0, "reused": 0})       # feed/recuentos anteriores a este cambio
    h = fm.compute_health({"stocks": []})["profiles"]
    assert h["valuation_from_info"] == 0 and h["valuation_currency_mismatch"] == 0 and h["valuation_currency_unknown"] == 0


def _health(stocks=30, fresh=30, table=30, **extra):
    p = {"stocks": stocks, "with_data": fresh, "fresh": fresh, "reused": 0, "valuation_table": table, "valuation_table_nocap": 0,
         "oldest_days": 0, "older_than_7d": 0}
    p.update(extra)
    return {"health": {"profiles": p}}


@pytest.mark.parametrize("k", ["valuation_from_info", "valuation_currency_mismatch", "valuation_currency_unknown"])
@pytest.mark.parametrize("bad", [-1, 31, True, "3", 2.5, None])
def test_P3_sanity_check_rechaza_recuentos_no_validos(k, bad):
    import sanity_check as sc
    msg = sc._valuation_table_warning(_health(**{k: bad}), None)
    assert isinstance(msg, str) and k in msg and "no válido" in msg        # aviso de log: no se juzga con un recuento roto


def test_P3_sanity_check_rechaza_desde_info_mas_adr_por_encima_de_frescos():
    import sanity_check as sc
    msg = sc._valuation_table_warning(_health(valuation_from_info=25, valuation_currency_mismatch=6), None)
    assert isinstance(msg, str) and "no válido" in msg
    msg = sc._valuation_table_warning(_health(valuation_from_info=20, valuation_currency_unknown=21), None)
    assert isinstance(msg, str) and "no válido" in msg                      # los de divisa desconocida son parte de los de info


def test_P3_sanity_check_recuentos_validos_o_ausentes_no_cambian_el_veredicto():
    import sanity_check as sc
    assert sc._valuation_table_warning(_health(valuation_from_info=28, valuation_currency_mismatch=2, valuation_currency_unknown=1), None) is None
    assert sc._valuation_table_warning(_health(), None) is None             # feed anterior sin los recuentos: como antes
    low = sc._valuation_table_warning(_health(table=3, valuation_from_info=28, valuation_currency_mismatch=2), None)
    assert isinstance(low, sc.Info) and "valoración desde info en 28" in str(low) and "2 ADR" in str(low)


# ============================================================ Lo que NO cambia, también por el camino de info
@pytest.mark.parametrize("esc, peticiones", [("vacio_200", 2), ("timeout", 2), ("html_200", 2), ("429", 1),
                                             ("aapl_tabla_200", 1), ("sin_cap_ps_pb_200", 1), ("sin_nucleo_200", 1), ("ok_200", 1)])
def test_NC_reintento_de_la_tabla_solo_en_vacia_o_excepcion(monkeypatch, esc, peticiones):
    p, mundo = _perfil(monkeypatch, esc, F.INFO_AAPL)
    assert mundo.peticiones_tabla == peticiones, (esc, mundo.peticiones_tabla)
    assert p["pe_trailing"] == 37.71 and p["_valuation_source"] == "info"     # pase lo que pase con la tabla, lo de info se publica


def test_NC_tabla_vacia_y_luego_buena_rellena_huecos(monkeypatch):
    p, mundo = _perfil(monkeypatch, ["vacio_200", "aapl_tabla_200"], F.INFO_AAPL)
    assert mundo.peticiones_tabla == 2 and p["ev_revenue"] == 13.30 and p["ev_ebitda"] == 29.15


def test_NC_las_lineas_nuevas_no_imprimen_cifras_absolutas(monkeypatch, capsys):
    _, out, err = _correr(monkeypatch, capsys)
    assert any("valoración" in ln for ln in (out + err).splitlines())          # control: hay líneas que mirar
    for ln in (out + err).splitlines():
        if "valoración" in ln:
            assert not re.search(r"\d{7,}", ln.replace(",", "")), ln             # ni capitalizaciones ni EV en el log
