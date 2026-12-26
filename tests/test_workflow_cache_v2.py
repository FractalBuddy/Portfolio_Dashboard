"""ESCALA_V2, bloque 1: pasos de la caché del sitio anterior en publish-feed-v2.yml (restauración en `fetch`, job `cache-site`). Solo estructura del YAML
y ejecución local del script que parte el sitio; lo que no se puede probar sin Actions real va en auditorias/FIXES_ESCALA_V2.md."""
import copy
import json

from test_workflows import load, step

V2 = "publish-feed-v2.yml"
CACHE_SHA = "55cc8345863c7cc4c66a329aec7e433d2d1c52a9"
RESTORES = ("Restore previous site cache (live)", "Restore previous site cache (closed years)")
DL = "Download previous site (full)"
DL_BEFORE = 'python3 scripts/site_download.py --base-url "$FEED_BASE" --dest prev_site/v2 --mode full'
CACHE_ARGS = ' --cache-dir "$RUNNER_TEMP/site-cache/live/v2" --cache-dir "$RUNNER_TEMP/site-cache/closed/v2"'
OFF = "${{ vars.FEED_USE_CACHE != 'false' }}"


def fetch_sin_cache_sitio(job):
    """El job `fetch` sin lo añadido en ESCALA_V2 (los 2 pasos de restauración, los --cache-dir y FEED_USE_CACHE de la descarga). Lo usan las huellas
    de tests/test_deploy_reintento.py y tests/test_fetch_fase1.py: quitando esto, el job tiene que ser idéntico al de antes."""
    job = copy.deepcopy(job)
    assert sum(1 for s in job["steps"] if s.get("name") in RESTORES) == 2
    job["steps"] = [s for s in job["steps"] if s.get("name") not in RESTORES]
    dl = next(s for s in job["steps"] if s.get("name") == DL)
    assert dl["run"] == DL_BEFORE + CACHE_ARGS and dl["env"].pop("FEED_USE_CACHE") == "${{ vars.FEED_USE_CACHE }}"
    dl["run"] = DL_BEFORE
    # REQUISITO CAMBIADO (FIXES_SPLITS_AUTO): el generador recibe allow_regression, para soltar un símbolo retenido por un salto.
    assert next(s for s in job["steps"] if s.get("name") == "Build feed v2")["env"].pop("SANITY_ALLOW_REGRESSION") == "${{ inputs.allow_regression }}"
    return job


def test_fetch_restaura_las_dos_partes_antes_de_bajar_y_nunca_guarda():
    wf = load(V2)
    steps = wf["jobs"]["fetch"]["steps"]
    names = [s.get("name") for s in steps]
    i_live, i_closed, i_dl, i_build = names.index(RESTORES[0]), names.index(RESTORES[1]), names.index(DL), names.index("Build feed v2")
    assert i_live < i_closed < i_dl < i_build
    for i, part in ((i_live, "live"), (i_closed, "closed")):
        s = steps[i]
        assert s["uses"] == "actions/cache/restore@%s" % CACHE_SHA
        assert s["if"] == OFF and s["continue-on-error"] is True and s["timeout-minutes"] <= 3
        assert s["with"]["path"] == "${{ runner.temp }}/site-cache/%s" % part
        assert s["with"]["restore-keys"] == "feed2-site-%s-v1-" % part
        assert "env" not in s and "secrets" not in json.dumps(s)
    dl = steps[i_dl]
    assert dl["env"]["FEED_USE_CACHE"] == "${{ vars.FEED_USE_CACHE }}" and "secrets" not in json.dumps(dl)
    assert dl["run"].endswith(CACHE_ARGS)
    # fetch (que ejecuta código de terceros) no escribe en la caché del sitio: solo cache-site, tras un despliegue correcto
    assert not any("site-cache" in json.dumps(s) and "cache/save" in s.get("uses", "") for s in steps)
    assert "site-cache" not in json.dumps(step(wf, "fetch", "Upload site artifact"))      # la caché no entra en el artefacto publicado


