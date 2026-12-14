# IA local en un portátil sin AVX-512: qué cabe y qué sirve

**Qué voy a probar:** si las dos promesas que circulan —un 27B ternary en 8 GB sin GPU y un Nemotron de «4 GB»— se sostienen en un portátil real sin AVX-512, y si el modelo que cabe sirve para una tarea de desarrollo con OpenCode.

**Qué falta:** que otra persona reproduzca las medidas y el reparto con GPU del Bolt. Las fases 0–4 están hechas: §11 mide cinco brazos con 24 prompts y tres repeticiones, §12 la calidad en tres sets, §13 el uso en OpenCode y §14 la generación sostenida de cinco minutos y medio.

**Qué no estará medido:** otras máquinas, otras cuantizaciones, cargas concurrentes, calidad general del modelo ni un ranking entre modelos.

El folleto dice cuánto cabe; la cuesta dice si llega. Aquí se mide la cuesta: el mismo portátil, los mismos prompts y el mismo reloj para todos los brazos.

> **Estado:** Validado el uso en este equipo (2026-12-14). Las fases 0–4 se ejecutaron y se midieron en este portátil, con scripts y datos publicados. El set de calidad es pequeño y el de código toca techo, la fase 3 salió negativa y falta la reproducción externa; por eso no hay ranking ni veredicto de calidad general.

---

## 1. Metadatos

| Campo | Valor |
|---|---|
| **Fecha** | 2026-12-13 (fases 2 y 3, 2026-12-14) |
| **Tipo** | Experimento: comparativa de ejecución local y de uso en OpenCode |
| **Modelo(s)** | Bonsai 2 27B PTQ1_0 (5,95 GB) · Bonsai 2 9B PTQ1_0 (2,00 GB) · Nemotron-3.5-Bolt-E4B Q4_K_M (6,18 GB) · Nemotron-3-Nano-4B Q4_K_M (2,84 GB) · `qwen2.5-coder:7b` Q4_K_M (4,7 GB) · `qwen2.5:3b` Q4_K_M (1,9 GB, solo prueba de humo) · `qwen3:4b` Q4_K_M (2,5 GB, solo fase 3) · `qwen2.5-coder:14b` Q4_K_M (9 GB, solo prueba de humo) — SHA256 en [`datos/entorno.json`](datos/entorno.json) |
| **Script/Versión** | `scripts/ia-local/medir.py`, `sostenido.py`, `calidad.py` y `opencode_fase3.py`; `openset-llm` v0.3.8 (tag `e817f14`), Ollama 0.12.10 |
| **Entorno** | i7-12700H (AVX2 y AVX-VNNI, sin AVX-512), 30 GiB de RAM, RTX 3050 Laptop de 4 GiB, Ubuntu 26.04.1, glibc 2.43, OpenCode 2.5.1 |
| **Estado** | Validado el uso en este equipo (2026-12-14) |

Los tamaños de los modelos son los del archivo real descargado y verificado contra el SHA256 que publica Hugging Face; los bytes exactos están en [`datos/entorno.json`](datos/entorno.json).

## 2. Pregunta e hipótesis

**Pregunta principal:** ¿qué combinación de modelo y runtime permite trabajar con un modelo local en este portátil, y en qué punto deja de servir?

**Preguntas concretas:**

1. ¿El 27B ternary arranca en CPU sin AVX-512 y su pico de memoria cabe en 8 GB (7,45 GiB), como promete el titular?
2. ¿Qué velocidad da frente a los umbrales de uso de la página de [dimensionado](../../referencia/dimensionado-hardware-ia-local.md): menos de 10 tok/s no permite conversar, 20–30 vale para autocompletar, más de 40 es cómodo?
3. ¿El Nemotron Bolt «4 GB» cabe entero en 4 GiB de VRAM o hay que repartirlo entre CPU y GPU?
4. ¿La calidad del 27B ternary se acerca a un 7B convencional en código, o el tamaño se queda en el folleto?
5. ¿OpenCode puede usar el modelo local para una tarea de dos pasos con tool calls, o se queda en generar texto?

**Hipótesis, antes de medir:**

- **H-1:** el 27B cabe y arranca, pero queda por debajo de 10 tok/s; el 9B es el que más se acerca a 20.
- **H-2:** el Bolt no cabe entero en 4 GiB; su archivo Q4_K_M es de 6,18 GB y la VRAM útil es menor.
- **H-3:** en código, el 27B ternary supera al 4B, pero no iguala a un 7B convencional en velocidad; con 20–40 problemas, la diferencia de calidad puede no ser concluyente.
- **H-4:** OpenCode usará el modelo local para leer un archivo, pero fallará o se atascará en una tarea de dos pasos con tool calls. El 7B es el candidato más probable.
- **H-5:** el portátil pierde velocidad en una generación sostenida de cinco minutos por temperatura.

