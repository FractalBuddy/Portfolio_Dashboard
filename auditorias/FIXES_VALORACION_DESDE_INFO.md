# FIXES — Valoración desde `info`: P/E, EV y demás tal como los sirve Yahoo, sin calcular nada

Rama `claude/modest-sagan-83jpv4`, base `main` = `2b89309`. Fecha: 12-12-2026. Repo público: aquí no hay ISIN, ids de ficha, URL del
backend ni claves (barrido en §1.8).

**Criterio del dueño (manda):** los datos de valoración se sacan de Yahoo tal como Yahoo los sirve. No se calculan ni se derivan. Si Yahoo
no sirve un dato de forma coherente, «—» y nota en el diagnóstico.

**Brief.** Objetivo: que el dashboard vuelva a mostrar P/E, P/E forward, EV y demás con lo que `Ticker.info` ya trae (actual y coherente en
misma moneda), sin publicar lo incoherente de los ADR, sin romper la vía de la tabla (D-01c) y con un diagnóstico que no esconda el hueco.
Fuera de alcance: `registry.json` y el universo, el workflow de producción, cualquier petición a Yahoo (este entorno no llega), buscar otra
fuente para lo que quede en «—». Terminado = pruebas con los valores de la sonda en rojo en `main` y verde en la rama, controles negativos
que se ponen rojos con mutantes, suite completa y ruff limpios; la verificación de verdad es el log del siguiente run real (§6).

**No se ha ejecutado nada contra Yahoo.** Todo lo de abajo es con el código real de yfinance 1.7.0 y la petición HTTP falsa
(`tests/yf_tabla_fakes.py`). Si `info` del run real no trae lo que trajo la sonda, estas pruebas no lo ven (§5).

## 0. Commits (uno por punto)

| Commit | Punto |
|---|---|
| `219b62d` | 1 — A (misma moneda → `info`, huecos de la tabla, banda) y B (ADR) |
| `36ffc54` | 2 — C (`financialCurrency` ausente) y D (vía de la tabla intacta); controles de «no calcular» |
| `52bb79d` | 3 — E: diagnóstico (log, `health.profiles`, `sanity_check`) |
| `96266e8` | 4 — pruebas de lo que no cambia por el camino de `info` |
| `d70f9c2` | 3 bis — un texto del resumen de la tabla que ya no era verdad (lo destapó la salida de ejemplo de §1.6) |
| (este) | informe y logs en `auditorias/logs_valoracion_desde_info/` |

## 1. Comandos y salidas en bruto

Entorno: Python 3.13.18, dependencias instaladas como en CI (`pip install -r requirements.txt -r requirements-dev.txt`), yfinance 1.7.0,
ruff 0.17.3 (`python -m ruff`; el `ruff` del PATH de este contenedor es 0.16.9, por eso uso `python -m ruff`, que es el fijado en
`requirements-dev.txt`).

### 1.0 Línea base (`main` = `2b89309`, antes de tocar nada) — `pytest_base_main.log`

```
$ time python -m pytest -q -p no:cacheprovider
2587 passed, 1 warning in 377.92s (0:06:17)
```

### 1.1 Punto 1 (A y B) — `P1_rojo.log`

Pruebas nuevas de A contra el código de `main` (antes de implementar):

```
$ python -m pytest -q -p no:cacheprovider tests/test_valoracion_desde_info.py
FAILED tests/test_valoracion_desde_info.py::test_P1_aapl_misma_moneda_publica_lo_de_info
FAILED tests/test_valoracion_desde_info.py::test_P1_banco_sin_ebitda_queda_sin_ev_ebitda
FAILED tests/test_valoracion_desde_info.py::test_P1_empresa_con_perdidas_sin_pe
FAILED tests/test_valoracion_desde_info.py::test_P1_ev_fuera_de_banda_no_se_publica_ni_sus_razones
4 failed in 1.06s
E       KeyError: 'pe_trailing'                       <- AAPL: hoy sale SIN P/E (la tabla trae EV/EBITDA y merge_valuation quita el resto)
E         Right contains 2 more items: {'pb': 1.21, 'ps': 2.05}          <- banco: P/S y P/B de info ni se leían
E         Right contains 2 more items: {'ev_revenue': 3.4, 'ps': 3.1}    <- pérdidas: ídem
E       KeyError: 'pe_trailing'
```

