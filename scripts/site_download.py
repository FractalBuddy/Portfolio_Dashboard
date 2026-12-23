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

MANIFIESTO (ESCALA_V2): --manifest-format auto (por defecto) usa `manifest.json` (formato 1, una petición) mientras exista y quepa en su tope, y si no
(404 con raíz presente, o «demasiado grande») el formato 2: `manifest-root.json` + `s/<SYM>/manifest.json` + `crypto/h-manifest.json`, cada trozo verificado
contra la huella de la raíz; un trozo que ya está en --dest o en la caché con esa huella no se vuelve a pedir. `2` prefiere el formato 2; `1` solo usa el 1.

CACHÉ DEL SITIO ANTERIOR (ESCALA_V2, bloque 1; --cache-dir, repetible, y --cache-mode o la variable FEED_USE_CACHE):
  use     el sitio anterior se completa desde la caché de Actions (lo que guardó el último run con despliegue correcto). Cada fichero de la caché se acepta
          SOLO si su longitud y su sha256 coinciden con el manifiesto de referencia; el resto se baja de Pages. Manifiesto de referencia: el de Pages, salvo
          que el de la caché sea MÁS NUEVO (generated_at) que el que sirve Pages (CDN con la versión anterior, max-age=600): entonces manda el de la caché,
          que solo se guarda tras un despliegue correcto. Caché ausente: como siempre. Caché corrupta (manifiesto ilegible, del futuro o distinto con la misma
          fecha): se ignora entera. Cualquier fallo de este camino (un fichero que Pages no sirve igual, un error inesperado) => se repite la descarga
          entera por el camino de siempre, sin caché: nunca peor que hoy.
  shadow  (por defecto) la descarga es la de siempre; después se compara con la caché y se escribe en el log lo que habría hecho `use` (línea `cache:`).
  off     ni se mira la caché.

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
import re
import shutil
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
MANIFEST_FORMATS = ("auto", "1", "2")
CACHE_MODES = ("use", "shadow", "off")
DEFAULT_CACHE_MODE = "shadow"   # ESCALA_V2: en sombra hasta que el dueño compruebe la línea `cache:` de un run real y ponga FEED_USE_CACHE=true
CACHE_FUTURE_S = 600            # un generated_at de la caché más de 10 min en el futuro no es de un run real: caché corrupta
_GEN_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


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

    def reset_abort(self):
        """Para el respaldo sin caché (ESCALA_V2): la descarga anterior abortó el freno; la nueva empieza sin ese aborto (las pausas y el límite de hilos
        se conservan: si Pages estaba limitando, sigue frenado)."""
        with self._cond:
            self.aborted = None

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


def _json_doc(data, what):
    def no_const(name):
        raise ValueError(name)
    try:
        m = json.loads(data.decode("utf-8"), parse_constant=no_const)
    except (ValueError, UnicodeDecodeError):
        raise DownloadError("%s no es JSON válido" % what)
    if not isinstance(m, dict):
        raise DownloadError("%s con formato inesperado" % what)
    return m


def _digest_ok(v, kind):
    return (isinstance(v, dict) and type(v.get("bytes")) is int and 0 <= v["bytes"] <= c.MAX_BYTES[kind]
            and isinstance(v.get("sha256"), str) and len(v["sha256"]) == 64 and all(ch in "0123456789abcdef" for ch in v["sha256"]))


def _gen_of(m):
    g = m.get("generated_at")
    return g if isinstance(g, str) and _GEN_RE.fullmatch(g) else None


def parse_manifest_doc(data):
    """Formato 1: ({ruta: {bytes, sha256}}, generated_at o None). Viene de Internet (o de la caché): se valida."""
    m = _json_doc(data, "manifest.json")
    files = m.get("files")
    if not isinstance(files, dict) or m.get("schema") != c.SCHEMA or not files or len(files) > c.MAX_SITE_FILES:
        raise DownloadError("manifest.json con formato inesperado")
    out = {}
    for rel, v in files.items():
        cls = c.classify_path(rel)
        if cls is None or cls[0] in c.MANIFEST_KINDS:          # ningún manifiesto (formato 1 o 2) figura en manifest.json
            raise DownloadError("manifest.json lista una ruta fuera del contrato")
        if not _digest_ok(v, cls[0]):
            raise DownloadError("manifest.json con una entrada inválida")
        out[rel] = v
    return out, _gen_of(m)


