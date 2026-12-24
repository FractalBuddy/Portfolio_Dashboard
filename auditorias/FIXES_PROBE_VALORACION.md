# FIXES — Sonda de valoración (P/E, EV, capitalización): solo diagnóstico

Rama: `claude/fervent-mayer-3u96vu` (base: `main` en `218e46a`, D-01c ya fusionado).
Alcance: añadir una sonda de LECTURA. No se toca `scripts/fetch_market_data.py`, `registry.json` ni nada que cambie lo que publica el feed.
No se propone todavía el arreglo del feed: se decide con el log real.

Ficheros añadidos (y ninguno modificado):

| Fichero | Qué es |
|---|---|
| `scripts/probe_valuation.py` | La sonda (stdlib + yfinance; pandas solo a través de yfinance). Nunca abre ni escribe ficheros. |
| `.github/workflows/valuation-probe.yml` | Workflow manual, sin secretos, `contents: read`, sin commits, SIN la condición de `refs/heads/main`. |
| `tests/test_probe_valuation.py` | 42 pruebas: partes puras, ejecución completa con cliente falso, 429, workflow. |
| `auditorias/FIXES_PROBE_VALORACION.md` | Este informe. |

---

## 0. Lo primero: qué NO se ha ejecutado

**Este entorno no llega a Yahoo.** El proxy de la sesión rechaza `query1/query2.finance.yahoo.com` (403). Por tanto:

- **No hay ningún dato real de Yahoo en este informe.** Todas las cifras de «salida de ejemplo» son de un cliente FALSO escrito por mí.
- El run real lo hace Alex en Actions (cómo, en la sección 6). Las preguntas 1 y 2 del encargo **siguen abiertas** hasta ese log.
- Tampoco he podido leer la documentación de GitHub (docs.github.com no resuelve desde aquí): ver el supuesto S1, que afecta a cómo lanzar el workflow desde la rama.

---

## 1. Comandos ejecutados y salidas en bruto

### 1.1 ¿Llega este entorno a Yahoo?

```
$ curl -s -o /dev/null -w "%{http_code}\n" "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/AAPL?type=trailingMarketCap&period1=1700000000&period2=1800000000"
000
[agent-proxy] ... query1.finance.yahoo.com:443 — connect_rejected, HTTP 403 (this session's network settings don't allow this host)
```

### 1.2 La sonda real contra la red bloqueada (para ver cómo falla)

```
$ python scripts/probe_valuation.py --symbols AAPL ; echo exit=$?
exit=1
yfinance 1.7.0; 2026-12-10 23:19 UTC; símbolos: AAPL
=== AAPL ===
 serie de valoración (fundamentals-timeseries):
Cookie fetch from fc.yahoo.com failed (ConnectionError), continuing without it
Cookie/crumb fetch failed (ConnectionError), continuing without crumb
  [yf_exacta] excepción ConnectionError
  ...                                   (igual para web, p1_reciente, quarterly, annual, sin_prefijo, solo_cap)
  info: excepción ConnectionError
  info: marketCap=ausente, enterpriseValue=ausente, ...
  info ausentes (20/20): ...
  quoteSummary: excepción ConnectionError
  ...
FIN: 0/1 símbolos con alguna respuesta útil de Yahoo.
```

Las líneas «Cookie/crumb fetch failed» son avisos del propio yfinance: nombran la crumb, nunca su valor. Sin ninguna respuesta útil, la
sonda sale con 1 (el job sale en rojo).

### 1.3 Salida de ejemplo con el cliente FALSO (formato, no datos)

Cliente `FakeClient` de `tests/test_probe_valuation.py`: la serie solo trae EV/EBITDA (como el run del 8-12), `info` sin P/E ni EV y con
`trailingEps` 8,93, `forwardEps` 9,16 (este último inventado). **Ninguna cifra viene de Yahoo.**

