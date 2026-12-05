export type Health = { status: string; live_model: string }

export async function getHealth(): Promise<Health> {
  const resp = await fetch('/api/health')
  if (!resp.ok) throw new Error(`health ${resp.status}`)
  return resp.json() as Promise<Health>
}
