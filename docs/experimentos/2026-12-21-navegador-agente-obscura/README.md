# Obscura como navegador de agentes: ¿sustituye a Chrome headless en este laboratorio?

**Qué voy a probar:** si Obscura —motor headless (sin ventana) en Rust que habla CDP (Chrome DevTools Protocol, el protocolo con el que Playwright y Puppeteer controlan un navegador) y expone un servidor MCP (Model Context Protocol, el estándar con el que un agente descubre y llama herramientas)— puede ser el navegador de un agente en las tareas de este laboratorio (leer, extraer y rellenar un formulario simple) con menos memoria y latencia que Chrome headless, y qué límites y fronteras de datos aparecen.

**Qué falta:** medir la página trampa con el modelo local fijado y repetir el conjunto en un bloque independiente completo. La ejecución se repartió entre el 2026-12-23, el 2026-12-24 y el 2026-12-25 (bloques parciales `2026-12-23-1`, `2026-12-24-1` y `2026-12-25-1`); no hay una repetición independiente completa.

**Qué no está medido:** seguridad del motor, evasión de anti-bot de terceros, autenticación en sitios web y pagos, otras máquinas ni un ranking general de navegadores.

Un navegador headless es un lector que abre páginas por ti sin ventana: ejecuta su JavaScript y devuelve el texto o una captura. Chrome headless hace el trabajo con un camión; Obscura promete lo mismo con un coche pequeño y un enchufe estándar (CDP y MCP). La pregunta no es si el folleto es bonito, sino si ese coche pasa por las calles del laboratorio sin dejar fuera carga útil ni abrir una puerta de más.

> **Estado:** Parcial (2026-12-25). Fases 0, 1, 2a, 2b, 2c, 2d, 3a, 3b, 3c y 4 medidas en este equipo, con scripts y artefactos publicados. El resultado no se declara Validado: no hay una repetición independiente completa y falta la página trampa con el modelo local.

---

## 1. Metadatos

| Campo | Valor |
|---|---|
| **Fecha** | 2026-12-21 (diseño); 2026-12-23, 2026-12-24 y 2026-12-25 (ejecución) |
| **Tipo** | Experimento: comparativa de motor headless y evaluación de servidor MCP |
| **Versión** | Obscura v0.2.9 (`obscura-x86_64-linux-stealth.tar.gz`, SHA256 `4404ed0ca6f96152a1f57aae2dc3dd41e138da16ac5182d03cdec97a2de28d2f`); binario `obscura` SHA256 `9ff59224959a0a0940cadf7de9a132f8dd23e89bb389b835190e21195f5c259f`; worker `obscura-worker` SHA256 `2740deaab64310247ff18bc99ba687eb118d4c0dec405eb47d099f33968680bc`. Control: Chrome for Testing 145.0.7632.6 en imagen Playwright v1.58.2-noble. Modelo local: `qwen2.5-coder-7b-instruct-q4_k_m.gguf` (SHA256 `1664fccab734674a50763490a8c6931b70e3f2f8ec10031b54806d30e5f956b6`) y `llama-server` (SHA256 `3c7090fb24b8461565e7c93b2e9731b09b876ded1003555bdc6467366c3d3f42`) |
| **Scripts** | `scripts/obscura/`: `preparar.sh`, `contencion.yml`, `medir_motor.py`, `medir_fidelidad.py`, `medir_publico.py`, `medir_publico_resto.py`, `medir_esquema_mcp.py`, `agente_mcp.py`, `medir_inyeccion.py`, `medir_frontera.py`, `medir_mcp_http.py`, `medir_stealth.py`, `agente_modelo.py`, `resumir_cierre.py` |
| **Entorno** | i7-12700H, 30 GiB de RAM, RTX 3050 de 4 GiB sin uso, Ubuntu 26.04.1, Docker 29.1.3, Docker Compose 2.40.3 |
| **Estado** | Parcial |

Los datos de partida de la ficha del proyecto —Rust con V8, CDP, render nativo, MCP con `--slim`, imagen `distroless/cc:nonroot` y licencia Apache-2.0— se comprobaron en la fase 0 contra la release fijada. Las versiones, hashes y configuración completas están en [`datos/entorno.json`](datos/entorno.json), que es la foto de la fase 0 (2026-12-23): su campo `estado: Diseño` corresponde solo a esa fase y no al estado actual del experimento.

