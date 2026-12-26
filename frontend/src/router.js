import { nextTick } from 'vue'
import { createRouter, createWebHashHistory, isNavigationFailure, NavigationFailureType } from 'vue-router'
import { useAuth } from './stores/auth'
import { useUI } from './stores/ui'
import { focusHeading } from './utils/focusTrap'

import Dashboard from './views/Dashboard.vue'
import Items from './views/Items.vue'
import ItemDetail from './views/ItemDetail.vue'
import Bins from './views/Bins.vue'
import BinDetail from './views/BinDetail.vue'
import Locations from './views/Locations.vue'
import Login from './views/Login.vue'
import NotFound from './views/NotFound.vue'

// An address that a person types. Without this, "new" would be read as an id.
const NEW = { '/items/new': 'item', '/bins/new': 'bin', '/locations/new': 'location' }
const newRecord = (path) => ({
  path, component: NotFound, beforeEnter: () => ({ path: path.replace('/new', ''), replace: true }) })

const routes = [
  ...Object.keys(NEW).map(newRecord),
  { path: '/', component: Dashboard, meta: { title: 'Dashboard' } },
  { path: '/items', component: Items, meta: { title: 'Items' } },
  { path: '/items/:id', component: ItemDetail, meta: { title: 'Item' } },
  { path: '/bins', component: Bins, meta: { title: 'Bins' } },
  { path: '/bins/:id', component: BinDetail, meta: { title: 'Bin' } },
  { path: '/locations', component: Locations, meta: { title: 'Locations' } },
  { path: '/locations/:id', component: () => import('./views/LocationDetail.vue'), meta: { title: 'Location' } },
  { path: '/labels', component: () => import('./views/Labels.vue'), meta: { title: 'Labels' } },
  { path: '/labels/print', component: () => import('./views/LabelSheet.vue'), meta: { title: 'Print QR stickers' } },
  { path: '/maintenance', component: () => import('./views/Maintenance.vue'), meta: { title: 'Maintenance' } },
  { path: '/checkouts', component: () => import('./views/Checkouts.vue'), meta: { title: 'Checked out' } },
  { path: '/restock', component: () => import('./views/Restock.vue'), meta: { title: 'Restock' } },
  { path: '/stocktakes', component: () => import('./views/Stocktakes.vue'), meta: { title: 'Stocktake' } },
  { path: '/stocktakes/:id', component: () => import('./views/Stocktake.vue'), meta: { title: 'Stocktake' } },
  { path: '/duplicates', component: () => import('./views/Duplicates.vue'), meta: { title: 'Duplicates' } },
  { path: '/review', component: () => import('./views/Review.vue'), meta: { title: 'Review' } },
  { path: '/tools', component: () => import('./views/Tools.vue'), meta: { title: 'Tools' } },
  { path: '/trash', component: () => import('./views/Trash.vue'), meta: { title: 'Trash' } },
  { path: '/database', component: () => import('./views/Database.vue'), meta: { title: 'Database' } },
  { path: '/household', component: () => import('./views/Household.vue'), meta: { title: 'Household' } },
  { path: '/report', component: () => import('./views/Report.vue'), meta: { title: 'Report' } },
  { path: '/reports', component: () => import('./views/Reports.vue'), meta: { title: 'Reports' } },
  { path: '/reports/:id', component: () => import('./views/Report.vue'), meta: { title: 'Report' } },
  { path: '/home-assistant', component: () => import('./views/HomeAssistant.vue'), meta: { title: 'Home Assistant' } },
  { path: '/scan', component: () => import('./views/ScanLaunch.vue'), meta: { title: 'Scan' } },
  { path: '/t/:token', component: () => import('./views/Scan.vue'), meta: { public: false, title: 'Scan result' } },
  { path: '/login', component: Login, meta: { public: true, title: 'Sign in' } },
  // bare: no sidebar or top bar, as nothing they lead to works yet.
  { path: '/new-password', component: () => import('./views/NewPassword.vue'), meta: { bare: true, title: 'New password' } },
  // Must stay last: anything unmatched lands on a real page, not a blank shell.
  { path: '/:pathMatch(.*)*', component: NotFound, meta: { title: 'Not found' } },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
  // Back/forward restores the old position; a new page starts at the top. A
  // query-only change (list filters, paging) keeps the scroll where it is.
  scrollBehavior(to, from, saved) {
    if (saved) return saved
    if (to.path === from.path) return false
    return { top: 0 }
  },
})

router.beforeEach(async (to) => {
  const auth = useAuth()
  if (!auth.ready) await auth.bootstrap()
  // Remember where the user was going; Login.vue returns there (via safeRedirect).
  if (!to.meta.public && !auth.isAuthed) return { path: '/login', query: { redirect: to.fullPath } }
  if (to.path === '/login' && auth.isAuthed) return '/'
  // The server refuses everything else until a temporary password is replaced.
  if (auth.mustChangePassword && to.path !== '/new-password') {
    return { path: '/new-password', query: { redirect: to.fullPath } }
  }
  if (to.path === '/new-password' && !auth.mustChangePassword) return '/'
})

// Announce the new page: title for the tab/history, and focus the page heading
// so screen-reader and keyboard users start on the new content rather than on
// the link they activated. The tabindex is set here, once, not in every view.
router.afterEach((to, from, failure) => {
  // From the list itself, the redirect goes nowhere: "duplicated" is not a failure here.
  const kind = NEW[to.redirectedFrom?.path]
  if (kind && (!failure || isNavigationFailure(failure, NavigationFailureType.duplicated))) useUI().openCreate(kind)
  if (failure) return
  document.title = (to.meta.title ? to.meta.title + ' · ' : '') + 'HomeHoard'
  if (to.path === from.path) return
  // An error toast is about the page being left; don't carry it to the next.
  useUI().clearErrorToasts()
  // Initial load: the browser already starts at the top of the document.
  if (!from.matched.length) return
  nextTick(focusHeading)
})

export default router