Las hipótesis no son resultados. Si los datos las contradicen, mandan los datos.

## 3. Brazos y controles

| Brazo | Modelo | Archivo / tamaño | Runtime | Reparto | Papel |
|---|---|---|---|---|---|
| A | Bonsai 2 27B PTQ1_0 | 5,95 GB | `openset-llm` v0.3.8 | CPU | La promesa del titular: 27B en 8 GB |
| B | Bonsai 2 9B PTQ1_0 | 2,00 GB | `openset-llm` v0.3.8 | CPU | La alternativa rápida del mismo motor |
| C | Nemotron-3.5-Bolt-E4B Q4_K_M | 6,18 GB | `llama.cpp` fijado | CPU y GPU parcial | El «4 GB» de NVIDIA: 8B totales, 4B efectivos |
| D | Nemotron-3-Nano-4B Q4_K_M | 2,84 GB | `llama.cpp` u Ollama | GPU completa o CPU | El pequeño que sí cabe en 4 GiB |
| E | `qwen2.5-coder:7b` Q4_K_M | 4,7 GB | Ollama 0.12.10 | GPU parcial o CPU | Control: lo que ya usa el laboratorio |

No comparo con el 27B en FP16 porque no cabe en este equipo. La comparación es con lo que se puede usar aquí, no con lo que cabe en un servidor.

**Controles:**

- Mismo portátil, corriente conectada, sin cargas de fondo y sin red durante las tandas.
- Versiones y hashes fijados: `openset-llm` v0.3.8, `llama.cpp` por commit, modelos por SHA256, Ollama por digest.
- Mismos prompts, temperatura 0, semilla fija y contexto de 4 096 tokens para velocidad. El contexto de 16 384 se prueba solo en los brazos que quepan.
- Un calentamiento descartado y tres repeticiones medidas por prompt para velocidad. En calidad, una ejecución por ítem; solo se repite si falla el motor, y la repetición se registra.
- Orden rotado: A, B, C, D, E en un bloque y E, D, C, B, A en otro, con diez minutos de enfriamiento entre bloques. Si solo hay un bloque, el resultado queda **Parcial**.
- Governor de CPU: se lee y se registra. Si se pone en `performance`, se hace con `pkexec` y se anota; si no, se mide en el que esté.
- GPU: se prueban carga completa, reparto parcial y CPU sola cuando el modelo lo permita. `nvidia-smi` se muestrea durante la ejecución.
- Seguridad: sin datos reales, servidor en `127.0.0.1`, instalador revisado antes de ejecutarlo y sin `root`. Al terminar, se retiran modelos y contenedores que no se vayan a conservar.

## 4. Qué se mide

| Métrica | Instrumento | Unidad |
|---|---|---|
| Tamaño real del archivo | `stat` y SHA256 | GB |
| RAM pico | `/usr/bin/time -v` o `VmHWM` de `/proc/<pid>/status` | MiB |
| VRAM pico | `nvidia-smi --query-gpu=memory.used` | MiB |
| Tiempo hasta el primer token | Marca de tiempo de la petición y del primer token | s |
| Lectura del prompt | Tokens de entrada / tiempo de prefill | tok/s |
| Decodificación | (tokens de salida − 1) / tiempo entre el primer y el último token | tok/s |
| Generación sostenida | Cinco minutos; tok/s del primer minuto frente al último | tok/s y % |
| Temperatura y throttling | `sensors` y el indicador de la CPU; temperatura antes y después | °C y sí/no |
| Calidad en código | Tests unitarios, pass@1 | % |
| Calidad en matemáticas | GSM8K-40, coincidencia exacta | aciertos/40 |
| Salida estructurada | Validación JSON contra esquema | válidos/10 |
| OpenCode | Tool calls válidas, tarea completada y tiempo total | sí/no y s |

**Criterios de uso, no resultados:**

- **Cabe:** no hay OOM con 4 096 tokens de contexto y completa 128 tokens de salida.
- **Cabe en 8 GB:** el pico de RSS del proceso del 27B con 4 096 tokens de contexto queda por debajo de 8 GB decimales, es decir, 7,45 GiB. La medida no descuenta el sistema operativo; si el pico lo supera, la promesa de «8 GB» no se sostiene en una máquina de 8 GB.
- **Sirve para conversar:** 10 tok/s o más.
- **Sirve para autocompletar:** 20 tok/s o más.
- **Sirve para OpenCode:** completa la tarea de dos pasos con tool calls válidas en 3 de 5 ejecuciones.

Los umbrales salen de la página de dimensionado y se usan para decidir, no para presentar un resultado antes de medir.

