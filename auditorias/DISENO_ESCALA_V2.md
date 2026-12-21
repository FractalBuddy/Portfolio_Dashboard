# DISENO_ESCALA_V2 — Medición y diseño para 1.000 símbolos (y camino a 2.000)

Rama `claude/youthful-franklin-cwq13w`, base `main` `5f6e51e`. Bloque 0 del encargo «infraestructura para 1.000 símbolos»: **solo medición y diseño**. El registro no
cambia (358 filas) y no se toca ningún script en este commit; solo el banco (`tests/bench_escala_v2.py` gana `--mix real`) y un banco nuevo de fases
(`tests/bench_fases_v2.py`).

**Fuentes de las cifras** (cada número de abajo lleva su origen):

- **[real]** el sitio publicado, bajado entero desde esta sesión el 21-12-2026 con el propio `site_download.py` (Pages sí es accesible desde aquí):
  `generated_at 2026-12-20T21:57:19Z`, 3.952 peticiones en 59,0 s, **0 respuestas 429**. Más `manifest-root.json` y `crypto/h-manifest.json` (2 peticiones).
- **[runs]** los 25 runs de `publish-feed-v2.yml` del 13 al 20-12-2026 (API de Actions: duración de cada paso y las líneas `descarga:` y `v2:` de los logs).
- **[banco]** `tests/bench_escala_v2.py --mix real` (registro sintético con el reparto del real, p.json y crypto/h en régimen, Yahoo y CoinGecko simulados,
  sin red) y `tests/bench_fases_v2.py` (descarga contra un servidor local, zip del artefacto, tar.gz de la caché). Es una **cota superior**: las series
  sintéticas no tienen festivos ni huecos (diario +17 % de bytes frente al real) y todos los símbolos tienen 10 años completos.

---

## 1. Lo que hay hoy (358 filas: 340 de Yahoo, 18 cripto)

### 1.1 Sitio publicado [real] frente al banco a 358 [banco]

| | Real (20-12) | Banco `--mix real` 358 | Tope | % del tope (real) |
|---|---|---|---|---|
| Ficheros del sitio (todo lo que cuenta el validador) | **4.293** (3.951 de datos + 342 de manifiestos) | 4.506 | 12.000 | **36 %** |
| Bytes del sitio | **50,8 MB** (49,84 MB de datos + 0,94 MB de manifiestos) | 60,1 MB | 120 MB | **42 %** |
| `manifest.json` (formato 1) | **445.837 B** | 473.312 B | 600.000 | **74 %** |
| `index.json` | 50.701 B (gzip -6: 5.754 B) | 50.243 B | 120.000 | 42 % |
| `health.json` | 43.384 B | 43.227 B | 200.000 | 22 % |
| `manifest-root.json` | 34.179 B | 34.634 B | 600.000 | 6 % |
| Trozo de manifiesto mayor | 1.522 B | 1.551 B | 4.000 | 38 % |
| Registro | 358 | 358 | 400 | **89,5 %** |
| Diario (`d/<AAAA>.json`) | 3.302 ficheros, 48,63 MB | 3.400, 57,08 MB | — | — |
| … de ellos años cerrados (< 2026) | **2.963 ficheros, 43,69 MB (88 % de los bytes del sitio)** | 3.060, 52,33 MB | — | — |
| `p.json` | 180 (236 KB; 1.311 B de media; aún rellenándose: 277 candidatos) | 295 (353 KB) | — | — |
| `crypto/h/*.json` | 75 (216 KB; 2 días de historial) | 75 (827 KB; 367 días: régimen) | — | — |

El encargo hablaba de «ficheros ≈3.830»: esa cifra no cuenta los 342 manifiestos de formato 2 (raíz + 339 trozos + el del grupo cripto), que **sí** cuentan para
`MAX_SITE_FILES` en el validador. Con ellos son 4.293 (36 %).

### 1.2 Coste de cada fase del job `fetch` [runs]

