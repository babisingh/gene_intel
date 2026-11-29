// Tests for src/hooks/geneDetailQuery.ts. Run them with `npm test` (Node 22.18 or
// later, which runs TypeScript files as they are).
//
// Each answer to the gene panel's query is a Claude call on the server. These
// tests run the query on a real React Query client, made as main.tsx makes
// it, and do what the page does: open and close the panel, change persona,
// leave and come back to the tab, lose and regain the network, and let time
// pass. Then they count the requests.

import { test, type TestContext } from 'node:test'
import assert from 'node:assert/strict'

import { QueryObserver, focusManager, onlineManager } from '@tanstack/react-query'

import { geneDetailQuery } from '../src/hooks/geneDetailQuery.ts'
import { createQueryClient } from '../src/queryClient.ts'
import type { GeneDetailResponse, Persona } from '../src/types/index.ts'

const HOXA1 = 'ENSG00000105991'
const HOXA2 = 'ENSG00000105996'
const MINUTE = 60 * 1000

/** Lets pending promises, and what React Query does after them, run. */
const settle = () => new Promise((resolve) => setImmediate(resolve))

async function leaveAndReturnToTab() {
  focusManager.setFocused(false)
  focusManager.setFocused(true)
  await settle()
}

async function loseAndRegainNetwork() {
  onlineManager.setOnline(false)
  onlineManager.setOnline(true)
  await settle()
}

/**
 * The gene panel's query on a client made as main.tsx makes it, with a
 * stand-in for GET /api/gene/{id} that records each request. The test moves
 * the clock (t.mock.timers.tick) and says what the page shows (show()).
 */
function genePanel(t: TestContext) {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'] })

  const client = createQueryClient()
  // Node counts as a server, where React Query keeps an answer that nothing
  // shows for good; a browser drops it after 5 minutes. Do as a browser does.
  client.setDefaultOptions({
    queries: { ...client.getDefaultOptions().queries, gcTime: 5 * MINUTE },
  })
  client.mount()

  const requests: string[] = []
  let failing = false
  const fetchGene = async (geneId: string, persona: Persona) => {
    requests.push(`${geneId} ${persona}`)
    if (failing) throw new Error('API 500: Search failed')
    return { explanation: `${geneId} for a ${persona}` } as GeneDetailResponse
  }

  const page = { geneId: null as string | null, persona: 'student' as Persona, panelOpen: false }
  const query = () => geneDetailQuery(page.geneId, page.persona, page.panelOpen, fetchGene)
  const observer = new QueryObserver(client, query())
  const unsubscribe = observer.subscribe(() => {})

  t.after(() => {
    unsubscribe()
    client.clear()
    client.unmount()
    focusManager.setFocused(undefined)
  })

  return {
    requests,
    observer,
    failRequests(on: boolean) {
      failing = on
    },
    /** A gene clicked, the panel closed, a persona picked: what the page shows next. */
    async show(change: Partial<typeof page>) {
      Object.assign(page, change)
      observer.setOptions(query())
      await settle()
    },
  }
}

test('a closed panel asks for no explanation, whatever happens on the page', async (t) => {
  const panel = genePanel(t)

  await panel.show({ geneId: HOXA1, panelOpen: true })
  await panel.show({ panelOpen: false })
  t.mock.timers.tick(60 * MINUTE)
  await leaveAndReturnToTab()
  await loseAndRegainNetwork()
  await panel.show({ persona: 'researcher' })
  await leaveAndReturnToTab()

  // Only the opening of the panel asked. The gene stays selected after the
  // panel closes, which until 2026-11-30 kept its query asking.
  assert.deepEqual(panel.requests, [`${HOXA1} student`])
})

test('an open panel asks once per gene and persona, and keeps each answer for the visit', async (t) => {
  const panel = genePanel(t)

  await panel.show({ geneId: HOXA1, panelOpen: true })
  t.mock.timers.tick(60 * MINUTE)
  await leaveAndReturnToTab()
  await loseAndRegainNetwork()
  await panel.show({ persona: 'researcher' })
  await panel.show({ persona: 'student' })
  await panel.show({ panelOpen: false })
  await panel.show({ panelOpen: true })
  await panel.show({ geneId: HOXA2 })
  // Longer than a browser keeps an answer that nothing shows, by default.
  t.mock.timers.tick(10 * MINUTE)
  await panel.show({ geneId: HOXA1 })

  assert.deepEqual(panel.requests, [`${HOXA1} student`, `${HOXA1} researcher`, `${HOXA2} student`])
  assert.equal(panel.observer.getCurrentResult().data?.explanation, `${HOXA1} for a student`)
})

test('a failed request is tried again only when the panel asks', async (t) => {
  const panel = genePanel(t)
  panel.failRequests(true)

  await panel.show({ geneId: HOXA1, panelOpen: true })
  // Well past React Query's own retry delay (1 second for the first retry).
  t.mock.timers.tick(MINUTE)
  await settle()
  await leaveAndReturnToTab()
  await loseAndRegainNetwork()
  assert.deepEqual(panel.requests, [`${HOXA1} student`])
  assert.equal(panel.observer.getCurrentResult().isError, true)

  // Closing and reopening the panel asks again.
  await panel.show({ panelOpen: false })
  await panel.show({ panelOpen: true })
  assert.equal(panel.requests.length, 2)

  // So does the panel's Try again button, which calls refetch().
  panel.failRequests(false)
  await panel.observer.refetch()
  assert.equal(panel.requests.length, 3)
  assert.equal(panel.observer.getCurrentResult().data?.explanation, `${HOXA1} for a student`)

  // Once it has an answer, the panel keeps it.
  await panel.show({ panelOpen: false })
  await panel.show({ panelOpen: true })
  await leaveAndReturnToTab()
  assert.equal(panel.requests.length, 3)
})
