# FIXES_SITE_DOWNLOAD_429 — descarga del sitio anterior sin saturar GitHub Pages

Alcance: solo `scripts/site_download.py`, `tests/test_site_download.py` y el banco `tests/bench_site_download.py`. No se tocan datos publicados, formato del
sitio, manifiestos, topes `MAX_*`, `registry.json` ni el workflow. BE-06 (no publicar a ciegas) intacto.

## 1. Medidas (antes de cambiar nada)

Pages SÍ fue alcanzable al final (el dueño autorizó `fractalbuddy.github.io` en el entorno); se bajó solo `manifest.json` (1 petición) y se contó con
`wanted()` del propio script. Manifiesto real: `generated_at 2026-12-17T14:38:29Z` (último publicado), **339 símbolos con ficheros** (el registro activo ya
tiene 357: el sitio real crecerá ~5 % en el próximo run correcto). Fecha de referencia 2026-12-18.

| | Real (manifiesto publicado) | Sintético (banco de escala, n=357) |
|---|---|---|
| `full`: ficheros = peticiones | **3 696** (3 695 + manifest) | 3 735 |
| `full`: bytes | **49 696 408** (47,4 MiB) | 57 321 466 |
| `validate`: ficheros = peticiones | **1 015** | 997 |
| `validate`: bytes | **10 518 761** | 10 937 658 |
| Peticiones por símbolo (full / validate) | 10,9 / 3,0 | 11,2 / 3,0 |
| **Peticiones por run** (fetch full + publish validate) | **4 711** | 4 732 |

- Una petición por fichero, sin sobrecarga en el camino feliz (reintentos solo si hay fallo). Cada petición abre su conexión (urllib, sin reutilización).
- Composición real: 3 302 ficheros diarios (48,6 MB, 98 % de los bytes), 339 `latest`, 49 intradía, 5 globales. Años cerrados (< 2025): 2 627 ficheros, 38,7 MB.
- Posición de los dos ficheros que fallaron, en el orden de descarga (lista ordenada, 3 695 ficheros): `USDCHF=X/d/2020.json` = nº 2 925; `SPGI/d/2024.json` = nº 2 652.
  Ambos tras ~2 600-2 900 peticiones del mismo run: **inferencia** (no dato) de un umbral de peticiones por ventana en Pages; GitHub no documenta ese umbral.
- Antes: 16 hilos, 4 intentos, esperas 1,5/3/6 s con cada hilo por su cuenta (≈10 s en total) y sin leer `Retry-After`.
- Ancho de banda (orientativo): ~60 MB sin comprimir por run; a 24 runs/día serían ~43 GB/mes sobre el límite blando de 100 GB/mes de Pages
  ([docs](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)); con gzip en el cable (se pide `Accept-Encoding: gzip`) bastante menos. Sin contar a los lectores del sitio.
- Proyección lineal: ~11 peticiones/símbolo en full ⇒ 1 000 símbolos ≈ 11 000 peticiones; `MAX_SITE_FILES = 12 000` se alcanza hacia ~1 100 símbolos (no se toca).

## 2. Decisiones

| # | Decisión | Dónde |
|---|---|---|
| D1 | `Retry-After` en segundos o fecha HTTP, tope `RETRY_AFTER_MAX` = 120 s; valor ilegible/negativo/decimal ⇒ se ignora. La espera nunca es menor que lo pedido. | `parse_retry_after`, `backoff_delay` |
| D2 | Espera exponencial con aleatoriedad (0,5×–1,5×); base 1,5 s para fallos normales y **5 s para 429/503** (los limitadores se miden en decenas de segundos); tope de la base 60 s. | `backoff_delay` |
| D3 | **Freno global** (`Throttle`): un 429 fija una pausa común y ningún hilo empieza petición hasta que pasa (solo se alarga, nunca se acorta). 503 **con** `Retry-After` también pausa a todos, pero sin recortar hilos; 503 sin cabecera y 5xx/red: solo espera ese hilo. | `Throttle` |
| D4 | **Concurrencia adaptativa**: empieza en 8 (antes 16), un 429 la baja a la mitad (mín. 2); una ráfaga de 429 de peticiones que ya estaban en vuelo recorta una sola vez; +1 hilo cada 25 éxitos seguidos sin 429, sin pasar de 8. | `Throttle`, `DEFAULT_WORKERS`, `GROW_EVERY` |
| D5 | 6 intentos (antes 4). Presupuesto de tiempo **por fichero 240 s** y **total 360 s** (`--budget`); al agotarse, error claro y salida 1 (no se publica). Un fallo aborta el freno y los demás hilos salen en vez de seguir pidiendo. | `Client.check_budget`, `Throttle.abort` |
| D6 | Un fichero ya en `dest` (fichero normal, no enlace) con longitud **y** sha256 del manifiesto no se vuelve a pedir. `manifest.json` se baja siempre. Si el de `dest` no coincide, se baja y se verifica como siempre; nunca se escribe a través de un enlace simbólico. | `_already_there` |
| D7 | Línea `descarga: peticiones= reintentos= http429= pausa_global_s= espera_hilos_s= reutilizados= hilos_inicio= hilos_min= hilos_final= segundos=` en éxito **y** en error; con algún 429 añade un `::warning::` (= sin margen). | `report` |