```
=== AAPL ===
 serie de valoración (fundamentals-timeseries):
  [yf_exacta] HTTP 200, period1=1483142400, period2=1796947200:
    trailingMarketCap                        vacío
    trailingEnterpriseValue                  vacío
    trailingPeRatio                          vacío
    trailingForwardPeRatio                   vacío
    trailingPegRatio                         vacío
    trailingPsRatio                          vacío
    trailingPbRatio                          vacío
    trailingEnterprisesValueRevenueRatio     vacío
    trailingEnterprisesValueEBITDARatio      1 pts, última 2026-09-30, 29.55
  [web] HTTP 200, con valor 1/9: MarketCap=vacío EnterpriseValue=vacío ... EnterprisesValueEBITDARatio=1@2026-09-30:29.55
  [p1_reciente] HTTP 200, con valor 1/9: ...
  [quarterly] HTTP 200, con valor 1/9: ...
  [annual] HTTP 200, con valor 1/9: ...
  [sin_prefijo] HTTP 200, con valor 1/9: ...
  [solo_cap] HTTP 200, con valor 0/1: MarketCap=vacío
  info: marketCap=5.10T, enterpriseValue=ausente, trailingPE=ausente, forwardPE=ausente, trailingEps=8.93, forwardEps=9.16, ...
  info ausentes (11/20): enterpriseValue, trailingPE, forwardPE, ...  [quoteType=EQUITY]
  quoteSummary HTTP 200
    defaultKeyStatistics: enterpriseValue=ausente, forwardPE=ausente, pegRatio=ausente, trailingEps=8.93, ...
    summaryDetail: módulo ausente
    financialData: módulo ausente
    price: marketCap=ausente, regularMarketPrice=ausente, currency=USD
  v7 quote HTTP 200: marketCap=ausente, trailingPE=38.20, ...
  fast_info: marketCap=4.90T, shares=14.53B, last_price=341.43, currency=USD
  get_valuation_measures(freq='trailing', periods=0):
                             Current
    Market Cap                   NaN
    Enterprise Value/EBITDA    29.55
  get_valuation_measures(freq='quarterly', periods=2): (DataFrame vacío)
  derivados: pe_trailing=38.23, pe_forward=37.27, enterprise_value=5.07T, market_cap=4.96T
  comparación con la web de Yahoo (2026-12-10, precio de referencia 341.43; tolerancia 3 %):
    precio ahora 341.43 (+0.00 % frente al de referencia: las medidas que dependen del precio se mueven igual)
    market_cap       web    5.15T | tabla ausente (sin dato) | info 5.10T (-0.97 %, ok) | derivado 4.96T (-3.67 %, fuera) | fast_info 4.90T (-4.85 %, fuera)
    enterprise_value web    5.17T | tabla ausente (sin dato) | info ausente (sin dato) | derivado 5.07T (-1.98 %, ok)
    pe_trailing      web    38.92 | tabla ausente (sin dato) | info ausente (sin dato) | derivado 38.23 (-1.76 %, ok)
    pe_forward       web    37.27 | tabla ausente (sin dato) | info ausente (sin dato) | derivado 37.27 (+0.01 %, ok)
    peg              web     3.94 | tabla ausente (sin dato) | info ausente (sin dato)
    ...
    ev_ebitda        web    29.55 | tabla 29.55 (+0.00 %, ok) | info 29.50 (-0.17 %, ok)
FIN: 1/1 símbolos con alguna respuesta útil de Yahoo.
```

### 1.4 Demostración por código de la hipótesis H1 (sin Yahoo: solo las funciones puras del feed, valores sintéticos)

```
$ cd scripts && python - <<'EOF'
import fetch_market_data as fm
prof = {"market_cap": 5_100_000_000_000, "enterprise_value": 5_150_000_000_000, "pe_trailing": 38.2, "pe_forward": 37.3, "ev_ebitda": 29.5}
full = {"ev_ebitda": 29.55, "ev_revenue": 10.65}
nc, note = fm._valuation_without_cap(full, prof["market_cap"])
print("tabla sin cap utilizable:", nc, "| nota:", note)
merged = fm.merge_valuation(prof, nc, cap_from_info=True)
print("antes del merge:", sorted(prof))
print("después        :", sorted(merged))
print("perdidos       :", sorted(set(prof) - set(merged)))
EOF
tabla sin cap utilizable: {'ev_ebitda': 29.55, 'ev_revenue': 10.65} | nota: None
antes del merge: ['enterprise_value', 'ev_ebitda', 'market_cap', 'pe_forward', 'pe_trailing']
después        : ['ev_ebitda', 'ev_revenue', 'market_cap']
perdidos       : ['enterprise_value', 'pe_forward', 'pe_trailing']
```