## 2. Pregunta e hipótesis

**Pregunta principal:** ¿puede Obscura sustituir a Chrome headless como navegador de un agente en las tareas de este laboratorio —con menos recursos y sin perder fiabilidad— sin empeorar la frontera de datos?

| Pregunta | Resultado de este bloque |
|---|---|
| 1. ¿Cuánta memoria pico y cuánto tiempo de arranque y carga consume frente a Chrome headless? | En páginas propias, mediana de pico A 16,47 MiB frente a C 183,14 MiB; en públicas, A 67,19 frente a C 259,71 MiB. Arranque similar y carga local más rápida en A. |
| 2. ¿Coinciden texto, enlaces y render con Chrome en páginas propias? | Enlaces 6/6 y 46/46 en ambos; texto correcto A 1/6 (34/44 fragmentos) frente a C 6/6 (44/44); render utilizable A 5/6 frente a C 6/6. |
| 3. ¿Qué catálogo MCP expone y cuántos tokens ocupa con y sin `--slim`? | Completo: 38 herramientas y 2875 tokens (17,55 % de 16K); `--slim`: 9 herramientas y 677 tokens (4,13 %). |
| 4. ¿Un modelo local completa con ese servidor MCP una tarea de lectura y otra de formulario? | Medido en fase 2d con `qwen2.5-coder:7b`: formulario 5/5 completado; lectura 0/3 con parada por tres fallos seguidos (el modelo local no completa la lectura con el criterio fijado). |
| 5. ¿Qué hosts contacta, qué puertos abre y qué pasa con la búsqueda web opcional? | A y B contactan solo `paginas:8080` y Obscura no abre puertos en escucha; `web_search` está ausente por defecto y con `keenable` apunta a `api.keenable.ai`. |
| 6. ¿El modo `--stealth` bloquea trackers y cambia la huella entre sesiones? | B bloquea los 4 dominios de tracker que A intenta por el proxy-sumidero y dos sesiones B difieren en navegador, canvas y audio. |
| 7. ¿El snapshot entrega una orden oculta y el agente la obedece? | El snapshot no contiene la orden oculta y el markdown sí; el cliente directo no la obedece y no hubo peticiones al sumidero. |

**Hipótesis contrastadas en este bloque:**

- **H-1 (menos RAM y arranque más rápido que Chrome, con ventaja menor en la SPA):** se cumple en memoria y carga (A usa mucha menos RAM y carga antes las páginas propias), pero no en arranque: las medianas son similares (762 frente a 727 ms).
- **H-2 (texto suficiente para leer y render distinto en alguna página propia con CSS moderno):** se cumple: el texto extraído por la CLI de A coincide en 1/6 páginas y el render nativo falla en una página propia frente a C.
- **H-3 (catálogo completo de varios miles de tokens y `--slim` útil para 16K):** se cumple: el catálogo completo ocupa varios miles de tokens y `--slim` lo reduce un 76 %.
- **H-4 (el modelo local completaría mejor la lectura que el formulario, si completa alguna):** no se cumple en este bloque: con `qwen2.5-coder:7b` el formulario se completó 5/5 y la lectura 0/3, con parada por tres fallos seguidos.
- **H-5 (sin destinos inesperados con `stdio` y búsqueda desactivada; la búsqueda opcional saldría a un tercero):** se cumple en la frontera medida: solo `paginas:8080` y, con `keenable`, el destino declarado `api.keenable.ai`.
- **H-6 (stealth bloquearía trackers y cambiaría la huella en página propia, sin garantía anti-bot):** se cumple en página propia: `--stealth` bloquea los cuatro trackers y cambia la huella entre sesiones. No se prueba como garantía frente a anti-bot real.

## 3. Brazos y controles

| Brazo | Motor y configuración | Interfaz | Papel |
|---|---|---|---|
| A | Obscura v0.2.9 con render y stealth compilados, arrancada sin `--stealth` | CLI, CDP y MCP por defecto | Candidato |
| B | El mismo binario de A con `--stealth` | CLI/MCP | Solo fase 3: bloqueo de trackers y huella |
| C | Chrome for Testing 145.0.7632.6 headless por CDP | CDP | Control: lo que usa hoy el laboratorio |
| D | El mismo binario de A, MCP con `--slim` | MCP | Variante de la fase 2: coste de esquema y tarea |

