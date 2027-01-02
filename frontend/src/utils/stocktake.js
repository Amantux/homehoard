// Words shared by the stocktake pages.
export const placeName = (p) => (p.path ? `${p.path} › ${p.name}` : p.name)
export const placeLink = (p) => (p.kind === 'bin' ? '/bins/' : '/locations/') + p.id
export const count = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`
export const dateTime = (v) => new Date(v).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })

// Quantities have 3 decimals; a float difference (0.3 − 0.1) can show more.
export function difference(change) {
  const d = Math.round((change.to - change.from) * 1000) / 1000
  return (d > 0 ? '+' : '−') + Math.abs(d)
}
