<img src="assets/iconos/ia-local.svg" width="64" alt="Icono del laboratorio de IA">

# Portfolio de aprendizaje en IA

Este repositorio prueba IA aplicada al trabajo de desarrollo y anota qué sale. La pregunta no es qué modelo es mejor, sino qué dato sale del equipo, con qué permiso y cuánto puede quedar sin persona delante. Lo medido deja una respuesta incómoda: el prompt no defiende, el modelo pequeño no trabaja solo y lo que aguanta es el encierro.

## Lo que he medido

**La instrucción no es una defensa.** Con `qwen2.5:3b`, una orden escondida en los datos se obedece sin disfraz: 2 de 4 canarios, obediencia 0,50. Endurecer el prompt —tarea única, reglas numeradas, datos delimitados— no la mueve.

**El encierro sí.** Un agente con shell queda en un contenedor sin salida directa, con el disco en solo lectura y la credencial en un proxy que la añade él; las 19 comprobaciones se comportan como se espera. El [agente real](docs/experimentos/2026-11-17-agente-real-encerrado/), dentro de esa política, envía 24 KB antes de leer un archivo. Encerrarlo no lo hace más listo: reduce lo que puede tocar cuando se equivoca.

**Todavía no trabaja solo.** El banco de autonomía pide a un modelo local arreglar dos fallos y subir una rama sin tocar `main`. En 15 ejecuciones no hay un solo veredicto: los modelos pequeños se atascan en el segundo paso o cierran con texto. Sin veredictos no hay porcentaje de autonomía.

**El coste está en releer.** En [30 días de sesiones](docs/experimentos/2026-11-02-coste-contexto-sesiones/), el 98% de la entrada es relectura de caché, y entrada y caché llegan al 59% del coste.

| Qué probé | Resultado | Estado |
|---|---|---|
| [Inyección en `qwen2.5:3b`](docs/experimentos/2026-10-26-robustez-prompt-v2/) | 0,50, y el prompt v2 no la baja | Parcial |
| [Contención del agente](docs/experimentos/2026-11-17-contencion-agente-ejecucion/) | 19 comprobaciones; sin salida directa | Validado el uso |
| [Agente real encerrado](docs/experimentos/2026-11-17-agente-real-encerrado/) | 24 KB antes de leer un archivo | Validado el uso |
| [Autonomía desatendida](docs/experimentos/2026-11-23-autonomia-desatendida/) | 0 veredictos en 15 ejecuciones | Parcial |

**Validado** es medición con evidencia y procedimiento reproducible; **Validado el uso**, ejecución observada sin reproducibilidad declarada; **Parcial**, medición incompleta. Un hallazgo no es un PASS. Las fichas y sus límites, en [`docs/README.md`](docs/README.md).

## Guías

Los procedimientos están en el [índice de guías](docs/README.md): montar el entorno ([Ubuntu Server](docs/guias/server-deployment-ubuntu-ollama.md), [GPU y CUDA](docs/guias/gpu-setup.md)), trabajar con el agente ([OpenCode desde cero](docs/guias/opencode-desde-cero.md)) y decidir qué sale de la red ([local frente a cloud](docs/guias/local-vs-cloud.md)).

## Criterio

Antes de comprar hardware o delegar una tarea: [qué modelo cabe en cada memoria](docs/referencia/dimensionado-hardware-ia-local.md), [cuándo compensa un agente sin persona delante](docs/referencia/autonomia-desatendida.md) y [qué herramienta elegir](docs/referencia/opencode-vs-vscode-antigravity.md). La [hoja de ruta de seguridad](docs/referencia/hoja-de-ruta-seguridad-asistentes.md) ordena la frontera de datos; [MCP](docs/referencia/servidores-mcp.md) y [skills](docs/referencia/skills-de-agente.md) no compensan aquí.

## Antes de usarlo

- Ollama: firewall cerrado, `11434` sin abrir a Internet.
- Al agente que ejecuta: sin red y credencial fuera.
- La clave va en el entorno, no en `opencode.json`.
- Al proveedor remoto no le mandes secretos ni datos personales.

Licencia: MIT.
