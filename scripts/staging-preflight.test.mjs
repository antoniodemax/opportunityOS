// Tests for scripts/staging-preflight.mjs (P1-T29). node:test only, no network, no database.
// Every rule has a negative control: the check must FAIL on a deliberately broken input.
// Filled-env inputs are generated in memory with random values (nothing secret is on disk).
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import {
  PATHS,
  ROOT,
  apiHstsValue,
  checkBootstrapSql,
  checkEnvFilled,
  checkEnvTemplate,
  checkOwnerEnvGate,
  checkVercel,
  ownerAppEnvs,
  isWeakSecret,
  parseSectionedEnv,
  rolesCreated,
} from './staging-preflight.mjs'

const template = readFileSync(PATHS.envTemplate, 'utf8')
const vercel = readFileSync(PATHS.vercelTemplate, 'utf8')
const bootstrap = readFileSync(PATHS.bootstrapSql, 'utf8')
const initRoles = readFileSync(PATHS.initRolesSql, 'utf8')
const hsts = apiHstsValue(readFileSync(PATHS.apiHeaders, 'utf8'))
const cliAdmin = readFileSync(PATHS.cliAdmin, 'utf8')

const rnd = (n = 36) => randomBytes(n).toString('base64url')
const has = (problems, fragment) => problems.some((p) => p.includes(fragment))

