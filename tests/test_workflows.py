"""Pruebas de los workflows: estructura (needs, permisos, orden) y ejecución REAL en bash de los bloques `run:`
críticos con `git`/`curl`/`sleep` falsos en el PATH. No sustituyen a una ejecución real en Actions (ver CAMBIOS.md)."""
import datetime
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys

import pytest

# Sin PyYAML estos tests (los de los workflows) se saltaban EN SILENCIO y la CI salía verde sin comprobarlos (BE-16): en CI es un fallo.
try:
    import yaml
except ImportError:
    if os.environ.get("CI"):
        pytest.fail("PyYAML no está instalado en CI: los tests de los workflows no se pueden ejecutar (requirements-dev.txt)", pytrace=False)
    pytest.skip("PyYAML no instalado: se omiten los tests de los workflows", allow_module_level=True)

ROOT = pathlib.Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows"
REAL_GIT = shutil.which("git")


def load(name):
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


def step(wf, job, name):
    for s in wf["jobs"][job]["steps"]:
        if s.get("name") == name:
            return s
    raise KeyError(name)


# ------------------------------------------------------------------ estructura
def test_update_data_estructura_de_jobs_y_permisos():
    wf = load("update-data.yml")
    jobs = wf["jobs"]
    assert set(jobs) == {"fetch", "publish", "verify-cdn", "heartbeat"}
    assert wf["permissions"] == {"contents": "read"}
    assert jobs["fetch"]["permissions"] == {"contents": "read"}
    assert jobs["publish"]["permissions"] == {"contents": "write"}
    assert jobs["verify-cdn"]["permissions"] == {} and jobs["heartbeat"]["permissions"] == {}
    # el heartbeat solo depende de fetch y publish; verify-cdn no bloquea nada y no marca el run como fallido
    assert set(jobs["heartbeat"]["needs"]) == {"fetch", "publish"}
    assert jobs["verify-cdn"]["needs"] == "publish" and jobs["verify-cdn"]["continue-on-error"] is True
    assert all("verify-cdn" not in (j.get("needs") if isinstance(j.get("needs"), list) else [j.get("needs")])
               for n, j in jobs.items() if n != "verify-cdn")
    assert jobs["publish"]["needs"] == "fetch"


def test_sanity_check_esta_en_publish_antes_del_push_y_no_en_fetch():
    jobs = load("update-data.yml")["jobs"]
    fetch_text = json.dumps(jobs["fetch"])
    assert "sanity_check" not in fetch_text
    names = [s.get("name") for s in jobs["publish"]["steps"]]
    assert names.index("Sanity-check feed") < names.index("Publish to data branch")
    assert names.index("Check out scripts/ only") < names.index("Sanity-check feed")
    co = step(load("update-data.yml"), "publish", "Check out scripts/ only")
    assert co["with"]["sparse-checkout"] == "scripts" and co["with"]["persist-credentials"] is False
    run = step(load("update-data.yml"), "publish", "Sanity-check feed")["run"]
    assert "scripts/sanity_check.py" in run and "--prev prev.json" in run


def test_ningun_run_interpola_expresiones_y_las_acciones_van_fijadas_por_sha():
    for f in WF.glob("*.yml"):
        wf = yaml.safe_load(f.read_text(encoding="utf-8"))
        for jn, job in wf["jobs"].items():
            for s in job["steps"]:
                assert "${{" not in s.get("run", ""), "%s/%s interpola una expresión en run:" % (f.name, jn)
                if "uses" in s:
                    # acción fijada por SHA; se admite una subruta del mismo repo (p. ej. actions/cache/restore@<sha>, sombra NAV Yahoo F1): mismo SHA, misma garantía
                    assert re.fullmatch(r"[\w.-]+/[\w.-]+(?:/[\w.-]+)*@[0-9a-f]{40}", s["uses"]), s["uses"]


def test_keepalive_permisos_a_nivel_de_job():
    wf = load("keepalive.yml")
    assert wf["permissions"] == {}
    # REQUISITO CAMBIADO (AT-10): la reactivación va en su propio job; cada uno lleva solo el permiso que usa.
    assert set(wf["jobs"]) == {"keepalive", "reactivar"}
    assert wf["jobs"]["keepalive"]["permissions"] == {"contents": "write"}
    assert wf["jobs"]["reactivar"]["permissions"] == {"actions": "write"}
    run = step(wf, "keepalive", "Commit de actividad si hace >30 días del último")
    assert run["env"]["BRANCH"] == "${{ github.event.repository.default_branch }}"
    assert 'git push origin "HEAD:refs/heads/${BRANCH}"' in run["run"]


def test_ci_ejecuta_ruff_pytest_y_actionlint():
    text = (WF / "ci.yml").read_text(encoding="utf-8")
    assert "ruff check --select F" in text and "pytest" in text and "actionlint" in text


def test_ci_tambien_corre_en_push_a_main():
    # BE-02: la mayoría de commits entran directos a main por la web; sin `push` la CI no los vigilaba.
    wf = load("ci.yml")
    triggers = wf.get("on", wf.get(True))            # PyYAML (YAML 1.1) interpreta `on` como True
    assert "pull_request" in triggers and "workflow_dispatch" in triggers
    assert triggers["push"]["branches"] == ["main"]


