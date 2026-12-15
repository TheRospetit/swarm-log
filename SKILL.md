---
name: swarm-log
description: Live log and agent graph for a swarm (several Claude sessions working in parallel on one repo, with an orchestrator). Use when starting, running or closing a swarm batch, when the user says "swarm", "lote", "registro del swarm", "grafo de agentes", or asks to see or note what the parallel sessions are doing.
---

# Registro del swarm

Una página local (`http://127.0.0.1:8765`) con cinco vistas:
- **Notes:** hitos, decisiones, problemas y dudas de cada agente. El usuario comenta, cambia estados y pide cambios.
- **Agents:** el grafo de un orquestador (se elige arriba) con sus sesiones y subagentes. En naranja, los que esperan
  permiso o respuesta; «stopped: rate_limit» si se cortaron por el límite (lo dicen los hooks).
- **Radar:** archivos que han cambiado dos ramas a la vez (worktrees contra `origin/main`, con lo no confirmado), para
  ver un choque antes del merge.
- **Batch:** línea de tiempo de cada sesión (tramos con actividad) y una tabla de coste, tiempo y tokens por lote.
- **Ponytail:** el board de coste, si existe.

No gasta tokens: es un servidor local que lee archivos. Cuando algo pasa a `needs_user`, avisa con una notificación
de macOS.

Herramienta: `python3 ~/.claude/skills/swarm-log/app/log.py` (abajo, `LOG`). Los datos van fuera del repo, en
`~/<repo>-swarm/` (`log.jsonl` y `swarm.json`), según el repo de la carpeta actual; los worktrees comparten la del
checkout principal. `SWARM_DIR` lo cambia.

## El orquestador

1. **Arrancar la página** (una vez, en segundo plano), desde la carpeta del repo: `LOG serve`.
   Si el puerto está ocupado, ya hay uno en marcha: no lo dupliques.
2. **Registrar su sesión** al empezar el lote, con su id (el de las notas de sesión o del transcript):
   `LOG session add --name orquestador-<lote> --feature <lote> --title "Swarm <lote> (orquestador)" --id <session_id>`
3. **Las sesiones que lanza el orquestador salen solas** en el grafo (la app apunta en su transcript quién la lanzó).
   Para ponerles nombre, título y plan, **registrarlas** al lanzarlas. Si no se sabe su id, como en las sesiones de la app, se pone su
   carpeta: `LOG session add --name <feature> --feature <feature> --parent <id del orquestador> --title "…" --cwd <worktree> [--plan <plan.md>]`.
   Mismo `--name` sustituye la entrada. `LOG session list` las muestra. Con `--plan`, **el progreso sale de las casillas
   del plan** (`- [x] 1. **Tarea**`): los agentes no tienen que apuntarlo.
4. **Leer solo lo nuevo, en corto**: `LOG list --new <tu nombre> --brief` devuelve lo que ha cambiado desde tu última
   lectura, una línea por entrada (o «(nothing new)»). Así el registro no llena el contexto; el detalle de una entrada,
   en la página. Lo del usuario: `LOG list --new <tu nombre> --status needs_user`.
5. Al cerrar el lote, un hito: `LOG add --feature <lote> --type milestone --status resolved --agent <nombre> "…"`.

## Cada agente (va en su encargo)

- Hitos, decisiones, problemas y dudas:
  `LOG add --feature <f> --type {decision,problem,question,milestone,test,merge,comment,change_request} --status {open,needs_user,blocked,resolved} --agent <nombre> [-m tasks_done=3 -m tasks_total=9] "texto"`.
  **Apuntar poco:** decisiones, problemas, dudas y el cierre; no el progreso, que sale de las casillas del plan, ni
  «empiezo» o «termino», que lo dicen los hooks. Cada apunte es una orden de terminal que gasta tokens.
- Cerrar o comentar una entrada: `LOG update <id> --status resolved --agent <nombre> --note "…"`.
- Lo que tiene que decidir el usuario va con `--status needs_user` y **el agente sigue**; solo para si es crítico.
- En un swarm, este registro **sustituye a las notas de sesión**.

## Hooks

`app/hook.py` está registrado en `~/.claude/settings.json` para Notification, Stop, StopFailure, SessionEnd,
SubagentStart y SubagentStop. Escribe en `~/<repo>-swarm/events.jsonl` solo si esa carpeta existe (repos con swarm),
nunca bloquea y sale siempre con 0. Solo lo ven las sesiones arrancadas después de registrarlo. Tarda unos 0,2 s
por evento.

## Comprobar

`python3 ~/.claude/skills/swarm-log/app/test_log.py` (sin red, sin tocar los datos).
