// Helpers for turning the flat /locations list into a navigable site tree.
// Every location in the flat list carries its immediate `parent` ({id,name}),
// and the list is complete, so we can reconstruct full ancestry from it.

export function indexById(locations) {
  const byId = {}
  for (const loc of locations) byId[loc.id] = loc
  return byId
}

// Options for any place where a location is selected: the full path, because two
// homes can each have a Garage. Sorted by path, so children follow their parent.
export function locationOptions(locations) {
  const byId = indexById(locations)
  return locations
    .map((l) => ({ id: l.id, path: pathString(l, byId) }))
    .sort((a, b) => a.path.localeCompare(b.path))
}

// A bin in a plain <option>: names can repeat, so the location tells them apart.
export function binLabel(bin) {
  return bin.location ? `${bin.name} (${bin.location.name})` : bin.name
}

// Attach a `children` array to each node and return the roots (parent === null),
// each sorted by name. Non-destructive: works on shallow copies.
export function buildTree(locations) {
  const byId = {}
  for (const loc of locations) byId[loc.id] = { ...loc, children: [] }
  const roots = []
  for (const node of Object.values(byId)) {
    const parentId = node.parent?.id
    if (parentId && byId[parentId]) byId[parentId].children.push(node)
    else roots.push(node)
  }
  const sortRec = (nodes) => {
    nodes.sort((a, b) => a.name.localeCompare(b.name))
    nodes.forEach((n) => sortRec(n.children))
  }
  sortRec(roots)
  return roots
}

// Full "Site › Room › Shelf" path for a location, resolved through the flat map.
export function pathString(loc, byId, sep = ' › ') {
  const names = []
  const seen = new Set()
  let cur = loc
  while (cur && !seen.has(cur.id)) {
    seen.add(cur.id)
    names.unshift(cur.name)
    cur = cur.parent?.id ? byId[cur.parent.id] : null
  }
  return names.join(sep)
}