def test_publish_no_usa_la_cache_del_sitio():
    wf = load(V2)
    assert "site-cache" not in json.dumps(wf["jobs"]["publish"]) and "FEED_USE_CACHE" not in json.dumps(wf["jobs"]["publish"])
    dl = step(wf, "publish", "Download previous site (validation subset)")["run"]
    assert "--cache-dir" not in dl


def test_cache_site_solo_tras_publicar_bien_sin_permisos_ni_secretos():
    wf = load(V2)
    job = wf["jobs"]["cache-site"]
    assert job["needs"] == "publish" and job["permissions"] == {} and job["continue-on-error"] is True and job["timeout-minutes"] <= 10
    assert job["if"] == "${{ !cancelled() && needs.publish.result == 'success' && vars.FEED_USE_CACHE != 'false' }}"
    assert "secrets." not in json.dumps(job) and "id-token" not in json.dumps(job) and "pip " not in json.dumps(job)
    names = [s.get("name") for s in job["steps"]]
    assert names == ["Check out scripts only", "Download site artifact", "Split site for the cache", "Save previous site cache (live)",
                     "Save previous site cache (closed years)"]
    co, art, split, live, closed = job["steps"]
    assert co["with"]["persist-credentials"] is False and co["with"]["sparse-checkout"].split() == ["scripts"]
    assert art["with"] == step(wf, "publish", "Download site artifact")["with"]                 # el MISMO artefacto que publish validó y desplegó
    assert art["uses"] == step(wf, "publish", "Download site artifact")["uses"]
    assert split["id"] == "split" and split["run"].startswith("python3 -S scripts/site_cache.py prepare --site site/v2 ")
    for s, part in ((live, "live"), (closed, "closed")):
        assert s["uses"] == "actions/cache/save@%s" % CACHE_SHA and s["timeout-minutes"] <= 3
        assert s["with"]["path"] == step(wf, "fetch", RESTORES[0 if part == "live" else 1])["with"]["path"]   # misma ruta = misma versión de caché
        assert "steps.split.outputs.ok == 'true'" in s["if"]
    assert live["with"]["key"] == "feed2-site-live-v1-${{ github.run_id }}-${{ github.run_attempt }}"
    assert closed["with"]["key"] == "${{ steps.split.outputs.closed_key }}" and "closed_any == 'true'" in closed["if"]


def test_cache_site_no_cambia_nada_de_lo_publicado_ni_del_heartbeat():
    wf = load(V2)
    for jn, j in wf["jobs"].items():
        needs = j.get("needs") if isinstance(j.get("needs"), list) else [j.get("needs")]
        assert "cache-site" not in needs, jn                                                  # nadie espera a la caché
    assert "cache-site" not in json.dumps(wf["jobs"]["heartbeat"])


def test_quitando_lo_nuevo_el_job_fetch_es_el_de_antes():
    import hashlib
    from test_deploy_reintento import UNCHANGED
    job = fetch_sin_cache_sitio(load(V2)["jobs"]["fetch"])
    assert hashlib.sha256(json.dumps(job, sort_keys=True).encode()).hexdigest() == UNCHANGED["fetch"]


def test_control_negativo_la_huella_detecta_otro_cambio_en_fetch():
    import hashlib
    import pytest
    from test_deploy_reintento import UNCHANGED
    job = load(V2)["jobs"]["fetch"]
    job["timeout-minutes"] = 26
    assert hashlib.sha256(json.dumps(fetch_sin_cache_sitio(job), sort_keys=True).encode()).hexdigest() != UNCHANGED["fetch"]
    bad = copy.deepcopy(load(V2)["jobs"]["fetch"])
    next(s for s in bad["steps"] if s.get("name") == DL)["run"] += " --cache-mode use"
    with pytest.raises(AssertionError):
        fetch_sin_cache_sitio(bad)
