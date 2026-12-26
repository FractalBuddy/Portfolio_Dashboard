# Splits: se publican solos si cuadran; un salto sin explicación retiene solo ese símbolo

Rama `feed/splits-automaticos`, desde `main` en `c2647df`. Sin PR, sin fusionar y sin lanzar ningún workflow.

## Problema (verificado en el código)
Un split de **un** símbolo hacía fallar la continuidad y no se publicaba **nada** hasta lanzar a mano con `allow_regression`:
* v2: salto de precio fuera de ×0,5-×2, mediana de cierres solapados a más del 5 % de 1 y años cerrados reescritos (esto último también con un 3:2 o un 5:4).
* v1: solo con saltos de más de ×5 (un 10:1 sí, un 4:1 no).

## Qué hace ahora

| Caso | Resultado |
|---|---|
| Yahoo anuncia el split y las series cuadran | Se publica con la serie ajustada. `health` lleva `splits: {símbolo: [[fecha, ratio]]}` |
| Salto o reescalado sin split, o que no cuadra con el ratio | **Solo ese símbolo** se queda en lo publicado (`stale`). `health` lleva `held`, y sale un `Alert`: aviso en el run y `/fail` a Healthchecks |
| Split anunciado, serie sin ajustar o a medias | Igual: retenido, y se resuelve solo en el run en que cuadre |
| Más símbolos que el tope de AT-04 (3 %, mínimo 2) | No se retiene ninguno y el validador bloquea todo, como antes |
| `allow_regression` | El generador ya recibe la entrada (no la recibía) y suelta **todos** los retenidos que Yahoo devuelva en ese run |

* **Una sola copia de las reglas.** `sanity_check_v2.symbol_continuity` y `sanity_check.row_continuity` las usan el validador y, antes de publicar, el generador.
* **El validador no se fía de `splits`.** Recibe fecha y ratio y repite las cuentas (`scripts/splits.py`, solo biblioteca estándar) con su propia descarga de lo publicado. Si no cuadran, bloquea.
* Un retenido en v2 no cuenta como fallo (no pasa a `invalid`), le toca en cada run y no caduca a los 30 días.
* `latest.json`, el diario y las filas de v1 no cambian de forma. Los campos nuevos van solo en `health`, son opcionales y solo aparecen si hay casos.

## Tolerancias

| Constante | Valor | Por qué |
|---|---|---|
| `TOLERANCE` | 2 % | Es la de `REBASE_TOLERANCE`. Cubre retoques y redondeo, y separa ratios parecidos (2:1 de 21:10) |
| `MAX_ODD_BARS` | 2 por año | La última barra publicada puede ser de una sesión abierta, y Yahoo corrige alguna suelta. Más es una serie a medias |
| `MIN_OVERLAP` | 3 fechas | La de la regla que ya había. Al menos 3 deben ser anteriores al split |
| Escalón en la fecha y entre años | más cerca de 1 que del ratio (en logaritmo) | Detecta una serie a medias y deja sitio al movimiento real: ±22 % en un 3:2, ×2 en un 4:1 |
| `STEP_MIN_RATIO` | 1,4 | Por debajo, el escalón se confunde con un día normal. Ahí deciden solo las fechas comunes |
| `LOOKBACK_DAYS` | 10 días | Yahoo puede ajustar el pasado días después de publicarse la fecha del split |

Después de corregir por el split, el precio tiene que cumplir además el límite de siempre (×0,5-×2 en v2, ×5 en v1).

## Decisiones y supuestos
1. **Muchos splits confirmados a la vez también bloquean** (mismo tope). Es una lectura estricta del acuerdo: protege de un `fetch` comprometido que declare splits falsos coherentes.
2. **v1 conserva su umbral de ×5** para los saltos sin anuncio. Un 4:1 sin anunciar pasa igual que antes. Un split **anunciado** que la serie no refleja sí se retiene, sea cual sea su tamaño desde 1,4.
3. El ratio de Yahoo es nuevas/antiguas (4 = 4:1; 0,1 = 1:10) y `Close` sin `auto_adjust` viene ajustado por splits. Así lo trata el código de yfinance.
4. Un desplome real de más del 50 % en v2 también queda retenido: necesita `allow_regression`, como antes, pero ya no para a los demás.

## Límites conocidos
* Un movimiento real muy grande el mismo día de un split pequeño (más de ±22 % en un 3:2) deja el símbolo retenido hasta `allow_regression`.
* Un split anunciado de menos de 1,4 con la serie sin ajustar se publica con su escalón, como antes; cuando Yahoo ajuste el pasado se corrige solo si es en los 10 días siguientes.
* Si la fila del día del split viene sin cierre, `yf_history` la descarta y el split se pierde: el símbolo se retiene.
* v1: si un retenido lleva más de 30 días y además Yahoo falla en ese run, la fila desaparece (regla `STALE_CARRY_MAX_DAYS` de siempre). En `funds` (4 filas), dos retenidos
  superan el 30 % de filas antiguas y el validador bloquea.
* El validador de v2 solo baja los dos últimos años del sitio anterior. En los anteriores no compara valores: comprueba que no haya un escalón entre años. El generador sí los compara todos.
* Mientras haya un retenido, Healthchecks sigue en rojo.

## Pruebas
* Nuevas: `tests/test_splits_e2e.py` (63, generador y validador de v1 y v2 de extremo a extremo) y `tests/test_splits.py` (17, las cuentas).
* **Rojo**: con los scripts de `main`, 60 de las 63 fallan. En los casos de comportamiento, con el error de siempre (`salto de nivel ... AAPL x0.25`); en los que fuerzan un split
  falso, solo porque la función nueva no existe allí.
* **Verde**: suite completa, 3.371 pasan y 6 se saltan (entre ellos la lista privada, que necesita el secreto de CI). `ruff check --select F scripts tests` limpio (0.17.7).
  Python 3.13 y yfinance 1.8.0; CI usa Python 3.14.
* **Controles negativos**: un ×100 con un split falso declarado sigue bloqueando. Además, 8 mutantes (fiarse de la bandera, quitar cada comprobación, olvidar a los retenidos): los 8 caen.
* REQUISITO CAMBIADO en tres tests anteriores: las huellas del job `fetch` (la variable nueva se quita antes de comparar) y
  `test_rebase_por_split_baja_la_serie_entera_otra_vez` (rebase sin split anunciado, que ahora se retiene: corre con `allow_regression`).

## No probado
* **Yahoo real**: cuándo aparece el split, si el pasado se ajusta a la vez y qué ratio da en casos raros (escisiones, dividendos en acciones). Todo son dobles. El formato de la columna
  «Stock Splits» se ha comprobado con el código real de yfinance 1.8.0 y una respuesta HTTP **sintética**.
* Los workflows en Actions, el aviso real a Healthchecks y cómo pinta el cliente un símbolo con `stale` durante semanas.