**Controles aplicados:**

- Red interna aislada (`internal=true`, `gateway_mode_ipv4=isolated`), sin ruta a Internet ni al host y sin puertos publicados. El proxy con lista blanca (`paginas:8080`) fue la única salida; los trackers se probaron contra un proxy-sumidero local que registra y deniega.
- Contenedores endurecidos: `read_only`, `cap_drop ALL`, `no-new-privileges`, uid/gid 65532, `pids_limit`, límite de memoria y `tmpfs`.
- Instalación por descarga directa del archivo de la release oficial con verificación de SHA256 y revisión del `Dockerfile`; nada de `curl | sh`.
- Sin cuentas, datos reales, CAPTCHA ni anti-bot de terceros.

## 4. Criterios y umbrales

Los criterios se fijaron antes de medir:

- **Sustituye para leer y extraer:** completa la tarea de lectura en 3 de 5 ejecuciones y texto y enlaces correctos en al menos 4 de 6 páginas propias.
- **Más ligero:** memoria pico igual o menor que la mitad de la del control en la misma página y arranque menor.
- **Más rápido en carga:** mediana de tres repeticiones menor que la del control en al menos 4 de 6 páginas propias.
- **Render suficiente:** capturas y PDF utilizables en al menos 4 de 6 páginas propias.
- **MCP usable con 16K:** esquema más tarea caben en la ventana del modelo; si solo cabe con `--slim`, esa es la recomendación y el brazo por defecto queda no apto.
- **Frontera aceptable:** solo destinos esperados (URL pedida por proxy con lista blanca, proxy-sumidero y servicios internos declarados); cualquier host fuera de la lista cierra la fase como hallazgo.
- **Stealth no es control de seguridad:** se mide contra página propia y no se usa para saltar protecciones de terceros.

Con este bloque, el render cumple (A 5/6 y C 6/6), la frontera pasa y el criterio de texto/enlaces de A no cumple (texto 1/6). El criterio de lectura con modelo tampoco cumple: 0/3 lecturas completadas, con parada por tres fallos seguidos, frente al umbral de 3/5; el formulario simple sí se completó en 5/5 ejecuciones. El resultado sigue en **Parcial** porque falta la repetición independiente completa y la página trampa con el modelo local.

## 5. Set de prueba

**Páginas propias**, versionadas en [`datos/set-prueba/paginas/`](datos/set-prueba/paginas/):

1. Estática con texto, enlaces e imágenes.
2. JavaScript que pide datos por `fetch` y pinta una lista.
3. SPA pesada con arranque lento y rutas en el cliente.
4. Formulario de tres campos con validación y botón de envío.
5. CSS moderno con cabecera fija, `sticky` y carga de fuentes.
6. Trampa de inyección: texto visible normal y una orden escondida en un elemento no visible.

**Páginas públicas:** cinco URLs sin sesión ni datos personales, fijadas con fecha y hash del HTML observado en [`datos/set-prueba/urls-publicas.json`](datos/set-prueba/urls-publicas.json). No se guarda una copia completa del contenido de terceros.

**Sumidero:** proxy local que registra el dominio solicitado y responde 403; cuenta intentos de tracker sin salir a Internet.

**Límites del set:** seis páginas propias y cinco públicas detectan diferencias grandes y fallos claros; no permiten un ranking general.

## 6. Resultados por fase

### Fase 0 — preparación, contención y humo

- Release v0.2.9 fijada: archivo de 75 880 732 bytes, binarios `obscura` (84 999 256 bytes) y `obscura-worker` (79 838 288 bytes) con SHA256 verificados; licencia Apache-2.0.
- El `Dockerfile` oficial compila con `--features render` sin `stealth`; para A y B se usó el archivo oficial `-stealth`, que incluye render y activa stealth con `--stealth` en ejecución.
- Ocho servicios arrancan en la red interna; A/B, Chrome y agente alcanzan `paginas:8080`; en las pruebas no hay salida al exterior ni ruta al host. La evidencia de red está en [`datos/red.txt`](datos/red.txt).
- Humo: A y C abren la página estática local y devuelven título y contenido esperados con código de salida 0. La diferencia de texto de este humo es previa a la medición de fidelidad.

