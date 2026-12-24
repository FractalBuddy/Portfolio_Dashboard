# FIXES — Escala v2: infraestructura para 1.000 símbolos (sin añadir ninguno)

Sin PR. El **registro no cambia** (358 filas: 340 de Yahoo y 18 cripto). Ni v1, ni `registry.json`, ni valores o
esquemas publicados, ni secretos. Medición y diseño: `auditorias/DISENO_ESCALA_V2.md` (bloque 0). Aquí: qué se hizo, cifras, decisiones, lo no hecho,
comandos con su salida, cómo verificar el primer run real y preguntas.

| Bloque | Commit | Qué |
|---|---|---|
| 0 | `fa67243` | Medición (sitio real, runs, banco con la composición real) y diseño |
| 1 | `e6edb58` | Sitio anterior desde la caché de Actions (en **sombra** por defecto) con respaldo a Pages; formato 2 del manifiesto en `site_download` |
| 2 | `99fa38d` | `parse_day` memorizado en el build (sitio idéntico byte a byte) |
| 3 | `8470b5e` | Topes para 1.000, aviso al 80 % y regla de parada al 90 %, continuidad con un sitio anterior en formato 2 |
| 4 | — | Solo diseño (sin activar): `DISENO_ESCALA_V2.md` § 4 |
| cierre | (este commit) | Este informe y `tests/sim_escala_v2.py` (run simulado de punta a punta) |

**Lo publicado hoy no cambia:** mismos ficheros, mismas rutas, mismos bytes (prueba byte a byte del bloque 2; el bloque 1 solo cambia de dónde baja `fetch`
el sitio anterior, y está en sombra; el bloque 3 solo cambia topes y avisos del validador). Lo que sí cambia en los logs: ver § 6.

---

## 1. Bloque 1 — Sitio anterior desde la caché de Actions, con respaldo a Pages (`e6edb58`)

**Hecho.**
- `scripts/site_cache.py` (nuevo, solo biblioteca estándar, `python3 -S`): parte el sitio desplegado en `closed/v2` (diarios de años < año de
  `generated_at`) y `live/v2` (todo lo demás). Clave de `closed` por contenido: `feed2-site-closed-v1-<sha256 de la lista «ruta sha256»>`; la de `live`, por
  run. Solo copia rutas del contrato que sean ficheros normales (nunca enlaces). Escribe `ok`, `closed_key` y `closed_any` en `$GITHUB_OUTPUT`.
- `scripts/site_download.py`: `--cache-dir` (repetible), `--cache-mode use|shadow|off` (por defecto, de `FEED_USE_CACHE`: vacía → `shadow`, `true` → `use`,
  `false` → `off`; sin `--cache-dir` → `off`). En `use`, cada fichero de la caché se acepta **solo** si su longitud y su sha256 coinciden con el manifiesto de
  referencia; si no, se baja de Pages. Estados `ausente`, `al_dia`, `cdn_desfasado` (la caché es más nueva que Pages: manda la caché), `vieja` y `corrupta`
  (no se usa nada). **Respaldo:** si la referencia es la caché y Pages no sirve igual un fichero que falta, o hay un error inesperado, se borra lo bajado y se
  repite la descarga entera por el camino de siempre (`::warning::caché del sitio anterior descartada …`, `respaldo=si`). Un 404 en Pages sigue siendo «primer
  run»; un fallo de red con la referencia de Pages sigue siendo error (BE-06): la caché no tapa nada.
- Formato 2 del manifiesto (`--manifest-format auto|1|2`, por defecto `auto`): formato 1 mientras exista y quepa; si da 404 o «demasiado grande», formato 2
  (raíz + trozos, cada trozo contra la huella de la raíz; un 404 en un trozo es «sitio inconsistente», nunca «primer run»).