# ------------------------------------------------------------------ ejecución en bash con comandos falsos
def _exe(path, body):
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture()
def sandbox(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    log = tmp_path / "calls.log"
    log.write_text("")
    _exe(bindir / "sleep", 'echo "sleep $*" >> "$CALLS_LOG"\n')
    return type("SB", (), {"bin": bindir, "work": work, "log": log, "tmp": tmp_path})


def bash(sb, script, env=None, cwd=None):
    e = {"PATH": "%s:%s" % (sb.bin, os.environ["PATH"]), "CALLS_LOG": str(sb.log), "HOME": str(sb.tmp),
         "GITHUB_REPOSITORY": "usuario/repo"}
    e.update(env or {})
    f = sb.tmp / "script.sh"
    f.write_text(script)
    return subprocess.run(["bash", "-e", str(f)], cwd=cwd or sb.work, env=e, capture_output=True, text=True, timeout=60)


def calls(sb):
    return sb.log.read_text().splitlines()


# ---- publish: reintentos del force-push
def _publish_script(sb):
    s = step(load("update-data.yml"), "publish", "Publish to data branch")["run"]
    return s.replace("/tmp/publish", str(sb.tmp / "publish"))   # no escribir fuera del sandbox


def _fake_git(sb, fail_first):
    _exe(sb.bin / "git", '''if [ "$1" = push ]; then
  echo "push" >> "$CALLS_LOG"
  n=$(grep -c '^push$' "$CALLS_LOG")
  if [ "$n" -le %d ]; then echo "fatal: unable to access" >&2; exit 1; fi
  exit 0
fi
exec %s "$@"
''' % (fail_first, REAL_GIT))


def _feed_files(sb):
    (sb.work / "feed").mkdir()
    (sb.work / "feed" / "data.json").write_text("{}")
    (sb.work / "feed" / "meta.json").write_text("{}")


@pytest.mark.parametrize("fail_first,rc,pushes", [(0, 0, 1), (2, 0, 3), (3, 1, 3)])
def test_publish_reintenta_el_force_push_3_veces(sandbox, fail_first, rc, pushes):
    _fake_git(sandbox, fail_first)
    _feed_files(sandbox)
    r = bash(sandbox, _publish_script(sandbox), env={"GH_TOKEN": "tok"})
    assert r.returncode == rc, r.stdout + r.stderr
    assert calls(sandbox).count("push") == pushes
    assert calls(sandbox).count("sleep 5") == min(fail_first, 2)   # no duerme tras el último intento
    if rc:
        assert "no se pudo publicar" in r.stdout
    # el commit se hizo y solo contiene los dos ficheros del feed
    out = subprocess.run([REAL_GIT, "-C", str(sandbox.tmp / "publish"), "ls-files"], capture_output=True, text=True).stdout.split()
    assert sorted(out) == ["data.json", "meta.json"]


# ---- publish: salida generated_at validada
def test_read_generated_at_valida_el_formato(sandbox):
    script = step(load("update-data.yml"), "publish", "Read generated_at")["run"]
    _feed_files(sandbox)
    out = sandbox.tmp / "gh_output"
    (sandbox.work / "feed" / "meta.json").write_text(json.dumps({"generated_at": "2026-10-06T06:30:00.123+00:00"}))
    r = bash(sandbox, script, env={"GITHUB_OUTPUT": str(out)})
    assert r.returncode == 0 and out.read_text() == "generated_at=2026-10-06T06:30:00.123+00:00\n"
    (sandbox.work / "feed" / "meta.json").write_text(json.dumps({"generated_at": "x\nevil=1"}))
    out.write_text("")
    r = bash(sandbox, script, env={"GITHUB_OUTPUT": str(out)})
    assert r.returncode != 0 and out.read_text() == ""


# ---- verify-cdn
def _verify_script():
    return step(load("update-data.yml"), "verify-cdn", "Purge jsDelivr CDN cache and verify")["run"]


DATA_BYTES = 1234


def _fake_curl_cdn(sb, mode, want="2026-10-06T06:30:00+00:00"):
    # meta.json y data.json se piden por separado: `fresh` = ambos nuevos; `meta_nuevo_data_viejo` = el borde sirve el meta nuevo
    # con el data.json antiguo (otro tamaño), el caso de BE-11.
    _exe(sb.bin / "curl", '''echo "curl $*" >> "$CALLS_LOG"
case "$*" in
  *purge.jsdelivr.net*) echo '{"status":"finished"}'; exit 0;;
  *cdn.jsdelivr.net*data.json*)
    case "%s" in
      fresh) head -c %d /dev/zero | tr '\\0' x; exit 0;;
      meta_nuevo_data_viejo) head -c 999 /dev/zero | tr '\\0' x; exit 0;;
      down) exit 22;;
      *) head -c 5 /dev/zero | tr '\\0' x; exit 0;;
    esac;;
  *cdn.jsdelivr.net*)
    case "%s" in
      fresh|meta_nuevo_data_viejo) echo '{"generated_at":"%s","data_bytes":%d}'; exit 0;;
      stale) echo '{"generated_at":"2000-01-01T00:00:00+00:00","data_bytes":1}'; exit 0;;
      down) exit 22;;
    esac;;
  */log*) exit ${HC_LOG_RC:-0};;
esac
''' % (mode, DATA_BYTES, mode, want, DATA_BYTES))


WANT = "2026-10-06T06:30:00+00:00"


def test_verify_cdn_fresco_sale_sin_dormir(sandbox):
    _fake_curl_cdn(sandbox, "fresh")
    r = bash(sandbox, _verify_script(), env={"WANT": WANT, "HC": "https://hc-ping.com/ping/abc"})
    assert r.returncode == 0 and "CDN sirve la versión nueva" in r.stdout
    assert not any(c.startswith("sleep") for c in calls(sandbox))
    assert not any("/log" in c for c in calls(sandbox))


def test_verify_cdn_comprueba_tambien_data_json(sandbox):
    _fake_curl_cdn(sandbox, "fresh")
    r = bash(sandbox, _verify_script(), env={"WANT": WANT, "HC": ""})
    assert r.returncode == 0 and "CDN sirve la versión nueva" in r.stdout
    cdn = [c for c in calls(sandbox) if "cdn.jsdelivr.net" in c]
    assert any("data.json" in c for c in cdn) and any("meta.json" in c for c in cdn)
    assert any("data.json" in c and "--compressed" in c for c in cdn)      # el tamaño real, descomprimido, como data_bytes


def test_verify_cdn_meta_nuevo_con_data_viejo_no_da_el_cdn_por_bueno(sandbox):   # BE-11
    _fake_curl_cdn(sandbox, "meta_nuevo_data_viejo")
    r = bash(sandbox, _verify_script(), env={"WANT": WANT, "HC": "https://hc-ping.com/ping/abc/"})
    assert r.returncode == 0, r.stdout + r.stderr                          # informativo: nunca falla el run
    assert "CDN sirve la versión nueva" not in r.stdout
    assert "::warning::" in r.stdout and "data.json" in r.stdout
    logs = [c for c in calls(sandbox) if "/log" in c]
    assert len(logs) == 1 and "cdn-stale" in logs[0]
    assert "/fail" not in "".join(calls(sandbox))


@pytest.mark.parametrize("mode", ["stale", "down"])
def test_verify_cdn_desfasado_avisa_pero_no_falla_y_no_duerme_tras_el_ultimo_intento(sandbox, mode):
    _fake_curl_cdn(sandbox, mode)
    r = bash(sandbox, _verify_script(), env={"WANT": WANT, "HC": "https://hc-ping.com/ping/abc/"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "::warning::jsDelivr sigue sirviendo" in r.stdout
    sleeps = [c for c in calls(sandbox) if c.startswith("sleep")]
    assert sleeps == ["sleep 20", "sleep 40", "sleep 60", "sleep 80", "sleep 100"]  # 6 intentos, 5 esperas (300 s)
    logs = [c for c in calls(sandbox) if "/log" in c]
    assert len(logs) == 1 and "https://hc-ping.com/ping/abc/log" in logs[0] and "cdn-stale" in logs[0]
    assert "/fail" not in "".join(calls(sandbox))   # informativo: nunca marca fallo


def test_verify_cdn_sin_hc_url_solo_warning(sandbox):
    _fake_curl_cdn(sandbox, "stale")
    r = bash(sandbox, _verify_script(), env={"WANT": WANT, "HC": ""})
    assert r.returncode == 0 and "::warning::" in r.stdout
    assert not any("/log" in c for c in calls(sandbox))


def test_verify_cdn_fallo_del_ping_log_no_hace_fallar(sandbox):
    _fake_curl_cdn(sandbox, "stale")
    r = bash(sandbox, _verify_script(), env={"WANT": WANT, "HC": "https://hc-ping.com/x", "HC_LOG_RC": "22"})
    assert r.returncode == 0 and "no se pudo enviar el aviso" in r.stdout


def test_verify_cdn_sin_want_no_hace_nada(sandbox):
    _fake_curl_cdn(sandbox, "stale")
    r = bash(sandbox, _verify_script(), env={"WANT": "", "HC": ""})
    assert r.returncode == 0 and calls(sandbox) == []


def test_verify_cdn_contenido_hostil_del_cdn_no_inyecta_comandos(sandbox):
    _exe(sandbox.bin / "curl", '''echo "curl $*" >> "$CALLS_LOG"
case "$*" in *cdn.jsdelivr.net*) printf '{"generated_at":"x\\\\n::add-mask::secreto"}';; *) echo ok;; esac
''')
    r = bash(sandbox, _verify_script(), env={"WANT": WANT, "HC": ""})
    assert r.returncode == 0
    assert not any(line.startswith("::add-mask") for line in r.stdout.splitlines())


# ---- heartbeat
def _hb(sb, hc, fetch, publish):
    _exe(sb.bin / "curl", 'echo "curl $*" >> "$CALLS_LOG"\n')
    script = step(load("update-data.yml"), "heartbeat", "Ping Healthchecks.io")["run"]
    return bash(sb, script, env={"HC": hc, "FETCH": fetch, "PUBLISH": publish})


def test_heartbeat_ok_y_fail(sandbox):
    r = _hb(sandbox, "https://hc-ping.com/ping/abc/", "success", "success")
    assert r.returncode == 0 and calls(sandbox)[-1].endswith("https://hc-ping.com/ping/abc")
    for f, p in (("success", "failure"), ("failure", "skipped"), ("cancelled", "skipped"), ("success", "skipped")):
        sandbox.log.write_text("")
        _hb(sandbox, "https://hc-ping.com/ping/abc", f, p)
        assert calls(sandbox)[-1].endswith("https://hc-ping.com/ping/abc/fail"), (f, p)


def test_heartbeat_sin_url_avisa(sandbox):
    r = _hb(sandbox, "", "success", "success")
    assert r.returncode == 0 and "::warning::HC_UPDATE_URL" in r.stdout and calls(sandbox) == []


# ---- CI en paralelo: tres procesos de pytest, sin perder ningún fichero ni ningún fallo
def _ci_pytest(sb, rojo="", script=None):
    """Ejecuta el paso de tests de ci.yml con un `python` falso que anota sus argumentos y falla en el grupo `rojo`. Devuelve (proceso, llamadas)."""
    _exe(sb.bin / "python", '''echo "$*" >> "$CALLS_LOG"
echo "salida de $*"
if [ -n "$ROJO" ]; then case "$*" in *"/pytest-$ROJO "*) exit 1;; esac; fi
''')
    run = script or step(load("ci.yml"), "checks", CI_STEP)["run"]
    r = bash(sb, run, env={"RUNNER_TEMP": str(sb.tmp), "ROJO": rojo, "PRIVATE_DENYLIST": "x"})
    return r, [c.split() for c in calls(sb)]


CI_STEP = "Tests (sanity-check del feed, scrape de iShares, FRED, noticias)"


def _ficheros_ejecutados(llamadas):
    """Ficheros de test que corre cada llamada: los nombrados, o todos los de tests/ menos los --ignore."""
    todos = sorted("tests/" + f.name for f in (ROOT / "tests").glob("test_*.py"))
    out = []
    for args in llamadas:
        fuera = {a.split("=", 1)[1] for a in args if a.startswith("--ignore=")}
        out += [f for f in todos if f not in fuera] if "tests" in args else [a for a in args if a.startswith("tests/")]
    return todos, sorted(out)


def test_ci_en_paralelo_corre_cada_fichero_exactamente_una_vez(sandbox):
    r, llamadas = _ci_pytest(sandbox)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(llamadas) == 3 and all(a[:4] == ["-m", "pytest", "-q", "-rs"] for a in llamadas)
    todos, corridos = _ficheros_ejecutados(llamadas)
    assert corridos == todos                                                   # ni falta ninguno, ni se repite, ni sobra un nombre que ya no exista
    assert len({a for args in llamadas for a in args if a.startswith("--basetemp=")}) == 3
    assert {ln.split("]")[0] + "]" for ln in r.stdout.splitlines()} == {"[a]", "[b]", "[resto]"}
    assert not any(a in ("-k", "-m") or a.startswith(("--deselect", "-x", "--maxfail")) for args in llamadas for a in args[2:])


@pytest.mark.parametrize("grupo", ["a", "b", "resto"])
def test_ci_en_paralelo_un_solo_grupo_en_rojo_hace_fallar_el_paso(sandbox, grupo):
    r, llamadas = _ci_pytest(sandbox, rojo=grupo)
    assert r.returncode == 1 and len(llamadas) == 3                            # y los otros dos grupos han corrido igualmente


@pytest.mark.parametrize("viejo,nuevo,rojo", [
    (" tests/test_feed_v2.py", " tests/test_feed_v2.py tests/test_ya_no_existe.py", ""),       # un nombre muerto en la lista
    ('for f in $a $b; do', 'for f in $a $b tests/test_personal_v2.py; do', ""),               # un fichero que nadie corre
    ("set -o pipefail", "true", "b"),                                                          # sin pipefail manda el código de `sed`: rojo tapado
    ('wait "$pr" || rc=1', 'wait "$pr" || true', "resto"),                                     # un grupo cuyo resultado no se mira
])
def test_control_negativo_ci_en_paralelo_detecta_ficheros_perdidos_y_fallos_tapados(sandbox, viejo, nuevo, rojo):
    script = step(load("ci.yml"), "checks", CI_STEP)["run"]
    assert viejo in script
    r, llamadas = _ci_pytest(sandbox, rojo=rojo, script=script.replace(viejo, nuevo, 1))
    todos, corridos = _ficheros_ejecutados(llamadas)
    assert corridos != todos or (rojo and r.returncode == 0)


# ---- keepalive
def _git(*a, cwd, env=None):
    e = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", **(env or {}))
    return subprocess.run([REAL_GIT, *a], cwd=cwd, capture_output=True, text=True, check=True, env=e).stdout.strip()


def _repo_with_remote(tmp, age_days, branch="main"):
    remote, work = tmp / "origin.git", tmp / "clone"
    _git("init", "-q", "--bare", "-b", branch, str(remote), cwd=tmp)
    work.mkdir()
    _git("init", "-q", "-b", branch, cwd=work)
    _git("remote", "add", "origin", str(remote), cwd=work)
    (work / "README.md").write_text("x")
    _git("add", "-A", cwd=work)
    when = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=age_days)).strftime("%Y-%m-%dT%H:%M:%S+0000")
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "viejo", cwd=work,
         env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
    _git("push", "-q", "-u", "origin", branch, cwd=work)
    return remote, work


def _keepalive_script():
    return step(load("keepalive.yml"), "keepalive", "Commit de actividad si hace >30 días del último")["run"]


@pytest.mark.parametrize("branch_env", ["main", ""])   # "" = el evento no trae default_branch
def test_keepalive_commit_si_hay_mas_de_30_dias(sandbox, branch_env):
    remote, work = _repo_with_remote(sandbox.tmp, 66)
    before = _git("rev-parse", "main", cwd=remote)
    r = bash(sandbox, _keepalive_script(), env={"BRANCH": branch_env, "GIT_CONFIG_GLOBAL": "/dev/null"}, cwd=work)
    assert r.returncode == 0, r.stdout + r.stderr
    after = _git("rev-parse", "main", cwd=remote)
    assert after != before
    assert "keepalive" in _git("log", "-1", "--format=%s", "main", cwd=remote)
    assert _git("show", "main:.github/keepalive", cwd=remote).endswith("Z")


def test_keepalive_sin_commit_si_hay_actividad_reciente(sandbox):
    remote, work = _repo_with_remote(sandbox.tmp, 3)
    before = _git("rev-parse", "main", cwd=remote)
    r = bash(sandbox, _keepalive_script(), env={"BRANCH": "main"}, cwd=work)
    assert r.returncode == 0 and "no hace falta commit" in r.stdout
    assert _git("rev-parse", "main", cwd=remote) == before


def test_keepalive_en_rama_distinta_de_main(sandbox):
    remote, work = _repo_with_remote(sandbox.tmp, 40, branch="trunk")
    before = _git("rev-parse", "trunk", cwd=remote)
    r = bash(sandbox, _keepalive_script(), env={"BRANCH": "trunk"}, cwd=work)
    assert r.returncode == 0 and _git("rev-parse", "trunk", cwd=remote) != before


def test_keepalive_con_head_desacoplado_y_sin_rama_falla_claro(sandbox):
    remote, work = _repo_with_remote(sandbox.tmp, 66)
    _git("checkout", "-q", "--detach", cwd=work)
    r = bash(sandbox, _keepalive_script(), env={"BRANCH": ""}, cwd=work)
    assert r.returncode != 0 and "no se pudo determinar la rama" in r.stdout


# ---- AT-10: reactivar TODOS los workflows desactivados por inactividad, no solo el de v1
def _reactivar(sb, workflows, script=None, rota=()):
    """Ejecuta el paso real con un `gh` falso que aplica la expresión --jq de verdad (con jq) a una respuesta como la de la API. `rota`: ids cuyo PUT falla;
    workflows=None: falla el listado."""
    datos = sb.tmp / "workflows.json"
    datos.write_text(json.dumps({"total_count": len(workflows or []), "workflows": workflows or []}))
    _exe(sb.bin / "gh", '''if [ "$2" = "-X" ]; then
  echo "PUT $4" >> "$CALLS_LOG"
  for id in $ROTA; do case "$4" in */"$id"/enable) exit 1;; esac; done
  exit 0
fi
echo "GET $*" >> "$CALLS_LOG"
if [ "$LISTA" = "falla" ]; then echo "HTTP 403" >&2; exit 1; fi
while [ "$1" != "--jq" ]; do shift; done
jq -r "$2" "$DATOS"
''')
    job = load("keepalive.yml")["jobs"]["reactivar"]
    r = bash(sb, script or job["steps"][0]["run"], env={"DATOS": str(datos), "ROTA": " ".join(map(str, rota)), "LISTA": "falla" if workflows is None else "ok"})
    return r, [c for c in calls(sb) if c.startswith("PUT")]


def _wf_api(estados):
    return [{"id": 100 + i, "name": n, "path": ".github/workflows/" + n, "state": e} for i, (n, e) in enumerate(estados)]


def _put(i):
    return "PUT repos/usuario/repo/actions/workflows/%d/enable" % i


def test_reactivar_cubre_todos_los_programados_y_respeta_lo_apagado_a_mano(sandbox):
    programados = sorted(f.name for f in WF.glob("*.yml") if "schedule" in (load(f.name).get("on") or load(f.name).get(True)))
    assert {"update-data.yml", "publish-feed-v2.yml", "personal-full.yml", "personal-nav.yml", "supabase-keepalive.yml"} <= set(programados)
    n = len(programados)
    r, puts = _reactivar(sandbox, _wf_api([(p, "disabled_inactivity") for p in programados] + [("a-mano.yml", "disabled_manually"), ("activo.yml", "active")]))
    assert r.returncode == 0, r.stdout + r.stderr
    assert puts == [_put(100 + i) for i in range(n)]                          # ni el apagado a mano (100+n) ni el activo (100+n+1)
    assert all("reactivado .github/workflows/%s " % p in r.stdout for p in programados)
    assert "--paginate" in calls(sandbox)[0]


def test_reactivar_sin_nada_que_hacer_no_toca_nada(sandbox):
    r, puts = _reactivar(sandbox, _wf_api([("update-data.yml", "active"), ("x.yml", "disabled_manually")]))
    assert r.returncode == 0 and puts == [] and "Ningún workflow desactivado" in r.stdout


def test_reactivar_un_fallo_no_impide_los_demas_y_el_job_sale_en_rojo(sandbox):
    r, puts = _reactivar(sandbox, _wf_api([("a.yml", "disabled_inactivity"), ("b.yml", "disabled_inactivity")]), rota=(100,))
    assert puts == [_put(100), _put(101)]
    assert r.returncode == 1 and "::error::no se pudo reactivar .github/workflows/a.yml" in r.stdout and "reactivado .github/workflows/b.yml" in r.stdout


def test_reactivar_si_no_puede_leer_la_lista_falla_y_no_lo_da_por_bueno(sandbox):
    r, puts = _reactivar(sandbox, None)
    assert r.returncode == 1 and puts == [] and "no se pudo leer la lista" in r.stdout and "Ningún workflow" not in r.stdout


def test_reactivar_no_depende_del_commit_ni_descarga_el_repo():
    job = load("keepalive.yml")["jobs"]["reactivar"]
    assert "needs" not in job and "if" not in job and job["timeout-minutes"] <= 5
    assert len(job["steps"]) == 1 and "uses" not in job["steps"][0]
    assert job["steps"][0]["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "gh api" not in json.dumps(load("keepalive.yml")["jobs"]["keepalive"])


@pytest.mark.parametrize("viejo,nuevo", [
    (' | select(.state == "disabled_inactivity")', ""),                                        # activaría lo apagado a mano
    ('.state == "disabled_inactivity"', '.path == ".github/workflows/update-data.yml"'),        # el comportamiento de antes: solo v1
])
def test_control_negativo_reactivar_de_mas_o_de_menos_se_detecta(sandbox, viejo, nuevo):
    script = load("keepalive.yml")["jobs"]["reactivar"]["steps"][0]["run"]
    assert viejo in script
    _r, puts = _reactivar(sandbox, _wf_api([("update-data.yml", "disabled_inactivity"), ("publish-feed-v2.yml", "disabled_inactivity"), ("m.yml", "disabled_manually")]),
                          script=script.replace(viejo, nuevo))
    assert puts != [_put(100), _put(101)]


# ---- BE-06: descarga del feed anterior sin desactivar en silencio las reglas de regresión
def _fake_curl_prev(sb, mode):
    _exe(sb.bin / "curl", '''echo "curl $*" >> "$CALLS_LOG"
out=""
while [ $# -gt 0 ]; do
  if [ "$1" = "-o" ]; then out="$2"; shift; fi
  shift
done
case "%s" in
  ok)  echo '{"indices":[{"symbol":"^GSPC"}]}' > "$out"; printf 200;;
  nf)  echo 'Not Found' > "$out"; printf 404;;
  s500) echo 'oops' > "$out"; printf 500;;
  down) exit 6;;
esac
''' % mode)


def _run_prev_step(sb, job, name, mode):
    _fake_curl_prev(sb, mode)
    genv = sb.tmp / "github_env"
    genv.write_text("")
    r = bash(sb, step(load("update-data.yml"), job, name)["run"], env={"GITHUB_ENV": str(genv)})
    prev = (sb.work / "prev.json").read_text()
    return r, prev, genv.read_text()


@pytest.mark.parametrize("job,name", [("publish", "Download previous feed"),
                                      ("fetch", "Download previous feed (for FRED fallback)")])
def test_BE06_descarga_ok_espera_feed_anterior(sandbox, job, name):
    r, prev, genv = _run_prev_step(sandbox, job, name, "ok")
    assert r.returncode == 0 and "^GSPC" in prev and "EXPECT_PREV=true" in genv
    assert "--retry-all-errors" in " ".join(calls(sandbox))     # --retry solo no cubre los fallos de conexión


@pytest.mark.parametrize("job,name", [("publish", "Download previous feed"),
                                      ("fetch", "Download previous feed (for FRED fallback)")])
def test_BE06_404_es_primer_run_legitimo(sandbox, job, name):
    r, prev, genv = _run_prev_step(sandbox, job, name, "nf")
    assert r.returncode == 0 and prev.strip() == "{}" and "EXPECT_PREV" not in genv


@pytest.mark.parametrize("mode", ["s500", "down"])
@pytest.mark.parametrize("job,name", [("publish", "Download previous feed"),
                                      ("fetch", "Download previous feed (for FRED fallback)")])
def test_BE06_cualquier_otro_fallo_no_es_primer_run(sandbox, job, name, mode):
    r, prev, genv = _run_prev_step(sandbox, job, name, mode)
    assert r.returncode == 0 and prev.strip() == "{}"           # el paso no tira el job: lo decide el sanity-check
    assert "EXPECT_PREV=true" in genv                           # ...que ya sabe que faltaba un anterior
    assert "::warning::" in r.stdout


def test_BE06_el_sanity_check_recibe_expect_prev():
    run = step(load("update-data.yml"), "publish", "Sanity-check feed")
    assert "EXPECT_PREV" in run["env"] or "EXPECT_PREV" in run["run"]
    assert "|| echo '{}'" not in (WF / "update-data.yml").read_text(encoding="utf-8")


# ------------------------------------------------------------------ BE-07: lockfile con hashes en el job con secreto
def _lock_pins():
    txt = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    blocks = re.split(r"\n(?=[A-Za-z0-9_.\-]+==)", txt.strip())
    return {re.match(r"([A-Za-z0-9_.\-]+)==", b).group(1).lower().replace("_", "-"): b for b in blocks if re.match(r"[A-Za-z0-9_.\-]+==", b)}


def test_BE07_fetch_instala_solo_lo_fijado_con_hashes():
    run = step(load("update-data.yml"), "fetch", "Install dependencies (hash-pinned)")["run"]
    assert "--require-hashes" in run and "--no-deps" in run and "-r requirements.txt" in run
    fetch_text = json.dumps(load("update-data.yml")["jobs"]["fetch"])
    assert not re.search(r"pip install(?![^\"]*--require-hashes)", fetch_text)       # ninguna otra instalación sin hashes en ese job


def test_BE07_requirements_txt_tiene_hash_en_cada_paquete_y_cubre_requirements_in():
    pins = _lock_pins()
    assert len(pins) >= 10
    for name, block in pins.items():
        assert re.search(r"--hash=sha256:[0-9a-f]{64}", block), name
    directas = [l for l in (ROOT / "requirements.in").read_text(encoding="utf-8").splitlines() if l.strip() and not l.lstrip().startswith("#")]
    assert {"yfinance", "requests", "feedparser"} <= {re.split(r"[<>=!~ ]", l)[0].lower() for l in directas}
    for l in directas:
        m = re.match(r"([A-Za-z0-9_.\-]+)>=([\d.]+),<([\d.]+)", l)
        assert m, l
        v = re.search(re.escape(m.group(1).lower()) + r"==([\d.]+)", "\n".join(b.split("\\")[0].lower() for b in pins.values()))
        assert v, m.group(1)
        t = lambda s: tuple(int(x) for x in s.split("."))        # noqa: E731
        assert t(m.group(2)) <= t(v.group(1)) < t(m.group(3)), l   # el pin respeta el rango declarado


def test_BE07_la_ci_no_mezcla_herramientas_sin_hash_con_requirements_txt():
    # con hashes en requirements.txt, pip exige hash en TODO lo que se instala en esa misma orden: las herramientas van aparte.
    run = step(load("ci.yml"), "checks", "Install dependencies")["run"]
    lineas = [l.strip() for l in run.splitlines() if l.strip().startswith("pip install")]
    con_req = [l for l in lineas if "requirements.txt" in l]
    assert con_req and all("--require-hashes" in l and "pytest" not in l and "ruff" not in l for l in con_req)


# ------------------------------------------------------------------ BE-16: herramientas de CI visibles para Dependabot y PyYAML obligatorio
def test_BE16_las_herramientas_de_ci_estan_en_requirements_dev_con_hashes():
    text = (WF / "ci.yml").read_text(encoding="utf-8")
    assert not re.search(r"pip install[^\n]*\"(pytest|ruff|PyYAML)==", text)             # nada fijado a mano dentro del workflow
    run = step(load("ci.yml"), "checks", "Install dependencies")["run"]
    assert "--require-hashes" in run and "-r requirements-dev.txt" in run
    dev = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    ini = (ROOT / "requirements-dev.in").read_text(encoding="utf-8")
    for tool in ("pytest", "ruff", "PyYAML"):
        assert re.search(r"^%s==[\d.]+" % tool, ini, re.M | re.I), tool
        assert re.search(r"^%s==[\d.]+ \\\n\s+--hash=sha256:[0-9a-f]{64}" % tool, dev, re.M | re.I), tool


def _pytest_sin_yaml(tmp_path, ci):
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "yaml.py").write_text("raise ModuleNotFoundError(\"No module named 'yaml'\", name='yaml')\n")
    env = {k: v for k, v in os.environ.items() if k != "CI"}
    env["PYTHONPATH"] = str(stub)
    if ci:
        env["CI"] = "true"
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(ROOT / "tests" / "test_workflows.py")],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_BE16_sin_pyyaml_en_ci_los_tests_de_workflows_fallan_en_vez_de_saltarse(tmp_path):
    r = _pytest_sin_yaml(tmp_path, ci=True)
    assert r.returncode != 0 and "PyYAML no está instalado en CI" in r.stdout + r.stderr