## 5. Set de prueba

**Velocidad:** 24 prompts fijos, 12 en español y 12 en inglés, con 128 tokens de salida. Se publican en `datos/prompts/` para que la tanda se pueda repetir.

**Código:** 20 problemas propios con tests unitarios, publicados en `datos/codigo/`. Cada uno lleva enunciado, firma y entre tres y cinco pruebas. Se ejecutaron los 20: con cuatro brazos en 20/20, ampliar el mismo tipo de problemas no habría añadido señal (§12). No se copia un benchmark externo ni se usa un modelo como juez: la prueba pasa o no pasa.

**Matemáticas:** GSM8K-40, los primeros 40 ítems del test oficial, descargados por script. La procedencia —commit `b0bb162`, licencia MIT y los 40 identificadores— está en `datos/gsm8k-fuente.json`; el corpus completo no se guarda en el repositorio.

**Salida estructurada:** 10 tareas que piden un JSON con un esquema conocido (campos obligatorios, tipos y valores permitidos). Se valida con `jsonschema`; no hay puntuación subjetiva.

**OpenCode:** cinco ejecuciones de una tarea de dos pasos en un directorio temporal: leer un archivo, resumirlo y escribir el resumen en otro archivo. Se cuentan las tool calls válidas, la tarea completada y el tiempo. Sin datos reales y sin tocar repositorios.

**Sostenido:** un prompt genérico y peticiones encadenadas de 256 tokens durante 330 s, con el primero y el último minuto comparados; método y resultados en §14.

**Límites del set:** 20–40 problemas no dan para un ranking. Detectan diferencias grandes y fallos de formato; no dicen qué modelo es «mejor» en general. Las diferencias de dos o tres ítems se tratan como ruido. El set de código, además, nació saturado: no ordena calidad (§12).

## 6. Protocolo

**Fase 0 — preparación.** Descargar los modelos, anotar tamaños y SHA256, revisar el instalador de `openset-llm`, fijar versiones y comprobar que el servidor local solo escucha en `127.0.0.1`.

**Fase 1 — velocidad y memoria.** Los cinco brazos, contexto de 4 096, 24 prompts y tres repeticiones. Medir RAM, VRAM, primer token, prefill y decodificación. El 27B y el 9B se prueban solo en CPU; el Bolt y los pequeños, en CPU y con reparto GPU.

**Fase 2 — calidad.** Solo los brazos que pasen la fase 1 (5 tok/s o más y sin OOM): 20 problemas de código, GSM8K-40 y 10 tareas de JSON. Si un brazo tarda más de dos horas, se reduce a 20 + 20 y se marca **Parcial**.

**Fase 3 — OpenCode.** Se elige el brazo con tool calls más probable, `qwen2.5-coder:7b`, y se prueba también `qwen3:4b`, ya descargado, como candidato de tool calls. `qwen3:4b` no entra en la comparativa de memoria de los brazos A–E. Cinco ejecuciones por modelo con la tarea de dos pasos. Se registran los eventos, el texto del modelo (hasta 600 caracteres) y si se creó el archivo de salida, además de si la herramienta se llamó de verdad o solo se escribió como texto.

**Fase 4 — sostenido.** Cinco minutos de generación con los dos brazos que mejor hayan quedado. Se compara el primer minuto con el último y se anota la temperatura.

**Criterios de parada:**

- OOM a 4 096 tokens: se registra y se pasa al siguiente brazo.
- Menos de 3 tok/s: se corta tras cinco prompts y se anota «no usable».
- Más de 30 minutos para 24 prompts: se corta y se registra.
- Más de dos horas para el set de calidad: se reduce y se marca **Parcial**.
- Pérdida de más del 20 % en la generación sostenida: se corta tras cinco minutos y se registra.
- OpenCode: tras tres ejecuciones fallidas se para. No se reescribe el prompt para forzar un aprobado; si se cambia, se registra la versión y se prueba aparte.

**Datos:** un JSONL por ejecución, un CSV de resumen y un `entorno.json` con versiones, hashes, governor y temperatura inicial. Los artefactos no se editan; las correcciones se anotan con fecha y motivo.

## 7. Qué mide y qué no