- `publish-feed-v2.yml` (mínimo, acciones fijadas por SHA como el resto):
  - `fetch`: 2 pasos `actions/cache/restore@55cc834… # v6.1.0` (`live` y `closed`, `restore-keys` por prefijo, `continue-on-error`, 3 min,
    `if: vars.FEED_USE_CACHE != 'false'`) antes de *Download previous site (full)*, que gana `--cache-dir … --cache-dir …` y `env FEED_USE_CACHE`.
    `fetch` **no guarda** nada en la caché del sitio.
  - Job nuevo **`cache-site`**: `needs: publish`, solo si `publish` terminó bien, `permissions: {}`, sin secretos ni código de terceros, `continue-on-error`,
    10 min. Baja el **mismo** artefacto `site-v2` que `publish` validó y desplegó, lo parte con `site_cache.py` y lo guarda con
    `actions/cache/save@55cc834… # v6.1.0`. Nadie depende de él (ni el heartbeat).
  - `publish`, `gate`, `verify` y `heartbeat`: sin cambios (huellas en `tests/test_deploy_reintento.py`). `publish` **no** usa la caché.
- README, «Activar el feed v2», punto 9: la línea de log, cuándo activarla y cómo apagarla (`FEED_USE_CACHE=false`).

**Línea de log** (paso *Download previous site (full)*):
`cache: modo=shadow|use estado=ausente|al_dia|cdn_desfasado|vieja|corrupta manifiesto=pages|cache aciertos=N bajados=N rechazados=N ausentes=N respaldo=no|si`.
**Desactivar:** variable de repo `FEED_USE_CACHE=false` (ni restaura ni guarda; el job `cache-site` se salta).

**Cifras** (servidor local, sin la latencia ni el límite de Pages: cota inferior del tiempo; las peticiones son exactas):

| Descarga full de `fetch` | 358 (banco) | 1.000 (banco) |
|---|---|---|
| Antes (sin caché) | 4.164 peticiones, 6,2 s | **falla** (topes de antes: `manifest.json` > 600 KB e `index.json` > 120 KB) |
| Después, sin caché | 4.164, 3,1-6,2 s | 11.492, 17,1 s |
| Después, caché completa | **1** petición, 1,8-1,9 s | **1**, 4,7 s |
| Después, solo años cerrados | 1.104, 3,0 s | 2.942, 8,6 s |
| Caché guardada (tar.gz como cota de zstd) | real 20-12: cerrados 12,9 MB, resto 1,8 MB | cerrados 62,7 MB, resto 7,6 MB |

En Actions, la caché de un run ocupa ~1,8 MB (resto) y los años cerrados ~13 MB **una vez** (clave por contenido): ~85 runs/semana × 1,8 MB ≈ 0,15 GB + 13 MB de
10 GB (≈ 2 %). A 1.000: ≈ 0,65 GB + 63 MB (≈ 7 %).

**Pruebas** (`tests/test_site_cache_v2.py`, 39; `tests/test_workflow_cache_v2.py`, 6): caché completa (solo se pide `manifest.json`), parcial (solo lo que
falta), manipulada (mismo tamaño, otro tamaño, enlace: se rechaza y se baja de Pages), **control negativo** (si se aceptase sin comprobar el sha256, el sitio
bajado sería otro), corrupta (JSON roto, del futuro, sin fecha, misma fecha y otro contenido: no se usa nada), ausente (idéntico al camino de siempre, mismas
peticiones), `cdn_desfasado` (se obtiene el sitio desplegado de verdad), `cdn_desfasado` con hueco (respaldo entero a Pages), vieja (solo lo que coincide),
404 sigue siendo primer run, fallo de red no se tapa, error inesperado → respaldo, sombra (mismas peticiones que sin caché) y nunca rompe, `FEED_USE_CACHE`,
CLI, formato 2 (full y validate iguales al 1, preferencias, 1 demasiado grande → 2, trozo 404, trozo manipulado, caché con formato 2), `site_cache.prepare`
(partición, clave por contenido con control negativo, enlaces y rutas fuera del contrato, salida, sin `generated_at`). Workflow: orden y forma de los pasos,
`publish` sin caché, `cache-site` solo tras publicar bien y con la misma ruta de caché, nadie espera a `cache-site`, y **quitando lo añadido el job `fetch` es
el de antes** (huella), con control negativo.