def test_BE16_sin_pyyaml_en_local_se_saltan_con_aviso(tmp_path):
    r = _pytest_sin_yaml(tmp_path, ci=False)
    assert r.returncode in (0, 5) and "skipped" in r.stdout

# ---- supabase-keepalive
SB_STEP = "Lectura a la REST API de Supabase"
SB_ENV = {"SB_URL": "https://abc.supabase.co/", "SB_KEY": "sb_publishable_xyz", "HC": ""}


def _sb_script():
    return step(load("supabase-keepalive.yml"), "ping", SB_STEP)["run"]


def test_supabase_keepalive_estructura():
    wf = load("supabase-keepalive.yml")
    cron = wf[True]["schedule"][0]["cron"].split()   # PyYAML lee la clave `on` como True
    assert cron[0] not in ("0", "00") and cron[2] == "*/3"
    assert wf["permissions"] == {"contents": "read"}
    assert wf["jobs"]["ping"]["permissions"] == {"contents": "read"}
    assert wf["concurrency"]["cancel-in-progress"] is False
    assert wf["jobs"]["ping"]["timeout-minutes"] <= 5
    env = step(wf, "ping", SB_STEP)["env"]
    assert env == {"SB_URL": "${{ secrets.SUPABASE_URL }}", "SB_KEY": "${{ secrets.SUPABASE_PUBLISHABLE_KEY }}",          # R-05: solo secretos
                   "HC": "${{ secrets.HC_SUPABASE_URL }}"}


