"""Las bolsas del Golfo negocian de domingo a jueves: la sesión del domingo se publica el mismo domingo y el viernes no cuenta como sesión."""
from datetime import datetime, timezone

import feed_v2_common as c


def _d(day, hour):
    return datetime(2026, 12, day, hour, 0, tzinfo=timezone.utc)


def test_saudi_el_domingo_cuenta_y_el_viernes_no():
    e = {"symbol": "2222.SR", "currency": "SAR"}
    assert c.last_settle(e, _d(27, 14)) == _d(27, 13)        # domingo, ya cerrado
    assert c.last_settle(e, _d(27, 12)) == _d(24, 13)        # domingo antes del cierre: jueves
    assert c.last_settle(e, _d(25, 20)) == _d(24, 13)        # viernes: sigue siendo el jueves
    assert c.last_settle(e, _d(26, 20)) == _d(24, 13)        # sábado


def test_el_resto_sigue_de_lunes_a_viernes():
    e = {"symbol": "AAPL", "currency": "USD"}
    assert c.last_settle(e, _d(27, 23)) == datetime(2026, 12, 25, 21, 30, tzinfo=timezone.utc)
    assert c.last_settle({"symbol": "EMAAR.AE", "currency": "AED"}, _d(27, 23)).weekday() == 4