Por qué 360 s de presupuesto total: `fetch` tiene `timeout-minutes: 25` y el run puede gastar 17 min; la descarga no debe comerse el resto. Las constantes están
cubiertas por una prueba (`TOTAL_BUDGET <= 360`). El workflow no pasa `--workers` ni `--budget`, así que los nuevos valores por defecto se aplican sin editarlo.

## 3. Resultado de un limitador simulado (misma medida, mismo servidor)

Servidor local con el sitio sintético (3 735 ficheros) y un limitador de ventana deslizante: máx. 750 peticiones aceptadas por cada 20 s, el resto 429.
Un solo run de cada una (tiempos reales, sin pruebas repetidas): es una **simulación de mi modelo del limitador, no la conducta real de Pages**.

| Código | `Retry-After` | Resultado | Segundos | 429 recibidos |
|---|---|---|---|---|
| anterior (16 hilos, 4 intentos) | no | **ERROR `HTTP 429 tras 4 intentos`** (mismo mensaje que el workflow) | 24 | 67 |
| anterior | sí | **ERROR** | 25 | 67 |
| nuevo (8 hilos adaptativos) | no | OK, 3 735 ficheros | 101 | 36 |
| nuevo | sí | OK, 3 735 ficheros | 82 | 14 |

El script del experimento no se ha commiteado (está en el scratchpad de la sesión); el banco commiteado (`tests/bench_site_download.py`) solo mide peticiones.

## 4. Pruebas

`tests/test_site_download.py`: 42 → 104 pruebas; servidor local simulado con 429 con/sin `Retry-After` (segundos y fecha), 503, 500, mezcla con éxitos, 404 (sigue
siendo «sitio inconsistente»), sha256 y tamaño distintos. `ruff check --select F scripts tests`: verde. `pytest` completo: **2 733 passed** (6 min 13 s).
Barrido de privacidad del diff (ISIN, ids de ficha, URL/claves de Supabase, tokens): sin coincidencias.

Control negativo (mutar el código, esperar rojo; todos restaurados):

| Arreglo | Mutación | Prueba en rojo |
|---|---|---|
| D1 | ignorar `Retry-After` / no tratar 429 como límite / sin aleatoriedad | 4 / 5 / 1 |
| D3 | 429 sin pausa global / 503+RA sin pausa / `http_get` no llama al freno | 3 / 1 / 1 |
| D4 | sin recorte / sin mínimo 2 / ráfaga recorta varias veces / racha no se reinicia / nunca sube / sube sin tope / límite no se aplica | 5 / 1 / 1 / 1 / 1 / 2 / 1 |
| D5 | 4 intentos / sin presupuesto por fichero / sin total / sin aborto / `acquire` ignora aborto / total 1 h / sin check al empezar intento | 1 / 1 / 2 / 1 / 2 / 1 / 1 |
| D6 | nunca reutiliza / sin verificar sha / escribe por enlace / reutiliza enlaces | 3 / 1 / 1 / 1 |
| D7 | sin contadores en éxito / en error / sin aviso 429 / no cuenta reintentos, 429 ni pausa | 3 / 1 / 1 / 3 / 2 / 3 |

Hallazgos durante el trabajo (corregidos): (a) un `min(d, RETRY_AFTER_MAX)` final era código muerto (el control negativo no lo ponía en rojo) y se quitó,
con una prueba de la cota; (b) la prueba de enlaces simbólicos no discriminaba (el tamaño de un enlace es el de su ruta) y se rehízo con una ruta de la longitud exacta.
**Mutante equivalente conocido**: quitar la comparación `st_size != meta["bytes"]` de `_already_there` no cambia ningún resultado (la longitud y el sha se vuelven a comprobar tras leer); es solo una salida rápida.

