// The snooze state shared by the three attention lists (restock, checkouts,
// maintenance). A snooze is a calendar day — the day the row comes back on — so
// it is compared by day, never by instant: a row is quiet while that day is
// still ahead of today and back on the day itself (report_dates.is_snoozed on
// the server says the same).

const day = (v) => String(v).slice(0, 10)

// Today in the viewer's zone, as YYYY-MM-DD.
export function localToday(now = new Date()) {
  const p = (n) => String(n).padStart(2, '0')
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`
}

// The YYYY-MM-DD `n` days after the YYYY-MM-DD `iso`.
export function addDays(iso, n) {
  const [y, m, d] = iso.split('-').map(Number)
  return localToday(new Date(y, m - 1, d + n))
}

export function isSnoozed(until, today = localToday()) {
  return Boolean(until) && day(until) > today
}
