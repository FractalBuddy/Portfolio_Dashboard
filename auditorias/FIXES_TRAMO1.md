# Tramo 1 del escalado del universo: 99 filas `dormant` (13-12-2026)

**⚠ Cruza el 80 % de un tope: `MAX_REGISTRY_SYMBOLS` pasa a 358 de 400 filas (89,5 %), y ya con las 99 en `dormant`, porque el tope cuenta todas las filas.**
Ningún otro tope pasa del 80 %, ni siquiera con las 99 activas. `MAX_BYTES["manifest"]` quedaría en el 71 % (medido en el banco). Ver § 5.

## 1. Qué se hizo

| Punto | Resultado | Commit |
|---|---|---|
| 1. Filas | **99 añadidas** en `dormant`, **0 saltadas** (ninguna estaba ya en el registro), **0 retiradas por el guardián**. El registro pasa de 259 a 358 filas. No se toca `lists` de la raíz, ni el `status` de ninguna fila existente, ni se activa nada. | `Tramo 1: 99 filas dormant…` |
| 2. Guardián de privacidad | `test_el_registro_publico_no_lleva_nada_del_dueno` en verde. Lo comprobé antes de añadir las filas: ningún símbolo bloqueado. | idem |
| 3. Documento | `docs/universo/TRAMO1_MCAP_2026-12-04.md`, más una fila en el historial de `docs/AMPLIAR_UNIVERSO.md` § 2. | `Tramo 1: documento del universo…` |
| 4. Equivalencia | Equivalencia **acotada**, decidida por el dueño en esta sesión (ver § 3): datos idénticos byte a byte; cambian solo `index.json`, `health.json` y los dos manifiestos. Control negativo en verde. | `Tramo 1: equivalencia…` |
| 5. Capacidad | § 5 (lo medido separado de lo inferido). | `Tramo 1: medida de capacidad…` |
| 6. Pruebas | `python -m pytest -q`: **2656 passed** (antes, 2646 en `main`; +10 de `tests/test_tramo1.py`). `ruff check --select F scripts tests`: **All checks passed!** | `Tramo 1: 99 filas dormant…` |
| 7. Barrido de privacidad | Limpio (§ 6). | — |

No se ha tocado `scripts/fetch_market_data.py`, ni ningún workflow, ni `.github/`, ni ningún tope.

## 2. Decisiones y supuestos

* **Formato de las filas**: copia del de las filas nuevas del top 50 de F6 (el más reciente). Todas son
  `{"symbol","kind":"yahoo","name","currency","unit":"currency","tier":"warm","status":"dormant","fail_streak":0,"country","lists":{"tramo1-mcap@2026-12-04":null}}`.
  No hay ningún campo nuevo: `country` y `lists` son los opcionales que ya admite `feed_v2_common.registry_problems`.
* **`tier: warm`**: lo mismo que las acciones del top 50 y lo que `AMPLIAR_UNIVERSO.md` § 1 recomienda para acciones (1 petición al día). `hot` duplicaría las
  peticiones por run sin necesitar datos intradía. `cold` dejaría precios con hasta una semana de retraso en acciones grandes.
* **Divisa**: la de la bolsa del sufijo (`.AX` AUD, `.T` JPY, `.HK` HKD, `.TW` TWD, `.SS` CNY; sin sufijo, USD). Ninguna está en subunidad.
* **Nombres**: nombre corto de la empresa con el estilo del registro. «(ADR)» marca los ADR (p. ej. `HDB`, `RIO`, `GSK`) y «(HK)» la línea de Hong Kong de una
  empresa que también cotiza en China continental (`0941.HK`, `0857.HK`), como `ICBC (HK)`.
* **«Sin verificar»**: el registro no tiene ningún campo para marcarlo. Las `dormant` anteriores (F5, F6) se marcaron igual que ahora: en el documento de la lista
  y en el historial de `AMPLIAR_UNIVERSO.md` («divisa del sufijo y nombre sin verificar en Yahoo»), más el propio estado `dormant`.