| Pregunta | Estado |
|---|---|
| ¿El 27B arranca sin AVX-512 y cabe en 8 GB, no solo en 30? | **Medido:** arranca y su pico es 6 418 MiB (6,27 GiB) con 4 096 de contexto |
| ¿Qué velocidad da frente a los umbrales de uso? | **Medido:** 7,4 tok/s de mediana; pasa el umbral de 5 y no llega al de 10 |
| ¿La calidad del 27B se acerca a un 7B en código? | **Medido:** 27B 20/20 en código, 32/40 en GSM8K y 10/10 en JSON; el set de código no separa brazos (§12) |
| ¿El Bolt «4 GB» cabe en 4 GiB de VRAM? | **Parcial:** en CPU ocupa 7 989 MiB; el reparto con GPU no se probó |
| ¿OpenCode usa el modelo local con tool calls? | **Medido:** no; el 7B escribe la llamada como texto y el 4B agota 300 s (§13) |
| ¿Pierde ritmo en cinco minutos de carga? | **Medido:** no; 1,0 % en el Nano y −0,2 % en el Bolt (§14) |
| ¿Otras máquinas, CPUs o GPUs? | No |
| ¿Otras cuantizaciones del mismo modelo? | No |
| ¿Varios usuarios a la vez? | No |
| ¿Un ranking general de modelos? | No: cada brazo responde a una pregunta distinta |
| ¿El coste en euros o el ahorro frente a la API? | **No medido:** aquí se mide ritmo, memoria, calidad y tool calls. La comparación económica está en [dimensionado](../../referencia/dimensionado-hardware-ia-local.md) y es una estimación (Parcial); lo que descarta cambiar el modelo de OpenCode es la fase 3, no el coste |
| ¿Una auditoría de seguridad del instalador? | No: solo revisión y ejecución sin `root` |

## 8. Artefactos y publicación

La carpeta del experimento guarda:

- `README.md` — el diseño y su resultado, con sus límites.
- `datos/` — JSONL de medidas, sostenido, calidad y OpenCode; CSV de resumen y por brazo; `entorno.json`; la procedencia de GSM8K; los 24 prompts; y los sets de código y JSON.
- `scripts/ia-local/` — los cuatro medidores: velocidad y memoria, generación sostenida, calidad y OpenCode.

La fila del índice de [`docs/README.md`](../../README.md) ya recoge las fases 0–4 y las cifras medidas, y la cabecera de [`dimensionado-hardware-ia-local.md`](../../referencia/dimensionado-hardware-ia-local.md) ya enlaza a §11–§14 con el pico de 6,27 GiB del 27B, los 7,4 tok/s y la ventana sostenida.

Estados: **Validado el uso en este equipo** ahora, con las fases 0–4 ejecutadas y observadas en este portátil; **Validado** solo si otra persona reproduce o el procedimiento queda completamente scriptado y con artefactos.

El PR sigue el flujo de `main`: rama, tres checks y revisión.

## 9. Siguiente paso

Las fases 0–4 están hechas (§11–§14). Lo que queda: que otra persona reproduzca las medidas, el reparto con GPU del Bolt y un set de código más difícil que el actual, que se saturó. El modelo por defecto de OpenCode no se cambia: la fase 3 confirma que ningún modelo local probado completa la tarea con tool calls.

## 10. Nota de viabilidad de OpenCode (2026-12-13)

No es la fase 3 del protocolo. Es una prueba de humo para saber si el planteamiento de OpenCode es viable antes de invertir en el banco.

```bash
cd /tmp/opencode-local-test
opencode run --model ollama/qwen2.5-coder:7b --auto --format json \
  'Lee el archivo prueba.txt y responde únicamente con su contenido. No uses otro archivo.'
```

| Modelo | Resultado |
|---|---|
| `qwen2.5-coder:7b` | 206,7 s, 2 979 tokens de entrada y 26 de salida. Escribió la llamada como texto —`{"name": "read", "arguments": {"path": "prueba.txt"}}`— y no ejecutó la herramienta; no leyó el archivo. |
| `qwen3:4b` | Sin salida en 240 s. |
| `qwen2.5-coder:14b` | OpenCode agotó el tiempo de espera de cabeceras y reintentó; el proceso se cortó a los 600 s sin respuesta. |

OpenCode descubre los modelos de Ollama en `127.0.0.1:11434` y los ofrece en `/models`, pero el 7B no ejecuta tool calls en este montaje. Es el mismo fallo que registró [`2026-11-23-autonomia-desatendida`](../2026-11-23-autonomia-desatendida/README.md). El 4B y el 14B ni siquiera responden dentro del límite de OpenCode en este equipo. No prueba que todos los modelos locales fallen, pero descarta el cambio directo del modelo por defecto. Esta nota solo justifica la fase 3 y deja constancia de que el reemplazo de OpenCode Go no está demostrado; el estado **Parcial** que el experimento tenía el 2026-12-13 venía de las fases 0, 1 y 4 (§11 y §14), no de aquí.

### 10.1. Ruta local sin herramientas

Si el modelo no sirve para un agente con herramientas, sí puede servir para lo contrario: texto que no debe salir del equipo. La prueba cambia de forma: ningún tool call, ningún archivo, solo el prompt pegado en el mensaje.