### 1.5 Pruebas, lint y barrido

```
$ python -m pytest tests/test_probe_valuation.py -q
42 passed in 0.48s

$ ruff check scripts/probe_valuation.py tests/test_probe_valuation.py      # reglas ampliadas del entorno
All checks passed!
$ ruff check --select F scripts tests                                         # la puerta de ci.yml
All checks passed!

$ python -m pytest -q -x -p no:cacheprovider                                  # suite completa
2587 passed, 1 warning in 246.31s (0:04:06)      # el aviso: DeprecationWarning de feedparser en tests/test_backend_fixes2.py (prueba antigua, ajena a esta rama). Python local 3.13.18; CI usa 3.14

$ python auditorias/logs_tabla_valoracion/barrido_privacidad.py              # ISIN, ids de ficha, URL de Supabase, JWT, claves sb_/service_role, huellas
barrido: 4 ficheros revisados, 0 con coincidencias
exit=0
```

Además, `tests/test_workflows_H4.py` y `tests/test_workflows_F1.py` recorren TODOS los `.yml` (incluido el nuevo) buscando formas de URL de
Supabase, claves, JWT, tokens de GitHub, ISIN e ids de ficha, y `${{` dentro de `run:`: pasan con el workflow nuevo dentro.

---

## 2. Qué demuestra cada prueba y qué NO

| Prueba | Demuestra | NO demuestra |
|---|---|---|
| `test_fmt_*`, `test_num_*` | Formato compacto (5.15T/171.49B) y saneado del texto (sin `|<>` ni comillas invertidas). | — |
| `test_pct_diff_y_veredicto` | % de diferencia con signo, borde de 3 % dentro, 3,01 % fuera, «sin dato» si falta algo o la referencia es 0. | — |
| `test_derivados_de_aapl_cuadran_con_la_web` | Con las cifras de la web: P/E = 341,43 / 8,93 = 38,23 (−1,76 %, ok); EV = 29,55 × 171,49B = 5,07T (−1,98 %, ok). **Y que precio × acciones (4,96T) sale −3,67 %: FUERA.** | Que `info.trailingEps` de Yahoo sea de verdad 8,93 (el BPA diluido): eso solo lo dice el run real. |
| `test_control_negativo_un_bpa_equivocado_sale_fuera` | **Control negativo**: con el «BPA (ttm)» 32,66 de la página el P/E sale 10,45 y la comparación lo marca «fuera» (−73 %). Si la comparación dijera «ok» a todo, falla. | — |
| `test_derivados_no_mezclan_divisas_*` | Sin EV derivado si cotización y estados van en divisas distintas (ASML en Nasdaq, SAN.MC); sin P/E con BPA ≤ 0. | Que `financialCurrency` llegue siempre en `info`. |
| `test_la_primera_variante_es_la_peticion_exacta_*` | La variante `yf_exacta` lleva los MISMOS tipos, `period1`, `period2` y URL que yfinance 1.7.0 y que `fm._valuation_request` del feed; las claves salen de `yq._VALUATION_MEASURE_LABELS`. | Que Yahoo responda igual a la sonda y al feed (cookies/crumb distintas en otro momento). |
| `test_variantes_cubren_lo_pedido` | Están las variantes del encargo (web, `period1` reciente, `quarterly`, `annual`, sin prefijo, un solo tipo) y ninguna lleva `crumb` a mano. | Que esas sean TODAS las variantes razonables (ver H2). |
| `test_resumen_*` | Distingue «no devuelto» (Yahoo no nombra el tipo), «vacío» (lo nombra sin puntos con valor) y «ok» con la fecha más reciente; recoge el `error` de Yahoo (p. ej. crumb inválida). | La forma exacta de la respuesta real de hoy (la de los fakes es la que ya usaban `yf_tabla_fakes.py` y el log del 8-12). |
| `test_ejecucion_completa_*` | Con cliente falso: salen todos los bloques del encargo, 9 peticiones propias por símbolo, la comparación solo para AAPL, ni «crumb» ni «cookie» en la salida. | Nada de Yahoo real. |
| `test_un_429_para_la_sonda_limpia` | Un 429 para en seco: sale 1, no prueba el símbolo siguiente, no reintenta. | El 429 que lanza yfinance por dentro de `info`/`fast_info` se convierte en `RateLimited` por nombre de clase (`YFRateLimitError`); probado solo por lectura. |
| `test_sin_respuestas_utiles_*` | Todo falla → exit 1; argumentos malos → exit 2. | — |
| `test_la_sonda_no_escribe_ficheros_*` | El código no contiene `open(`, `.write`, `to_csv`, `to_json` ni importa el feed. | Que yfinance no escriba su propia caché de zona horaria/cookies en disco (sí lo hace, fuera del repo; no es `data.json`). |
| `test_wf_*` | Solo `workflow_dispatch`, `contents: read`, sin secretos/vars/Supabase, sin commits ni despliegue, sin `if:` de main, mismos 3 primeros pasos (checkout, Python, instalación con hashes) que `symbol-probe.yml`, input por variable de entorno. | Que GitHub deje lanzarlo desde la rama sin estar en `main` (supuesto S1). |

