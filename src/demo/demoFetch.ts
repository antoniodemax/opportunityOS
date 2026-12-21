// Demo mode only (VITE_DEMO_MODE=1, the public portfolio build on Vercel).
// An in-browser stand-in for the FastAPI backend: answers the same /api/v1 routes with
// sample data so the real UI, API client and decoders run unchanged. No network calls, no
// real accounts, nothing persisted beyond the page's memory. Never used in a normal build.

const now = Date.now()
const iso = (daysAgo: number) => new Date(now - daysAgo * 86_400_000).toISOString()
const HASH = 'a'.repeat(64)
const CSRF = 'demo-csrf-token-0123456789abcdef'

const SOURCE = {
  key: 'demo',
  name: 'Sample data',
  attribution_text: 'Sample listings for the Opportunity OS demo; not real vacancies.',
  last_success_at: iso(0),
  stale: false,
}

interface DemoJob {
  id: string
  title: string
  company: string
  locations: string[]
  work_arrangement: string
  country_restrictions: string[]
  posted_days: number
  freshness: string
  salary: { min: number; max: number; currency: string; period: string } | null
  sponsorship_status: string
  score: number
  eligibility: 'eligible' | 'ineligible' | 'unknown'
  matched: string[]
  missing: string[]
  summary: string
}

const JOBS: DemoJob[] = [
  {
    id: 'job-001', title: 'Senior Frontend Engineer (React)', company: 'Savanna Pay',
    locations: ['Nairobi, Kenya'], work_arrangement: 'hybrid', country_restrictions: ['KE'],
    posted_days: 1, freshness: 'fresh', salary: { min: 350000, max: 500000, currency: 'KES', period: 'month' },
    sponsorship_status: 'unstated', score: 88, eligibility: 'eligible',
    matched: ['React', 'TypeScript', 'Tailwind CSS'], missing: ['GraphQL'],
    summary: 'Build the merchant dashboard for a fast-growing East African payments company.',
  },
  {
    id: 'job-002', title: 'Full-Stack Developer (Python/React)', company: 'Kilimo Data',
    locations: ['Remote (Africa)'], work_arrangement: 'country_remote', country_restrictions: ['KE', 'UG', 'TZ', 'RW'],
    posted_days: 3, freshness: 'fresh', salary: { min: 2500, max: 4000, currency: 'USD', period: 'month' },
    sponsorship_status: 'unstated', score: 82, eligibility: 'eligible',
    matched: ['Python', 'FastAPI', 'React', 'PostgreSQL'], missing: ['Kubernetes'],
    summary: 'Agritech data platform serving smallholder farmers across East Africa.',
  },
  {
    id: 'job-003', title: 'Backend Engineer, Payments', company: 'Remote Labs Inc.',
    locations: ['Worldwide'], work_arrangement: 'worldwide_remote', country_restrictions: [],
    posted_days: 2, freshness: 'fresh', salary: { min: 70000, max: 95000, currency: 'USD', period: 'year' },
    sponsorship_status: 'unknown', score: 74, eligibility: 'eligible',
    matched: ['Python', 'PostgreSQL', 'REST APIs'], missing: ['Go', 'Kafka'],
    summary: 'Fully remote, async-first team building payment infrastructure.',
  },
  {
    id: 'job-004', title: 'Software Engineer II', company: 'Northwind Cloud',
    locations: ['Remote (US only)'], work_arrangement: 'country_remote', country_restrictions: ['US'],
    posted_days: 5, freshness: 'fresh', salary: null,
    sponsorship_status: 'unavailable', score: 69, eligibility: 'ineligible',
    matched: ['TypeScript', 'Node.js'], missing: ['AWS'],
    summary: 'US-only remote role. Shown so you can see how ineligibility is explained.',
  },
  {
    id: 'job-005', title: 'Mobile Developer (React Native)', company: 'Matatu Moves',
    locations: ['Nairobi, Kenya'], work_arrangement: 'onsite', country_restrictions: ['KE'],
    posted_days: 9, freshness: 'stale', salary: { min: 200000, max: 300000, currency: 'KES', period: 'month' },
    sponsorship_status: 'unstated', score: 61, eligibility: 'eligible',
    matched: ['React', 'TypeScript'], missing: ['React Native', 'Swift'],
    summary: 'Commuter app for Nairobi transit. Listing not re-confirmed recently.',
  },
  {
    id: 'job-006', title: 'DevOps Engineer', company: 'Lake Victoria Tech',
    locations: ['Kampala, Uganda'], work_arrangement: 'remote_region_unstated', country_restrictions: [],
    posted_days: 4, freshness: 'fresh', salary: null,
    sponsorship_status: 'unstated', score: 55, eligibility: 'unknown',
    matched: ['Docker', 'GitHub Actions'], missing: ['Terraform', 'Kubernetes'],
    summary: 'Remote region is not stated, so eligibility is shown as unknown, never guessed.',
  },
]

