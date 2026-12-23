# FIXES — Refresco warm escalonado (apagado por defecto)

Rama `feed/warm-escalonado`, apilada sobre `feed/index-health-trozos`. Sin PR. Responde a P7 de `FIXES_ESCALA_V2.md`; diseño en `DISENO_ESCALA_V2.md` § 4.1. No se toca v1, el registro ni
ningún workflow.

## 1. Qué hace

Hoy, el primer run que pasa de 20 h refresca **todos** los warm a la vez. Encendido, cada run refresca como mucho ceil(warm activos / 8), los que llevan más tiempo sin intentarse primero.

- **No se escalonan:** hot, cold, las altas, los reintentos semanales y `--force-all`.
- **Límite de antigüedad:** un warm con más de 96 h sin refrescar entra aunque no haya cupo, y lo gasta.
- **Uno que falla no acapara el cupo:** se ordena por el último intento, no por el último éxito.
- **Los que esperan** conservan lo publicado, sin `stale`, y no cuentan como aplazados ni fallidos. `health.json` no cambia de forma; hay una línea nueva en el log.

## 2. Cómo se enciende

`WARM_STAGGER = True` en `scripts/feed_v2.py`, o `FEED_WARM_STAGGER=true` en el entorno del build (`false` lo apaga aunque la constante diga lo contrario). **Hoy la variable de repo no haría nada:**
`publish-feed-v2.yml` no la pasa al paso «Build feed v2», y no he tocado el workflow.

## 3. Apagado no cambia nada

- Test: tres runs seguidos (alta, a la hora y al día siguiente, con un símbolo que falla) dan el mismo sitio byte a byte y las mismas peticiones, sin variable, vacía y en `false`.
- Comprobado además contra el código de la rama anterior, con el registro sintético de 358 filas: 4.510 ficheros por run y la misma huella del sitio en los tres runs.

## 4. Simulación (tres semanas, runs de lunes a viernes, sin red)

| Filas | Warm activos | Apagado: warm en el run mayor | 8 runs/día: warm por run | 3 runs/día: warm en el run mayor |
|---|---|---|---|---|
| 358 | 271 | 271 | 34 | 67 |
| 1.000 | 760 | 760 | 95 | 190 |
| 2.000 | 1.520 | 1.520 | 190 | 380 |

Lo más viejo que llega a estar un warm: **71 h con 8 runs al día** (el fin de semana; entre semana, un día) y **96 h con 3 runs al día**. El validador admite barras de hasta 6 días.

**Conclusión: con 3 runs al día no conviene encenderlo.** Un warm dejaría de ser diario. El 8 viene del diseño, y la semana del informe de escala hubo unos 3 runs al día.

## 5. Efecto en los datos

Encendido, los warm dejan de refrescarse todos a la misma hora: en un mismo sitio unos llevarán el cierre de hoy y otros el de ayer, según el turno. `as_of` lo dice en cada símbolo.

## 6. Pruebas

`tests/test_warm_escalonado.py` (20).

| Control negativo | Resultado |
|---|---|
| encendido por defecto | 6 fallan |
| sin entrada de los muy antiguos | 1 falla |
| orden por último éxito | 1 falla |
| las altas también esperan | 5 fallan |
| `--force-all` también se escalona | 1 falla |
| los antiguos no gastan cupo | 1 falla |

```
ruff check --select F scripts tests   -> All checks passed!
pytest -q (completo, Python 3.14)     -> 3175 passed, 5 skipped
```

## 7. Preguntas

- **W1.** ¿Cuántos runs con trabajo hay de verdad al día con el disparador externo? Es el número que debe ir en `WARM_STAGGER_RUNS_PER_DAY`.
- **W2.** ¿Paso `FEED_WARM_STAGGER` al build en `publish-feed-v2.yml` (una línea, `${{ vars.FEED_WARM_STAGGER }}`) para poder encenderlo y apagarlo sin commit?
- **W3.** ¿Lo encendemos solo al pasar de ~800 filas, como decía el diseño? Con 358 no hace falta.