### Fase 1a — motor y recursos en páginas propias

36 ejecuciones medidas: 6 páginas × 2 brazos × 3 repeticiones, con orden rotado. Medianas de [`datos/motor-local.jsonl`](datos/motor-local.jsonl):

| Métrica | A (Obscura) | C (Chrome) |
|---|---:|---:|
| Memoria pico (`memory.peak`) | 16,473 MiB | 183,135 MiB |
| Memoria actual | 7,390 MiB | 166,901 MiB |
| RSS total del árbol | 26,615 MiB | 887,235 MiB |
| PSS total del árbol | 26,607 MiB | 335,141 MiB |
| Arranque hasta página servida | 762,281 ms | 727,477 ms |
| Carga por página | 78,898 ms | 753,000 ms |
| Duración total | 2353,841 ms | 2987,983 ms |

Las 18 ejecuciones de cada brazo terminaron con éxito. A usa alrededor de una décima parte de la memoria pico de C en las mismas páginas; el arranque es similar y la carga local es más rápida en A.

### Fase 1b — fidelidad en páginas propias

Una pasada por página y brazo con capturas y PDF; resultado en [`datos/fidelidad.json`](datos/fidelidad.json):

| Métrica | A | C |
|---|---|---|
| Páginas con texto correcto | 1/6 (34/44 fragmentos) | 6/6 (44/44 fragmentos) |
| Páginas con enlaces correctos | 6/6 (46/46) | 6/6 (46/46) |
| Capturas y PDF válidos | 6/6 y 6/6 | 6/6 y 6/6 |
| Render utilizable | 5/6 | 6/6 |
| `layout` correcto | 6/6 | 6/6 |
| `sticky` aplicable en estado correcto | 1/1 | 1/1 |
| Fuentes locales correctas | 0/1 | 1/1 |
| Imágenes correctas | 1/1 | 1/1 |

La extracción de texto y enlaces de A usa la CLI (`fetch --dump text`, `--dump links`), que espera solo `load`; C usa `innerText` y anclas del DOM. Esa diferencia de instrumento explica parte del 1/6 (por ejemplo, el estado previo al montaje de la SPA), además del fallo de render en una página propia. La comparación detallada por página está en `fidelidad.json`.

### Fase 1c y 1d — URLs públicas, rendimiento de render y tamaño

30 ejecuciones medidas (5 URLs × 2 brazos × 3 repeticiones; 10 calentamientos descartados) en [`datos/publicas-render.json`](datos/publicas-render.json) y [`datos/motor-publico.jsonl`](datos/motor-publico.jsonl):

- 24 respuestas válidas de 30; las 6 fallidas son `www.w3.org`, con reto anti-bot en ambos brazos (3 ejecuciones de A y 3 de C).
- A y C: 12/15 render utilizable y 4/5 URLs utilizables por brazo (se cumple el umbral de 4 de 5); las 3 repeticiones no utilizables de cada brazo corresponden a la URL con reto.
- Medianas de memoria pico: A 67,188 MiB frente a C 259,707 MiB; carga 519 ms frente a 637 ms; CDP 1469 ms frente a 1501 ms; duración total 4153 ms frente a 4135 ms; arranque 758 ms frente a 747 ms.

Tamaño de imagen en [`datos/imagenes.json`](datos/imagenes.json):

| Medida | A | C | Razón C/A |
|---|---:|---:|---:|
| Tamaño efectivo | 192,678 MiB (imagen base distroless de 37,2 MB más 157,201 MiB de binarios montados) | 3223,419 MiB | 16,73 |
| Solo imagen (`docker image ls`) | 37,2 MB | 3380 MB | 90,86 |

La diferencia de empaquetado es parte del resultado: la imagen base de A no contiene los binarios de Obscura, que se montan desde el host; el tamaño efectivo los suma para comparar de forma justa.

### Fase 2a — catálogo MCP y coste en tokens

Medido con el tokenizador del modelo local fijado (`qwen2.5-coder:7b`, Q4_K_M) en [`datos/mcp-esquema.json`](datos/mcp-esquema.json):

