#!/usr/bin/env python3
"""
Descarga por HTTP el sitio v2 publicado anteriormente en GitHub Pages (histórico incremental y reglas de regresión).

    python3 scripts/site_download.py --base-url https://usuario.github.io/repo/v2 --dest prev_site/v2 --mode full|validate [--github-env]

Solo biblioteca estándar: lo ejecutan tanto el job `fetch` (modo `full`: todo el sitio, para reconstruir un sitio completo con los años
cerrados) como el job `publish` (modo `validate`: manifest + latest.json + diario de los dos últimos años; el job de publicación no confía en
lo que le pase `fetch`).

FAIL-CLOSED (BE-06): la ÚNICA situación que se trata como «primer run» es un 404 en manifest.json. Cualquier otro fallo (red, 5xx tras reintentos,
JSON inválido, un fichero listado que da 404, tamaño o sha256 distintos de los del manifiesto) termina con código 1 y NO se publica a ciegas.

RITMO (no saturar GitHub Pages): empieza con 8 hilos; un 429 (o un 503 con Retry-After) en cualquier hilo pausa a TODOS hasta pasada la espera (Retry-After en
segundos o fecha HTTP, tope 120 s; sin él, exponencial con aleatoriedad), y un 429 baja los hilos a la mitad (mínimo 2); sin 429 vuelve a subir de uno en uno.
6 intentos por fichero, con presupuesto de tiempo por fichero (240 s) y por descarga (360 s, --budget): agotado es un error claro (BE-06, no se publica). Un
fichero que ya está en --dest con la longitud y el sha256 del manifiesto no se vuelve a bajar. Al final imprime los contadores (línea `descarga: ...`).

Con --github-env escribe `EXPECT_PREV=true|false` en $GITHUB_ENV para que el validador sepa si debe exigir un sitio anterior.

Variable de entorno FEED_V2_INITIALIZED (la variable de repo del mismo nombre, que el dueño pone a `true` cuando confirma que el sitio está completo): con
ella a `true`, un 404 en manifest.json ya NO es «primer run» sino un fallo (código 1, no se publica). Sin ella (o con otro valor) todo igual que antes.
"""
import argparse
import gzip
import email.utils
import hashlib
import io
import json
import os
import random
import stat
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import feed_v2_common as c

USER_AGENT = "portfolio-feed-v2-ci/1.0 (+https://github.com)"
TRIES = 6
BACKOFF = 1.5             # base de la espera exponencial entre reintentos de un fallo normal (s)
RATE_BACKOFF = 5.0        # idem para 429/503 (límite de peticiones): los limitadores de Pages se miden en decenas de segundos, no en décimas
BACKOFF_MAX = 60.0
RETRY_AFTER_MAX = 120.0   # tope de lo que obedecemos de Retry-After (s): un servidor no puede dejarnos esperando horas
TIMEOUT = 30
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
FILE_BUDGET = 240         # s: tiempo máximo (peticiones + esperas) de UN fichero; debe caber al menos una espera de Retry-After máxima más un intento
TOTAL_BUDGET = 360        # s: tiempo máximo de TODA la descarga (el job fetch tiene 25 min y el run usa hasta 17: la descarga no puede comerse el resto)
DEFAULT_WORKERS = 8       # hilos con los que empieza la descarga (y el máximo al que vuelve a subir)
MIN_WORKERS = 2           # la concurrencia adaptativa nunca baja de aquí (salvo que se pidan menos hilos)
GROW_EVERY = 25           # peticiones correctas seguidas (sin ningún 429) para subir UN hilo
RETRY_CODES = {408, 425, 429, 500, 502, 503, 504}


class NotFound(Exception):
    pass


class DownloadError(Exception):
    pass


def _check_base(url):
    p = urllib.parse.urlsplit(url)
    host = p.hostname or ""
    if p.scheme != "https" and not (p.scheme == "http" and host in LOOPBACK):
        raise DownloadError("la URL base debe ser https://")
    if not host or p.username or p.password or p.query or p.fragment:
        raise DownloadError("URL base inválida")
    return url.rstrip("/")