```bash
opencode run --agent local --format json \
  'Resume en tres líneas este texto: "…"'
```

| Caso | Resultado |
|---|---|
| Resumir un párrafo de cuatro frases con `qwen2.5:3b` | 34,1 s de pared; resumen correcto en tres frases, sin inventar cifras. |
| Pedirle un archivo que no puede leer | 29,9 s; 749 tokens de entrada y 58 de salida; se negó y pidió el texto, sin simular una herramienta. |
| Generación suelta por la API de Ollama (`/api/generate`, 120 tokens) | 16 tok/s con `qwen2.5:3b` (3,1B, Q4_K_M), en CPU: `/api/ps` da `size_vram = 0`. |

No es una comparativa: solo se midió el modelo que servía para la tarea. `llama3.2:3b` respondió al mismo prompt hablando de «un agente humano», así que quedó descartado sin cronometrar.

Dos límites para no vender de más:

- **El prefijo domina.** Una petición con 58 tokens de salida tarda unos 30 s de pared, casi todo lectura del contexto: 749 tokens de prompt en CPU. Los 16 tok/s son de decodificación, no del total.
- **La ruta tiene que ser principal.** Va como agente primario, no como subagente: un subagente recibe el encargo desde la sesión de pago, así que el texto habría pasado por ahí y la frontera de datos no se habría movido. Cambiar con `Tab` o `/models` y pegar el texto es lo que hace que la promesa se cumpla.

El agente `local` es configuración de esta máquina y no se publica aquí, así que el comando de arriba no se puede repetir tal cual desde este repo. Lo que sí se repite sin OpenCode es el sondeo directo: `curl http://127.0.0.1:11434/api/generate` con el mismo modelo y `num_predict`.

No es la fase 3 ni mueve el estado del experimento. Lo que añade es que la frontera de datos tiene una salida que no es el modelo por defecto, y que su coste es esperar medio minuto por párrafo.

## 11. Resultados de la fase 0 y la fase 1 (2026-12-13)

**Método.** Motor `openset-llm` v0.3.8 prebuilt, `llama-server` en `127.0.0.1`, contexto 4 096, lote de prefill 256, 20 hilos, decodificación greedy. Los 24 prompts de [`datos/prompts/prompts24.jsonl`](datos/prompts/prompts24.jsonl), tres repeticiones, por `/v1/chat/completions` con streaming: el primer trozo con contenido da el tiempo al primer token y la decodificación se mide entre el primero y el último. `llama-server` es un binario nativo, no un wrapper que lance un hijo, así que el pico de memoria (`VmHWM` del PID, leído de `/proc`) es del proceso real. Governor en `performance`. Los pesos se verificaron contra el SHA256 que publica Hugging Face.

Tres límites del montaje que condicionan la tabla: los cinco brazos corrieron **solo en CPU, sin `-ngl`**, así que el pico RSS no incluye VRAM y esta fase no prueba el reparto con GPU que §3 asigna al Bolt y al Nano; el tope de salida fue **128 tokens**, que A, B y E alcanzan, de modo que su respuesta se trunca y la decodificación mide ritmo, no respuesta completa; y la decodificación del lote se contó por deltas del stream, un token por delta (la salida coincide con el tope), método que `medir.py` conserva como respaldo y que ahora prefiere los `timings` del servidor cuando llegan.

| Brazo | Decodificación (mediana [mín–máx]) | Prefill | Primer token | Pico RSS | ¿Cabe en 8 GB? |
|---|---|---|---|---|---|
| B · Bonsai 2 9B PTQ1_0 | 11,2 tok/s [9,7–20,3] | 35,9 tok/s | 1,62 s | 2 474 MiB | sí |
| D · Nemotron Nano 4B Q4_K_M | 16,2 tok/s [15,6–16,4] | 42,4 tok/s | 1,43 s | 3 537 MiB | sí |
| A · Bonsai 2 27B PTQ1_0 | 7,4 tok/s [6,6–7,5] | 17,9 tok/s | 3,23 s | **6 418 MiB** | sí, por 1,2 GiB |
| E · qwen2.5-coder 7B Q4_K_M | 12,3 tok/s [8,2–12,7] | 39,7 tok/s | 1,41 s | 7 740 MiB | no |
| C · Nemotron Bolt E4B Q4_K_M | 13,5 tok/s [13,3–13,7] | 53,6 tok/s | 0,96 s | 7 989 MiB | no |

Datos crudos en [`datos/medidas.jsonl`](datos/medidas.jsonl) (360 filas) y resumen en [`datos/resumen-brazos.csv`](datos/resumen-brazos.csv). El CSV añade dos columnas derivadas, `pasa_5tok_s` y `cabe_8GB`, que `medir.py` no escribe: se compusieron a mano a partir de las cifras del JSONL.

