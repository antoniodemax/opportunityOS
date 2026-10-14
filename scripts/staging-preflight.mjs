#!/usr/bin/env node
// Staging pre-deploy preflight (P1-T29). LOCAL VALIDATION ONLY: reads files in this repo (or a
// filled env file the owner names), never the network, never a provider CLI, never a database.
//
//   node scripts/staging-preflight.mjs                      # templates: env, vercel, bootstrap SQL
//   node scripts/staging-preflight.mjs --filled FILE        # + a FILLED private env copy
//   node scripts/staging-preflight.mjs --vercel-filled FILE # + a filled vercel.json
//
// Exit 0 = every check passed; 1 = at least one problem (each printed as one line); 2 = usage.
// Output names variables and files only; it NEVER prints a value from an env file.
//
// What is checked (details in infra/staging/checklist.md):
//  env template  - each service section ([api], [worker], [release], [owner-cli]) lists its
//                  required names, only allowed names (role split: K_GATE* never in worker,
//                  EMAIL_SEAL_PRIVATE_KEY/SMTP_PASSWORD never in api, MIGRATOR_DATABASE_URL
//                  never in api/worker, DATABASE_URL never in release/owner-cli), the fixed
//                  staging literals, and only <placeholder [B-xx]> values for everything else.
//  filled env    - same role split and literals, no placeholder left, no dev value (localdev,
//                  localhost, mailpit, change-me, ...), secret strength (mirrors
//                  backend/app/platform/settings.py _is_weak_secret), distinct secrets and role
//                  passwords, https origins, DB URL user per role with sslmode=require or
//                  stricter, key formats (K_GATE, seal keys).
//  vercel        - SPA headers equal src/security/csp.ts PRODUCTION_CSP + COMMON_SECURITY_HEADERS
//                  (only documented production additions allowed), HSTS on every path equal to
//                  the API's HSTS_VALUE (backend/app/platform/security_headers.py), no
//                  unsafe-* / wildcard / vercel origin, /api rewrite to https only, nothing
//                  rewrites /readyz, /healthz or the OpenAPI docs to the public internet.
//  bootstrap SQL - no literal password, creates every role init-roles.sql creates, includes
//                  infra/postgres/grants.sql unchanged.
import { readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { COMMON_SECURITY_HEADERS, PRODUCTION_CSP } from '../src/security/csp.ts'

export const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
export const PATHS = {
  envTemplate: join(ROOT, 'infra', 'staging', 'env.staging.example'),
  vercelTemplate: join(ROOT, 'infra', 'vercel.json.template'),
  bootstrapSql: join(ROOT, 'infra', 'staging', 'bootstrap-roles.sql'),
  initRolesSql: join(ROOT, 'infra', 'postgres', 'init-roles.sql'),
  apiHeaders: join(ROOT, 'backend', 'app', 'platform', 'security_headers.py'),
  cliAdmin: join(ROOT, 'backend', 'app', 'cli_admin.py'),
}

// ---------------------------------------------------------------------------------------------
// Environment rules
// ---------------------------------------------------------------------------------------------

const MIGRATOR_ONLY = ['MIGRATOR_DATABASE_URL', 'APP_MIGRATOR_DB_PASSWORD', 'POSTGRES_PASSWORD', 'PGSERVICE', 'PGUSER']

export const SECTIONS = {
  api: {
    required: [
      'APP_ENV', 'DEBUG', 'CSRF_HMAC_SECRET', 'LIMITER_PEPPER', 'REGISTRATION_MODE', 'ADMIN_API_ENABLED',
      'EMAIL_ADAPTER', 'K_GATE_CURRENT', 'EMAIL_SEAL_PUBLIC_KEY', 'ALLOWED_ORIGINS', 'PUBLIC_APP_URL', 'DATABASE_URL',
    ],
    optional: ['LOG_LEVEL', 'SMTP_HOST', 'SMTP_FROM', 'SMTP_TLS', 'SMTP_PORT', 'PRIV4_RELEASE_CONDITION_PASSED',
      'TRUSTED_PROXY_SECRET', 'PASSWORD_HASH_CONCURRENCY', 'READYZ_ALLOW_DB_AHEAD'],
    smtpRequired: ['SMTP_HOST', 'SMTP_FROM', 'SMTP_TLS'],
    dbUser: 'app_api',
    dbVar: 'DATABASE_URL',
  },
  worker: {
    required: [
      'APP_ENV', 'EMAIL_ADAPTER', 'EMAIL_SEAL_PRIVATE_KEY', 'DELETION_LEDGER_PATH', 'ALLOWED_ORIGINS',
      'PUBLIC_APP_URL', 'DATABASE_URL',
    ],
    optional: ['DEBUG', 'LOG_LEVEL', 'SMTP_HOST', 'SMTP_FROM', 'SMTP_TLS', 'SMTP_PORT', 'SMTP_USERNAME', 'SMTP_PASSWORD',
      'REGISTRATION_MODE', 'PRIV4_RELEASE_CONDITION_PASSED', 'ADMIN_API_ENABLED'],
    smtpRequired: ['SMTP_HOST', 'SMTP_FROM', 'SMTP_TLS', 'SMTP_USERNAME', 'SMTP_PASSWORD'],
    dbUser: 'app_worker',
    dbVar: 'DATABASE_URL',
  },
  release: {
    required: ['APP_ENV', 'MIGRATOR_DATABASE_URL'],
    optional: [],
    dbUser: 'app_migrator',
    dbVar: 'MIGRATOR_DATABASE_URL',
  },
  'owner-cli': {
    required: ['MIGRATOR_DATABASE_URL', 'LIMITER_PEPPER', 'ADMIN_EMAIL_ALLOWLIST'],
    optional: [],
    dbUser: 'app_migrator',
    dbVar: 'MIGRATOR_DATABASE_URL',
  },
}

// Why a name is refused in a section (clearer than "not allowed").
function refusalReason(section, name) {
  if ((section === 'api' || section === 'worker') && MIGRATOR_ONLY.includes(name)) {
    return 'migrator/superuser credential never reaches the api or worker (SEC-SEC-06)'
  }
  if (section === 'worker' && name.startsWith('K_GATE')) return 'K_GATE* is API-only; the worker refuses to start with it'
  if (section === 'worker' && (name === 'CSRF_HMAC_SECRET' || name === 'LIMITER_PEPPER' || name === 'TRUSTED_PROXY_SECRET')) {
    return 'API-only secret; the worker does not need it'
  }
  if (section === 'api' && (name.startsWith('EMAIL_SEAL_PRIVATE') || name === 'SMTP_PASSWORD' || name === 'SMTP_USERNAME')) {
    return 'worker-only credential; the API refuses EMAIL_SEAL_PRIVATE*/SMTP_PASSWORD'
  }
  if (section === 'api' && name === 'DELETION_LEDGER_PATH') return 'worker-only setting'
  if (section === 'owner-cli' && name === 'APP_ENV') {
    return 'the owner CLI refuses APP_ENV other than unset/development/test (cli_admin.py OWNER_APP_ENVS); leave it unset'
  }
  if ((section === 'release' || section === 'owner-cli') && name === 'DATABASE_URL') {
    return 'the owner CLI refuses to run with DATABASE_URL set'
  }
  return 'not an allowed variable for this service'
}

// Fixed staging literals (template AND filled). A value outside the set is refused.
export const LITERALS = {
  APP_ENV: ['staging'],
  DEBUG: ['false'],
  ADMIN_API_ENABLED: ['false'],
  // smtp needs B-04; disabled (no mail at all, accounts cannot verify) is allowed on staging and
  // refused in production by the backend. outbox is DEV-ONLY.
  EMAIL_ADAPTER: ['smtp', 'disabled'],
  READYZ_ALLOW_DB_AHEAD: ['true', 'false'],
  SMTP_TLS: ['starttls', 'implicit'],
  REGISTRATION_MODE: ['invite_only', 'closed'],
  PRIV4_RELEASE_CONDITION_PASSED: ['false'],
  LOG_LEVEL: ['INFO', 'WARNING', 'ERROR'],
}

// Mirrors backend/app/platform/settings.py (_is_weak_secret, MIN_SECRET_*, _PLACEHOLDER_WORDS).
const MIN_SECRET_LENGTH = 32
const MIN_SECRET_DISTINCT = 16
const PLACEHOLDER_WORDS = [
  'change-me', 'change_me', 'changeme', 'replace-me', 'replaceme', 'placeholder', 'example',
  'secret', 'password', 'dev-only', 'dev_only', 'test',
]
export function isWeakSecret(value) {
  const lowered = value.toLowerCase()
  return (
    value !== value.trim() ||
    value.length < MIN_SECRET_LENGTH ||
    new Set(value).size < MIN_SECRET_DISTINCT ||
    PLACEHOLDER_WORDS.some((w) => lowered.includes(w))
  )
}
const STRONG_SECRETS = ['CSRF_HMAC_SECRET', 'LIMITER_PEPPER', 'TRUSTED_PROXY_SECRET']

// Values that mean "a development setting leaked into staging" (case-insensitive substring).
const DEV_MARKERS = ['localdev', 'localhost', '127.0.0.1', '0.0.0.0', 'mailpit', 'change-me', 'dev-only', 'not-a-secret', 'example.com', '.test']
const DB_SSL_MODES = ['require', 'verify-ca', 'verify-full']

const PLACEHOLDER = /^<[^<>]+>$/
const DECISION_TAG = /\[B-\d{2}\]/

export function parseSectionedEnv(text) {
  const sections = new Map()
  const problems = []
  let current = null
  text.split(/\r?\n/).forEach((raw, i) => {
    const line = raw.trim()
    const header = line.match(/^#\s*\[([a-z-]+)\]/)
    if (header) {
      current = header[1]
      if (!(current in SECTIONS)) problems.push(`line ${i + 1}: unknown section [${current}]`)
      if (sections.has(current)) problems.push(`line ${i + 1}: section [${current}] appears twice`)
      sections.set(current, sections.get(current) ?? [])
      return
    }
    if (line === '' || line.startsWith('#')) return
    const m = raw.match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/)
    if (!m) {
      problems.push(`line ${i + 1}: not NAME=value`)
      return
    }
    if (current === null) {
      problems.push(`line ${i + 1}: ${m[1]} is outside any [service] section`)
      return
    }
    sections.get(current).push({ name: m[1], value: m[2], line: i + 1 })
  })
  return { sections, problems }
}

function sectionVars(section, entries, problems) {
  const vars = new Map()
  for (const { name, value, line } of entries) {
    if (name !== name.toUpperCase()) problems.push(`[${section}] line ${line}: ${name} must be upper case`)
    if (vars.has(name)) problems.push(`[${section}] line ${line}: ${name} is set twice`)
    vars.set(name, value)
  }
  const rule = SECTIONS[section]
  for (const name of rule.required) {
    if (!vars.has(name)) problems.push(`[${section}] ${name} is required but missing`)
  }
  for (const name of vars.keys()) {
    if (!rule.required.includes(name) && !rule.optional.includes(name)) {
      problems.push(`[${section}] ${name} is refused: ${refusalReason(section, name)}`)
    }
  }
  for (const [name, allowed] of Object.entries(LITERALS)) {
    if (vars.has(name) && !allowed.includes(vars.get(name))) {
      problems.push(`[${section}] ${name} must be one of: ${allowed.join(', ')}`)
    }
  }
  // Email adapter: smtp needs its settings (B-04); disabled must carry no SMTP_* at all, so no
  // email credential sits in a store for nothing.
  const adapter = vars.get('EMAIL_ADAPTER')
  if (adapter === 'smtp') {
    for (const name of rule.smtpRequired ?? []) {
      if (!vars.has(name)) problems.push(`[${section}] ${name} is required when EMAIL_ADAPTER=smtp`)
    }
  } else if (adapter === 'disabled') {
    for (const name of vars.keys()) {
      if (name.startsWith('SMTP_')) problems.push(`[${section}] ${name} must be absent when EMAIL_ADAPTER=disabled`)
    }
  }
  return vars
}

function checkSectionsPresent(sections, problems) {
  for (const name of Object.keys(SECTIONS)) {
    if (!sections.has(name)) problems.push(`section [${name}] is missing`)
  }
  const adapterOf = (s) => (sections.get(s) ?? []).find((e) => e.name === 'EMAIL_ADAPTER')?.value
  if (adapterOf('api') && adapterOf('worker') && adapterOf('api') !== adapterOf('worker')) {
    problems.push('EMAIL_ADAPTER differs between [api] and [worker]')
  }
}

/** Template mode: names, role split, literals, and <placeholder [B-xx]> everywhere else. */
export function checkEnvTemplate(text) {
  const { sections, problems } = parseSectionedEnv(text)
  checkSectionsPresent(sections, problems)
  for (const [section, entries] of sections) {
    if (!(section in SECTIONS)) continue
    const vars = sectionVars(section, entries, problems)
    for (const [name, value] of vars) {
      if (name in LITERALS) continue
      if (!PLACEHOLDER.test(value)) {
        problems.push(`[${section}] ${name} must be a <placeholder>, not a value (templates hold no values)`)
      } else if (!DECISION_TAG.test(value)) {
        problems.push(`[${section}] ${name} placeholder must name the blocking owner decision [B-xx]`)
      }
    }
  }
  return problems
}

function b64Len(value) {
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(value) || value.length % 4 !== 0) return -1
  return Buffer.from(value, 'base64').length
}

