"""Un split o contrasplit de UN símbolo bloqueaba la publicación de todo el feed hasta lanzar a mano con allow_regression. Ahora, de extremo a extremo
(generador + validador, v1 y v2): split confirmado y coherente -> se publica solo; salto sin explicación o serie a medias -> se retiene SOLO ese símbolo;
muchos a la vez -> se bloquea todo. Yahoo es un doble: «Stock Splits» sigue la convención de yfinance (4.0 = 4:1, 0.1 = 1:10; 0 el resto de días)."""
import json
import os
import shutil
from datetime import date, datetime, timedelta, timezone

import pytest

import feed_v2 as f2
import feed_v2_common as c
import fetch_market_data as fm
import sanity_check as sc1
import sanity_check_v2 as sc
import v2_world
from v2_world import END, NOW, REG, exists, gen, install_world, jl, sha

LATER = NOW + timedelta(days=1)
D = END + timedelta(days=3)                          # lunes: primer día con el split, primera barra nueva del segundo run
OLD_YEAR, YEAR = "s/AAPL/d/2025.json", "s/AAPL/d/2026.json"


def split(world, sym, ratio, day=D, adjusted=True, announced=True, partial=0, late=1.0):
    """Desde ahora Yahoo sirve `sym` tras un split. Antes la serie valía `ratio` veces más. `adjusted`: el pasado ya viene dividido; `partial`: salvo las
    últimas `partial` barras; `late`: factor de las barras desde `day` (sin ajustar todavía)."""
    world.scale[sym] = 1.0

    def mutate(df):
        days = [x.date() for x in df.index]
        cols = ["Open", "High", "Low", "Close"]
        before = [i for i, x in enumerate(days) if x < day]
        raw = before if not adjusted else before[len(before) - partial:] if partial else []
        k = [ratio if i in set(raw) else late if days[i] >= day else 1.0 for i in range(len(days))]
        df[cols] = df[cols].mul(k, axis=0)
        df["Dividends"] = 0.0
        df["Stock Splits"] = [ratio if announced and x == day else 0.0 for x in days]
        return df
    world.mutate[sym] = mutate


# ================================================================================================================= v2
@pytest.fixture()
def world(monkeypatch):
    return install_world(monkeypatch)


def published(world, tmp_path, **scales):
    """Sitio publicado antes del split, con cada símbolo en su escala antigua."""
    world.scale.update(scales)
    out, _ = gen(tmp_path, "prev")
    assert check(out) == []
    world.end = D
    return out


def check(out, prev=None, now=LATER, **kw):
    return sc.check_site(str(out / "v2"), REG, str(prev / "v2") if prev else None, today=now.date(), **kw)[0]


def alerts(out, prev, now=LATER):
    return [w for w in sc.check_site(str(out / "v2"), REG, str(prev / "v2"), today=now.date())[1] if isinstance(w, sc.Alert)]


def validate_subset(prev, tmp_path):
    """Lo que baja el job publish del sitio anterior (site_download --mode validate): sin los años anteriores a los dos últimos."""
    dst = tmp_path / "subset"
    shutil.copytree(prev, dst)
    for root, _d, names in os.walk(dst / "v2" / "s"):
        for n in names:
            if os.path.basename(root) == "d" and int(n[:4]) < LATER.year - 1:
                os.remove(os.path.join(root, n))
    return dst


def assert_held(out, prev, sym="AAPL"):
    old, new = jl(prev, "s/%s/latest.json" % sym), jl(out, "s/%s/latest.json" % sym)
    assert new == dict(old, stale=True, stale_since=old.get("stale_since") or old["as_of"])
    for y in (2025, 2026):
        assert sha(out, "s/%s/d/%d.json" % (sym, y)) == sha(prev, "s/%s/d/%d.json" % (sym, y))
    h = jl(out, "health.json")
    assert sym in h["problems"]["held"] and sym not in h["problems"]["failed"]
    assert h["symbols"][sym]["fail_streak"] == 0 and h["symbols"][sym]["status"] == "active"
    assert jl(out, "s/GC=F/latest.json")["as_of"] == D.isoformat()                      # el resto sí se publica