* **Anotación `lists`**: `{"tramo1-mcap@2026-12-04": null}`, siguiendo `AMPLIAR_UNIVERSO.md` § 2.1 («si salen de una lista, anotar `lists`»). El rango es `null`
  (no confirmado): el orden de la lista aprobada tiene huecos por las exclusiones, así que no es el puesto real. La anotación no se publica. Tampoco hay lista
  en la raíz, como pedía el brief. La fecha del id es la del corte con fecha conocida (StockTitan, 04-12). Es un supuesto, porque la parte de StockAnalysis no
  tiene fecha de corte.
* **Posición en el registro**: justo detrás del bloque del top 50 (después de `AZN`), en el orden de la lista aprobada.
* **Discrepancias con el brief**, todas comprobadas en el código:
  1. Las `dormant` existentes no son ENPH ni ORSTED.CO: se activaron el 29-11. La única `dormant` era `ROG.SW` (retirada). Su formato es el mismo que el de
     las nuevas.
  2. **El índice no puede salir idéntico byte a byte**: `feed_v2.build_index` publica todas las filas del registro, `dormant` incluidas (con `as_of: null`), y
     `build_health` escribe una entrada de estado por fila. Lo pregunté antes de seguir. El dueño eligió la **equivalencia acotada**, sin tocar código (§ 3).
  3. Seis ficheros de tests fijaban «el registro de 259 filas» y fallaban (13 tests). Con el visto bueno del dueño, se ajustaron con la marca `REQUISITO CAMBIADO`
     y el valor anterior anotado. Sus aserciones antiguas se siguen haciendo, igual de estrictas, sobre el registro **sin** las filas anotadas
     `tramo1-mcap@2026-12-04`. El registro completo (exactamente `main` más las 99, nada más) lo fija `tests/test_tramo1.py` con una huella del registro de
     `main` (9b060be). Ficheros: `test_activar_F6.py`, `test_limites_F5.py` (aviso «90 % (358 de 400)»), `test_symbol_probe.py`, `test_top50_F6.py` y
     `test_universo_top50.py`.
  4. `test_top50_F6.py::test_limites_el_registro_queda_bajo_el_80_por_ciento_de_su_tope` decía «parar si pasara de 320». El dueño aprobó 358 (brief del 7-12).
     El test fija ahora `n == 358` y `< 90 %`, así que cualquier fila más lo hace fallar: no queda margen silencioso.
  5. `AMPLIAR_UNIVERSO.md` § 5 proponía un techo de ~350 filas. 358 lo pasa: queda anotado en el historial.

## 3. Equivalencia (punto 4)

**Método**: `auditorias/logs_tramo1/equivalencia_tramo1.py`. Genera el sitio v2 dos veces, una con el registro de `main` (`git show main:registry.json`) y otra
con el de la rama, con el mismo Yahoo y CoinGecko simulados (los de `tests/v2_world.py`) y los mismos relojes. Cada vez son 5 runs: 4 de alta, porque el cupo es
de 80 descargas largas por run, y 1 diario hot + warm con el sitio anterior. Después compara **todos** los ficheros, byte a byte (sha256).

**Resultado** (`auditorias/logs_tramo1/equivalencia_dormant.txt`), en los 5 runs:

* de 2936 ficheros (en el run diario), **2932 idénticos byte a byte**: todos los de datos (`s/**`, `crypto`, `macro`, `news`, trozos `s/<SYM>/manifest.json`);
* ningún fichero nuevo ni retirado; las peticiones a Yahoo son las mismas (268 → 268 en el run diario): las 99 no se piden;
* **distintos, y solo en lo esperado**:
  * `index.json`: lleva además las 99 filas, todas `status: "dormant"` y `as_of: null`; quitadas esas filas, es idéntico;
  * `health.json`: `counts.registry` pasa de 259 a 358 y aparecen 99 entradas de estado inicial, sin `last_ok` ni `last_try`; quitado eso (y `run.duration_s`,
    que es el reloj de pared), es idéntico;
  * `manifest.json` y `manifest-root.json`: solo cambian las huellas de `index.json` y `health.json`; las de los ficheros de datos y las de los trozos son idénticas.
* **Veredicto: equivalente (acotada).**

