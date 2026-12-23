# FIXES — `index.json` y `health.json` por trozos

Rama `feed/index-health-trozos`, apilada sobre `feed/dividend-yield`. Sin PR. Responde a P6 de `FIXES_ESCALA_V2.md`. No se toca v1, `registry.json`, ningún
workflow ni ningún tope que ya existiera.

## 1. Qué cambia

Cuatro ficheros nuevos hoy, con los mismos datos que los enteros:

| Fichero | Contenido | Hoy (banco, 358 filas) |
|---|---|---|
| `index-root.json` | `index_format: 2`, `generated_at`, `lists`, `total` y la huella de cada trozo | 214 B |
| `index/000.json` | 500 filas por trozo, en el orden del registro; sin `generated_at` | 50 KB |
| `health-root.json` | todo `health.json` menos `symbols`, más la huella de cada trozo | 828 B |
| `health/000.json` | el estado de 500 símbolos por trozo | 43 KB |

- **`index.json` y `health.json` se publican igual.** Con el generador de `main` y el de esta rama sobre el mismo registro de 358 filas (Yahoo falso, reloj fijo, tres
  runs seguidos), todos los ficheros de `main` salen idénticos byte a byte salvo `manifest.json` y `manifest-root.json`, que ganan las entradas nuevas.
- **Validador:** la raíz tiene que listar exactamente los trozos que hay, con su huella, y los trozos unidos tienen que ser iguales al entero.
- **Descarga y caché:** `site_download.py` y `site_cache.py` no cambian; los trozos son ficheros globales corrientes para los dos formatos de manifiesto.
- **Estado del run siguiente:** sale de `health.json`; si no está, de sus trozos.

## 2. Cuando el entero no quepa

`MONOLITH_REQUIRED` (en `feed_v2_common`) vale `True`: si `index.json` o `health.json` pasa de su tope, **no se publica nada**, como hasta ahora. Con `False`, el que no
quepa se omite y quedan sus trozos; el que cabe se sigue publicando, y el validador no admite que falte uno que cabe. No lo he activado porque un cliente que solo lea
`index.json` recibiría un 404.

| Filas | `index.json` (tope 180 KB) | `health.json` (tope 200 KB) | Trozo mayor (tope 160 KB) | Trozos |
|---|---|---|---|---|
| 1.000 | 140 KB | 119 KB | 70 KB | 2 + 2 |
| 1.300 | no cabe | 155 KB | 70 KB | 3 + 3 |
| 2.000 | no cabe | no cabe | 71 KB | 4 + 4 |

Medido con `build_index` y `build_health` reales y la composición del registro real, sin generar las series. La forma llega a 3.000 símbolos: la raíz del manifiesto admite 20
ficheros globales y se usarían los 20.

**Para pasar de 1.000 filas faltan decisiones tuyas**, que no he tomado: `MAX_REGISTRY_SYMBOLS` (1.000), `MAX_SITE_FILES`, `MAX_SITE_BYTES` y `MONOLITH_REQUIRED`.

## 3. Qué tendría que hacer el cliente

Está en `docs/CONTRATO_FEED_V2.md` § 3. En corto: pedir `index-root.json`; si da 404 o el formato no es 2, usar `index.json`; bajar solo los trozos cuya huella cambió, comprobarla
y unirlos en orden; si un trozo no casa (Pages puede mezclar dos runs unos minutos), quedarse con el índice anterior. Para `counts` y `problems` basta con `health-root.json`.
Hasta ~1.000 filas es opcional.

**Ahorro:** un trozo del índice cambia cuando cambia `as_of`, 1-2 veces al día, no en cada run. El estado de `health` cambia en todos los runs: ahí los trozos solo resuelven el tope.

## 4. Decisiones

- **500 por trozo y no por letra o nivel:** conserva el orden del registro, no necesita un mapa y cabe en los 20 globales sin tocar el formato 2 del manifiesto. A cambio, un alta
  en medio del registro desplaza filas entre trozos.
- **Los trozos son obligatorios para el validador** desde el primer run: generador y validador salen del mismo commit.
- **Topes nuevos** (solo de los ficheros nuevos): raíz del índice 120 KB, raíz de health 60 KB, trozos 160 KB. Un trozo lleno se queda por debajo del 50 % (sin avisos).

## 5. Pruebas

`tests/test_index_health_trozos.py` (34): identidad de lo anterior, recomposición, listas, sitio anterior sin trozos, 14 manipulaciones que el validador rechaza, ficheros que faltan o
sobran, el camino sin enteros de punta a punta (generar, validar, descargar por los dos formatos, run siguiente) y tamaños a 1.000, 1.300 y 2.000.

| Control negativo | Resultado |
|---|---|
| no se lee el estado de los trozos | 2 fallan |
| trozos con `generated_at` | 19 fallan |
| el entero se omite siempre que no cabe | 1 falla |
| validador sin comparar con el entero | 4 fallan |
| validador sin huella | 1 falla |
| validador sin mirar trozos de más | 4 fallan |
| admite omitir un entero que cabe | 1 falla |
| sin entero, no aplica las reglas del índice | 3 fallan |

Tests adaptados («REQUISITO CAMBIADO»): los que enumeran los ficheros globales (`test_activar_tramo1`, `test_top50_F6`, `test_impl2_*`) y el ayudante de `test_sanity_check_v2`, que rehace los
trozos al manipular un entero.

```
ruff check --select F scripts tests   -> All checks passed!
pytest -q (completo, Python 3.14)     -> 3155 passed, 5 skipped
# una pasada anterior, con la máquina cargada, dio 1 fallo de tiempo en test_seguridad_H3 (0,27 s; límite 0,2 s), código que esta rama no toca; repetida entera: 0 fallos
```

## 6. Riesgos y no hecho

- **Vuelta atrás:** un `site_download.py` anterior rechaza las rutas nuevas («ruta fuera del contrato»), igual que pasó con `crypto/h` y `p.json`. Si se revierte el código con el sitio ya
  publicado, hay que contar con ello.
- **El cliente privado no lo he podido mirar.** Si aplica una lista cerrada a los ficheros globales de `manifest.json` o `manifest-root.json`, hay que ampliarla antes de fusionar.
- No probado en Actions ni en Pages reales.

## 7. Preguntas

- **T1 (antes de fusionar).** ¿El cliente tolera entradas nuevas en `files` de los dos manifiestos?
- **T2.** ¿Quién y cuándo pone `MONOLITH_REQUIRED = False`? Propongo hacerlo a la vez que se suba el tope del registro, con el cliente ya leyendo los trozos.
- **T3.** Los topes de registro, ficheros y bytes para pasar de 1.000, ¿los subo en su sesión, con el banco repetido?