// A realistic filled copy: every placeholder replaced by a plausible, random staging value.
function filledEnv() {
  const csrf = rnd()
  const pepper = rnd()
  const pw = { api: rnd(24), worker: rnd(24), mig: rnd(24) }
  const db = (user, p) => `postgresql+psycopg://${user}:${p}@db.staging-host.invalid:5432/opportunity?sslmode=require`
  const values = {
    api: {
      CSRF_HMAC_SECRET: csrf,
      LIMITER_PEPPER: pepper,
      SMTP_HOST: 'smtp.mail-provider.invalid',
      SMTP_PORT: '587',
      SMTP_FROM: 'no-reply@staging.invalid',
      K_GATE_CURRENT: `1:${randomBytes(32).toString('hex')}`,
      EMAIL_SEAL_PUBLIC_KEY: randomBytes(32).toString('base64'),
      ALLOWED_ORIGINS: 'https://oos-staging.static-host.invalid',
      PUBLIC_APP_URL: 'https://oos-staging.static-host.invalid',
      TRUSTED_PROXY_SECRET: rnd(),
      DATABASE_URL: db('app_api', pw.api),
    },
    worker: {
      SMTP_HOST: 'smtp.mail-provider.invalid',
      SMTP_PORT: '587',
      SMTP_FROM: 'no-reply@staging.invalid',
      SMTP_USERNAME: 'oos-staging',
      SMTP_PASSWORD: rnd(),
      EMAIL_SEAL_PRIVATE_KEY: randomBytes(32).toString('base64'),
      DELETION_LEDGER_PATH: '/mnt/ledger/deletion-ledger.jsonl',
      ALLOWED_ORIGINS: 'https://oos-staging.static-host.invalid',
      PUBLIC_APP_URL: 'https://oos-staging.static-host.invalid',
      DATABASE_URL: db('app_worker', pw.worker),
    },
    release: { MIGRATOR_DATABASE_URL: db('app_migrator', pw.mig) },
    'owner-cli': {
      MIGRATOR_DATABASE_URL: db('app_migrator', pw.mig),
      LIMITER_PEPPER: pepper,
      ADMIN_EMAIL_ALLOWLIST: 'owner@staging.invalid',
    },
  }
  let section = null
  return template
    .split('\n')
    .map((line) => {
      const h = line.match(/^#\s*\[([a-z-]+)\]/)
      if (h) section = h[1]
      const m = line.match(/^([A-Z_0-9]+)=<.*>$/)
      if (m && section) return `${m[1]}=${values[section][m[1]]}`
      return line
    })
    .join('\n')
}

function setVar(text, section, name, value) {
  let current = null
  let done = false
  const out = text.split('\n').map((line) => {
    const h = line.match(/^#\s*\[([a-z-]+)\]/)
    if (h) current = h[1]
    if (current === section && line.startsWith(`${name}=`)) {
      done = true
      return value === null ? '' : `${name}=${value}`
    }
    return line
  })
  if (!done && value !== null) {
    const idx = out.findIndex((l) => l.match(new RegExp(`^#\\s*\\[${section}\\]`)))
    out.splice(idx + 1, 0, `${name}=${value}`)
  }
  return out.join('\n')
}

// --- templates as committed -----------------------------------------------------------------

test('committed env template passes', () => {
  assert.deepEqual(checkEnvTemplate(template), [])
})

test('committed vercel template passes and matches csp.ts + API HSTS', () => {
  assert.ok(hsts, 'HSTS_VALUE readable from security_headers.py')
  assert.deepEqual(checkVercel(vercel, { hsts }), [])
})

test('committed bootstrap SQL passes and creates exactly the init-roles.sql roles', () => {
  assert.deepEqual(checkBootstrapSql(bootstrap, initRoles), [])
  assert.deepEqual(rolesCreated(bootstrap), rolesCreated(initRoles))
  assert.equal(rolesCreated(initRoles).length, 9)
})

test('CLI exits 0 on the committed templates and prints no env value', () => {
  const r = spawnSync(process.execPath, [join(ROOT, 'scripts', 'staging-preflight.mjs')], { encoding: 'utf8' })
  assert.equal(r.status, 0, r.stdout + r.stderr)
  assert.match(r.stdout, /PASS env template/)
  assert.doesNotMatch(r.stdout, /postgresql\+psycopg/)
})

test('CLI refuses unknown arguments with exit 2', () => {
  const r = spawnSync(process.execPath, [join(ROOT, 'scripts', 'staging-preflight.mjs'), '--bogus'], { encoding: 'utf8' })
  assert.equal(r.status, 2)
})

// --- env template negative controls ---------------------------------------------------------

test('template: a real value instead of a placeholder is refused', () => {
  assert.ok(has(checkEnvTemplate(setVar(template, 'api', 'CSRF_HMAC_SECRET', rnd())), 'must be a <placeholder>'))
})

test('template: placeholder without an owner decision tag is refused', () => {
  assert.ok(has(checkEnvTemplate(setVar(template, 'api', 'SMTP_HOST', '<smtp host>')), '[B-xx]'))
})

test('template: role split violations are refused with a reason', () => {
  const cases = [
    ['worker', 'K_GATE_CURRENT', '<x [B-02]>', 'API-only'],
    ['worker', 'K_GATE_PREVIOUS', '<x [B-02]>', 'API-only'],
    ['worker', 'CSRF_HMAC_SECRET', '<x [B-02]>', 'API-only secret'],
    ['api', 'EMAIL_SEAL_PRIVATE_KEY', '<x [B-02]>', 'worker-only'],
    ['api', 'SMTP_PASSWORD', '<x [B-04]>', 'worker-only'],
    ['api', 'MIGRATOR_DATABASE_URL', '<x [B-01]>', 'SEC-SEC-06'],
    ['worker', 'POSTGRES_PASSWORD', '<x [B-01]>', 'SEC-SEC-06'],
    ['api', 'PGUSER', 'app_migrator', 'SEC-SEC-06'],
    ['release', 'DATABASE_URL', '<x [B-01]>', 'owner CLI refuses'],
    ['owner-cli', 'DATABASE_URL', '<x [B-01]>', 'owner CLI refuses'],
    ['owner-cli', 'APP_ENV', 'staging', 'OWNER_APP_ENVS'],
  ]
  for (const [section, name, value, why] of cases) {
    const problems = checkEnvTemplate(setVar(template, section, name, value))
    assert.ok(has(problems, `[${section}] ${name} is refused`) && has(problems, why), `${section}/${name}: ${problems}`)
  }
})

test('template: missing required name, missing section, duplicates and stray lines are refused', () => {
  assert.ok(has(checkEnvTemplate(setVar(template, 'worker', 'DELETION_LEDGER_PATH', null)), 'DELETION_LEDGER_PATH is required'))
  assert.ok(has(checkEnvTemplate(template.replace('# [release]', '# release')), 'section [release] is missing'))
  assert.ok(has(checkEnvTemplate(template.replace('\nAPP_ENV=staging\n', '\nAPP_ENV=staging\nAPP_ENV=staging\n')), 'set twice'))
  assert.ok(has(checkEnvTemplate(`FOO=1\n${template}`), 'outside any [service] section'))
  assert.ok(has(checkEnvTemplate(template.replace('# [api]', '# [web]')), 'unknown section'))
})

test('template: development literals are refused', () => {
  const cases = [
    ['api', 'APP_ENV', 'development'],
    ['api', 'DEBUG', 'true'],
    ['api', 'ADMIN_API_ENABLED', 'true'],
    ['api', 'EMAIL_ADAPTER', 'outbox'],
    ['worker', 'SMTP_TLS', 'none'],
    ['api', 'REGISTRATION_MODE', 'open'],
    ['api', 'PRIV4_RELEASE_CONDITION_PASSED', 'true'],
    ['api', 'LOG_LEVEL', 'DEBUG'],
  ]
  for (const [section, name, value] of cases) {
    assert.ok(has(checkEnvTemplate(setVar(template, section, name, value)), `${name} must be one of`), name)
  }
})

// --- filled env -----------------------------------------------------------------------------

test('filled: a well-formed random staging copy passes', () => {
  assert.deepEqual(checkEnvFilled(filledEnv()), [])
})

test('filled: the unfilled template fails (placeholders left)', () => {
  assert.ok(has(checkEnvFilled(template), 'still holds a placeholder'))
})

test('filled: the local .env.example values are refused', () => {
  const env = filledEnv()
  const local = (s) => s.replace(/:[^:@/]+@db\.staging-host\.invalid:5432/, ':localdev@127.0.0.1:55432')
  const problems = checkEnvFilled(setVar(env, 'api', 'DATABASE_URL', local(parseSectionedEnv(env).sections.get('api').find((e) => e.name === 'DATABASE_URL').value)))
  assert.ok(has(problems, '[api] DATABASE_URL holds a development value'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'CSRF_HMAC_SECRET', 'change-me-dev-only-placeholder-not-a-secret')), 'CSRF_HMAC_SECRET is weak'))
  assert.ok(has(checkEnvFilled(setVar(env, 'worker', 'SMTP_HOST', 'mailpit')), 'holds a development value'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'ALLOWED_ORIGINS', 'http://localhost:5173')), 'ALLOWED_ORIGINS'))
})

