// Start (or carry on with) the count of a place and open it. The server answers
// with the open count when there is one, so this is also how to resume.
import { api } from '../api'

export async function startStocktake(router, kind, id) {
  const count = await api.post('/stocktakes', { [kind === 'bin' ? 'binId' : 'locationId']: id })
  await router.push('/stocktakes/' + count.id)
}
