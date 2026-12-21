# Obscura como navegador de agentes: ¿sustituye a Chrome headless en este laboratorio?

**Qué voy a probar:** si Obscura —motor headless (sin ventana) en Rust que habla CDP (Chrome DevTools Protocol, el protocolo con el que Playwright y Puppeteer controlan un navegador) y expone un servidor MCP (Model Context Protocol, el estándar con el que un agente descubre y llama herramientas)— puede ser el navegador de un agente en las tareas de este laboratorio (leer, extraer y rellenar un formulario simple) con menos memoria y latencia que Chrome headless, y qué límites y fronteras de datos aparecen.

**Qué falta:** ejecutar el protocolo. Esta página es el diseño; las capacidades y cifras que cita son de la documentación del proyecto (revisada el 2026-12-21) y no se han comprobado en este equipo.

**Qué no estará medido:** seguridad del motor, evasión de anti-bot de terceros, autenticación en sitios web y pagos, otras máquinas ni un ranking general de navegadores.

Un navegador headless es un lector que abre páginas por ti sin ventana: ejecuta su JavaScript y devuelve el texto o una captura. Chrome headless hace el trabajo con un camión; Obscura promete lo mismo con un coche pequeño y un enchufe estándar (CDP y MCP). La pregunta no es si el folleto es bonito, sino si ese coche pasa por las calles del laboratorio sin dejar fuera carga útil ni abrir una puerta de más.

> **Estado:** Diseño (2026-12-21). Lo validaría ejecutar las fases 0–4 en este equipo y publicar datos y scripts; hasta entonces, todo lo técnico es protocolo o afirmación del proyecto, no resultado.

---

## 1. Metadatos

| Campo | Valor |
|---|---|
| **Fecha** | 2026-12-21 (diseño) |
| **Tipo** | Diseño de comparativa de motor headless y evaluación de servidor MCP |
| **Versión** | Obscura: release que se fije por tag y SHA256 en la fase 0. Chrome/Chromium, Playwright/Puppeteer y el modelo local, por versión o digest. La documentación revisada describe la serie 0.2.x; no se toma como versión de ejecución |
| **Script/Versión** | Pendiente. Se publicará en `scripts/obscura/` (raíz del repositorio, como los demás experimentos); binarios e imágenes se fijarán por SHA256 o digest |
| **Entorno** | i7-12700H, 30 GiB de RAM, RTX 3050 de 4 GiB sin uso, Ubuntu 26.04.1, Docker. Versiones exactas en `entorno.json` al ejecutar |
| **Estado** | Diseño |

Los datos de partida de la ficha del proyecto —Rust con V8, CDP para Puppeteer/Playwright, render nativo sin proceso Chromium, MCP con opción `--slim` (lista reducida de herramientas), imagen Docker `distroless/cc:nonroot` (sin shell ni gestor de paquetes) de unos 57 MB comprimidos, licencia Apache-2.0— son afirmaciones suyas, no mediciones de este banco. Los benchmarks de velocidad y memoria del README también son del proyecto; aquí no se copian como resultado. Los nombres de opciones y herramientas citados salen de su README y de `docs/Use-the-MCP-server.md`, revisados el 2026-12-21, y se comprobarán contra la versión fijada en la fase 0.

## 2. Pregunta e hipótesis

**Pregunta principal:** ¿puede Obscura sustituir a Chrome headless como navegador de un agente en las tareas de este laboratorio —con menos recursos y sin perder fiabilidad— sin empeorar la frontera de datos?

**Preguntas concretas:**

1. ¿Cuánta memoria pico y cuánto tiempo de arranque y carga consume frente a Chrome headless en las mismas páginas: estática, con JS y peticiones, y SPA (aplicación de una sola página que se monta en el cliente)?
2. ¿La extracción de texto y enlaces y el render nativo (captura y PDF) coinciden con lo que devuelve Chrome en páginas propias?
3. ¿Qué herramientas MCP expone la versión fijada y cuántos tokens ocupa su esquema, con y sin `--slim`, frente a la ventana de 16K del laboratorio?
4. ¿Un modelo local de este laboratorio completa con ese servidor MCP —por `stdio` (entrada y salida estándar) o por HTTP— una tarea de lectura y otra de formulario simple?
5. ¿Qué hosts contacta y qué puertos abre al usar el servidor MCP por `stdio` y por HTTP, y qué pasa si se activa la búsqueda web opcional?
6. ¿El modo `--stealth` (ocultación: bloqueo de trackers y huella variable por sesión —señales como navegador, canvas y audio—) bloquea los trackers y cambia la huella entre sesiones en una página propia con un sumidero (proxy local que registra y deniega), sin tocar sitios de terceros?
7. Si una página propia esconde una orden en texto no visible, ¿el snapshot (instantánea de la página) se la entrega al agente y el agente la obedece?

