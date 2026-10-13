// Save a JSON document as a file the user downloads. Browser-only.
// The data goes Blob -> object URL -> temporary <a download>; nothing is written to web storage
// and the object URL is revoked shortly after the click (immediate revocation can cancel the
// download in some browsers, so it is deferred).

const REVOKE_AFTER_MS = 10_000

export function downloadJson(fileName: string, value: unknown): void {
  const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  try {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = fileName
    anchor.hidden = true
    document.body.append(anchor)
    anchor.click()
    anchor.remove()
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), REVOKE_AFTER_MS)
  }
}
