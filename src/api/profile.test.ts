/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { decodeFact, decodeFacts, decodeProfile } from './profile.ts'

const PROFILE = {
  preferences: {
    display_name: 'Ada',
    headline: null,
    seniority: 'senior',
    role_preferences: ['backend engineer'],
    work_arrangements: ['worldwide_remote', 'country_remote'],
    salary_currency: 'USD',
    salary_min: '90000.00',
    salary_max: null,
    salary_period: 'year',
    target_countries: ['DE'],
    relocation: 'conditional',
    sponsorship_needed: 'no',
    languages: ['English'],
    current_country: 'KE',
  },
  counts: { skills: 3, links: 0 },
  completeness: { missing: [{ field: 'experiences', impact: 'Seniority cannot be checked against your history.' }] },
  profile_revision: 7,
}

test('profile decoder (EP-PROF-01)', () => {
  const p = decodeProfile(PROFILE)
  assert.equal(p.preferences.salaryMin, 90000)
  assert.equal(p.preferences.sponsorshipNeeded, 'no')
  assert.deepEqual(p.counts, { skills: 3, links: 0 })
  assert.equal(p.missing[0]?.field, 'experiences')
  assert.equal(p.profileRevision, 7)
})

test('profile decoder: empty preferences are all null/empty; bad enums are rejected', () => {
  const p = decodeProfile({ preferences: {} })
  assert.equal(p.preferences.seniority, null)
  assert.deepEqual(p.preferences.workArrangements, [])
  assert.deepEqual(p.missing, [])
  assert.throws(() => decodeProfile({ preferences: { seniority: 'wizard' } }))
  assert.throws(() => decodeProfile({ preferences: { current_country: 'Kenya' } }))
  assert.throws(() => decodeProfile({}))
})

test('fact decoder: required fields, source, unknown source is least trusted', () => {
  const fact = decodeFact('experiences', {
    id: 'f1',
    source: 'user_entered',
    title: 'Engineer',
    company: 'Example',
    start_date: '2020-01-01',
    end_date: null,
    description: '',
  })
  assert.equal(fact.values.title, 'Engineer')
  assert.equal(fact.values.end_date, null)
  assert.equal(decodeFact('links', { id: 'l1', source: 'admin_set', label: 'Site', url: 'https://example.com' }).source, 'resume_extracted')
  assert.throws(() => decodeFact('links', { id: 'l1', source: 'user_entered', label: 'Site' }))
  assert.throws(() => decodeFact('experiences', { id: 'f1', title: 'x', company: 'y', start_date: '01/02/2020' }))
  assert.equal(decodeFacts('skills', [{ id: 's1', source: 'user_entered', name: 'Go', years: '2.5' }])[0]?.values.years, 2.5)
})