test('filled: secret strength mirrors settings._is_weak_secret', () => {
  assert.equal(isWeakSecret('a'.repeat(40)), true) // too few distinct
  assert.equal(isWeakSecret(rnd(12)), true) // too short
  assert.equal(isWeakSecret(`${rnd()}Test`), true) // placeholder word
  assert.equal(isWeakSecret(` ${rnd()}`), true) // whitespace
  assert.equal(isWeakSecret(rnd()), false)
})

test('filled: shared secrets and shared role passwords are refused', () => {
  const env = filledEnv()
  const { sections } = parseSectionedEnv(env)
  const get = (s, n) => sections.get(s).find((e) => e.name === n).value
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'LIMITER_PEPPER', get('api', 'CSRF_HMAC_SECRET'))), 'must differ'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'TRUSTED_PROXY_SECRET', get('api', 'CSRF_HMAC_SECRET'))), 'TRUSTED_PROXY_SECRET must differ'))
  assert.ok(has(checkEnvFilled(setVar(env, 'owner-cli', 'LIMITER_PEPPER', rnd())), 'must equal the API value'))
  const workerPw = new URL(get('worker', 'DATABASE_URL')).password
  const apiUrl = new URL(get('api', 'DATABASE_URL'))
  apiUrl.password = workerPw
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'DATABASE_URL', apiUrl.href)), 'role passwords must differ'))
})