@pytest.mark.parametrize("ratio", [4.0, 2.0, 1.5, 1.25, 0.1, 0.01, 20.0])
def test_v2_split_confirmado_se_publica_solo_con_la_serie_ajustada(world, tmp_path, ratio):
    prev = published(world, tmp_path, AAPL=ratio)
    split(world, "AAPL", ratio)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert check(out, prev) == [] and check(out, validate_subset(prev, tmp_path)) == []
    a, b = jl(prev, OLD_YEAR), jl(out, OLD_YEAR)
    assert b["c"][10] == pytest.approx(a["c"][10] / ratio, rel=1e-4)                     # año cerrado reescrito, entero
    lat, h = jl(out, "s/AAPL/latest.json"), jl(out, "health.json")
    assert lat["as_of"] == D.isoformat() and "stale" not in lat and abs(lat["change_pct"]) < 5
    assert h["problems"]["splits"] == {"AAPL": [[D.isoformat(), ratio]]} and "held" not in h["problems"] and "held" not in h["counts"]
    assert alerts(out, prev) == []
    out2, _ = gen(tmp_path, "new2", prev=out, now=LATER + timedelta(days=1))             # el run siguiente es uno normal
    assert check(out2, out, now=LATER + timedelta(days=1)) == [] and "splits" not in jl(out2, "health.json")["problems"]


@pytest.mark.parametrize("ratio", [4.0, 1.5, 0.1])
def test_v2_reescalado_sin_split_se_retiene_solo_y_avisa(world, tmp_path, ratio):
    prev = published(world, tmp_path, AAPL=ratio)
    split(world, "AAPL", ratio, announced=False)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert check(out, prev) == []
    assert_held(out, prev)
    assert jl(out, "health.json")["counts"]["held"] == 1 and "splits" not in jl(out, "health.json")["problems"]
    assert [w for w in alerts(out, prev) if "RETENIDOS" in w and "AAPL" in w]


def test_v2_split_con_otro_ratio_que_el_observado_se_retiene(world, tmp_path):
    prev = published(world, tmp_path, AAPL=100.0)                                        # ×0,01 real y «split 4:1» anunciado: no cuadra
    split(world, "AAPL", 4.0)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert check(out, prev) == []
    assert_held(out, prev)


@pytest.mark.parametrize("ratio", [4.0, 1.5, 0.1])
@pytest.mark.parametrize("how", [{"adjusted": False}, {"partial": 6}, {"late": "ratio"}])
def test_v2_split_anunciado_con_la_serie_sin_ajustar_o_a_medias_se_retiene_y_se_resuelve_solo(world, tmp_path, ratio, how):
    prev = published(world, tmp_path, AAPL=ratio)
    split(world, "AAPL", ratio, **{k: ratio if v == "ratio" else v for k, v in how.items()})
    out, _ = gen(tmp_path, "half", prev=prev, now=LATER)
    assert check(out, prev) == []
    assert_held(out, prev)
    assert jl(out, "health.json")["problems"]["held"] == {"AAPL": "split"}
    split(world, "AAPL", ratio)                                                          # Yahoo termina de ajustar
    later = LATER + timedelta(hours=1)
    out2, _ = gen(tmp_path, "done", prev=out, now=later)
    assert check(out2, out, now=later) == []
    h = jl(out2, "health.json")
    assert h["problems"]["splits"] == {"AAPL": [[D.isoformat(), ratio]]} and "held" not in h["problems"]
    assert "stale" not in jl(out2, "s/AAPL/latest.json") and jl(out2, OLD_YEAR)["c"][0] == pytest.approx(jl(prev, OLD_YEAR)["c"][0] / ratio, rel=1e-4)


def test_v2_sigue_retenido_semanas_sin_caducar_ni_soltarse_y_allow_regression_lo_libera(world, tmp_path):
    prev = published(world, tmp_path)
    world.mutate["AAPL"] = lambda df: df.assign(**{k: [v * (0.3 if i.date() >= D else 1) for i, v in zip(df.index, df[k])] for k in ("Open", "High", "Low", "Close")})
    site, now = prev, LATER                                                             # −70 % que se mantiene: sin split ni reescalado del pasado
    for i, days in enumerate((0, 5, 12, 35)):
        now = LATER + timedelta(days=days)
        world.end = D + timedelta(days=days)
        if days == 12:
            world.fail.add("AAPL")                                                      # un run en el que además falla la descarga
        new, _ = gen(tmp_path, "r%d" % i, prev=site, now=now)
        world.fail.clear()
        assert check(new, site, now=now) == []
        assert jl(new, "health.json")["problems"]["held"] == {"AAPL": "jump"}, days
        assert jl(new, "s/AAPL/latest.json")["price"] == jl(prev, "s/AAPL/latest.json")["price"]
        site = new
    now += timedelta(hours=1)
    free, _ = gen(tmp_path, "free", prev=site, now=now, allow_regression=True)
    assert "held" not in jl(free, "health.json")["problems"] and "stale" not in jl(free, "s/AAPL/latest.json")
    assert check(free, site, now=now, allow_regression=True) == []
    after, _ = gen(tmp_path, "after", prev=free, now=now + timedelta(hours=1))           # liberado una vez, no vuelve a retenerse
    assert check(after, free, now=now) == [] and "held" not in jl(after, "health.json")["problems"]