**Lo que sale de aquí:**

1. **La promesa del titular se sostiene, con letra pequeña.** El 27B ternary arranca en un CPU sin AVX-512 y su pico con 4 096 de contexto es 6 418 MiB: 6,27 GiB, que caben bajo los 8 GB de la promesa (7,45 GiB) con 1,2 GiB de margen. No descuenta el sistema operativo; la cabeza MTP, que aquí iba desactivada, tampoco entra en esa cifra.
2. **Caber no es servir de todo.** A 7,4 tok/s el 27B pasa el umbral de 5 tok/s de esta ficha y se queda por debajo de los 10 que pediría una conversación con el modelo respondiendo mientras lees. Es un ritmo de lote, no de chat. El Nano 4B, con una séptima parte de los parámetros, dobla esa velocidad.
3. **El «4 GB» del Bolt no se sostiene en CPU.** Su archivo Q4_K_M es de 6,18 GB y el proceso llega a 7 989 MiB: casi el doble de 4 GiB. El reparto con la GPU de 4 GiB no se probó; lo medido aquí es CPU sola, y esa es la parte que falta para cerrar la pregunta.
4. **El endpoint crudo mató a un brazo y casi a otro.** Por `/completion`, sin plantilla, el Nano devolvía un token y se callaba en las 72 peticiones, y el 27B hacía lo mismo con el prompt de traducción. Con la plantilla de chat los dos responden. La primera tanda está guardada en `artefactos/raw-completion` fuera del repositorio: no se publica porque no es una medición del servidor que usa un usuario.
5. **El governor no movió la aguja.** En una prueba aparte con el 9B y un prompt suelto, 14,61 tok/s con `powersave` y 14,74 con `performance`: dentro del ruido. No son la mediana de la tabla —esa es 11,2, de los 24 prompts con tres repeticiones—. De aquí solo se sigue que cambiar el governor no cambia el ritmo; esta prueba no aísla la causa del límite.
6. **La dispersión pesa.** El 9B dio 11,1 tok/s en la primera repetición y 16,4 en la tercera, con la misma carga. Esa diferencia (5,3 tok/s) es mayor que la que separa al Bolt del 7B (1,1). Con 24 prompts y tres repeticiones se pueden descartar brazos, no ordenarlos.
7. **El MTP va desactivado.** El injerto de la cabeza de predicción múltiple pide `numpy` y `pyyaml` en un venv y este equipo no tiene `python3-venv`. La documentación del motor estima 1,4–1,9× de velocidad con ella; sin medirla aquí, las cifras de esta tabla son un suelo, no el techo del motor.

**Lo que estas cifras no dicen:** nada sobre calidad, nada sobre tool calls y nada sobre otras máquinas. Eso son las fases 2 y 3 (§12 y §13) y una reproducción externa.

## 12. Calidad: código, matemáticas y JSON (fase 2, 2026-12-14)

**Método.** Los cinco brazos de §11, con el mismo servidor de la fase 1 (contexto 4 096, decodificación greedy) y una ejecución por ítem: 20 problemas propios de código con tests unitarios, los primeros 40 ítems del test de GSM8K y 10 tareas de salida JSON con esquema. Son 70 ítems por brazo y 350 en total. En código se ejecutan los tests y se cuenta pass@1 (todos los asserts); en GSM8K se compara el número final por coincidencia exacta; en JSON se valida con `jsonschema`. No hay modelo como juez ni puntuación subjetiva. Los sets están en [`datos/codigo/problemas.jsonl`](datos/codigo/problemas.jsonl) y [`datos/json/tareas.jsonl`](datos/json/tareas.jsonl); la procedencia de GSM8K —commit `b0bb162`, licencia MIT y los primeros 40 identificadores— está en [`datos/gsm8k-fuente.json`](datos/gsm8k-fuente.json), y el corpus completo no se publica.

| Brazo | Código (20) | GSM8K (40) | JSON (10) |
|---|---|---|---|
| A · Bonsai 2 27B | 20 | 32 | 10 |
| B · Bonsai 2 9B | 19 | 32 | 9 |
| C · Nemotron Bolt E4B | 20 | 35 | 10 |
| D · Nemotron Nano 4B | 20 | 36 | 10 |
| E · qwen2.5-coder 7B | 20 | 30 | 10 |

Datos crudos en [`datos/calidad.jsonl`](datos/calidad.jsonl) (350 filas, con la respuesta de cada ítem) y resumen en [`datos/calidad-resumen.csv`](datos/calidad-resumen.csv). En ambos, los brazos aparecen por su nombre corto: `27b`, `9b`, `bolt`, `nano` y `qwen7b`.

