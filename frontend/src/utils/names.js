// "Drill, Ladder, Tent and 4 more": up to three names, then how many others there are.
// `total` is for a list that holds only the first part of what it counts.
export function someNames(names, total = names.length) {
  if (!names.length) return `${total} item${total === 1 ? '' : 's'}`
  const shown = names.slice(0, 3)
  const more = total - shown.length
  return shown.join(', ') + (more > 0 ? ` and ${more} more` : '')
}