## 2. Bloque 2 — Publicar solo lo que cambia (`99fa38d`)

Lo que ya hacía el build: los años cerrados de un símbolo que no se reescribe se copian **byte a byte** (`copy_prev`); Pages despliega el sitio entero (no hay
despliegue parcial). Lo que quedaba era no volver a **calcular** lo que no cambia: el 50 % del CPU era `parse_day` (strptime de las mismas ~520 fechas en
cada símbolo). **Hecho:** `parse_day` memorizado (`functools.lru_cache`, 65.536 entradas como mucho, clave = los 10 primeros caracteres; `date` es
inmutable). Se conserva `_parse_day_uncached`.

| Build gen2 (run del día siguiente, banco, composición real) | Antes | Después |
|---|---|---|
| 358 | 3,2-4,8 s | 1,9 s |
| 1.000 | 8,4-8,6 s | 5,2-5,6 s |
| 2.000 | 17,5-20,1 s | 9,8-10,6 s |

**Sitio idéntico:** `tests/test_parse_day_memo_v2.py` genera dos runs seguidos con y sin la optimización (reloj del run fijado) y compara **todos** los ficheros
byte a byte; control negativo con un `parse_day` que se equivoca un día. En el banco de 1.000 y 2.000 (12.444 y 24.804 ficheros) solo difieren `health.json`
(su `run.duration_s`, el tiempo real del run, que cambia en cada ejecución con o sin la optimización; el resto de `health.json` es idéntico) y las huellas de los
dos manifiestos que lo listan.

## 3. Bloque 3 — Topes para 1.000 (`8470b5e`)

| Tope (`feed_v2_common`) | Antes | Ahora | Hoy, 358 reales | Banco a 1.000 | Banco a 2.000 |
|---|---|---|---|---|---|
| `MAX_REGISTRY_SYMBOLS` (y `MAX_LIST_SIZE`) | 400 | **1.000** | 36 % | 100 % | no cabe |
| `MAX_BYTES["manifest"]` | 600 KB | **1,7 MB** | 26 % | 77 % | 153 % |
| `MAX_BYTES["index"]` | 120 KB | **180 KB** | 28 % | 78 % | 157 % |
| `MAX_SITE_FILES` | 12.000 | **16.000** | 27 % | 78 % | 155 % |
| `MAX_SITE_BYTES` | 120 MB | **215 MB** | 24 % | 77 % | 154 % |
| `MAX_BYTES["health"]` | 200 KB | sin cambio | 22 % | 60 % | 119 % |
| `MAX_BYTES["manifest_root"]` | 600 KB | sin cambio | 6 % | 16 % | 32 % |

- **Avisos del validador** (`_check_headroom`, `::warning::`, nunca `/fail`): el del **50 %** como siempre y uno **nuevo al 80 %**: «topes por encima del
  80 %: NO ampliar el registro sin decisión del dueño (parada al 90 %)», que añade «PARADA ya alcanzada en …» desde el 90 %. Por encima del 100 %, error
  (sin cambio). La regla escrita: `docs/AMPLIAR_UNIVERSO.md` § 5 (con la tabla de topes).
- **`index.json` y `health.json`:** solución aditiva mínima = subir el tope de `index.json` (forma y contenido iguales); `health.json` cabe sin tocarlo. A 2.000
  no caben ninguno de los dos: trocearlos cambia el contrato → pregunta P6 (no hecho).
