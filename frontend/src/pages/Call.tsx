import { useParams } from 'react-router'

// Placeholder: the elder call page gets wired to the live voice loop in step 2.
export default function Call() {
  const { elderId } = useParams()
  return (
    <div className="flex min-h-full flex-col items-center justify-center gap-6 p-6">
      <h1 className="text-2xl font-semibold text-navy">RozCare</h1>
      <p className="text-navy/60">elder: {elderId}</p>
      <button
        type="button"
        disabled
        className="h-40 w-40 rounded-full bg-indigo text-xl font-semibold text-white opacity-50"
      >
        Call RozCare
      </button>
    </div>
  )
}
