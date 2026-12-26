// A quantity that somebody typed in a count but did not save. It stays in this tab, by
// placement id, so it is still in its field after a visit to another page.
const prefix = (count) => `stocktake-draft:${count}:`

export function readDraft(count, holding) {
  try { return sessionStorage.getItem(prefix(count) + holding) } catch { return null }
}
export function writeDraft(count, holding, quantity) {
  try {
    if (quantity === null) sessionStorage.removeItem(prefix(count) + holding)
    else sessionStorage.setItem(prefix(count) + holding, quantity)
  } catch { /* no storage: the field works, and forgets */ }
}