**Control negativo** (`equivalencia_control_negativo_ANET.txt`): la misma comparación con `ANET` activada en una copia en memoria del registro (el repo no
cambia; no queda ninguna copia en el árbol). Sale **«NO equivalente»**: aparecen los ficheros `s/ANET/**` (10 años, `latest`), su fila del índice ya no es
`dormant` con `as_of: null`, `health.json` lleva su `last_ok`, y hay +1 petición a Yahoo en el run diario. Además, el cupo de 80 desplaza el alta de otro símbolo
de un run al siguiente. La comparación lo detecta en los 5 runs.

**Lo que esto no demuestra**: que el sitio real publicado sea igual. La comparación usa un Yahoo simulado, porque desde este entorno no hay red hacia Yahoo ni
hacia Pages. Lo que sí demuestra es que, para el mismo estado de Yahoo, el código publica lo mismo salvo las filas añadidas.

## 4. Lo no verificado

* **Nombres, divisas, país y símbolo de Yahoo de las 99**: escritos por mí a partir de la lista aprobada y del sufijo de la bolsa; **ninguno está comprobado
  en Yahoo**. Algunos con más riesgo: `PBR-A` (preferente de Petrobras: en Yahoo suele ir con guion), `BN` y `BAM` (Brookfield cambió de estructura y de tickers
  hace poco), `SNDK` y `GEV` (escisiones recientes: menos de 10 años de histórico, lo que no es un problema), `MRNA` (que esté en el top 200 a 04-12 depende de la
  fuente) y la sede de `PDD` en `country`.
* **La lista frente a las fuentes**: no pude cotejarla con StockTitan ni con StockAnalysis (el proxy de esta sesión no deja salir a esas webs).
* **Cifras reales del run**: no pude leer el `health.json` publicado (sin acceso a Pages). Las cifras reales de § 5 son las documentadas en el repo.

## 5. Capacidad (punto 5)

**Método de lo medido**: `auditorias/logs_tramo1/capacidad_tramo1.py` (salida en `capacidad_tramo1.json`). Usa el banco de escala existente
(`tests/bench_escala_v2.py`: Yahoo simulado con todos los decimales, intradía de 2 días con pre y post mercado, y red bloqueada) con el **registro real**, en
tres escenarios: `main`, la rama tal cual (las 99 `dormant`) y la rama con las 99 activadas en memoria. Para cada uno: run de alta completo, run diario
siguiente (con el cupo real de 80) y validador real (`sanity_check_v2.check_site` con `EXPECT_PREV`): **0 errores** en los tres. Los bytes del banco son una
**cota superior**, porque Yahoo da 2-4 decimales y el banco 6. Para `main`, el banco da el manifest al 51 %, lo mismo que el ~51 % real del brief.

| Medida | Tope | `main` (259) | Rama: 99 `dormant` (lo que se fusiona) | Rama: 99 activas (358) | Medido / inferido |
|---|---|---|---|---|---|
| Filas del registro | 400 (`MAX_REGISTRY_SYMBOLS`) | 259 (65 %) | **358 (89,5 %) ⚠ > 80 %** | **358 (89,5 %) ⚠ > 80 %** | medido |
| `manifest.json` | 600.000 B | 305.421 (51 %) | 305.421 (51 %) | **427.609 (71 %)**; ×1,40 | medido (banco) |
| `manifest-root.json` | 600.000 B | 24.313 (4 %) | 24.313 (4 %) | 33.954 (6 %) | medido (banco) |
| `index.json` | 120.000 B | 36.877 (31 %) | 50.015 (42 %) | 50.708 (42 %) | medido (banco) |
| `health.json` | 200.000 B | 30.455 (15 %) | 36.037 (18 %) | 42.670 (21 %) | medido (banco) |
| Ficheros del sitio | 12.000 | 2.936 (24 %) | 2.936 (24 %) | 4.124 (34 %) | medido (banco); en real, ~+1.030 ficheros (~10,4 por símbolo `warm`, `AMPLIAR_UNIVERSO.md` § 4): inferido |
| Bytes del sitio | 120 MB | 42,4 MB (35 %) | 42,4 MB (35 %) | 59,5 MB (50 %) | medido (banco, cota superior); en real, ~33 MB + 99 × ~150 KB ≈ 48 MB (~40 %): inferido |
| Peticiones a Yahoo en el run diario (hot + warm) | sin cuota publicada | 268 | 268 | **367 (+37 %)** | medido (llamadas del generador, banco) |
| Run de solo hot | — | sin cambio | sin cambio | sin cambio (las 99 son `warm`) | inferido del tier |
| Duración del paso «Build feed v2» (run diario) | presupuesto Yahoo 780 s | ~123 s (estimado en F6 sobre los 118 s reales del 19-11) | igual | **~170 s (+37-40 %)**, ~22 % del presupuesto | inferido: +99 peticiones × 0,46 s/petición (medido en real el 19-11) |
| Alta de las 99 al activarlas | 80 descargas largas por run | — | — | 2 runs (80 + 19 descargas de 10 años) | inferido del cupo |