test('filled: database URLs need the right role, a password and TLS', () => {
  const env = filledEnv()
  const url = parseSectionedEnv(env).sections.get('api').find((e) => e.name === 'DATABASE_URL').value
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'DATABASE_URL', url.replace('app_api', 'app_migrator'))), 'must connect as app_api'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'DATABASE_URL', url.replace('?sslmode=require', ''))), 'sslmode'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'DATABASE_URL', url.replace('?sslmode=require', '?sslmode=prefer'))), 'sslmode'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'DATABASE_URL', `${url}&user=postgres`)), '?user='))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'DATABASE_URL', url.replace('postgresql+psycopg', 'postgres'))), 'postgresql+psycopg'))
  const mig = parseSectionedEnv(env).sections.get('release').find((e) => e.name === 'MIGRATOR_DATABASE_URL').value
  assert.ok(has(checkEnvFilled(setVar(env, 'release', 'MIGRATOR_DATABASE_URL', mig.replace('app_migrator', 'postgres'))), 'must connect as app_migrator'))
})

test('filled: key formats, origins, ledger path and allowlist are validated', () => {
  const env = filledEnv()
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'K_GATE_CURRENT', 'abc')), 'K_GATE_CURRENT'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'EMAIL_SEAL_PUBLIC_KEY', randomBytes(16).toString('base64'))), 'EMAIL_SEAL_PUBLIC_KEY'))
  assert.ok(has(checkEnvFilled(setVar(env, 'worker', 'EMAIL_SEAL_PRIVATE_KEY', 'not base64!')), 'EMAIL_SEAL_PRIVATE_KEY'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'PUBLIC_APP_URL', 'https://elsewhere.invalid')), 'one of ALLOWED_ORIGINS'))
  assert.ok(has(checkEnvFilled(setVar(env, 'worker', 'PUBLIC_APP_URL', 'https://elsewhere.invalid')), 'differs between'))
  assert.ok(has(checkEnvFilled(setVar(env, 'api', 'ALLOWED_ORIGINS', 'https://a.invalid/path')), 'bare https origins'))
  assert.ok(has(checkEnvFilled(setVar(env, 'worker', 'DELETION_LEDGER_PATH', 'ledger.jsonl')), 'absolute path'))
  assert.ok(has(checkEnvFilled(setVar(env, 'owner-cli', 'ADMIN_EMAIL_ALLOWLIST', 'owner')), 'email addresses'))
})

test('filled: messages never contain the values they judge', () => {
  const env = setVar(filledEnv(), 'api', 'CSRF_HMAC_SECRET', 'ZZZshort')
  const problems = checkEnvFilled(env)
  assert.ok(problems.length > 0)
  assert.ok(problems.every((p) => !p.includes('ZZZshort')))
})

// --- vercel negative controls ---------------------------------------------------------------

const mutate = (fn) => {
  const cfg = JSON.parse(vercel)
  fn(cfg)
  return JSON.stringify(cfg)
}
const spa = (cfg) => cfg.headers.find((b) => b.source === '/((?!api/).*)').headers
const setHeader = (cfg, key, value) => {
  spa(cfg).find((h) => h.key === key).value = value
}

test('vercel: CSP drift from csp.ts is refused', () => {
  const csp = JSON.parse(vercel).headers[0].headers[0].value
  const cases = [
    csp.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'"),
    csp.replace("frame-ancestors 'none'", "frame-ancestors 'self'"),
    csp.replace("; object-src 'none'", ''),
    `${csp}; worker-src 'self'`,
    csp.replace("connect-src 'self'", "connect-src 'self' https://*.vercel.app"),
    csp.replace("img-src 'self' data:", "img-src 'self' data: https:"),
    `${csp}; script-src 'self'`,
  ]
  for (const value of cases) {
    const problems = checkVercel(mutate((c) => setHeader(c, 'Content-Security-Policy', value)), { hsts })
    assert.ok(problems.length > 0, value)
  }
})

test('vercel: documented production connect-src addition is allowed, others are not', () => {
  const csp = JSON.parse(vercel).headers[0].headers[0].value
  const ok = csp.replace("connect-src 'self'", "connect-src 'self' https://api.example-domain.org")
  assert.deepEqual(checkVercel(mutate((c) => setHeader(c, 'Content-Security-Policy', ok)), { hsts }), [])
  const bad = csp.replace("connect-src 'self'", "connect-src 'self' https://tracker.example-domain.org")
  assert.ok(has(checkVercel(mutate((c) => setHeader(c, 'Content-Security-Policy', bad)), { hsts }), 'connect-src'))
})

