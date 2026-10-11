/// <reference types="node" />
// API client tests (P1-T13 acceptance 6): CSRF header on unsafe methods, 401 handling,
// error-envelope parsing. node:test fallback (D-002); fetch is stubbed, nothing hits a network.
import assert from 'node:assert/strict'
import { describe, test } from 'node:test'
import { API_BASE, apiPath, assertRelativePath, createApiClient, CSRF_HEADER, type HttpMethod } from './client.ts'
import { ApiError, CLIENT_ERROR_CODES } from './errors.ts'

interface Call {
  url: string
  init: RequestInit
}

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

function stub(...responses: Array<Response | Error>) {
  const calls: Call[] = []
  const fetchStub = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    calls.push({ url: String(input), init: init ?? {} })
    const next = responses.shift()
    if (next === undefined) throw new Error('unexpected extra fetch')
    if (next instanceof Error) throw next
    return next
  }
  return { calls, fetch: fetchStub as typeof fetch }
}

const TOKEN = 'csrf-token-0123456789abcdef'
const anything = (value: unknown) => value

function header(call: Call | undefined, name: string): string | null {
  assert.ok(call, 'expected a fetch call')
  return new Headers(call.init.headers).get(name)
}

async function rejectsWith(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    assert.ok(error instanceof ApiError, `expected ApiError, got ${String(error)}`)
    return error
  }
  assert.fail('expected the request to reject')
}

describe('request basics', () => {
  test('uses the relative /api/v1 base, same-origin credentials and no-store', async () => {
    const s = stub(jsonResponse(200, { ok: true }))
    const client = createApiClient({ fetch: s.fetch })
    const body = await client.get('/meta/features', anything)
    assert.deepEqual(body, { ok: true })
    assert.equal(API_BASE, '/api/v1')
    assert.equal(s.calls[0]?.url, '/api/v1/meta/features')
    assert.equal(s.calls[0]?.init.credentials, 'same-origin')
    assert.equal(s.calls[0]?.init.cache, 'no-store')
    assert.equal(s.calls[0]?.init.method, 'GET')
    assert.equal(header(s.calls[0], 'Accept'), 'application/json')
  })

  test('referrer policy is strict-origin so unsafe methods keep a real Origin (review M1)', async () => {
    const s = stub(jsonResponse(204, null), jsonResponse(204, null))
    const client = createApiClient({ fetch: s.fetch })
    await client.request('POST', '/auth/logout')
    await client.request('GET', '/x')
    for (const call of s.calls) assert.equal(call.init.referrerPolicy, 'strict-origin')
  })

  test('a 2xx body without a decoder is BAD_RESPONSE, never passed through (review L4)', async () => {
    const s = stub(jsonResponse(200, { status: 'check_your_email' }, { 'X-Request-Id': 'req_nodecoder01' }))
    const client = createApiClient({ fetch: s.fetch })
    const error = await rejectsWith(client.request('POST', '/auth/register', { body: {} }))
    assert.equal(error.code, CLIENT_ERROR_CODES.badResponse)
    assert.equal(error.requestId, 'req_nodecoder01')
  })

  test('a decoder on an endpoint that answered 204 is BAD_RESPONSE', async () => {
    const client = createApiClient({ fetch: stub(jsonResponse(204, null)).fetch })
    const error = await rejectsWith(client.get('/meta/features', anything))
    assert.equal(error.code, CLIENT_ERROR_CODES.badResponse)
  })

  test('JSON-encodes bodies with a JSON content type', async () => {
    const s = stub(jsonResponse(204, null))
    const client = createApiClient({ fetch: s.fetch })
    await client.request('POST', '/auth/logout', { body: { a: 1 } })
    assert.equal(s.calls[0]?.init.body, '{"a":1}')
    assert.equal(header(s.calls[0], 'Content-Type'), 'application/json')
  })

  test('204 resolves to undefined without decoding', async () => {
    const s = stub(jsonResponse(204, null))
    const client = createApiClient({ fetch: s.fetch })
    assert.equal(await client.request('POST', '/auth/logout'), undefined)
  })

  test('refuses absolute, protocol-relative, traversal, encoded-dot and control-character paths', () => {
    const bad = [
      'https://evil.example/x',
      '//evil.example/x',
      'meta',
      '/a/../b',
      '/a/./b',
      '/a/..',
      '/a/%2e%2e/b',
      '/a/%2E%2E/b',
      '/a/.%2e/b',
      '/a/%2e',
      '/a\\b',
      '/a b',
      '/a\tb',
      '/a\nb',
      '/a\u0000b',
      '/a\u007fb',
      '/a\u0085b',
    ]
    for (const path of bad) assert.throws(() => assertRelativePath(path), TypeError, JSON.stringify(path))
    assert.doesNotThrow(() => assertRelativePath('/jobs?cursor=abc'))
    assert.doesNotThrow(() => assertRelativePath('/jobs?q=a.b'))
  })

  test('apiPath encodes every parameter so it cannot add segments, queries or fragments (review L6)', () => {
    assert.equal(apiPath`/jobs/${'abc-123'}/state`, '/jobs/abc-123/state')
    assert.equal(apiPath`/jobs/${'a/b?c#d'}/state`, '/jobs/a%2Fb%3Fc%23d/state')
    assert.equal(apiPath`/jobs/${42}`, '/jobs/42')
    // A pre-encoded dot is re-encoded (%25), so the server sees the literal text, not "..".
    assert.equal(apiPath`/jobs/${'%2e%2e'}/state`, '/jobs/%252e%252e/state')
    for (const evil of ['..', '.']) {
      assert.throws(() => apiPath`/jobs/${evil}/state`, TypeError, evil)
    }
  })
})

