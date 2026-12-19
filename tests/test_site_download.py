"""Feed v2: descarga del sitio publicado anteriormente (BE-06, fail-closed). Servidor HTTP local; ninguna petición real."""
import email.utils
import gzip
import hashlib
import json
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import feed_v2_common as c
import site_download as sd
from v2_world import gen

REAL_SLEEP = time.sleep          # el fixture autouse de abajo anula time.sleep (global): las pruebas con hilos usan este


class Site:
    """Sirve una carpeta en 127.0.0.1 con fallos inyectables: `rules` = {ruta: función(petición_n) -> None | (código, cuerpo)}."""
    def __init__(self, root):
        self.root, self.rules, self.hits, self.lock = root, {}, {}, threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rel = self.path.split("?", 1)[0].lstrip("/")
                rel = __import__("urllib.parse").parse.unquote(rel)
                with outer.lock:
                    outer.hits[rel] = outer.hits.get(rel, 0) + 1
                    n = outer.hits[rel]
                rule = outer.rules.get(rel)
                forced = rule(n) if rule else None
                if forced:
                    code, body = forced[0], forced[1]
                    self.send_response(code)
                    for k, v in (forced[2] if len(forced) > 2 else {}).items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                p = os.path.join(outer.root, *rel.split("/"))
                if ".." in rel or not os.path.isfile(p):
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = open(p, "rb").read()
                if "gzip" in self.headers.get("Accept-Encoding", ""):
                    data = gzip.compress(data)
                    self.send_response(200)
                    self.send_header("Content-Encoding", "gzip")
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=lambda: self.srv.serve_forever(poll_interval=0.01), daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture(scope="module")
def _published(tmp_path_factory):
    from v2_world import install_world
    mp = pytest.MonkeyPatch()
    try:
        install_world(mp)
        out, _ = gen(tmp_path_factory.mktemp("pub"), "pub")
    finally:
        mp.undo()
    return out / "v2"


@pytest.fixture()
def served(_published):
    s = Site(str(_published))
    yield s, _published
    s.close()


@pytest.fixture(autouse=True)
def _sin_esperas(monkeypatch):
    monkeypatch.setattr(sd.time, "sleep", lambda s: None)


def dl(s, tmp_path, mode="full", name="dest"):
    return sd.download(s.url, str(tmp_path / name), mode, workers=4, today=date(2026, 10, 26), sleep=lambda x: None)


def listing(d):
    return sorted(os.path.relpath(os.path.join(r, n), d).replace(os.sep, "/") for r, _, ns in os.walk(d) for n in ns)


# ------------------------------------------------------------------ camino feliz
def test_modo_full_baja_todo_y_verifica(served, tmp_path):
    s, pub = served
    state, n, size = dl(s, tmp_path)
    # REQUISITO CAMBIADO (MANIFEST_ESCALA): «full» baja todo lo que lista manifest.json (formato 1) más él mismo; los manifiestos de formato 2
    # (manifest-root.json, s/<SYM>/manifest.json) no están listados y no se bajan: el generador los rehace en cada run.
    v2 = {"manifest_root", "manifest_shard", "crypto_hist_shard"}          # IMPL2: el trozo del grupo crypto/h tampoco se lista ni se baja
    want = [r for r in listing(pub) if c.classify_path(r)[0] not in v2]
    assert len(want) < len(listing(pub))                                                # el sitio publicado SÍ lleva formato 2
    assert state == "ok" and listing(tmp_path / "dest") == want and n == len(want)
    for rel in want:
        assert (tmp_path / "dest" / rel).read_bytes() == (pub / rel).read_bytes()
    assert size == sum(os.path.getsize(pub / r) for r in want)


def test_modo_validate_solo_manifest_latest_y_dos_ultimos_anos(served, tmp_path):
    s, pub = served
    assert dl(s, tmp_path, "validate")[0] == "ok"
    got = listing(tmp_path / "dest")
    assert "manifest.json" in got and "s/AAPL/latest.json" in got and "s/AAPL/d/2026.json" in got and "s/AAPL/d/2025.json" in got
    assert "s/AAPL/d/2024.json" not in got and "index.json" not in got and "s/AAPL/i.json" not in got and "macro.json" not in got


def test_simbolos_especiales_se_piden_codificados(served, tmp_path):
    s, _ = served
    dl(s, tmp_path)
    assert s.hits["s/^GSPC/latest.json"] == 1 and s.hits["s/EURUSD=X/latest.json"] == 1