Runs con trabajo y `fetch` correcto (17 de 21; los otros 4 fallaron en la descarga, ver abajo):

| Paso | Mínimo | Mediana | Máximo | Notas |
|---|---|---|---|---|
| Instalar dependencias | 10 s | 13 s | 15 s | — |
| **Descargar el sitio anterior (full)** | **12 s** | **33 s** | **57 s** | 3.696-3.892 peticiones; **0 × 429** desde el arreglo de FIXES_SITE_DOWNLOAD_429 |
| **Build** (`feed_v2.py`) | **50 s** | **131 s** | **336 s** | lo domina Yahoo: run horario (solo hot) 339 peticiones HTTP; run diario (hot+warm) 608 |
| Subir el artefacto | 3 s | 4 s | 6 s | ~50 MB |
| Job `publish`: descarga `validate` | 3 s | 6 s | 25 s | 1.015-1.018 peticiones |
| Job `publish`: validar / desplegar | 2-6 s / 5-7 s | | | |

**Los 4 fallos de descarga del job `fetch`** (de sus logs): 3 × `HTTP 429 tras 4 intentos` (16, 18 y 18-12, **antes** del arreglo del 429) y 1 × `s/AUDUSD=X/d/2026.json
no coincide con el manifiesto` (18-12 16:56, **6 min después** del despliegue de las 16:52: Pages servía ya el manifiesto nuevo y aún el fichero viejo). Es el
«fallo transitorio entre runs forzados cercanos» del encargo. **1 de cada 21 runs** en esta semana.

Composición del tiempo del build (cProfile, banco a 358, run del día siguiente; Yahoo simulado responde al instante): de 4,8 s de CPU, **~50 % es
`parse_day` (strptime)** en la comprobación de huecos de `update_symbol` (`max(... parse_day(b) - parse_day(a) ...)` sobre los ~2 años recientes de cada
símbolo, que se vuelven a parsear en cada run); copiar del sitio anterior 0,5 s; manifiestos 0,3 s. En real el CPU es una fracción pequeña del build (Yahoo:
~0,44 s por petición HTTP).

### 1.3 Cuánto ahorraría la caché [banco, local]

| N | Descarga full sin caché | Con caché al día (todo de la caché) | Con caché solo de años cerrados | Artefacto (zip) | tar.gz años cerrados / resto |
|---|---|---|---|---|---|
| 358 | 4.164 peticiones, 6,2 s | **1 petición**, 1,9 s | 1.104 peticiones, 3,0 s | 26,5 MB, 3,0 s | 22,5 MB / 2,9 MB |
| 1.000 | **falla** (ver §2) | falla | falla | 73,6 MB, 6,7 s | 62,7 MB / 7,6 MB |
| 2.000 | **falla** | falla | falla | 147 MB, 12,8 s | 125,5 MB / 15,0 MB |

El sitio **real** comprime mejor que el sintético: tar.gz del sitio entero 15,1 MB (30 %) frente a 42 % en el banco. Las tallas de caché de abajo usan el 30 %.

---

## 2. Tabla de techos revisada (1.000 / 2.000 / 5.000)

Proyección con la composición actual. «banco» = medido con `--mix real`; «real×» = cifra real de hoy escalada por filas (358 → N); 5.000 = pendiente del banco
entre 1.000 y 2.000. **Negrita** = rompe; ⚠ = pasa del 80 %.