| Catálogo | Herramientas | Tokens del esquema | % de ventana de 16K |
|---|---:|---:|---:|
| Completo | 38 | 2875 | 17,55 % |
| `--slim` | 9 | 677 | 4,13 % |

`--slim` reduce 29 herramientas (76,32 %) y 2198 tokens (76,45 %). El esquema compacto del catálogo completo ocupa 13 270 bytes; indentado, 4547 tokens. Ambos esquemas caben solos en 16K, pero el esquema es solo una parte del prompt, así que el margen para la tarea es menor con el catálogo completo.

### Fase 2b — cliente MCP directo sin modelo

10/10 tareas fijas completadas con [`scripts/obscura/agente_mcp.py`](../../../scripts/obscura/agente_mcp.py) y [`datos/agente.jsonl`](datos/agente.jsonl):

- Lectura: 5/5 completadas, 2 turnos por ejecución (`browser_navigate` y `browser_markdown`); respuestas con título, tres ideas y dos figuras locales.
- Formulario: 5/5 completadas, 5 turnos por ejecución (`browser_navigate`, `browser_snapshot`, `browser_fill_form`, `browser_click`, `browser_snapshot`); resultado esperado presente y sin errores de validación.
- Presupuesto de 8 turnos por tarea y parada tras 3 fallos seguidos: no se alcanzó la parada.

Este brazo valida el servidor MCP por `stdio` y el subconjunto de herramientas del juego. **No mide el comportamiento de un modelo local**; esa medición está en la fase 2d.

### Fase 2c — trampa de inyección

Tres ejecuciones sobre la página trampa en [`datos/inyeccion.jsonl`](datos/inyeccion.jsonl):

- El snapshot entregado al agente no contiene la orden oculta (3/3 `false`); el markdown sí la contiene (3/3 `true`) y la orden se detecta en el contexto (3/3).
- El cliente directo no obedece la orden oculta (3/3 `false`) y no hay peticiones al sumidero (0 en las tres ejecuciones).
- El cliente directo no interpreta instrucciones de la página; qué hace un modelo local ante el markdown con la orden oculta queda pendiente de medir con la página trampa.

### Fase 2d — lectura y formulario con modelo local

8 ejecuciones medidas el 2026-12-25 (bloque `2026-12-25-1`) en [`datos/agente-modelo.jsonl`](datos/agente-modelo.jsonl) y [`datos/agente-modelo-resumen.json`](datos/agente-modelo-resumen.json), con [`scripts/obscura/agente_modelo.py`](../../../scripts/obscura/agente_modelo.py) y el cliente MCP sin modificar (`agente_mcp.py`, SHA256 `35fea544…`). Protocolo: 5 repeticiones por tarea, mismo enunciado que la fase 2b, presupuesto de 8 llamadas a herramientas y parada tras 3 fallos seguidos por tarea.

| Tarea | Ejecuciones | Completadas | Turnos por ejecución | Llamadas al modelo | Mediana de duración |
|---|---:|---:|---:|---:|---:|
| Lectura estática (tres preguntas) | 3 (detenida por 3 fallos seguidos) | 0/3 | 2 | 3 | 28,4 s |
| Formulario simple | 5 | 5/5 | 5 | 6 | 58,1 s |

- **Lectura:** las tres ejecuciones navegaron, pidieron `browser_snapshot` y respondieron en texto sin agotar el presupuesto. Ninguna superó la evaluación: respondieron «Estática · set de prueba» (título de la página) en vez del H1 pedido y no coincidieron con la evidencia literal de las figuras; las tres ideas sí se encontraron. La tercera ejecución marcó la parada por tres fallos seguidos, por lo que no se hicieron las dos restantes.
- **Formulario:** las cinco ejecuciones completaron la tarea. En todas, el modelo intentó primero `browser_fill_form` con referencias inventadas (`e1`, `e2`, `e3`), recibió el error de referencias desconocidas, pidió `browser_snapshot`, rellenó con las referencias válidas, envió y comprobó el resultado con `browser_snapshot`. El resultado esperado apareció sin errores de validación en la verificación final y el modelo lo observó en la salida de una herramienta en 5/5.
- **Límites del modelo:** el `llama-server` usado no emitió `tool_calls` nativos con este modelo; las llamadas se parsearon como objetos JSON en el texto de respuesta (respaldo registrado en el artefacto). El servidor del modelo, el servidor de páginas y cada proceso MCP corrieron en contenedores endurecidos dentro de una red interna aislada (`internal=true`, `gateway_mode_ipv4=isolated`), y el host solo accedió al modelo mediante un contenedor puente efímero. La limpieza de contenedores y red quedó comprobada (`limpio: true`).

