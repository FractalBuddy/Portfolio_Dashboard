"""Hotfix «Publish feed v2» del 19-12-2026: `s/BRK-B/p.json: profile: pb: debe ser > 0`.
Causa: parse_info_valuation / parse_stock_profile (v1) filtran 0 < v < 10000 y DESPUÉS redondean a 2 decimales: un `priceToBook` de 0,004 llega como 0.0
y PROFILE_SPEC lo rechaza (positive=True). Arreglo en profile_v2.build_doc: cada campo que PROFILE_SPEC rechazaría se descarta (se reutilizan las reglas
del validador, sin rangos duplicados). Dato incoherente -> el campo no aparece (nunca se corrige ni se rellena); bloque vacío -> no se publica."""
from datetime import date

import pytest

import feed_v2 as f2
import fetch_market_data as fm
import profile_v2 as pf
import sanity_check_v2 as sc
from test_impl2_profiles import INFO
from v2_world import NOW, REG, gen, install_world, jl

TODAY = NOW.date()
RATIOS = ("pe_trailing", "pe_forward", "ev_ebitda", "peg", "ps", "pb", "ev_revenue")
INFO_KEY = {"pe_trailing": "trailingPE", "pe_forward": "forwardPE", "ev_ebitda": "enterpriseToEbitda", "peg": "pegRatio",
            "ps": "priceToSalesTrailing12Months", "pb": "priceToBook", "ev_revenue": "enterpriseToRevenue", "dividend_5y_avg": "fiveYearAvgDividendYield"}
BASE = {"quoteType": "EQUITY", "currency": "USD", "financialCurrency": "USD", "currentPrice": 100.0, "marketCap": 1e10, "sector": "Financial"}


@pytest.fixture()
def world(monkeypatch):
    w = install_world(monkeypatch)
    w.infos = {"AAPL": dict(INFO)}
    return w


def v1_prof(info):
    """Lo que publica fm.fetch_stock_profile con info: parse_stock_profile + parse_info_valuation (v1, sin tocar)."""
    return dict(fm.parse_stock_profile(info), **fm.parse_info_valuation(info), _valuation=False, _valuation_source="info")


def errs(doc):
    x = sc.Ctx(REG, TODAY)
    sc.check_profile_doc(doc, "AAPL", "s/AAPL/p.json", x)
    return x.errors


def no_filter(monkeypatch):
    monkeypatch.setattr(pf, "drop_invalid_fields", lambda doc, today: doc)


# ------------------------------------------------------------------------------------------------ 1. reproducción
@pytest.mark.parametrize("field", sorted(INFO_KEY))
def test_reproduccion_valor_pequeno_llega_como_0_0_desde_v1_y_el_validador_lo_rechaza(field, monkeypatch):
    info = dict(BASE, **{INFO_KEY[field]: 0.004})
    prof = v1_prof(info)
    assert prof[field] == 0.0                                                # CAUSA: 0 < 0.004 pasa el filtro de v1 y round(.., 2) lo deja en 0.0
    no_filter(monkeypatch)                                                   # sin el arreglo, el generador publica 0.0...
    doc = pf.build_doc("AAPL", prof, info, TODAY, "USD")
    assert doc["profile"][field] == 0.0
    assert any("%s: debe ser > 0" % field in e for e in errs(doc))           # ...y el validador corta la publicación («profile: pb: debe ser > 0»)


@pytest.mark.parametrize("field", sorted(INFO_KEY))
def test_arreglo_el_campo_invalido_no_aparece_y_el_documento_valida(field):
    info = dict(BASE, **{INFO_KEY[field]: 0.004})
    doc = pf.build_doc("AAPL", v1_prof(info), info, TODAY, "USD")
    assert field not in doc.get("profile", {})
    assert doc["profile"]["sector"] == "Financial" and doc["valuation"]["market_cap"] == 10**10      # lo demás, intacto
    assert errs(doc) == []


# ------------------------------------------------------------------------------------------------ 2/3. 0.0, negativos y no finitos
BAD = [0.0, -0.0, -1.5, float("nan"), float("inf"), float("-inf")]


@pytest.mark.parametrize("field", RATIOS + ("dividend_5y_avg",))
@pytest.mark.parametrize("bad", BAD, ids=repr)
def test_cada_razon_invalida_se_descarta_y_el_valido_de_al_lado_se_conserva(field, bad, monkeypatch):
    good = "pe_forward" if field != "pe_forward" else "ps"
    prof = {"sector": "Financial", good: 12.34, field: bad, "market_cap": 10**10}
    doc = pf.build_doc("AAPL", dict(prof, _valuation=False, _valuation_source="info"), dict(BASE), TODAY, "USD")
    assert field not in doc["profile"] and doc["profile"][good] == 12.34 and doc["profile"]["sector"] == "Financial"
    assert errs(doc) == []
    no_filter(monkeypatch)                                                   # control negativo: sin el filtro, el validador rechaza
    doc = pf.build_doc("AAPL", dict(prof, _valuation=False, _valuation_source="info"), dict(BASE), TODAY, "USD")
    assert errs(doc) != []