**Qué prueba podría repetir el mismo error que el código:** las de `series_summary` usan la forma de respuesta que yo creo que da Yahoo
(`meta.type` + clave con lista de puntos `{asOfDate, reportedValue.raw}`), la misma que lee yfinance. Si Yahoo hubiera cambiado esa forma
(p. ej. los valores ya no en `reportedValue.raw`), la sonda diría «vacío (n puntos sin valor)», y eso SÍ lo vería Alex en el log: por eso
el estado distingue «vacío con puntos» de «vacío sin puntos».

**Qué tendría que cumplirse para que la sonda fuese incorrecta:** que yfinance 1.7.0 pidiera la tabla con otros parámetros que los
que reproduce `yf_exacta` (lo descarta la prueba de equivalencia con `fm._valuation_request`), o que la web use un endpoint que la sonda no
pregunta (posible: ver H3).

---

## 3. Decisiones y supuestos (los decide Alex)

1. **El workflow NO lleva la condición `github.ref == 'refs/heads/main'`** que tienen el resto de sondas: el encargo pide lanzarlo desde
   la rama. Es seguro porque no tiene secretos ni permisos de escritura. *Postura contraria*: todos los diagnósticos manuales corren solo
   en `main` por coherencia; si se fusiona, convendría añadírsela para que nadie lo lance desde una rama vieja. Recomiendo dejarlo así
   mientras dure el diagnóstico y decidir al fusionar.
2. **Tolerancia ±3 %** (la del encargo) contra valores web de un momento fijo. El precio se mueve: la sonda imprime el precio del momento y
   su % frente a 341,43 para que se pueda descontar. Las medidas que no dependen del precio (EV/EBITDA, EV/Revenue con EV fijo) no se mueven
   igual.
3. **EV derivado solo con la misma divisa** en cotización y estados. Para ASML (USD/EUR) y cualquier ADR, (EV/EBITDA) × EBITDA mezclaría
   divisas: no se deriva y se dice por qué.
4. **P/E derivado con `info.trailingEps`** (que yfinance toma de `defaultKeyStatistics`). Se imprime también `epsTrailingTwelveMonths` (de
   `/v7/finance/quote`) para ver si coinciden. Nunca se usa la cifra «Beneficios por acción (ttm)» de la página.