## 5. Supuestos y límites (sin verificar)

1. No sé cómo limita Pages realmente (por IP, por ventana, por conexión). El 429 se resuelve respetando lo que el servidor diga y frenando; si el límite es duro
   (p. ej. < 10 peticiones/s sostenidas) la descarga completa no cabe en 360 s y fallará con error claro: ahí hace falta la caché (§7) o subir `--budget` y `timeout-minutes`.
2. Tiempo orientativo: peticiones × latencia ÷ hilos. Con 3 700 peticiones, 0,2 s (supuesto) y 8 hilos ≈ 90 s; si el freno deja la descarga en 2 hilos, ≈ 370 s, al borde del presupuesto.
3. El run que lea los contadores decidirá: `http429=0` ⇒ margen; `http429>0` ⇒ `::warning::`.
4. 429 de un fichero se espera con su propio hilo y con la pausa global; los hilos reanudan a la vez tras la pausa (acotados por el límite de hilos, sin jitter extra).
5. El `manifest.json` real tiene 339 símbolos; el próximo run descargará ~5 % más.
6. No se implementó reutilización de conexiones HTTP (keep-alive): reduciría el coste de TLS por petición pero no el número de peticiones; fuera de lo pedido.

## 6. Cómo leer el siguiente run

Buscar la línea `descarga:` del paso «Download previous site (full)» y la del paso de validación. `hilos_min < hilos_inicio` o `http429 > 0` indican que Pages
frenó; `reutilizados > 0` solo ocurrirá con caché o reintentos sobre el mismo directorio.

## 7. Propuesta (NO implementada): caché de Actions del sitio anterior

**Idea.** Restaurar `prev_site/v2` de una caché antes de `site_download.py`; con D6 el script solo pide `manifest.json` y los ficheros cuya longitud/sha no coincidan.
Peticiones esperadas del job `fetch`: de ~3 700 a ~1 + (ficheros cambiados desde la última caché), del orden de los ~1 000 de `validate` o menos (años cerrados casi nunca cambian).

**Tamaño (estimación).** Real sin comprimir: sitio 49,7 MB, años cerrados 38,7 MB. El tgz del sitio sintético ocupa el 42 % (24,5 de 57,8 MB; datos pseudoaleatorios, el real
comprimirá probablemente mejor) ⇒ ~21 MB por entrada. Límites de Actions: 10 GB por repositorio y se eliminan las entradas sin acceso en 7 días
([docs](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching)); a ~21 MB por entrada y 24 entradas/día harían falta ~500 MB/día de rotación, holgado.

**Claves.** Las cachés son inmutables por clave: guardar con `key: prev-site-v2-${{ github.run_id }}` y restaurar con `restore-keys: prev-site-v2-` (toma la más reciente).
Guardar solo si el run terminó bien y solo desde `refs/heads/main` (el job `fetch` ya está restringido a main).

**Riesgos y cómo se cubren.**
- *Servir un sitio viejo*: la caché nunca decide qué es verdad; `manifest.json` se baja siempre en vivo y cada fichero de la caché se acepta solo si longitud y sha256 coinciden con él. Un fichero viejo no coincide y se baja de nuevo.
- *Ficheros de más* en la caché (símbolo retirado, año podado): no los comprueba ningún manifiesto. Habría que borrar de `prev_site` todo lo que no figure en el manifiesto antes de seguir (requiere un paso nuevo en el script; no existe hoy).
- *Envenenamiento*: `fetch` ejecuta código de terceros y podría escribir una caché manipulada; el sha256 del manifiesto (que viene de Pages, publicado por el job `publish`) lo invalida fichero a fichero. El manifiesto es el único punto de confianza: si Pages falla, sigue siendo fail-closed.
- *Caché vacía/evictada*: equivale al comportamiento actual (descarga completa con freno), no un fallo.
- *Splits y correcciones de histórico*: cambian el sha del año afectado ⇒ se vuelve a bajar; correcto por construcción.
- `publish` (validate) puede usar la misma caché porque verifica igual; el dueño decide si quiere que ese job siga sin compartir nada con `fetch` (hoy no confía en él).

**Qué verificaría el manifiesto**: existencia, longitud y sha256 de cada fichero listado. **Qué no**: ausencia de ficheros extra, ni que el manifiesto sea el más reciente (lo da la descarga en vivo).

**Alternativas descartadas por ahora**: peticiones condicionales (un 304 sigue contando como petición); empaquetar los años cerrados en un solo fichero (cambia el formato del sitio).