**Una corrección anotada (2026-12-14).** La primera pasada puntuó al Bolt 0/20 en código: devolvía solo el cuerpo de la función, sin la línea `def`, y el extractor exigía encontrarla. Se corrigió el extractor para anteponer la firma pedida cuando no hay ninguna definición y se recalificó desde las respuestas guardadas, sin volver a ejecutar el modelo; las 20 respuestas del Bolt tienen menos de 800 caracteres, así que el recorte del registro no explica el resultado. La recalificación se hizo con un script de una sola pasada sobre el JSONL bruto de esa tanda, que no se publica porque refleja el fallo del extractor, no el del modelo. La cifra publicada es la recalificada.

**Lo que sale de aquí:**

1. **El set de código toca techo y no ordena nada.** Cuatro de los cinco brazos pasan 20/20; el 9B falla uno (`contar_palabras`, que devuelve un `dict.fromkeys(..., 1)` en vez de contar). Con ese reparto, el set no distingue calidad: solo detecta fallos de formato y de extracción. Un 20/20 aquí significa «pasa estos veinte tests», no «escribe buen código».
2. **GSM8K separa poco y no da un orden.** El rango va de 30 a 36 aciertos de 40. El 27B (32) empata con el 9B (32) y queda por debajo del Nano (36) y del Bolt (35); diferencias de dos o tres ítems son ruido con este tamaño. Los fallos son números finales equivocados —el modelo plantea y suma mal, o elige otra magnitud—, no fallos de extracción de la respuesta.
3. **El JSON sale bien en casi todos.** Nueve de los diez ítems los pasan los cinco brazos; el único fallo es el 9B en `j10`, que devuelve un array donde el esquema pide un objeto con `items`. El formato no es el cuello de botella de estos modelos.
4. **El 27B no se destaca por calidad.** En este set empata con el 7B en código y JSON y le saca dos ítems en GSM8K, dentro del ruido. Lo que sí se separa es la velocidad: 7,4 frente a 12,3 tok/s (§11). La hipótesis H-3 queda a medias: el 27B no iguala al 7B en ritmo, y en calidad no se puede afirmar que lo supere con 70 ítems.
5. **El Nano es el mejor en GSM8K por un ítem.** 36 frente a 35 del Bolt y 32 del 27B y el 9B. Un ítem no sostiene una conclusión, y el Nano tampoco se separa en código ni en JSON.

**Lo que esta fase no dice:** nada sobre calidad general, nada sobre otras cuantizaciones y nada que permita un ranking. El set de código nace saturado: antes de repetir la comparación hay que sustituirlo por problemas que al menos un brazo falle. El de GSM8K, con 40 ítems, solo detecta diferencias grandes.

## 13. OpenCode con modelos locales (fase 3, 2026-12-14)

**Método.** La tarea de dos pasos de §5 en un directorio temporal: `entrada.txt` con un párrafo, la orden de leerlo, resumirlo en dos frases y escribir el resumen en `salida.txt` usando las herramientas, y `opencode run --model … --auto --format json` como cliente. Cinco repeticiones por modelo, límite de 300 s y parada tras tres fallos seguidos. Dos modelos: `qwen2.5-coder:7b`, el que usa el laboratorio, y `qwen3:4b`, ya descargado y candidato por tamaño. Sin datos reales y sin tocar repositorios.

| Modelo | Repeticiones | Resultado | Tiempo | Tool calls | `salida.txt` |
|---|---|---|---|---|---|
| `qwen2.5-coder:7b` | 3 (parada por protocolo) | Escribió la llamada como texto | 207,1 / 188,5 / 218,6 s | 0 | no |
| `qwen3:4b` | 3 (parada por protocolo) | Sin respuesta | 300,0 / 300,1 / 300,1 s | — | no |

Datos en [`datos/opencode-fase3.jsonl`](datos/opencode-fase3.jsonl) (6 filas), con los tipos de evento, el texto del modelo y, cuando la ejecución termina, el estado del archivo de salida. Las filas del 4B, que agotaron el tiempo, no tienen eventos, tool calls ni estado de salida.

**Lo que sale de aquí:**

1. **El 7B no ejecuta la herramienta: la escribe.** En las tres ejecuciones el evento es un `text` que contiene `{"name": …}` y no hay ninguna tool call; tampoco crea `salida.txt`. Es el mismo fallo de la prueba de humo de §10, ahora con tres repeticiones y la salida registrada: no fue un caso aislado.
2. **El 4B no responde dentro del límite.** Tres ejecuciones agotaron los 300 s sin texto ni tool calls. No se midió la causa —puede ser el modo de razonamiento, la plantilla o el tiempo de carga— y no se afirma ninguna.
3. **La pregunta 5 se responde que no.** El criterio de §4 pedía completar la tarea en 3 de 5 ejecuciones; el resultado es 0 de 3 en cada modelo, con parada por protocolo tras tres fallos. Ningún modelo local probado sirve para el agente con herramientas de OpenCode.
4. **La ruta local que funciona sigue siendo la de §10.1.** Sin herramientas, el modelo solo recibe el prompt y devuelve texto; eso es lo que se puede usar hoy sin que el contenido salga del equipo, a costa de medio minuto por párrafo. El modelo por defecto de OpenCode no se cambia: lo medido no lo sostiene.