| Techo | Hoy (358, real) | 1.000 | 2.000 | 5.000 | Con los topes de hoy se rompe hacia |
|---|---|---|---|---|---|
| `MAX_REGISTRY_SYMBOLS` (400) | 89,5 % ⚠ | **250 %** | — | — | 401 |
| `manifest.json` (600 KB) | 74 % | **1,31 MB** (banco) / 1,25 MB (real×) | **2,60 MB** | **6,5 MB** | ~480 filas (real×) |
| `site_download.py` puede bajar el sitio anterior | sí | **no** (manifest > 600 KB y la entrada de `index.json` > 120 KB) | no | no | ~480 filas: **para el job `fetch`** |
| `index.json` (120 KB) | 42 % | **140 KB** (gzip ~16 KB) | **282 KB** | **706 KB** | ~850 |
| `health.json` (200 KB) | 22 % | 120 KB (60 %) | **238 KB** | **595 KB** | ~1.670 |
| `manifest-root.json` (600 KB) | 6 % | 95 KB (16 %) | 190 KB (32 %) | 472 KB (79 %) | ~6.300 |
| Ficheros (12.000) | 36 % | **12.444** (banco) / 11.990 (real×, 99,9 %) ⚠ | **24.804** | **61.900** | ~1.000 |
| Bytes (120 MB) | 42 % | **166 MB** / 142 MB | **332 MB** | **829 MB** | ~850 (real×) |
| Pages publicado (1 GB, límite de GitHub) | 5 % | 14-17 % | 28-33 % | **~83 %** ⚠ | ~6.000 |
| Descarga full sin caché (peticiones / tiempo con el ritmo real 65-310 pet/s) | 3.700 / 12-57 s | 11.500 / 37-177 s | 22.900 / 74-352 s (⚠ **al borde del presupuesto de 360 s**) | 57.000 / **> 360 s** | ~2.000 |
| Ancho de banda de Pages por la descarga del CI (100 GB/mes blando; 16 runs/día, gzip 30 %) | ~7 GB (7 %) | ~20 GB | ~40 GB | **~100 GB** | ~5.000 |
| Yahoo, run diario (hot+warm+perfiles), HTTP / tiempo a 0,44 s | 608 / ~4,5 min | ~1.270 / **~9,3 min (72 % de 13)** | ~2.300 / **~16,8 min (> 13 min: se aplazan símbolos)** | ~5.400 / **~39 min (> timeout 25)** | ~1.400 |
| Yahoo, run horario (solo hot + perfiles) | 339 / ~2,5 min | ~514 / ~3,8 min | ~790 / ~5,8 min | ~1.610 / ~11,8 min | ~5.500 |
| Yahoo, **primer run del mes** (caché de zona horaria vacía: +1 `chart:1d` por símbolo) | +340 / +2,5 min | **+950 / +7 min ⇒ ~16 min (> 13)** | +1.900 | +4.750 | ~800 (solo ese run) |
| Caché del sitio en Actions (10 GB/repo, 7 días sin uso), una entrada por run, ~85 runs/semana | 1,3 GB (13 %) | 3,6 GB (36 %) | **7,1 GB (71 %)** | **18 GB (rompe)** | ~2.800 |
| … partida en «años cerrados» (por contenido) + «resto» (por run) | 0,2 GB | 0,6 GB | 1,3 GB | 3,2 GB (32 %) | > 10.000 |
| CPU del build / validación (banco, local) | 4,8 s / 3,7 s | 8,4 s / 10,4 s | 16,4 s / 21,4 s | ~41 s / ~54 s | — |

Supuestos no verificados (marcados aquí, no en cada celda): 0,44 s por petición a Yahoo (medido como media de los runs de esta semana, con las pausas de
`_yf_pace`; Yahoo puede ser más lento al crecer); 16 runs/día en sesión (el disparador externo cada ~60 min; esta semana hubo ~3/día); el ritmo de Pages de
65-310 peticiones/s (los runs de esta semana; GitHub no documenta su limitador); los límites gratuitos de Pages (1 GB, 100 GB/mes) y de la caché de Actions
(10 GB, 7 días) están tomados de los informes anteriores (`FIXES_MANIFEST_ESCALA.md` §1, `FIXES_SITE_DOWNLOAD_429.md` §7): **docs.github.com no es accesible
desde esta sesión**, no los he vuelto a comprobar. Los minutos de Actions son gratis en repos públicos con runners estándar (mismo origen).