def test_v2_retenido_que_ademas_trae_un_dato_invalido_cuenta_una_vez_y_sigue_retenido(world, tmp_path, monkeypatch):
    prev = published(world, tmp_path, AAPL=4.0, **{"GC=F": 4.0})
    for s in ("AAPL", "GC=F"):
        split(world, s, 4.0, announced=False)
    held, _ = gen(tmp_path, "held", prev=prev, now=LATER)
    orig = f2.Run.make_latest
    monkeypatch.setattr(f2.Run, "make_latest", lambda self, e, bars: dict(orig(self, e, bars), **({"volume_ratio": -1.0} if e["symbol"] == "AAPL" else {})))
    now = LATER + timedelta(hours=1)
    out, _ = gen(tmp_path, "new", prev=held, now=now)
    assert check(out, held, now=now) == []
    h = jl(out, "health.json")
    assert (h["counts"]["isolated"], h["counts"]["held"]) == (1, 1) and sorted(h["problems"]["held"]) == ["AAPL", "GC=F"]


def test_v2_liberado_con_la_serie_sin_ajustar_y_yahoo_ajusta_dias_despues(world, tmp_path):
    prev = published(world, tmp_path, AAPL=2.0)
    split(world, "AAPL", 2.0, adjusted=False)
    raw, _ = gen(tmp_path, "raw", prev=prev, now=LATER, allow_regression=True)
    split(world, "AAPL", 2.0)
    world.end, now = D + timedelta(days=2), LATER + timedelta(days=2)
    out, _ = gen(tmp_path, "out", prev=raw, now=now)
    assert check(out, raw, now=now) == [] and jl(out, "health.json")["problems"]["splits"] == {"AAPL": [[D.isoformat(), 2.0]]}


def test_v2_justo_en_el_tope_se_retienen_y_por_encima_se_bloquea_todo(world, tmp_path):
    assert c.isolate_limit(REG) == 2
    syms = ["AAPL", "GC=F", "EIMI.L"]
    prev = published(world, tmp_path, **{s: 4.0 for s in syms})
    for s in syms[:2]:
        split(world, s, 4.0, announced=False)
    two = ["AAPL", "GC=F"]
    world.scale["EIMI.L"] = 4.0
    out, _ = gen(tmp_path, "two", prev=prev, now=LATER)
    assert check(out, prev) == [] and sorted(jl(out, "health.json")["problems"]["held"]) == two
    split(world, "EIMI.L", 4.0, announced=False)
    out, _ = gen(tmp_path, "three", prev=prev, now=LATER)
    errs = check(out, prev)
    assert any("fallo generalizado" in e for e in errs) and any("salto de nivel" in e for e in errs)
    assert "stale" not in jl(out, "s/AAPL/latest.json")                                  # no se retiene ninguno: bloquea el validador, como siempre
    free, _ = gen(tmp_path, "free", prev=prev, now=LATER, allow_regression=True)
    assert check(free, prev, allow_regression=True) == []


def test_v2_muchos_splits_confirmados_a_la_vez_no_son_creibles(world, tmp_path):
    syms = ["AAPL", "GC=F", "EIMI.L"]
    prev = published(world, tmp_path, **{s: 4.0 for s in syms})
    for s in syms:
        split(world, s, 4.0)
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert any("splits en 3 símbolos" in e for e in check(out, prev))
    assert check(out, prev, allow_regression=True) == []


# ---- el validador no se fía de lo que declara el generador
def forge(monkeypatch, splits):
    monkeypatch.setattr(f2.Run, "hold_jumps", lambda self: self.splits.update(splits))


@pytest.mark.parametrize("declared", [None, [[D.isoformat(), 4.0]], [[D.isoformat(), 0.01]], [["2026-08-03", 100.0]], [["2026-10-27", 100.0]]])
def test_v2_control_negativo_un_x100_con_split_falso_declarado_sigue_bloqueando(world, tmp_path, monkeypatch, declared):
    prev = published(world, tmp_path)
    world.scale["AAPL"] = 0.01
    forge(monkeypatch, {"AAPL": declared} if declared else {})
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    errs = check(out, prev)
    assert any("salto de nivel" in e for e in errs) and any("rescalado" in e for e in errs) and any("años cerrados reescritos" in e for e in errs)
    assert bool(declared) == any("no cuadra" in e for e in errs)