test('vercel: common header drift, missing HSTS and weak HSTS are refused', () => {
  assert.ok(has(checkVercel(mutate((c) => setHeader(c, 'Referrer-Policy', 'no-referrer')), { hsts }), 'Referrer-Policy'))
  assert.ok(has(checkVercel(mutate((c) => setHeader(c, 'Permissions-Policy', 'camera=()')), { hsts }), 'Permissions-Policy'))
  assert.ok(has(checkVercel(mutate((c) => { c.headers = c.headers.filter((b) => b.source !== '/(.*)') }), { hsts }), 'Strict-Transport-Security'))
  assert.ok(has(checkVercel(mutate((c) => { c.headers[1].headers[0].value = 'max-age=300' }), { hsts }), 'HSTS'))
  assert.ok(has(checkVercel(mutate((c) => { c.headers[0].headers.push({ key: 'Access-Control-Allow-Origin', value: '*' }) }), { hsts }), 'CORS'))
})

test('vercel: rewrites must not expose readyz/healthz/docs, must use https, must keep the SPA fallback', () => {
  assert.ok(has(checkVercel(mutate((c) => c.rewrites.push({ source: '/readyz', destination: 'https://h.invalid/readyz' })), { hsts }), 'readyz'))
  assert.ok(has(checkVercel(mutate((c) => { c.rewrites[0].destination = 'http://h.invalid/api/:path*' }), { hsts }), 'https'))
  assert.ok(has(checkVercel(mutate((c) => { c.rewrites[0].destination = 'https://h.invalid/:path*' }), { hsts }), '/api prefix'))
  assert.ok(has(checkVercel(mutate((c) => { c.rewrites = c.rewrites.slice(0, 1) }), { hsts }), 'fallback'))
  assert.ok(has(checkVercel(mutate((c) => { c.rewrites[1].source = '/(.*)' }), { hsts }), 'exclude /api'))
  assert.ok(has(checkVercel('{not json', { hsts }), 'not valid JSON'))
})

test('vercel filled mode refuses a template placeholder left in place', () => {
  assert.ok(has(checkVercel(vercel, { hsts, filled: true }), '__PLACEHOLDER__'))
  const filled = vercel.replace('__BACKEND_HOST__', 'oos-api.backend-host.invalid')
  assert.deepEqual(checkVercel(filled, { hsts, filled: true }), [])
})

// --- bootstrap SQL negative controls --------------------------------------------------------

test('bootstrap: every structural rule has a negative control', () => {
  const cases = [
    [bootstrap.replace('CREATE ROLE app_api      LOGIN', "CREATE ROLE app_api      LOGIN PASSWORD 'hunter2hunter2'"), 'PASSWORD clause'],
    [bootstrap.replace('CREATE ROLE app_api      LOGIN', "CREATE ROLE app_api      LOGIN PASSWORD :'api_password'"), 'PASSWORD clause'],
    [bootstrap.replace('CREATE ROLE app_api      LOGIN', 'CREATE ROLE app_api      LOGIN ENCRYPTED PASSWORD $$x$$'), 'PASSWORD clause'],
    [`\\getenv api_password APP_API_DB_PASSWORD\n${bootstrap}`, '\\getenv'],
    [bootstrap.replace(/^CREATE ROLE limiter_owner.*$/m, ''), 'limiter_owner'],
    [bootstrap.replace('CREATE ROLE app_migrator LOGIN NOSUPERUSER', 'CREATE ROLE app_migrator LOGIN SUPERUSER'), 'SUPERUSER'],
    [bootstrap.replace('\\ir ../postgres/grants.sql', ''), 'grants.sql'],
    [bootstrap.replace('\\set ON_ERROR_STOP on', ''), 'ON_ERROR_STOP'],
    [bootstrap.replace(/^BEGIN;$/m, ''), 'BEGIN ... COMMIT'],
    [bootstrap.replace(/^COMMIT;$/m, ''), 'BEGIN ... COMMIT'],
    [bootstrap.replace("SET LOCAL createrole_self_grant = '';", ''), 'createrole_self_grant'],
    [bootstrap.replace('ALTER ROLE app_migrator NOCREATEDB;', ''), 'NOCREATEDB'],
    [bootstrap.replace('REVOKE app_migrator FROM CURRENT_USER;', ''), 'temporary app_migrator membership'],
    [bootstrap.replace(/-- end-state assertion[\s\S]*?\n\$\$;\n/, ''), 'end state'],
    [bootstrap.replace(/(-- end-state assertion[\s\S]*?\n\$\$;\n)(\nCOMMIT;\n)/, '$2$1'), 'end state'],
    [bootstrap.replace('COMMIT;', 'GRANT gate_owner TO app_api;\nCOMMIT;'), 'never be granted'],
    [bootstrap.replace('COMMIT;', 'GRANT app_migrator TO app_worker;\nCOMMIT;'), 'never be granted'],
  ]
  for (const [sql, fragment] of cases) {
    const problems = checkBootstrapSql(sql, initRoles)
    assert.ok(has(problems, fragment), `${fragment}: ${problems}`)
  }
})

