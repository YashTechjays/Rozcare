import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { getHealth, type Health } from '../lib/api.ts'

// Placeholder: the three-column care console is built in step 5.
export default function Console() {
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getHealth().then(setHealth, (e: unknown) => setError(String(e)))
  }, [])

  return (
    <div className="min-h-full">
      <header className="bg-navy px-6 py-4 text-white">
        <h1 className="text-xl font-semibold">RozCare · Care console</h1>
      </header>
      <main className="space-y-4 p-6">
        <div className="border border-navy/15 p-4">
          <p className="text-sm text-navy/70">Backend</p>
          {health && (
            <p className="font-medium text-teal">
              {health.status} · live model <code>{health.live_model}</code>
            </p>
          )}
          {error && <p className="font-medium text-amber">unreachable: {error}</p>}
          {!health && !error && <p>checking…</p>}
        </div>
        <Link
          to="/call/demo"
          target="_blank"
          className="inline-block rounded-full bg-indigo px-5 py-2 font-medium text-white"
        >
          Start web call
        </Link>
      </main>
    </div>
  )
}