def test_las_peticiones_llevan_gzip_y_salto_de_cache(served, tmp_path):
    s, _ = served
    seen = []
    orig = sd.urllib.request.urlopen
    sd.urllib.request.urlopen = lambda req, timeout=None: (seen.append(req), orig(req, timeout=timeout))[1]
    try:
        dl(s, tmp_path, "validate")
    finally:
        sd.urllib.request.urlopen = orig
    assert all("cb=" in r.full_url and r.get_header("Accept-encoding") == "gzip" for r in seen)


# ------------------------------------------------------------------ BE-06: 404 es primer run; lo demás NO
def test_404_en_el_manifest_es_primer_run_legitimo(tmp_path):
    s = Site(str(tmp_path / "vacio"))
    try:
        assert sd.download(s.url, str(tmp_path / "d"), "full", sleep=lambda x: None)[0] == "first_run"
        assert not (tmp_path / "d").exists()
    finally:
        s.close()


@pytest.mark.parametrize("code", [500, 502, 503, 403, 401, 429])
def test_otros_codigos_en_el_manifest_no_son_primer_run(served, tmp_path, code):
    s, _ = served
    s.rules["manifest.json"] = lambda n: (code, b"")
    with pytest.raises(sd.DownloadError):
        dl(s, tmp_path)
    assert s.hits["manifest.json"] == (sd.TRIES if code in sd.RETRY_CODES else 1)


def test_fallo_transitorio_se_reintenta(served, tmp_path):
    s, _ = served
    s.rules["manifest.json"] = lambda n: (503, b"") if n <= 2 else None
    s.rules["s/AAPL/latest.json"] = lambda n: (500, b"") if n == 1 else None
    assert dl(s, tmp_path)[0] == "ok" and s.hits["manifest.json"] == 3


def test_red_caida_es_error_no_primer_run(tmp_path):
    srv = Site(str(tmp_path))
    url = srv.url
    srv.close()
    with pytest.raises(sd.DownloadError):
        sd.download(url, str(tmp_path / "d"), "full", sleep=lambda x: None)


@pytest.mark.parametrize("body", [b"", b"no es json", b"[]", b'{"schema":2}', b'{"schema":2,"files":{}}', b'{"schema":1,"files":{"a":1}}',
                                  b'{"schema":2,"files":{"../x":{"bytes":1,"sha256":"' + b"0" * 64 + b'"}}}',
                                  b'{"schema":2,"files":{"manifest.json":{"bytes":1,"sha256":"' + b"0" * 64 + b'"}}}',
                                  b'{"schema":2,"files":{"index.json":{"bytes":-1,"sha256":"' + b"0" * 64 + b'"}}}',
                                  b'{"schema":2,"files":{"index.json":{"bytes":1,"sha256":"corto"}}}',
                                  b'{"schema":2,"files":{"index.json":{"bytes":NaN,"sha256":"' + b"0" * 64 + b'"}}}'])
def test_manifest_invalido_es_error(served, tmp_path, body):
    s, _ = served
    s.rules["manifest.json"] = lambda n: (200, body)
    with pytest.raises(sd.DownloadError):
        dl(s, tmp_path)


def test_fichero_listado_que_da_404_es_error(served, tmp_path):
    s, _ = served
    s.rules["s/AAPL/d/2024.json"] = lambda n: (404, b"")
    with pytest.raises(sd.DownloadError) as e:
        dl(s, tmp_path)
    assert "404" in str(e.value) and "inconsistente" in str(e.value)


def test_contenido_distinto_del_manifest_es_error_tras_un_reintento(served, tmp_path):
    s, pub = served
    s.rules["s/AAPL/latest.json"] = lambda n: (200, b'{"price":1}')
    with pytest.raises(sd.DownloadError) as e:
        dl(s, tmp_path)
    assert "no coincide" in str(e.value) and s.hits["s/AAPL/latest.json"] == 2


def test_cdn_con_version_vieja_una_vez_se_recupera(served, tmp_path):
    s, pub = served
    good = (pub / "s/AAPL/latest.json").read_bytes()
    s.rules["s/AAPL/latest.json"] = lambda n: (200, b'{"viejo":1}') if n == 1 else (200, good)
    assert dl(s, tmp_path)[0] == "ok"


def test_mismo_tamano_distinto_contenido_se_detecta_por_sha(served, tmp_path):
    s, pub = served
    good = (pub / "s/AAPL/latest.json").read_bytes()
    s.rules["s/AAPL/latest.json"] = lambda n: (200, good.replace(b"AAPL", b"XXXX", 1))
    with pytest.raises(sd.DownloadError):
        dl(s, tmp_path)