def parse_manifest(data):
    """Valida mínimamente el manifiesto descargado (viene de Internet): devuelve {ruta: {bytes, sha256}}."""
    return parse_manifest_doc(data)[0]


def parse_root(data):
    """Formato 2, raíz: (ficheros globales, {símbolo: huella del trozo}, {grupo: huella}, total_bytes, generated_at)."""
    m = _json_doc(data, c.MANIFEST_ROOT)
    glob, syms, groups = m.get("files"), m.get("symbols"), m.get("groups", {})
    if (m.get("schema") != c.SCHEMA or m.get("manifest_format") != c.MANIFEST_FORMAT or not isinstance(glob, dict) or not isinstance(syms, dict)
            or not isinstance(groups, dict) or type(m.get("total_bytes")) is not int or len(glob) + len(syms) > c.MAX_SITE_FILES):
        raise DownloadError("%s con formato inesperado" % c.MANIFEST_ROOT)
    for rel, v in glob.items():
        cls = c.classify_path(rel)
        if cls is None or cls[0] in c.MANIFEST_KINDS or cls[1] is not None or cls[0] == "crypto_hist" or not _digest_ok(v, cls[0]):
            raise DownloadError("%s con un fichero global inválido" % c.MANIFEST_ROOT)
    for sym, v in syms.items():
        if not c.safe_symbol(sym) or not _digest_ok(v, "manifest_shard"):
            raise DownloadError("%s con un trozo inválido" % c.MANIFEST_ROOT)
    for g, v in groups.items():
        if g != c.CRYPTO_HIST_GROUP or not _digest_ok(v, "crypto_hist_shard"):
            raise DownloadError("%s con un grupo inválido" % c.MANIFEST_ROOT)
    return glob, syms, groups, m["total_bytes"], _gen_of(m)


def parse_shard(data, rel, sym=None):
    """Formato 2, trozo de un símbolo (`sym`) o del grupo crypto/h (sym=None): {ruta: huella}, todas del símbolo o del grupo."""
    m = _json_doc(data, rel)
    files = m.get("files")
    if m.get("schema") != c.SCHEMA or m.get("manifest_format") != c.MANIFEST_FORMAT or not isinstance(files, dict) or not files:
        raise DownloadError("%s con formato inesperado" % rel)
    if (m.get("s") != sym) if sym is not None else (m.get("group") != c.CRYPTO_HIST_GROUP):
        raise DownloadError("%s no es el trozo de su ruta" % rel)
    for r, v in files.items():
        cls = c.classify_path(r)
        ok = cls is not None and cls[0] not in c.MANIFEST_KINDS and (cls[1] == sym if sym is not None else cls[0] == "crypto_hist")
        if not ok or not _digest_ok(v, cls[0]):
            raise DownloadError("%s lista una ruta que no es suya o una entrada inválida" % rel)
    return files


class Truth:
    """Manifiesto de referencia de una descarga: formato (1|2), ficheros de datos {ruta: huella}, documentos de manifiesto [(ruta, bytes)] tal cual, y
    generated_at."""
    def __init__(self, fmt, files, docs, gen):
        self.fmt, self.files, self.docs, self.gen = fmt, files, docs, gen


def _parallel(fn, items, client):
    """fn(item) en los hilos del freno; devuelve la lista de resultados. El primer fallo aborta el resto (como la descarga de ficheros)."""
    out = []
    failed = True
    with ThreadPoolExecutor(max_workers=client.throttle.max) as pool:
        futs = [pool.submit(fn, it) for it in items]
        try:
            for fut in as_completed(futs):
                out.append(fut.result())
            failed = False
        finally:
            if failed:
                client.throttle.abort("otro fichero ya falló")
            for f in futs:
                f.cancel()
    return out