**Orden en que se rompe al crecer, con los topes de hoy:** registro (401) → `manifest.json` (~480 filas), que además **para el job `fetch`** →
`index.json` y bytes del sitio (~850) → ficheros (~1.000) → Yahoo en el primer run del mes (~800, solo aplaza) y en el run diario (~1.400) → `health.json` (~1.670) →
descarga sin caché (~2.000) → caché sin partir (~2.800) → Pages 1 GB y su ancho de banda (~5.000-6.000).

**¿Contradice algo del encargo?** Dos matices, ninguno lo bastante grave como para parar (van como decisiones y preguntas):

1. *«`site_download.py` debe usar el formato 2 cuando esté»*: medido, el formato 2 **cuesta más peticiones** que el 1 (una raíz + un trozo por símbolo: +341 hoy,
   +951 a 1.000), no menos; ahorra bytes (~0,4 MB hoy), no peticiones, y lo que limita Pages son peticiones. Decisión en §3.3.
2. *«`health.json` se acerca a su tope a 1.000»*: medido, a 1.000 pesa 120 KB = **60 %**: no hace falta subirlo para 1.000 (sí para 2.000).

---

## 3. Diseño elegido por punto

### 3.1 Bloque 1 — Sitio anterior desde la caché de Actions (§7.3-B), con respaldo al CDN

**Elegido: caché en dos partes guardada por un job nuevo tras el despliegue; `site_download.py` la usa fichero a fichero contra el manifiesto, y en sombra por
defecto.**

- **Qué se guarda.** El artefacto `site-v2` que el job `publish` acaba de validar y desplegar (es exactamente lo publicado; `publish` solo le añade `.nojekyll`).
  Un script nuevo de solo biblioteca estándar (`scripts/site_cache.py`) lo parte en dos carpetas:
  - **`closed/`**: los años cerrados (diario de años anteriores al de `generated_at`). Clave `feed2-site-closed-v1-<sha256 de la lista (ruta, sha256)>`: cambia
    solo si cambia algún año cerrado (un alta, un rebase, enero). Si la clave ya existe, el guardado no hace nada.
  - **`live/`**: todo lo demás, manifiestos incluidos. Clave `feed2-site-live-v1-<run_id>-<intento>`.
  - Por qué partida: el 88 % de los bytes son años cerrados y casi nunca cambian; sin partir, a 2.000 símbolos la caché ocuparía el 71 % de los 10 GB (tabla §2).
- **Quién guarda.** Un **job nuevo `cache-site`** que depende de `publish` y solo corre si `publish` terminó bien (validado **y** desplegado, o «Pages ya sirve
  este sitio»): permisos `{}`, sin secretos, sin código de terceros (checkout de `scripts/`, `download-artifact`, `python3 -S`, `actions/cache/save`), todo con
  `continue-on-error`. No toca `publish` (sus pruebas fijan que el reintento del despliegue es el último paso) ni el heartbeat: si el guardado falla, el run
  sigue verde y el siguiente usa el camino de siempre.
- **Quién usa.** Solo el job `fetch`: restaura las dos partes (`restore-keys` por prefijo: la más reciente) y llama a `site_download.py --cache-dir ...`.
  **El job `publish` no usa la caché** (su descarga `validate` sigue saliendo de Pages): cualquier job del repo puede escribir entradas en la caché (también
  `fetch`, que ejecuta código de terceros), así que la caché no puede ser de fiar para el job que decide publicar. Para `fetch` no cambia nada: su salida ya es
  «no fiable» y la valida `publish` contra su propia descarga.