def test_readme_documenta_supabase_keepalive_y_horario_de_healthchecks():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "HC_SUPABASE_URL", "supabase-keepalive.yml"):
        assert needle in readme
    # configuración de Healthchecks del README: modo Simple, Period de 1 día y gracia de 12 h (sin acoplarse al cron)
    assert "Period = 1 día" in readme
    assert "Grace Time = 12 horas" in readme


def _fake_curl_sb(sb, codes):
    """Cada petición a /rest/v1 devuelve el siguiente código de `codes` (el último se repite)."""
    (sb.tmp / "codes").write_text("\n".join(codes))
    _exe(sb.bin / "curl", '''echo "curl $*" >> "$CALLS_LOG"
case "$*" in
  *rest/v1*)
    n=$(grep -c '^curl .*rest/v1' "$CALLS_LOG")
    c=$(sed -n "${n}p" "%(f)s"); [ -n "$c" ] || c=$(tail -n1 "%(f)s")
    printf '%%s' "$c"; [ "$c" != 000 ] || exit 6; exit 0;;
  *) exit ${HC_RC:-0};;
esac
''' % {"f": sb.tmp / "codes"})


def _rest_calls(sb):
    return [c for c in calls(sb) if "rest/v1" in c]


@pytest.mark.parametrize("code", ["200", "401", "403"])
def test_supabase_keepalive_codigos_correctos(sandbox, code):
    _fake_curl_sb(sandbox, [code])
    r = bash(sandbox, _sb_script(), env=SB_ENV)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(_rest_calls(sandbox)) == 1 and not any(c.startswith("sleep") for c in calls(sandbox))
    call = _rest_calls(sandbox)[0]
    assert "https://abc.supabase.co/rest/v1/profiles?select=user_id&limit=1" in call
    assert "apikey: sb_publishable_xyz" in call