Tras implementar A, 13 pruebas antiguas fallaron: todas fijaban «la tabla manda sobre `info`» (lista y tratamiento en §2.4). Tras B y las
pruebas antiguas revisadas:

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_sin_marketcap.py tests/test_tabla_valoracion_D01.py \
    tests/test_tabla_valoracion_D03.py tests/test_fetch_market_data.py tests/test_extra_D.py tests/test_backend_fixes.py \
    tests/test_backend_fixes2.py tests/test_valoracion_desde_info.py
313 passed, 1 warning in 30.26s
```

### 1.2 Punto 2 (C y D) — `P2_rojo.log`

```
$ python -m pytest -q -p no:cacheprovider tests/test_valoracion_desde_info.py
E       AssertionError: assert 'info' == 'unknown_currency'
E       assert ('no es creíble' in "…EV de info (52.4x la capitalización) no es creíble…" and 'info sin financialCurrency' in "…")
E       AssertionError: assert ('info' == 'unknown_currency'
FAILED tests/test_valoracion_desde_info.py::test_P2C_sin_financial_currency_es_misma_moneda_con_nota
FAILED tests/test_valoracion_desde_info.py::test_P2C_sin_financial_currency_la_banda_sigue_activa
FAILED tests/test_valoracion_desde_info.py::test_P2C_sin_currency_de_cotizacion_tambien_es_desconocida
3 failed, 21 passed in 0.60s
```

Los de D y los de «no calcular» ya pasaban en ese momento: D se dejó intacta en el punto 1 y «no calcular» es un control (su rojo se
demuestra con mutantes, §1.5). Verde:

```
$ python -m pytest -q -p no:cacheprovider tests/test_valoracion_desde_info.py tests/test_tabla_sin_marketcap.py \
    tests/test_tabla_valoracion_D01.py tests/test_tabla_valoracion_D03.py tests/test_fetch_market_data.py
201 passed in 7.43s
```

### 1.3 Punto 3 (E) — `P3_rojo.log`

```
$ python -m pytest -q -p no:cacheprovider tests/test_valoracion_desde_info.py -k P3
E       KeyError: 'from_info'
E       AssertionError: assert 'pe_trailing 3 (info 4)' in '  profile coverage (of 6 stocks): sector 6, …, pe_trailing 4, …'
E       KeyError: 'valuation_from_info'
E       assert (False)   +  where False = isinstance(None, str)        (×N: sanity_check no valida los recuentos nuevos)
```

Ojo: una de mis expectativas de ese rojo estaba **mal** (`pe_trailing 3 (info 4)` con el plan de 6 símbolos: ONLYCAP publica el P/E de la
tabla por la vía D, así que son 4). La corregí rehaciendo la cuenta a mano antes de implementar, y el caso «lo publicado por debajo de lo
que trae `info`» quedó en una prueba aparte sin ONLYCAP (`test_P3_cobertura_el_hueco_de_un_adr_se_ve`: `pe_trailing 3 (info 4)`).

Después, 3 pruebas antiguas fijaban el formato exacto (dos dicts y el prefijo de la línea de cobertura): el prefijo lo conservé
(`profile coverage (of N stocks): …`, la leyenda va al final) y los dos dicts llevan REQUISITO CAMBIADO.

```
318 passed in 16.24s
```

### 1.4 Las pruebas nuevas contra el código de `main` — `nuevos_contra_main.log`, `P2D_contra_main.log`

Worktree aparte en `2b89309` con solo `tests/test_valoracion_desde_info.py` y `tests/yf_tabla_fakes.py` de la rama:

```
53 failed, 6 passed in 1.22s
```

Muchos fallan solo por la marca interna nueva (`_valuation_source`), lo que no dice nada del valor. Los que importan:

* Pasan en `main`: `test_P1B_peniques_no_son_libras`, `test_P2_no_se_calcula_ev_…`, `test_P2_adr_no_convierte_con_fx`,
  `test_NC_las_lineas_nuevas_no_imprimen_cifras_absolutas`, y los D de info vacío / que lanza. **ASML con la tabla de la sonda ya salía bien
  en `main`** (cap de info + EV/EBITDA 29,13 y EV/Revenue 12,15 de la tabla, vía D-01c); `test_P1B_asml_…` falla en `main` solo por la
  nota del log. El control de B protege cuando la tabla traiga más cosas: con `ok_200`, `main` publicaba P/E y EV de la tabla para un ADR
  (`test_P1B_ninguna_medida_…` rojo en `main`).
* D idéntica a `main`: quitando la aserción de la marca, los 8 tests de D pasan en `main` (`P2D_contra_main.log`: `8 passed`).

### 1.5 Mutantes — `mutantes.log` (script: `mutar.py`, se puede repetir desde la raíz del repo)

Cada mutante mete a propósito el error que una prueba debe cazar, ejecuta las pruebas de valoración (`-x`) y restaura el fichero:

```
$ python auditorias/logs_valoracion_desde_info/mutar.py
M1 P/E = precio/BPA si info no lo trae: ROJO | … | FAILED …::test_P1_empresa_con_perdidas_sin_pe
M2 P/E = precio/BPA siempre: ROJO | … | FAILED …::test_P2_no_se_calcula_pe_de_precio_y_bpa
M3 EV = EV/EBITDA x EBITDA si info no trae EV: ROJO | … | FAILED …::test_P2_no_se_calcula_ev_de_razon_por_ebitda_ni_razones_de_ev
M4 EV/EBITDA = EV / EBITDA si nadie lo trae: ROJO | … | FAILED …::test_P2_no_se_calcula_ev_de_razon_por_ebitda_ni_razones_de_ev
M5 ADR tratado como misma moneda: ROJO | … | FAILED …::test_P1B_asml_no_publica_lo_incoherente_de_info
M6 ADR publica además el P/E de info: ROJO | … | FAILED …::test_P1B_asml_no_publica_lo_incoherente_de_info
M7 ADR publica además el P/E de la tabla: ROJO | … | FAILED …::test_P1B_ninguna_medida_de_un_adr_sale_de_info_salvo_la_capitalizacion
M8 divisas comparadas sin distinguir mayúsculas: ROJO | … | FAILED …::test_P1B_peniques_no_son_libras
M9 sin banda EV/cap en misma moneda: ROJO | … | FAILED …::test_P1_ev_fuera_de_banda_no_se_publica_ni_sus_razones
M10 sin relleno desde la tabla: ROJO | … | FAILED …::test_P1_aapl_misma_moneda_publica_lo_de_info
M11 la tabla manda sobre info (regla antigua): ROJO | … | FAILED …::test_P1_aapl_misma_moneda_publica_lo_de_info
M12 sin vía D (siempre decide_valuation): ROJO | … | FAILED …::test_P2D_info_solo_con_capitalizacion_sigue_la_via_de_la_tabla[ok_200]
M13 lo descartado por la banda se rellena desde la tabla: ROJO | … | FAILED …::test_P1_ev_fuera_de_banda_no_se_publica_ni_sus_razones
M14 C sin nota ni marca: ROJO | … | FAILED …::test_P2C_sin_financial_currency_es_misma_moneda_con_nota
M15 cobertura sin lo que trae info: ROJO | … | FAILED …::test_P3_cobertura_separa_lo_que_trae_info_de_lo_publicado
M16 health sin valuation_from_info: ROJO | … | FAILED …::test_P3_health_lleva_los_recuentos_y_pasa_el_esquema
M17 sanity_check sin validar los recuentos nuevos: ROJO | … | FAILED …::test_P3_sanity_check_rechaza_recuentos_no_validos[…]
M18 schema sin las claves nuevas: ROJO | … | FAILED …::test_P3_health_lleva_los_recuentos_y_pasa_el_esquema
```

18 de 18 en rojo (el log tiene las líneas completas). Tras cada uno, `git status` limpio en `scripts/`.

### 1.6 Salida de ejemplo del log (offline, con los fakes) — `ejemplo_log_offline.txt`

Seis símbolos del plan de pruebas: AAPL (misma moneda), ASML (ADR), BANK (banco sin EBITDA), LOSS (pérdidas), NOFC (sin
`financialCurrency`), ONLYCAP (`info` solo con capitalización → vía D):

```
  ~ valoración AAPL: info no trae EV/Revenue: se toma de la tabla tal cual
  ~ valoración ASML: monedas distintas (cotiza en USD, reporta en EUR): no se publican P/E, P/E forward, PEG, P/S, P/B ni EV de info; EV/EBITDA y EV/Revenue solo de la tabla
  ! tabla de valoración BANK: sin Market Cap: se usan las cifras de info
  ~ valoración NOFC: info sin financialCurrency: se trata como misma moneda (banda EV/cap activa); si es un ADR, P/E y P/B pueden mezclar monedas
  ~ tabla de valoración ONLYCAP: tabla sin cap: EV/P-E de la tabla + cap de info
  tabla: 4/6 (vacías 0, sin cap 2, sin núcleo 0, excepciones 0); 4 de ellas sin cap en la tabla (qué se publica: línea «valoración»)
  valoración: 4 de 6 perfiles frescos desde info (1 de ellos sin divisa de cotización o de reporte); 1 ADR con monedas distintas (solo capitalización de info + EV/EBITDA y EV/Revenue de la tabla); 1 por la vía de la tabla (info sin medidas)
  profile coverage (of 6 stocks): …, market_cap 6 (info 6), enterprise_value 4 (info 4), pe_trailing 4 (info 4), pe_forward 4 (info 3), ev_ebitda 4 (info 3), …, peg 1 (info 0), ps 3 (info 2), pb 2 (info 2), ev_revenue 5 (info 1), …  [valuation: published (info brought it, fresh profiles)]
health.profiles = {…, 'valuation_table': 4, 'valuation_table_nocap': 4, 'valuation_from_info': 4, 'valuation_currency_mismatch': 1, 'valuation_currency_unknown': 1, …}
```

Esta salida destapó que la línea `tabla:` seguía diciendo «…: EV/P-E de la tabla + cap de info» para todos los símbolos con tabla sin
cap, cuando con `info` con medidas la tabla solo rellena huecos: corregido en `d70f9c2` (el recuento no cambia).

### 1.7 Suite completa y ruff de la rama (estado final) — `pytest_completo_rama.log`, `ruff.log`

```
$ time python -m pytest -q -p no:cacheprovider
2646 passed, 1 warning in 347.76s (0:05:47)
$ python -m ruff --version; python -m ruff check --select F scripts tests
ruff 0.17.3
All checks passed!
```

2646 = 2587 de la base + 59 nuevas; ninguna prueba se ha borrado (las cambiadas, en §2.4).

### 1.8 Barrido de privacidad — `barrido_privacidad.log`

Sobre las líneas que la rama añade en `scripts/` y `tests/` (`git diff 2b89309 -U0`), este informe y todos los logs de
`auditorias/logs_valoracion_desde_info/`. Patrones: ISIN (dos letras + 9 alfanuméricos + dígito, salvo los sintéticos permitidos de
`tests/privacy_guard.py`), ids de ficha (`/products/<n>`, salvo los permitidos), el nombre del backend, JWT, los prefijos de clave del
backend y de API, `api_key=…`, y las huellas de `tests/privacy_guard.py` (proxies de fondos del dueño y lista cripto). El script no se
sube (vive fuera del repo); los patrones están arriba y en `privacy_guard.py`.

La primera pasada dio 5 coincidencias, todas en este informe: las palabras con que describía el propio barrido (nombre del backend y
prefijos de clave), no datos. Reescrito sin esos literales; segunda pasada:

```
ficheros revisados: 20
hallazgos: 0
```

## 2. Qué hace el cambio, qué demuestra cada prueba y qué NO

### 2.1 Código

* `parse_info_valuation(info)`: lee las nueve medidas de `info` (`marketCap`, `enterpriseValue`, `trailingPE`, `forwardPE`,
  `enterpriseToEbitda`, `pegRatio`, `priceToSalesTrailing12Months`, `priceToBook`, `enterpriseToRevenue`) con los mismos filtros que la
  tabla y que `parse_stock_profile` (cap > 0, EV ≠ 0, razones en (0, 10000), 2 decimales). Solo lectura.
* `decide_valuation(info, table)` (pura), cuando `info` trae alguna medida además de la capitalización:
  * **A (misma moneda)**: lo de `info` tal cual; lo que `info` no trae y la tabla sí, de la tabla tal cual; si ninguna, «—». Banda
    EV/cap 0,25–4: un EV fuera no se publica, y con él EV/EBITDA y EV/Revenue **de su misma fuente**; lo descartado no se rellena desde la
    otra fuente. Un EV sin capitalización no se publica (las razones sí).
  * **B (ADR: `currency` ≠ `financialCurrency`, ambas presentes)**: capitalización de `info` (de la tabla si `info` no la trae) y
    EV/EBITDA y EV/Revenue de la tabla (no, si la tabla trae un EV fuera de banda). Nada más: ni P/E, P/E forward, PEG, P/S, P/B ni EV, ni
    de `info` ni de la tabla. Nota por símbolo en el log.
  * **C (falta `currency` o `financialCurrency`)**: como A, con nota por símbolo y origen `unknown_currency`.
* **D**: si `info` no trae ninguna medida salvo, quizá, la capitalización, la vía de siempre (`merge_valuation`, D-01/D-01c), sin
  cambios. Si `info` viene vacío o lanza, no hay perfil (como siempre: ni se pide la tabla y se reutiliza el anterior).
* Petición de la tabla y su reintento: sin cambios (se sigue pidiendo para todos; solo se reintenta en vacía o excepción, nunca tras 429).
* `merge_valuation`: docstring corregido (ya no es verdad «nunca se completa con info» a nivel de símbolo: ahora solo actúa en D).
* Diagnóstico: línea `valoración:`; en `profile coverage`, para cada medida de valoración, lo publicado y `(info N)`; `health.profiles`
  con `valuation_from_info`, `valuation_currency_mismatch`, `valuation_currency_unknown`; línea `HEALTH` con los tres; `sanity_check`
  con el esquema ampliado y validación de los recuentos.

### 2.2 Qué demuestra cada grupo de pruebas (`tests/test_valoracion_desde_info.py`)

* `test_P1_aapl_…`: con los valores exactos de la sonda, AAPL publica P/E 37,71, forward 32,03, EV 5,00T, cap 4,92T y EV/EBITDA 29,15
  de `info` (no el 28,70 sintético de la tabla); EV/Revenue de la tabla porque `info` no lo trae en el fake. Rojo en `main` (sin P/E).
* `test_P1_banco_…`, `test_P1_empresa_con_perdidas_…`: lo que nadie trae queda «—» (EV/EBITDA del banco; P/E de la empresa con pérdidas,
  aunque haya precio y BPA).
* `test_P1_ev_fuera_de_banda_…`: EV 5× la cap → no se publica EV ni sus razones de `info`, y no se rellenan desde la tabla (M13).
* `test_P1B_*`: ASML publica exactamente `{cap 506,10B, EV/EBITDA 29,13, EV/Revenue 12,15}`; ni EV 26,53T, ni P/B 1127,50, ni P/E 32,41.
  `…ninguna_medida_de_un_adr_sale_de_info…`: cada medida de `info` lleva un valor marcado único, con cuatro tablas distintas; falla si
  cualquiera aparece publicada o si se publica algo fuera de {cap, EV/EBITDA, EV/Revenue}.
* `test_P2C_*`: sin `financialCurrency` → misma moneda + nota; la banda frena el EV de un ADR sin `financialCurrency`.
* `test_P2D_*`: `info` solo con capitalización sigue la vía de la tabla con 6 escenarios; mismos valores que en `main` (§1.4).
* `test_P2_no_se_calcula_*` / `…no_convierte_con_fx`: control negativo de «no calcular» (rojo con M1–M4).
* `test_P3_*`: recuentos, línea `valoración:`, cobertura con `(info N)`, `health` y esquema, `sanity_check` con recuentos rotos.
* `test_NC_*`: el reintento sigue siendo solo en vacía/excepción con `info` con medidas (8 escenarios) y lo de `info` se publica pase lo
  que pase con la tabla.

Lo que NO cambia y ya cubría la suite (pasa entera): tabla utilizable sin `info` con medidas (vía D, `test_tabla_sin_marketcap.py`,
`test_tabla_valoracion_D01.py`), el guardia de privacidad de símbolos del dueño (huellas de `privacy_guard.py` en
`test_registry_v2.py`; ISIN e ids de ficha en `test_privacidad_isin.py`), capacidad del registro (`MAX_REGISTRY_SYMBOLS == 400` en
`test_limites_F5.py`) y tamaño del manifest frente a su tope (`test_manifest_escala.py`, `test_activar_F6.py`). No he tocado esas pruebas
ni `feed_v2*`, `registry.json` o los workflows; pasan en la suite completa. No he añadido pruebas nuevas para ellas: este cambio no toca
ese código.

### 2.3 Qué NO demuestran

* Que `info` del run real traiga esos campos con esos nombres y valores: los fakes copian la sonda del 12-12; si Yahoo cambia `info`, las
  pruebas siguen en verde y el dashboard vuelve a «—». Lo que lo verá es la cobertura `(info N)` del log (§6).
* Que todo ADR del universo traiga `financialCurrency`: si alguno no la trae, va por C y **publica su P/E y su P/B de `info`**
  (`test_P2C_sin_financial_currency_la_banda_sigue_activa` lo fija a propósito: P/E 32,41 y P/B 1127,50 se publican en ese caso). La banda
  solo frena el EV y sus razones.
* Que el P/E de `info` sea coherente en acciones de misma moneda fuera de EE. UU. (`.MC`, `.PA`, `.DE`, `.T`, `.HK`, `.SS`, `.NS`, `.SR`,
  `.TW`…): la sonda solo midió AAPL y SAN.MC.
* Las cifras sintéticas (banco, empresa con pérdidas, tabla de AAPL) están marcadas como tales en `yf_tabla_fakes.py`; no son de la sonda.
* Prueba que podría repetir el error del código: las expectativas de cobertura (`pe_trailing 4 (info 4)`…) las calculé a mano con las mismas
  reglas que implementé; si la regla está mal, ambas coinciden. Las protegen los mutantes M10–M13 y las aserciones de valores exactos.
* El cambio sería incorrecto si: (a) `info` de misma moneda diese cifras incoherentes con su precio en el run real; (b) un ADR viniese sin
  `financialCurrency` (P/E mezclado publicado); (c) la tabla, que la sonda vio con casi tres semanas de retraso, rellenase huecos con cifras
  viejas que el dueño prefiera ver como «—» (decisión 3.3).

### 2.4 Pruebas antiguas cambiadas (todas marcadas REQUISITO CAMBIADO en el código)

* `test_tabla_sin_marketcap.py`: 5 tests del punto 2 de D-01c (`tabla_completa_manda…`, `sin_cap_con_ev_y_pe…` ×2, `…solo_ps_y_pb…`,
  `…ev_absurdo…`, `…fuera_de_rango…`) pasan a `INFO_D` (el mismo `INFO` sin medidas): siguen probando la vía de la tabla, que ahora es D.
  **Debilitamiento a declarar:** en esos tests, aserciones como `p["pe_trailing"] != 32.48` (el valor de `info`) quedan vacías porque
  `INFO_D` ya no trae P/E. Lo que protegían («con tabla, no se cuela un P/E de info») ya no es el requisito; el nuevo (con `info`, manda
  `info`) lo prueban los tests nuevos. `…sin_cap_y_sin_cap_en_info…` reescrito con la expectativa de A (info + huecos de la tabla) y
  conservando la variante D. `…recuentos_y_resumen…`: dict con las 3 claves nuevas y el texto nuevo de la línea `tabla:`.
* `test_tabla_valoracion_D01.py`: `tabla_buena_no_imprime_motivo` y `el_reintento_hace_una_peticion_real…` a `INFO_D` (la cap publicada
  era la prueba de que la tabla se usó; con `info` con medidas ya no lo es).
* `test_fetch_market_data.py`: 5 tests con `_ADR_INFO` (USD/TWD, un ADR): ahora caso B (cap de `info`, EV/EBITDA de la tabla, sin EV ni
  P/E); `sin_tabla_un_ev_inverosimil…` conserva la prueba de la banda con el mismo `info` en USD/USD; `compute_health…` con las 3 claves.

## 3. Decisiones y supuestos (Alex decide; en cada una, la postura contraria)

**De criterio (las que más pesan):**

3.1 **Qué es «`info` falla del todo» (D).** Elegido: `info` sin ninguna medida salvo, quizá, la capitalización → vía de la tabla tal cual;
`info` vacío o que lanza → sin perfil, como siempre. Motivo: la vía D-01c necesita la cap de `info`, así que «info falla» y «tabla
utilizable por D-01c» solo pueden convivir si `info` trae la cap. *Contraria:* D solo con `info` vacío; un `info` con solo la cap iría por A
(cap de `info` + todo lo demás de la tabla). La diferencia práctica es pequeña: A aceptaría P/S o P/B sueltos de una tabla «sin núcleo»
que D rechaza por parecer una respuesta a medias.

3.2 **ADR: P/E y EV de la tabla tampoco.** Elegido: literal del encargo (solo cap + EV/EBITDA y EV/Revenue de la tabla). *Contraria:* si
la tabla trajese un P/E para un ADR, Yahoo lo calcula en una sola moneda y sería coherente; hoy la tabla no lo trae (sonda), y el 07-12 su
EV de ASML fue absurdo (54,8×), así que no me fío del EV de la tabla para un ADR.

3.3 **Relleno de huecos desde cualquier respuesta de la tabla**, aunque no sea «utilizable» para D-01c y aunque la sonda viera su último
punto del 20–23 nov. *Contraria:* rellenar solo desde una tabla utilizable o con fecha reciente, o no rellenar (la tabla de hoy es de hace
tres semanas: un EV/Revenue de la tabla junto a un P/E de `info` de hoy mezcla fechas). Hoy, en misma moneda, la tabla solo puede aportar
EV/Revenue cuando `info` no lo trae (`info` sí lo trae en la sonda), así que el efecto real es pequeño; en los ADR, EV/EBITDA y EV/Revenue
salen **solo** de la tabla y por tanto con ese retraso (igual que ya pasaba en `main`).

**De rutina (un solo OK):**

3.4 Lo descartado por la banda no se rellena desde la otra fuente (si el EV de `info` es incoherente, sus razones tampoco valen; no
mezclar). 3.5 EV sin capitalización: no se publica, pero las razones sí (no es prueba de incoherencia; antes `parse_stock_profile` ya
hacía lo mismo). 3.6 Divisas comparadas tal cual, sin pasar a mayúsculas: `GBp` (peniques) ≠ `GBP` → B. En el universo hay `AZN.L`,
`BP.L`, `HSBA.L`, `SHEL.L`, `ULVR.L`; *contraria:* son la misma moneda en otra unidad y quizá Yahoo calcula bien su P/E (no verificado;
conservador: «—»). 3.7 Falta `currency` (no solo `financialCurrency`) → también C. 3.8 `health` solo lleva recuentos; los símbolos salen
en las líneas por símbolo del log, como ya hacía el log. 3.9 Recuentos nuevos no válidos → `sanity_check` no juzga la tabla (aviso de log),
igual que con `valuation_table_nocap`. 3.10 La línea de cobertura conserva su prefijo; `(info N)` cuenta perfiles **frescos**, lo
publicado cuenta **todas** las acciones (frescas y reutilizadas): con perfiles reutilizados, lo publicado puede superar a `(info N)`.

## 4. Desviaciones

* A y B van en el mismo commit (`219b62d`), no en dos: las pruebas antiguas con `_ADR_INFO` (un ADR) fallaban con A sola y se habrían
  tenido que reescribir dos veces o commitear en rojo.
* El punto 3 tuvo un «bis» (`d70f9c2`) por un texto que la salida de ejemplo destapó después.
* Una expectativa mía del rojo del punto 3 estaba mal (§1.3); corregida antes de implementar.
* No he tocado la lógica de aviso de `sanity_check` (umbral del 60 % de tabla): ver 5.3.

## 5. Pendiente o sin probar

5.1 Todo lo de Yahoo real (este entorno no llega). 5.2 Supuestos sin verificar: que `info` siga trayendo `trailingPE`, `forwardPE`,
`pegRatio`, `priceToBook`, `priceToSalesTrailing12Months`, `enterpriseToEbitda`, `enterpriseToRevenue`, `enterpriseValue`, `marketCap`,
`currency` y `financialCurrency` en el run real; que todo ADR del universo tenga `financialCurrency`; que el P/E de `info` sea coherente en
las bolsas no estadounidenses de misma moneda. 5.3 El aviso de `sanity_check` sigue midiendo la tabla (< 60 % de los perfiles frescos →
Info, y correo si se repite). Hoy la tabla «utilizable» cuenta gracias a EV/EBITDA (D-01c); si Yahoo deja de servir EV/EBITDA en la tabla,
saltará el correo aunque lo publicado (de `info`) esté bien. No lo he cambiado porque el encargo limita el diagnóstico a lo que exija;
propuesta para otro cambio: medir el aviso sobre lo publicado (`valuation_from_info` + `valuation_currency_mismatch`) en lugar de la tabla.
5.4 Lo que queda en «—» (P/E y EV de los ADR) necesita otra fuente, aparte.

## 6. Cómo se verifica de verdad (el log del siguiente run real, que pega el dueño)

Líneas a mirar, en el paso de perfiles de `update-data`:

1. `  valoración: N de M perfiles frescos desde info (U de ellos sin divisa…); K ADR con monedas distintas (…); R por la vía de la tabla`.
   Esperado: N cerca de M menos los ADR; R pequeño (0 si `info` trae medidas para todos).
2. `  profile coverage (of 30 stocks): … pe_trailing X (info Y), pe_forward …, enterprise_value …`. Esperado: `pe_trailing` y
   `enterprise_value` muy por encima del 1/30 de antes; X ≈ Y menos los ADR (y menos las de pérdidas, que ni `info` trae). Si `(info Y)`
   sale bajo, `info` ha dejado de servir el campo: lo que muestre el dashboard será «—» y habrá que mirar otra fuente.
3. `  ~ valoración <SÍMBOLO>: monedas distintas (cotiza en X, reporta en Y) …`: la lista de ADR. Comprobar que están los que se esperan
   (ASML, TSM, los `.L` que reportan en USD/EUR…).
4. `  ~ valoración <SÍMBOLO>: info sin financialCurrency …`: cada símbolo aquí publica P/E y P/B de `info` sin poder saber si es un ADR.
   **Comprobar que ninguno es un ADR**; si lo es, su P/E está mal y hay que decidir qué hacer.
5. `  ~ valoración <SÍMBOLO>: EV de info (N.Nx la capitalización) no es creíble …`: EV descartados en misma moneda (esperado: ninguno o muy
   pocos).
6. `HEALTH: … valoración desde info: N (sin divisa: U), ADR con monedas distintas: K` y la salida de `sanity_check` (sin
   «no válido»).
7. En el dashboard: AAPL con P/E ≈ 37,7, P/E forward ≈ 32,0 y EV ≈ 5,0T (cifras del día, no las de la sonda); ASML con capitalización y
   EV/EBITDA / EV/Revenue, y «—» en P/E, P/B y EV.