- **Cómo se usa (modo `use`).** Se baja **siempre** el manifiesto de Pages. Estado de la caché frente a él (por `generated_at`):

  | Estado | Cuándo | Manifiesto de referencia | Qué se usa de la caché |
  |---|---|---|---|
  | `ausente` | no se restauró nada, o no hay manifiesto en `live/` | Pages | ficheros con la huella de Pages (p. ej. solo `closed/`) |
  | `al_dia` | misma `generated_at` y mismos ficheros | Pages | todo lo que coincida en longitud y sha256 |
  | `cdn_desfasado` | la caché es **más nueva** que lo que sirve Pages (max-age=600 tras un despliegue) | **la caché** | todo lo que coincida; lo que falte se pide a Pages y se verifica contra la caché |
  | `vieja` | la caché es más antigua (el guardado del último run falló) | Pages | solo lo que coincida en longitud y sha256 con Pages |
  | `corrupta` | manifiesto ilegible, sin fecha, a más de 10 min en el futuro, o distinto con la misma fecha | Pages | **nada** |

  Un fichero de la caché se acepta **solo** si su longitud y su sha256 coinciden con el manifiesto de referencia; si no, cuenta como `rechazados` y se baja de
  Pages. Lo que la caché tenga de más (un símbolo retirado) no se copia: solo se copia lo listado. **Respaldo automático**: si el manifiesto de referencia es
  el de la caché y Pages no sirve igual un fichero que falta, o hay cualquier error inesperado en este camino, se borra lo descargado y se repite la descarga
  **entera por el camino de siempre**: nunca peor que hoy. Un 404 en el manifiesto de Pages sigue siendo «primer run» (o fallo con `FEED_V2_INITIALIZED`): la
  caché no puede sustituir a un Pages vacío.
- **Desfase del CDN.** En `fetch` queda resuelto en el caso que falló el 18-12 (run a los 6 min de un despliegue): la caché guardada por ese despliegue es más
  nueva que lo que sirve Pages ⇒ manda la caché. **No** se resuelve en la descarga `validate` del job `publish` (sigue saliendo de Pages, por lo dicho
  arriba): ahí el riesgo sigue siendo el de hoy (~1.000 peticiones en vez de 3.700, mismo reintento único). Pregunta P3.
- **Por defecto en SOMBRA.** `FEED_USE_CACHE` (variable de repo): vacía = **sombra** (restaura, guarda y escribe en el log lo que habría hecho, pero la descarga
  es la de siempre), `true` = usar, `false` = apagado (ni restaura ni guarda). Justificación: el beneficio está medido (de ~3.700 peticiones a 1 en el caso
  normal, y el fallo del 18-12 desaparece), pero la semántica de la caché de Actions (prefijos, ámbito de rama, que el job nuevo vea el artefacto) **no se
  puede probar desde aquí**. Con la sombra, el primer run real demuestra en el log (`cache: modo=shadow estado=al_dia ... aciertos=N`) que la caché está y
  coincide, sin cambiar nada; después el dueño pone `FEED_USE_CACHE=true`.
- **Coste.** Restaurar ~15 MB (hoy) / ~45 MB (1.000) / ~90 MB (2.000) y guardar lo mismo en el job nuevo: segundos. Almacenamiento §2: 0,2 / 0,6 / 1,3 GB.

**Descartadas:** (a) *guardar la caché en el job `fetch`* al final del build: lo guardado no estaría validado ni desplegado (el encargo lo prohíbe) y lo escribiría
el job con código de terceros; (b) *guardar en `publish` tras desplegar*: cambiaría el job que publica y sus pruebas (el reintento debe ser el último paso);
(c) *una sola caché del sitio entero por run*: 71 % de la cuota a 2.000 símbolos; (d) *usar la caché también en `publish`*: la caché no es de fiar para el
job que publica; (e) *peticiones condicionales (ETag/304)*: un 304 sigue siendo una petición, que es lo que limita Pages; (f) *activarla por defecto*:
razonable con el respaldo, pero sin un run real que lo confirme prefiero la sombra (P1).

### 3.2 Bloque 2 — «Publicar solo lo que cambia»

