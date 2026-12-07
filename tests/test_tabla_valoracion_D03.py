"""D-03: el aviso de la tabla de valoración compara con perfiles FRESCOS, no culpa a yfinance y solo va por correo (/fail = Alert)
cuando toca: tabla < 60 % en 2 runs seguidos, o faltan también los perfiles frescos. Si `info` está fresco y solo falta la tabla, el
dato publicado es el de `info`: aviso informativo (Info -> /log de Healthchecks). Cada caso afirma también lo que NO debe pasar."""
import json

import sanity_check as sc
from test_sanity_check import TODAY, _fixed_today, healthy, run  # noqa: F401 - _fixed_today: fixture autouse (fecha fija en main())


def _feed(stocks=30, fresh=30, reused=0, table=30):
    d, m = healthy()
    for x in d["stocks"][:fresh + reused]:
        x.update({"market_cap": 1e11, "enterprise_value": 1.1e11, "pe_forward": 18.0, "profile_as_of": TODAY.isoformat()})
    d["health"] = {"stale_symbols": [], "history_reused": [],
                   "profiles": {"stocks": stocks, "with_data": fresh + reused, "fresh": fresh, "reused": reused,
                                "valuation_table": table, "oldest_days": 0 if not reused else 2, "older_than_7d": 0}}
    return d, m


def _tabla(ws, kind=None):
    return [w for w in ws if "tabla de valoración" in w and (kind is None or type(w) is kind)]


def test_caso_sano_sin_aviso_de_ningun_tipo():
    d, m = _feed(table=30)
    prev, _ = _feed(table=0)                                         # aunque el run anterior fuese malo
    errs, warns = run(d, m, prev)
    assert errs == [] and _tabla(warns) == []


def test_caso_perfiles_reutilizados_avisa_por_correo_con_lo_medido():
    d, m = _feed(fresh=0, reused=30, table=0)
    errs, warns = run(d, m, None)
    al = _tabla(warns, sc.Alert)
    assert errs == [] and len(al) == 1 and _tabla(warns, sc.Info) == []
    assert "0 de 30" in al[0] and "0 frescos" in al[0] and "30 reutilizados" in al[0]
    assert "yfinance" not in al[0] and "¿cambió" not in al[0]       # ya no culpa a yfinance: dice lo medido


def test_caso_fresco_con_tabla_vacia_un_run_es_solo_informativo():
    d, m = _feed(fresh=30, table=0)
    prev, _ = _feed(fresh=30, table=30)
    errs, warns = run(d, m, prev)
    info = _tabla(warns, sc.Info)
    assert errs == [] and len(info) == 1 and _tabla(warns, sc.Alert) == []      # NO se manda correo
    assert "0 de 30" in info[0] and "30 frescos" in info[0] and "0 reutilizados" in info[0] and "info" in info[0]
    assert "yfinance" not in info[0]
    # sin feed anterior (primer run) tampoco hay correo
    assert _tabla(run(d, m, None)[1], sc.Alert) == []


def test_caso_dos_runs_seguidos_con_tabla_baja_avisa_por_correo():
    d, m = _feed(fresh=30, table=4)
    prev, _ = _feed(fresh=30, table=0)
    errs, warns = run(d, m, prev)
    al = _tabla(warns, sc.Alert)
    assert errs == [] and len(al) == 1 and _tabla(warns, sc.Info) == []
    assert "2 runs seguidos" in al[0] and "4 de 30" in al[0]
    # control: el anterior estaba bien -> solo informativo
    prev_ok, _ = _feed(fresh=30, table=26)
    assert _tabla(run(d, m, prev_ok)[1], sc.Alert) == []
    # control: el anterior es de antes de este cambio (sin `fresh`): no se sabe -> solo informativo, nunca correo por suposición
    prev_viejo, _ = _feed(fresh=30, table=0)
    del prev_viejo["health"]["profiles"]["fresh"]
    assert _tabla(run(d, m, prev_viejo)[1], sc.Alert) == [] and len(_tabla(run(d, m, prev_viejo)[1], sc.Info)) == 1


def test_umbral_del_60_por_ciento_sobre_frescos():
    d, m = _feed(fresh=30, table=18)                                 # 60 % justo: sano
    assert _tabla(run(d, m, None)[1]) == []
    d, m = _feed(fresh=30, table=17)
    assert len(_tabla(run(d, m, None)[1], sc.Info)) == 1
    d, m = _feed(fresh=20, reused=10, table=12)                      # 12 de 20 frescos = 60 %: sano aunque sean 12 de 30 acciones
    assert _tabla(run(d, m, None)[1]) == []


def test_faltan_perfiles_parcialmente_tambien_es_correo():
    d, m = _feed(fresh=15, reused=10, table=15)                      # tabla en todos los frescos, pero solo 15 de 30 frescos
    al = _tabla(run(d, m, None)[1], sc.Alert)
    assert len(al) == 1 and "15 frescos" in al[0] and "10 reutilizados" in al[0] and "5 sin datos" in al[0]