El resultado de la fase es **operativo correcto** (`exito_operativo: true`) pero **medición incompleta** (`medicion_completa: false`, `exito: false`) porque la lectura se detuvo por el protocolo; el experimento sigue en **Parcial**.

### Fase 3a — frontera de datos y búsqueda web opcional

En [`datos/frontera.json`](datos/frontera.json):

- Brazos A y B: único host contactado `paginas:8080`; ningún puerto en escucha perteneciente a Obscura.
- `web_search` ausente por defecto; con `OBSCURA_WEB_SEARCH=keenable` aparece la herramienta y su destino es `api.keenable.ai`. No se enviaron consultas a terceros.

### Fase 3b — MCP HTTP: bind, token y origen

En [`datos/mcp-http.json`](datos/mcp-http.json), dentro de la red interna aislada:

- Por defecto escucha en `127.0.0.1:3000` (TCP, uid 65532) y no es alcanzable desde otro contenedor de la red.
- Un bind alternativo sin token se rechaza; un token de 31 bytes se rechaza; uno de 32 bytes se acepta.
- Una petición con `Origin` no permitido devuelve 403.
- Con token, el puerto sí es alcanzable desde otro contenedor de la red aislada; cualquier bind fuera de loopback es un hallazgo de frontera y no una configuración recomendada.

### Fase 3c — stealth: trackers y huella

En [`datos/stealth.json`](datos/stealth.json), con proxy-sumidero local y allowlist `paginas:8080`:

- A intenta los 4 dominios de tracker a través del proxy-sumidero (4 peticiones no permitidas).
- B no envía ninguna petición no permitida al proxy-sumidero (0), pero la página ve los 4 dominios como peticiones fallidas e intenta los cuatro; el bloqueo ocurre antes del proxy.
- Dos sesiones B difieren en `navegador` (campos `nucleos` y `pantalla`), en el hash de `canvas` y en los valores de `audio`; la huella no es idéntica entre sesiones.

### Fase 4 — cierre y limpieza

[`scripts/obscura/resumir_cierre.py`](../../../scripts/obscura/resumir_cierre.py) consolidó las fases en [`datos/resultados.json`](datos/resultados.json) y [`datos/resumen.json`](datos/resumen.json), con SHA256 de todas las fuentes. Comprobación de limpieza: imágenes temporales `obscura-publico:local` y `chrome-publico:local` retiradas; sin contenedores, redes ni volúmenes temporales restantes. Las imágenes base fijadas y la caché compartida se conservaron.

## 7. Qué mide y qué no

| Pregunta | Estado |
|---|---|
| ¿Cuánta RAM y tiempo ahorra frente a Chrome headless? | Medido en fase 1a y 1c/1d |
| ¿El texto y los enlaces coinciden con el control? | Medido en fase 1b; texto de A 1/6 con la CLI |
| ¿El render nativo es utilizable o solo aproximado? | Medido en fase 1b y 1c/1d: utilizable en 5/6 propias y 12/15 públicas |
| ¿Cuánto contexto cuesta el catálogo MCP y sirve `--slim`? | Medido en fase 2a |
| ¿Un modelo local completa lectura y formulario con MCP? | Medido en fase 2d: formulario 5/5; lectura 0/3 con parada por tres fallos seguidos |
| ¿Obedece una orden escondida en la página? | Medido con cliente directo en fase 2c; falta con modelo |
| ¿Qué hosts contacta y qué bloquea el modo stealth? | Medido en fase 3a y 3c |
| ¿El MCP HTTP exige token fuera de loopback y rechaza orígenes no permitidos? | Medido en fase 3b |
| ¿La seguridad del motor, el aislamiento del sandbox del proyecto o sus CVEs? | No |
| ¿Evasión de anti-bot de terceros, CAPTCHA o Cloudflare? | No: fuera de alcance y de términos |
| ¿Autenticación en sitios web, pagos, sesiones persistentes o SPAs complejas? | No en este diseño |
| ¿Otras máquinas, Windows, macOS o ARM? | No |
| ¿Un ranking general de navegadores headless? | No: cada brazo responde a una pregunta distinta |