def test_respuesta_demasiado_grande_se_corta(served, tmp_path):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (200, b"x" * (c.MAX_BYTES["latest"] + 10))
    with pytest.raises(sd.DownloadError):
        dl(s, tmp_path)


def test_bomba_gzip_se_corta(served, tmp_path):
    s, _ = served
    class H2(BaseHTTPRequestHandler):
        pass
    bomb = gzip.compress(b"0" * (c.MAX_BYTES["manifest"] * 20))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), type("B", (BaseHTTPRequestHandler,), {
        "log_message": lambda self, *a: None,
        "do_GET": lambda self: (self.send_response(200), self.send_header("Content-Encoding", "gzip"),
                                self.send_header("Content-Length", str(len(bomb))), self.end_headers(), self.wfile.write(bomb))}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(sd.DownloadError):
            sd.download("http://127.0.0.1:%d" % srv.server_address[1], str(tmp_path / "d"), "full", sleep=lambda x: None)
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ URL base
@pytest.mark.parametrize("url", ["http://example.com/v2", "ftp://x/v2", "https://", "https://u:p@example.com/v2", "https://example.com/v2?x=1",
                                 "https://example.com/v2#f", "file:///etc", "", "example.com"])
def test_url_base_invalida(url):
    with pytest.raises(sd.DownloadError):
        sd.download(url, "/nonexistent/x", sleep=lambda x: None)


# ------------------------------------------------------------------ CLI y GITHUB_ENV
def test_cli_escribe_expect_prev(served, tmp_path, monkeypatch, capsys):
    s, _ = served
    env = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ENV", str(env))
    assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d"), "--mode", "validate", "--github-env"]) == 0
    assert env.read_text() == "EXPECT_PREV=true\n"
    empty = Site(str(tmp_path / "nada"))
    try:
        assert sd.main(["--base-url", empty.url, "--dest", str(tmp_path / "d2"), "--github-env"]) == 0
    finally:
        empty.close()
    assert env.read_text() == "EXPECT_PREV=true\nEXPECT_PREV=false\n"
    assert "primer run" in capsys.readouterr().out


def test_cli_error_sale_con_1_y_no_escribe_expect_prev(served, tmp_path, monkeypatch, capsys):
    s, _ = served
    s.rules["manifest.json"] = lambda n: (500, b"")
    env = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ENV", str(env))
    assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d"), "--github-env"]) == 1
    out = capsys.readouterr().out
    assert "::error::" in out and "no se publica a ciegas" in out.lower() and not env.exists()


def test_el_manifest_descargado_alimenta_al_validador(served, tmp_path):
    """Integración: lo que baja el modo validate es suficiente para que sanity_check_v2 compare."""
    import sanity_check_v2 as sc
    s, pub = served
    dl(s, tmp_path, "validate")
    from v2_world import REG
    errs, _ = sc.check_site(str(pub), REG, str(tmp_path / "dest"), today=date(2026, 10, 26), expect_prev=True)
    assert errs == []
    assert hashlib.sha256((tmp_path / "dest" / "manifest.json").read_bytes()).hexdigest() == hashlib.sha256((pub / "manifest.json").read_bytes()).hexdigest()
    json.loads((tmp_path / "dest" / "manifest.json").read_text())


# ------------------------------------------------------------------ 429/503: Retry-After y espera exponencial con aleatoriedad
@pytest.mark.parametrize("value,want", [("5", 5), ("0", 0), ("  7 ", 7), ("120", 120), ("9999", sd.RETRY_AFTER_MAX), ("99999999999999999999", sd.RETRY_AFTER_MAX)])
def test_retry_after_en_segundos(value, want):
    assert sd.parse_retry_after(value) == want


def test_retry_after_fecha_http():
    now = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
    assert sd.parse_retry_after(email.utils.format_datetime(now + timedelta(seconds=30), usegmt=True), now=now) == 30
    assert sd.parse_retry_after(email.utils.format_datetime(now - timedelta(seconds=30), usegmt=True), now=now) == 0            # fecha pasada
    assert sd.parse_retry_after(email.utils.format_datetime(now + timedelta(hours=5), usegmt=True), now=now) == sd.RETRY_AFTER_MAX


@pytest.mark.parametrize("value", [None, "", "abc", "-5", "1.5", "nan", "inf", "1e3", "Wed, 99 Foo 2026 99:99:99 GMT", "５"])
def test_retry_after_ilegible_se_ignora(value):
    assert sd.parse_retry_after(value) is None


@pytest.mark.parametrize("code", [429, 503])
def test_retry_after_en_segundos_se_respeta(served, code):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (code, b"", {"Retry-After": "7"}) if n == 1 else None
    waits = []
    assert sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], waits.append)
    assert len(waits) == 1 and waits[0] >= 7