def test_campos_raros_no_rompen_ni_avisan():
    d, m = _feed(fresh=30, table=0)
    d["health"]["profiles"]["fresh"] = "x"
    errs, warns = run(d, m, None)
    assert errs == [] and _tabla(warns, sc.Alert) == [] and _tabla(warns, sc.Info) == []
    d["health"]["profiles"]["fresh"] = True                          # bool no es un recuento
    assert _tabla(run(d, m, None)[1], sc.Alert) == []
    del d["health"]["profiles"]["fresh"]
    errs, warns = run(d, m, None)                                    # feed sin `fresh`: no se juzga la tabla (aviso de log, sin correo)
    assert errs == [] and _tabla(warns, sc.Alert) == [] and _tabla(warns, sc.Info) == []
    d, m = _feed(stocks=4, fresh=4, table=0)                         # muy pocas acciones: no se juzga
    assert _tabla(run(d, m, None)[1]) == []


def test_esquema_admite_fresh_y_reused_y_nada_mas():
    d, m = _feed()
    assert run(d, m, None)[0] == []
    d["health"]["profiles"]["otra"] = 1
    assert any("health.profiles" in e for e in run(d, m, None)[0])


def _main(tmp_path, d, m, prev=None):
    sc_m = dict(m)
    (tmp_path / "d.json").write_text(json.dumps(d))
    sc_m["data_bytes"] = (tmp_path / "d.json").stat().st_size
    (tmp_path / "m.json").write_text(json.dumps(sc_m))
    args = ["--data", str(tmp_path / "d.json"), "--meta", str(tmp_path / "m.json"),
            "--alerts-out", str(tmp_path / "alerts.txt"), "--info-out", str(tmp_path / "info.txt")]
    if prev is not None:
        (tmp_path / "prev.json").write_text(json.dumps(prev))
        args += ["--prev", str(tmp_path / "prev.json")]
    return sc.main(args)