function parseDbUrl(value) {
  try {
    const u = new URL(value)
    return u
  } catch {
    return null
  }
}

function originOf(value) {
  try {
    const u = new URL(value)
    return u.origin
  } catch {
    return null
  }
}

/** Filled mode: a private, filled copy (outside the repo). Never prints values. */
export function checkEnvFilled(text) {
  const { sections, problems } = parseSectionedEnv(text)
  checkSectionsPresent(sections, problems)
  const all = {}
  for (const [section, entries] of sections) {
    if (!(section in SECTIONS)) continue
    const vars = sectionVars(section, entries, problems)
    all[section] = vars
    const rule = SECTIONS[section]
    for (const [name, value] of vars) {
      if (value === '' && rule.required.includes(name)) problems.push(`[${section}] ${name} is empty`)
      if (value.startsWith('<') || /__[A-Z_]+__/.test(value)) {
        problems.push(`[${section}] ${name} still holds a placeholder`)
        continue
      }
      const lowered = value.toLowerCase()
      const marker = DEV_MARKERS.find((m) => lowered.includes(m))
      if (marker && name !== 'ADMIN_EMAIL_ALLOWLIST') problems.push(`[${section}] ${name} holds a development value`)
      if (STRONG_SECRETS.includes(name) && value !== '' && isWeakSecret(value)) {
        problems.push(`[${section}] ${name} is weak (>= ${MIN_SECRET_LENGTH} chars, >= ${MIN_SECRET_DISTINCT} distinct, no placeholder words)`)
      }
    }
    // Database URL: role, password, TLS.
    const dbRaw = vars.get(rule.dbVar)
    if (dbRaw && !dbRaw.startsWith('<')) {
      const u = parseDbUrl(dbRaw)
      if (!u || u.protocol !== 'postgresql+psycopg:') {
        problems.push(`[${section}] ${rule.dbVar} must be a postgresql+psycopg:// URL`)
      } else {
        if (decodeURIComponent(u.username) !== rule.dbUser) problems.push(`[${section}] ${rule.dbVar} must connect as ${rule.dbUser}`)
        if (u.searchParams.has('user')) problems.push(`[${section}] ${rule.dbVar} must not override the user with ?user=`)
        if (!u.password) problems.push(`[${section}] ${rule.dbVar} has no password`)
        else if (decodeURIComponent(u.password).length < 24) problems.push(`[${section}] ${rule.dbVar} password is shorter than 24 characters`)
        if (!DB_SSL_MODES.includes(u.searchParams.get('sslmode') ?? '')) {
          problems.push(`[${section}] ${rule.dbVar} must set sslmode=require (or verify-ca / verify-full)`)
        }
      }
    }
  }
  const api = all.api ?? new Map()
  const worker = all.worker ?? new Map()
  const release = all.release ?? new Map()
  const owner = all['owner-cli'] ?? new Map()

  // Distinct secrets.
  const csrf = api.get('CSRF_HMAC_SECRET')
  const pepper = api.get('LIMITER_PEPPER')
  const edge = api.get('TRUSTED_PROXY_SECRET')
  if (csrf && csrf === pepper) problems.push('[api] CSRF_HMAC_SECRET and LIMITER_PEPPER must differ')
  if (edge && (edge === csrf || edge === pepper)) problems.push('[api] TRUSTED_PROXY_SECRET must differ from CSRF_HMAC_SECRET and LIMITER_PEPPER')
  if (owner.has('LIMITER_PEPPER') && pepper && owner.get('LIMITER_PEPPER') !== pepper) {
    problems.push('[owner-cli] LIMITER_PEPPER must equal the API value (invite codes are hashed with it)')
  }
  if (release.get('MIGRATOR_DATABASE_URL') && owner.get('MIGRATOR_DATABASE_URL') &&
      release.get('MIGRATOR_DATABASE_URL') !== owner.get('MIGRATOR_DATABASE_URL')) {
    problems.push('[owner-cli] MIGRATOR_DATABASE_URL must target the same database as [release]')
  }
  // Distinct role passwords.
  const pw = (vars, name) => {
    const u = parseDbUrl(vars.get(name) ?? '')
    return u?.password ? decodeURIComponent(u.password) : null
  }
  const pwApi = pw(api, 'DATABASE_URL')
  const pwWorker = pw(worker, 'DATABASE_URL')
  const pwMig = pw(release, 'MIGRATOR_DATABASE_URL')
  if (pwApi && (pwApi === pwWorker || pwApi === pwMig)) problems.push('role passwords must differ (app_api shares one)')
  if (pwWorker && pwWorker === pwMig) problems.push('role passwords must differ (app_worker shares one with app_migrator)')

  // Key formats.
  const gate = api.get('K_GATE_CURRENT')
  if (gate && !/^[1-9]\d{0,4}:[0-9a-f]{64}$/.test(gate)) problems.push('[api] K_GATE_CURRENT must be <key_id>:<64 lowercase hex>')
  const pub = api.get('EMAIL_SEAL_PUBLIC_KEY')
  const priv = worker.get('EMAIL_SEAL_PRIVATE_KEY')
  if (pub && b64Len(pub) !== 32) problems.push('[api] EMAIL_SEAL_PUBLIC_KEY must be standard base64 of 32 bytes')
  if (priv && b64Len(priv) !== 32) problems.push('[worker] EMAIL_SEAL_PRIVATE_KEY must be standard base64 of 32 bytes')
  if (pub && priv && pub === priv) problems.push('EMAIL_SEAL_PUBLIC_KEY must not equal the private key')

  // Origins and links (https only, consistent between api and worker).
  for (const [section, vars] of [['api', api], ['worker', worker]]) {
    const origins = (vars.get('ALLOWED_ORIGINS') ?? '').split(',').map((o) => o.trim()).filter(Boolean)
    if (vars.has('ALLOWED_ORIGINS') && origins.length === 0) problems.push(`[${section}] ALLOWED_ORIGINS is empty`)
    for (const o of origins) {
      if (!o.startsWith('https://') || originOf(o) !== o.replace(/\/$/, '')) {
        problems.push(`[${section}] ALLOWED_ORIGINS must list bare https origins (scheme://host[:port])`)
        break
      }
    }
    const link = vars.get('PUBLIC_APP_URL')
    if (link && !link.startsWith('https://')) problems.push(`[${section}] PUBLIC_APP_URL must be https`)
    if (link && origins.length && !origins.includes(originOf(link))) {
      problems.push(`[${section}] PUBLIC_APP_URL origin must be one of ALLOWED_ORIGINS`)
    }
    if (vars.has('SMTP_PORT') && !/^\d{2,5}$/.test(vars.get('SMTP_PORT'))) problems.push(`[${section}] SMTP_PORT must be a port number`)
  }
  for (const name of ['ALLOWED_ORIGINS', 'PUBLIC_APP_URL', 'SMTP_HOST', 'SMTP_FROM', 'SMTP_TLS']) {
    if (api.has(name) && worker.has(name) && api.get(name) !== worker.get(name)) {
      problems.push(`${name} differs between [api] and [worker]`)
    }
  }
  for (const [section, vars] of [['api', api], ['worker', worker]]) {
    const port = vars.get('SMTP_PORT')
    const tls = vars.get('SMTP_TLS')
    if (port && tls && /^\d+$/.test(port) && (port === '465') !== (tls === 'implicit')) {
      problems.push(`[${section}] SMTP_PORT 465 goes with SMTP_TLS=implicit and starttls with another port (usually 587)`)
    }
  }
  const ledger = worker.get('DELETION_LEDGER_PATH')
  if (ledger && !ledger.startsWith('/')) problems.push('[worker] DELETION_LEDGER_PATH must be an absolute path')
  const allow = owner.get('ADMIN_EMAIL_ALLOWLIST')
  if (allow && !allow.split(',').every((e) => /^[^@\s]+@[^@\s]+$/.test(e.trim()))) {
    problems.push('[owner-cli] ADMIN_EMAIL_ALLOWLIST must be comma-separated email addresses')
  }
  return problems
}

