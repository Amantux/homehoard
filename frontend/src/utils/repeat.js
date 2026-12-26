const MAX_MONTHS = 1200 // 100 years: a later date is no use, and the server cannot store every one

// Why "Repeat every N months" cannot be saved, or ''. Empty means that the task does not
// repeat. The server reads a number it cannot use as empty, so the form must say it.
// `input`: the browser gives '' for text that is not a number, and only the element knows.
export function repeatError(value, input) {
  const empty = value === '' || value === null || value === undefined
  if (empty && !input?.validity?.badInput) return ''
  if (Number.isInteger(value) && value >= 1 && value <= MAX_MONTHS) return ''
  return `Enter a whole number from 1 to ${MAX_MONTHS}, or leave this empty.`
}