**Lo que esta fase no dice:** si otro runtime, otra plantilla de herramientas o un modelo local mayor resolverían el fallo. No se aisló la causa del 7B —el texto es una llamada bien formada, pero OpenCode no la ejecuta— ni se probaron más modelos. Tampoco dice nada sobre la calidad del resumen, porque no llegó a haber resumen.

## 14. Generación sostenida (fase 4, 2026-12-13)

**Método.** Los dos brazos más rápidos de §11, Nano y Bolt, generan sin parar durante una ventana de 330 s (≈5,7 min observados): peticiones encadenadas de 256 tokens con el mismo prompt, una tras otra. El servidor puede reutilizar el prefijo entre peticiones, así que la comparación es de **decodificación** (la que da `timings.predicted_per_second`), no del tiempo al primer token. Se compara la mediana del primer minuto con la del último; cada corte tiene 3 o 4 peticiones y se delimita por el fin de cada una (`t_s`). El Bolt paró por EOS a 252 tokens en 17 de 18 peticiones; la decodificación se mide sobre esas 252. El objetivo era la hipótesis H-5: si el portátil pierde velocidad por temperatura.

| Brazo | Peticiones | Mediana 1.er minuto | Mediana último minuto | Pérdida | Pico RSS |
|---|---|---|---|---|---|
| D · Nemotron Nano 4B | 20 | 15,21 tok/s | 15,06 tok/s | 1,0 % | 3 609 MiB |
| C · Nemotron Bolt E4B | 18 | 13,32 tok/s | 13,34 tok/s | −0,2 % | 7 980 MiB |

Datos en [`datos/sostenido.jsonl`](datos/sostenido.jsonl) (38 peticiones) y en los dos CSV por brazo, [`sostenido-nano.csv`](datos/sostenido-nano.csv) y [`sostenido-bolt.csv`](datos/sostenido-bolt.csv).

**Lo que sale de aquí:**

1. **No hubo pérdida de ritmo en cinco minutos y medio.** Ninguno de los dos brazos pierde velocidad apreciable: 1,0 % en el Nano y −0,2 % en el Bolt, ambos dentro del ruido de §11. No se observó la pérdida que predice H-5 en esta ventana. No se registró la temperatura del paquete en esta fase, así que lo medido es el efecto (ritmo estable), no la causa; tampoco dice qué pasa en una sesión de una hora ni con la GPU.
2. **La memoria se queda quieta.** El `VmHWM` apenas sube del primer al último minuto: de 3 606 a 3 609 MiB en el Nano y de 7 975 a 7 980 en el Bolt, cinco mebibytes como mucho. No hay fuga visible en la ventana medida y el Bolt sigue por encima de 8 GB decimales, como en §11.
3. **La diferencia entre ambos se mantiene.** El Nano rinde 1,9 tok/s más de mediana que el Bolt al principio y 1,7 al final; la ventana no cambia el orden.

**Lo que esta fase no dice:** nada sobre sesiones más largas, sobre la GPU ni sobre la calidad del texto. Solo descarta que cinco minutos y medio de CPU a plena carga basten para degradar el ritmo.

## 15. Fuentes

- [`openset-llm`](https://github.com/opensetlabs/openset-llm) — motor y método de medida.
- [Bonsai 2 27B GGUF](https://huggingface.co/prism-ml/Ternary-Bonsai-2-27B-gguf) — pesos ternary y tamaños.
- [Nemotron 3.5 Bolt E4B 4GB](https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Bolt-E4B-4GB) — ficha y GGUF Q4_K_M.
- [Nemotron 3 Nano 4B GGUF](https://huggingface.co/nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF) — modelo pequeño.
- [GSM8K](https://github.com/openai/grade-school-math) — conjunto y licencia MIT; commit `b0bb162`, primeros 40 ítems del test.
- [OpenCode: Ollama](https://opencode.ai/docs/providers#ollama) — descubrimiento local y límites.
- [Dimensionado de hardware para IA local](../../referencia/dimensionado-hardware-ia-local.md) — umbrales y límites de la estimación.
- [Autonomía desatendida](../2026-11-23-autonomia-desatendida/README.md) — antecedente de modelos locales en OpenCode.