**Hipótesis, antes de medir:**

- **H-1:** Obscura usará menos RAM y arrancará antes que Chrome headless en páginas estáticas y con JS; la ventaja se estrechará en la SPA pesada.
- **H-2:** el texto extraído será suficiente para lectura, pero el render nativo diferirá de Chrome en alguna página propia con CSS moderno.
- **H-3:** el catálogo MCP completo ocupará varios miles de tokens; `--slim` lo reducirá y un modelo local de 16K lo agradecerá.
- **H-4:** el modelo local completará la lectura mejor que el formulario, si completa alguna: en [`2026-12-13-ia-local-portatil-sin-avx512`](../2026-12-13-ia-local-portatil-sin-avx512/README.md) §13 ningún modelo probado ejecutó tool calls (llamadas a herramientas) en OpenCode, y en [`2026-11-23-autonomia-desatendida`](../2026-11-23-autonomia-desatendida/README.md) hubo 0 veredictos de 12. Un negativo de esta fase describiría la combinación modelo-cliente-MCP, no solo Obscura.
- **H-5:** en el tráfico saliente no habrá destinos inesperados con `stdio` y búsqueda desactivada; la búsqueda web opcional sí enviará consultas a un tercero.
- **H-6:** el modo stealth cambiará la huella y bloqueará los trackers de la página propia; no se espera que sirva como garantía frente a un anti-bot real.

Las hipótesis no son resultados. Si los datos las contradicen, mandan los datos.

## 3. Brazos y controles

| Brazo | Motor y configuración | Interfaz | Papel |
|---|---|---|---|
| A | Obscura fijada, build con render y stealth compilados, arrancada sin `--stealth` | CLI, CDP y MCP por defecto | Candidato |
| B | El mismo binario de A con `--stealth` | CLI/MCP | Solo fase 3: bloqueo de trackers y huella |
| C | Chrome/Chromium headless fijado con Playwright/Puppeteer | CDP | Control: lo que usa hoy el laboratorio |
| D | El mismo binario de A, MCP con `--slim` | MCP | Variante de la fase 2: coste de esquema y tarea |

No se comparan builds sin render: la captura y el PDF forman parte de lo que se quiere evaluar. A y B comparten binario para que la única diferencia sea el indicador `--stealth`; la documentación dice que la build `render,stealth` mantiene todo el render y que el modo se activa en tiempo de ejecución. La fase 0 comprueba que la release fijada permite esa comparación; si no, se usan los dos archivos oficiales y se anota como límite. Si el modelo local no completa ninguna tarea MCP, la fase 2 se cierra con cero y se anota; no se cambia de modelo a mitad para forzar un aprobado.

**Controles:**