const state = new Map<string, { saved: boolean; dismissed: boolean }>()
let signedIn = true
let nextFactId = 100
const facts: Record<string, Array<Record<string, unknown>>> = {
  skills: [
    { id: 'f-1', name: 'React', level: 'advanced', years: 4 },
    { id: 'f-2', name: 'TypeScript', level: 'advanced', years: 4 },
    { id: 'f-3', name: 'Python', level: 'working knowledge', years: 3 },
    { id: 'f-4', name: 'PostgreSQL', level: 'working knowledge', years: 3 },
  ],
  experiences: [
    { id: 'f-5', title: 'Frontend Developer', company: 'Duka Digital', start_date: '2022-03-01', end_date: null, description: 'Built the React storefront and checkout used by 40 merchants.' },
  ],
  educations: [
    { id: 'f-6', institution: 'University of Nairobi', credential: 'BSc', field: 'Computer Science', start_date: '2017-09-01', end_date: '2021-07-01' },
  ],
  projects: [
    { id: 'f-7', name: 'Opportunity OS', description: 'Personal job search dashboard.', url: 'https://github.com/antoniodemax/opportunityOS', skills: ['React', 'FastAPI', 'PostgreSQL'] },
  ],
  credentials: [],
  links: [],
}
let preferences: Record<string, unknown> = {
  display_name: 'Demo User',
  headline: 'Full-stack developer, Nairobi',
  seniority: 'mid',
  role_preferences: ['Frontend Engineer', 'Full-Stack Developer'],
  work_arrangements: ['worldwide_remote', 'country_remote', 'hybrid'],
  salary_currency: 'USD',
  salary_min: 2000,
  salary_max: null,
  salary_period: 'month',
  target_countries: ['KE', 'UG', 'TZ', 'RW'],
  relocation: 'conditional',
  sponsorship_needed: 'no',
  languages: ['English', 'Swahili'],
  current_country: 'KE',
}

const user = { id: 'demo-user', email: 'demo@opportunityos.app', role: 'user', email_verified: true }
const session = () => ({ user, csrf_token: CSRF, email_verified: true, policy_acceptance_required: false })
const stateOf = (id: string) => state.get(id) ?? { saved: false, dismissed: false }

function fit(job: DemoJob) {
  return {
    score: job.score,
    algo_version: 'demo-1',
    high_fit_threshold: 70,
    scored_components: ['skills', 'arrangement', 'salary'],
    unscored: [],
    components: [
      { name: 'skills', weight: 60, scored: true, value: job.score, matched: job.matched, missing: job.missing,
        evidence: [{ source: 'job_description', quote: `Required: ${[...job.matched, ...job.missing].join(', ')}`, url: null }],
        note: `${job.matched.length} of ${job.matched.length + job.missing.length} listed skills are in your profile.` },
      { name: 'arrangement', weight: 25, scored: true, value: job.work_arrangement === 'onsite' ? 40 : 100, matched: [], missing: [], evidence: [],
        note: `Work arrangement: ${job.work_arrangement.replaceAll('_', ' ')}.` },
      { name: 'salary', weight: 15, scored: job.salary !== null, value: job.salary === null ? null : 80, matched: [], missing: [], evidence: [],
        note: job.salary === null ? 'No salary published; not scored.' : 'Published range overlaps your minimum.' },
    ],
  }
}