- **`site_download`, formato 2** (modos `full` y `validate`): ver bloque 1; el formato 1 no se retira.
- **Validador:** si el sitio anterior no trae `manifest.json` (se bajó en formato 2), la continuidad usa la raíz y sus trozos, cada trozo verificado contra su
  huella; un trozo que no casa deja el sitio anterior inutilizable (con `EXPECT_PREV`, error, como hoy).
- **Pruebas:** `tests/test_limites_escala_v2.py` (25): sitios sintéticos de 1.000 y 2.000 con los manifiestos escritos por el código real del generador y el
  perfil de ficheros del banco, **calibrados** contra lo medido con el generador completo (±3 %); a 1.000 todo < 80 % y la descarga usa el formato 1 (y sabe
  el 2); a 2.000 la descarga se niega (no publica a ciegas) y, con los tres topes de la decisión pendiente subidos, baja por el formato 2; control negativo con
  los topes viejos; avisos al 50/80/90 % por tamaño de registro; registro de 1.001 filas inválido; continuidad igual con el sitio anterior en formato 1 o 2,
  que detecta una regresión, y trozo que no casa. Tests que fijaban 400 actualizados con «REQUISITO CAMBIADO»: `test_limites_F5.py`, `test_top50_F6.py`,
  `test_activar_tramo1.py`, `test_bench_escala_v2.py`. El validador con el registro real sigue pasando (incluido en la batería completa).
- **Contrato** (`docs/CONTRATO_FEED_V2.md`, § `manifest.json`): el texto del tope (600 KB → 1,7 MB) y una advertencia para un cliente que aplique su propio tope.

**Banco tras los topes:** a 1.000 la descarga full pasa (11.492 peticiones; 1 con la caché completa). A 2.000 falla en `manifest-root.json` porque
`index.json` y `health.json` pasan de su tope: es lo esperado (2.000 es el camino demostrado, no un tope).

## 4. Bloque 4 — Camino a 2.000 (solo diseño, sin activar)

En `DISENO_ESCALA_V2.md` § 4: tiempo de Yahoo a 1.000/2.000, dos workflows con publicación serializada, opción E (años cerrados fuera del sitio por run) y
recomendación priorizada. **Lo que manda a 1.000 ya no es un tope propio sino el tiempo de Yahoo**: ~9,3 min de 13 en el run diario y ~16 min el primer run de
cada mes (caché de zona horaria vacía; aplaza símbolos). Por eso la regla de `AMPLIAR_UNIVERSO.md` pide mirar § 4 antes de pasar de ~600 filas.

## 5. Decisiones y supuestos

1. **Caché en sombra por defecto** (pregunta P1): restaura y guarda, pero baja todo de Pages y solo escribe lo que habría hecho. *Contraria:* con el respaldo,
   activarla ya sería seguro; pero la semántica real de la caché de Actions no se puede probar aquí.
2. **Caché `vieja`:** se usan solo los ficheros con la misma longitud y sha256 que Pages (byte a byte iguales a bajarlos). El encargo decía «camino actual
   completo» para una caché más vieja: lo entiendo cumplido en el resultado (nada distinto de Pages entra), pero es una lectura mía (P2).
3. **Quién guarda:** un job aparte tras `publish` y no `publish` mismo (sus pruebas fijan que el reintento del despliegue es el último paso) ni `fetch` (no
   validado y con código de terceros). «Despliegue verificado» = `publish` terminado bien (validado y desplegado, o «Pages ya sirve este sitio»); no espera a
   `verify`, que es `continue-on-error` y solo mira el CDN.
4. **Cualquier job del repo puede escribir en la caché** (también `fetch`): por eso `publish` no la usa y en `fetch` nada de la caché se acepta sin su sha256
   contra un manifiesto. El único caso en que el manifiesto de referencia sale de la caché es `cdn_desfasado`; aun así, la salida de `fetch` la valida
   `publish` contra su propia descarga de Pages (como siempre).
