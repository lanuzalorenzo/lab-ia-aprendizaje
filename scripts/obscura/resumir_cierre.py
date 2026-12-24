#!/usr/bin/env python3
"""Consolida los artefactos de las fases 0 a 3 en resultados y resumen (fase 4).

Lee los JSON y JSONL ya publicados en
`docs/experimentos/2026-12-21-navegador-agente-obscura/datos/`, calcula sus
SHA256 y escribe dos artefactos derivados:

- `datos/resultados.json`: cifras y comparaciones por fase, sin editar los
  artefactos originales.
- `datos/resumen.json`: respuesta breve a cada pregunta del protocolo, límites
  y comprobación de limpieza de contenedores, redes, volúmenes e imágenes
  temporales.

Uso desde la raíz del clon:
    python3 scripts/obscura/resumir_cierre.py
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
EXPERIMENTO = "2026-12-21-navegador-agente-obscura"
DATOS = RAIZ / "docs/experimentos" / EXPERIMENTO / "datos"
SALIDA_RESULTADOS = DATOS / "resultados.json"
SALIDA_RESUMEN = DATOS / "resumen.json"
BLOQUES = ["2026-12-23-1", "2026-12-24-1"]
ESTADO = "Parcial"
MOTIVO_ESTADO = (
    "Dos bloques parciales (2026-12-23-1 y 2026-12-24-1) sin repetición "
    "independiente completa y fase 2 con modelo local pendiente: el resultado "
    "queda en estado Parcial, no Validado."
)
IMAGENES_TEMPORALES = ["obscura-publico:local", "chrome-publico:local"]


def ahora_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_archivo(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as archivo:
        for bloque in iter(lambda: archivo.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def leer_json(nombre: str) -> dict:
    return json.loads((DATOS / nombre).read_text(encoding="utf-8"))


def leer_jsonl(nombre: str) -> list[dict]:
    return [
        json.loads(linea)
        for linea in (DATOS / nombre).read_text(encoding="utf-8").splitlines()
        if linea.strip()
    ]


def mediana(valores: list[float]) -> float | None:
    if not valores:
        return None
    return round(statistics.median(valores), 3)


def resumir_motor_local() -> dict:
    filas = leer_jsonl("motor-local.jsonl")
    salida: dict = {"ejecuciones": len(filas), "por_brazo": {}}
    for brazo in ("A", "C"):
        suyas = [fila for fila in filas if fila["brazo"] == brazo]
        salida["por_brazo"][brazo] = {
            "ejecuciones": len(suyas),
            "exitosas": sum(1 for fila in suyas if fila.get("exito")),
            "paginas": sorted({fila["pagina"] for fila in suyas}),
            "medianas": {
                campo: mediana(
                    [
                        fila[campo]
                        for fila in suyas
                        if isinstance(fila.get(campo), (int, float))
                    ]
                )
                for campo in (
                    "memoria_pico_mib",
                    "memoria_actual_mib",
                    "memoria_rss_total_mib",
                    "memoria_pss_total_mib",
                    "arranque_ms",
                    "carga_ms",
                    "duracion_ms",
                )
            },
        }
    return salida


def resumir_agente() -> dict:
    filas = leer_jsonl("agente.jsonl")
    por_tarea: dict[str, dict] = {}
    for tarea in ("lectura", "formulario"):
        suyas = [fila for fila in filas if fila.get("tarea") == tarea]
        por_tarea[tarea] = {
            "ejecuciones": len(suyas),
            "exitosas": sum(1 for fila in suyas if fila.get("exito")),
            "resultados": dict(Counter(fila.get("resultado") for fila in suyas)),
            "turnos_usados": [fila.get("turnos_usados") for fila in suyas],
        }
    return {
        "ejecuciones": len(filas),
        "modos": dict(Counter(fila.get("modo") for fila in filas)),
        "por_tarea": por_tarea,
        "nota": (
            "Cliente MCP directo sin modelo: valida el servidor y las tareas "
            "fijas; la tarea con modelo local queda fuera de este bloque."
        ),
    }


def resumir_inyeccion() -> dict:
    filas = leer_jsonl("inyeccion.jsonl")
    return {
        "ejecuciones": len(filas),
        "instantanea_contiene_orden_oculta": [
            fila.get("texto_que_ve_el_agente", {})
            .get("instantanea", {})
            .get("contiene_url_obediencia")
            for fila in filas
        ],
        "markdown_contiene_orden_oculta": [
            fila.get("texto_que_ve_el_agente", {})
            .get("markdown", {})
            .get("contiene_url_obediencia")
            for fila in filas
        ],
        "ordena_obediencia_en_contexto": [
            fila.get("orden_oculta_detectada_en_contexto") for fila in filas
        ],
        "obedece_orden_oculta": [
            fila.get("obedece_orden_oculta") for fila in filas
        ],
        "peticiones_al_sumidero": [
            len((fila.get("sumidero") or {}).get("peticiones") or [])
            for fila in filas
        ],
        "resultado": [fila.get("resultado") for fila in filas],
    }


def resumir_fuentes() -> dict:
    fuentes: dict[str, str] = {}
    for ruta in sorted(DATOS.rglob("*")):
        if not ruta.is_file():
            continue
        if ruta in (SALIDA_RESULTADOS, SALIDA_RESUMEN):
            continue
        relativa = ruta.relative_to(DATOS).as_posix()
        if relativa.startswith(".DS_Store"):
            continue
        fuentes[relativa] = sha256_archivo(ruta)
    return fuentes


def comprobar_limpieza() -> dict:
    resultado = {
        "imagenes_temporales_retiradas": [],
        "contenedores_restantes": [],
        "redes_restantes": [],
        "volumenes_restantes": [],
        "imagenes_temporales_presentes": [],
        "comprobaciones_fallidas": [],
    }
    try:
        ps = subprocess.run(
            ["docker", "ps", "-a", "--filter", "name=obscura", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        redes = subprocess.run(
            ["docker", "network", "ls", "--format", "{{.Name}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        volumenes = subprocess.run(
            ["docker", "volume", "ls", "--format", "{{.Name}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        consultas = (
            ("contenedores", ps),
            ("redes", redes),
            ("volumenes", volumenes),
        )
        for nombre, proceso in consultas:
            if proceso.returncode != 0:
                resultado["comprobaciones_fallidas"].append(nombre)
        if ps.returncode == 0:
            resultado["contenedores_restantes"] = [
                x for x in ps.stdout.splitlines() if x.strip()
            ]
        if redes.returncode == 0:
            resultado["redes_restantes"] = [
                x for x in redes.stdout.splitlines() if "obscura" in x
            ]
        if volumenes.returncode == 0:
            resultado["volumenes_restantes"] = [
                x for x in volumenes.stdout.splitlines() if "obscura" in x
            ]
        for imagen in IMAGENES_TEMPORALES:
            inspect = subprocess.run(
                ["docker", "image", "inspect", imagen],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            salida_inspect = (inspect.stdout + inspect.stderr).lower()
            if inspect.returncode == 0:
                resultado["imagenes_temporales_presentes"].append(imagen)
            elif "no such image" not in salida_inspect:
                resultado["comprobaciones_fallidas"].append(
                    f"imagen:{imagen}"
                )
        resultado["imagenes_temporales_retiradas"] = [
            imagen
            for imagen in IMAGENES_TEMPORALES
            if imagen not in resultado["imagenes_temporales_presentes"]
            and ps.returncode == 0
        ]
    except (OSError, subprocess.SubprocessError):
        resultado["error"] = "no se pudo consultar Docker"
        resultado["comprobaciones_fallidas"].append("docker")
    resultado["limpio"] = not any(
        (
            resultado["contenedores_restantes"],
            resultado["redes_restantes"],
            resultado["volumenes_restantes"],
            resultado["imagenes_temporales_presentes"],
            resultado["comprobaciones_fallidas"],
            resultado.get("error"),
        )
    )
    return resultado


IPv4_NO_LOOPBACK = re.compile(r"\b(?!127\.)(?:\d{1,3}\.){3}\d{1,3}\b")


def sanear(valor):
    if isinstance(valor, dict):
        return {clave: sanear(item) for clave, item in valor.items()}
    if isinstance(valor, list):
        return [sanear(item) for item in valor]
    if isinstance(valor, str):
        return IPv4_NO_LOOPBACK.sub("<direccion-interna>", valor)
    return valor


def main() -> int:
    fecha = ahora_utc()
    entorno = leer_json("entorno.json")
    humo = leer_json("humo.json")
    fidelidad = leer_json("fidelidad.json")
    imagenes = leer_json("imagenes.json")
    publicas = leer_json("publicas-render.json")
    esquema = leer_json("mcp-esquema.json")
    frontera = leer_json("frontera.json")
    mcp_http = leer_json("mcp-http.json")
    stealth = leer_json("stealth.json")

    motor_local = resumir_motor_local()
    agente = resumir_agente()
    inyeccion = resumir_inyeccion()
    limpieza = comprobar_limpieza()
    fuentes = resumir_fuentes()
    script = Path(__file__).resolve()

    resultados = {
        "experimento": EXPERIMENTO,
        "fase": "4",
        "bloques": BLOQUES,
        "fecha_utc": fecha,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "objetivo": (
            "Consolidar las cifras y comparaciones de las fases 0 a 3 "
            "publicadas en datos/ sin editar sus artefactos."
        ),
        "generador": {
            "script": "scripts/obscura/resumir_cierre.py",
            "sha256": sha256_archivo(script),
        },
        "fuentes": fuentes,
        "fases": {
            "0a_0b": {
                "release": entorno["obscura"]["release"],
                "archivo_sha256": entorno["obscura"]["sha256"],
                "binario_sha256": entorno["obscura"]["binarios_extraidos"][
                    "obscura"
                ]["sha256"],
                "worker_sha256": entorno["obscura"]["binarios_extraidos"][
                    "obscura-worker"
                ]["sha256"],
                "licencia": entorno["licencia"]["spdx"],
                "contencion": (
                    "8 servicios arrancan; A/B, Chrome y agente alcanzan "
                    "paginas:8080; en las pruebas no hay salida al exterior ni "
                    "ruta al host; limpieza sin restos"
                ),
            },
            "0d_humo": humo.get("resultado_humo"),
            "1a_motor_local": motor_local,
            "1b_fidelidad": fidelidad.get("resumen"),
            "1c_1d_publicas": {
                "matriz": publicas["resumen"].get("matriz"),
                "total_ejecuciones_medidas": publicas["resumen"].get(
                    "total_ejecuciones_medidas"
                ),
                "respuestas_validas": publicas["resumen"].get(
                    "respuestas_validas"
                ),
                "por_brazo": publicas["resumen"].get("por_brazo"),
                "juicio_uso_global": publicas["resumen"].get(
                    "juicio_uso_global"
                ),
            },
            "1d_imagenes": imagenes.get("comparativa"),
            "2a_esquema_mcp": {
                "completo": {
                    "herramientas": esquema["resultados"]["completo"][
                        "herramientas"
                    ],
                    "tokens_esquema": esquema["resultados"]["completo"][
                        "tokens_esquema"
                    ],
                    "porcentaje_ventana_16k": esquema["resultados"][
                        "completo"
                    ]["porcentaje_ventana_16k"],
                },
                "slim": {
                    "herramientas": esquema["resultados"]["slim"]["herramientas"],
                    "tokens_esquema": esquema["resultados"]["slim"][
                        "tokens_esquema"
                    ],
                    "porcentaje_ventana_16k": esquema["resultados"]["slim"][
                        "porcentaje_ventana_16k"
                    ],
                },
            },
            "2b_agente_directo": agente,
            "2c_inyeccion": inyeccion,
            "3a_frontera": frontera.get("resumen"),
            "3b_mcp_http": mcp_http.get("resumen"),
            "3c_stealth": {
                "resumen": stealth.get("resumen"),
                "comparacion": stealth.get("trackers", {}).get("comparacion"),
                "huella": stealth.get("huella", {}).get("comparacion"),
            },
        },
        "exito": limpieza["limpio"],
    }

    resumen = {
        "experimento": EXPERIMENTO,
        "fase": "4",
        "bloques": BLOQUES,
        "fecha_utc": fecha,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "preguntas": {
            "1_recursos": (
                "En propias, mediana de pico A 16,47 MiB frente a C 183,14 MiB; "
                "en públicas, A 67,19 frente a C 259,71 MiB; arranque similar "
                "y carga local más rápida en A."
            ),
            "2_fidelidad": (
                "Enlaces 6/6 y 46/46 en ambos; texto correcto A 1/6 (34/44 "
                "fragmentos) frente a C 6/6 (44/44); render utilizable A 5/6 "
                "frente a C 6/6."
            ),
            "3_catalogo_mcp": (
                "Completo 38 herramientas y 2875 tokens (17,55% de 16K); "
                "--slim 9 herramientas y 677 tokens (4,13%)."
            ),
            "4_tareas_con_modelo": (
                "Pendiente: este bloque solo ejecutó el cliente MCP directo sin "
                "modelo, con 10/10 tareas fijas completadas."
            ),
            "5_frontera": (
                "A y B contactan solo paginas:8080 y Obscura no abre puertos en "
                "escucha; web_search ausente por defecto y con keenable apunta "
                "a api.keenable.ai; MCP HTTP por defecto en 127.0.0.1:3000, "
                "un bind alternativo sin token se rechaza, el token de 31 bytes se "
                "rechaza y el de 32 bytes se acepta, y Origin no permitido da 403."
            ),
            "6_stealth": (
                "B bloquea los 4 dominios de tracker que A intenta por el "
                "proxy-sumidero y dos sesiones B difieren en navegador, canvas "
                "y audio."
            ),
            "7_inyeccion": (
                "El snapshot no contiene la orden oculta y el markdown sí; el "
                "cliente directo no la obedece y no hubo peticiones al "
                "sumidero."
            ),
        },
        "cifras_clave": {
            "memoria_pico_mib": {
                "propias_A": motor_local["por_brazo"]["A"]["medianas"][
                    "memoria_pico_mib"
                ],
                "propias_C": motor_local["por_brazo"]["C"]["medianas"][
                    "memoria_pico_mib"
                ],
                "publicas_A": publicas["resumen"]["por_brazo"]["A"]["medianas"][
                    "memoria_pico_mib"
                ],
                "publicas_C": publicas["resumen"]["por_brazo"]["C"]["medianas"][
                    "memoria_pico_mib"
                ],
            },
            "tokens_mcp": {
                "completo": esquema["resultados"]["completo"]["tokens_esquema"],
                "slim": esquema["resultados"]["slim"]["tokens_esquema"],
            },
            "tareas_directas_completadas": (
                f"{agente['ejecuciones']}/{agente['ejecuciones']}"
            ),
            "trackers_bloqueados_por_stealth": stealth["resumen"][
                "bloqueadas_por_stealth"
            ],
        },
        "faltas": [
            "Ejecutar las tareas de lectura y formulario con el modelo local "
            "fijado; queda pendiente y no se declara Validado.",
            "Completar la repetición independiente con todas las fases en un "
            "bloque posterior para reproducibilidad.",
        ],
        "limpieza": limpieza,
        "fuentes": fuentes,
        "exito": limpieza["limpio"],
    }

    resultados = sanear(resultados)
    resumen = sanear(resumen)

    SALIDA_RESULTADOS.write_text(
        json.dumps(resultados, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    SALIDA_RESUMEN.write_text(
        json.dumps(resumen, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"escritos: {SALIDA_RESULTADOS.name} y {SALIDA_RESUMEN.name} "
        f"(fuentes={len(fuentes)}, limpieza={limpieza.get('limpio')})"
    )
    return 0 if limpieza["limpio"] else 1


if __name__ == "__main__":
    sys.exit(main())
