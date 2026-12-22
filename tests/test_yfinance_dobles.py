"""Los dobles de los tests siguen teniendo la forma del yfinance INSTALADO: si una versión nueva cambia una firma o una pieza interna que usan el código o los
dobles, falla aquí con un nombre claro y no como un dato raro en otro test. Sin red."""
import inspect

import pytest
import yfinance as yf
from yfinance.data import YfData
from yfinance.scrapers import quote as yq

import fetch_market_data as fm
import yf_http_fakes as H
import yf_tabla_fakes as T


@pytest.mark.parametrize("name", ["get", "post"])
def test_el_doble_http_admite_los_mismos_parametros_que_el_real(monkeypatch, name):
    real = list(inspect.signature(getattr(YfData, name)).parameters)
    monkeypatch.setattr(YfData, "get", YfData.get)                               # monkeypatch restaura lo que install() sustituye
    monkeypatch.setattr(YfData, "post", YfData.post)
    H.install()
    assert list(inspect.signature(getattr(YfData, name)).parameters) == real


def test_el_doble_de_la_tabla_admite_los_mismos_parametros_que_el_real(monkeypatch):
    real = list(inspect.signature(YfData.get).parameters)
    T.instalar(monkeypatch, fm, ["ok_200"], {})
    assert list(inspect.signature(YfData.get).parameters) == real


def test_el_contador_http_encuentra_params_en_su_sitio():
    """fm.YahooHttpCount busca `params` por posición tras `url`: get(url, params, ...) y post(url, body, params, ...)."""
    assert list(inspect.signature(YfData.get).parameters)[:3] == ["self", "url", "params"]
    assert list(inspect.signature(YfData.post).parameters)[:4] == ["self", "url", "body", "params"]


def test_las_filas_de_la_tabla_que_lee_el_parser_son_las_de_yfinance():
    labels = set(yq._VALUATION_MEASURE_LABELS.values())
    assert {label for _k, label in fm._VALUATION_LABELS} <= labels
    assert set(T._SERIES_OK) == set(yq._VALUATION_MEASURE_LABELS)
    assert hasattr(yf.config.debug, "hide_exceptions") and hasattr(YfData.cache_get, "cache_info")