Lo que **ya** hace hoy `feed_v2.py --prev`: los años cerrados de un símbolo que no se reescribe se copian **byte a byte** (`copy_prev`, `shutil.copyfile`); solo se
reescriben el año en curso, el anterior en enero-febrero, los años de un alta o de un rebase. Los cold y los que no tocan se copian enteros. El validador
comprueba que ningún año cerrado cambie de sha256 (regla de continuidad). Pages despliega el sitio entero (no hay despliegue parcial), así que «solo lo que
cambia» se reduce a: no volver a calcular lo que no cambia.

**Elegido:** memorizar `parse_day` (función pura de los 10 primeros caracteres de su argumento; las mismas ~520 fechas se repiten en todos los símbolos): es el
50 % del CPU del build medido. **Descartado:** reutilizar el sha256 de la caché o del manifiesto anterior para los ficheros copiados (0,3 s de 4,8 s a 358;
y añade un modo de fallo nuevo si el `--prev` no estuviera verificado); enlaces duros en vez de copias (una escritura posterior por la misma ruta
modificaría también el sitio anterior). Prueba exigida: el sitio es idéntico byte a byte con y sin la optimización.

### 3.3 Bloque 3 — Topes para 1.000 y manifiesto por trozos

- **Regla para los topes derivados:** con el registro lleno (1.000 filas, el 100 % de su tope) cada tope derivado debe quedar **por debajo del 80 %** medido con
  el banco (cota superior), para que el primer aviso que salte sea siempre el del registro. Valores (redondeados al alza lo justo):

  | Tope | Hoy | Valor a 1.000 (banco) | Nuevo | % a 1.000 | Cambia |
  |---|---|---|---|---|---|
  | `MAX_REGISTRY_SYMBOLS` | 400 | 1.000 | **1.000** | 100 % | sí (pedido) |
  | `MAX_BYTES["manifest"]` | 600.000 | 1.305.643 | **1.700.000** | 77 % | sí |
  | `MAX_BYTES["index"]` | 120.000 | 140.442 | **180.000** | 78 % | sí |
  | `MAX_SITE_FILES` | 12.000 | 12.444 | **16.000** | 78 % | sí |
  | `MAX_SITE_BYTES` | 120 MB | 166,3 MB | **215 MB** | 77 % | sí |
  | `MAX_BYTES["health"]` | 200.000 | 119.566 | 200.000 | 60 % | no |
  | `MAX_BYTES["manifest_root"]` | 600.000 | 95.197 | 600.000 | 16 % | no |
  | `MAX_LIST_SIZE` (= registro) | 400 | — | 1.000 | — | sí (es la misma constante) |
  | Resto (`daily`, `latest`, `profile`, `crypto_hist`…) | — | no dependen de N | igual | — | no |

  Hoy (358 reales) quedan: registro 36 %, manifest 26 %, index 28 %, ficheros 27 %, bytes 24 % (ningún aviso; hoy salta el del registro al 89,5 %).
- **Avisos:** al 50 % (ya existe, una línea `::warning::`) y **al 80 % una línea aparte** («≥ 80 %: no ampliar sin decisión; regla de parada al 90 %»), también
  `::warning::` (no `/fail` de Healthchecks, P5); por encima del 100 %, error (ya existe). La regla de parada al 90 % queda escrita en `docs/AMPLIAR_UNIVERSO.md`.
- **`index.json` y `health.json`.** El cliente actual lee `index.json` entero; **cualquier** forma de trocearlo o compactarlo cambia lo que lee. Lo mínimo y
  aditivo es **subir su tope** (justificado: con gzip de Pages pesa ~11 % de lo crudo: ~16 KB en el cable a 1.000). Para pasar de ~1.300 filas propongo
  (NO implementado, P6) un `index-root.json` aditivo versionado con trozos por nivel o por letra. `health.json` no se toca (60 % a 1.000).