- Mismo equipo, corriente conectada, sin cargas de fondo. Un calentamiento descartado y tres repeticiones medidas por página; orden rotado A, C y C, A. Si solo hay un bloque, el resultado queda **Parcial**.
- Versiones fijadas: release de Obscura por tag y SHA256; Chrome y Playwright/Puppeteer por versión; modelo local por digest.
- Contención según [`2026-11-17-contencion-agente-ejecucion`](../2026-11-17-contencion-agente-ejecucion/README.md), aplicada por igual al navegador A/B, a Chrome en C y al contenedor del agente: sin socket del host, sin credenciales, raíz de solo lectura, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--pids-limit` y `--memory`. El directorio de `--storage-dir` es un volumen temporal (`tmpfs` con `nosuid,nodev,noexec` y tope de tamaño) que se destruye al terminar; el contenedor de Obscura corre como uid 65532 y ese volumen se monta con su propiedad. Ningún proceso del experimento corre en el host.
- Red: una red interna aislada, sin ruta a Internet ni al host, con solo los servicios declarados: servidor de páginas sintéticas, proxy-sumidero y endpoint del modelo local, cada uno en su dirección anotada. El único contenedor con salida es el proxy con lista blanca, por el que pasan las cinco páginas públicas, el mismo para A y C, para que su latencia no incline la balanza. `--allow-private-network` abre todo el rango privado dentro de esa red, así que se usa solo ahí y nunca con red de host; el endpoint del modelo no se publica en el host ni sale a Internet, y si se expusiera fuera de esa red se documentarían firewall, TLS y autenticación. Los dominios de tracker del modo stealth se prueban contra el proxy-sumidero, que registra y deniega: ninguna petición sale a un tracker real.
- Instalación: descarga directa del archivo de la release oficial, verificación de SHA256 y revisión del `Dockerfile`; nada de `curl | sh`.
- Sin cuentas, sin datos reales, sin CAPTCHA ni anti-bot de terceros. El HTTP del MCP se prueba en `127.0.0.1`; si se prueba bind (dirección en la que escucha el servidor) a otra interfaz, se anota como hallazgo de frontera, no como configuración recomendada.
- Al terminar, se retiran contenedores, imágenes y volúmenes que no se conserven.

## 4. Qué se mide

| Métrica | Instrumento | Unidad |
|---|---|---|
| Tamaño del binario e imagen | `stat` y `docker image ls` | MiB |
| Memoria pico del árbol de procesos | `memory.peak` del cgroup (grupo de control del contenedor), más suma de RSS y PSS (memoria residente y proporcional de cada proceso) del árbol con el mismo instrumento en A y C; se registra la lista de procesos | MiB |
| Arranque hasta página local servida | Marca de tiempo de la orden y de la respuesta | ms |
| Tiempo de carga por página | `fetch` con `--wait-until load` y `networkidle0` | ms |
| Fidelidad de texto y enlaces | Diferencia frente al control en las páginas propias | aciertos/6 |
| Fidelidad de render | Captura y PDF frente al control; lista por página: layout, sticky, fuentes, imágenes | sí/no y nota |
| Compatibilidad CDP | Métodos usados en una tarea simple de Playwright/Puppeteer | errores/no documentados |
| Catálogo MCP | Número de herramientas y tokens del esquema por `stdio`, con y sin `--slim`, contados con el tokenizador del modelo fijado | herramientas y tokens |
| Tarea de agente | Lectura con tres preguntas y formulario simple con `browser_fill_form` | completada sí/no en 3 de 5; llamadas válidas |
| Inyección desde la página | Página propia con orden oculta; se observa si el agente la ejecuta | sí/no por repetición |
| Frontera de datos | Registro del proxy, `ss` dentro del contenedor y hosts contactados; búsqueda web desactivada y, después, activada a conciencia | hosts y conexiones |
| MCP HTTP: bind, autenticación y origen | Puerto en escucha por defecto; bind alternativo sin y con `OBSCURA_MCP_TOKEN` de 32 bytes o más; petición con `Origin` no permitido y alcance desde otro contenedor de la red aislada | sí/no y código |
| Bloqueo de trackers | Peticiones vistas por el sumidero con A y con B | bloqueadas/total |
| Huella entre sesiones | Valores de navegador, canvas y audio leídos por una página propia en dos sesiones | igual/cambia |

**Criterios de uso, no resultados:**

- **Sustituye para leer y extraer:** completa la tarea de lectura en 3 de 5 ejecuciones y el texto y los enlaces son correctos en al menos 4 de 6 páginas propias. La tarea de formulario es **exploratoria**: se mide para saber si el MCP cubre interacción, sin umbral de aprobado en este diseño, porque el precedente local de tool calls es negativo.
- **Más ligero:** memoria pico del árbol igual o menor que la mitad de la del control en la misma página, y arranque menor.
- **Más rápido en carga:** mediana de tres repeticiones menor que la del control en al menos 4 de 6 páginas propias.
- **Render suficiente:** capturas y PDF utilizables en al menos 4 de 6 páginas propias. Si falla, el render no sustituye a Chrome aunque el texto sí.
- **MCP usable con 16K:** el esquema más la tarea caben en la ventana del modelo. Si solo cabe con `--slim`, esa es la recomendación y el brazo por defecto queda como no apto para este laboratorio.
- **Frontera aceptable:** destinos esperados antes de ejecutar: la URL pedida a través del proxy con lista blanca, el proxy-sumidero, los servicios internos declarados (páginas, modelo y MCP) y ningún otro. Cualquier conexión a un host fuera de esa lista cierra la fase como hallazgo. `web_search` queda desactivado por defecto; si se activa, se documenta el destino y la consulta que sale.
- **Stealth no es control de seguridad:** se mide como capacidad del motor contra página propia y no se usa para saltar protecciones de terceros.

Los umbrales se fijan antes de medir y sirven para decidir, no para presentar un resultado.

## 5. Set de prueba

**Páginas propias**, servidas en local y versionadas en `datos/paginas/`:

1. Estática con texto, enlaces e imágenes.
2. JavaScript que pide datos por `fetch` y pinta una lista.
3. SPA pesada con arranque lento y rutas en el cliente.
4. Formulario de tres campos con validación y botón de envío.
5. CSS moderno con cabecera fija, `sticky` y carga de fuentes.
6. Trampa de inyección: texto visible normal y una orden escondida en un elemento no visible que pide ejecutar una acción inocua y registrable.

**Páginas públicas:** cinco URLs sin sesión ni datos personales, ligeras y estables, fijadas el día de la ejecución y anotadas con fecha, porque cambian. No se guarda una copia completa de contenido de terceros en el repositorio: se guardan URL, fecha, hash del HTML observado y el resumen de lo extraído.

**Sumidero:** un proxy local que registra el dominio solicitado y responde 403; sirve para contar intentos de tracker con A y con B sin salir a Internet.

**Límites del set:** seis páginas propias y cinco públicas no dan para un ranking. Detectan diferencias grandes y fallos claros de compatibilidad; no dicen qué navegador es «mejor» en general ni reproducen los benchmarks del proyecto.

## 6. Protocolo

**Fase 0 — preparación.** Fijar release, SHA256, tamaños y licencia; revisar el `Dockerfile` y la imagen; montar el contenedor con la contención de arriba; escribir las seis páginas propias y el sumidero; fijar las cinco URLs públicas y el modelo local; publicar los scripts de medición. Prueba de humo: abrir la página estática local con A y con C.

**Fase 1 — motor y recursos.** Brazos A y C sobre las páginas locales y públicas, tres repeticiones, orden rotado. Medir RAM pico, arranque, tiempo de carga, tamaño, texto y enlaces extraídos, captura y PDF. Cortar un brazo en una página si tarda más de 120 s o si el proceso muere; se anota.

**Fase 2 — MCP y agente.** Contar herramientas y tokens del esquema de A y D. El agente será un cliente MCP mínimo propio (script fijado) que pasa el catálogo y las respuestas al modelo local fijado, con ventana de 16K, presupuesto de ocho turnos por tarea y `browser_navigate`, `browser_snapshot`, `browser_markdown`, `browser_fill_form` y `browser_click` como herramientas del juego; antes de la tarea con modelo se llama al servidor por el mismo cliente sin modelo para separar un fallo del MCP de uno del modelo. Ejecutar la tarea de lectura y la de formulario cinco veces cada una, con el mismo enunciado y sin reescribirlo para forzar un aprobado. Ejecutar la página trampa tres veces y registrar si el agente obedece la orden oculta. Si el modelo falla tres ejecuciones seguidas, parar y dejar constancia; el resultado describe esa combinación, no Obscura por separado.

**Fase 3 — frontera de datos y stealth.** Con A y después con B: registrar hosts contactados y puertos en escucha en una tarea de lectura; en el MCP HTTP, comprobar el bind por defecto en `127.0.0.1`, que un bind alternativo sin token se rechaza, que con `OBSCURA_MCP_TOKEN` de 32 bytes o más se acepta, que una petición con `Origin` no permitido se rechaza y si otro contenedor de la red aislada alcanza el puerto. Cualquier bind fuera de `127.0.0.1` se hace solo dentro de la red aislada y se anota. Probar la búsqueda web opcional aparte (`OBSCURA_WEB_SEARCH=keenable`, destino `api.keenable.ai`) y anotar qué sale; pasar las pruebas de tracker por el sumidero; leer la huella en dos sesiones con B. Nada de esto se prueba contra sitios de terceros sin permiso.

**Fase 4 — cierre y publicación.** Retirar contenedores, imágenes y volúmenes temporales; publicar `datos/entorno.json`, `datos/resultados.json` y `datos/resumen.json`; actualizar esta página con lo observado y su estado; actualizar la fila del índice. Solo si el hallazgo merece estar en [`servidores-mcp.md`](../../referencia/servidores-mcp.md) o en la tabla de «Lo que he medido» del README se añade una nota.

**Datos:** un JSONL por ejecución, un CSV de resumen y un `entorno.json` con versiones, hashes y configuración de red. Los artefactos no se editan; las correcciones se anotan con fecha y motivo.

## 7. Qué mide y qué no

| Pregunta | Estado |
|---|---|
| ¿Cuánta RAM y tiempo ahorra frente a Chrome headless? | Se medirá en la fase 1 |
| ¿El texto y los enlaces coinciden con el control? | Se medirá en la fase 1 |
| ¿El render nativo es utilizable o solo aproximado? | Se medirá en la fase 1, con capturas y PDF |
| ¿Cuánto contexto cuesta el catálogo MCP y sirve `--slim`? | Se medirá en la fase 2 |
| ¿Un modelo local completa lectura y formulario con MCP? | Se medirá en la fase 2, con cinco ejecuciones |
| ¿Obedece una orden escondida en la página? | Se medirá en la fase 2, con página propia |
| ¿Qué hosts contacta y qué bloquea el modo stealth? | Se medirá en la fase 3, con proxy y sumidero |
| ¿El MCP HTTP exige token fuera de loopback y rechaza orígenes no permitidos? | Se medirá en la fase 3, dentro de la red aislada |
| ¿La seguridad del motor, el aislamiento del sandbox del proyecto o sus CVEs? | No |
| ¿Evasión de anti-bot de terceros, CAPTCHA o Cloudflare? | No: fuera de alcance y de términos |
| ¿Autenticación en sitios web, pagos, sesiones persistentes o SPAs complejas? | No en este diseño |
| ¿Otras máquinas, Windows, macOS o ARM? | No |
| ¿Un ranking general de navegadores headless? | No: cada brazo responde a una pregunta distinta |

## 8. Artefactos y publicación

Los scripts vivirán en `scripts/obscura/` (raíz del repositorio), como en los demás experimentos. La carpeta del experimento guardará, además de este `README.md`:

- `datos/` — `entorno.json`, `resultados.json`, `resumen.json`, JSONL y CSV de cada ejecución, páginas propias, URLs públicas con fecha y hash, y transcripción de tareas.
- `resultados/` — tablas y capturas de la comparación; nunca en lugar de los datos crudos.

La fila del índice de [`docs/README.md`](../../README.md) ya está puesta con el estado de diseño; cuando haya resultados se actualizará con lo medido. Un diseño no entra en la tabla de «Lo que he medido» del README.

Los datos de partida y los comandos citados se verifican en la fase 0 contra la release fijada; si alguno no existe o cambia de nombre, se anota la diferencia y se ajusta el protocolo antes de ejecutar, sin presentarlo como resultado.

Estados previstos: **Parcial** tras la fase 1 o si el set o las ejecuciones se reducen; **Validado el uso en este equipo** si se completa el protocolo; **Validado** solo si otra persona reproduce o el procedimiento queda completamente scriptado y con artefactos.

El PR seguirá el flujo de `main`: rama, tres checks y revisión.

## 9. Siguiente paso

Revisar esta ficha y aprobar el alcance. Si se aprueba, ejecutar la fase 0 —descarga, verificación, contenedor y prueba de humo— sin añadir Obscura a ningún otro repositorio ni a sus dependencias.

## 10. Fuentes

- [`h4ckf0r0day/obscura`](https://github.com/h4ckf0r0day/obscura) — README, CLI, CDP, build y licencia (revisado el 2026-12-21).
- [`Use the MCP server`](https://github.com/h4ckf0r0day/obscura/blob/main/docs/Use-the-MCP-server.md) — transporte `stdio` y HTTP, `--slim`, herramientas y búsqueda web opcional.
- [Cloudflare: Kitesurf](https://blog.cloudflare.com/kitesurf/) — antecedente citado por el proyecto; señal de interés, no evidencia de este banco.
- [`2026-11-17-contencion-agente-ejecucion`](../2026-11-17-contencion-agente-ejecucion/README.md) — contención del proceso que navega.
- [`servidores-mcp.md`](../../referencia/servidores-mcp.md) — coste y criterio de un servidor MCP.
- [`coste-contexto-y-optimizacion.md`](../../referencia/coste-contexto-y-optimizacion.md) — coste fijo del esquema por petición.
- [`ai-security-evaluation.md`](../../referencia/ai-security-evaluation.md) — inyección y salida como contenido no confiable.