5. **Clave de los años cerrados por contenido:** si nada cambió, el guardado choca con una clave existente y GitHub lo anota como aviso en el paso; es lo
   normal, no un fallo.
6. **Topes derivados al ≤ 80 % con 1.000 filas** (medido con el banco, cota superior): así el primer aviso del 80 % que salta es siempre el del registro.
7. **Formato del manifiesto en `site_download`:** el 1 mientras quepa y el 2 como respaldo (P4).
8. **Supuestos no verificados:** límites gratuitos de Pages (1 GB, 100 GB/mes) y de la caché de Actions (10 GB, 7 días sin uso; la más reciente por
   `restore-keys`; ámbito por rama) tomados de informes anteriores, **docs.github.com no es accesible desde esta sesión**; 0,44 s por petición a Yahoo.

## 6. Lo que cambia en los logs (no en lo publicado)

- *Download previous site (full)*: línea nueva `cache: …` (sombra). Los pasos de restauración nuevos dirán «Cache not found» hasta que `cache-site` guarde la
  primera vez.
- Job nuevo `cache-site` (verde o, si falla, `continue-on-error`).
- *Sanity-check feed v2*: del aviso de topes que hoy sale en cada run desaparecen `MAX_BYTES[manifest] 74 %` y `MAX_REGISTRY_SYMBOLS 90 %` (ahora 26 % y
  36 %). Queda solo `MAX_BYTES[crypto_hist] 52 % (12554 de 24000)`, que ya estaba (tope que no toco; comprobado con `_check_headroom` sobre la copia del sitio
  real del 20-12). Ningún aviso del 80 %.

## 7. No hecho

- Activar la caché (`FEED_USE_CACHE=true`): queda para después del primer run real en sombra (P1).
- Trocear `index.json`/`health.json` (P6), warm escalonado (P7), caché de zona horaria sin caducidad mensual (P8, otro cambio de workflow), dos workflows,
  opción E: solo diseño (§ 4 del DISENO).
- No se puede probar aquí: Actions real (restauración por prefijo, ámbito de rama, que `cache-site` vea el artefacto, aviso de clave existente), Pages real
  (su limitador y el desfase del CDN).
- `actionlint` con shellcheck da **6 avisos de nivel info** (SC2018/SC2019, `tr 'A-Z' 'a-z'`) en `publish-feed-v2.yml`: ya estaban en `main` (comprobado con
  la versión del workflow de `fa67243`, igual a la de `main`), en pasos que no toco. Sin shellcheck, `actionlint` sale limpio. No los he cambiado (fuera de lo imprescindible).

## 8. Comandos y salidas

```
$ ruff check --select F scripts tests
All checks passed!

$ actionlint .github/workflows/*.yml        # actionlint 1.7.12; -shellcheck= para ver solo los de actionlint
(sin salida; con shellcheck: los 6 avisos info de § 7, idénticos en main)

$ python -m pytest -q        # batería COMPLETA, una sola vez, al final
3098 passed, 5 skipped, 1 warning in 391.05s (0:06:31)
# base antes de esta sesión: 3.016. Nuevos: 87 tests (39 + 6 + 17 + 25), de ellos 5 se saltan a propósito (casos solo-1.000 / solo-2.000 del
# fixture parametrizado de test_limites_escala_v2.py): 3.016 + 82 = 3.098. Ningún fallo; el aviso es de feedparser (DeprecationWarning, ya existía).
```

Barrido de privacidad del diff (`git diff 5f6e51e..HEAD`): sin ISIN (patrón `[A-Z]{2}[A-Z0-9]{9}[0-9]`), sin URL de
Supabase, sin claves (`eyJ…`, `sb_…`, `ghp_…`, `github_pat_…`, `api_key=…`), sin ids de ficha, sin correo ni identificadores del modelo, sin rutas locales.
La única coincidencia era el nombre de la rama de trabajo en la cabecera de los dos informes: quitado. Los símbolos del banco y de los tests son inventados
(`R0001`, `RC010`, `SYN…`).