def test_main_info_va_a_info_out_y_no_a_alerts_out(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MIN_DATA_BYTES", 0)
    monkeypatch.setattr(sc, "MIN_RATIO_VS_PREV", 0)
    d, m = _feed(fresh=30, table=0)
    assert _main(tmp_path, d, m) == 0
    assert "tabla de valoración" in (tmp_path / "info.txt").read_text()
    assert "tabla de valoración" not in (tmp_path / "alerts.txt").read_text()       # NO va al correo
    assert "\n" not in (tmp_path / "info.txt").read_text()
    d, m = _feed(fresh=30, table=30)                                                  # sano: los dos vacíos
    assert _main(tmp_path, d, m) == 0
    assert (tmp_path / "info.txt").read_text() == "" and "tabla" not in (tmp_path / "alerts.txt").read_text()


# ============================================================ productor: fetch_market_data publica fresh/reused
def test_health_publica_frescos_y_reutilizados(monkeypatch):
    import fetch_market_data as fm
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    hoy = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m-%d")
    prev = {"stocks": [{"symbol": "B", "market_cap": 5, "profile_as_of": hoy}]}
    stocks = fm.attach_profiles([{"symbol": "A"}, {"symbol": "B"}, {"symbol": "C"}], prev,
                                fetch=lambda s: {"market_cap": 7, "_valuation": False, "_valuation_reason": "vacía"} if s == "A" else {})
    h = fm.compute_health({"stocks": stocks})["profiles"]
    assert (h["stocks"], h["fresh"], h["reused"], h["valuation_table"]) == (3, 1, 1, 0)
    assert all("_valuation_reason" not in s and "_valuation" not in s for s in stocks)    # los marcadores no se publican
    assert sc._profile_counts({"health": {"profiles": h}}) == (3, 1, 1, 0)                 # el consumidor lee lo que publica el productor


# ============================================================ workflow: Info -> Healthchecks /log (sin correo)
import pytest  # noqa: E402
from test_workflows import _exe, bash, calls, load, step  # noqa: E402


@pytest.fixture()
def sandbox(tmp_path):
    """Igual que el de tests/test_workflows.py (curl/sleep falsos en un bin propio, registro de llamadas)."""
    bindir, work, log = tmp_path / "bin", tmp_path / "work", tmp_path / "calls.log"
    bindir.mkdir()
    work.mkdir()
    log.write_text("")
    _exe(bindir / "sleep", 'echo "sleep $*" >> "$CALLS_LOG"\n')
    return type("SB", (), {"bin": bindir, "work": work, "log": log, "tmp": tmp_path})

HC = "https://hc-ping.com/ping/abc"


def _hb(sb, fetch="success", publish="success", alerts="", info="", log_rc=0):
    _exe(sb.bin / "curl", 'echo "curl $*" >> "$CALLS_LOG"\ncase "$*" in */log*) exit %d;; esac\n' % log_rc)
    script = step(load("update-data.yml"), "heartbeat", "Ping Healthchecks.io")["run"]
    return bash(sb, script, env={"HC": HC, "FETCH": fetch, "PUBLISH": publish, "ALERTS": alerts, "INFO": info})


def test_wf_sanity_check_escribe_info_out_y_el_job_lo_publica():
    wf = load("update-data.yml")
    assert "--info-out" in step(wf, "publish", "Sanity-check feed")["run"]
    assert wf["jobs"]["publish"]["outputs"]["info"] == "${{ steps.info.outputs.info }}"
    assert wf["jobs"]["heartbeat"]["steps"][0]["env"]["INFO"] == "${{ needs.publish.outputs.info }}"


def test_wf_info_con_run_sano_manda_log_y_luego_ok_sin_fail(sandbox):
    r = _hb(sandbox, info="tabla de valoración en 0 de 30 acciones")
    c = calls(sandbox)
    assert r.returncode == 0 and len(c) == 2
    assert c[0].endswith(HC + "/log") and "info: tabla de valoración en 0 de 30 acciones" in c[0]
    assert c[1].endswith(HC) and "/fail" not in "".join(c)                         # NO hay correo


def test_wf_sin_info_no_manda_log(sandbox):
    _hb(sandbox)
    assert calls(sandbox) == ["curl -fsS -m 10 --retry 5 --retry-all-errors " + HC]


def test_wf_info_y_alerta_manda_log_y_fail(sandbox):
    _hb(sandbox, info="x", alerts="faltan perfiles")
    c = calls(sandbox)
    assert c[0].endswith("/log") and c[-1].endswith("/fail") and "degraded: faltan perfiles" in c[-1]


def test_wf_run_fallido_no_manda_info_solo_fail(sandbox):
    _hb(sandbox, fetch="failure", info="x")
    c = calls(sandbox)
    assert c and not any("/log" in x for x in c) and c[-1].endswith("/fail")


def test_wf_fallo_del_log_no_tumba_el_latido(sandbox):
    r = _hb(sandbox, info="x", log_rc=22)
    assert r.returncode == 0 and "::warning::no se pudo enviar el aviso informativo" in r.stdout
    assert calls(sandbox)[-1].endswith(HC)


def test_wf_collect_info(sandbox):
    script = step(load("update-data.yml"), "publish", "Collect info")["run"]
    out, rt = sandbox.tmp / "out", sandbox.tmp / "rt"
    rt.mkdir()
    out.write_text("")
    env = {"GITHUB_OUTPUT": str(out), "RUNNER_TEMP": str(rt)}
    r = bash(sandbox, script, env=env)
    assert r.returncode == 0 and out.read_text() == "info=\n" and "::notice::" not in r.stdout
    (rt / "info.txt").write_text("tabla baja $(touch PWNED)\n::error::falso\r")
    out.write_text("")
    r = bash(sandbox, script, env=env)
    lines = out.read_text().splitlines()
    assert r.returncode == 0 and len(lines) == 1 and lines[0].startswith("info=tabla baja")
    assert not list(sandbox.work.glob("PWNED*")) and r.stdout.count("::notice::") == 1 and "\n::error::" not in r.stdout


# ============================================================ D-01c: tabla sin cap (cifras de la tabla + cap de info)
def _feed_nocap(stocks=30, fresh=30, table=30, nocap=30):
    d, m = _feed(stocks=stocks, fresh=fresh, table=table)
    d["health"]["profiles"]["valuation_table_nocap"] = nocap
    return d, m


def test_D01c_tabla_sin_cap_usada_no_avisa_de_tabla_baja():
    d, m = _feed_nocap(table=30, nocap=30)
    prev, _ = _feed_nocap(table=30, nocap=30)
    errs, warns = run(d, m, prev)
    assert errs == [] and _tabla(warns) == []                        # NO: ni Info ni Alert de «tabla baja»


def test_D01c_campo_nocap_en_el_esquema_y_sin_el_campo_igual_que_antes():
    d, m = _feed_nocap(table=30, nocap=12)
    assert run(d, m, None)[0] == []
    d, m = _feed(table=30)                                           # feed anterior a este cambio (sin el campo): sigue valiendo
    assert run(d, m, None)[0] == [] and _tabla(run(d, m, None)[1]) == []


def test_D01c_tabla_baja_dice_cuantas_eran_sin_cap():
    d, m = _feed_nocap(table=10, nocap=4)
    errs, warns = run(d, m, None)
    info = _tabla(warns, sc.Info)
    assert errs == [] and len(info) == 1 and "10 de 30" in info[0] and "4 de ellas sin cap en la tabla (cap de info)" in info[0]
    d, m = _feed(table=10)
    assert "sin cap" not in _tabla(run(d, m, None)[1])[0]            # sin el campo, el texto de siempre


import pytest  # noqa: E402


@pytest.mark.parametrize("bad", [-1, 31, "x", True, 1.5, None])
def test_D01c_nocap_invalido_no_se_juzga_la_tabla_y_se_dice(bad):
    d, m = _feed_nocap(table=30, nocap=0)
    d["health"]["profiles"]["valuation_table_nocap"] = bad
    errs, warns = run(d, m, None)
    assert errs == []
    t = _tabla(warns)
    assert len(t) == 1 and "valuation_table_nocap" in t[0] and type(t[0]) is str     # aviso de log, NO correo ni /log