function eligibility(job: DemoJob) {
  const restricted = job.country_restrictions.length > 0
  const status = job.eligibility === 'unknown' ? 'unknown' : restricted ? (job.country_restrictions.includes('KE') ? 'eligible' : 'ineligible') : 'eligible'
  return {
    overall: job.eligibility,
    constraints: [
      { name: 'location', status,
        evidence: restricted ? [{ source: 'job_posting', quote: `Open to: ${job.country_restrictions.join(', ')}`, url: null }] : [],
        note: job.eligibility === 'unknown' ? 'The listing does not say which countries can apply.' : restricted ? 'Checked against your current country (KE).' : 'Open worldwide.' },
      { name: 'sponsorship', status: 'not_applicable', evidence: [], note: 'You said you do not need visa sponsorship.' },
    ],
  }
}

function listItem(job: DemoJob) {
  return {
    id: job.id, title: job.title, company: job.company, locations: job.locations,
    work_arrangement: job.work_arrangement, country_restrictions: job.country_restrictions,
    posted_at: iso(job.posted_days), fetched_at: iso(0), freshness: job.freshness, source: SOURCE,
    canonical_url: `https://example.com/jobs/${job.id}`, salary: job.salary,
    sponsorship_status: job.sponsorship_status, state: stateOf(job.id),
    fit: { score: job.score, algo_version: 'demo-1', scored_components: ['skills', 'arrangement', 'salary'], unscored: [] },
    eligibility_summary: job.eligibility,
  }
}

function detail(job: DemoJob) {
  return {
    ...listItem(job),
    arrangement_evidence: [{ source: 'job_posting', quote: job.locations.join('; '), url: null }],
    sources: [SOURCE],
    apply_url: `https://example.com/jobs/${job.id}/apply`,
    sponsorship: { status: job.sponsorship_status, evidence_quote: null, evidence_url: null },
    algo_version: 'demo-1', profile_revision: 1, fit: fit(job), eligibility: eligibility(job),
    description_sanitized: {
      blocks: [
        { type: 'paragraph', children: [{ type: 'text', text: job.summary }] },
        { type: 'heading', level: 3, children: [{ type: 'text', text: 'What you will work with' }] },
        { type: 'list', ordered: false, items: [...job.matched, ...job.missing].map((s) => ({ children: [{ type: 'text', text: s }] })) },
        { type: 'paragraph', children: [{ type: 'emphasis', children: [{ type: 'text', text: 'Sample listing for the demo. Not a real vacancy.' }] }] },
      ],
    },
  }
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', 'X-Request-Id': 'demo' } })
}
const noContent = () => new Response(null, { status: 204 })
const error = (status: number, code: string, message: string) => json(status, { error: { code, message, request_id: 'demo' } })

function profile() {
  const counts: Record<string, number> = {}
  for (const [k, v] of Object.entries(facts)) counts[k] = v.length
  return { preferences, counts, completeness: { missing: [{ field: 'credentials', impact: 'Add certificates to strengthen matches that ask for them.' }, { field: 'links', impact: 'Add a portfolio or GitHub link for recruiters.' }] }, profile_revision: 1 }
}

function listJobs(params: URLSearchParams) {
  const view = params.get('state')
  const q = (params.get('q') ?? '').toLowerCase()
  const items = JOBS.filter((j) => {
    const s = stateOf(j.id)
    if (view === 'saved' && !s.saved) return false
    if (view === 'dismissed' && !s.dismissed) return false
    if (view !== 'all' && view !== 'dismissed' && s.dismissed) return false
    if (q !== '' && !`${j.title} ${j.company} ${j.summary}`.toLowerCase().includes(q)) return false
    return true
  })
  if (params.get('sort') === 'newest') items.sort((a, b) => a.posted_days - b.posted_days)
  else items.sort((a, b) => b.score - a.score)
  return { items: items.map(listItem), next_cursor: null, approx_total: items.length, partial: false, sort_note: null }
}

async function readBody(init?: RequestInit): Promise<Record<string, unknown>> {
  if (typeof init?.body !== 'string') return {}
  try {
    const parsed: unknown = JSON.parse(init.body)
    return typeof parsed === 'object' && parsed !== null ? (parsed as Record<string, unknown>) : {}
  } catch {
    return {}
  }
}