// --- owner CLI APP_ENV gate (review M1) ------------------------------------------------------

test('owner CLI: OWNER_APP_ENVS read from cli_admin.py refuses runtime envs; template sets no APP_ENV', () => {
  const envs = ownerAppEnvs(cliAdmin)
  assert.ok(envs, 'OWNER_APP_ENVS readable from cli_admin.py')
  assert.ok(envs.includes(''), 'unset APP_ENV accepted')
  assert.ok(!envs.includes('staging') && !envs.includes('production'))
  const owner = parseSectionedEnv(template).sections.get('owner-cli')
  assert.ok(owner.every((e) => e.name !== 'APP_ENV'), '[owner-cli] must not set APP_ENV')
  assert.deepEqual(checkOwnerEnvGate(cliAdmin, template), [])
})

test('owner CLI: gate check fails on a CLI that accepts staging or a template that sets it', () => {
  const loose = cliAdmin.replace(/^(OWNER_APP_ENVS:\s*Final\s*=\s*frozenset\(\{)/m, '$1"staging", ')
  assert.ok(has(checkOwnerEnvGate(loose, template), 'allows staging'))
  assert.ok(has(checkOwnerEnvGate(cliAdmin, setVar(template, 'owner-cli', 'APP_ENV', 'staging')), 'leave APP_ENV unset'))
  assert.ok(has(checkOwnerEnvGate('nothing here', template), 'cannot read OWNER_APP_ENVS'))
})

// --- vercel strict shape (review L5) ---------------------------------------------------------

test('vercel: only the expected keys, rewrites and header blocks are allowed', () => {
  const cases = [
    [(c) => { c.redirects = [{ source: '/a', destination: 'https://evil.invalid', permanent: false }] }, 'redirects'],
    [(c) => { c.routes = [] }, 'routes'],
    [(c) => { c.rewrites.push({ source: '/x', destination: '/admin.html' }) }, 'exactly two rewrites'],
    [(c) => { c.rewrites[1].destination = '/other.html' }, 'fallback'],
    [(c) => { c.rewrites[0].destination = 'https://user:pw@h.invalid/api/:path*' }, 'userinfo'],
    [(c) => { c.rewrites[0].has = [{ type: 'header', key: 'x' }] }, 'only have source and destination'],
    [(c) => { c.headers.push({ source: '/assets/(.*)', headers: [{ key: 'X-Debug', value: '1' }] }) }, 'exactly two header blocks'],
    [(c) => { c.headers[0].missing = [{ type: 'header', key: 'x' }] }, 'no has/missing'],
    [(c) => { c.headers[0].headers.push({ key: 'X-Frame-Options', value: 'ALLOWALL' }) }, 'unexpected SPA header'],
    [(c) => { c.headers[1].headers.push({ key: 'Cache-Control', value: 'public' }) }, 'only Strict-Transport-Security'],
  ]
  for (const [fn, fragment] of cases) {
    const problems = checkVercel(mutate(fn), { hsts })
    assert.ok(has(problems, fragment), `${fragment}: ${problems}`)
  }
})

// --- SMTP port and TLS mode (review L7) ------------------------------------------------------

test('filled: SMTP_PORT 465 must go with implicit TLS and vice versa', () => {
  const env = filledEnv()
  const both = (port, tls) => {
    let e = setVar(setVar(env, 'api', 'SMTP_PORT', port), 'worker', 'SMTP_PORT', port)
    e = setVar(setVar(e, 'api', 'SMTP_TLS', tls), 'worker', 'SMTP_TLS', tls)
    return checkEnvFilled(e)
  }
  assert.ok(has(both('465', 'starttls'), 'SMTP_PORT 465'))
  assert.ok(has(both('587', 'implicit'), 'SMTP_PORT 465'))
  assert.deepEqual(both('465', 'implicit'), [])
  assert.deepEqual(both('587', 'starttls'), [])
})

// --- EMAIL_ADAPTER=disabled and READYZ_ALLOW_DB_AHEAD (backend RG5 follow-up) -----------------

function disabledVariant(text) {
  let out = text
    .split('\n')
    .filter((l) => !/^SMTP_[A-Z_]+=/.test(l))
    .join('\n')
  out = setVar(out, 'api', 'EMAIL_ADAPTER', 'disabled')
  return setVar(out, 'worker', 'EMAIL_ADAPTER', 'disabled')
}

test('disabled email: template and filled copies without any SMTP_* pass', () => {
  assert.deepEqual(checkEnvTemplate(disabledVariant(template)), [])
  assert.deepEqual(checkEnvFilled(disabledVariant(filledEnv())), [])
})

test('disabled email: any SMTP_* present is refused (api and worker, secrets included)', () => {
  const t = disabledVariant(template)
  assert.ok(has(checkEnvTemplate(setVar(t, 'api', 'SMTP_HOST', '<h [B-04]>')), '[api] SMTP_HOST must be absent when EMAIL_ADAPTER=disabled'))
  assert.ok(has(checkEnvTemplate(setVar(t, 'worker', 'SMTP_PASSWORD', '<p [B-04]>')), '[worker] SMTP_PASSWORD must be absent'))
  const f = disabledVariant(filledEnv())
  assert.ok(has(checkEnvFilled(setVar(f, 'worker', 'SMTP_USERNAME', 'oos-staging')), 'must be absent when EMAIL_ADAPTER=disabled'))
  // the API never takes SMTP_PASSWORD, whatever the adapter
  assert.ok(has(checkEnvFilled(setVar(f, 'api', 'SMTP_PASSWORD', rnd())), '[api] SMTP_PASSWORD is refused'))
})

test('smtp email: SMTP settings stay required; adapters must agree; dev/unknown adapters refused', () => {
  assert.ok(has(checkEnvTemplate(setVar(template, 'api', 'SMTP_HOST', null)), '[api] SMTP_HOST is required when EMAIL_ADAPTER=smtp'))
  assert.ok(has(checkEnvTemplate(setVar(template, 'worker', 'SMTP_PASSWORD', null)), '[worker] SMTP_PASSWORD is required when EMAIL_ADAPTER=smtp'))
  assert.ok(has(checkEnvTemplate(setVar(template, 'worker', 'EMAIL_ADAPTER', 'disabled')), 'EMAIL_ADAPTER differs'))
  for (const value of ['outbox', 'none', 'Disabled']) {
    assert.ok(has(checkEnvTemplate(setVar(template, 'api', 'EMAIL_ADAPTER', value)), 'EMAIL_ADAPTER must be one of'), value)
  }
  assert.ok(has(checkEnvTemplate(setVar(disabledVariant(template), 'api', 'APP_ENV', 'production')), 'APP_ENV must be one of'))
})

test('READYZ_ALLOW_DB_AHEAD: optional true/false on the API only', () => {
  assert.deepEqual(checkEnvTemplate(setVar(template, 'api', 'READYZ_ALLOW_DB_AHEAD', 'true')), [])
  assert.deepEqual(checkEnvFilled(setVar(filledEnv(), 'api', 'READYZ_ALLOW_DB_AHEAD', 'false')), [])
  assert.ok(has(checkEnvTemplate(setVar(template, 'api', 'READYZ_ALLOW_DB_AHEAD', 'yes')), 'READYZ_ALLOW_DB_AHEAD must be one of'))
  assert.ok(has(checkEnvTemplate(setVar(template, 'worker', 'READYZ_ALLOW_DB_AHEAD', 'true')), '[worker] READYZ_ALLOW_DB_AHEAD is refused'))
})