def load_truth(get, get_verified, prefer, client):
    """Manifiesto de referencia. get(ruta, límite) -> bytes (NotFound si no existe); get_verified(ruta, huella, límite) -> bytes verificados.
    prefer: '1' (solo formato 1), 'auto' (1 y, si no existe o no cabe, 2) o '2' (2 y, si no existe, 1). NotFound si no hay ningún manifiesto."""
    order = {"1": ("1",), "auto": ("1", "2"), "2": ("2", "1")}[prefer]
    too_big = None
    for fmt in order:
        try:
            if fmt == "1":
                raw = get("manifest.json", c.MAX_BYTES["manifest"])
                files, gen = parse_manifest_doc(raw)
                return Truth(1, files, [("manifest.json", raw)], gen)
            raw = get(c.MANIFEST_ROOT, c.MAX_BYTES["manifest_root"])
            glob, syms, groups, total, gen = parse_root(raw)
            jobs = [(c.shard_path(s), d, s) for s, d in sorted(syms.items())] + [(c.CRYPTO_HIST_SHARD, d, None) for _g, d in sorted(groups.items())]

            def one(job):
                rel, dig, sym = job
                try:
                    data = get_verified(rel, dig, c.MAX_BYTES[c.classify_path(rel)[0]])
                except NotFound:                           # la raíz lo lista: un 404 es un sitio inconsistente, nunca «primer run»
                    raise DownloadError("%s figura en %s pero da 404: sitio inconsistente" % (rel, c.MANIFEST_ROOT))
                return rel, data, parse_shard(data, rel, sym)
            files, docs = dict(glob), [(c.MANIFEST_ROOT, raw)]
            for rel, data, part in sorted(_parallel(one, jobs, client), key=lambda x: x[0]):
                if set(part) & set(files):
                    raise DownloadError("%s repite rutas de otro trozo" % rel)
                files.update(part)
                docs.append((rel, data))
            if not files or len(files) > c.MAX_SITE_FILES or sum(v["bytes"] for v in files.values()) != total:
                raise DownloadError("%s: total_bytes no coincide con los trozos" % c.MANIFEST_ROOT)
            return Truth(2, files, docs, gen)
        except NotFound:
            continue
        except DownloadError as e:
            if fmt == "1" and prefer == "auto" and "demasiado grande" in str(e):
                too_big = e                        # el formato 1 ya no cabe en su tope: se prueba el formato 2
                continue
            raise
    if too_big is not None:
        raise too_big
    raise NotFound("manifest")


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