def test_retry_after_fecha_http_se_respeta(served):
    s, _ = served
    when = email.utils.formatdate(time.time() + 30, usegmt=True)
    s.rules["s/AAPL/latest.json"] = lambda n: (429, b"", {"Retry-After": when}) if n == 1 else None
    waits = []
    sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], waits.append)
    assert 25 <= waits[0] <= sd.RETRY_AFTER_MAX


def test_retry_after_enorme_se_topa(served):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (429, b"", {"Retry-After": "100000"}) if n == 1 else None
    waits = []
    sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], waits.append)
    assert waits == [sd.RETRY_AFTER_MAX]


def test_espera_exponencial_con_aleatoriedad(served, monkeypatch):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (500, b"") if n <= 3 else None
    out = {}
    for name, r in (("min", 0.0), ("max", 1.0)):
        monkeypatch.setattr(sd.random, "random", lambda r=r: r)
        out[name] = []
        s.hits.clear()
        sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], out[name].append)
    assert out["min"] == [sd.BACKOFF * 2 ** i * 0.5 for i in range(3)]
    assert out["max"] == [sd.BACKOFF * 2 ** i * 1.5 for i in range(3)]


def test_429_sin_retry_after_espera_mas_que_un_fallo_normal(served, monkeypatch):
    s, _ = served
    monkeypatch.setattr(sd.random, "random", lambda: 0.5)
    s.rules["s/AAPL/latest.json"] = lambda n: (429, b"") if n <= 2 else None
    waits = []
    sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], waits.append)
    assert waits == [sd.RATE_BACKOFF * 2 ** i for i in range(2)] and sd.RATE_BACKOFF > sd.BACKOFF


def test_la_espera_nunca_pasa_del_tope(monkeypatch):
    monkeypatch.setattr(sd.random, "random", lambda: 1.0)
    assert max(sd.backoff_delay(i, ra, rl) for i in range(20) for ra in (None, 0, 50, sd.RETRY_AFTER_MAX) for rl in (False, True)) <= sd.RETRY_AFTER_MAX


# ------------------------------------------------------------------ freno global y concurrencia adaptativa
class FakeTime:
    """Reloj y sueño virtuales: sleep() avanza el reloj; ninguna prueba espera de verdad."""
    def __init__(self):
        self.t, self.sleeps, self.lock = 1000.0, [], threading.Lock()

    def now(self):
        with self.lock:
            return self.t

    def sleep(self, s):
        with self.lock:
            self.sleeps.append(s)
            self.t += s


def thr_(workers=8, **kw):
    ft = FakeTime()
    return sd.Throttle(workers, clock=ft.now, sleep=ft.sleep, **kw), ft


def test_throttle_empieza_en_los_hilos_pedidos_y_baja_a_la_mitad_con_minimo_2():
    thr, ft = thr_(8)
    assert thr.limit == 8
    seen = []
    for _ in range(4):
        t = thr.acquire()
        thr.release(t, ok=False)
        thr.rate_limited(t, 1)
        ft.sleep(1)
        seen.append(thr.limit)
    assert seen == [4, 2, 2, 2] and sd.MIN_WORKERS == 2


def test_throttle_con_menos_de_2_hilos_no_sube_el_minimo():
    thr, _ = thr_(1)
    t = thr.acquire()
    thr.release(t, ok=False)
    thr.rate_limited(t, 1)
    assert thr.limit == 1


def test_una_rafaga_de_429_de_peticiones_simultaneas_baja_una_sola_vez():
    thr, _ = thr_(8)
    ts = [thr.acquire() for _ in range(8)]
    for t in ts:
        thr.release(t, ok=False)
        thr.rate_limited(t, 1)
    assert thr.limit == 4