* Lo que se fusiona ahora (99 `dormant`) **no añade peticiones, ni ficheros, ni bytes de datos**. Solo crecen `index.json` (+13 KB) y `health.json` (+5,6 KB).
* Con las 99 activas, el manifest queda en el **71 %** medido. Es algo menos que el 73-74 % esperado y está por debajo del aviso del 80 %. El aviso propio del
  validador (al 50 %) ya salta hoy y seguirá saltando, con la recomendación de pasar el cliente al manifiesto por trozos.
* **Margen tras el tramo 1**: quedan 42 filas hasta el tope de 400. Un tramo 2 de tamaño parecido **necesita antes una decisión de código del dueño**
  (`MAX_REGISTRY_SYMBOLS` 400 → 600 y `MAX_BYTES["manifest"]` 600 → 900 KB, ya estudiada en `FIXES_FEED_REINTENTO_ESCALA.md`). En esta sesión no se ha tocado ni
  pagado nada.

## 6. Barrido de privacidad (punto 7)

Sobre todo el diff `main..HEAD` (líneas añadidas) y los mensajes de commit: sin nada con forma de ISIN (ni la ventana `IE…` de `tests/privacy_guard.py`), sin ids de ficha
(`/products/<n>`), sin URL de Supabase, sin claves ni tokens (`api_key`, `secret`, `token`, `Bearer`, `eyJ…`, `sk-…`, `ghp_…`), sin huellas de los proxies ni
de la lista cripto del dueño (`privacy_guard.hits`), sin símbolos del universo v1 de nicho y sin atribuciones automáticas. El guardián no retiró ningún símbolo,
así que no hay nada retirado que nombrar. El único correo es el de autor de los commits (la dirección `noreply` de GitHub). Los únicos símbolos del universo v1
que aparecen (`AAPL`, `BA`, `LMT`) ya son filas públicas del registro de `main`.

## 7. Pasos siguientes

1. **Alex fusiona** esta rama: no cambia ningún dato publicado (§ 3). Solo aparecen las 99 filas `dormant` en `index.json` y su estado en `health.json`.
2. **Alex lanza «Symbol probe»**: Actions → «Symbol probe» → Run workflow, en `main`, `select: dormant`, **y `max_symbols: 100`**. El tope por defecto es 60
   (`symbol_probe.MAX_SYMBOLS_DEFAULT`; máximo 300): con el valor por defecto, 40 filas saldrían `NOT_TRIED`. Probará las 99 **y `ROG.SW`** (que dará `EMPTY`,
   porque ya está retirada). Son unas 100 peticiones a ≥ 1 s cada una (~2 min). Si alguna sale `NOT_TRIED` (429), se relanza solo con esas en `symbols`.
3. **El chat revisa** la salida de la sonda, fila a fila: veredicto `OK`, nombre de Yahoo = empresa esperada, divisa de Yahoo = la declarada. Corrige en el
   registro los nombres o divisas que no casen (o descarta la fila) y prepara el **PR de activación** solo con las `OK`. Al activarlas, el alta tarda 2 runs (cupo de
   80). Después hay que vigilar 2-3 runs `health.json` (`run.yahoo_rate_limited = 0`, `problems.failed`, `problems.unit_mismatch`) y el aviso de holgura del manifest.