export const demoFetch: typeof fetch = async (input, init) => {
  const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url, 'https://demo.local')
  const method = (init?.method ?? 'GET').toUpperCase()
  const path = url.pathname.replace(/^\/api\/v1/, '')
  const parts = path.split('/').filter(Boolean)
  await new Promise((r) => setTimeout(r, 150)) // feel like a network call

  if (path === '/meta/features') {
    return json(200, { registration_mode: 'closed', email: false, admin_api: false, ai: false, sources: ['demo'], policy_versions: { terms: '1.0', privacy: '1.0' } })
  }
  if (path === '/policies/current') {
    return json(200, { policies: [
      { kind: 'terms', version: '1.0', effective_at: iso(30), url: '/policies/terms/1.0', content_hash: HASH },
      { kind: 'privacy', version: '1.0', effective_at: iso(30), url: '/policies/privacy/1.0', content_hash: HASH },
    ] })
  }
  if (parts[0] === 'policies' && parts.length === 3) {
    return json(200, { kind: parts[1], version: parts[2], effective_at: iso(30), is_current: true, content_hash: HASH, draft: true,
      text: 'DRAFT, not legal advice.\n\nThis is a portfolio demo of Opportunity OS. It runs entirely in your browser with sample data. Nothing you enter is sent to a server or stored.' })
  }
  if (path === '/auth/session') return signedIn ? json(200, session()) : error(401, 'UNAUTHENTICATED', 'Not signed in.')
  if (path === '/auth/login' && method === 'POST') {
    signedIn = true
    return json(200, session())
  }
  if (path === '/auth/logout') {
    signedIn = false
    return noContent()
  }
  if (path === '/auth/reauth') return noContent()
  if (parts[0] === 'auth') return error(403, 'DEMO_MODE', 'Not available in the demo. Use "Sign in" with any email and password.')
  if (!signedIn) return error(401, 'UNAUTHENTICATED', 'Not signed in.')

  if (path === '/jobs') return json(200, listJobs(url.searchParams))
  if (parts[0] === 'jobs' && parts[1] !== undefined) {
    const job = JOBS.find((j) => j.id === parts[1])
    if (job === undefined) return error(404, 'NOT_FOUND', 'Job not found.')
    if (parts.length === 2) return json(200, detail(job))
    if (parts[2] === 'match') return json(200, { algo_version: 'demo-1', profile_revision: 1, fit: fit(job), eligibility: eligibility(job) })
    if (parts[2] === 'state' && method === 'PUT') {
      const body = await readBody(init)
      state.set(job.id, { saved: body.saved === true, dismissed: body.dismissed === true })
      return noContent()
    }
    if (parts[2] === 'reports') return json(201, { id: 'report-demo' })
  }

  if (path === '/me/profile') {
    if (method === 'PATCH') preferences = { ...preferences, ...(await readBody(init)) }
    return json(200, profile())
  }
  if (parts[0] === 'me' && parts[1] === 'profile' && parts[2] !== undefined) {
    const list = facts[parts[2]]
    if (list === undefined) return error(404, 'NOT_FOUND', 'Unknown collection.')
    if (parts.length === 3 && method === 'GET') return json(200, list)
    if (parts.length === 3 && method === 'POST') {
      const fact = { ...(await readBody(init)), id: `f-${nextFactId++}` }
      list.push(fact)
      return json(201, fact)
    }
    const index = list.findIndex((f) => f.id === parts[3])
    if (index < 0) return error(404, 'NOT_FOUND', 'Fact not found.')
    if (method === 'DELETE') {
      list.splice(index, 1)
      return noContent()
    }
    list[index] = { ...list[index], ...(await readBody(init)), id: parts[3] }
    return json(200, list[index])
  }
  if (path === '/me/policy-acceptances') {
    if (method === 'POST') return noContent()
    return json(200, { items: [
      { kind: 'terms', version: '1.0', content_hash: HASH, accepted_at: iso(1) },
      { kind: 'privacy', version: '1.0', content_hash: HASH, accepted_at: iso(1) },
    ] })
  }
  if (path === '/me/export') {
    return json(200, { format: 'opportunity-os-export', version: 1, exported_at: new Date().toISOString(), profile: profile(), facts })
  }
  if (path.startsWith('/me/deletion')) return error(403, 'DEMO_MODE', 'Account deletion is disabled in the demo.')
  return error(404, 'NOT_FOUND', 'Not available in the demo.')
}