def test_sube_despacio_sin_pasar_de_los_hilos_pedidos():
    thr, ft = thr_(8)
    t = thr.acquire()
    thr.release(t, ok=False)
    thr.rate_limited(t, 1)
    ft.sleep(1)
    assert thr.limit == 4
    seen = []
    for _ in range(sd.GROW_EVERY * 6):
        thr.release(thr.acquire(), ok=True)
        seen.append(thr.limit)
    assert seen[sd.GROW_EVERY - 2] == 4 and seen[sd.GROW_EVERY - 1] == 5          # +1 cada GROW_EVERY éxitos, no antes
    assert max(seen) == 8 and seen[-1] == 8                                       # nunca por encima de lo pedido


def test_un_429_reinicia_la_racha_de_exitos():
    thr, ft = thr_(8)
    t = thr.acquire()
    thr.release(t, ok=False)
    thr.rate_limited(t, 1)
    ft.sleep(1)
    for _ in range(sd.GROW_EVERY - 1):
        thr.release(thr.acquire(), ok=True)
    t = thr.acquire()
    thr.release(t, ok=False)
    thr.rate_limited(t, 1)
    ft.sleep(1)
    thr.release(thr.acquire(), ok=True)
    assert thr.limit == 2                                                          # 8 -> 4 -> 2 y la racha casi completa se perdió


def test_el_freno_es_global_todos_los_hilos_esperan():
    thr, ft = thr_(8)
    t = thr.acquire()
    thr.release(t, ok=False)
    thr.rate_limited(t, 30)
    arrived, waited = threading.Barrier(4, timeout=10), []

    def sleep(s):
        # el reloj solo avanza cuando LOS 4 hilos han llegado a esperar: si alguno pudiera saltarse la pausa, no se completaría la barrera
        waited.append(s)
        if arrived.wait() == 0:
            ft.sleep(s)
        else:
            REAL_SLEEP(0.05)
    thr._sleep = sleep
    out = []
    ths = [threading.Thread(target=lambda: out.append(thr.acquire())) for _ in range(4)]
    [th.start() for th in ths]
    [th.join(15) for th in ths]
    assert len(out) == 4 and len(waited) == 4 and all(28 <= w <= 30 for w in waited)


def test_con_pausa_ya_pasada_no_se_espera():
    thr, ft = thr_(8)
    t = thr.acquire()
    thr.release(t, ok=False)
    thr.rate_limited(t, 30)
    ft.sleep(31)
    n = len(ft.sleeps)
    thr.acquire()
    assert len(ft.sleeps) == n


def test_la_pausa_solo_se_alarga_nunca_se_acorta():
    thr, ft = thr_(8)
    t = thr.acquire()
    thr.rate_limited(t, 60)
    thr.rate_limited(t, 5)
    thr.release(t, ok=False)
    thr.acquire()
    assert ft.sleeps == [60]


def test_nunca_hay_mas_peticiones_a_la_vez_que_el_limite():
    thr = sd.Throttle(3)
    state = {"now": 0, "max": 0}
    lock = threading.Lock()

    def work():
        for _ in range(10):
            t = thr.acquire()
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            REAL_SLEEP(0.002)
            with lock:
                state["now"] -= 1
            thr.release(t, ok=True)
    ths = [threading.Thread(target=work) for _ in range(12)]
    [th.start() for th in ths]
    [th.join(30) for th in ths]
    assert state["max"] == 3


def test_integracion_un_429_frena_y_reduce_hilos_y_el_sitio_se_baja_completo(served, tmp_path):
    s, pub = served
    s.rules["s/AAPL/latest.json"] = lambda n: (429, b"", {"Retry-After": "20"}) if n == 1 else None
    s.rules["s/EURUSD=X/latest.json"] = lambda n: (429, b"") if n == 1 else None
    cl = sd.Client(workers=8, sleep=lambda x: None)
    state, n, size = sd.download(s.url, str(tmp_path / "d"), "full", today=date(2026, 10, 26), client=cl)
    assert state == "ok" and cl.throttle.limit < 8 and cl.stats()["rate_limited"] == 2
    assert cl.stats()["pause_s"] >= 20


def test_503_con_retry_after_pausa_a_todos_pero_no_recorta_hilos(served):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (503, b"", {"Retry-After": "9"}) if n == 1 else None
    cl = sd.Client(8, sleep=lambda x: None)
    sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], client=cl)
    st = cl.stats()
    assert st["pause_s"] >= 9 and st["workers_final"] == 8 and st["rate_limited"] == 0


@pytest.mark.parametrize("rule", [(503, b""), (500, b"")])
def test_fallos_sin_limite_de_peticiones_no_pausan_a_los_demas(served, rule):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: rule if n == 1 else None
    cl = sd.Client(8, sleep=lambda x: None)
    sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], client=cl)
    st = cl.stats()
    assert st["pause_s"] == 0 and st["workers_final"] == 8 and st["retries"] == 1