Peticiones reales en los tests: `tests/conftest.py` ya bloquea, en TODA la batería, cualquier resolución o conexión que no sea
local (falla el test). Además, los 4 ficheros de tests nuevos se ejecutaron con una guardia propia de `socket` que anota cualquier intento fuera del bucle local:
`82 passed, 5 skipped … intentos de red fuera de loopback: []`. «Pages» en los tests y en el run simulado es siempre un servidor en 127.0.0.1.

### 8.1 Run simulado de punta a punta (`python tests/sim_escala_v2.py --work <banco> --n 358`)

Sitio previo en caché → descarga de `fetch` (sombra, `use`, caché manipulada, `false`) → build → descarga propia de `publish` → validación. «Pages» es un
servidor local que sirve el sitio del run anterior del banco (composición real, 358 filas). Salida literal (rutas locales sustituidas por `<tmp>`/`<banco>`):

```
== 1. cache-site del run anterior

$ python3 -S scripts/site_cache.py prepare --site <banco>/n358_real/run1/v2 --out <tmp>/site-cache --github-output
  site_cache: cerrados=3060 ficheros 52329649 bytes; vivos=1446 ficheros 7762617 bytes; año_corte=2026; ignorados=0; clave_cerrados=feed2-site-closed-v1-4c83e58d8aba512b4f25d3922b47c1675e3cd16228737b1d6d38a15a93c0b940
  -> código 0 (prepare)
  GITHUB_OUTPUT: ok=true | closed_key=feed2-site-closed-v1-4c83e58d8aba512b4f25d3922b47c1675e3cd16228737b1d6d38a15a93c0b940 | closed_any=true

== 2. fetch: descarga del sitio anterior

$ python3 scripts/site_download.py --base-url http://127.0.0.1:<puerto> --mode full --cache-dir <tmp>/site-cache/live/v2 --cache-dir <tmp>/site-cache/closed/v2 --dest <tmp>/prev_sombra/v2
  sitio anterior: 4164 ficheros, 59566528 bytes, 3.3 s (modo full)
  descarga: peticiones=4164 reintentos=0 http429=0 pausa_global_s=0.0 espera_hilos_s=0.0 reutilizados=0 hilos_inicio=8 hilos_min=8 hilos_final=8 segundos=3.3
  cache: modo=shadow estado=al_dia manifiesto=pages aciertos=4163 bajados=0 rechazados=0 ausentes=0 respaldo=no
  -> código 0 (sombra (FEED_USE_CACHE vacía))

$ python3 scripts/site_download.py --base-url http://127.0.0.1:<puerto> --mode full --cache-dir <tmp>/site-cache/live/v2 --cache-dir <tmp>/site-cache/closed/v2 --dest <tmp>/prev_site/v2
  sitio anterior: 4164 ficheros, 59566528 bytes, 1.7 s (modo full)
  descarga: peticiones=1 reintentos=0 http429=0 pausa_global_s=0.0 espera_hilos_s=0.0 reutilizados=0 hilos_inicio=8 hilos_min=8 hilos_final=8 segundos=1.7
  cache: modo=use estado=al_dia manifiesto=pages aciertos=4163 bajados=0 rechazados=0 ausentes=0 respaldo=no
  -> código 0 (caché activada (FEED_USE_CACHE=true))

$ python3 scripts/site_download.py --base-url http://127.0.0.1:<puerto> --mode full --dest <tmp>/prev_bad/v2 --cache-dir <tmp>/site-cache-bad/live/v2 --cache-dir <tmp>/site-cache-bad/closed/v2
  sitio anterior: 4164 ficheros, 59566528 bytes, 1.7 s (modo full)
  descarga: peticiones=2 reintentos=0 http429=0 pausa_global_s=0.0 espera_hilos_s=0.0 reutilizados=0 hilos_inicio=8 hilos_min=8 hilos_final=8 segundos=1.7
  cache: modo=use estado=al_dia manifiesto=pages aciertos=4162 bajados=1 rechazados=1 ausentes=0 respaldo=no
  -> código 0 (caché con un fichero manipulado)
  sitio bajado con la caché manipulada idéntico al bueno: True

$ python3 scripts/site_download.py --base-url http://127.0.0.1:<puerto> --mode full --cache-dir <tmp>/site-cache/live/v2 --cache-dir <tmp>/site-cache/closed/v2 --dest <tmp>/prev_off/v2
  sitio anterior: 4164 ficheros, 59566528 bytes, 3.1 s (modo full)
  descarga: peticiones=4164 reintentos=0 http429=0 pausa_global_s=0.0 espera_hilos_s=0.0 reutilizados=0 hilos_inicio=8 hilos_min=8 hilos_final=8 segundos=3.1
  -> código 0 (FEED_USE_CACHE=false)

== 3. fetch: build del run siguiente sobre el sitio anterior bajado con caché
  altcoin season (sombra, 90 d a 2026-10-26): propio — (n=0, superan a BTC —, insufficient_history) | v1: no disponible en este run (FEED_V1_PATH sin fijar o ilegible)
  historial cripto: 75 monedas (0 con punto de hoy), 0 retiradas; relleno: 0 de 0 llamadas; cobertura mín./mediana 367/367 días
  estadísticas (p.json): 295 candidatas, 0 tocaban; 0 acciones y 0 no acciones escritas, 0 conservadas por venir peores, 0 fallidas, 0 aplazadas; 295 de antes sin cambios
  stats: {'due': 318, 'updated': 318, 'backfilled': 0, 'crypto': 250}
  frente al build desde el sitio anterior original (sin caché): 4506 ficheros; distintos: ['health.json', 'manifest-root.json', 'manifest.json']; health.json igual salvo duration_s: True

== 4. publish: descarga propia (validate, sin caché) y validación

$ python3 scripts/site_download.py --base-url http://127.0.0.1:<puerto> --dest <tmp>/publish_prev/v2 --mode validate --github-env
  sitio anterior: 1021 ficheros, 11224767 bytes, 0.8 s (modo validate)
  descarga: peticiones=1021 reintentos=0 http429=0 pausa_global_s=0.0 espera_hilos_s=0.0 reutilizados=0 hilos_inicio=8 hilos_min=8 hilos_final=8 segundos=0.8
  -> código 0 (validate)
  GITHUB_ENV: EXPECT_PREV=true

$ python3 scripts/sanity_check_v2.py --site <tmp>/site/v2 --registry <tmp>/registry.json --prev <tmp>/publish_prev/v2 --today 2026-10-27
  OK v2: 4506 ficheros, 0 avisos
  -> código 0 (sanity_check_v2)

RESULTADO: OK
```

