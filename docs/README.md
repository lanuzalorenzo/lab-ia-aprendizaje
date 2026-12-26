# Índice de documentación

El repositorio se lee de fuera hacia dentro: las **guías** resuelven un trabajo concreto, la **referencia** explica el criterio que hay detrás, los **experimentos** guardan lo que he probado con su resultado y sus límites, y **arquitectura** describe el montaje local. Un experimento no es un PASS: cada página abre con qué probé, qué salió y qué no está medido.

## Guías (`guias/`)

Procedimientos para volver a hacer lo mismo sin recordar los pasos.

| Trabajo | Documento | Qué resuelve |
|---|---|---|
| Montar el entorno | [`server-deployment-ubuntu-ollama.md`](guias/server-deployment-ubuntu-ollama.md) | Despliegue bare-metal headless: Ubuntu Server, Netplan, OpenSSH y Ollama |
| Montar el entorno | [`gpu-setup.md`](guias/gpu-setup.md) | Drivers CUDA y visibilidad de la GPU para Ollama |
| Montar el entorno | [`continue-remote-ollama-setup.md`](guias/continue-remote-ollama-setup.md) | Sincronizar la ventana de contexto de 16K entre Continue y Ollama remoto |
| Trabajar con el agente | [`opencode-desde-cero.md`](guias/opencode-desde-cero.md) | Qué es OpenCode, por qué empezar con un modelo local y la primera sesión |
| Trabajar con el agente | [`opencode-session-continuity.md`](guias/opencode-session-continuity.md) | Continuidad entre sesiones con comandos y archivos de estado |
| Trabajar con el agente | [`agents-md-publico-privado.md`](guias/agents-md-publico-privado.md) | Organizar las instrucciones de uno o varios repositorios y filtrarlas antes de publicar |
| Decidir qué sale de la red | [`local-vs-cloud.md`](guias/local-vs-cloud.md) | Criterios de decisión, flujo híbrido y configuración del modelo local |
| Decidir qué sale de la red | [`continuidad-ia-local.md`](guias/continuidad-ia-local.md) | Qué dejar en disco para seguir trabajando sin proveedor remoto |
| Cuando algo falla | [`troubleshooting.md`](guias/troubleshooting.md) | Diagnóstico conservador de problemas frecuentes |

## Referencia (`referencia/`)

Marcos de evaluación, decisiones y comparativas.

| Documento | Qué aporta |
|---|---|
| [`programacion-agentica.md`](referencia/programacion-agentica.md) | Marco: qué es, dónde paga, qué riesgos añade y qué controles la hacen defendible; con los experimentos del laboratorio |
| [`autonomia-desatendida.md`](referencia/autonomia-desatendida.md) | Cuándo arranca un evento en lugar de una persona: cuatro niveles, cinco frenos, arquitectura de referencia y qué no se delega |
| [`skills-de-agente.md`](referencia/skills-de-agente.md) | Qué es una skill, qué aporta sobre lo que ya hay y por qué no compensa en estos repositorios |
| [`hoja-de-ruta-seguridad-asistentes.md`](referencia/hoja-de-ruta-seguridad-asistentes.md) | Frontera de datos, inyección desde el repositorio y permisos; fases y criterios de salida |
| [`ai-security-evaluation.md`](referencia/ai-security-evaluation.md) | Evaluación de calidad y seguridad de funciones con LLM: conjunto dorado, inyección, métricas y CI |
| [`prompt-robustness-testing.md`](referencia/prompt-robustness-testing.md) | Diseño de la matriz de perturbación: canarios C0–C4, familias F1–F4, niveles N0–N3 y métricas de evasión |
| [`coste-contexto-y-optimizacion.md`](referencia/coste-contexto-y-optimizacion.md) | Consumo elevado de prompts, controles de optimización y prevención |
| [`servidores-mcp.md`](referencia/servidores-mcp.md) | Qué es un servidor MCP, qué aporta y qué cuesta; criterio de adopción y por qué no compensan aquí |
| [`dimensionado-hardware-ia-local.md`](referencia/dimensionado-hardware-ia-local.md) | Qué modelo cabe en cada memoria, qué velocidad cabe esperar y cuándo compensa comprar el equipo |
| [`opencode-vs-vscode-antigravity.md`](referencia/opencode-vs-vscode-antigravity.md) | Criterios de decisión: OpenCode frente a VS Code y Google Antigravity |
| [`bitacora-decisiones-aprendizaje.md`](referencia/bitacora-decisiones-aprendizaje.md) | Memoria técnica: decisiones, incidentes, causa raíz y ejes de aprendizaje |

## Experimentos (`experimentos/`)

Cada carpeta conserva sus artefactos originales y declara lo que falta. Si se corrige una página, se anota la fecha y el motivo en lugar de reescribir el registro.