// ---------------------------------------------------------------------------------------------
// Edge (Vercel) headers and rewrites
// ---------------------------------------------------------------------------------------------

export function parseCsp(value) {
  const out = new Map()
  for (const part of value.split(';')) {
    const tokens = part.trim().split(/\s+/).filter(Boolean)
    if (tokens.length === 0) continue
    const name = tokens[0].toLowerCase()
    if (out.has(name)) return { error: `directive ${name} repeated` }
    out.set(name, tokens.slice(1))
  }
  return { directives: out }
}

export function apiHstsValue(pythonSource) {
  const m = pythonSource.match(/^HSTS_VALUE:\s*Final\s*=\s*"([^"]+)"/m)
  return m ? m[1] : null
}

// Documented production-only CSP additions (IMPLEMENTATION_PLAN P1-T26 L8, ARCHITECTURE 9.2).
const PROD_CONNECT_EXTRA = /^https:\/\/api\.([a-z0-9-]+\.)+[a-z]{2,}$|^https:\/\/api\.__DOMAIN__$/
const SPA_SOURCE = '/((?!api/).*)'
const VERCEL_KEYS = ['$schema', 'framework', 'installCommand', 'buildCommand', 'outputDirectory', 'cleanUrls', 'trailingSlash', 'rewrites', 'headers']
const ALL_SOURCE = '/(.*)'
const PRIVATE_PATHS = /(^|\/)(readyz|healthz|docs|redoc|openapi\.json)(\/|$|\?)/

