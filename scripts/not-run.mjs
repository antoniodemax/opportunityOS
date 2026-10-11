// Loud placeholder for scripts whose tool is not approved/installed (P1-T03A).
// Always exits 1; never exits 0. Usage: node scripts/not-run.mjs <tool>
const tool = process.argv[2] ?? 'tool'
console.error(`NOT RUN: ${tool} not approved/installed (DECISIONS.md D-002)`)
process.exit(1)