- **Manifiesto formato 2 en `site_download.py`.** Implementado, con esta preferencia (`--manifest-format auto`, por defecto): **formato 1 mientras exista y quepa
  en su tope; si da 404 o «demasiado grande», formato 2** (raíz + trozos verificados contra la raíz; un trozo que ya está en la caché o en `--dest` con su huella no
  se pide). Así el CI deja de **depender** del monolito (si se retira o pasa del tope, sigue funcionando) sin pagar +341 peticiones por run (+951 a 1.000)
  mientras exista. El validador lee la lista de ficheros del sitio anterior del formato 2 si no hay `manifest.json`. *Contraria:* el encargo pedía usar el
  formato 2 siempre que esté; con la caché activa los trozos salen de la caché y el coste extra sería pequeño en `fetch`, pero no en `publish`. P4.
- **El formato 1 se sigue publicando** (no se retira); el aviso del validador que dice cuándo pasar al formato 2 se mantiene.

### 3.4 Bloque 4 — Camino a 2.000 y más (solo diseño)

Ver §4.

---

## 4. Camino a 2.000 y más (diseño, SIN activar)

### 4.1 (a) Tiempo de Yahoo a 1.000 / 2.000

| | 1.000 | 2.000 |
|---|---|---|
| Run horario (solo hot) | ~514 HTTP, ~3,8 min | ~790 HTTP, ~5,8 min |
| Run diario (hot + todos los warm + perfiles) | ~1.270 HTTP, **~9,3 min** (72 % de 13 min) | ~2.300 HTTP, **~16,8 min > 13** (se aplazan warm: no rompe, retrasa) |
| Primer run del mes (sin caché de zona horaria) | **~16 min > 13** (solo ese run aplaza) | ~31 min (> timeout 25 si no aplazase) |
| Margen frente al timeout del job (25 min) | holgado | justo en el primer run del mes |

**Cadencias propuestas** (cambian cuándo se refresca cada símbolo ⇒ OK del dueño, P7):
1. **Warm escalonado** como ya hace `p.json`: cada run refresca como mucho ceil(warm / runs al día) warm por orden de antigüedad, en vez de todos en el primer run
   tras 20 h. A 2.000 con ~8 runs en sesión: ~200 warm por run ⇒ ~990 HTTP ⇒ ~7,3 min. Sigue siendo «una vez al día» por símbolo.
2. **Caché de zona horaria anual o sin caducidad** (hoy, clave por mes): quita el pico de +1 petición por símbolo el primer run de cada mes. Cambio del
   workflow fuera de los bloques 1-2: no hecho (P8).
3. Cold sigue semanal; hot no cambia.

**429 de Yahoo:** el límite no está documentado; esta semana 0 × 429 con ~600 peticiones por run. Duplicar las peticiones por run duplica la exposición: el
escalonado (1) la reparte en el día en vez de concentrarla.

### 4.2 (b) Dos workflows (Europa/Asia y América) con publicación serializada

Cada uno refresca su mitad del registro (por sufijo de bolsa) y **copia la otra mitad del sitio anterior**, como hoy se copian los cold; comparten el grupo de
concurrencia `publish-feed-v2` (GitHub solo deja un run pendiente por grupo: uno de los dos puede quedarse fuera si se solapan). Con la caché del bloque 1 cada
uno parte del sitio que dejó el otro. Resuelve el **tiempo de Yahoo** (cada mitad con su presupuesto de 13 min y a la hora de cierre de su bolsa). **No**
resuelve ficheros, bytes ni manifiestos (el sitio sigue siendo uno). Riesgos: dos desplegadores del mismo sitio (el validador ya compara con el anterior),
doble de despliegues de Pages, un run pendiente descartado por la concurrencia. Alternativa más barata con el mismo efecto: un solo workflow con una entrada
`region` que el disparador externo alterne.

### 4.3 (c) Opción E: años cerrados fuera del sitio por run

Servir los años cerrados desde un origen inmutable aparte (otro repo con su propio Pages, o una rama servida por jsDelivr como v1) y publicar en el sitio por
run solo lo vivo. Resuelve ficheros (−75 %), bytes (−88 %), caché, artefacto y descarga; el sitio por run quedaría en ~40 MB a 2.000 y ~100 MB a 5.000.
Coste: **dos orígenes en el cliente** (cambio de contrato, versión nueva), un segundo proceso de publicación con su propia validación y la transición de los años
ya publicados. Riesgo: que un año cerrado cambie (rebase) y haya que republicarlo en el origen inmutable.