# ------------------------------------------------------------------ más reintentos y presupuesto de tiempo (BE-06 se mantiene)
def test_seis_intentos_por_defecto_y_el_sexto_cuenta(served):
    s, _ = served
    assert sd.TRIES == 6
    s.rules["s/AAPL/latest.json"] = lambda n: (500, b"") if n < sd.TRIES else None
    assert sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], lambda x: None) and s.hits["s/AAPL/latest.json"] == sd.TRIES


def test_agotados_los_intentos_error_claro(served):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (500, b"")
    with pytest.raises(sd.DownloadError) as e:
        sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], lambda x: None)
    assert "tras %d intentos" % sd.TRIES in str(e.value) and s.hits["s/AAPL/latest.json"] == sd.TRIES


def test_presupuesto_por_fichero_agotado_es_error_claro_y_no_sigue_pidiendo(served):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (429, b"", {"Retry-After": "60"})
    cl = sd.Client(1, sleep=lambda x: None, file_budget=100)
    with pytest.raises(sd.DownloadError) as e:
        sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], client=cl)
    assert "presupuesto de tiempo por fichero" in str(e.value) and "s/AAPL/latest.json" in str(e.value)
    assert s.hits["s/AAPL/latest.json"] == 2                                  # 1.º intento + espera 60 + 2.º intento; otra espera de 60 pasaría de 100 s


def test_presupuesto_total_agotado_es_error_claro(served):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (429, b"", {"Retry-After": "60"})
    cl = sd.Client(1, sleep=lambda x: None, file_budget=10_000, total_budget=100)
    with pytest.raises(sd.DownloadError) as e:
        sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], client=cl)
    assert "presupuesto total" in str(e.value) and s.hits["s/AAPL/latest.json"] == 2


def test_el_presupuesto_total_es_de_toda_la_descarga_no_de_cada_fichero(served, tmp_path):
    s, _ = served
    for rel in ("s/AAPL/latest.json", "s/^GSPC/latest.json", "s/GC=F/latest.json"):
        s.rules[rel] = lambda n: (429, b"", {"Retry-After": "40"}) if n == 1 else None          # cada uno por separado cabe; entre todos no
    cl = sd.Client(1, sleep=lambda x: None, total_budget=60)
    with pytest.raises(sd.DownloadError) as e:
        sd.download(s.url, str(tmp_path / "d"), "full", today=date(2026, 10, 26), client=cl)
    assert "presupuesto total" in str(e.value)


def test_con_presupuesto_de_sobra_el_mismo_escenario_baja_el_sitio(served, tmp_path):
    s, _ = served
    for rel in ("s/AAPL/latest.json", "s/^GSPC/latest.json", "s/GC=F/latest.json"):
        s.rules[rel] = lambda n: (429, b"", {"Retry-After": "40"}) if n == 1 else None
    cl = sd.Client(1, sleep=lambda x: None, total_budget=600)
    assert sd.download(s.url, str(tmp_path / "d"), "full", today=date(2026, 10, 26), client=cl)[0] == "ok"


def test_presupuestos_por_defecto_caben_en_el_job_fetch():
    # fetch tiene timeout-minutes: 25 y el run puede usar 17 min (V2_HARD_BUDGET_SECONDS): la descarga no puede pasar de ~6 min
    assert sd.TOTAL_BUDGET <= 6 * 60 and sd.FILE_BUDGET > sd.RETRY_AFTER_MAX


def test_aborto_los_hilos_en_espera_salen_con_error():
    thr, _ = thr_(2)
    thr.abort("otro fichero ya falló")
    with pytest.raises(sd.DownloadError) as e:
        thr.acquire()
    assert "otro fichero ya falló" in str(e.value)


def test_un_fallo_en_la_descarga_aborta_el_freno(served, tmp_path):
    s, _ = served
    s.rules["s/AAPL/d/2024.json"] = lambda n: (404, b"")
    cl = sd.Client(4, sleep=lambda x: None)
    with pytest.raises(sd.DownloadError):
        sd.download(s.url, str(tmp_path / "d"), "full", today=date(2026, 10, 26), client=cl)
    with pytest.raises(sd.DownloadError):
        cl.throttle.acquire()