@pytest.mark.parametrize("bad", [0, -1, True, "12", None, 1e9, float("nan")], ids=repr)
def test_tipo_o_rango_en_otros_bloques_tambien(bad):
    prof = {"sector": "Financial", "market_cap": 10**10, "employees": bad, "analyst_count": bad, "beta": bad, "recommendation_mean": bad,
            "total_cash": bad, "total_debt": bad, "ebitda": bad, "free_cashflow": bad, "pe_trailing": 15.0}
    doc = pf.build_doc("AAPL", dict(prof, _valuation=False, _valuation_source="info"), dict(BASE), TODAY, "USD")
    assert errs(doc) == []
    assert doc["profile"]["pe_trailing"] == 15.0 and doc["profile"]["sector"] == "Financial"
    for k in ("employees", "analyst_count"):
        assert k not in doc["profile"] or (type(doc["profile"][k]) is int and doc["profile"][k] == bad)    # 0/1e9/True/... nunca pasan: solo un entero válido
    assert "total_cash" not in doc.get("financials", {}) or doc["financials"]["total_cash"] == bad


def test_bloque_que_se_queda_vacio_no_se_publica_y_sin_nada_publicable_devuelve_none():
    prof = {"pb": 0.0, "peg": float("nan")}
    doc = pf.build_doc("AAPL", dict(prof, _valuation=False, _valuation_source="info"), {"quoteType": "EQUITY"}, TODAY, "USD")
    assert doc is None                                                       # una acción sin nada publicable no se escribe (se conserva lo anterior)
    doc = pf.build_doc("AAPL", dict(prof, _valuation=False, _valuation_source="info"), dict(BASE, heldPercentInstitutions=0.5), TODAY, "USD")
    assert "profile" not in doc and doc["stats"] == {"heldPercentInstitutions": 0.5} and errs(doc) == []


def test_capitalizacion_invalida_se_lleva_el_ev_del_mismo_bloque_pero_no_los_demas_bloques():
    prof = {"market_cap": 0, "enterprise_value": 5 * 10**9, "sector": "Financial", "ebitda": 10**9}
    doc = pf.build_doc("AAPL", dict(prof, _valuation=False, _valuation_source="info"), dict(BASE), TODAY, "USD")
    assert "valuation" not in doc and doc["profile"] == {"sector": "Financial"} and doc["financials"]["ebitda"] == 10**9
    assert errs(doc) == []


def test_nunca_se_corrige_ni_se_redondea_hacia_arriba():
    info = dict(BASE, priceToBook=0.004, trailingPE=0.0049, fiveYearAvgDividendYield=0.004)
    doc = pf.build_doc("AAPL", v1_prof(info), info, TODAY, "USD")
    assert not {"pb", "pe_trailing", "dividend_5y_avg"} & set(doc["profile"])
    assert 0.01 not in doc["profile"].values()                               # nada de «redondear al mínimo» ni de rellenar con 0.01


def test_un_valor_valido_pequeno_pero_no_nulo_se_conserva():
    info = dict(BASE, priceToBook=0.01, trailingPE=0.004)
    doc = pf.build_doc("AAPL", v1_prof(info), info, TODAY, "USD")
    assert doc["profile"]["pb"] == 0.01 and "pe_trailing" not in doc["profile"]


def test_el_filtro_usa_las_reglas_del_validador_si_cambian_el_generador_las_sigue(monkeypatch):
    """Sin rangos duplicados: si el validador endurece un campo, el generador lo descarta sin tocar profile_v2."""
    strict = sc.obj({"schema": sc.SCHEMA_V, "s": sc.symbol, "as_of": sc.day(), "quote_type": sc.text(20), "source": sc.enum("info", "table"),
                     "profile": sc.obj({"beta": sc.number(0, 1), "sector": sc.text(80)}, required=set())}, required={"schema", "s", "as_of"})
    monkeypatch.setattr(sc, "PROFILE_SPEC", strict)
    doc = {"schema": 2, "s": "AAPL", "as_of": "2026-10-26", "source": "info", "profile": {"beta": 1.5, "sector": "x"}}
    assert pf.drop_invalid_fields(doc, TODAY) == {"schema": 2, "s": "AAPL", "as_of": "2026-10-26", "source": "info", "profile": {"sector": "x"}}