def _read_verified(path, meta):
    """Contenido de `path` si es un fichero normal (no un enlace) con la longitud Y el sha256 de `meta`; None si no (o si no existe)."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size != meta["bytes"]:
            return None
        with open(path, "rb") as f:
            data = f.read(meta["bytes"] + 1)
    except OSError:
        return None
    return data if len(data) == meta["bytes"] and hashlib.sha256(data).hexdigest() == meta["sha256"] else None


def _already_there(path, meta):
    """¿Hay ya en `path` un fichero normal (no un enlace) con la longitud Y el sha256 del manifiesto? Entonces no hace falta volver a bajarlo: la
    comprobación es la misma que la de una descarga nueva, solo que contra el disco."""
    return _read_verified(path, meta) is not None


def _write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if os.path.islink(p):
        os.remove(p)                                        # nunca escribir a través de un enlace
    with open(p, "wb") as f:
        f.write(data)


def fetch_verified(base, rel, meta, dest, sleep=None, client=None, cache=None):
    """Baja un fichero listado en el manifiesto y comprueba bytes y sha256. Un desajuste se reintenta una vez (borde de CDN con la versión
    anterior) y después es un error. Con `cache` (CacheView), antes de pedirlo se busca en la caché una copia con la misma huella."""
    client = client or Client(1, sleep)
    p = os.path.join(dest, *rel.split("/"))
    if _already_there(p, meta):
        client.count(reused=1)
        return meta["bytes"]
    if cache is not None:
        data = cache.take(rel, meta)
        if data is not None:
            _write(p, data)
            return len(data)
    for attempt in range(2):
        data = http_get(base, rel, c.MAX_BYTES[c.classify_path(rel)[0]], client=client)
        if len(data) == meta["bytes"] and hashlib.sha256(data).hexdigest() == meta["sha256"]:
            _write(p, data)
            if cache is not None:
                cache.count("bajados")
            return len(data)
        if attempt == 0:
            client.backoff(2 + random.random())
    raise DownloadError("%s no coincide con el manifiesto (bytes o sha256)" % rel)


class CacheView:
    """Copias del sitio anterior restauradas de la caché de Actions (una o varias carpetas v2). NO es de fiar por sí misma: un fichero solo se usa si su
    longitud y su sha256 coinciden con la huella del manifiesto de referencia; si no, cuenta como rechazado y se baja de Pages."""
    def __init__(self, dirs):
        self.dirs = [d for d in dirs or () if d and os.path.isdir(d)]
        self._lock = threading.Lock()
        self.stats = {"aciertos": 0, "rechazados": 0, "ausentes": 0, "bajados": 0}

    def count(self, k, n=1):
        with self._lock:
            self.stats[k] += n

    def take(self, rel, meta):
        """Bytes verificados de `rel` desde la caché, o None (contando si había una copia distinta: rechazada, o ninguna: ausente)."""
        seen = False
        for d in self.dirs:
            p = os.path.join(d, *rel.split("/"))
            if os.path.lexists(p):
                seen = True
                data = _read_verified(p, meta)
                if data is not None:
                    self.count("aciertos")
                    return data
        self.count("rechazados" if seen else "ausentes")
        return None

    def get(self, rel, limit):
        """Lectura de un manifiesto de la caché (para load_truth): NotFound si no está en ninguna carpeta."""
        for d in self.dirs:
            p = os.path.join(d, *rel.split("/"))
            if os.path.lexists(p):
                if not os.path.isfile(p) or os.path.islink(p) or os.path.getsize(p) > limit:
                    raise DownloadError("%s de la caché ilegible" % rel)
                with open(p, "rb") as f:
                    return f.read(limit + 1)
        raise NotFound(rel)

    def get_verified(self, rel, meta, limit):
        for d in self.dirs:
            data = _read_verified(os.path.join(d, *rel.split("/")), meta)
            if data is not None:
                return data
        raise DownloadError("%s de la caché no coincide con su raíz" % rel)


def _cache_truth(cache, cdn, now):
    """Estado de la caché frente al manifiesto de Pages (`cdn`) y manifiesto de referencia resultante: (estado, Truth).
    ausente: sin carpetas o sin manifiesto (sus ficheros, si los hay, se pueden usar verificados contra Pages); corrupta: manifiesto ilegible, del
    futuro, sin fecha o distinto con la misma fecha (no se usa NADA de la caché); al_dia: el mismo; cdn_desfasado: la caché es más nueva que lo que sirve
    Pages (manda la caché); vieja: la caché es más antigua (manda Pages; se usan solo los ficheros con la huella de Pages)."""
    if not cache.dirs:
        return "ausente", cdn
    local = Client(1)
    try:
        mine = load_truth(cache.get, cache.get_verified, "auto", local)
    except NotFound:
        return "ausente", cdn
    except (DownloadError, OSError, ValueError, KeyError, TypeError):
        return "corrupta", cdn
    if mine.gen is None or cdn.gen is None:
        return ("corrupta", cdn) if mine.gen is None else ("vieja", cdn)
    future = datetime.strptime(mine.gen, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) - now
    if future.total_seconds() > CACHE_FUTURE_S:
        return "corrupta", cdn
    if mine.gen > cdn.gen:
        return "cdn_desfasado", mine
    if mine.gen == cdn.gen:
        return ("al_dia", cdn) if mine.files == cdn.files else ("corrupta", cdn)
    return "vieja", cdn


def _plain(base, dest, mode, today, client, prefer, cache=None, truth=None):
    """El camino de siempre (con `cache`, además, cada fichero se busca antes en la caché). -> (estado, ficheros, bytes, Truth)."""
    if truth is None:
        try:
            truth = load_truth(lambda rel, limit: http_get(base, rel, limit, client=client),
                               lambda rel, meta, limit: _net_verified(base, rel, meta, limit, dest, client, cache), prefer, client)
        except NotFound:
            return "first_run", 0, 0, None
    os.makedirs(dest, exist_ok=True)
    for rel, raw in truth.docs:
        _write(os.path.join(dest, *rel.split("/")), raw)
    todo = wanted(truth.files, mode, today)
    total = 0
    try:
        for n in _parallel(lambda rel: fetch_verified(base, rel, truth.files[rel], dest, None, client, cache), todo, client):
            total += n
    except NotFound as e:
        raise DownloadError("%s figura en el manifiesto pero da 404: sitio inconsistente" % e)
    return "ok", len(todo) + len(truth.docs), total + sum(len(raw) for _r, raw in truth.docs), truth


def _net_verified(base, rel, meta, limit, dest, client, cache):
    """Un trozo del formato 2 verificado contra la huella de la raíz: de --dest o de la caché si ya está con esa huella; si no, de Pages."""
    data = _read_verified(os.path.join(dest, *rel.split("/")), meta)
    if data is None and cache is not None:
        data = cache.take(rel, meta)
    if data is not None:
        return data
    for attempt in range(2):
        data = http_get(base, rel, limit, client=client)
        if len(data) == meta["bytes"] and hashlib.sha256(data).hexdigest() == meta["sha256"]:
            return data
        if attempt == 0:
            client.backoff(2 + random.random())
    raise DownloadError("%s no coincide con la huella de %s" % (rel, c.MANIFEST_ROOT))


def _reset(dest):
    if os.path.isdir(dest) and not os.path.islink(dest):
        shutil.rmtree(dest)


def download(base_url, dest, mode="full", workers=DEFAULT_WORKERS, today=None, sleep=None, client=None, cache_dirs=(), cache_mode="off",
             manifest_format="auto", now=None):
    """Devuelve (estado, ficheros, bytes). estado: 'first_run' (404 en el manifiesto) o 'ok'. Lanza DownloadError en cualquier otro caso.
    Con cache_mode 'use'/'shadow' deja en client.cache_stats lo que hizo (o habría hecho) la caché: ver la cabecera del módulo."""
    base = _check_base(base_url)
    today = today or datetime.now(timezone.utc).date()
    now = now or datetime.now(timezone.utc)
    client = client or Client(workers, sleep)
    if manifest_format not in MANIFEST_FORMATS:
        raise DownloadError("formato de manifiesto desconocido")
    cache_mode = cache_mode if cache_mode in CACHE_MODES else "off"
    client.cache_stats = None
    if cache_mode == "use":
        return _download_cached(base, dest, mode, today, client, manifest_format, cache_dirs, now)
    state, n, size, truth = _plain(base, dest, mode, today, client, manifest_format)
    if cache_mode == "shadow" and state == "ok":
        client.cache_stats = _shadow(truth, mode, today, cache_dirs, now)
    return state, n, size


def _download_cached(base, dest, mode, today, client, prefer, cache_dirs, now):
    cache = CacheView(cache_dirs)
    st = {"modo": "use", "estado": "ausente", "manifiesto": "pages", "respaldo": "no"}
    client.cache_stats = st
    try:
        cdn = load_truth(lambda rel, limit: http_get(base, rel, limit, client=client),
                         lambda rel, meta, limit: _net_verified(base, rel, meta, limit, dest, client, cache), prefer, client)
    except NotFound:
        st.update(cache.stats)
        return "first_run", 0, 0                         # 404 en Pages: lo de siempre (primer run o fallo con FEED_V2_INITIALIZED), la caché no lo cambia
    truth = cdn
    try:
        state, truth = _cache_truth(cache, cdn, now)
        st["estado"] = state
        if state == "corrupta":
            cache = CacheView(())                        # nada de la caché
        if truth is not cdn:
            st["manifiesto"] = "cache"
        result = _plain(base, dest, mode, today, client, prefer, cache, truth)
        st.update(cache.stats)
        return result[:3]
    except DownloadError as e:
        if truth is cdn:
            st.update(cache.stats)
            raise                                        # el mismo fallo de red/Pages que tendría el camino de siempre
        why = str(e)
    except (OSError, ValueError, KeyError, TypeError) as e:     # fallo inesperado del camino de la caché: nunca peor que hoy
        why = type(e).__name__
    st.update(cache.stats)
    st["respaldo"] = "si"
    print("::warning::caché del sitio anterior descartada (%s): se repite la descarga entera desde Pages, sin caché" % why.replace("\n", " ")[:200])
    _reset(dest)
    client.throttle.reset_abort()
    state, n, size, _t = _plain(base, dest, mode, today, client, prefer)
    return state, n, size


def _shadow(truth, mode, today, cache_dirs, now):
    """Lo que habría hecho el modo `use` con la caché, sin tocar nada (la descarga ya se hizo por el camino de siempre)."""
    st = {"modo": "shadow", "estado": "ausente", "manifiesto": "pages", "respaldo": "no"}
    try:
        cache = CacheView(cache_dirs)
        state, ref = _cache_truth(cache, truth, now)
        st["estado"] = state
        if ref is not truth:
            st["manifiesto"] = "cache"
        if state != "corrupta":
            for rel in wanted(ref.files, mode, today):
                if cache.take(rel, ref.files[rel]) is None:
                    cache.count("bajados")
        st.update(cache.stats)
    except Exception as e:                                       # noqa: BLE001 - la sombra nunca puede romper la descarga
        st["estado"] = "error_sombra_%s" % type(e).__name__
    return st


def report(client, seconds):
    """Contadores de la descarga para el log (el siguiente run dice si hay margen). Con algún 429 emite un ::warning:: (no hay margen)."""
    st = client.stats()
    print("descarga: peticiones=%d reintentos=%d http429=%d pausa_global_s=%.1f espera_hilos_s=%.1f reutilizados=%d hilos_inicio=%d hilos_min=%d hilos_final=%d segundos=%.1f" % (
        st["requests"], st["retries"], st["rate_limited"], st["pause_s"], st["wait_s"], st["reused"], st["workers_start"], st["workers_min"],
        st["workers_final"], seconds))
    cs = getattr(client, "cache_stats", None)
    if cs:
        print("cache: modo=%s estado=%s manifiesto=%s aciertos=%d bajados=%d rechazados=%d ausentes=%d respaldo=%s" % (
            cs.get("modo"), cs.get("estado"), cs.get("manifiesto"), cs.get("aciertos", 0), cs.get("bajados", 0), cs.get("rechazados", 0),
            cs.get("ausentes", 0), cs.get("respaldo")))
    if st["rate_limited"]:
        print("::warning::GitHub Pages respondió %d veces 429 al bajar el sitio anterior (pausa global %.0f s, hilos %d -> %d): sin margen, vigilar si el sitio sigue creciendo" % (
            st["rate_limited"], st["pause_s"], st["workers_start"], st["workers_min"]))


def cache_mode_from_env(value):
    """FEED_USE_CACHE (variable de repo): `true` -> use; `false` -> off; vacía u otra cosa -> el modo por defecto (sombra)."""
    v = (value or "").strip().lower()
    if v in ("true", "1", "yes", "on", "use"):
        return "use"
    if v in ("false", "0", "no", "off"):
        return "off"
    return DEFAULT_CACHE_MODE


def main(argv=None, sleep=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--base-url", required=True, help="URL de la carpeta v2 publicada (sin barra final)")
    ap.add_argument("--dest", required=True)
    ap.add_argument("--mode", choices=("full", "validate"), default="full")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="hilos con los que empieza (baja a la mitad tras un 429 y vuelve a subir)")
    ap.add_argument("--budget", type=int, default=TOTAL_BUDGET, help="segundos máximos de toda la descarga, esperas incluidas (por defecto %d)" % TOTAL_BUDGET)
    ap.add_argument("--github-env", action="store_true", help="escribe EXPECT_PREV en $GITHUB_ENV")
    ap.add_argument("--cache-dir", action="append", default=[], help="carpeta v2 restaurada de la caché de Actions (repetible); sin ninguna, no hay caché")
    ap.add_argument("--cache-mode", choices=CACHE_MODES, default=None,
                    help="use | shadow | off; por defecto, de la variable FEED_USE_CACHE (true -> use, false -> off, otra cosa o vacía -> %s)" % DEFAULT_CACHE_MODE)
    ap.add_argument("--manifest-format", choices=MANIFEST_FORMATS, default="auto",
                    help="auto: manifest.json mientras exista y quepa, si no el formato 2; 2: el formato 2 primero; 1: solo manifest.json")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    client = Client(a.workers, sleep, a.budget)
    mode = a.cache_mode or cache_mode_from_env(os.environ.get("FEED_USE_CACHE"))
    if not a.cache_dir:
        mode = "off"
    try:
        state, n, size = download(a.base_url, a.dest, a.mode, a.workers, client=client, cache_dirs=a.cache_dir, cache_mode=mode,
                                  manifest_format=a.manifest_format)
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
