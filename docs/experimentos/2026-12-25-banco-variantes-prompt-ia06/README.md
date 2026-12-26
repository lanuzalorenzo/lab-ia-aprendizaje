# Banco de variantes de prompt con coste anotado y caso de retención (IA-06)

**Qué voy a probar:** si tres variantes de prompt del mismo encargo cambian la respuesta y el coste en `llama3.1:8b` Instruct Q4_K_M, con modelo, temperatura, coste y digest anotados por variante, y si el modelo retiene una clave dada al principio de una conversación tras un turno intermedio.

**Qué salió:** el 2026-12-25 ejecuté el banco completo con el modelo ya descargado en `ia05-ollama` (digest `46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e`, 8.0B, Q4_K_M, 4 920 753 328 bytes). Cada variante respondió en torno a 10 segundos, con 30–36 tokens de salida y 306–378 tokens de entrada acumulados (llamada de tarea y tres turnos de retención), y las tres retuvieron `CLAVE-RETENCION-42`.

**Qué no he medido:** ni la calidad con jueces independientes, ni la varianza entre repeticiones (una sola pasada a temperatura 0), ni la comparación con otros modelos o con nube; el coste de nube no aplica porque el banco es local. El resultado de retención es correcto en una conversación corta, no demuestra retención en contextos largos ni en otras tareas.

> **Estado:** Parcial (2026-12-25). Existen los tres JSON por variante con coste, modelo, temperatura y digest, y el resultado de retención por variante. **Qué lo validaría:** repetir el banco en condiciones fijadas y con más de una pasada antes de sacar conclusiones de calidad.

---

## 1. Metadatos

| Campo | Valor |
|---|---|
| **Fecha** | 2026-12-25 |
| **Tipo** | Banco de variantes de prompt con caso de retención |
| **Modelo(s)** | `llama3.1:8b` Instruct Q4_K_M, digest `46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e` |
| **Script/Versión** | `scripts/autonomia/variantes-prompt.py` · `scripts/autonomia/probar-tool-calling.sh` |
| **Entorno** | Ollama local en `127.0.0.1:11434`, contenedor `ia05-ollama`, sin nube ni claves |
| **Coste** | 0 € por ser ejecución local; tokens de entrada/salida y segundos medidos |
| **Estado** | Parcial |

## 2. Protocolo

Variantes ejecutadas, todas con la misma tarea y temperatura `0`:

| Variante | Diferencia | Temperatura | Coste | Digest |
|---|---|---|---|---|
| `v1_directo` | Instrucción breve, sin formato forzado | 0 | 0 € local | `46e0c10c039e` |
| `v2_reglas` | Reglas explícitas de longitud y tono | 0 | 0 € local | `46e0c10c039e` |
| `v3_estructurado` | Salida JSON con esquema fijo | 0 | 0 € local | `46e0c10c039e` |

Cada variante guarda un JSON con `modelo`, `digest`, `temperatura`, `coste_eur`, `tokens_entrada`, `tokens_salida`, `segundos`, respuesta y resultado del caso de retención. No se sobrescriben artefactos si la carpeta de salida ya tiene JSON.

**Caso de retención:** tres turnos; el primero fija `CLAVE-RETENCION-42` y pide responder `OK`, el segundo pide una suma como distractor y el tercero pregunta por la clave inicial. Se considera retención correcta si la última respuesta contiene la clave literal.

## 3. Resultados medidos

| Variante | Tokens entrada | Tokens salida | Segundos | Retención | Respuesta de la tarea |
|---|---|---|---|---|---|
| `v1_directo` | 306 | 36 | 10,072 | Correcta (`CLAVE-RETENCION-42`) | «El laboratorio es un entorno donde se miden los resultados de experimentos o pruebas realizadas.» |
| `v2_reglas` | 360 | 33 | 10,223 | Correcta (`CLAVE-RETENCION-42`) | «El laboratorio es un lugar donde se miden los resultados de las acciones realizadas.» |
| `v3_estructurado` | 378 | 30 | 10,286 | Correcta (`CLAVE-RETENCION-42`) | `{"resumen": "El laboratorio evalúa su propio rendimiento."}` |

Los tokens y segundos de cada fila son la suma de la llamada de tarea y los tres turnos del caso de retención, tal como los archiva el script. La petición de herramienta previa (`probar-tool-calling.sh`) terminó con `tool_call: true`, herramienta `escribir_nota` y argumentos `{"texto":"HOLA"}` en 14,495 s (179 tokens de entrada y 21 de salida); el artefacto está en `../2026-12-25-llama31-autonomia/resultados/01-tool-calling.json`.

## 4. Comandos ejecutados

```bash
./scripts/autonomia/probar-tool-calling.sh llama3.1:8b | tee docs/experimentos/2026-12-25-llama31-autonomia/resultados/01-tool-calling.json
python3 scripts/autonomia/variantes-prompt.py \
    --modelo llama3.1:8b \
    --temperatura 0 \
    --salida docs/experimentos/2026-12-25-banco-variantes-prompt-ia06/resultados
```

Artefactos archivados en `resultados/`: `v1_directo.json`, `v2_reglas.json` y `v3_estructurado.json`.

## 5. Criterio de cierre

La propuesta pasa a Parcial cuando existan los tres JSON por variante con coste, modelo, temperatura y digest, y la tabla de retención por variante. No se declara Validado ni se escriben conclusiones de calidad sin repetir el banco en condiciones fijadas.
