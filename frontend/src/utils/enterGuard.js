// Many fields act on `keyup.enter`. If Enter opens or closes a dialog, the key goes
// down on a button and comes up on the field that has the focus by then: a new sheet
// opened with an error, and "Keep editing" saved the record. So a keyup only counts
// where the key went down.
export function installEnterGuard(doc = document) {
  let downOn = null
  doc.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.repeat) downOn = e.target }, true)
  doc.addEventListener('keyup', (e) => {
    if (e.key !== 'Enter') return
    if (downOn && downOn !== e.target) e.stopPropagation()
    downOn = null
  }, true)
}
