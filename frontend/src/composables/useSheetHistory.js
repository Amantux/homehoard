// Gives an open sheet its own browser-history entry, so the phone's Back button
// closes the sheet and does not leave the page under it.
//
// The entry is the current route, pushed a second time. From there:
//  - Back lands on the same URL: close the sheet (or, with typed data, step
//    forward again and ask).
//  - A navigation to another page (menu, search result, "Create item") closes
//    the sheet and REPLACES the entry, so Back from the new page needs one press.
//  - Any other close takes the entry off again.
import { getCurrentInstance, onBeforeUnmount, onMounted } from 'vue'

const sheets = [] // open sheets, innermost last
let popping = null // promise while a closed sheet's entry comes off the history

function pop(router) {
  popping = new Promise((resolve) => {
    const done = () => { off(); clearTimeout(timer); popping = null; resolve() }
    const off = router.afterEach(done)
    const timer = setTimeout(done, 500) // never wait forever for a lost popstate
    router.back()
  })
}

// isDirty(): typed data would be lost. requestClose(): ask if needed, then close;
// resolves true if it closed. close(): close now.
export function useSheetHistory({ isDirty, requestClose, close }) {
  // Off the app, not useRouter(): a component test may mount with no router.
  const router = getCurrentInstance().appContext.config.globalProperties.$router
  if (typeof router?.beforeEach !== 'function') return

  const sheet = {}
  let pushed = false
  let opening = false
  let closing = false
  let gone = false
  let offGuard = () => {}

  async function guard(to, from) {
    if (opening) return true
    const samePage = to.fullPath === from.fullPath
    if (popping) {
      if (samePage) return true
      // Let the old entry go first, or its popstate would cancel this one.
      await popping
      router.push(to.fullPath)
      return false
    }
    if (samePage) { // Back
      if (!pushed || sheets[sheets.length - 1] !== sheet) return true
      if (isDirty()) {
        setTimeout(requestClose)
        return false
      }
      pushed = false
      closing = true
      close()
      return true
    }
    if (!closing && isDirty()) {
      setTimeout(async () => {
        if (!(await requestClose())) return
        closing = true
        router.push(to.fullPath)
      })
      return false
    }
    if (!closing) {
      closing = true
      close()
    }
    if (!pushed) return true
    pushed = false
    return { path: to.path, query: to.query, hash: to.hash, replace: true }
  }

  onMounted(async () => {
    sheets.push(sheet)
    offGuard = router.beforeEach(guard)
    if (popping) await popping
    if (gone) return
    opening = true
    const { path, query, hash } = router.currentRoute.value
    const failure = await router.push({ path, query, hash, force: true })
    opening = false
    pushed = !failure
    if (gone && pushed) pop(router)
  })

  onBeforeUnmount(() => {
    gone = true
    closing = true
    sheets.splice(sheets.indexOf(sheet), 1)
    if (!pushed) { offGuard(); return }
    // "Close, then go to the new record" is one action: give that navigation
    // the chance to replace the entry before it is taken off.
    setTimeout(() => {
      offGuard()
      if (pushed) pop(router)
    })
  })
}
