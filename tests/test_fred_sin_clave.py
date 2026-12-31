"""Si el secreto FRED_API_KEY desaparece, los tipos y el IPC se quedan vacíos: el dueño tiene que enterarse (sin bloquear la publicación)."""
import datetime as dt

import sanity_check as v1
import sanity_check_v2 as v2
from test_workflows import load

META = {"source": "x", "series": "x", "last_date": None, "stale": False}


def alerts(doc, expect):
    ctx = v2.Ctx([], dt.date(2026, 12, 31), False, None)
    v2._macro_alerts(doc, ctx, expect_fred=expect)
    return [w for w in ctx.warnings if isinstance(w, v2.Alert)], ctx.errors


def test_v2_avisa_sin_tipos_ni_ipc():
    got, errors = alerts({"rates": [], "cpi": [], "cpi_meta": META}, True)
    assert len(got) == 1 and "FRED_API_KEY" in got[0] and not errors


def test_v2_no_avisa_con_datos_ni_si_no_se_espera_fred():
    full = {"rates": [{"series": "DGS10"}], "cpi": [{"date": "2026-11-01", "value": 1}], "cpi_meta": META}
    assert alerts(full, True) == ([], []) and alerts({"rates": [], "cpi": []}, False) == ([], [])


def test_v1_avisa_sin_tipos_y_no_bloquea():
    errors, warnings = v1.check({}, {}, data_bytes=10, expect_fred=True)
    assert any(isinstance(w, v1.Alert) and "FRED_API_KEY" in w for w in warnings)
    assert not any("FRED_API_KEY" in e for e in errors)


def test_los_dos_workflows_esperan_fred():
    for name in ("publish-feed-v2.yml", "update-data.yml"):
        steps = [s for j in load(name)["jobs"].values() for s in j.get("steps", [])]
        step = next(s for s in steps if str(s.get("name", "")).startswith("Sanity-check feed"))
        assert step["env"]["EXPECT_FRED"] == "true"