@pytest.mark.parametrize("code", ["000", "404", "500", "503", "521", "540", "429"])
def test_supabase_keepalive_codigos_de_fallo_reintentan_y_fallan(sandbox, code):
    _fake_curl_sb(sandbox, [code])
    r = bash(sandbox, _sb_script(), env=SB_ENV)
    assert r.returncode == 1
    assert len(_rest_calls(sandbox)) == 3
    assert [c for c in calls(sandbox) if c.startswith("sleep")] == ["sleep 15", "sleep 30"]   # sin dormir tras el último
    assert "::error::" in r.stdout


def test_supabase_keepalive_se_recupera_en_un_reintento(sandbox):
    _fake_curl_sb(sandbox, ["503", "200"])
    r = bash(sandbox, _sb_script(), env=SB_ENV)
    assert r.returncode == 0 and len(_rest_calls(sandbox)) == 2


@pytest.mark.parametrize("key", [
    "sb_secret_abc", "eyJ.service_role.x",
    "eyJhbGciOiJIUzI1NiJ9." + "eyJyb2xlIjoic2VydmljZV9yb2xlIn0" + ".firma",   # JWT {"role":"service_role"}
])
def test_supabase_keepalive_aborta_con_clave_secreta_sin_enviarla(sandbox, key):
    _fake_curl_sb(sandbox, ["200"])
    r = bash(sandbox, _sb_script(), env=dict(SB_ENV, SB_KEY=key))
    assert r.returncode == 1 and "SECRETA" in r.stdout + "SECRETA" * ("service_role" in r.stdout)
    assert _rest_calls(sandbox) == []
    assert key not in r.stdout + r.stderr


def test_supabase_keepalive_acepta_jwt_anon(sandbox):
    _fake_curl_sb(sandbox, ["200"])
    anon = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.firma"   # {"role":"anon"}
    assert bash(sandbox, _sb_script(), env=dict(SB_ENV, SB_KEY=anon)).returncode == 0


@pytest.mark.parametrize("var", ["SB_URL", "SB_KEY"])
def test_supabase_keepalive_falla_si_faltan_variables(sandbox, var):
    _fake_curl_sb(sandbox, ["200"])
    r = bash(sandbox, _sb_script(), env=dict(SB_ENV, **{var: ""}))
    assert r.returncode == 1 and "SUPABASE_URL" in r.stdout and _rest_calls(sandbox) == []


def test_supabase_keepalive_url_sin_https_aborta(sandbox):
    _fake_curl_sb(sandbox, ["200"])
    r = bash(sandbox, _sb_script(), env=dict(SB_ENV, SB_URL="http://abc.supabase.co"))
    assert r.returncode == 1 and _rest_calls(sandbox) == []


def test_supabase_keepalive_healthchecks_ok_fail_y_vacio(sandbox):
    hc = {"HC": "https://hc-ping.com/ping/abc/"}
    _fake_curl_sb(sandbox, ["200"])
    assert bash(sandbox, _sb_script(), env=dict(SB_ENV, **hc)).returncode == 0
    pings = [c for c in calls(sandbox) if "hc-ping.com" in c]
    assert len(pings) == 1 and pings[0].endswith("https://hc-ping.com/ping/abc")
    sandbox.log.write_text("")
    _fake_curl_sb(sandbox, ["500"])
    assert bash(sandbox, _sb_script(), env=dict(SB_ENV, **hc)).returncode == 1
    pings = [c for c in calls(sandbox) if "hc-ping.com" in c]
    assert len(pings) == 1 and pings[0].endswith("https://hc-ping.com/ping/abc/fail")
    sandbox.log.write_text("")
    r = bash(sandbox, _sb_script(), env=SB_ENV)   # HC vacío
    assert r.returncode == 1 and "::warning::HC_SUPABASE_URL" in r.stdout
    assert not any("hc-ping.com" in c for c in calls(sandbox))


def test_supabase_keepalive_fallo_del_ping_ok_no_hace_fallar(sandbox):
    _fake_curl_sb(sandbox, ["200"])
    r = bash(sandbox, _sb_script(), env=dict(SB_ENV, HC="https://hc-ping.com/x", HC_RC="22"))
    assert r.returncode == 0 and "no se pudo avisar" in r.stdout


def test_supabase_keepalive_no_filtra_datos_en_los_logs(sandbox):
    _fake_curl_sb(sandbox, ["500"])
    r = bash(sandbox, _sb_script(), env=dict(SB_ENV, HC="https://hc-ping.com/secreto"))
    out = r.stdout + r.stderr
    for s in ("abc.supabase.co", "sb_publishable_xyz", "hc-ping.com/secreto"):
        assert s not in out


# ====================================================================================================================================
# Feed v2: publish-feed-v2.yml (GitHub Pages con deploy-pages, sin commits a ninguna rama)
# ====================================================================================================================================
V2 = "publish-feed-v2.yml"


def _v2_triggers():
    wf = load(V2)
    return wf.get("on", wf.get(True))


def test_v2_estructura_permisos_minimos_y_dependencias():
    wf = load(V2)
    jobs = wf["jobs"]
    # REQUISITO CAMBIADO (AU01-F1, pieza 1): nuevo job `gate` (puerta de frescura, sin permisos) antes de fetch, y el heartbeat también depende de él.
    # REQUISITO CAMBIADO (ESCALA_V2, bloque 1): nuevo job `cache-site` (guarda el sitio desplegado en la caché de Actions; sin permisos, tras publish).
    assert set(jobs) == {"gate", "fetch", "publish", "verify", "heartbeat", "cache-site"}  # `personal` vive en personal-nav.yml
    assert jobs["cache-site"]["permissions"] == {} and jobs["cache-site"]["needs"] == "publish"
    assert wf["permissions"] == {}                                                       # nada por defecto
    assert jobs["gate"]["permissions"] == {} and "needs" not in jobs["gate"]
    assert jobs["fetch"]["permissions"] == {"contents": "read"} and jobs["fetch"]["needs"] == "gate"
    assert jobs["publish"]["permissions"] == {"pages": "write", "id-token": "write"}      # los dos y solo esos
    assert jobs["verify"]["permissions"] == {} and jobs["heartbeat"]["permissions"] == {}
    assert jobs["publish"]["needs"] == "fetch" and jobs["verify"]["needs"] == "publish"
    assert set(jobs["heartbeat"]["needs"]) == {"gate", "fetch", "publish"} and jobs["verify"]["continue-on-error"] is True
    assert all("verify" not in (j.get("needs") if isinstance(j.get("needs"), list) else [j.get("needs")]) for n, j in jobs.items() if n != "verify")
    assert jobs["publish"]["environment"]["name"] == "github-pages"
    assert wf["concurrency"] == {"group": "publish-feed-v2", "cancel-in-progress": False}
    assert all(isinstance(j.get("timeout-minutes"), int) and j["timeout-minutes"] <= 25 for j in jobs.values())


def test_v2_no_hace_commits_ni_pushes_a_ninguna_rama():
    text = (WF / V2).read_text(encoding="utf-8")
    assert "git push" not in text and "contents: write" not in text and "git commit" not in text
    uses = [s["uses"].split("@")[0] for j in load(V2)["jobs"].values() for s in j["steps"] if "uses" in s]
    assert "actions/deploy-pages" in uses and "actions/upload-pages-artifact" in uses


def test_v2_fetch_instala_con_hashes_y_publish_no_instala_nada_de_terceros():
    jobs = load(V2)["jobs"]
    fetch_runs = " ".join(s.get("run", "") for s in jobs["fetch"]["steps"])
    assert "pip install --require-hashes --no-deps -r requirements.txt" in fetch_runs
    for s in jobs["publish"]["steps"]:
        assert "pip " not in s.get("run", "") and "actions/setup-python" not in s.get("uses", "")
    assert "sanity_check_v2" not in json.dumps(jobs["fetch"])                             # el validador solo vive en publish
    assert "id-token" not in json.dumps(jobs["fetch"]) and "pages" not in jobs["fetch"]["permissions"]


def test_v2_el_secreto_de_fred_solo_esta_en_el_paso_que_construye_el_feed():
    jobs = load(V2)["jobs"]
    for jn, job in jobs.items():
        for s in job["steps"]:
            has = "FRED_API_KEY" in json.dumps(s.get("env", {}))
            assert has == (jn == "fetch" and s.get("name") == "Build feed v2"), (jn, s.get("name"))