def test_v2_control_negativo_split_declarado_sin_cambio_de_nivel_bloquea(world, tmp_path, monkeypatch):
    prev = published(world, tmp_path)
    forge(monkeypatch, {"AAPL": [[D.isoformat(), 2.0]]})
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert any("no cuadra" in e for e in check(out, prev))


def test_v2_control_negativo_un_ano_antiguo_sin_ajustar_no_se_publica(world, tmp_path, monkeypatch):
    prev = published(world, tmp_path, AAPL=4.0)
    split(world, "AAPL", 4.0)
    good = world.mutate["AAPL"]

    def bad(df):
        df = good(df)
        cols = ["Open", "High", "Low", "Close"]
        df[cols] = df[cols].mul([4.0 if x.year <= 2020 else 1.0 for x in df.index], axis=0)
        return df
    world.mutate["AAPL"] = bad
    out, _ = gen(tmp_path, "held", prev=prev, now=LATER)
    assert_held(out, prev)
    forge(monkeypatch, {"AAPL": [[D.isoformat(), 4.0]]})
    out, _ = gen(tmp_path, "forged", prev=prev, now=LATER)
    assert any("no cuadra" in e for e in check(out, validate_subset(prev, tmp_path)))    # el validador no tiene 2020, pero ve el escalón


@pytest.mark.parametrize("bad", [[], "x", [["2026-10-26"]], [["2026-13-40", 2.0]], [["2026-10-26", 0]], [["2026-10-26", True]], [["2026-10-26", 1e9]]])
def test_v2_splits_mal_formados_son_error_de_esquema(world, tmp_path, monkeypatch, bad):
    prev = published(world, tmp_path)
    forge(monkeypatch, {"AAPL": bad})
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert any("splits" in e for e in check(out, prev))


def test_v2_un_run_normal_no_lleva_claves_nuevas_y_un_dividendo_no_molesta(world, tmp_path):
    prev = published(world, tmp_path)
    split(world, "AAPL", 4.0, day=date(2026, 6, 1))                                      # split antiguo, ya aplicado en lo publicado
    out, _ = gen(tmp_path, "new", prev=prev, now=LATER)
    assert check(out, prev) == []
    h = jl(out, "health.json")
    assert not {"held", "splits"} & (set(h["problems"]) | set(h["counts"])) and exists(out, "s/AAPL/i.json")


def test_v2_main_pasa_allow_regression_del_entorno(monkeypatch, tmp_path):
    seen = []

    class Stop(Exception):
        pass

    def fake(*a, **k):
        seen.append(k["allow_regression"])
        raise Stop
    monkeypatch.setattr(f2, "generate", fake)
    monkeypatch.setattr(fm, "configure_yf_cache", lambda: None)
    monkeypatch.setattr(fm, "_DEADLINE", fm._DEADLINE)
    monkeypatch.setattr(fm, "_HARD_DEADLINE", fm._HARD_DEADLINE)
    reg = os.path.join(os.path.dirname(__file__), "..", "registry.json")
    for v in ("true", "false", ""):
        monkeypatch.setenv("SANITY_ALLOW_REGRESSION", v)
        with pytest.raises(Stop):
            f2.main(["--registry", reg, "--out", str(tmp_path / "x")])
    assert seen == [True, False, False]


@pytest.mark.parametrize("wf,name", [("update-data.yml", "Fetch market data"), ("publish-feed-v2.yml", "Build feed v2")])
def test_el_generador_recibe_allow_regression_en_el_workflow(wf, name):
    import yaml
    with open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", wf), encoding="utf-8") as f:
        steps = yaml.safe_load(f)["jobs"]["fetch"]["steps"]
    env = next(s for s in steps if s.get("name") == name)["env"]
    assert env["SANITY_ALLOW_REGRESSION"] == "${{ inputs.allow_regression }}"


# ================================================================================================================= v1
TODAY = datetime.now(timezone.utc).date()


def weekday_back(d, n=0):
    """El n-ésimo día laborable hacia atrás desde d (incluido)."""
    while True:
        if d.weekday() < 5:
            if n == 0:
                return d
            n -= 1
        d -= timedelta(days=1)


