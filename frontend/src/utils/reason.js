// Shared formatter for structured per-row reasons.
//
// Backend rows may carry an optional `reason`: {rule: str, params: {...}} —
// a rule key plus the validated numbers/dates the row's own filter actually
// compared (backend/app/services/reasons.py owns the shapes; this module
// only phrases them). Reasons are additive: a row without one renders
// exactly as before, and a reason we cannot phrase degrades to null (render
// nothing) — or, for a rule this frontend does not know yet, to the rule key
// itself. Nothing here throws: malformed input is data, not a crash.
//
// Dates are ISO calendar strings (YYYY-MM-DD, the payload convention
// everywhere); "today" is the viewer's local day, mirroring the backend's
// habit of comparing calendar dates against the household's local day.

// Canonical rule order — mirrors backend reasons.RULES, so headers list
// rules the same way everywhere, whatever order rows arrive in.
const RULES = [
  'below_minimum',
  'warranty_expiring_soon',
  'warranty_expired',
  'overdue_checkout',
  'maintenance_overdue',
  'item_expiring_soon',
  'item_expired',
]

const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})/

// Parse a payload calendar date as a LOCAL date — same reasoning as
// format.js shortDate: date-only fields arrive as UTC midnight, and
// formatting that instant in the viewer's zone shows the previous day west
// of UTC. Returns null for anything that is not a real calendar date.
function localDay(value) {
  if (typeof value !== 'string') return null
  const m = ISO_DAY.exec(value)
  if (!m) return null
  const d = new Date(+m[1], +m[2] - 1, +m[3])
  // Reject overflowed dates: Date rolls 2026-02-30 over to March 2.
  if (d.getFullYear() !== +m[1] || d.getMonth() !== +m[2] - 1 || d.getDate() !== +m[3]) return null
  return d
}

// Whole calendar days from the viewer's today to `value` (negative = past).
// Rounded because a DST boundary makes the millisecond span 23 or 25 hours.
function daysFromToday(value) {
  const d = localDay(value)
  if (!d) return null
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.round((d.getTime() - today.getTime()) / 86400000)
}

function isNumber(v) {
  return typeof v === 'number' && Number.isFinite(v)
}

function isPositiveInt(v) {
  return Number.isInteger(v) && v >= 1
}

function dayWord(n) {
  return `${n} day${n === 1 ? '' : 's'}`
}

// Shared phrasing for the due-date rules (overdue_checkout,
// maintenance_overdue): computed from the row's own date, so the sentence
// is true when it renders, not just when the row was built. But the server
// flagged the row overdue in the HOUSEHOLD's zone, which can be a day ahead of
// the viewer's (standalone Docker on UTC, a travelling viewer): when the
// viewer's clock says "not yet" and the row carries the server's day count,
// that count wins, so the sentence never contradicts the row's own flag.
function duePhrase(diff, daysOverdue) {
  if (diff < 0) return `Overdue by ${dayWord(-diff)}`
  if (isPositiveInt(daysOverdue)) return `Overdue by ${dayWord(daysOverdue)}`
  if (diff === 0) return 'Due today'
  return `Due in ${dayWord(diff)}`
}

// Shared phrasing for an item's own expiry date (item_expiring_soon /
// item_expired — food, medicine; not its warranty). Same conventions as the
// warranty and due-date rules: the sentence comes from the row's own date, so
// it is true when it renders; but a row the server flagged expired in a
// household zone ahead of the viewer's (the viewer's clock says "today" or
// later) carries the server's day count, and that count wins, so the sentence
// never contradicts the row's own flag.
function expiredPhrase(diff, daysExpired) {
  if (diff < 0) return `Expired ${dayWord(-diff)} ago`
  if (diff === 0) return isPositiveInt(daysExpired) ? `Expired ${dayWord(daysExpired)} ago` : 'Has expired'
  // Not expected from the backend (it flags expiry only once past), but
  // phrase the date honestly if it ever happens — as warranty_expired does.
  return `Expires in ${dayWord(diff)}`
}

