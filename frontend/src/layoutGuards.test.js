import { describe, it, expect } from 'vitest'
import html from '../index.html?raw'
import { readFileSync } from 'node:fs'
import chat from './components/ChatAssistant.vue?raw'

const css = readFileSync(new URL('./style.css', import.meta.url), 'utf8')

describe('mobile layout guards', () => {
  it('does not opt into viewport-fit=cover (desktop chrome is not inset-padded)', () => {
    expect(html).not.toMatch(/viewport-fit\s*=\s*cover/)
  })
  it('chat panel respects the same insets as the chat button', () => {
    expect(chat).toMatch(/\.panel \{\s*position: fixed; right: max\(24px, env\(safe-area-inset-right\)\); bottom: calc\(92px \+ env\(safe-area-inset-bottom\)\)/)
  })
  it('narrow breakpoint covers 361-374px (seven controls need 364px)', () => {
    expect(css).toMatch(/@media \(max-width: 374px\)/)
    expect(css).not.toMatch(/@media \(max-width: 360px\)/)
  })
  it('search collapses to an icon only at <=480px, not across tablets', () => {
    const m720 = css.split('@media (max-width: 720px)')[1].split('@media (max-width: 480px)')[0]
    expect(m720).not.toMatch(/\.topbar \.search \{ flex: 0 0 44px/)
    const m480 = css.split('@media (max-width: 480px)')[1].split('@media (max-width: 374px)')[0]
    expect(m480).toMatch(/\.topbar \.search \{ flex: 0 0 44px/)
  })
})