D1 = weekday_back(TODAY - timedelta(days=1))                                              # última barra: el día del split
BEFORE = weekday_back(TODAY - timedelta(days=1), 1)


@pytest.fixture()
def v1(monkeypatch, tmp_path):
    w = install_world(monkeypatch)
    for k, n in (("max", 800), ("8d", 10), ("90d", 90), ("5d", 6)):
        monkeypatch.setitem(v2_world.PERIOD_DAYS, k, n)
    monkeypatch.setattr(fm, "attach_profiles", lambda stocks, prev=None: stocks)
    monkeypatch.setattr(fm, "attach_fund_extras", lambda funds, prev=None, **k: funds)
    monkeypatch.setattr(fm, "build_general_news", lambda: [{"title": "t", "link": "https://x.test/a", "source": "s", "published": "p"}])
    monkeypatch.setattr(fm, "build_market_mood", lambda: {"vix": {"value": 15.0}, "vix_50ma": {"value": 16.0}})
    monkeypatch.setattr(fm, "build_staking", lambda prev=None: {})
    monkeypatch.delenv("SANITY_ALLOW_REGRESSION", raising=False)
    monkeypatch.chdir(tmp_path)
    w.end = BEFORE
    return w


def run_v1(prev=None):
    """Un run entero de fetch_market_data (con las descargas dobladas) contra el feed anterior."""
    with open("prev.json", "w") as f:
        json.dump(prev or {}, f)
    fm._main()
    with open("data.json") as f:
        return json.load(f)


def check_v1(d, prev, **kw):
    n = 5_000_000                                                                         # (el tamaño absoluto no es lo que se prueba)
    return sc1.check(d, {"generated_at": d["generated_at"], "data_bytes": n, "schema": 1}, prev, data_bytes=n, prev_bytes=n, expect_prev=True, **kw)


def row(d, sym):
    return next(r for k in sc1.HISTORY_LISTS for r in d[k] if r["symbol"] == sym)


def before_split(v1, **scales):
    v1.scale.update(scales)
    prev = run_v1()
    v1.end = D1
    return prev


def assert_held_v1(d, prev, sym="AAPL"):
    old, new = row(prev, sym), row(d, sym)
    assert new["price"] == old["price"] and new["history"] == old["history"] and new["stale"] is True and "intraday" not in new
    assert d["health"]["held"] == [sym] and sym in d["health"]["stale_symbols"]
    assert row(d, "MSFT")["as_of"] == D1.isoformat()


@pytest.mark.parametrize("ratio", [10.0, 4.0, 1.5, 0.1])
def test_v1_split_confirmado_se_publica_solo(v1, ratio):
    prev = before_split(v1, AAPL=ratio)
    split(v1, "AAPL", ratio, day=D1)
    d = run_v1(prev)
    errs, warns = check_v1(d, prev)
    assert errs == [] and not any("RETENIDOS" in w for w in warns)
    assert d["health"]["splits"] == {"AAPL": [[D1.isoformat(), ratio]]} and "held" not in d["health"]
    assert "stale" not in row(d, "AAPL") and row(d, "AAPL")["history"][5]["close"] == pytest.approx(row(prev, "AAPL")["history"][5]["close"] / ratio, rel=0.01)


def test_v1_salto_sin_split_se_retiene_solo_avisa_y_se_resuelve_al_confirmarse(v1):
    prev = before_split(v1, AAPL=10.0)
    split(v1, "AAPL", 10.0, day=D1, announced=False)
    d = run_v1(prev)
    errs, warns = check_v1(d, prev)
    assert errs == [] and any(isinstance(w, sc1.Alert) and "RETENIDOS" in w and "AAPL" in w for w in warns)
    assert_held_v1(d, prev)
    again = run_v1(d)                                                                     # sigue retenido
    assert check_v1(again, d)[0] == [] and again["health"]["held"] == ["AAPL"] and row(again, "AAPL")["price"] == row(prev, "AAPL")["price"]
    split(v1, "AAPL", 10.0, day=D1)
    ok = run_v1(again)
    assert check_v1(ok, again)[0] == [] and "held" not in ok["health"] and "stale" not in row(ok, "AAPL")


@pytest.mark.parametrize("ratio", [10.0, 1.5, 0.1])
@pytest.mark.parametrize("how", [{"adjusted": False}, {"partial": 6}, {"late": "ratio"}])
def test_v1_split_anunciado_y_serie_a_medias_se_retiene(v1, ratio, how):
    prev = before_split(v1, AAPL=ratio)
    split(v1, "AAPL", ratio, day=D1, **{k: ratio if v == "ratio" else v for k, v in how.items()})
    d = run_v1(prev)
    assert check_v1(d, prev)[0] == []
    assert_held_v1(d, prev)


