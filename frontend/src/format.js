import { ref } from 'vue'
import { api } from './api'

export const currencySymbol = ref('$')

// `loaded` flips only after a successful fetch, so a failure (offline, expired
// session) retries on the next call; concurrent callers share one request.
let loaded = false
let inflight = null
export function loadCurrency() {
  if (loaded) return Promise.resolve()
  if (inflight) return inflight
  inflight = (async () => {
    try {
      const group = await api.get('/groups')
      const currencies = await api.get('/currency')
      const c = currencies.find((x) => x.code === group.currency)
      if (c) currencySymbol.value = c.symbol
      loaded = true
    } catch (e) {
      /* ignore — keep the default symbol and retry next time */
    } finally {
      inflight = null
    }
  })()
  return inflight
}

export function money(v) {
  return (
    currencySymbol.value +
    Number(v || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  )
}

// The API sends "000-000" for an item with no asset ID (a CSV import, for
// example). That is not an ID, so show nothing.
export const assetIdText = (id) => (id && id !== '000-000' ? id : '')

// Date-only fields (purchaseDate, warrantyExpires, due dates…) arrive as
// UTC midnight with an explicit +00:00. Formatting that instant in the
// viewer's zone shows the previous day west of UTC, so take the calendar
// date and format it as a LOCAL date instead.
export function shortDate(v) {
  if (!v) return '—'
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v))
  const d = m ? new Date(+m[1], +m[2] - 1, +m[3]) : new Date(v)
  return d.toLocaleDateString()
}

// Badge for an expiry date (item.expiresOn, restock rows): the same
// calendar-date discipline as shortDate — the stored value is a date, so its
// calendar day counts against the viewer's local today. Mirrors the server's
// "expired or expiring within 30 days" set (services/alerts.py): a past date is
// "expired" (danger), today "expires today", up to 30 days "expires in Nd"
// (warn). Further out, or no date, gets no badge — every row badged is noise.
export const EXPIRING_SOON_DAYS = 30

export function expiryBadge(v, now) {
  if (!v) return null
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v))
  if (!m) return null
  const base = now ? new Date(now) : new Date()
  const today = new Date(base.getFullYear(), base.getMonth(), base.getDate())
  const days = Math.round((new Date(+m[1], +m[2] - 1, +m[3]) - today) / 86400000)
  if (days < 0) return { text: 'expired', tone: 'danger' }
  if (days === 0) return { text: 'expires today', tone: 'warn' }
  if (days <= EXPIRING_SOON_DAYS) return { text: `expires in ${days}d`, tone: 'warn' }
  return null
}