def test_v2_publish_valida_antes_de_subir_y_desplegar_y_con_descarga_propia():
    jobs = load(V2)["jobs"]
    names = [s.get("name") for s in jobs["publish"]["steps"]]
    assert names.index("Download previous site (validation subset)") < names.index("Sanity-check feed v2") < names.index("Upload Pages artifact") \
        < names.index("Deploy to GitHub Pages")
    co = step(load(V2), "publish", "Check out scripts and registry only")
    assert co["with"]["persist-credentials"] is False and "scripts" in co["with"]["sparse-checkout"] and "registry.json" in co["with"]["sparse-checkout"]
    dl = step(load(V2), "publish", "Download previous site (validation subset)")["run"]
    assert "site_download.py" in dl and "--mode validate" in dl and "--github-env" in dl
    fetch_dl = step(load(V2), "fetch", "Download previous site (full)")["run"]
    assert "--mode full" in fetch_dl and "--github-env" not in fetch_dl
    san = step(load(V2), "publish", "Sanity-check feed v2")
    assert san["env"]["EXPECT_PREV"] == "${{ env.EXPECT_PREV }}" and san["env"]["SANITY_ALLOW_REGRESSION"] == "${{ inputs.allow_regression }}"
    assert "sanity_check_v2.py" in san["run"] and "--prev prev_site/v2" in san["run"] and "--registry registry.json" in san["run"]
    assert step(load(V2), "publish", "Deploy to GitHub Pages")["id"] == "deployment"


def test_v2_el_cron_esta_gobernado_por_la_variable_y_el_workflow_viejo_no_cambia():
    wf = load(V2)
    for jn in ("fetch", "heartbeat"):
        cond = wf["jobs"][jn]["if"]
        assert "FEED_V2_ENABLED" in cond and "schedule" in cond
    assert "always()" in wf["jobs"]["heartbeat"]["if"]
    t = _v2_triggers()
    # REQUISITO CAMBIADO (AU01-F1, pieza 1): nuevo input `force` (salta la puerta de frescura).
    # REQUISITO CAMBIADO (AU01-F1, pieza 4): el cron pasa a ser respaldo del disparador externo (L-V 3 franjas, fin de semana 2), siempre en :47.
    assert t["schedule"] == [{"cron": "47 7,13,17,21 * * 1-5"}, {"cron": "47 9,18 * * 0,6"}] and set(t["workflow_dispatch"]["inputs"]) == {"allow_regression", "force_all", "force"}
    old = load("update-data.yml")
    old_t = old.get("on", old.get(True))
    assert old_t["schedule"] == [{"cron": "17 6,11,15,21 * * *"}]                           # el cron viejo, intacto
    assert set(old["jobs"]) == {"fetch", "publish", "verify-cdn", "heartbeat"}


def test_v2_sale_por_https_y_no_pisa_la_rama_data():
    text = (WF / V2).read_text(encoding="utf-8")
    assert "refs/heads/data" not in text and "@data" not in text


def _url_script():
    return step(load(V2), "fetch", "Resolve published feed URL")["run"]


@pytest.mark.parametrize("override,repo,want", [
    ("", "FractalBuddy/Portfolio_Dashboard", "https://fractalbuddy.github.io/Portfolio_Dashboard/v2"),
    ("", "usuario/repo", "https://usuario.github.io/repo/v2"),
    ("https://feed.example.com/v2/", "usuario/repo", "https://feed.example.com/v2"),
])
def test_v2_url_del_sitio_publicado(sandbox, override, repo, want):
    env = sandbox.tmp / "env"
    for script in (_url_script(), step(load(V2), "publish", "Resolve published feed URL")["run"]):
        env.write_text("")
        r = bash(sandbox, script, env={"OVERRIDE": override, "GITHUB_REPOSITORY": repo, "GITHUB_ENV": str(env)})
        assert r.returncode == 0, r.stdout + r.stderr
        assert env.read_text() == "FEED_BASE=%s\n" % want


@pytest.mark.parametrize("override", ["http://feed.example.com/v2", "ftp://x/v2", "feed.example.com", "file:///etc/passwd"])
def test_v2_url_no_https_aborta(sandbox, override):
    env = sandbox.tmp / "env"
    env.write_text("")
    r = bash(sandbox, _url_script(), env={"OVERRIDE": override, "GITHUB_REPOSITORY": "u/r", "GITHUB_ENV": str(env)})
    assert r.returncode != 0 and "https://" in r.stdout and env.read_text() == ""


