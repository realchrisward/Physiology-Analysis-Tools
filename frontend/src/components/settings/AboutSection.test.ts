import { render, screen, waitFor } from '@testing-library/svelte'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AboutSection from './AboutSection.svelte'

afterEach(() => {
  vi.unstubAllGlobals()
})

function healthyBackend() {
  return vi.fn().mockResolvedValue({ ok: true, json: async () => ({ status: 'ok' }) })
}

describe('AboutSection', () => {
  it('reports the live backend connection rather than a hardcoded claim', async () => {
    vi.stubGlobal('fetch', healthyBackend())

    render(AboutSection)

    await waitFor(() => {
      expect(screen.getByTestId('about-backend-status')).toHaveTextContent('connected')
    })
  })

  it('says so when the backend cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('ECONNREFUSED')))

    render(AboutSection)

    await waitFor(() => {
      expect(screen.getByTestId('about-backend-status')).toHaveTextContent('not reachable')
    })
  })
})
