// The snooze state shared by the three attention lists (restock, checkouts,
// maintenance), so all of them read it the same way: a snooze silences its
// subject while the instant lies in the future; a past or missing value means
// the subject is back.
export function isSnoozed(until) {
  return Boolean(until && Date.parse(until) > Date.now())
}

// The calendar day (in the viewer's zone) of a snooze instant — the "until
// Dec 18" the rows and their toasts show.
export function snoozeUntilLabel(iso) {
  return new Date(iso).toLocaleDateString()
}