// Two bins with one name in one place look the same in every list. That can be what
// the user wants, so the forms warn and do not refuse.
export function binTwin(bins, name, locationId, ownId = '') {
  const term = (name || '').trim().toLowerCase()
  if (!term) return null
  return bins.find((b) => b.id !== ownId && b.name.trim().toLowerCase() === term
    && (b.locationId || '') === (locationId || '')) || null
}

export function twinText(twin, place, button) {
  const where = twin.locationId ? `“${place}” already has a bin with the name “${twin.name}”`
    : `There is already a bin with the name “${twin.name}” without a location`
  return `${where}. Enter a different name, or select ${button}.`
}
