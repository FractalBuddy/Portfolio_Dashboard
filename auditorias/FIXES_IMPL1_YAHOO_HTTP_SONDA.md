# FIXES_IMPL1_YAHOO_HTTP_SONDA — `run.yahoo_http` en health.json (P1 = A) + sonda AX-08 (P5 = A)

Rama `claude/practical-albattani-ckivwt` sobre `main` 8b642e7 (#30). Lista para PR (no abierto).

**En una frase:** el feed v2 publica en `health.json` un campo nuevo, aditivo y opcional, `run.yahoo_http` (peticiones HTTP reales a Yahoo por clase). Además hay una sonda manual de solo lectura (`probe-ax08.yml` + `scripts/probe_ax08.py`) que decide si las ventanas cortas `8d`/`90d`/`5d` se pueden sacar recortando la serie `max`. Ningún otro campo ni valor publicado cambia. `registry.json` está intacto. La sonda no se ha lanzado.

| Commit | Qué |
|---|---|
| `cafc3dd` | Punto 1: `run.yahoo_http` (feed v2 + validador + contrato + tests) |
| `2e3e4dd` | Punto 2: sonda AX-08 (script + workflow + tests) |
| `d472b47` | Higiene: `.claude/settings.json` |
| (este) | Este informe |

---

## 1. Punto 1 — `run.yahoo_http`

### 1.1 Forma elegida y por qué

```json
"run": { …las 7 claves de siempre, sin cambios…, "yahoo_http": {"total": 732, "by_kind": {"chart:1d": 339, "chart:1mo": 339, "chart:2d": 49, "chart:periodo": 5}} }
```

- **Va dentro de `run` y al final.** Las claves de antes no se mueven y un cliente que no conozca el campo lo ignora.
- **`{total, by_kind}` y no un diccionario plano como `http_requests`.** `total` se puede graficar sin sumar, y el validador puede exigir `total` entero ≥ 0 sin mezclar una clave «total» con las clases. Uso nombres en inglés (`by_kind`, no `por_clase`) como en el resto del esquema (`http_requests`, `yahoo_calls`…).
- **Clases cerradas**, las de `fm.yahoo_http_kind`: `chart:<rango>`, `chart:periodo`, `quoteSummary`, `timeseries`, `quote`, `search` y `otro`.
  - Si apareciera una clase con forma inesperada (no debería, porque las fija el código), se suma a `otro`.
  - Las clases a 0 no se escriben.
  - Hay un tope de 30 clases; lo que sobra va a `otro`.
  - En todos los casos `total` = suma de `by_kind`.
- **Solo en v2.** v1 no se toca (ver P-A en §6).

### 1.2 Ficheros

- `scripts/feed_v2.py`: `yahoo_http_doc()` y 3 líneas en `build_health`. Si no hay contador (`build_health` llamado suelto), el campo no aparece.
- `scripts/sanity_check_v2.py`: la lista blanca de `run` admite `yahoo_http` y **no lo exige** (los `health.json` anteriores siguen siendo válidos).
  - Valida `total` y cada valor como enteros entre 0 y 10⁶ (un bool no cuenta como entero).
  - Valida las claves con la misma expresión regular que el productor, con un máximo de 30.
  - Rechaza cualquier clave más dentro de `yahoo_http`.
- `docs/CONTRATO_FEED_V2.md`: un párrafo y una tabla con las dos filas en `### health.json`. El ejemplo `health` se ha regenerado con `UPDATE_CONTRACT_DOCS=1`, y por eso también cambian los `total_bytes` y las huellas de los ejemplos de manifiesto.
- `tests/test_impl1_yahoo_http.py` (17 tests nuevos).
- `tests/test_fetch_fase1.py`: **REQUISITO CAMBIADO**. `test_ax10_v2_lo_cuenta_pero_health_json_no_cambia_de_esquema` exigía que el contador **no** estuviera en `health.json`, que es justo lo que P1 = A cambia. Se renombra a `test_ax10_v2_lo_cuenta_y_health_json_solo_gana_run_yahoo_http` y ahora exige las 7 claves de antes, en su orden, más `yahoo_http` al final, y que no aparezca nada más.

### 1.3 Tamaño

- En el mundo de los tests (7 símbolos Yahoo) el campo añade **65 B**.
- En un run real con 4–8 clases (`chart:1d`, `chart:1mo`, `chart:2d`, `chart:periodo`…) añade **≈100–200 B**, porque `write_json` escribe sin sangría.
- El peor caso, con 30 clases y cifras de 7 dígitos, son **854 B**.
- Frente a ≈43 KB de un tope de 200 KB: **< 0,1 %** en el caso normal y < 0,5 % en el peor.

### 1.4 Qué demuestran los tests (Yahoo falso a nivel HTTP, sin red)

Cada `history()` del mundo v2 hace además una petición a `YfData.get` del banco `tests/yf_http_fakes.py`, así que el contador **real** (`fm.YahooHttpCount`) ve tráfico.

- El campo publicado es igual que el contador del log (`by_kind` y `total`), es mayor que 0, va al final de `run` y el sitio pasa `check_site`.
- **El resto de `health.json` es idéntico campo a campo con el cambio y sin él**, con el mismo mundo, el mismo instante y la duración fijada a 0. «Sin él» se obtiene con `yahoo_http_doc -> None`, que equivale al código anterior. Se comprueba la igualdad recursiva de diccionarios y también el orden de las claves. `index.json`, `latest.json`, `macro.json` y `crypto/latest.json` son iguales byte a byte.
- El validador acepta el campo ausente, vacío o válido, y rechaza 8 formas malas: negativo, decimal, bool, valor negativo en una clase, clase rara, falta `by_kind`, clave de más y lista.
- **Controles negativos** (en el código y rompiéndolo a propósito):

| Cambio provocado | Resultado |
|---|---|
| M1: no publicar el campo | 4 fallan |
| M2: cambiar otra clave de `run` | 1 falla (el test de «idéntico») |
| M3: quitar `yahoo_http` de la lista blanca del validador | 4 fallan |
| M4: hacer el campo obligatorio | 1 falla (los `health.json` anteriores dejarían de validar) |
| M5: no sanear la clase | 1 falla |

Además, dentro de la suite hay dos tests de control: uno comprueba que la verificación falla si se quita el campo, y otro que la lista blanca antigua rechazaría el `health.json` nuevo.

---

## 2. Punto 2 — Sonda AX-08

### 2.1 Qué pide hoy el fetch (comprobado en `scripts/fetch_market_data.py`)

Todas las llamadas pasan por `yf_history(sym, period=X, interval="1d")`. Eso es `yf.Ticker(sym).history(period=X, interval="1d")` con el resto de parámetros por defecto de yfinance 1.7.0 (**`auto_adjust=True`**, `actions=True`, `prepost=False`), seguido de `dropna(subset=["Close"])` y `_drop_phantom_bars`.

| Ventana corta | Dónde | Símbolos | Serie larga con la que se compara |
|---|---|---|---|
| `8d` | `fetch_symbol` (precio, % día, % 7d, ratio de volumen) | todos los de v1 | `max` (`attach_histories` → `fetch_full_history`) |
| `90d` | `build_benchmarks` | `^GSPC`, `URTH` | `max` |
| `5d` | `fetch_fx_usd` | `XXXUSD=X` (p. ej. `EURUSD=X`) | `max` (EURUSD=X también está en `FOREX`, que baja `max`) |

**Desviación del prompt:** el prompt decía «`max`/`1y`», pero el fetch v1 no pide `1y` para ninguno de estos símbolos. La serie larga que ya se paga es `max`, así que es con la que se compara (ver P-D).

### 2.2 Qué hace la sonda

- **Lista por defecto (10):**

| Tipo | Símbolos |
|---|---|
| EE. UU. | AAPL, JPM |
| Europa | AMS.SW, ORSTED.CO |
| ADR | NVO |
| Índice | ^GSPC |
| Divisa | EURUSD=X |
| Futuro | GC=F |
| Fondos `.L` | SWDA.L (acumulación), IMEU.L (reparto: tiene dividendos, útil para ver el ajuste) |

  Todos están en el fetch v1. La entrada `symbols` es opcional, se valida igual que en `probe_fetch.py` y admite como máximo 16.
- **Orden por símbolo:** primero `max` y después, justo a continuación, cada ventana corta. Se comparan los datos ya post-procesados exactamente como el fetch (se importa `fm._drop_phantom_bars`). La serie cruda solo se usa para explicar una fecha que falta, por ejemplo una barra fantasma que el filtro quitó en una de las dos series.
- **Comparación:** la corta frente a la larga recortada desde la primera fecha de la corta, por fecha local del mercado. Se comparan fechas, OHLC (tolerancia relativa 1e-9), volumen y dividendos. Las causas posibles son:
  - `borde de ventana` (la primera barra);
  - `barra del día en curso` (la última, o su volumen);
  - `barra fantasma`;
  - `fin de semana`;
  - `ajuste` (mismas fechas, todos los precios en proporción constante, es decir `auto_adjust`);
  - `dividendos`;
  - `volumen`;
  - `valores`;
  - `fechas`.
- **Reglas de recorte sin la llamada corta:** «fechas > hoy UTC − N días», la variante `>=` y «últimas K barras». Esta es la pregunta práctica de AX-08, porque `fetch_symbol` usa `iloc[0]` como precio de hace una semana: no basta con que los valores coincidan, también tiene que coincidir **cuántas** barras entran.
- **Salida:** solo el log.
  - Un bloque por símbolo.
  - Una tabla final `| símbolo | ventana | resultado | causas | máx. dif. relativa | recorte por días (> / >=) | por barras |`.
  - Una línea `VEREDICTO <ventana> vs max: RECORTABLE… / NO recortable tal cual… / …ninguna regla reproduce las fechas…` por ventana.
- **Presupuesto:** 22 `history` + ~10 de zona horaria = **~32 peticiones** con la lista por defecto (medido con el Yahoo falso). Tope duro de **48**, comprobado *antes* de pedir. Pausa de **≥ 1,5 s** entre llamadas. Ante un **429** para limpio y **sin reintentos**. La caché de zona horaria va a un directorio temporal vacío.
- **Código de salida:** 0 si se hizo alguna comparación; 1 si no se hizo ninguna o hubo parada; 2 si los argumentos no son válidos.
- **Workflow `probe-ax08.yml`:** solo `workflow_dispatch`, `permissions: contents: read` a nivel de workflow y de job, sin secretos, sin artefactos, sin despliegue ni commits. `concurrency: probe-ax08`, `timeout-minutes: 15`, el input llega por variable de entorno y las acciones van fijadas por los mismos SHA que `fetch-probe.yml`.

### 2.3 Tests (`tests/test_probe_ax08.py`, 30 tests; sin red)

- **Comparador:** idéntico; ruido por debajo de la tolerancia; **desfase de una barra en el borde**; **barra del día en curso** (distinta o ausente); **barra fantasma** solo en una serie; **fin de semana**; **ajuste distinto** (×0,9925 constante); valores sin patrón; dividendos; volumen; sin datos.
- **Reglas de recorte:** ventanas por símbolo; una guardia que falla si el fetch cambia sus llamadas `8d`/`90d`/`5d`/`max`, el post-proceso o la lista de benchmarks.
- **La sonda entera con yfinance falso:** 32 peticiones y 22 `history` con `interval="1d"` y sin más parámetros; las pausas ≥ 1,5 s; la tabla y los veredictos; NO recortable si un símbolo difiere; parada ante 429 sin reintento; tope; restauración de `YfData.get`; símbolo vacío; argumentos inválidos; no escribe ficheros; `default_process` igual que el del fetch.
- **Workflow:** solo manual y solo lectura; mismos SHA; input por variable de entorno.
- **Controles negativos** (rompiendo `probe_ax08.py` a propósito):

| Cambio provocado | Resultado |
|---|---|
| Ignorar las fechas | 4 fallan |
| No detectar la proporción constante | 1 falla |
| Tolerancia 0 | 1 falla |
| Comprobar el tope después de pedir | 1 falla |
| Reintentar tras un 429 | 1 falla |
| Invertir `>` y `>=` | 1 falla |
| No tratar aparte la última barra | 1 falla |
| Pedir la larga por cada ventana | 1 falla |
| No mirar la serie cruda para las barras fantasma | 1 falla |

  Hay además un control dentro de la suite: un comparador que siempre diga «idéntico» hace fallar la prueba del ajuste.

### 2.4 Qué NO demuestra

Que Yahoo real se comporte como el falso. Eso es justo lo que medirá la sonda. Además, en el fetch real, `8d` y `max` se piden con **minutos** de diferencia (primero `build_list` de todo y luego `attach_histories`). La sonda los pide seguidos, así que en producción la «barra del día en curso» puede diferir más que en la sonda.

---

## 3. Higiene: `.claude/settings.json`

- Antes no existía `.claude/` (comprobado).
- El fichero contiene exactamente `{"attribution": {"commit": "", "pr": "", "sessionUrl": false}}` más un salto de línea final, y nada más.
- `.gitignore` no lo ignora.
- No he podido confirmar que `sessionUrl` sea una clave que reconozca la versión actual de Claude Code: la documentación no se puede consultar desde este entorno. Ver P-C.

---

## 4. Comandos exactos y salidas

Entorno: venv local con `requirements.txt` y `requirements-dev.txt` instalados con hashes (Python 3.13.18, yfinance 1.7.0, pandas 3.1.0, pytest 9.2.0, ruff 0.17.3).

```
# base: main 8b642e7 sin tocar, en un worktree aparte
python -m pytest -q -p no:cacheprovider
2771 passed, 1 warning in 370.20s (0:06:10)

# tras los cambios
ruff check --select F scripts tests
All checks passed!

actionlint .github/workflows/*.yml        (actionlint-py 1.7.12.25 → actionlint 1.7.12; sin shellcheck en el PATH)
rc=0

python -m pytest -q -p no:cacheprovider tests/test_impl1_yahoo_http.py tests/test_fetch_fase1.py
33 passed in 13.58s

python -m pytest -q -p no:cacheprovider tests/test_probe_ax08.py
30 passed

python -m pytest -q -p no:cacheprovider          (suite completa)
2821 passed, 1 warning in 370.40s (0:06:10)
```

Las cuentas cuadran: 2.821 = 2.771 de la base + 17 (`test_impl1_yahoo_http.py`) + 30 (`test_probe_ax08.py`) + 3 tests parametrizados por workflow que ahora también recorren `probe-ax08.yml` (F1: secretos; H4: Supabase y `workflow_dispatch`). El aviso es de feedparser y ya estaba en la base. `test_fetch_fase1.py` sigue con el mismo número de tests: uno se ha modificado, no se ha añadido ninguno.

Controles negativos rompiendo el código (cada uno restaurado después; resultado sobre los ficheros de tests del punto):

```
punto 1:  M1 4 failed · M2 1 failed · M3 4 failed · M4 1 failed · M5 1 failed
punto 2:  fechas 4 · proporción 1 · tolerancia 1 · tope 1 · reintento 429 1 · reglas 1 · última barra 1 · larga por ventana 1 · fantasma cruda 1  (failed)
```

---

## 5. Barrido de privacidad

Sobre `git diff 8b642e7..HEAD` (9 ficheros, +974/−9) y los mensajes de commit, busqué:

- el patrón de ISIN (`[A-Z]{2}[0-9A-Z]{9}[0-9]`);
- `supabase`, `sb_secret`, `sb_publishable`, `service_role`, JWT (`eyJ…`), `ghp_`, `github_pat`, `sk-`;
- correos, `isin`, `/products/<id>`, `ficha`, `posici`/`position`;
- atribución: `claude`, `anthropic`, `co-authored`.

**Resultado: ningún ISIN, id de ficha, URL de Supabase, clave, correo ni posición.** Las únicas coincidencias son inofensivas:

- la ruta `.claude/settings.json`;
- el comentario «sin Supabase» del workflow nuevo y la cadena `"SUPABASE"` del test que comprueba que el workflow no la contiene;
- los SHA de las acciones (coinciden con el patrón hexadecimal);
- `isinstance(…)` y los decoradores `@pytest`.

Los tres commits tienen como autor `Alex Martinez <65519527+FractalBuddy@users.noreply.github.com>` y no llevan ninguna línea de atribución. Los tests no hacen peticiones a Yahoo y la sonda no se ha lanzado.

---

## 6. Lo que NO hice y preguntas para el dueño

- **No lancé la sonda.** Además, no se *puede* lanzar hasta fusionar: GitHub solo ofrece «Run workflow» para un `workflow_dispatch` que ya existe en la rama por defecto. **AVISO: fusionar toca el repo público.** Plan: lanzarla dos veces, una con el mercado de EE. UU. abierto y otra cerrado (y otra en fin de semana si se quiere ver la barra de fin de semana de divisas), esperando más de 10 minutos entre una y otra.
- **No toqué** `registry.json`, P2, P3, P4, P6 ni ningún otro campo publicado.
- **No abrí PR.**

**Preguntas:**

- **P-A. ¿`health.fetch_http` en v1?** No lo he hecho, por dos motivos.
  1. `sanity_check.py:244` tiene una lista blanca estricta de claves de `health` en v1. Añadir el campo obliga a cambiar el validador de v1.
  2. `data.json` lo consume el dashboard del repo privado, que no puedo revisar.

  Si lo quieres, sería la misma forma `{total, by_kind}` en `data["health"]["fetch_http"]` y una entrada más en esa lista blanca.
- **P-B. El contrato describe mal `yahoo_requests`.** Dice «peticiones reales a Yahoo incluidos reintentos», pero según FIXES_FETCH_FASE1 §2.2 cuenta llamadas con ritmo, no HTTP reales (≈367 frente a ≈727). Es solo texto del contrato. No lo he corregido sin tu OK, porque cambia la descripción de un campo publicado. ¿Lo reescribo como «llamadas a Yahoo con ritmo (incluidos reintentos); las peticiones HTTP reales están en `yahoo_http`»?
- **P-C. `sessionUrl` en `.claude/settings.json`.** He puesto exactamente lo que pediste. `attribution.commit` y `attribution.pr` sé que existen; `sessionUrl` no lo he podido verificar en la documentación vigente desde aquí. Si Claude Code no la reconoce, lo normal es que la ignore. Conviene comprobarlo en el primer PR que salga de esta configuración.
- **P-D. ¿La sonda debe comparar también contra `1y` o contra el `1mo` con `auto_adjust=False` de v2?** No lo he hecho: en v1 la serie que ya se paga es `max`, y v2 usa otros parámetros (`1mo`, `auto_adjust=False`) que AX-08 no menciona. Añadir una ventana cuesta unas 10 peticiones por run.
- **P-E. `URTH` (el otro benchmark de `90d`) no está en la lista por defecto**, para quedarme en 10 símbolos y unas 32 peticiones. Se puede pasar en la entrada `symbols` (`…,URTH`).
