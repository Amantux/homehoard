// Picker rows that look the same cannot be told apart, so a user cannot choose
// between them. Rows that repeat a label and sublabel get their `detail` (such
// as "3 items"); rows that still look the same get a number, oldest first.
const look = (o) => [o.label, o.sublabel || ''].join('\n').toLowerCase()

function split(options, addition) {
  const groups = new Map()
  for (const o of options) groups.set(look(o), [...(groups.get(look(o)) || []), o])
  return options.map((o) => {
    const same = groups.get(look(o))
    if (same.length < 2) return o
    return { ...o, sublabel: [o.sublabel, addition(o, same)].filter(Boolean).join(' · ') }
  })
}

export function tellApart(options) {
  return split(split(options, (o) => o.detail), (o, same) => {
    const byAge = [...same].sort((a, b) => (a.createdAt || '').localeCompare(b.createdAt || ''))
    return `${byAge.indexOf(o) + 1} of ${same.length}, oldest first`
  })
}

export const itemCount = (n) => `${n || 0} item${n === 1 ? '' : 's'}`
