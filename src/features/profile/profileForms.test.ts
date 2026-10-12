/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { decodeProfile } from '../../api/profile.ts'
import { cleanPlainText } from '../../lib/safeContent.ts'
import { buildFactBody, buildPreferencesBody, emptyDraft, factToDraft, preferencesToDraft } from './profileForms.ts'

test('fact body: required fields, null for cleared optionals, no source field', () => {
  const missing = buildFactBody('experiences', emptyDraft('experiences'))
  assert.equal(missing.ok, false)
  if (!missing.ok) assert.deepEqual(Object.keys(missing.errors).sort(), ['company', 'start_date', 'title'])
  const ok = buildFactBody('experiences', { title: ' Engineer ', company: 'Example', start_date: '2020-01-01', end_date: '', description: '' })
  assert.equal(ok.ok, true)
  if (ok.ok) {
    assert.equal(ok.body.title, 'Engineer')
    assert.equal(ok.body.end_date, null)
    assert.equal('source' in ok.body, false)
  }
})

test('fact body: dates must be real and ordered; URLs http/https only', () => {
  const r1 = buildFactBody('experiences', { title: 'a', company: 'b', start_date: '2021-02-30', end_date: '' })
  assert.equal(r1.ok, false)
  const r2 = buildFactBody('experiences', { title: 'a', company: 'b', start_date: '2021-02-01', end_date: '2020-01-01' })
  assert.ok(!r2.ok && 'end_date' in r2.errors)
  for (const url of ['javascript:alert(1)', 'ftp://example.com', 'example.com', 'https://u:p@example.com']) {
    const r = buildFactBody('links', { label: 'x', url })
    assert.equal(r.ok, false, url)
  }
  assert.equal(buildFactBody('links', { label: 'x', url: 'https://example.com/me' }).ok, true)
})

test('fact body: numbers and lists', () => {
  const skill = buildFactBody('skills', { name: 'Go', level: '', years: '2.5' })
  assert.ok(skill.ok && skill.body.years === 2.5)
  assert.equal(buildFactBody('skills', { name: 'Go', years: '-1' }).ok, false)
  assert.equal(buildFactBody('skills', { name: 'Go', years: '1e3' }).ok, false)
  const project = buildFactBody('projects', { name: 'p', skills: 'go, rust, go,, ' })
  assert.ok(project.ok && JSON.stringify(project.body.skills) === '["go","rust"]')
})

test('draft round-trip from a decoded fact', () => {
  const draft = factToDraft('projects', { id: 'p1', source: 'user_entered', values: { name: 'p', description: null, url: null, skills: ['a', 'b'] } })
  assert.equal(draft.skills, 'a, b')
  assert.equal(draft.url, '')
})

const BASE = preferencesToDraft(decodeProfile({ preferences: {} }).preferences)

test('preferences: salary needs currency and period together, min <= max', () => {
  const r1 = buildPreferencesBody({ ...BASE, salaryMin: '50000' })
  assert.ok(!r1.ok && 'salaryCurrency' in r1.errors && 'salaryPeriod' in r1.errors)
  const r2 = buildPreferencesBody({ ...BASE, salaryMin: '90000', salaryMax: '80000', salaryCurrency: 'usd', salaryPeriod: 'year' })
  assert.ok(!r2.ok && 'salaryMax' in r2.errors)
  const r3 = buildPreferencesBody({ ...BASE, salaryMin: '50000', salaryCurrency: 'usd', salaryPeriod: 'year' })
  assert.ok(r3.ok && r3.body.salary_currency === 'USD' && r3.body.salary_min === 50000 && r3.body.salary_max === null)
  const r4 = buildPreferencesBody({ ...BASE, salaryCurrency: 'USD' })
  assert.ok(!r4.ok && 'salaryMin' in r4.errors)
})

test('preferences: empty fields clear (null), countries are ISO codes', () => {
  const r = buildPreferencesBody(BASE)
  assert.ok(r.ok)
  if (r.ok) {
    assert.equal(r.body.seniority, null)
    assert.equal(r.body.sponsorship_needed, null)
    assert.deepEqual(r.body.target_countries, [])
  }
  const bad = buildPreferencesBody({ ...BASE, targetCountries: 'ke, Germany', currentCountry: 'Kenya' })
  assert.ok(!bad.ok && 'targetCountries' in bad.errors && 'currentCountry' in bad.errors)
  const good = buildPreferencesBody({ ...BASE, targetCountries: 'ke de', currentCountry: 'ng', seniority: 'mid', sponsorshipNeeded: 'unsure' })
  assert.ok(good.ok && JSON.stringify(good.body.target_countries) === '["KE","DE"]' && good.body.current_country === 'NG')
  assert.equal(buildPreferencesBody({ ...BASE, seniority: 'god' }).ok, false)
})

test('plain untrusted text is cleaned: controls, bidi overrides, length', () => {
  assert.equal(cleanPlainText('  Senior\u202e Engineer\u0000\n<script>  '), 'Senior Engineer <script>')
  assert.equal(cleanPlainText('a'.repeat(20), 5), 'aaaaa…')
  assert.equal(cleanPlainText('\u200bok'), 'ok')
})