def test_la_cabecera_invalida_no_se_toca():
    doc = {"schema": 2, "s": "AAPL", "as_of": "no-fecha", "source": "info", "profile": {"pb": 0.0}}
    out = pf.drop_invalid_fields(doc, TODAY)
    assert out["as_of"] == "no-fecha"                                        # no es un campo de bloque: el validador seguirá parando


# ------------------------------------------------------------------------------------------------ punta a punta
def _stock_profile_con_valoracion(w):
    def f(sym):
        w.profile_calls.append(sym)
        return v1_prof(w.infos[sym])
    return f


def test_punta_a_punta_p_json_con_valor_invalido_pasa_el_validador_completo(world, tmp_path, monkeypatch):
    world.infos["AAPL"] = dict(INFO, priceToBook=0.004, priceToSalesTrailing12Months=0.003, pegRatio=0.0, fiveYearAvgDividendYield=0.002)
    monkeypatch.setattr(fm, "fetch_stock_profile", _stock_profile_con_valoracion(world))
    a, _ = gen(tmp_path, "ok")
    doc = jl(a, "s/AAPL/p.json")
    assert not {"pb", "ps", "peg", "dividend_5y_avg"} & set(doc["profile"]) and doc["profile"]["pe_trailing"] == 30.5
    e, _w = sc.check_site(str(a / "v2"), REG, None, today=date(2026, 10, 27))
    assert e == []


def test_punta_a_punta_control_negativo_sin_el_filtro_el_validador_corta(world, tmp_path, monkeypatch):
    world.infos["AAPL"] = dict(INFO, priceToBook=0.004)
    monkeypatch.setattr(fm, "fetch_stock_profile", _stock_profile_con_valoracion(world))
    no_filter(monkeypatch)
    # REQUISITO CAMBIADO (AT-04): sin el filtro, el generador ahora aparta el p.json y el resto se publica (test_aislar_simbolo_invalido_AT04.py). Aquí se
    # apaga también ese aislamiento para seguir comprobando que el validador, por sí solo, corta la publicación.
    monkeypatch.setattr(f2.Run, "isolate_files", lambda self, kinds: None)
    a, _ = gen(tmp_path, "ko")
    e, _w = sc.check_site(str(a / "v2"), REG, None, today=date(2026, 10, 27))
    assert any("profile: pb: debe ser > 0" in x for x in e)                 # el mismo mensaje del run real del 19-12-2026


# ------------------------------------------------------------------------------------------------ barrido: mismo patrón
@pytest.mark.parametrize("key,val", [("fiftyTwoWeekHigh", 1e15), ("fiftyTwoWeekHigh", 1e9), ("fiftyTwoWeekLow", 1e-9)])
def test_52_semanas_fuera_del_rango_del_validador_se_van_las_dos_no_una_suelta(key, val, monkeypatch):
    """El generador solo contrasta con el precio; PROFILE_SPEC acota a 1e7. Quitar solo una dejaría un máximo sin mínimo (el validador exige la pareja)."""
    info = dict(INFO, **{key: val})
    prof = dict(fm.parse_stock_profile(info), _valuation=False, _valuation_source="info")
    doc = pf.build_doc("AAPL", prof, info, TODAY, "USD")
    assert "fiftyTwoWeekHigh" not in doc["price"] and "fiftyTwoWeekLow" not in doc["price"] and doc["price"]["targetHighPrice"] == 300.0
    assert errs(doc) == []
    monkeypatch.setattr(pf, "_drop_orphan_52w", lambda d: None)             # control negativo: sin la pareja, el validador corta
    doc = pf.build_doc("AAPL", prof, info, TODAY, "USD")
    assert any("52 semanas" in e for e in errs(doc))


def test_quote_type_con_salto_de_linea_no_se_publica():
    info = dict(INFO, quoteType="EQUITY\n")
    assert pf.quote_type(info) is None                                       # `$` + match lo dejaba pasar y el validador lo rechaza (control)
    doc = pf.build_doc("AAPL", dict(fm.parse_stock_profile(info), _valuation=False, _valuation_source="info"), info, TODAY, "USD")
    assert "quote_type" not in doc and errs(doc) == []


@pytest.mark.parametrize("field", ["sector", "industry"])
@pytest.mark.parametrize("val", ["A<b>", "x\x00y", "a" * 81])
def test_textos_con_marcado_o_demasiado_largos_se_descartan(field, val):
    info = dict(INFO, **{field: val})
    doc = pf.build_doc("AAPL", dict(fm.parse_stock_profile(info), _valuation=False, _valuation_source="info"), info, TODAY, "USD")
    assert field not in doc["profile"] and doc["profile"]["beta"] == 1.2 and errs(doc) == []