## 9. Plan de verificación del primer run real

**Run 1** (tras fusionar, con `FEED_USE_CACHE` sin poner):
1. `fetch` → *Restore previous site cache (live)* y *(closed years)*: «Cache not found for input keys: …» (aún no hay nada). No falla.
2. *Download previous site (full)*: `descarga: peticiones≈3.950 … http429=0` (como hoy) y `cache: modo=shadow estado=ausente manifiesto=pages aciertos=0
   bajados=0 rechazados=0 ausentes=… respaldo=no`.
3. `publish`: igual que hoy. *Sanity-check feed v2*: la línea «topes por encima del 50 %» solo con `MAX_BYTES[crypto_hist] 52 %` (ya no `manifest` ni
   `MAX_REGISTRY_SYMBOLS`) y ninguna línea «topes por encima del 80 %».
4. `cache-site`: `site_cache: cerrados≈2.960 ficheros ≈43,7 MB; vivos≈990 …; año_corte=2026; ignorados=0; clave_cerrados=feed2-site-closed-v1-…` y en los dos
   pasos de guardado «Cache saved with key: feed2-site-live-v1-<run_id>-<intento>» / «… feed2-site-closed-v1-…».
5. `health.json` publicado: mismos campos que ayer; `counts.published` igual; `run.yahoo_rate_limited = 0`; `run.duration_s` algo menor (CPU).