// One plain-language sentence for a row's reason, or null when there is
// nothing renderable.
//
// `row` is part of the shared contract (callers have it at hand), but no
// current rule needs it: the backend makes params self-contained — every
// number and date a rule phrases from travels in params.
//
// Degradation, never a crash:
//  - missing / malformed reason (not an object, no rule string) -> null
//  - known rule with missing or invalid params -> null
//  - unknown rule -> the rule key itself (better than silence for a rule
//    this frontend has not learned yet)
export function formatReason(reason, _row) {
  if (!reason || typeof reason !== 'object' || typeof reason.rule !== 'string' || !reason.rule) return null
  const params = reason.params && typeof reason.params === 'object' ? reason.params : null
  if (!params) {
    // An unknown rule needs no params to be named; a known rule without
    // them cannot be phrased.
    return RULES.includes(reason.rule) ? null : reason.rule
  }
  switch (reason.rule) {
    case 'below_minimum':
      // Inclusive filter (restock.py: on_hand <= threshold): at the minimum
      // still counts as low, hence "At or below".
      if (!isNumber(params.min) || !isNumber(params.current)) return null
      return `At or below the restock minimum (${params.current} on hand, minimum ${params.min})`
    case 'warranty_expiring_soon': {
      if (!isPositiveInt(params.days)) return null
      const diff = daysFromToday(params.expires)
      if (diff === null) return null
      if (diff < 0) {
        // The soon-window admitted this row when it was built, but the date
        // has passed since (rows outlive their build day): phrase the expiry
        // truthfully instead of "in -3 days".
        return `Warranty expired ${dayWord(-diff)} ago`
      }
      if (diff === 0) return `Warranty expires today (within ${params.days}-day window)`
      // Further out than its own window can only come from clock or data
      // skew; the window clause would contradict the number, so drop it.
      const window = diff <= params.days ? ` (within ${params.days}-day window)` : ''
      return `Warranty expires in ${dayWord(diff)}${window}`
    }
    case 'warranty_expired': {
      const diff = daysFromToday(params.expires)
      if (diff === null) return null
      if (diff < 0) return `Warranty expired ${dayWord(-diff)} ago`
      // The expiry day itself is not expired (report_dates.is_past_due), so a
      // row the server flagged on what is still that day here was flagged in
      // a household zone ahead of the viewer's: say it has expired, no count.
      if (diff === 0) return 'Warranty has expired'
      // Not expected from the backend (it flags expiry only once past), but
      // phrase the date honestly if it ever happens.
      return `Warranty expires in ${dayWord(diff)}`
    }
    case 'overdue_checkout': {
      const diff = daysFromToday(params.due)
      if (diff !== null) return duePhrase(diff, params.daysOverdue)
      // No usable due date: the row's own day count still phrases it.
      if (isPositiveInt(params.daysOverdue)) return `Overdue by ${dayWord(params.daysOverdue)}`
      return null
    }
    case 'maintenance_overdue': {
      const diff = daysFromToday(params.scheduled)
      if (diff !== null) return duePhrase(diff, params.daysOverdue)
      if (isPositiveInt(params.daysOverdue)) return `Overdue by ${dayWord(params.daysOverdue)}`
      return null
    }
    case 'item_expiring_soon': {
      if (!isPositiveInt(params.days)) return null
      const diff = daysFromToday(params.expires)
      if (diff === null) return null
      // Admitted by the window when built, past since (rows outlive their
      // build day): say so, never "in -3 days".
      if (diff < 0) return expiredPhrase(diff)
      if (diff === 0) return `Expires today (within ${params.days}-day window)`
      const window = diff <= params.days ? ` (within ${params.days}-day window)` : ''
      return `Expires in ${dayWord(diff)}${window}`
    }
    case 'item_expired': {
      const diff = daysFromToday(params.expires)
      if (diff !== null) return expiredPhrase(diff, params.daysExpired)
      // No usable date: the row's own day count still phrases it.
      if (isPositiveInt(params.daysExpired)) return `Expired ${dayWord(params.daysExpired)} ago`
      return null
    }
    default:
      return reason.rule
  }
}

// Header line for one known rule. Numbers come from the rows' own params
// (each source ships its own window — digest 30, HA summary 90, report 60),
// never hardcoded, so the header can never describe a window the rows do
// not use.
function headerPhrase(rule, rows) {
  switch (rule) {
    case 'below_minimum':
      return 'items at or below their restock minimum'
    case 'warranty_expiring_soon': {
      for (const row of rows) {
        const days = row && row.reason && row.reason.params && row.reason.params.days
        if (isPositiveInt(days)) return `warranties expiring within ${days}-day window`
      }
      // No row carries a usable window: name the rule without a number.
      return 'warranties expiring soon'
    }
    case 'warranty_expired':
      return 'warranties already expired'
    case 'overdue_checkout':
      return 'checkouts past their due date'
    case 'maintenance_overdue':
      return 'maintenance past its scheduled date'
    case 'item_expiring_soon': {
      for (const row of rows) {
        const days = row && row.reason && row.reason.params && row.reason.params.days
        if (isPositiveInt(days)) return `items expiring within ${days}-day window`
      }
      return 'items expiring soon'
    }
    case 'item_expired':
      return 'items past their expiry date'
    default:
      return null
  }
}

// The one-line "What counts here" header for a set of rows: composed from
// the distinct rule keys the rows actually carry, in canonical order, with
// numbers pulled from the rows' params. Null when no row carries a reason,
// so the view renders no header.
export function headerFor(rows) {
  if (!Array.isArray(rows)) return null
  const parts = RULES
    .filter((rule) => rows.some((row) => row && row.reason && row.reason.rule === rule))
    .map((rule) => headerPhrase(rule, rows))
  // Rules this frontend does not know yet still count: name them the way
  // formatReason does (the key itself) so header and rows agree.
  const named = new Set(parts)
  for (const row of rows) {
    const rule = row && row.reason && row.reason.rule
    if (typeof rule === 'string' && rule && !RULES.includes(rule) && !named.has(rule)) {
      named.add(rule)
      parts.push(rule)
    }
  }
  if (!parts.length) return null
  return `What counts here: ${parts.join('; ')}.`
}