describe('CSRF header (API_SPEC 1.3)', () => {
  const unsafe: HttpMethod[] = ['POST', 'PUT', 'PATCH', 'DELETE']
  const safe: HttpMethod[] = ['GET', 'HEAD']

  for (const method of unsafe) {
    test(`attaches ${CSRF_HEADER} on ${method}`, async () => {
      const s = stub(jsonResponse(204, null))
      const client = createApiClient({ fetch: s.fetch })
      client.setCsrfToken(TOKEN)
      await client.request(method, '/x')
      assert.equal(header(s.calls[0], CSRF_HEADER), TOKEN)
    })
  }

  for (const method of safe) {
    test(`never sends ${CSRF_HEADER} on ${method}`, async () => {
      const s = stub(jsonResponse(204, null))
      const client = createApiClient({ fetch: s.fetch })
      client.setCsrfToken(TOKEN)
      await client.request(method, '/x')
      assert.equal(header(s.calls[0], CSRF_HEADER), null)
    })
  }

  test('sends no CSRF header before a token is known', async () => {
    const s = stub(jsonResponse(204, null))
    const client = createApiClient({ fetch: s.fetch })
    await client.request('POST', '/auth/login', { body: {} })
    assert.equal(header(s.calls[0], CSRF_HEADER), null)
  })

  test('callers cannot inject or override the CSRF header', async () => {
    const s = stub(jsonResponse(204, null), jsonResponse(204, null))
    const client = createApiClient({ fetch: s.fetch })
    await client.request('POST', '/x', { headers: { 'x-csrf-token': 'forged-token-0000000000' } })
    assert.equal(header(s.calls[0], CSRF_HEADER), null)
    client.setCsrfToken(TOKEN)
    await client.request('POST', '/x', { headers: { [CSRF_HEADER]: 'forged-token-0000000000' } })
    assert.equal(header(s.calls[1], CSRF_HEADER), TOKEN)
  })

  test('rejects malformed tokens (header injection, empty)', () => {
    const client = createApiClient({ fetch: stub().fetch })
    for (const bad of ['', 'short', 'has space in it 12345', 'line\r\nbreak-0123456789']) {
      assert.throws(() => client.setCsrfToken(bad), TypeError)
    }
    assert.equal(client.hasCsrfToken(), false)
  })

  test('token lives only in the client instance, not in globals', () => {
    const client = createApiClient({ fetch: stub().fetch })
    client.setCsrfToken(TOKEN)
    assert.equal(client.hasCsrfToken(), true)
    assert.equal(JSON.stringify(client).includes(TOKEN), false)
    assert.equal(Object.values(globalThis).some((v) => v === TOKEN), false)
  })
})