### 4.4 Qué resuelve cada opción

| Techo | Caché (B1) | Topes (B3) | Warm escalonado | Dos workflows | Opción E |
|---|---|---|---|---|---|
| Registro / manifest / index / ficheros / bytes hasta 1.000 | — | **sí** | — | — | parcial |
| Descarga del sitio anterior (peticiones, 429, desfase del CDN) | **sí** | — | — | — | sí |
| Yahoo a 2.000 (13 min) | — | — | **sí** | **sí** | — |
| Ficheros/bytes a 2.000 (16.000 / 215 MB) | — | subirlos otra vez | — | — | **sí** |
| `health.json` a 2.000 | — | subirlo (→ 300 KB) o trocearlo | — | — | — |
| Pages 1 GB / 100 GB/mes a 5.000 | ancho de banda sí | — | — | — | **sí** |
| Coste / riesgo | bajo / bajo (sombra, respaldo) | bajo / bajo | bajo / cambia cuándo se refresca | medio / medio | alto / alto (contrato) |

### 4.5 Recomendación priorizada

1. **Ahora (esta rama):** caché en sombra → activarla tras un run real limpio; topes para 1.000; parse_day memorizado; formato 2 como respaldo en la descarga.
2. **Antes de pasar de ~800 filas:** caché de zona horaria sin caducidad mensual (P8) y **warm escalonado** (P7): mantienen el run diario por debajo del 80 % del
   presupuesto de Yahoo.
3. **Antes de pasar de ~1.300 filas:** `index.json` troceado aditivo (P6) y el cliente leyendo el formato 2 del manifiesto (para poder dejar de publicar el 1).
4. **Para 2.000:** subir ficheros/bytes/health con el mismo criterio (≤ 80 % con el registro lleno) o, mejor, la opción E si el dueño acepta dos orígenes.
   Dos workflows solo si el escalonado no basta.
5. **Para 5.000:** la opción E es casi obligatoria (Pages 1 GB y su ancho de banda).

---

## 5. Preguntas (las que bloquean algo están también en el informe final)

- **P1.** ¿Activo la caché (`FEED_USE_CACHE=true`) tras el primer run real en sombra con `estado=al_dia` y `rechazados=0`, o la prefieres activada desde ya?
- **P2.** Caché `vieja` (más antigua que lo publicado): el encargo decía «camino actual completo»; he dejado que se usen **solo** los ficheros con la misma
  longitud y sha256 que el manifiesto de Pages (byte a byte iguales a bajarlos). ¿Te vale, o prefieres ignorarla entera?
- **P3.** El desfase del CDN puede seguir tumbando la descarga `validate` del job `publish` (no usa la caché a propósito). ¿Aceptas ese riesgo residual o
  prefieres que `publish` espere y reintente cuando el manifiesto de Pages sea más viejo que el del artefacto?
- **P4.** `site_download.py`: formato 1 mientras quepa y el 2 como respaldo (decisión §3.3), o formato 2 siempre que exista (+341 peticiones por run hoy).
- **P5.** El aviso del 80 % es `::warning::` (como el del 50 %). ¿Lo quieres también en Healthchecks (`/fail` «degraded») aunque salte en cada run mientras dure?
- **P6.** `index.json` troceado (aditivo, versionado) antes de ~1.300 filas: ¿lo diseño en la próxima sesión?
- **P7.** Warm escalonado (cambia la hora a la que se refresca cada warm, sigue siendo diario): ¿lo implemento antes de crecer de ~800?
- **P8.** Caché de zona horaria de yfinance sin caducidad mensual (cambio de `publish-feed-v2.yml` fuera de los bloques 1-2): ¿lo hago?
