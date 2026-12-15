export type Summary = {
  project?: string
  batch?: string
  sessions?: number
  working?: number
  waiting?: number
  needs_user?: number
  open?: number
  conflicts?: number
  cost?: number
  done?: number
  total?: number
}

declare module 'claude-code' {
  interface PluginState {
    'log-control': { summary: Summary }
  }
}
