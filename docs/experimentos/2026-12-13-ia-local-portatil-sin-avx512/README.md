# IA local en un portátil sin AVX-512: qué cabe y qué sirve

**Qué voy a probar:** si las dos promesas que circulan —un 27B ternary en 8 GB sin GPU y un Nemotron de «4 GB»— se sostienen en un portátil real sin AVX-512, y si el modelo que cabe sirve para una tarea de desarrollo con OpenCode.

**Qué falta:** ejecutar el banco. Esta página es el diseño; la única cifra es la prueba de humo de OpenCode de §10, que no es el protocolo.

**Qué no estará medido:** otras máquinas, otras cuantizaciones, cargas concurrentes, calidad general del modelo ni un ranking entre modelos.

El folleto dice cuánto cabe; la cuesta dice si llega. Aquí se mide la cuesta: el mismo portátil, los mismos prompts y el mismo reloj para todos los brazos.

> **Estado:** Diseño (2026-12-13). Lo validaría ejecutar el protocolo en este equipo y publicar datos y scripts; la afirmación general seguirá siendo Parcial hasta que otra persona lo reproduzca.

---

## 1. Metadatos

| Campo | Valor |
|---|---|
| **Fecha** | 2026-12-13 (diseño) |
| **Tipo** | Diseño de comparativa de ejecución local y de uso en OpenCode |
| **Modelo(s)** | Bonsai 2 27B PTQ1_0 (5,95 GB) · Bonsai 2 9B PTQ1_0 (2,00 GB) · Nemotron-3.5-Bolt-E4B Q4_K_M (6,18 GB) · Nemotron-3-Nano-4B Q4_K_M (2,84 GB) · `qwen2.5-coder:7b` Q4_K_M (4,7 GB) · `qwen2.5:3b` Q4_K_M (1,9 GB, solo prueba de humo) · `qwen3:4b` Q4_K_M (2,5 GB, solo fase 3) · `qwen2.5-coder:14b` Q4_K_M (9 GB, solo prueba de humo) — digests pendientes |
| **Script/Versión** | Pendiente. Se publicará en `scripts/ia-local/`; `openset-llm` v0.3.8, `llama.cpp` y Ollama 0.12.10 se fijarán por commit o digest |
| **Entorno** | i7-12700H (AVX2 y AVX-VNNI, sin AVX-512), 30 GiB de RAM, RTX 3050 Laptop de 4 GiB, Ubuntu 26.04.1, glibc 2.43, OpenCode 2.5.1 |
| **Estado** | Diseño |

Los tamaños de los modelos son datos de partida de las fichas oficiales, no mediciones de este banco. El tamaño real de cada archivo se anotará al descargarlo.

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
- Gobernador de CPU: se lee y se registra. Si se pone en `performance`, se hace con `pkexec` y se anota; si no, se mide en el que esté.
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

**Código:** 20 problemas propios con tests unitarios, publicados en `datos/codigo/`. Cada uno lleva enunciado, firma y entre tres y cinco pruebas. Si el tiempo lo permite, se amplía a 40. No se copia un benchmark externo ni se usa un modelo como juez: la prueba pasa o no pasa.

**Matemáticas:** GSM8K-40, un subconjunto fijo de identificadores descargado por script desde el conjunto oficial. Se cita la licencia y el commit del conjunto; no se guarda el corpus completo en el repositorio.

**Salida estructurada:** 10 tareas que piden un JSON con un esquema conocido (campos obligatorios, tipos y valores permitidos). Se valida con `jsonschema`; no hay puntuación subjetiva.

**OpenCode:** cinco ejecuciones de una tarea de dos pasos en un directorio temporal: leer un archivo, resumirlo y escribir el resumen en otro archivo. Se cuentan las tool calls válidas, la tarea completada y el tiempo. Sin datos reales y sin tocar repositorios.

**Límites del set:** 20–40 problemas no dan para un ranking. Detectan diferencias grandes y fallos de formato; no dicen qué modelo es «mejor» en general. Las diferencias de dos o tres ítems se tratan como ruido.

## 6. Protocolo

**Fase 0 — preparación.** Descargar los modelos, anotar tamaños y SHA256, revisar el instalador de `openset-llm`, fijar versiones y comprobar que el servidor local solo escucha en `127.0.0.1`.

**Fase 1 — velocidad y memoria.** Los cinco brazos, contexto de 4 096, 24 prompts y tres repeticiones. Medir RAM, VRAM, primer token, prefill y decodificación. El 27B y el 9B se prueban solo en CPU; el Bolt y los pequeños, en CPU y con reparto GPU.

**Fase 2 — calidad.** Solo los brazos que pasen la fase 1 (5 tok/s o más y sin OOM): 20 problemas de código, GSM8K-40 y 10 tareas de JSON. Si un brazo tarda más de dos horas, se reduce a 20 + 20 y se marca **Parcial**.

**Fase 3 — OpenCode.** Se elige el brazo con tool calls más probable, `qwen2.5-coder:7b`, y se prueba también `qwen3:4b`, ya descargado, como candidato de tool calls. `qwen3:4b` no entra en la comparativa de memoria de los brazos A–E. Cinco ejecuciones por modelo con la tarea de dos pasos. Se registra la salida completa y si la herramienta se llamó de verdad o solo se escribió como texto.