def test_cli_presupuesto_agotado_sale_con_1_y_no_publica(served, tmp_path, monkeypatch, capsys):
    s, _ = served
    s.rules["manifest.json"] = lambda n: (429, b"", {"Retry-After": "60"})
    env = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ENV", str(env))
    rc = sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d"), "--github-env", "--budget", "100"], sleep=lambda x: None)
    out = capsys.readouterr().out
    assert rc == 1 and "::error::" in out and "presupuesto" in out and "no se publica a ciegas" in out.lower() and not env.exists()


def test_con_el_presupuesto_total_gastado_un_fichero_nuevo_ni_se_pide(served):
    s, _ = served
    cl = sd.Client(1, sleep=lambda x: None, total_budget=50)
    cl.sleep(60)                                                   # otros hilos ya gastaron el presupuesto
    with pytest.raises(sd.DownloadError) as e:
        sd.http_get(s.url, "s/AAPL/latest.json", c.MAX_BYTES["latest"], client=cl)
    assert "presupuesto total" in str(e.value) and "s/AAPL/latest.json" not in s.hits


# ------------------------------------------------------------------ no volver a bajar lo que ya está en dest y coincide con el manifiesto
V2 = {"manifest_root", "manifest_shard", "crypto_hist_shard"}        # IMPL2: + trozo del grupo crypto/h


def _want(pub):
    return [r for r in listing(pub) if c.classify_path(r)[0] not in V2]


def _prefill(pub, dest, rels):
    for rel in rels:
        if rel != "manifest.json":
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            (dest / rel).write_bytes((pub / rel).read_bytes())


def test_un_dest_ya_completo_solo_pide_el_manifest(served, tmp_path):
    s, pub = served
    want = _want(pub)
    _prefill(pub, tmp_path / "dest", want)
    cl = sd.Client(4, sleep=lambda x: None)
    state, n, size = sd.download(s.url, str(tmp_path / "dest"), "full", today=date(2026, 10, 26), client=cl)
    assert state == "ok" and n == len(want) and size == sum(os.path.getsize(pub / r) for r in want)
    assert s.hits == {"manifest.json": 1} and cl.stats()["reused"] == len(want) - 1 and cl.stats()["requests"] == 1


def test_el_manifest_se_baja_siempre_aunque_este_en_dest(served, tmp_path):
    s, pub = served
    (tmp_path / "dest").mkdir()
    (tmp_path / "dest" / "manifest.json").write_bytes(b"viejo")
    dl(s, tmp_path)
    assert (tmp_path / "dest" / "manifest.json").read_bytes() == (pub / "manifest.json").read_bytes()


@pytest.mark.parametrize("damage", ["otro_contenido_mismo_tamano", "mas_corto", "mas_largo", "vacio"])
def test_un_fichero_presente_que_no_coincide_se_vuelve_a_bajar(served, tmp_path, damage):
    s, pub = served
    rel = "s/AAPL/d/2024.json"
    good = (pub / rel).read_bytes()
    bad = {"otro_contenido_mismo_tamano": good.replace(b"1", b"2", 1) if b"1" in good else b"x" * len(good), "mas_corto": good[:-1], "mas_largo": good + b" ", "vacio": b""}[damage]
    assert bad != good
    (tmp_path / "dest" / "s/AAPL/d").mkdir(parents=True)
    (tmp_path / "dest" / rel).write_bytes(bad)
    dl(s, tmp_path)
    assert s.hits[rel] == 1 and (tmp_path / "dest" / rel).read_bytes() == good


def test_la_reutilizacion_no_se_fia_del_servidor_pero_si_de_la_verificacion(served, tmp_path):
    """Presente y válido: no se pide (aunque el servidor ahora sirviera basura). Presente y NO válido + servidor con basura: error."""
    s, pub = served
    rel = "s/AAPL/latest.json"
    _prefill(pub, tmp_path / "dest", [rel])
    s.rules[rel] = lambda n: (200, b'{"basura":1}')
    assert dl(s, tmp_path)[0] == "ok" and rel not in s.hits
    (tmp_path / "dest" / rel).write_bytes(b"corrupto")
    with pytest.raises(sd.DownloadError):
        dl(s, tmp_path)