export function checkVercel(jsonText, { hsts, filled = false } = {}) {
  const problems = []
  let cfg
  try {
    cfg = JSON.parse(jsonText)
  } catch {
    return ['vercel: not valid JSON']
  }
  if (filled && /__[A-Z_]+__/.test(jsonText)) problems.push('vercel: a __PLACEHOLDER__ is still present')
  if (cfg === null || typeof cfg !== 'object' || Array.isArray(cfg)) return ['vercel: top level must be an object']
  for (const key of Object.keys(cfg)) {
    if (!VERCEL_KEYS.includes(key)) problems.push(`vercel: top-level key "${key}" is not allowed (only ${VERCEL_KEYS.join(', ')})`)
  }

  // Rewrites.
  const rewrites = Array.isArray(cfg.rewrites) ? cfg.rewrites : []
  if (rewrites.length !== 2) problems.push('vercel: exactly two rewrites are allowed (/api proxy and the SPA fallback)')
  const api = rewrites.filter((r) => r.source === '/api/:path*')
  if (api.length !== 1) problems.push('vercel: exactly one /api/:path* rewrite is required')
  for (const r of api) {
    if (!/^https:\/\/[a-z0-9_.-]+(:\d+)?\/api\/:path\*$/i.test(r.destination ?? '')) {
      problems.push('vercel: /api rewrite must target https://<backend host>/api/:path* (TLS, /api prefix only, no userinfo)')
    }
  }
  for (const r of rewrites) {
    const keys = Object.keys(r).sort().join(',')
    if (keys !== 'destination,source') problems.push('vercel: a rewrite may only have source and destination')
    const d = String(r.destination ?? '')
    if (d.includes('@')) problems.push('vercel: rewrite destination must not contain userinfo (@)')
    if (r !== api[0] && d !== '/index.html') problems.push('vercel: only the /api proxy and the /index.html fallback rewrites are allowed')
  }
  for (const r of rewrites) {
    if (PRIVATE_PATHS.test(r.source ?? '') || PRIVATE_PATHS.test(r.destination ?? '')) {
      problems.push('vercel: no rewrite may expose /readyz, /healthz or API docs (restrict them to the platform health check)')
    }
    if (r.destination?.startsWith('http') && r !== api[0]) problems.push('vercel: only the /api rewrite may proxy to another origin')
  }
  const fallback = rewrites.find((r) => r.destination === '/index.html')
  if (!fallback) problems.push('vercel: SPA history fallback rewrite to /index.html is missing')
  else if (fallback.source !== SPA_SOURCE) problems.push(`vercel: SPA fallback must exclude /api (source ${SPA_SOURCE})`)

  // Headers.
  const blocks = Array.isArray(cfg.headers) ? cfg.headers : []
  if (blocks.length !== 2 || blocks.some((b) => b.source !== SPA_SOURCE && b.source !== ALL_SOURCE)) {
    problems.push(`vercel: exactly two header blocks are allowed (${SPA_SOURCE} and ${ALL_SOURCE})`)
  }
  for (const b of blocks) {
    if (Object.keys(b).sort().join(',') !== 'headers,source') problems.push('vercel: header blocks may only have source and headers (no has/missing conditions)')
  }
  const headersOf = (source) => {
    const block = blocks.find((b) => b.source === source)
    if (!block) return null
    const map = new Map()
    for (const { key, value } of block.headers ?? []) {
      const k = String(key).toLowerCase()
      if (map.has(k)) problems.push(`vercel: header ${key} repeated for ${source}`)
      map.set(k, String(value))
    }
    return map
  }
  for (const b of blocks) {
    for (const { key, value } of b.headers ?? []) {
      if (String(key).toLowerCase() === 'access-control-allow-origin') problems.push('vercel: no CORS header at the edge (same-origin design)')
      if (String(key).toLowerCase() === 'content-security-policy' && /unsafe-|\*|vercel/i.test(String(value))) {
        problems.push(`vercel: CSP for ${b.source} has unsafe-*, a wildcard or a vercel origin`)
      }
    }
  }
  const spa = headersOf(SPA_SOURCE)
  if (!spa) {
    problems.push(`vercel: header block for SPA paths (${SPA_SOURCE}) is missing`)
  } else {
    const csp = spa.get('content-security-policy')
    if (!csp) problems.push('vercel: SPA Content-Security-Policy is missing')
    else {
      const parsed = parseCsp(csp)
      if (parsed.error) problems.push(`vercel: CSP ${parsed.error}`)
      else {
        const got = parsed.directives
        for (const [name, values] of Object.entries(PRODUCTION_CSP)) {
          const actual = got.get(name)
          if (!actual) {
            problems.push(`vercel: CSP directive ${name} missing (csp.ts PRODUCTION_CSP)`)
            continue
          }
          const extra = actual.filter((v) => !values.includes(v))
          const missing = values.filter((v) => !actual.includes(v))
          const allowedExtra = name === 'connect-src' && extra.every((v) => PROD_CONNECT_EXTRA.test(v))
          if (missing.length || (extra.length && !allowedExtra)) {
            problems.push(`vercel: CSP directive ${name} differs from csp.ts PRODUCTION_CSP`)
          }
        }
        for (const name of got.keys()) {
          if (!(name in PRODUCTION_CSP)) problems.push(`vercel: CSP directive ${name} is not in csp.ts PRODUCTION_CSP`)
        }
      }
    }
    for (const [name, value] of Object.entries(COMMON_SECURITY_HEADERS)) {
      if (spa.get(name.toLowerCase()) !== value) problems.push(`vercel: ${name} differs from csp.ts COMMON_SECURITY_HEADERS`)
    }
    const allowed = new Set(['content-security-policy', ...Object.keys(COMMON_SECURITY_HEADERS).map((k) => k.toLowerCase())])
    for (const k of spa.keys()) if (!allowed.has(k)) problems.push(`vercel: unexpected SPA header ${k}`)
  }
  const all = headersOf(ALL_SOURCE)
  for (const k of all?.keys() ?? []) {
    if (k !== 'strict-transport-security') problems.push(`vercel: only Strict-Transport-Security may apply to ${ALL_SOURCE} (found ${k})`)
  }
  const hstsGot = all?.get('strict-transport-security')
  if (!hstsGot) problems.push(`vercel: Strict-Transport-Security must apply to every path (${ALL_SOURCE})`)
  else {
    if (hsts && hstsGot !== hsts) problems.push('vercel: HSTS differs from the API HSTS_VALUE (security_headers.py)')
    const age = Number(hstsGot.match(/max-age=(\d+)/)?.[1] ?? 0)
    if (age < 31536000) problems.push('vercel: HSTS max-age must be >= 31536000')
  }
  return problems
}