def _read_limited(resp, limit):
    raw = resp.read(limit + 1)
    if len(raw) > limit:
        raise DownloadError("respuesta demasiado grande")
    if resp.headers.get("Content-Encoding", "").lower() == "gzip":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as g:
            data = g.read(limit + 1)
        if len(data) > limit:
            raise DownloadError("respuesta descomprimida demasiado grande")
        return data
    return raw


class Throttle:
    """Freno global compartido por todos los hilos: pausa común y concurrencia adaptativa.

    * Un 429 (o un 503 con Retry-After) en cualquier hilo fija `pause_until`: NINGÚN hilo empieza una petición hasta que pase. La pausa solo se alarga.
    * Un 429 baja el límite de peticiones simultáneas a la mitad (mínimo MIN_WORKERS); una ráfaga de 429 de peticiones que ya estaban en vuelo cuenta una vez.
    * Tras GROW_EVERY peticiones correctas seguidas sin 429 sube UN hilo, hasta los pedidos al empezar.
    """
    def __init__(self, workers=DEFAULT_WORKERS, clock=None, sleep=None):
        self.max = max(1, workers)
        self.limit = self.start = self.min_limit = self.max
        self.floor = min(MIN_WORKERS, self.max)
        self._clock, self._sleep = clock or time.monotonic, sleep or time.sleep
        self._cond = threading.Condition()
        self.active = self.streak = 0
        self.pause_until = self.last_cut = float("-inf")
        self.rate_limited_n = self.pauses = 0
        self.aborted = None
        self.pause_s = self.wait_s = 0.0

    def acquire(self):
        """Espera a que pase la pausa global y a que haya hueco bajo el límite; devuelve el instante en que empieza la petición."""
        while True:
            with self._cond:
                if self.aborted:
                    raise DownloadError("descarga abortada: %s" % self.aborted)
                rem = self.pause_until - self._clock()
                if rem <= 0:
                    if self.active < self.limit:
                        self.active += 1
                        return self._clock()
                    self._cond.wait(0.25)
                    continue
                self.wait_s += rem
            self._sleep(rem)

    def abort(self, why):
        """Otro hilo ya falló: los que estén esperando (pausa o hueco) o vayan a empezar una petición salen con error en vez de seguir pidiendo."""
        with self._cond:
            self.aborted = self.aborted or why
            self._cond.notify_all()

    def release(self, started, ok):
        with self._cond:
            self.active -= 1
            if ok:
                self.streak += 1
                if self.streak >= GROW_EVERY and self.limit < self.max:
                    self.limit += 1
                    self.streak = 0
            self._cond.notify_all()

    def pause(self, wait):
        with self._cond:
            now = self._clock()
            if now + wait > self.pause_until:
                self.pause_s += now + wait - max(self.pause_until, now)
                self.pause_until = now + wait
                self.pauses += 1

    def rate_limited(self, started, wait):
        """Un 429 en una petición que empezó en `started`: pausa global de `wait` s y, si es la primera tras el último recorte, la mitad de hilos."""
        with self._cond:
            self.rate_limited_n += 1
            self.streak = 0
            if started > self.last_cut:
                self.limit = max(self.floor, self.limit // 2)
                self.min_limit = min(self.min_limit, self.limit)
                self.last_cut = self._clock()
        self.pause(wait)


class Client:
    """Estado compartido de una descarga: el freno global y los contadores. Con `sleep` inyectado (pruebas) el reloj es virtual: cada sueño avanza el reloj."""
    def __init__(self, workers=DEFAULT_WORKERS, sleep=None, total_budget=TOTAL_BUDGET, file_budget=FILE_BUDGET):
        self._skew, self._lock, self._sleep = 0.0, threading.Lock(), sleep
        self.requests = self.retries = self.reused = 0
        self.backoff_s = 0.0
        self.total_budget, self.file_budget = total_budget, file_budget
        self.throttle = Throttle(workers, clock=self.now, sleep=self.sleep)
        self.started = self.now()

    def check_budget(self, rel, file_started, delay, attempts, last):
        """Error claro si esperar `delay` s más agotaría el presupuesto de la descarga entera o el de este fichero."""
        now = self.now()
        if now + delay - self.started > self.total_budget:
            raise DownloadError("%s: presupuesto total de la descarga agotado (%d s; último fallo: %s, %d intentos)" % (rel, self.total_budget, last, attempts))
        if now + delay - file_started > self.file_budget:
            raise DownloadError("%s: presupuesto de tiempo por fichero agotado (%d s; último fallo: %s, %d intentos)" % (rel, self.file_budget, last, attempts))

    def now(self):
        with self._lock:
            return time.monotonic() + self._skew

    def sleep(self, seconds):
        if self._sleep is None:
            time.sleep(seconds)
        else:
            self._sleep(seconds)
            with self._lock:
                self._skew += seconds

    def backoff(self, seconds):
        with self._lock:
            self.backoff_s += seconds
        self.sleep(seconds)

    def count(self, requests=0, retries=0, reused=0):
        with self._lock:
            self.requests += requests
            self.retries += retries
            self.reused += reused

    def stats(self):
        t = self.throttle
        return {"requests": self.requests, "retries": self.retries, "reused": self.reused, "rate_limited": t.rate_limited_n, "pause_s": round(t.pause_s, 1),
                "wait_s": round(t.wait_s + self.backoff_s, 1), "workers_start": t.start, "workers_min": t.min_limit, "workers_final": t.limit}


def parse_retry_after(value, now=None):
    """Retry-After en segundos enteros o fecha HTTP -> segundos (0..RETRY_AFTER_MAX), o None si falta o no se entiende (valor de Internet: no se fía)."""
    v = (value or "").strip()
    if not v:
        return None
    if v.isascii() and v.isdigit():
        return float(min(int(v), RETRY_AFTER_MAX))
    try:
        when = email.utils.parsedate_to_datetime(v)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, min((when - (now or datetime.now(timezone.utc))).total_seconds(), RETRY_AFTER_MAX))


