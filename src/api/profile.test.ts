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

test('profile and facts: bodies as backend/app/profile/service.py returns them', () => {
  const p = decodeProfile({
    preferences: {
      display_name: null,
      headline: null,
      seniority: null,
      role_preferences: [],
      work_arrangements: [],
      salary_currency: null,
      salary_min: null,
      salary_max: null,
      salary_period: null,
      target_countries: [],
      relocation: null,
      sponsorship_needed: null,
      languages: [],
      current_country: null,
    },
    counts: { skills: 0, experiences: 0, educations: 0, projects: 0, credentials: 0, links: 0 },
    completeness: { missing: [{ field: 'skills', impact: 'Skill fit cannot be scored, so the fit score uses fewer components.' }] },
    profile_revision: 0,
  })
  assert.equal(p.counts.educations, 0)
  assert.equal(p.profileRevision, 0)
  // Fact out models carry created_at/updated_at (ignored) and a numeric(4,1) decimal string.
  const skill = decodeFact('skills', {
    id: '3f1c2d9e-0000-4000-8000-0000000000aa',
    source: 'user_entered',
    created_at: '2026-10-12T08:00:00.123456+00:00',
    updated_at: '2026-10-12T08:00:00.123456+00:00',
    name: 'Python',
    level: null,
    years: '4.0',
  })
  assert.equal(skill.values.years, 4)
  const project = decodeFact('projects', {
    id: '3f1c2d9e-0000-4000-8000-0000000000ab',
    source: 'user_entered',
    created_at: '2026-10-12T08:00:00+00:00',
    updated_at: '2026-10-12T08:00:00+00:00',
    name: 'Site',
    description: null,
    url: null,
    skills: [],
  })
  assert.deepEqual(project.values.skills, [])
})