def test_un_enlace_simbolico_en_dest_no_se_reutiliza_ni_se_sigue(served, tmp_path):
    s, pub = served
    rel = "s/AAPL/latest.json"
    good = (pub / rel).read_bytes()
    # contenido válido detrás de un enlace cuya RUTA mide exactamente lo que el manifiesto dice del fichero (lstat da el tamaño de la ruta del
    # enlace): solo la comprobación de «fichero normal» lo distingue de uno bueno
    extra, parts = len(good) - len(str(tmp_path)), []
    assert extra >= 2
    while extra:
        seg = min(extra, 101)
        if extra - seg == 1:
            seg -= 1
        parts.append("x" * (seg - 1))
        extra -= seg
    outside = tmp_path.joinpath(*parts)
    assert len(str(outside)) == len(good)
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(good)
    (tmp_path / "dest" / "s/AAPL").mkdir(parents=True)
    os.symlink(outside, tmp_path / "dest" / rel)
    dl(s, tmp_path)
    p = tmp_path / "dest" / rel
    assert s.hits[rel] == 1 and not p.is_symlink() and p.read_bytes() == good
    assert outside.read_bytes() == good


def test_reintento_de_un_run_a_medias_no_repite_lo_ya_bajado(served, tmp_path):
    s, pub = served
    s.rules["s/AAPL/d/2024.json"] = lambda n: (404, b"")
    with pytest.raises(sd.DownloadError):
        sd.download(s.url, str(tmp_path / "dest"), "full", workers=1, today=date(2026, 10, 26), sleep=lambda x: None)
    first = dict(s.hits)
    s.rules.clear()
    assert dl(s, tmp_path)[0] == "ok"
    assert s.hits["manifest.json"] == 2 and s.hits["s/AAPL/d/2024.json"] == 2          # el manifiesto siempre; el que falló, otra vez
    assert all(n == 1 for rel, n in s.hits.items() if rel not in ("manifest.json", "s/AAPL/d/2024.json")), s.hits   # el resto, UNA sola vez entre los dos runs
    assert set(s.hits) == set(_want(pub)) and first


# ------------------------------------------------------------------ contadores en el log
def _line(out):
    ls = [x for x in out.splitlines() if x.startswith("descarga:")]
    assert len(ls) == 1, out
    return dict(kv.split("=", 1) for kv in ls[0][len("descarga:"):].split())


def test_el_log_lleva_los_contadores_y_cuadran_con_el_servidor(served, tmp_path, capsys):
    s, _ = served
    s.rules["s/AAPL/latest.json"] = lambda n: (429, b"", {"Retry-After": "20"}) if n == 1 else None
    s.rules["s/GC=F/latest.json"] = lambda n: (500, b"") if n == 1 else None
    assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d"), "--workers", "8"], sleep=lambda x: None) == 0
    out = capsys.readouterr().out
    kv = _line(out)
    assert int(kv["peticiones"]) == sum(s.hits.values()) and int(kv["reintentos"]) == 2 and int(kv["http429"]) == 1
    assert float(kv["pausa_global_s"]) >= 20 and float(kv["espera_hilos_s"]) >= 20 and kv["reutilizados"] == "0"
    assert kv["hilos_inicio"] == "8" and 2 <= int(kv["hilos_min"]) < 8 and int(kv["hilos_min"]) <= int(kv["hilos_final"]) <= 8 and float(kv["segundos"]) >= 0
    assert "::warning::" in out and "429" in out                  # con 429 hay aviso: no hay margen


def test_sin_429_el_log_lo_dice(served, tmp_path, capsys):
    s, _ = served
    assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d")]) == 0
    out = capsys.readouterr().out
    kv = _line(out)
    assert kv["http429"] == "0" and (kv["hilos_inicio"], kv["hilos_min"], kv["hilos_final"]) == ("8", "8", "8") and "::warning::" not in out


def test_los_contadores_tambien_salen_cuando_la_descarga_falla(served, tmp_path, capsys):
    s, _ = served
    s.rules["s/AAPL/d/2024.json"] = lambda n: (404, b"")
    assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d")], sleep=lambda x: None) == 1
    out = capsys.readouterr().out
    assert "::error::" in out and int(_line(out)["peticiones"]) > 1


def test_los_reutilizados_salen_en_el_log(served, tmp_path, capsys):
    s, pub = served
    _prefill(pub, tmp_path / "d", _want(pub))
    assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d")]) == 0
    kv = _line(capsys.readouterr().out)
    assert kv["peticiones"] == "1" and int(kv["reutilizados"]) == len(_want(pub)) - 1


def test_el_primer_run_no_imprime_contadores(tmp_path, capsys):
    s = Site(str(tmp_path / "vacio"))
    try:
        assert sd.main(["--base-url", s.url, "--dest", str(tmp_path / "d")]) == 0
    finally:
        s.close()
    assert "descarga:" not in capsys.readouterr().out
