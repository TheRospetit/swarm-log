import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Summary } from '../types'

const URL = 'http://127.0.0.1:8765'
const summary = atom({ plugin: 'log-control', key: 'summary' } as const, {})

const tool = async ($: EngineInterface) =>
  `${(await $.env.get('CLAUDE_CONFIG_DIR')) ?? `${await $.env.get('HOME')}/.claude`}/skills/swarm-log/app/log.py`

// `log.py summary` from the session's folder: {} where the repo has no open batch, so the band shows only the Log button.
// A failed or slow run keeps the last numbers, so the band does not blink.
async function refresh($: EngineInterface) {
  const out = await $.process.run(['python3', await tool($), 'summary'], { timeoutMs: 10000 }).catch(() => undefined)
  if (out?.exitCode !== 0) return
  try {
    const next: Summary = JSON.parse(out.stdout)
    await update($, summary, () => next)
  } catch { /* keep the last numbers */ }
}

// Opens the page, starting the server first if nothing answers on the port.
// shortcut: a server already on 8765 from another repo is opened as is; pass --port per repo if that happens.
async function openPage($: EngineInterface) {
  const up = await $.process.run(['curl', '-s', '-o', '/dev/null', '-m', '1', `${URL}/api/log`]).catch(() => undefined)
  if (up?.exitCode !== 0) {
    await $.process.run(['sh', '-c', `nohup python3 "${await tool($)}" serve >/dev/null 2>&1 &`])
    await $.clock.sleep(600)
  }
  await $.process.run(['open', URL])
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await refresh($)
    // Every 15 s where there is a swarm log; every 2 min where there is none, to notice one being started.
    let tick = 0
    $.clock.every(15000, async () => {
      tick += 1
      if ((await read($, summary)).project || tick % 8 === 0) await refresh($)
    })
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    void refresh($)
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const s = await read($, summary)
    if (e.props.hasSurvey) return next(e)
    const below = await next(e).catch(() => undefined)
    const { Box, Text, Button } = $.ui.resolve(e)
    const alert = (s.waiting ?? 0) + (s.needs_user ?? 0) > 0
    const width = e.surface === 'terminal' ? e.props.bodyColumns : undefined
    const open = () => openPage($).catch(() => $.ui.toast('log control: could not open the page'))

    const mine = (
      <Box flexDirection="row" alignItems="center" gap={2} width={width}>
        {/* A plain Button, as ponytail's level, so the led gets the same padding on graphical surfaces. */}
        <Button key="name" plain onPress={open}>
          <Text color={alert ? 'warning' : (s.working ?? 0) > 0 ? 'success' : 'inactive'}>●</Text> log control
        </Button>
        <Text dimColor>{s.project ? `${s.batch} · ${s.sessions} sessions` : 'no open batch'}</Text>
        {(s.working ?? 0) > 0 && <Text color="success">{s.working} working</Text>}
        {(s.waiting ?? 0) > 0 && <Text color="warning">⏸ {s.waiting} waiting</Text>}
        {(s.needs_user ?? 0) > 0 && <Text color="warning">{s.needs_user} need you</Text>}
        {(s.conflicts ?? 0) > 0 && <Text color="error">⚠ {s.conflicts} {s.conflicts === 1 ? 'conflict' : 'conflicts'}</Text>}
        {(s.total ?? 0) > 0 && <Text>tasks {s.done}/{s.total}</Text>}
        {(s.cost ?? 0) > 0 && <Text>${(s.cost ?? 0).toFixed(2)}</Text>}
        <Box flexGrow={1} />
        <Button key="open" plain label="Log" onPress={open} />
      </Box>
    )
    return below ? <Box flexDirection="column">{mine}{below}</Box> : mine
  })
}
