#!/usr/bin/env bash
# verify_jobicy_terms.sh
#
# Re-checks, against PUBLIC Jobicy URLs only, the facts docs/INTEGRATIONS.md and
# docs/sources/jobicy.md rely on. Needs only: curl, sha256sum, grep, jq.
# No secrets, no account, no API key. Makes 4 GET requests per run
# (be polite: do not loop this script; Jobicy asks for at most one automated pass/hour).
#
# Prints PASS or FAIL per check. Exit code 0 only if every check passes.
# This script does NOT replace the owner reading the binding Terms of Service
# in a browser (docs/DECISIONS.md D-001). The terms-of-use check is expected to FAIL until
# Jobicy stops returning 403 to curl; that FAIL means "owner action still open".
#
# Usage: scripts/verify_jobicy_terms.sh [expected_key_sentences_sha256]
#   With an argument, the digest check compares to it.
#   Without one, it compares to the digest recorded in
#   docs/research/jobicy-terms-snapshot-2026-10-11.md if that file has a line
#   starting "key_sentences_sha256:".

set -u
UA="opportunity-os-terms-check/1.0 (manual verification script)"
DOC_URL="https://jobicy.com/jobs-rss-feed"
API_URL="https://jobicy.com/api/v2/remote-jobs?count=1"
STATUS_URL="https://jobicy.com/api/v2/remote-jobs/status?ids=1"
TERMS_URL="https://jobicy.com/terms-of-use"

for bin in curl sha256sum grep jq; do
  command -v "$bin" >/dev/null 2>&1 || { echo "FAIL prerequisite: '$bin' not found"; exit 2; }
done

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FAILS=0
pass() { echo "PASS $1"; }
fail() { echo "FAIL $1"; FAILS=$((FAILS + 1)); }
check_grep() { # name, fixed-string, file
  if grep -qiF -- "$2" "$3"; then pass "$1"; else fail "$1 (sentence not found: \"$2\")"; fi
}

# 1. Docs page reachable
code=$(curl -sS -A "$UA" -o "$TMP/doc.html" -w '%{http_code}' --max-time 30 "$DOC_URL" 2>"$TMP/err") || true
if [ "$code" = "200" ]; then pass "1 docs page HTTP 200 ($DOC_URL)"; else fail "1 docs page HTTP $code ($DOC_URL) $(head -c 120 "$TMP/err")"; fi

# 2..N Key sentences the register relies on. Page text = HTML with tags replaced by spaces and whitespace
# collapsed (so inline markup does not break matches). Matching is case-insensitive, fixed-string.
# The raw page body is NOT hashed: it embeds per-request nonces and differs on every fetch (observed 2026-10-11).
sed -e 's/<[^>]*>/ /g' -e 's/&nbsp;/ /g' -e 's/&amp;/\&/g' -e "s/&#039;/'/g" -e "s/&#8217;/'/g" "$TMP/doc.html" | tr -s '[:space:]' ' ' > "$TMP/doc.txt"
SENTENCES=(
  "You may use Jobicy listings in your own products and user experiences without requesting individual permission."
  "Keep Jobicy as the original source and preserve the canonical Jobicy job URL when displaying listings."
  "Do not present Jobicy listings as your own original job postings or remove source attribution."
  "Avoid excessive API requests and cache responses where appropriate"
  "Store only what your interface needs and retain the Jobicy listing URL."
  "No approval required for normal integrations"
  "Start a new automated pass no more than once per hour"
  "Handle HTTP 429 with deferred retry."
  "Public responses can be cached for 60 seconds."
  "defaults to 200 for public and Commercial requests"
  "limit the feed to publication dates within the last 7 days, with a 3-hour delay"
  "Treat jobDescription as HTML and sanitize it"
  "Changing filters, modifying a cursor, or using an expired cursor returns HTTP 400"
)
: > "$TMP/sentences.txt"
n=2
for s in "${SENTENCES[@]}"; do
  if grep -qiF -- "$s" "$TMP/doc.txt"; then
    pass "$n key sentence present: \"$s\""
    grep -oiF -- "$s" "$TMP/doc.txt" | head -n1 >> "$TMP/sentences.txt"
  else
    fail "$n key sentence MISSING or reworded: \"$s\" (re-read the page; update docs/sources/jobicy.md)"
  fi
  n=$((n + 1))