**Run 2:**
1. Restauración: «Cache restored from key: feed2-site-live-v1-<run anterior>» y «… feed2-site-closed-v1-…».
2. `cache: modo=shadow estado=al_dia manifiesto=pages aciertos≈3.950 bajados=0 rechazados=0 ausentes=0 respaldo=no` (o `cdn_desfasado` si el run empieza a
   menos de 10 min del despliegue anterior; o `vieja` + `bajados` pequeño si el guardado del run anterior falló).
3. Si dos o tres runs dicen `al_dia`/`cdn_desfasado` con `rechazados=0` → `FEED_USE_CACHE=true` (P1). A partir de ahí: `cache: modo=use … aciertos≈3.950`,
   `descarga: peticiones=1` (o pocas), y *Download previous site (full)* en segundos.
4. **Señales de alarma:** `rechazados` > 0 de forma sostenida, `estado=corrupta`, `respaldo=si` o un `::warning::caché del sitio anterior descartada`: no rompen el
   run (baja todo de Pages), pero hay que mirarlo antes de activar. Para apagar: `FEED_USE_CACHE=false`.

## 10. Preguntas

Las que pueden cambiar lo publicado van primero y marcadas.

- **Q1 (puede cambiar lo publicado).** Con los topes nuevos el validador acepta publicar `manifest.json` hasta 1,7 MB e `index.json` hasta 180 KB. Hoy no
  cambia nada (26 % y 28 %), pero **¿el cliente del dueño (repo privado) aplica topes propios a esos ficheros (600 KB / 120 KB)?** Si sí, hay que subirlos allí
  antes de pasar de ~450 filas. No he podido comprobarlo (repo privado fuera de esta sesión).
- **Q2 (puede cambiar lo publicado).** Con la caché activada y en estado `cdn_desfasado`, `fetch` construye sobre el sitio que se desplegó de verdad y no sobre
  el que aún sirve el CDN. Es lo correcto (y lo que habría pasado sin el desfase), pero cambia la base del sitio siguiente respecto a hoy en ese caso concreto.
  ¿De acuerdo? (Se activa solo con P1.)
- **P1.** ¿Activo la caché (`FEED_USE_CACHE=true`) tras dos o tres runs reales en sombra con `estado=al_dia` y `rechazados=0`, o la quieres activada ya?
- **P2.** Caché `vieja`: ¿vale usar solo los ficheros idénticos a Pages (lo hecho) o prefieres ignorarla entera?
- **P3.** El desfase del CDN puede seguir tumbando la descarga `validate` de `publish` (no usa la caché a propósito). ¿Aceptas el riesgo residual o hago que
  `publish` espere y reintente si Pages sirve un manifiesto más viejo que el del artefacto? (Cambio de workflow: no lo hago sin tu sí.)
- **P4.** `site_download`: formato 1 mientras quepa y el 2 como respaldo (lo hecho), o el 2 siempre que exista (+341 peticiones por run hoy sin caché).
- **P5.** El aviso del 80 % (y el del 50 %) son `::warning::`. ¿Los quieres también en Healthchecks (`/fail` «degraded»)?
- **P6.** `index.json` y `health.json` troceados (aditivo, versionado) antes de ~1.300 filas: ¿lo diseño en la próxima sesión? Cambia el contrato.
- **P7.** Warm escalonado antes de pasar de ~800 filas: ¿lo implemento?
- **P8.** Caché de zona horaria sin caducidad mensual (cambio de `publish-feed-v2.yml` fuera de los bloques 1-2): ¿lo hago?
