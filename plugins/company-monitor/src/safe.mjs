// Only primitive, bounded display fields cross the worker/panel boundary.
export function label(value, limit = 84) {
  if (typeof value !== 'string') return ''
  return value.replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/gu, ' ')
    .replace(/(?:https?:\/\/|file:\/\/|~?\/(?:Users|Volumes|home|private|var|tmp|root|etc|opt)\/|[a-z]:[\\/])\S+/gi, '［路径］')
    .replace(/(?:bearer\s+|(?:secret|token|password|api[_-]?key)\s*[:=]\s*|gh[pousr]_|sk-|github_pat_)\S+/gi, '［已隐藏］')
    .replace(/\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b/gi, '［邮箱］')
    .replace(/\s+/g, ' ').trim().slice(0, limit)
}

export function ref(v) {
  return typeof v === 'string' && /^[\w][\w.:/-]{0,159}$/.test(v) ? v : ''
}

export function time(v) {
  const n = typeof v === 'number' ? v : Date.parse(v)
  return Number.isFinite(n) && n > 0 && n < 8640000000000000 ? n : 0
}

export function requireData(ok) {
  if (!ok) throw new Error('invalid_data')
}

export function local(row) {
  return !row.server && (!row.hostId || row.hostId === 'local')
}