done

# Digest of the matched key sentences (stable across fetches, changes when any sentence is reworded)
actual=$(sha256sum "$TMP/sentences.txt" | cut -d' ' -f1)
echo "INFO key_sentences_sha256: $actual"
expected="${1:-}"
SNAP="$(dirname "$0")/../docs/research/jobicy-terms-snapshot-2026-10-11.md"
if [ -z "$expected" ] && [ -f "$SNAP" ]; then
  expected=$(grep -m1 '^key_sentences_sha256:' "$SNAP" | awk '{print $2}')
fi
if [ -z "$expected" ]; then
  fail "digest: no recorded hash to compare (pass one as argument or record it in docs/research/)"
elif [ "$expected" = "$actual" ]; then
  pass "digest: key-sentence digest equals recorded digest"
else
  fail "digest: key-sentence digest differs from recorded ($expected): wording changed, re-read the page and re-record"
fi

# 9. Binding Terms of Service readable by an agent? (expected FAIL while Jobicy returns 403)
tcode=$(curl -sS -A "$UA" -o "$TMP/terms.html" -w '%{http_code}' --max-time 30 "$TERMS_URL" 2>/dev/null) || tcode="curl-error"
if [ "$tcode" = "200" ]; then
  echo "INFO terms_of_use_sha256: $(sha256sum "$TMP/terms.html" | cut -d' ' -f1)"
  pass "9 terms-of-use readable by curl (HTTP 200): a human must STILL read and record it"
else
  fail "9 terms-of-use HTTP $tcode: OPEN, the owner must read it in a browser (docs/DECISIONS.md D-001)"
fi

# 10. Live API envelope
acode=$(curl -sS -A "$UA" -H 'Accept: application/json' -o "$TMP/api.json" -w '%{http_code}' --max-time 30 "$API_URL" 2>/dev/null) || acode="curl-error"
if [ "$acode" = "200" ] && jq -e . "$TMP/api.json" >/dev/null 2>&1; then
  pass "10a live API HTTP 200 and valid JSON"
  if jq -e '(.friendlyNotice // "") | test("credited"; "i")' "$TMP/api.json" >/dev/null; then
    pass "10b envelope friendlyNotice mentions crediting the source"
  else fail "10b envelope friendlyNotice missing or no longer mentions crediting"; fi
  if jq -e '.jobs | type == "array" and length >= 1' "$TMP/api.json" >/dev/null; then
    pass "10c jobs array non-empty"
    for f in id url jobTitle companyName jobGeo jobDescription pubDate; do
      if jq -e --arg f "$f" '.jobs[0] | has($f)' "$TMP/api.json" >/dev/null; then pass "10d job field present: $f"; else fail "10d job field missing: $f"; fi
    done
    if jq -e '.jobs[0] | (has("sponsorship") or has("visaSponsorship")) | not' "$TMP/api.json" >/dev/null; then
      pass "10e no sponsorship field in feed (sponsorship stays 'unstated')"
    else fail "10e feed now carries a sponsorship field: update docs/INTEGRATIONS.md and the adapter"; fi
    if jq -e '.jobs[0].url | startswith("https://jobicy.com/")' "$TMP/api.json" >/dev/null; then
      pass "10f free-tier url is a jobicy.com listing (apply_url stays null)"
    else fail "10f url is not a jobicy.com listing: re-read the paid/free url rules"; fi
  else fail "10c jobs array empty or missing"; fi
else
  fail "10 live API HTTP $acode or invalid JSON"
fi

# 11. Status endpoint reachable (one id; response shape is documented, we only check HTTP + JSON)
scode=$(curl -sS -A "$UA" -H 'Accept: application/json' -o "$TMP/status.json" -w '%{http_code}' --max-time 30 "$STATUS_URL" 2>/dev/null) || scode="curl-error"
if [ "$scode" = "200" ] && jq -e . "$TMP/status.json" >/dev/null 2>&1; then pass "11 status endpoint HTTP 200 and valid JSON"; else fail "11 status endpoint HTTP $scode or invalid JSON"; fi

echo "----"
if [ "$FAILS" -eq 0 ]; then echo "RESULT: all checks PASS"; exit 0; else echo "RESULT: $FAILS check(s) FAIL"; exit 1; fi