// ---------------------------------------------------------------------------------------------
// Bootstrap SQL
// ---------------------------------------------------------------------------------------------

export function rolesCreated(sql) {
  return [...sql.matchAll(/^\s*CREATE ROLE\s+([a-z_]+)/gim)].map((m) => m[1]).sort()
}

export function checkBootstrapSql(sql, initRolesSql) {
  const problems = []
  const code = sql.replace(/^\s*--.*$/gm, '').replace(/^\s*\\echo.*$/gm, '')
  // M3: no password ever travels to the server in this script; the owner sets them with
  // psql \password (client-side SCRAM) afterwards. A role PASSWORD clause in any form is refused.
  if (/\bPASSWORD\s+(E?'|:['"]|\$|NULL\b)/i.test(code) || /\\password\b/.test(code)) {
    problems.push('bootstrap: no role PASSWORD clause in the script (set passwords with psql \\password afterwards)')
  }
  if (/\\getenv\s+\w+\s+APP_\w+_DB_PASSWORD/.test(code)) problems.push('bootstrap: must not read role passwords (\\getenv)')
  const want = rolesCreated(initRolesSql)
  const got = rolesCreated(sql)
  for (const role of want) if (!got.includes(role)) problems.push(`bootstrap: role ${role} (init-roles.sql) is not created`)
  for (const role of got) if (!want.includes(role)) problems.push(`bootstrap: role ${role} is not in init-roles.sql`)
  if (!/^\\ir\s+\.\.\/postgres\/grants\.sql\s*$/m.test(sql)) problems.push('bootstrap: must include ../postgres/grants.sql with \\ir')
  if (!/^\\set ON_ERROR_STOP on\s*$/m.test(sql)) problems.push('bootstrap: must set ON_ERROR_STOP on')
  if (!/^BEGIN;\s*$/m.test(code) || !/^COMMIT;\s*$/m.test(code)) problems.push('bootstrap: writes must run in one BEGIN ... COMMIT transaction')
  if (!/^SET LOCAL createrole_self_grant = '';\s*$/m.test(code)) problems.push("bootstrap: must SET LOCAL createrole_self_grant = '' (no implicit self-grant)")
  if (!/^ALTER ROLE app_migrator NOCREATEDB;\s*$/m.test(code)) problems.push('bootstrap: must take back the temporary CREATEDB (ALTER ROLE app_migrator NOCREATEDB)')
  if (!/^REVOKE app_migrator FROM CURRENT_USER;\s*$/m.test(code)) problems.push('bootstrap: must revoke the temporary app_migrator membership')
  const assertAt = code.search(/RAISE EXCEPTION 'bootstrap end state: the admin holds/)
  const forbiddenAt = code.search(/RAISE EXCEPTION 'bootstrap end state: an application role has a forbidden attribute/)
  const commitAt = code.search(/^COMMIT;\s*$/m)
  if (assertAt < 0 || forbiddenAt < 0 || commitAt < 0 || assertAt > commitAt || forbiddenAt > commitAt) {
    problems.push('bootstrap: must assert the end state (admin membership, role attributes) before COMMIT')
  }
  if (/\bGRANT\b[^;]*\b(app_migrator|[a-z]+_owner)\b[^;]*\bTO\b[^;]*\b(app_api|app_worker|PUBLIC)\b/i.test(code)) {
    problems.push('bootstrap: app_api/app_worker/PUBLIC must never be granted app_migrator or an owner role')
  }
  if (!/NOBYPASSRLS/.test(sql)) problems.push('bootstrap: roles must be NOBYPASSRLS')
  if (/\b(SUPERUSER|BYPASSRLS)\b/.test(code.replace(/NO(SUPERUSER|BYPASSRLS)/g, '').replace(/rol(super|bypassrls)/g, ''))) {
    problems.push('bootstrap: no role may be SUPERUSER or BYPASSRLS')
  }
  return problems
}

/** The [owner-cli] section must not set APP_ENV, and the CLI must refuse runtime APP_ENVs. */
export function checkOwnerEnvGate(cliAdminSource, envTemplateText) {
  const problems = []
  const envs = ownerAppEnvs(cliAdminSource)
  if (!envs) return ['cannot read OWNER_APP_ENVS from cli_admin.py']
  for (const runtime of ['staging', 'production']) {
    if (envs.includes(runtime)) problems.push(`OWNER_APP_ENVS allows ${runtime}; the owner CLI must refuse runtime environments`)
  }
  const owner = parseSectionedEnv(envTemplateText).sections.get('owner-cli') ?? []
  const appEnv = owner.find((e) => e.name === 'APP_ENV')
  if (appEnv && !envs.includes(appEnv.value)) {
    problems.push('[owner-cli] sets an APP_ENV the owner CLI refuses (leave APP_ENV unset)')
  }
  if (!envs.includes('')) problems.push('OWNER_APP_ENVS no longer accepts an unset APP_ENV; update the [owner-cli] docs')
  return problems
}

/** Owner CLI APP_ENV allowlist from backend/app/cli_admin.py (OWNER_APP_ENVS). */
export function ownerAppEnvs(pythonSource) {
  const m = pythonSource.match(/^OWNER_APP_ENVS:\s*Final\s*=\s*frozenset\(\{([^}]*)\}\)/m)
  if (!m) return null
  return [...m[1].matchAll(/"([^"]*)"/g)].map((x) => x[1]).sort()
}

// ---------------------------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------------------------

function read(path) {
  return readFileSync(path, 'utf8')
}

export function runAll({ filled, vercelFilled } = {}) {
  const results = []
  const hsts = apiHstsValue(read(PATHS.apiHeaders))
  results.push(['api HSTS_VALUE readable', hsts ? [] : ['cannot read HSTS_VALUE from security_headers.py']])
  results.push(['env template (infra/staging/env.staging.example)', checkEnvTemplate(read(PATHS.envTemplate))])
  results.push(['owner CLI APP_ENV gate (cli_admin.py OWNER_APP_ENVS)', checkOwnerEnvGate(read(PATHS.cliAdmin), read(PATHS.envTemplate))])
  results.push(['vercel template (infra/vercel.json.template)', checkVercel(read(PATHS.vercelTemplate), { hsts })])
  results.push(['bootstrap SQL (infra/staging/bootstrap-roles.sql)', checkBootstrapSql(read(PATHS.bootstrapSql), read(PATHS.initRolesSql))])
  if (filled) results.push([`filled env (${filled})`, checkEnvFilled(read(filled))])
  if (vercelFilled) results.push([`filled vercel (${vercelFilled})`, checkVercel(read(vercelFilled), { hsts, filled: true })])
  return results
}

function main(argv) {
  const opts = {}
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--filled' && argv[i + 1]) opts.filled = resolve(argv[++i])
    else if (argv[i] === '--vercel-filled' && argv[i + 1]) opts.vercelFilled = resolve(argv[++i])
    else {
      process.stderr.write('usage: node scripts/staging-preflight.mjs [--filled ENV_FILE] [--vercel-filled VERCEL_JSON]\n')
      return 2
    }
  }
  let failed = 0
  for (const [label, problems] of runAll(opts)) {
    if (problems.length === 0) process.stdout.write(`PASS ${label}\n`)
    else {
      failed++
      process.stdout.write(`FAIL ${label}\n`)
      for (const p of problems) process.stdout.write(`  - ${p}\n`)
    }
  }
  process.stdout.write(
    failed === 0
      ? 'preflight: local configuration checks passed. This is NOT a deployment check: host, pooler (B-05) and edge (B-08) items remain open; see infra/staging/checklist.md\n'
      : `preflight: ${failed} check group(s) failed\n`,
  )
  return failed === 0 ? 0 : 1
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exit(main(process.argv.slice(2)))
}