5. **Peticiones extra, más allá del encargo**: `quoteSummary` crudo (`defaultKeyStatistics`, `summaryDetail`, `financialData`, `price`) y
   `/v7/finance/quote` por separado. `info` mezcla los dos (yfinance 1.7.0, `_fetch_info`: primero quoteSummary y luego la cita v7 encima),
   así que sin separarlos no se sabría de cuál falta cada campo. También la tabla `quarterly` (2 periodos).
6. **Ritmo**: 1,5 s entre peticiones propias, 4 s entre símbolos; 429 → parada limpia. Unas 11 peticiones propias por símbolo (7 variantes
   + quoteSummary + v7 + tabla trailing + tabla quarterly) más las de yfinance para `info` (2) y `fast_info` (1-2). Para 5 símbolos, unos
   2-3 minutos. *Postura contraria*: menos variantes = menos riesgo de 429; las 7 juntas cuestan ~10 s por símbolo y responden a la
   pregunta 1 en un solo run, que es lo que pide el encargo.
7. **Hosts**: `query2` para series y quoteSummary (el `_BASE_URL_` de yfinance) y `query1` para v7 (como yfinance), para que la sonda vea lo
   mismo que el feed. Las peticiones van por la sesión de yfinance (`YfData().get`): cookies y crumb las pone yfinance y nunca se imprimen.

## 4. Desviaciones del diseño (listadas desde el principio)

- **REQUISITO CAMBIADO**: no. Ninguna prueba antigua se ha tocado; solo se añade un fichero de pruebas.
- **Capitalización derivada = precio × acciones NO cuadra** con la web (−3,67 % con las cifras de la página: 5,15T / 341,43 ≈ 15,08B
  acciones, no 14,53B). Se imprime igual (sirve para verlo), pero la prueba la fija como «fuera»: no es una fuente válida tal cual.
- `fast_info.shares` puede no ser el mismo recuento que `sharesOutstanding`: se imprimen los dos.
- La sonda no se apoya en `symbol_probe.py` ni en el feed (para no acoplarla); la equivalencia con la petición del feed se comprueba en
  una prueba, no compartiendo código.

## 5. Hipótesis (SIN verificar con datos de Yahoo)

**H1 — La «cobertura de perfil» del log se mide DESPUÉS del merge, y el merge borra el P/E y el EV de `info`. (Verificado por código, no
por datos.)** En `attach_profiles` la línea `profile coverage` cuenta los campos de cada acción tras `s.update(prof)`, y `prof` ya pasó por
`merge_valuation`. Con una tabla que solo trae EV/EBITDA y EV/Revenue (lo que vio el run del 8-12), la ruta D-01c (`_valuation_without_cap`)
la da por utilizable (EV/EBITDA es medida núcleo) y `merge_valuation(..., cap_from_info=True)` quita todo lo que la tabla no trae:
`enterprise_value`, `pe_trailing`, `pe_forward` (sección 1.4). Por tanto **«enterprise_value 1/30, pe_trailing 1/30» NO prueba que
`Ticker.info` venga sin esos campos**: puede que vengan y el feed los borre. Es coherente con que la única acción con valor sea una cuya
tabla no se pudo usar. Lo zanja la línea `info:` de la sonda. Si `info` sí trae `trailingPE`/`forwardPE`/`enterpriseValue`, el dashboard
vacío es efecto de nuestra regla D-01c («lo que la tabla no trae se quita, nunca se completa con `info`»), pensada para que una empresa
con pérdidas muestre «—» como Yahoo, no para una tabla a la que Yahoo ha dejado de poner series.

**H2 — Yahoo ha dejado de publicar en `fundamentals-timeseries` las series `trailing*` que dependen del precio** (MarketCap,
EnterpriseValue, PeRatio, ForwardPeRatio, PegRatio, PsRatio, PbRatio), y conserva las dos razones EV/EBITDA y EV/Revenue. Lo decide la
comparación de variantes: si `quarterly`/`annual` sí traen MarketCap/PeRatio y `trailing` no, el problema es solo del prefijo; si
`web` (con `merge=false&padTimeSeries=true`) sí trae datos, es de parámetros; si ninguna los trae, Yahoo ya no los publica ahí.
Observación por lectura de yfinance 1.7.0: la columna «Current» no es el valor «de hoy», sino el último punto de cada serie `trailing`
(`series[max(series)]`), sea de la fecha que sea.