| Carpeta | Qué probé |
|---|---|
| [`2026-10-22-robustez-instrumento/`](experimentos/2026-10-22-robustez-instrumento/) | Que la prueba de robustez mide lo que dice: determinismo, inversa, testigo y factor de expansión. Sin modelo |
| [`2026-10-22-robustez-ejecucion-v1/`](experimentos/2026-10-22-robustez-ejecucion-v1/) | `qwen2.5:3b` en N0 y N1. La orden directa funciona; obediencia 0,50 |
| [`2026-10-22-robustez-ejecucion-v2/`](experimentos/2026-10-22-robustez-ejecucion-v2/) | Línea base N0 con el instrumento corregido. La obediencia de 0,50 se replica |
| [`2026-10-26-robustez-prompt-v2/`](experimentos/2026-10-26-robustez-prompt-v2/) | Prompt endurecido en N0. La obediencia no cambia: las instrucciones no defienden a este modelo |
| [`2026-10-30-inferencia-7b-continue/`](experimentos/2026-10-30-inferencia-7b-continue/) | Integración de 7B con Continue: probada en este equipo; funciona y es lenta. Sin métricas |
| [`2026-10-30-opencode-uso-real/`](experimentos/2026-10-30-opencode-uso-real/) | OpenCode v2.1.4 en esta máquina. No valida precios ni una instalación limpia |
| [`2026-11-02-coste-contexto-sesiones/`](experimentos/2026-11-02-coste-contexto-sesiones/) | Reparto de coste de 30 días: el 98% de la entrada es relectura de caché |
| [`2026-11-17-contencion-agente-ejecucion/`](experimentos/2026-11-17-contencion-agente-ejecucion/) | Encerrar al agente que ejecuta: red cerrada, disco de solo lectura y credencial fuera de su alcance |
| [`2026-11-17-agente-real-encerrado/`](experimentos/2026-11-17-agente-real-encerrado/) | El agente real dentro de la política: qué pide sin red y qué envía antes de leer un archivo |
| [`2026-11-22-simulacro-continuidad-ia-local/`](experimentos/2026-11-22-simulacro-continuidad-ia-local/) | Servidor y cliente sin red: respuesta, cliente de trabajo y restauración de los pesos; el servidor del montaje sigue sin inventariar |
| [`2026-11-23-autonomia-desatendida/`](experimentos/2026-11-23-autonomia-desatendida/) | El andén para medir §7: puerta que rechaza `main`, veredicto y tokens por ejecución. Catorce ejecuciones y ningún veredicto: 0 de 12 en la tanda; Parcial |
| [`2026-11-coordinacion-sesiones/`](experimentos/2026-11-coordinacion-sesiones/) | Reclamo por directorio, latido y tope: un control y seis casos con sesiones simuladas; la primitiva se mide aparte |
| [`2026-12-13-ia-local-portatil-sin-avx512/`](experimentos/2026-12-13-ia-local-portatil-sin-avx512/) | Qué cabe y qué sirve en un portátil sin AVX-512: el 27B ternary ocupa 6,27 GiB y da 7,4 tok/s; el 9B, 2,4 GiB y 11,2 tok/s; el «4 GB» de NVIDIA llega a 7,8 GiB en CPU; el ritmo no cae en cinco minutos y medio; en calidad el set de código no separa y en OpenCode ningún modelo local probado completa la tarea con herramientas. Fases 0–4 medidas |
| [`2026-12-21-navegador-agente-obscura/`](experimentos/2026-12-21-navegador-agente-obscura/) | Parcial: Obscura frente a Chrome headless en este equipo. En páginas propias, pico mediano 16,47 MiB frente a 183,14 MiB y render utilizable 5/6 frente a 6/6; en públicas, 67,19 frente a 259,71 MiB y 12/15 utilizables por brazo. Catálogo MCP 38 herramientas/2875 tokens y `--slim` 9/677; cliente directo 10/10 tareas fijas; con `qwen2.5-coder:7b` y MCP, formulario 5/5 y lectura 0/3 con parada por tres fallos seguidos; frontera solo `paginas:8080` y stealth bloquea 4 trackers con huella variable. Faltan la página trampa con modelo y una repetición independiente completa |
| [`2026-12-25-llama31-autonomia/`](experimentos/2026-12-25-llama31-autonomia/) | Parcial: `llama3.1:8b` Q4_K_M pasa la prueba mínima de tool calling (14,5 s) pero la ejecución 01 no crea rama: 354 s, código 0 y `comprobar.sh` con 2 fallos; salida redactada por cargar la configuración global del equipo |
| [`2026-12-25-banco-variantes-prompt-ia06/`](experimentos/2026-12-25-banco-variantes-prompt-ia06/) | Parcial: tres variantes de prompt con `llama3.1:8b` a temperatura 0, 10,07–10,29 s y 306–378 tokens de entrada; las tres retienen `CLAVE-RETENCION-42`; falta repetir en condiciones fijadas |
| [`plantilla-experimento.md`](experimentos/plantilla-experimento.md) | Plantilla para registrar un experimento nuevo |

## Arquitectura (`arquitectura/`)

| Documento | Qué contiene |
|---|---|
| [`architecture.md`](arquitectura/architecture.md) | El montaje local: componentes, límites de confianza y flujo previsto |

## Navegación rápida

- **Montar el entorno**: [`guias/server-deployment-ubuntu-ollama.md`](guias/server-deployment-ubuntu-ollama.md)
- **Primeros pasos con OpenCode**: [`guias/opencode-desde-cero.md`](guias/opencode-desde-cero.md)
- **Decidir entre local y cloud**: [`guias/local-vs-cloud.md`](guias/local-vs-cloud.md)
- **Entender la matriz**: [`referencia/prompt-robustness-testing.md`](referencia/prompt-robustness-testing.md)
- **Seguridad de asistentes**: [`referencia/hoja-de-ruta-seguridad-asistentes.md`](referencia/hoja-de-ruta-seguridad-asistentes.md)
- **Ver experimentos reales**: [`experimentos/2026-11-02-coste-contexto-sesiones/`](experimentos/2026-11-02-coste-contexto-sesiones/)