describe('401 handling (API_SPEC 1.2)', () => {
  for (const code of ['SESSION_EXPIRED', 'UNAUTHENTICATED']) {
    test(`${code} clears the CSRF token and notifies session-lost listeners`, async () => {
      const s = stub(
        jsonResponse(401, { error: { code, message: 'Session expired.', request_id: 'req_401_abcdef' } }),
        jsonResponse(204, null),
      )
      const seen: string[] = []
      const client = createApiClient({ fetch: s.fetch, onSessionLost: (e) => seen.push(e.code) })
      const extra: string[] = []
      const unsubscribe = client.onSessionLost((e) => extra.push(e.requestId ?? ''))
      client.setCsrfToken(TOKEN)
      const error = await rejectsWith(client.request('POST', '/x'))
      assert.equal(error.status, 401)
      assert.equal(error.code, code)
      assert.deepEqual(seen, [code])
      assert.deepEqual(extra, ['req_401_abcdef'])
      assert.equal(client.hasCsrfToken(), false)
      unsubscribe()
      await client.request('POST', '/x')
      assert.equal(header(s.calls[1], CSRF_HEADER), null)
    })
  }

  test('a throwing listener is reported asynchronously and does not stop the others (review L5)', async () => {
    const s = stub(jsonResponse(401, { error: { code: 'SESSION_EXPIRED', message: 'x', request_id: 'req_listener01' } }))
    const reported: unknown[] = []
    const ran: string[] = []
    const client = createApiClient({ fetch: s.fetch, reportError: (e) => reported.push(e) })
    client.onSessionLost(() => {
      throw new Error('listener bug')
    })
    client.onSessionLost(() => ran.push('second'))
    const error = await rejectsWith(client.request('POST', '/x'))
    assert.equal(error.code, 'SESSION_EXPIRED', 'the request still rejects with the API error')
    assert.deepEqual(ran, ['second'])
    assert.equal(reported.length, 1)
    assert.match(String(reported[0]), /listener bug/)
  })

  for (const code of ['REAUTH_REQUIRED', 'INVALID_CREDENTIALS']) {
    test(`${code} keeps the session (no session-lost event)`, async () => {
      const s = stub(jsonResponse(401, { error: { code, message: 'No.', request_id: 'req_401_keep00' } }))
      let fired = false
      const client = createApiClient({ fetch: s.fetch, onSessionLost: () => (fired = true) })
      client.setCsrfToken(TOKEN)
      const error = await rejectsWith(client.request('POST', '/x'))
      assert.equal(error.code, code)
      assert.equal(fired, false)
      assert.equal(client.hasCsrfToken(), true)
    })
  }
})

describe('error envelope parsing (API_SPEC 1.5)', () => {
  test('parses code, message, request id and details', async () => {
    const s = stub(
      jsonResponse(
        422,
        {
          error: {
            code: 'VALIDATION_ERROR',
            message: 'Some fields are invalid.',
            request_id: '01JABCDEFGHJKMNPQRSTVWXYZ0',
            details: [{ field: 'email', code: 'invalid_format', message: 'Not an email address.' }],
          },
        },
        { 'X-Request-Id': '01JHEADERHEADERHEADERHEAD0' },
      ),
    )
    const client = createApiClient({ fetch: s.fetch })
    const error = await rejectsWith(client.request('POST', '/auth/register', { body: {} }))
    assert.equal(error.status, 422)
    assert.equal(error.code, 'VALIDATION_ERROR')
    assert.equal(error.message, 'Some fields are invalid.')
    assert.equal(error.requestId, '01JABCDEFGHJKMNPQRSTVWXYZ0', 'body request id wins')
    assert.deepEqual(error.details, [{ field: 'email', code: 'invalid_format', message: 'Not an email address.' }])
  })

  test('non-JSON error (proxy HTML 502) falls back to X-Request-Id and a generic message', async () => {
    const s = stub(
      new Response('<html><script>alert(1)</script></html>', {
        status: 502,
        headers: { 'Content-Type': 'text/html', 'X-Request-Id': 'req_from_header_01' },
      }),
    )
    const client = createApiClient({ fetch: s.fetch })
    const error = await rejectsWith(client.get('/meta/features', anything))
    assert.equal(error.status, 502)
    assert.equal(error.code, CLIENT_ERROR_CODES.badResponse)
    assert.equal(error.requestId, 'req_from_header_01')
    assert.doesNotMatch(error.message, /script/)
  })

  test('network failure becomes NETWORK_ERROR with status 0', async () => {
    const client = createApiClient({ fetch: stub(new TypeError('fetch failed')).fetch })
    const error = await rejectsWith(client.get('/meta/features', anything))
    assert.equal(error.status, 0)
    assert.equal(error.code, CLIENT_ERROR_CODES.network)
    assert.equal(error.requestId, null)
  })

  test('abort becomes ABORTED', async () => {
    const controller = new AbortController()
    controller.abort()
    const abortError = new DOMException('aborted', 'AbortError')
    const client = createApiClient({ fetch: stub(abortError).fetch })
    const error = await rejectsWith(client.get('/meta/features', anything, controller.signal))
    assert.equal(error.code, CLIENT_ERROR_CODES.aborted)
  })

  test('2xx with a body that fails the decoder is BAD_RESPONSE, not a crash', async () => {
    const s = stub(jsonResponse(200, { unexpected: true }, { 'X-Request-Id': 'req_shape_000001' }))
    const client = createApiClient({ fetch: s.fetch })
    const error = await rejectsWith(
      client.get('/meta/features', () => {
        throw new TypeError('bad shape')
      }),
    )
    assert.equal(error.code, CLIENT_ERROR_CODES.badResponse)
    assert.equal(error.requestId, 'req_shape_000001')
  })

  test('2xx that is not JSON is BAD_RESPONSE', async () => {
    const s = stub(new Response('ok', { status: 200, headers: { 'Content-Type': 'text/plain' } }))
    const client = createApiClient({ fetch: s.fetch })
    const error = await rejectsWith(client.get('/meta/features', anything))
    assert.equal(error.code, CLIENT_ERROR_CODES.badResponse)
  })
})