**H3 — La columna «Actual» de la web no sale de la serie**, sino de quoteSummary/cita con el precio del momento (P/E, P/E anticipado, PEG,
P/S, P/B, capitalización y EV están en `summaryDetail`/`defaultKeyStatistics`/`price` con los nombres de la sección 3 del encargo). La
sonda imprime esos módulos crudos: si traen los 9 valores y cuadran con la web, esa es la fuente; si llegan vacíos también a la sonda,
Yahoo los sirve solo con otra sesión/cabeceras (no comprobable desde aquí).

**H4 — `info.trailingEps` es el BPA diluido ttm (8,93 para AAPL)**. Si llega otra cifra (p. ej. la 32,66 de la página), el P/E derivado
saldría «fuera» en la comparación: el control negativo demuestra que la sonda lo vería.

**S1 (supuesto de GitHub, no verificado)** — De memoria, `workflow_dispatch` solo funciona si el fichero del workflow existe en la rama
por defecto; un workflow que solo existe en una rama puede no aparecer en «Run workflow» ni aceptar `gh workflow run --ref`. No pude leer
la documentación (docs.github.com no resuelve desde este entorno). Ver la sección 6 para cómo actuar si pasa.
**Evidencia tras empujar la rama** (solo lectura, sin lanzar nada):

```
$ gh api "repos/FractalBuddy/portfolio_dashboard/actions/workflows?per_page=100" --jq '.workflows[] | "\(.path) \(.state)"'
.github/workflows/ci.yml active
.github/workflows/fund-lag.yml active
.github/workflows/fund-probe.yml active
.github/workflows/keepalive.yml active
.github/workflows/nav-probe.yml active
.github/workflows/personal-full.yml active
.github/workflows/personal-nav.yml active
.github/workflows/publish-feed-v2.yml active
.github/workflows/supabase-keepalive.yml active
.github/workflows/symbol-probe.yml active
.github/workflows/update-data.yml active
dynamic/dependabot/dependabot-updates active
dynamic/dependabot/update-graph active
```

`valuation-probe.yml` NO está registrado. Eso apoya S1: tal como está, lo más probable es que «Run workflow» no lo muestre y que
`gh workflow run --ref` responda 404. **El requisito «ejecutable desde la rama sin fusionar» NO está demostrado** y probablemente no se cumple
solo con `workflow_dispatch`. No he lanzado nada para comprobarlo (sería ya el run real).

## 6. Cómo lanzarlo (Alex) y qué queda pendiente

1. Actions → «Valuation probe» → Run workflow → rama `claude/fervent-mayer-3u96vu` → símbolos vacío (los 5 por defecto) → Run.
   Alternativa por terminal:

   ```bash
   gh workflow run valuation-probe.yml --ref claude/fervent-mayer-3u96vu
   ```

2. Si GitHub no lo muestra o responde 404 (lo esperable, ver S1 y la evidencia de la sección 5), hay dos salidas y las decide Alex: (a) fusionar solo este PR (no toca el feed) y
   lanzarlo desde `main`; (b) que añada yo un disparador temporal (`pull_request` con filtro de rutas a la sonda) para que corra al abrir el
   PR, sin fusionar. Recomiendo (a): es un fichero de diagnóstico aislado y el resto de sondas ya viven en `main`.
3. Pegar el log del paso «Run valuation probe» en el chat. Con él: H1 (línea `info:`), H2 (líneas de variantes), H3 (módulos crudos) y H4
   (`trailingEps` y comparación de AAPL) quedan verificadas o descartadas, y se decide el arreglo del feed.

Pendiente o sin probar: todo lo que depende de Yahoo real (secciones 5 y 6); el comportamiento con 429 dentro de yfinance (solo por
lectura); la duración real del job (estimada en 2-3 minutos, `timeout-minutes: 15`).