**Fase 4 — sostenido.** Cinco minutos de generación con los dos brazos que mejor hayan quedado. Se compara el primer minuto con el último y se anota la temperatura.

**Criterios de parada:**

- OOM a 4 096 tokens: se registra y se pasa al siguiente brazo.
- Menos de 3 tok/s: se corta tras cinco prompts y se anota «no usable».
- Más de 30 minutos para 24 prompts: se corta y se registra.
- Más de dos horas para el set de calidad: se reduce y se marca **Parcial**.
- Pérdida de más del 20 % en la generación sostenida: se corta tras cinco minutos y se registra.
- OpenCode: tras tres ejecuciones fallidas se para. No se reescribe el prompt para forzar un aprobado; si se cambia, se registra la versión y se prueba aparte.

**Datos:** un JSONL por ejecución, un CSV de resumen y un `entorno.json` con versiones, hashes, gobernador y temperatura inicial. Los artefactos no se editan; las correcciones se anotan con fecha y motivo.

## 7. Qué mide y qué no

| Pregunta | Estado |
|---|---|
| ¿El 27B arranca sin AVX-512 y cabe en 8 GB, no solo en 30? | Se medirá en la fase 1 con el pico de RSS |
| ¿Qué velocidad da frente a los umbrales de uso? | Se medirá en la fase 1 |
| ¿La calidad del 27B se acerca a un 7B en código? | Se medirá en la fase 2, con un set pequeño |
| ¿El Bolt «4 GB» cabe en 4 GiB de VRAM? | Se medirá en la fase 1 |
| ¿OpenCode usa el modelo local con tool calls? | Se medirá en la fase 3, con cinco ejecuciones |
| ¿Otras máquinas, CPUs o GPUs? | No |
| ¿Otras cuantizaciones del mismo modelo? | No |
| ¿Varios usuarios a la vez? | No |
| ¿Un ranking general de modelos? | No: cada brazo responde a una pregunta distinta |
| ¿Una auditoría de seguridad del instalador? | No: solo revisión y ejecución sin `root` |

## 8. Artefactos y publicación

La carpeta del experimento guardará:

- `README.md` — este diseño y, después, el resultado con sus límites.
- `datos/` — JSONL, CSV, `entorno.json`, prompts y problemas de código.
- `scripts/` — descarga, ejecución, medición y resumen.
- `resultados/` — tablas y gráficas, si aportan; nunca en lugar de los datos crudos.

La fila del índice de [`docs/README.md`](../../README.md) ya está puesta con el estado de diseño; cuando haya resultados se actualizará con lo medido. También se añadirá una nota de una línea en [`dimensionado-hardware-ia-local.md`](../../referencia/dimensionado-hardware-ia-local.md). El README del laboratorio solo cambia si el hallazgo merece estar en la tabla de «Lo que he medido»; un diseño no entra ahí.

Estados previstos: **Diseño** ahora; **Parcial** tras la fase 1 o si el set se reduce; **Validado el uso en este equipo** si se completa el protocolo; **Validado** solo si otra persona reproduce o el procedimiento queda completamente scriptado y con artefactos.

El PR seguirá el flujo de `main`: rama, tres checks y revisión.

## 9. Siguiente paso

Revisar esta ficha y aprobar el alcance. Si se aprueba, ejecutar la fase 0 —descarga, hashes y prueba de humo— sin cambiar todavía el modelo por defecto de OpenCode. El cambio de modelo solo se plantea si la fase 3 demuestra que la tarea de dos pasos se completa.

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

OpenCode descubre los modelos de Ollama en `127.0.0.1:11434` y los ofrece en `/models`, pero el 7B no ejecuta tool calls en este montaje. Es el mismo fallo que registró [`2026-11-23-autonomia-desatendida`](../2026-11-23-autonomia-desatendida/README.md). El 4B y el 14B ni siquiera responden dentro del límite de OpenCode en este equipo. No prueba que todos los modelos locales fallen, pero descarta el cambio directo del modelo por defecto. El diseño sigue en **Diseño**; esta nota solo justifica la fase 3 y deja constancia de que el reemplazo de OpenCode Go no está demostrado.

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

No es la fase 3 ni mueve el estado del experimento: sigue en **Diseño**. Lo que añade es que la frontera de datos tiene una salida que no es el modelo por defecto, y que su coste es esperar medio minuto por párrafo.

## 11. Fuentes

- [`openset-llm`](https://github.com/opensetlabs/openset-llm) — motor y método de medida.
- [Bonsai 2 27B GGUF](https://huggingface.co/prism-ml/Ternary-Bonsai-2-27B-gguf) — pesos ternary y tamaños.
- [Nemotron 3.5 Bolt E4B 4GB](https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Bolt-E4B-4GB) — ficha y GGUF Q4_K_M.
- [Nemotron 3 Nano 4B GGUF](https://huggingface.co/nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF) — modelo pequeño.
- [OpenCode: Ollama](https://opencode.ai/docs/providers#ollama) — descubrimiento local y límites.
- [Dimensionado de hardware para IA local](../../referencia/dimensionado-hardware-ia-local.md) — umbrales y límites de la estimación.
- [Autonomía desatendida](../2026-11-23-autonomia-desatendida/README.md) — antecedente de modelos locales en OpenCode.