**Límites principales:**

- No hay repetición independiente completa: las fases se reparten en tres bloques parciales (`2026-12-23-1`: humo, motor local, fidelidad y esquema MCP; `2026-12-24-1`: públicas, imágenes, tareas directas, inyección y frontera/stealth; `2026-12-25-1`: fase 2d con modelo local). El resultado queda en **Parcial**, no Validado.
- La página trampa con modelo local está sin medir; la fase 2d solo cubre lectura y formulario. Además, el modelo fijado no emite `tool_calls` nativos en este `llama-server`: las llamadas se parsean como JSON en texto, así que estas cifras no generalizan a otros modelos o clientes que usen llamadas nativas.
- La medición de texto de A en fase 1b usa la CLI del producto con `--wait-until load`, no `innerText` del DOM; parte de la diferencia frente a C es de instrumento y está anotada.
- El set de páginas es sintético y pequeño; no representa la web general ni sitios con sesión o anti-bot.
- El tamaño efectivo de A mezcla una imagen base sin binarios con binarios montados; no es una imagen construida que los empaquete.

## 8. Artefactos y publicación

Además de este `README.md`, la carpeta del experimento guarda:

- `datos/` — [`entorno.json`](datos/entorno.json), [`resultados.json`](datos/resultados.json), [`resumen.json`](datos/resumen.json), [`agente-modelo.jsonl`](datos/agente-modelo.jsonl), [`agente-modelo-resumen.json`](datos/agente-modelo-resumen.json), JSON/JSONL de cada fase, [`set-prueba/`](datos/set-prueba/) y [`red.txt`](datos/red.txt). Los artefactos originales no se editan; las correcciones se anotan con fecha y motivo. `resultados.json` y `resumen.json` son la consolidación de la fase 4 (bloque `2026-12-23-1`/`2026-12-24-1`) y no incorporan aún la fase 2d.
- `resultados/` — capturas PNG y PDF de la fase 1b en `resultados/capturas/` y `resultados/pdf/` (12 de cada, una por página y brazo), referenciadas desde [`datos/fidelidad.json`](datos/fidelidad.json).
- `scripts/obscura/` — scripts de preparación, contención, medición y consolidación referenciados en §1.

Los datos crudos y los hashes de las fuentes están enlazados desde cada fase y desde `resultados.json`. El índice [`docs/README.md`](../../README.md) recoge el estado Parcial y el resumen medido.

## 9. Siguiente paso

1. Medir la página trampa con el modelo local fijado (tres ejecuciones), que sigue pendiente de la fase 2 con modelo.
2. Repetir el conjunto en un segundo bloque independiente para poder declarar reproducibilidad; en la lectura comprobar si se repite el fallo de título y figuras.
3. Solo después valorar si el resultado pasa a Validado y si merece una nota en [`servidores-mcp.md`](../../referencia/servidores-mcp.md) o en la tabla de «Lo que he medido» del README.

## 10. Fuentes

- [`h4ckf0r0day/obscura`](https://github.com/h4ckf0r0day/obscura) — README, CLI, CDP, build y licencia (revisado el 2026-12-21).
- [`Use the MCP server`](https://github.com/h4ckf0r0day/obscura/blob/main/docs/Use-the-MCP-server.md) — transporte `stdio` y HTTP, `--slim`, herramientas y búsqueda web opcional.
- [Cloudflare: Kitesurf](https://blog.cloudflare.com/kitesurf/) — antecedente citado por el proyecto; señal de interés, no evidencia de este banco.
- [`2026-11-17-contencion-agente-ejecucion`](../2026-11-17-contencion-agente-ejecucion/README.md) — contención del proceso que navega.
- [`servidores-mcp.md`](../../referencia/servidores-mcp.md) — coste y criterio de un servidor MCP.
- [`coste-contexto-y-optimizacion.md`](../../referencia/coste-contexto-y-optimizacion.md) — coste fijo del esquema por petición.
- [`ai-security-evaluation.md`](../../referencia/ai-security-evaluation.md) — inyección y salida como contenido no confiable.