def test_v1_precio_y_serie_en_escalas_distintas_se_retiene(v1):
    prev = before_split(v1, AAPL=4.0)
    split(v1, "AAPL", 4.0, day=D1)
    good = v1.mutate["AAPL"]
    v1.mutate["AAPL"] = lambda df: good(df) if len(df) > 20 else df * 4                    # la descarga de 8 días aún viene sin ajustar
    d = run_v1(prev)
    assert_held_v1(d, prev)


def test_v1_allow_regression_libera(v1, monkeypatch):
    prev = before_split(v1, AAPL=10.0)
    split(v1, "AAPL", 10.0, day=D1, announced=False)
    held = run_v1(prev)
    monkeypatch.setenv("SANITY_ALLOW_REGRESSION", "true")
    d = run_v1(held)
    assert "held" not in d["health"] and "stale" not in row(d, "AAPL") and row(d, "AAPL")["price"] < row(prev, "AAPL")["price"] / 5
    assert check_v1(d, held, allow_regression=True)[0] == []
    monkeypatch.delenv("SANITY_ALLOW_REGRESSION")
    after = run_v1(d)
    assert check_v1(after, d)[0] == [] and "held" not in after["health"]


def test_v1_por_encima_del_tope_no_se_retiene_ninguno_y_bloquea(v1):
    syms = ("AAPL", "MSFT", "NVDA")
    prev = before_split(v1, **{s: 10.0 for s in syms})
    for s in syms:
        split(v1, s, 10.0, day=D1, announced=False)
    d = run_v1(prev)
    errs = check_v1(d, prev)[0]
    assert any("salto de nivel" in e and "AAPL" in e for e in errs) and any("fallo generalizado" in e for e in errs)
    assert "stale" not in row(d, "AAPL")


def test_v1_control_negativo_split_falso_declarado_sigue_bloqueando(v1, monkeypatch):
    prev = before_split(v1, AAPL=100.0)
    split(v1, "AAPL", 100.0, day=D1, announced=False)
    for fake in ([[D1.isoformat(), 4.0]], [[D1.isoformat(), 0.01]]):
        monkeypatch.setattr(fm, "hold_jumps", lambda *a, **k: {"splits": {"AAPL": fake}})
        errs = check_v1(run_v1(prev), prev)[0]
        assert any("salto de nivel" in e or "no cuadra" in e for e in errs)
    monkeypatch.setattr(fm, "hold_jumps", lambda *a, **k: {"splits": {"AAPL": "x"}})
    assert any("mal formados" in e for e in check_v1(run_v1(prev), prev)[0])


def test_v1_un_run_normal_no_lleva_claves_nuevas(v1):
    prev = before_split(v1)
    split(v1, "AAPL", 4.0, day=weekday_back(TODAY, 60))
    d = run_v1(prev)
    assert check_v1(d, prev)[0] == [] and not {"held", "splits"} & set(d["health"])


# ================================================================================================================= yfinance
def test_yf_history_conserva_la_columna_de_splits_de_yfinance(monkeypatch):
    """El yfinance REAL instalado con una respuesta HTTP sintética: la columna «Stock Splits» sobrevive a yf_history con la convención esperada."""
    import splits as sp
    import yf_http_fakes as yh
    from yfinance.data import YfData
    for k in ("get", "post"):
        monkeypatch.setattr(YfData, k, getattr(YfData, k))
    yh.install()
    fake_get = YfData.get

    def get(self, url, params=None, timeout=30):
        r = fake_get(self, url, params, timeout)
        doc = r.json()
        if "/chart/" in str(url) and (params or {}).get("range") != "1d":
            t = doc["chart"]["result"][0]["timestamp"][-3]
            doc["chart"]["result"][0]["events"] = {"splits": {str(t): {"date": t, "numerator": 3.0, "denominator": 2.0, "splitRatio": "3:2"}}}
        return yh.Resp(doc)
    monkeypatch.setattr(YfData, "get", get)
    monkeypatch.setattr(fm, "YF_REQ_GAP", (0.0, 0.0))
    df = fm.yf_history("AAA", tries=1, period="1mo", interval="1d", auto_adjust=False)
    assert sp.from_history(df) == [[df.index[-3].strftime("%Y-%m-%d"), 1.5]]
