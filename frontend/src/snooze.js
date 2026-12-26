// Once-per-browser resurface announcements.
//
// The server owns WHICH items are snoozed (household-local-day filtering
// hides future-dated items from the default list and search). This module
// only decides WHEN this browser has already told the user about a
// resurfacing, so each return is announced exactly once per browser and the
// announcement re-arms when the item is snoozed again.
import { RESURFACED_ANNOUNCED } from './storageKeys'

// Browser-local today as YYYY-MM-DD. Compared as strings against the date
// part of resurfaceDate; a zone disagreement near midnight only shifts the
// announcement by a day, which is acceptable — the server owns list
// filtering, this only decides the announcement.
export function todayLocal(d = new Date()) {
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// An item has resurfaced when it carries a resurface date that has arrived:
// non-null, and its calendar date is today or earlier. A null date is never
// snoozed and so never announces.
export function isResurfaced(item, today = todayLocal()) {
  return !!item?.resurfaceDate && item.resurfaceDate.slice(0, 10) <= today
}

// Storage can throw (private mode, blocked site data) and the stored value
// can be corrupt; either way the announced set degrades to "nothing known".
// That can only ever cause one extra announcement, never a lost feature.
function readAnnounced() {
  try {
    const raw = localStorage.getItem(RESURFACED_ANNOUNCED)
    const parsed = raw ? JSON.parse(raw) : []
    return new Set(Array.isArray(parsed) ? parsed : [])
  } catch {
    return new Set()
  }
}

function writeAnnounced(set) {
  try {
    localStorage.setItem(RESURFACED_ANNOUNCED, JSON.stringify([...set]))
  } catch {
    // ignore: storage unavailable — the announcement still happens this load
  }
}

// Announce every loaded item that has resurfaced and that this browser has
// not announced yet: one info toast per item carrying a View action, then
// the id is recorded so later loads stay silent. `toast` and `navigate` are
// injected so the module stays framework-light and unit-testable.
export function announceResurfaced(items, { toast, navigate }, today = todayLocal()) {
  const announced = readAnnounced()
  let changed = false
  for (const item of items) {
    if (!isResurfaced(item, today) || announced.has(item.id)) continue
    toast(`${item.name} resurfaced`, 'info', {
      action: { label: 'View', run: () => navigate(item.id) },
    })
    announced.add(item.id)
    changed = true
  }
  if (changed) writeAnnounced(announced)
}

// Re-arm: an item saved with a non-null resurface date — snoozed again, even
// to a date already in the past — will announce again when that date comes.
// Clearing to null needs no re-arm: a null date never announces.
export function rearmResurface(itemId) {
  const announced = readAnnounced()
  if (!announced.has(itemId)) return
  announced.delete(itemId)
  writeAnnounced(announced)
}