def test_v2_recoger_alertas(sandbox):
    script = step(load(V2), "publish", "Collect alerts")["run"]
    out, summ, tmp = sandbox.tmp / "out", sandbox.tmp / "summary", sandbox.tmp / "rt"
    tmp.mkdir()
    env = {"GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summ), "RUNNER_TEMP": str(tmp)}
    out.write_text("")
    assert bash(sandbox, script, env=env).returncode == 0 and out.read_text() == "alerts=\n"
    (tmp / "alerts.txt").write_text("429 de Yahoo | 2 simbolos con otra unidad\n::error::x")
    r = bash(sandbox, script, env=env)
    assert r.returncode == 0 and out.read_text().count("\n") == 2 and "DATOS DEGRADADOS" in r.stdout
    assert "\r" not in out.read_text()
    assert "- 429 de Yahoo" in summ.read_text()


def test_v2_leer_generated_at_valida_el_formato(sandbox):
    script = step(load(V2), "publish", "Read generated_at")["run"]
    (sandbox.work / "site" / "v2").mkdir(parents=True)
    mf = sandbox.work / "site" / "v2" / "manifest.json"
    out = sandbox.tmp / "gh_output"
    mf.write_text(json.dumps({"generated_at": "2026-10-26T12:00:00Z"}))
    assert bash(sandbox, script, env={"GITHUB_OUTPUT": str(out)}).returncode == 0 and out.read_text() == "generated_at=2026-10-26T12:00:00Z\n"
    mf.write_text(json.dumps({"generated_at": "x\nevil=1"}))
    out.write_text("")
    assert bash(sandbox, script, env={"GITHUB_OUTPUT": str(out)}).returncode != 0 and out.read_text() == ""


def _hb2(sb, hc, fetch, publish, alerts=""):
    _exe(sb.bin / "curl", 'echo "curl $*" >> "$CALLS_LOG"\n')
    script = step(load(V2), "heartbeat", "Ping Healthchecks.io")["run"]
    return bash(sb, script, env={"HC": hc, "FETCH": fetch, "PUBLISH": publish, "ALERTS": alerts})


def test_v2_heartbeat_ok_fail_y_degradado(sandbox):
    assert _hb2(sandbox, "https://hc-ping.com/ping/abc/", "success", "success").returncode == 0
    assert calls(sandbox)[-1].endswith("https://hc-ping.com/ping/abc") and "/fail" not in calls(sandbox)[-1]
    for f, p in (("success", "failure"), ("failure", "skipped"), ("cancelled", "skipped"), ("success", "skipped")):
        sandbox.log.write_text("")
        _hb2(sandbox, "https://hc-ping.com/ping/abc", f, p)
        assert calls(sandbox)[-1].endswith("https://hc-ping.com/ping/abc/fail"), (f, p)
    sandbox.log.write_text("")
    _hb2(sandbox, "https://hc-ping.com/ping/abc", "success", "success", alerts="Yahoo limitó (429)")
    assert "degraded: Yahoo limitó (429)" in calls(sandbox)[-1] and calls(sandbox)[-1].endswith("/fail")


def test_v2_heartbeat_sin_url_avisa(sandbox):
    r = _hb2(sandbox, "", "success", "success")
    assert r.returncode == 0 and "::warning::" in r.stdout and calls(sandbox) == []


def test_v2_el_heartbeat_usa_el_check_propio_si_existe_y_si_no_el_de_siempre():
    jobs = load(V2)["jobs"]
    assert jobs["heartbeat"]["steps"][0]["env"]["HC"] == "${{ secrets.HC_UPDATE_V2_URL || secrets.HC_UPDATE_URL }}"
    assert jobs["verify"]["steps"][0]["env"]["HC"] == "${{ secrets.HC_UPDATE_V2_URL || secrets.HC_UPDATE_URL }}"


def _verify2():
    return step(load(V2), "verify", "Check Pages serves the new manifest")["run"]


def _fake_curl_pages(sb, served):
    _exe(sb.bin / "curl", '''echo "curl $*" >> "$CALLS_LOG"
case "$*" in
  */log*) exit 0;;
  *manifest.json*) echo '{"generated_at":"%s"}'; exit 0;;
esac
''' % served)


def test_v2_verify_pages_fresco_sale_sin_dormir(sandbox):
    want = "2026-10-26T12:00:00Z"
    _fake_curl_pages(sandbox, want)
    r = bash(sandbox, _verify2(), env={"WANT": want, "PAGE": "https://u.github.io/r/", "HC": "https://hc-ping.com/x"})
    assert r.returncode == 0 and "Pages sirve el sitio nuevo" in r.stdout and not any(c_.startswith("sleep") for c_ in calls(sandbox))
    assert "https://u.github.io/r/v2/manifest.json?cb=" in " ".join(calls(sandbox))


def test_v2_verify_pages_desfasado_avisa_pero_no_falla_ni_duerme_tras_el_ultimo(sandbox):
    _fake_curl_pages(sandbox, "2000-01-01T00:00:00Z")
    r = bash(sandbox, _verify2(), env={"WANT": "2026-10-26T12:00:00Z", "PAGE": "https://u.github.io/r/", "HC": "https://hc-ping.com/x"})
    assert r.returncode == 0 and "::warning::Pages sigue sirviendo" in r.stdout
    assert calls(sandbox).count("sleep 20") == 1 and sum(1 for c_ in calls(sandbox) if c_.startswith("sleep")) == 5
    assert any("/log" in c_ and "pages-stale" in c_ for c_ in calls(sandbox))


def test_v2_verify_sin_datos_no_hace_nada(sandbox):
    r = bash(sandbox, _verify2(), env={"WANT": "", "PAGE": "", "HC": ""})
    assert r.returncode == 0 and calls(sandbox) == []


# ---- datos propios (Supabase): personal_v2.py, en DOS workflows: personal-nav.yml (solo NAV, cada ~30 min) y personal-full.yml (payload completo, 4 al día)
PN, PF = "personal-nav.yml", "personal-full.yml"
PN_WATCH, PN_BUILD, PN_PUBLISH = ("Read personal watch list (token, stdlib only)", "Build personal NAV payloads (third-party code, NO token)",
                                  "Publish personal NAV (token, stdlib only)")
PF_BUILD, PF_PUBLISH = "Build personal payloads (third-party code, NO token)", "Publish personal payloads (token, stdlib only)"
PN_FB_BUILD, PN_FB_PUBLISH = "Fallback - build full personal payloads (third-party code, NO token)", "Fallback - publish full personal payloads (token, stdlib only)"
PN_ENV = {"SUPABASE_URL": "${{ secrets.SUPABASE_URL }}", "SUPABASE_PUBLISHABLE_KEY": "${{ secrets.SUPABASE_PUBLISHABLE_KEY }}",          # R-05: solo secretos
          "PERSONAL_FEED_TOKEN": "${{ secrets.PERSONAL_FEED_TOKEN }}"}
PERSONAL = ((PN, "personal-nav"), (PF, "personal-full"))


def _triggers(name):
    wf = load(name)
    return wf.get("on", wf.get(True))


def test_v2_ya_no_lleva_el_job_personal_ni_toca_supabase():
    text = (WF / V2).read_text(encoding="utf-8")
    assert "personal_v2" not in text and "PERSONAL_FEED_TOKEN" not in text and "SUPABASE" not in text and "personal" not in load(V2)["jobs"]


@pytest.mark.parametrize("name,job_name", PERSONAL)
def test_personal_estructura_permisos_y_concurrencia_propia(name, job_name):
    wf = load(name)
    assert wf["permissions"] == {} and set(wf["jobs"]) == {job_name}
    job = wf["jobs"][job_name]
    assert job["permissions"] == {"contents": "read"} and "needs" not in job and job["timeout-minutes"] <= 15
    assert wf["concurrency"] == {"group": job_name, "cancel-in-progress": False}           # grupo propio, sin cancelar a medias
    assert wf["concurrency"]["group"] != load(V2)["concurrency"]["group"]
    uses = [s.get("uses", "") for s in job["steps"]]
    assert not any("upload-artifact" in u or "pages" in u for u in uses)          # el payload personal NUNCA va en un artefacto (en un repo público es descargable)
    assert "id-token" not in json.dumps(job) and "pages" not in job["permissions"] and "contents: write" not in (WF / name).read_text(encoding="utf-8")


def test_personal_nav_y_full_no_comparten_concurrencia():
    assert load(PN)["concurrency"]["group"] != load(PF)["concurrency"]["group"]            # decisión documentada: un grupo común dejaría perder runs pendientes del completo
    assert "personal-full" in (WF / PF).read_text(encoding="utf-8") and "NO comparten concurrencia" in (WF / PF).read_text(encoding="utf-8")


def test_personal_nav_cron_frecuente_en_minutos_feos_solo_laborables_y_con_dispatch():
    t = _triggers(PN)
    assert "workflow_dispatch" in t
    [entry] = t["schedule"]
    minute, hour, dom, month, dow = entry["cron"].split()
    assert (dom, month, dow) == ("*", "*", "1-5")                                  # solo lunes a viernes
    minutes = [int(m) for m in minute.split(",")]
    # REQUISITO CAMBIADO (AU01-F1, pieza 4): el cron es respaldo del disparador externo: 1 minuto y una lista de horas (antes 2 minutos y un rango de horas).
    assert len(minutes) == 1 and all(m not in (0, 15, 30, 45, 17, 47, 38) for m in minutes)         # ni a en punto ni a los minutos de los otros workflows
    hours = [int(x) for x in hour.split(",")]
    lo, hi = min(hours), max(hours)
    assert 0 <= lo < hi <= 23 and len(hours) * len(minutes) <= 40                      # tope razonable de runs al día (carga sobre iShares)
    assert 2 <= len(hours) * len(minutes) <= 4 and lo < 12 <= hi                      # respaldo: 2-4 franjas, mañana y tarde
    assert load("update-data.yml").get("on", load("update-data.yml").get(True))["schedule"] == [{"cron": "17 6,11,15,21 * * *"}]


def test_personal_full_cron_de_1_a_4_veces_al_dia_lejos_de_los_runs_de_nav():
    t = _triggers(PF)
    assert "workflow_dispatch" in t
    [entry] = t["schedule"]
    minute, hour, dom, month, dow = entry["cron"].split()
    hours = [int(h) for h in hour.split(",")]
    assert 1 <= len(hours) <= 4 and (dom, month, dow) == ("*", "*", "*") and minute.isdigit()
    nav_minutes = [int(m) for m in _triggers(PN)["schedule"][0]["cron"].split()[0].split(",")]
    assert all(abs(int(minute) - m) >= 10 for m in nav_minutes) and int(minute) not in (0, 17, 30, 47)         # margen para que un run completo (~2 min) no coincida con uno de NAV


@pytest.mark.parametrize("name,job_name", PERSONAL)
def test_personal_esta_gobernado_por_feed_v2_enabled_como_el_resto(name, job_name):
    cond = load(name)["jobs"][job_name]["if"]
    assert "FEED_V2_ENABLED" in cond and "schedule" in cond


def test_personal_nav_el_token_solo_en_los_pasos_de_biblioteca_estandar():
    job = load(PN)["jobs"]["personal-nav"]
    by = {s["name"]: s for s in job["steps"]}
    watch, build, publish, fb_build, fb_pub = by[PN_WATCH], by[PN_BUILD], by[PN_PUBLISH], by[PN_FB_BUILD], by[PN_FB_PUBLISH]
    for s in (watch, publish, fb_pub):
        assert all(s["env"][k] == v for k, v in PN_ENV.items())
        assert s["run"].startswith("python3 -S scripts/personal_v2.py ")                  # sin site-packages: ningún paquete de terceros puede cargarse
    assert set(publish["env"]) == set(PN_ENV) | {"PERSONAL_NAV_FALLBACK_FULL"} and publish["env"]["PERSONAL_NAV_FALLBACK_FULL"] == "${{ vars.PERSONAL_NAV_FALLBACK_FULL }}"
    assert "env" not in build and build["run"].startswith("python scripts/personal_v2.py build --nav-only") and "env" not in fb_build
    assert "--nav-only" in watch["run"] and "--nav-only" in publish["run"] and "--nav-only" not in fb_pub["run"]
    names = [s["name"] for s in job["steps"]]
    assert names.index(watch["name"]) < names.index("Install dependencies (hash-pinned)") < names.index(build["name"]) < names.index(publish["name"]) < names.index(fb_build["name"])
    for s in job["steps"]:
        if s["name"] not in (PN_WATCH, PN_PUBLISH, PN_FB_PUBLISH, "Heartbeat (optional)"):
            assert "PERSONAL_FEED_TOKEN" not in json.dumps(s) and "SUPABASE" not in json.dumps(s), s["name"]
    text = (WF / PN).read_text(encoding="utf-8")
    assert text.count("secrets.PERSONAL_FEED_TOKEN") == 3 and text.count("secrets.SUPABASE_PUBLISHABLE_KEY") == 3 and "vars.SUPABASE" not in text
    assert "service_role" not in text and "sb_secret" not in text


def test_personal_nav_fallback_completo_solo_con_la_salida_explicita_y_apagado_por_defecto():
    job = load(PN)["jobs"]["personal-nav"]
    by = {s["name"]: s for s in job["steps"]}
    assert by[PN_PUBLISH]["id"] == "publish"
    for n in (PN_FB_BUILD, PN_FB_PUBLISH):
        assert by[n]["if"] == "${{ steps.publish.outputs.fallback_full == 'true' }}"
    assert "--nav-only" not in by[PN_FB_BUILD]["run"] and "registry.json" in by[PN_FB_BUILD]["run"]
    assert "workflow_dispatch" in _triggers(PN) and "inputs" not in (_triggers(PN)["workflow_dispatch"] or {})            # nada de activar el fallback a mano por accidente


def test_personal_full_el_token_solo_en_los_pasos_de_biblioteca_estandar():
    job = load(PF)["jobs"]["personal-full"]
    by = {s["name"]: s for s in job["steps"]}
    watch, build, publish = by[PN_WATCH], by[PF_BUILD], by[PF_PUBLISH]
    for s in (watch, publish):
        assert s["env"] == PN_ENV and s["run"].startswith("python3 -S scripts/personal_v2.py ")
    assert "env" not in build and build["run"].startswith("python scripts/personal_v2.py build ") and "--nav-only" not in json.dumps(job)
    assert "--github-output" in watch["run"] and "--registry registry.json" in build["run"]
    text = (WF / PF).read_text(encoding="utf-8")
    assert text.count("secrets.PERSONAL_FEED_TOKEN") == 2 and "service_role" not in text and "sb_secret" not in text


@pytest.mark.parametrize("name,job_name,steps", [
    (PN, "personal-nav", ["Install dependencies (hash-pinned)", PN_BUILD, PN_PUBLISH]),
    (PF, "personal-full", ["Install dependencies (hash-pinned)", PF_BUILD, PF_PUBLISH])])
def test_personal_sale_pronto_si_no_hay_nada_que_refrescar(name, job_name, steps):
    job = load(name)["jobs"][job_name]
    watch = next(s for s in job["steps"] if s["name"] == PN_WATCH)
    assert watch["id"] == "watch" and "--github-output" in watch["run"]
    gated = [s["name"] for s in job["steps"] if s.get("if") == "${{ steps.watch.outputs.work == 'true' }}"]
    assert gated == steps          # sin fondos: ni se instala ni se construye ni se publica
    assert "--require-hashes --no-deps -r requirements.txt" in next(s for s in job["steps"] if s["name"] == "Install dependencies (hash-pinned)")["run"]


@pytest.mark.parametrize("name,job_name", PERSONAL)
def test_personal_las_acciones_van_fijadas_por_sha(name, job_name):
    for s in load(name)["jobs"][job_name]["steps"]:
        if "uses" in s:
            assert re.fullmatch(r"[\w.\-]+/[\w.\-]+(?:/[\w.\-]+)*@[0-9a-f]{40}", s["uses"]), s["uses"]       # subruta admitida (sombra F1)


def test_personal_los_pasos_con_token_importan_solo_biblioteca_estandar():
    code = ("import sys; sys.path.insert(0, %r); import personal_v2; "
            "bad = [m for m in ('requests', 'yfinance', 'feedparser', 'pandas', 'fetch_market_data', 'feed_v2') if m in sys.modules]; "
            "assert not bad, bad" % str(ROOT / "scripts"))
    r = subprocess.run([sys.executable, "-S", "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_v2_el_readme_documenta_la_activacion_los_secretos_y_los_riesgos():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    wf = (WF / V2).read_text(encoding="utf-8") + (WF / PN).read_text(encoding="utf-8") + (WF / PF).read_text(encoding="utf-8") + (WF / "nav-probe.yml").read_text(encoding="utf-8")
    # cada secreto/variable que usan el workflow v2 y personal-nav está en el README
    for name in set(re.findall(r"(?:secrets|vars)\.([A-Z][A-Z0-9_]+)", wf)):
        assert name in readme, name
    for frag in ("Settings → Pages → Source: GitHub Actions", "FEED_V2_ENABLED", "allow_regression", "docs/CONTRATO_FEED_V2.md", "BE-09", "recrear el repositorio",
                 "Términos de uso", "no escala a un servicio abierto", "sb_secret_", "service_role", "ningún commit a ninguna rama"):
        assert frag in readme, frag
    assert (ROOT / "docs" / "CONTRATO_FEED_V2.md").is_file() and "registry.json" in readme


# ---- secreto de Healthchecks: limpieza y formato estricto (heartbeat v1/v2, verify-cdn, verify de Pages y keepalive de Supabase)
HC_OK = "https://hc-ping.com/0123abcd-45ef-6789-abcd-0123456789ab"
HC_MARK = "TOPSECRET9f3a"
# (secreto tal como llega, URL que debe quedar): espacios, tabuladores, \r, \n, comillas o acentos graves envolventes
HC_LIMPIOS = [
    (HC_OK, HC_OK), (HC_OK + "/", HC_OK), ("  " + HC_OK + "  ", HC_OK), ("\t" + HC_OK + "\t", HC_OK), (HC_OK + "\r\n", HC_OK),
    ("\r\n" + HC_OK + "\n", HC_OK), ('"' + HC_OK + '"', HC_OK), ("'" + HC_OK + "'", HC_OK), ("`" + HC_OK + "`", HC_OK),
    (' \t"' + HC_OK + '"\r\n', HC_OK), ("`'" + HC_OK + "'`\n", HC_OK), ('"' + HC_OK, HC_OK), (HC_OK + "'", HC_OK),
    ("https://hc-ping.com/ping-key/mi_check", "https://hc-ping.com/ping-key/mi_check"),
]
HC_HOSTILES = [
    "http://hc-ping.com/" + HC_MARK, "https://hc-ping.com.evil.com/" + HC_MARK, "https://evil.com/hc-ping.com/" + HC_MARK,
    "https://hc-ping.com/", "https://hc-ping.com", "hc-ping.com/" + HC_MARK, "https://hc-ping.com/" + HC_MARK + " --output /tmp/x",
    "https://hc-ping.com/" + HC_MARK + "\nhttps://evil.example/x", "https://hc-ping.com/" + HC_MARK + "\r\nX-Evil: 1",
    "https://hc-ping.com/" + HC_MARK + ";touch pwned", "https://hc-ping.com/" + HC_MARK + "$(touch pwned)", "https://hc-ping.com/`touch pwned`" + HC_MARK,
    "https://hc-ping.com/" + HC_MARK + "?x=1", "https://hc-ping.com/" + HC_MARK + "#f", "https://user@hc-ping.com/" + HC_MARK,
    "https://hc-ping.com/a@evil.com/" + HC_MARK, "-o /tmp/x " + HC_MARK, "--config " + HC_MARK, HC_MARK, "https://hc-ping.com/á" + HC_MARK,
    '"https://hc-ping.com/' + HC_MARK + ' "x"', "'" + "https://hc-ping.com/a b" + HC_MARK + "'", "https://hc-ping.com//" + HC_MARK,
    "ftp://hc-ping.com/" + HC_MARK, "https://HC-PING.COM/" + HC_MARK, "https://hc-ping.com/" + HC_MARK + "/../..",
]


def _hc_calls(sb):
    return [c_ for c_ in calls(sb) if "hc-ping.com" in c_ or HC_MARK in c_ or "evil" in c_]


def _hc_scripts():
    """(nombre, script, entorno base, ¿es el heartbeat?, función que prepara el curl falso). Los verify no tocan Healthchecks si todo va bien: su curl
    falso sirve un sitio desfasado para que intenten el ping informativo."""
    return [
        ("v1-heartbeat", step(load("update-data.yml"), "heartbeat", "Ping Healthchecks.io")["run"], {"FETCH": "success", "PUBLISH": "failure"}, "hb"),
        ("v2-heartbeat", step(load(V2), "heartbeat", "Ping Healthchecks.io")["run"], {"FETCH": "success", "PUBLISH": "failure", "ALERTS": ""}, "hb"),
        ("v1-verify-cdn", _verify_script(), {"WANT": WANT}, "cdn"),
        ("v2-verify", _verify2(), {"WANT": "2026-10-26T12:00:00Z", "PAGE": "https://u.github.io/r/"}, "pages"),
        ("supabase", _sb_script(), dict(SB_ENV), "sb"),
    ]


def _arm(sb, kind):
    if kind == "hb":
        _exe(sb.bin / "curl", 'echo "curl $*" >> "$CALLS_LOG"\n')
    elif kind == "cdn":
        _fake_curl_cdn(sb, "stale")
    elif kind == "pages":
        _fake_curl_pages(sb, "2000-01-01T00:00:00Z")
    else:
        _fake_curl_sb(sb, ["503"])


@pytest.mark.parametrize("raw,clean", HC_LIMPIOS)
@pytest.mark.parametrize("which", range(5))
def test_hc_el_secreto_se_limpia_y_se_usa_la_url_limpia(sandbox, which, raw, clean):
    name, script, env, kind = _hc_scripts()[which]
    _arm(sandbox, kind)
    r = bash(sandbox, script, env=dict(env, HC=raw))
    hc = _hc_calls(sandbox)
    assert hc, (name, r.stdout, r.stderr)
    base = clean.rstrip("/")
    for c_ in hc:
        assert c_.split()[-1] in (base, base + "/fail", base + "/log"), (name, c_)
    assert "no tiene el formato" not in r.stdout


@pytest.mark.parametrize("raw", HC_HOSTILES)
@pytest.mark.parametrize("which", range(5))
def test_hc_un_secreto_hostil_avisa_sin_el_valor_sale_con_0_y_no_llama_a_curl_con_el(sandbox, which, raw):
    name, script, env, kind = _hc_scripts()[which]
    _arm(sandbox, kind)
    r = bash(sandbox, script, env=dict(env, HC=raw))
    assert "::warning::" in r.stdout and "hc-ping.com" in r.stdout, (name, r.stdout)
    assert HC_MARK not in r.stdout + r.stderr and "evil" not in r.stdout + r.stderr, name     # el valor nunca se escribe en el log
    assert _hc_calls(sandbox) == [], (name, calls(sandbox))                                    # ni una llamada a curl con él
    assert not (sandbox.work / "pwned").exists()
    if kind in ("hb", "cdn", "pages"):
        assert r.returncode == 0, (name, r.stdout, r.stderr)
    # el keepalive de Supabase termina con 1 si Supabase no responde (aquí a propósito): lo que cuenta es que HC no se use
    assert not any(c_.endswith("/fail") for c_ in calls(sandbox))


@pytest.mark.parametrize("which", range(2))
def test_hc_secreto_hostil_en_el_heartbeat_no_cambia_el_resultado_del_run(sandbox, which):
    """Sale con 0 también cuando el run falló (FETCH/PUBLISH en fallo): un secreto roto no convierte el heartbeat en otro fallo."""
    name, script, env, kind = _hc_scripts()[which]
    _arm(sandbox, kind)
    r = bash(sandbox, script, env=dict(env, HC="https://hc-ping.com.evil.com/x"))
    assert r.returncode == 0 and calls(sandbox) == [] and "::warning::" in r.stdout


def test_hc_solo_espacios_cuenta_como_vacio(sandbox):
    for name, script, env, kind in _hc_scripts():
        _arm(sandbox, kind)
        sandbox.log.write_text("")
        r = bash(sandbox, script, env=dict(env, HC=" \t\r\n "))
        assert _hc_calls(sandbox) == [], name
        if kind == "hb":
            assert r.returncode == 0 and "::warning::" in r.stdout