def backoff_delay(i, retry_after=None, rate_limited=False):
    """Espera antes del reintento i+1: exponencial con aleatoriedad (0,5x-1,5x) y, si el servidor pidió más con Retry-After, nunca menos que eso."""
    d = min(BACKOFF_MAX, (RATE_BACKOFF if rate_limited else BACKOFF) * 2 ** i) * (0.5 + random.random())
    if retry_after is not None:
        d = max(d, retry_after)
    return d                       # cota: max(1,5 x BACKOFF_MAX, RETRY_AFTER_MAX) = 120 s


def http_get(base, rel, limit, sleep=None, client=None):
    """GET base/rel con reintentos y freno global (`client`; sin él, uno propio de un solo hilo). Lanza NotFound (404) o DownloadError.
    Cada intento lleva un parámetro aleatorio para saltarse cachés."""
    client = client or Client(1, sleep)
    thr = client.throttle
    url = "%s/%s" % (base, urllib.parse.quote(rel, safe="/"))
    last = "sin respuesta"
    file_started = client.now()
    for i in range(TRIES):
        retry_after, rate_limited, ok, code = None, False, False, None
        client.check_budget(rel, file_started, 0, i, last)
        started = thr.acquire()
        client.count(requests=1, retries=1 if i else 0)
        req = urllib.request.Request("%s?cb=%d" % (url, random.getrandbits(40)), headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                data = _read_limited(resp, limit)
            ok = True
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                ok = True                                   # el servidor responde: no es un fallo de red ni un límite
                raise NotFound(rel)
            last, code = "HTTP %d" % e.code, e.code
            if e.code not in RETRY_CODES:
                break
            rate_limited = e.code in (429, 503)
            if rate_limited:
                retry_after = parse_retry_after(e.headers.get("Retry-After"))
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = type(e).__name__
        finally:
            thr.release(started, ok)
        if i < TRIES - 1:
            delay = backoff_delay(i, retry_after, rate_limited)
            client.check_budget(rel, file_started, delay, i + 1, last)
            if code == 429:
                thr.rate_limited(started, delay)            # pausa de TODOS los hilos y la mitad de hilos
            elif code == 503 and retry_after is not None:
                thr.pause(delay)                            # 503 con Retry-After: pausa global, sin recortar hilos
            client.backoff(delay)
    raise DownloadError("%s: %s tras %d intentos" % (rel, last, TRIES))


def parse_manifest(data):
    """Valida mínimamente el manifiesto descargado (viene de Internet): devuelve {ruta: {bytes, sha256}}."""
    def no_const(name):
        raise ValueError(name)
    try:
        m = json.loads(data.decode("utf-8"), parse_constant=no_const)
    except (ValueError, UnicodeDecodeError):
        raise DownloadError("manifest.json no es JSON válido")
    files = m.get("files") if isinstance(m, dict) else None
    if not isinstance(files, dict) or m.get("schema") != c.SCHEMA or not files or len(files) > c.MAX_SITE_FILES:
        raise DownloadError("manifest.json con formato inesperado")
    out = {}
    for rel, v in files.items():
        cls = c.classify_path(rel)
        if cls is None or cls[0] in c.MANIFEST_KINDS:          # ningún manifiesto (formato 1 o 2) figura en manifest.json
            raise DownloadError("manifest.json lista una ruta fuera del contrato")
        if not (isinstance(v, dict) and type(v.get("bytes")) is int and 0 <= v["bytes"] <= c.MAX_BYTES[cls[0]]
                and isinstance(v.get("sha256"), str) and len(v["sha256"]) == 64):
            raise DownloadError("manifest.json con una entrada inválida")
        out[rel] = v
    return out


def wanted(files, mode, today):
    """Rutas a bajar. full: todas. validate: latest.json de cada símbolo y el diario del año actual y el anterior (lo que compara el validador)."""
    if mode == "full":
        return sorted(files)
    keep = []
    for rel in files:
        kind, _sym, year = c.classify_path(rel)
        if kind == "latest" or (kind == "daily" and year >= today.year - 1):
            keep.append(rel)
    return sorted(keep)


def _already_there(path, meta):
    """¿Hay ya en `path` un fichero normal (no un enlace) con la longitud Y el sha256 del manifiesto? Entonces no hace falta volver a bajarlo: la
    comprobación es la misma que la de una descarga nueva, solo que contra el disco."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size != meta["bytes"]:
            return False
        with open(path, "rb") as f:
            data = f.read(meta["bytes"] + 1)
    except OSError:
        return False
    return len(data) == meta["bytes"] and hashlib.sha256(data).hexdigest() == meta["sha256"]


def fetch_verified(base, rel, meta, dest, sleep=None, client=None):
    """Baja un fichero listado en el manifiesto y comprueba bytes y sha256. Un desajuste se reintenta una vez (borde de CDN con la versión
    anterior) y después es un error."""
    client = client or Client(1, sleep)
    p = os.path.join(dest, *rel.split("/"))
    if _already_there(p, meta):
        client.count(reused=1)
        return meta["bytes"]
    for attempt in range(2):
        data = http_get(base, rel, c.MAX_BYTES[c.classify_path(rel)[0]], client=client)
        if len(data) == meta["bytes"] and hashlib.sha256(data).hexdigest() == meta["sha256"]:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if os.path.islink(p):
                os.remove(p)                                # nunca escribir a través de un enlace
            with open(p, "wb") as f:
                f.write(data)
            return len(data)
        if attempt == 0:
            client.backoff(2 + random.random())
    raise DownloadError("%s no coincide con el manifiesto (bytes o sha256)" % rel)


def download(base_url, dest, mode="full", workers=DEFAULT_WORKERS, today=None, sleep=None, client=None):
    """Devuelve (estado, ficheros, bytes). estado: 'first_run' (404 en manifest.json) o 'ok'. Lanza DownloadError en cualquier otro caso."""
    base = _check_base(base_url)
    today = today or datetime.now(timezone.utc).date()
    client = client or Client(workers, sleep)
    try:
        raw = http_get(base, "manifest.json", c.MAX_BYTES["manifest"], client=client)
    except NotFound:
        return "first_run", 0, 0
    files = parse_manifest(raw)
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, "manifest.json"), "wb") as f:
        f.write(raw)
    todo = wanted(files, mode, today)
    total = 0
    failed = True
    with ThreadPoolExecutor(max_workers=client.throttle.max) as pool:
        futs = {pool.submit(fetch_verified, base, rel, files[rel], dest, None, client): rel for rel in todo}
        try:
            for fut in as_completed(futs):
                total += fut.result()
            failed = False
        except NotFound as e:
            raise DownloadError("%s figura en el manifiesto pero da 404: sitio inconsistente" % e)
        finally:
            if failed:
                client.throttle.abort("otro fichero ya falló")
            for f in futs:
                f.cancel()
    return "ok", len(todo) + 1, total + len(raw)


def report(client, seconds):
    """Contadores de la descarga para el log (el siguiente run dice si hay margen). Con algún 429 emite un ::warning:: (no hay margen)."""
    st = client.stats()
    print("descarga: peticiones=%d reintentos=%d http429=%d pausa_global_s=%.1f espera_hilos_s=%.1f reutilizados=%d hilos_inicio=%d hilos_min=%d hilos_final=%d segundos=%.1f" % (
        st["requests"], st["retries"], st["rate_limited"], st["pause_s"], st["wait_s"], st["reused"], st["workers_start"], st["workers_min"],
        st["workers_final"], seconds))
    if st["rate_limited"]:
        print("::warning::GitHub Pages respondió %d veces 429 al bajar el sitio anterior (pausa global %.0f s, hilos %d -> %d): sin margen, vigilar si el sitio sigue creciendo" % (
            st["rate_limited"], st["pause_s"], st["workers_start"], st["workers_min"]))


def main(argv=None, sleep=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--base-url", required=True, help="URL de la carpeta v2 publicada (sin barra final)")
    ap.add_argument("--dest", required=True)
    ap.add_argument("--mode", choices=("full", "validate"), default="full")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="hilos con los que empieza (baja a la mitad tras un 429 y vuelve a subir)")
    ap.add_argument("--budget", type=int, default=TOTAL_BUDGET, help="segundos máximos de toda la descarga, esperas incluidas (por defecto %d)" % TOTAL_BUDGET)
    ap.add_argument("--github-env", action="store_true", help="escribe EXPECT_PREV en $GITHUB_ENV")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    client = Client(a.workers, sleep, a.budget)
    try:
        state, n, size = download(a.base_url, a.dest, a.mode, a.workers, client=client)
    except DownloadError as e:
        print("::error::no se pudo bajar el sitio anterior: %s" % str(e).replace("\n", " ")[:300])
        report(client, time.monotonic() - t0)
        print("No se publica a ciegas: un fallo de descarga no es un primer run (BE-06).")
        return 1
    expect = state == "ok"
    if state == "first_run" and os.environ.get("FEED_V2_INITIALIZED", "").strip().lower() == "true":
        # AU-09: el dueño marcó el sitio como ya inicializado. Un 404 en manifest.json ahora es un Pages caído/reiniciado o un repo recreado, no un
        # primer run: tratarlo como tal reiniciaría el sitio con las reglas absolutas y el cupo de altas.
        print("::error::manifest.json da 404 pero FEED_V2_INITIALIZED=true: no es un primer run (¿Pages caído o reiniciado, repo recreado?). No se publica.")
        print("Si de verdad hay que empezar de cero, borra o pon a false la variable de repo FEED_V2_INITIALIZED y relanza.")
        return 1
    if state == "first_run":
        print("::notice::sin sitio anterior (HTTP 404 en manifest.json): primer run")
    else:
        print("sitio anterior: %d ficheros, %d bytes, %.1f s (modo %s)" % (n, size, time.monotonic() - t0, a.mode))
        report(client, time.monotonic() - t0)
    env = os.environ.get("GITHUB_ENV")
    if a.github_env and env:
        with open(env, "a", encoding="utf-8") as f:
            f.write("EXPECT_PREV=%s\n" % ("true" if expect else "false"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
