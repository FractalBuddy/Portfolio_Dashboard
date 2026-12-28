"""Solo sesiones cerradas para los símbolos que no son `hot`: una foto a media sesión no puede quedar publicada como cierre."""
import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import feed_v2 as fv  # noqa: E402
import feed_v2_common as c  # noqa: E402


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)


def mk(sym, currency="USD", tier="warm"):
    return {"symbol": sym, "currency": currency, "tier": tier}


@pytest.mark.parametrize("sym,currency,expected", [
    ("AAPL", "USD", (21, 30)), ("^BVSP", "BRL", (21, 30)), ("SAP.DE", "EUR", (17, 0)), ("EQQQ.L", "GBp", (17, 0)), ("^GDAXI", "EUR", (17, 0)),
    ("9984.T", "JPY", (7, 0)), ("^N225", "JPY", (7, 0)), ("9988.HK", "HKD", (9, 0)), ("RELIANCE.NS", "INR", (10, 30)),
    ("USDJPY=X", "JPY", (22, 0)), ("D05.SI", "SGD", (9, 30)), ("ASELS.IS", "TRY", (15, 45)), ("EMAAR.AE", "AED", (11, 30)), ("CL=F", "USD", (22, 0)),
])
def test_hora_de_cierre(sym, currency, expected):
    assert c.settle_time(mk(sym, currency)) == expected


@pytest.mark.parametrize("now,expected", [
    ("2026-03-04 15:00", "2026-03-03"),      # miércoles a media sesión: el último cierre es el del martes
    ("2026-03-04 21:30", "2026-03-04"),
    ("2026-03-07 12:00", "2026-03-06"),      # sábado
    ("2026-03-09 09:00", "2026-03-06"),      # lunes antes de abrir
])
def test_ultimo_cierre(now, expected):
    assert c.last_settle(mk("AAPL"), at(now)).date().isoformat() == expected


def test_la_barra_en_curso_no_se_publica():
    bars = [{"d": "2026-03-02"}, {"d": "2026-03-03"}, {"d": "2026-03-04"}]
    assert [b["d"] for b in fv.closed_bars(mk("AAPL"), bars, at("2026-03-04 15:00"))] == ["2026-03-02", "2026-03-03"]
    assert fv.closed_bars(mk("AAPL"), bars, at("2026-03-04 22:00")) == bars
