import { Activity, BookOpen, HeartPulse, NotebookPen, Pencil, Phone, Pill as PillIcon, UserRound } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router'
import AppShell from '../components/AppShell.tsx'
import { Button, Card, Empty, ErrorBanner, Hero, LinkButton, Pill } from '../components/ui.tsx'
import {
  getConfig,
  getElderFull,
  getElderHistory,
  putProfile,
  type AppConfig,
  type ElderFull,
  type ElderHistory,
  type ElderProfile,
} from '../lib/api.ts'

const LANG = { hi: 'Hindi', en: 'English' } as const
const EMPTY: ElderProfile = { about: '', personality: [], likes: [], routines: [], talk_tips: [], worries: [], family: [] }
const LISTS = [
  ['personality', 'Personality'],
  ['likes', 'Likes'],
  ['routines', 'Daily routine'],
  ['talk_tips', 'How to talk'],
  ['worries', 'Worries'],
] as const

const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })
const lines = (text: string) => text.split('\n').map((s) => s.trim()).filter(Boolean)

export default function Person() {
  const { elderId = '' } = useParams()
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [elder, setElder] = useState<ElderFull | null>(null)
  const [history, setHistory] = useState<ElderHistory | null>(null)
  const [editing, setEditing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const [e, h] = await Promise.all([getElderFull(elderId), getElderHistory(elderId)])
      setElder(e)
      setHistory(h)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load this person')
    }
  }, [elderId])

  useEffect(() => {
    getConfig().then(setConfig, () => undefined)
  }, [])
  useEffect(() => {
    void load()
  }, [load])

  const profile = elder?.profile ?? EMPTY

  return (
    <AppShell config={config}>
      <div className="space-y-6">
        {error && <ErrorBanner>{error}</ErrorBanner>}
        {elder && (
          <Hero
            eyebrow="Elder profile"
            title={elder.name}
            aside={
              <LinkButton href={`/call/${elder.id}`} icon={Phone} tone="outline" title={`Start a web call for ${elder.name}`}>
                Start call
              </LinkButton>
            }
          >
            {elder.age} yrs · {elder.city} · {LANG[elder.language]} · call window {elder.call_window}. The agent reads this
            page before every call, so it talks to this person, not to a patient.
          </Hero>
        )}

        {elder && history && (
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-5">
            <div className="space-y-6 xl:col-span-2">
              <Card
                title="Profile"
                subtitle="Written by the family and care team"
                icon={UserRound}
                action={
                  editing ? undefined : (
                    <Button tone="outline" size="sm" icon={Pencil} onClick={() => setEditing(true)}>
                      Edit
                    </Button>
                  )
                }
              >
                {editing ? (
                  <ProfileForm
                    initial={profile}
                    onCancel={() => setEditing(false)}
                    onSave={async (p) => {
                      try {
                        await putProfile(elder.id, p)
                        setEditing(false)
                        await load()
                      } catch (err) {
                        setError(err instanceof Error ? err.message : 'Could not save')
                      }
                    }}
                  />
                ) : (
                  <ProfileView elder={elder} profile={profile} />
                )}
              </Card>
            </div>

            <div className="space-y-6 xl:col-span-3">
              <Card title={`Tablets, last ${history.days} days`} icon={PillIcon} flush>
                <Adherence history={history} />
              </Card>
              <Card title="Symptoms" subtitle="What was mentioned, and how often" icon={Activity} flush>
                <Symptoms history={history} />
              </Card>
              <Card title="Mood" subtitle="Score from 1 (low) to 5 (good), from the call" icon={HeartPulse}>
                <Mood history={history} />
              </Card>
            </div>

            <div className="xl:col-span-5">
              <Card title="Learned on calls" subtitle="Saved by the agent and used on the next call" icon={NotebookPen} flush>
                <Learned history={history} />
              </Card>
            </div>
          </div>
        )}
      </div>
    </AppShell>
  )
}

function Tags({ items }: { items: string[] }) {
  if (!items.length) return <span className="text-sm text-faint">Not filled in</span>
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map((x) => (
        <span key={x} className="rounded-full bg-subtle px-2.5 py-0.5 text-[13px] text-ink-soft">
          {x}
        </span>
      ))}
    </div>
  )
}

function ProfileView({ elder, profile }: { elder: ElderFull; profile: ElderProfile }) {
  return (
    <dl className="divide-y divide-line/70 text-sm">
      <Row label="About">{profile.about ? <p className="leading-relaxed text-ink-soft">{profile.about}</p> : <Tags items={[]} />}</Row>
      {LISTS.map(([key, label]) => (
        <Row key={key} label={label}>
          <Tags items={profile[key]} />
        </Row>
      ))}
      <Row label="Family">
        <Tags items={profile.family.map((f) => `${f.name}, ${f.relation}${f.city ? ` · ${f.city}` : ''}`)} />
      </Row>
      <Row label="Health background">
        <Tags items={elder.care_plan.conditions} />
      </Row>
      <Row label="Medicines">
        <Tags items={elder.care_plan.medicines.map((m) => `${m.name} ${m.dose} (${m.times.join(', ')})`)} />
      </Row>
    </dl>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[7.5rem_1fr] gap-3 py-3 first:pt-0 last:pb-0">
      <dt className="pt-0.5 text-xs font-semibold text-muted">{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function ProfileForm({
  initial,
  onSave,
  onCancel,
}: {
  initial: ElderProfile
  onSave: (p: ElderProfile) => Promise<void>
  onCancel: () => void
}) {
  const [about, setAbout] = useState(initial.about)
  const [lists, setLists] = useState<Record<string, string>>(() =>
    Object.fromEntries(LISTS.map(([k]) => [k, initial[k].join('\n')])),
  )
  const [family, setFamily] = useState(initial.family.map((f) => [f.name, f.relation, f.city].filter(Boolean).join(', ')).join('\n'))
  const [saving, setSaving] = useState(false)
  const field =
    'w-full rounded-xl border border-line bg-white px-3 py-2 text-sm text-ink focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none'

  const submit = async () => {
    setSaving(true)
    await onSave({
      about,
      personality: lines(lists.personality),
      likes: lines(lists.likes),
      routines: lines(lists.routines),
      talk_tips: lines(lists.talk_tips),
      worries: lines(lists.worries),
      family: lines(family).map((l) => {
        const [name, relation = '', city = ''] = l.split(',').map((s) => s.trim())
        return { name, relation, city }
      }),
    })
    setSaving(false)
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <label className="block space-y-1">
        <span className="text-xs font-semibold text-muted">About</span>
        <textarea className={field} rows={3} maxLength={600} value={about} onChange={(e) => setAbout(e.target.value)} />
      </label>
      {LISTS.map(([key, label]) => (
        <label key={key} className="block space-y-1">
          <span className="text-xs font-semibold text-muted">
            {label} <span className="font-normal">(one per line)</span>
          </span>
          <textarea
            className={field}
            rows={3}
            value={lists[key]}
            onChange={(e) => setLists({ ...lists, [key]: e.target.value })}
          />
        </label>
      ))}
      <label className="block space-y-1">
        <span className="text-xs font-semibold text-muted">
          Family <span className="font-normal">(name, relation, city: one per line)</span>
        </span>
        <textarea className={field} rows={3} value={family} onChange={(e) => setFamily(e.target.value)} />
      </label>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={saving}
          className="inline-flex h-10 items-center rounded-full bg-primary px-5 text-sm font-semibold text-white transition duration-200 active:scale-[0.98] focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:outline-none disabled:opacity-50"
        >
          {saving ? 'Saving…' : 'Save profile'}
        </button>
        <Button tone="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  )
}

const TH = 'h-10 px-5 text-left text-[11px] font-semibold tracking-[0.08em] text-muted uppercase'

function Adherence({ history }: { history: ElderHistory }) {
  const days = Object.keys(history.adherence).sort().reverse()
  if (!days.length) return <Empty icon={PillIcon} title="No confirmed doses yet">Doses appear here after the elder confirms them on a call.</Empty>
  const labels = [...new Set(days.flatMap((d) => Object.keys(history.adherence[d])))]
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="bg-subtle/50">
            <th className={TH}>Day</th>
            {labels.map((l) => (
              <th key={l} className={TH}>
                {l}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {days.map((d) => (
            <tr key={d} className="border-t border-line/70">
              <td className="px-5 py-2.5 text-ink-soft tabular-nums">{day(d)}</td>
              {labels.map((l) => {
                const v = history.adherence[d][l]
                return (
                  <td key={l} className="px-5 py-2.5">
                    {v ? <Pill tone={v === 'taken' ? 'teal' : 'red'}>{v === 'taken' ? 'Taken' : 'Missed'}</Pill> : <span className="text-faint">–</span>}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Symptoms({ history }: { history: ElderHistory }) {
  if (!history.symptoms.length) return <Empty icon={Activity} title="No symptoms mentioned">Nothing reported in the last {history.days} days.</Empty>
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="bg-subtle/50">
          <th className={TH}>Symptom</th>
          <th className={`${TH} text-right`}>Times</th>
          <th className={TH}>Last mentioned</th>
        </tr>
      </thead>
      <tbody>
        {history.symptoms.map((s) => (
          <tr key={s.symptom} className="border-t border-line/70">
            <td className="px-5 py-2.5 text-ink">{s.symptom}</td>
            <td className="px-5 py-2.5 text-right text-ink-soft tabular-nums">{s.count}</td>
            <td className="px-5 py-2.5 text-ink-soft tabular-nums">{day(s.dates[s.dates.length - 1])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Mood({ history }: { history: ElderHistory }) {
  if (!history.mood.length) return <Empty icon={HeartPulse} title="No mood readings yet">The agent asks how they feel on every call.</Empty>
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(5.5rem,1fr))] gap-4">
      {history.mood.slice(-10).map((m, i) => (
        <li key={`${m.date}-${i}`} className="space-y-1.5 text-sm">
          <div className="text-xs text-muted tabular-nums">{day(m.date)}</div>
          <div className="font-semibold text-ink tabular-nums">{m.score}/5</div>
          <div className="h-1.5 w-14 overflow-hidden rounded-full bg-subtle" role="img" aria-label={`Mood ${m.score} out of 5`}>
            <div className="h-full rounded-full bg-primary" style={{ width: `${m.score * 20}%` }} />
          </div>
          <div className="text-ink-soft">{m.word}</div>
        </li>
      ))}
    </ul>
  )
}

function Learned({ history }: { history: ElderHistory }) {
  if (!history.notes.length)
    return (
      <Empty icon={BookOpen} title="Nothing learned yet">
        After each call the agent saves what it learned about this person here, and uses it on the next call.
      </Empty>
    )
  return (
    <ul className="divide-y divide-line/70">
      {history.notes.map((n, i) => (
        <li key={`${n.date}-${i}`} className="flex flex-wrap items-center justify-between gap-2 px-5 py-3 text-sm">
          <span className="text-ink">{n.text}</span>
          <span className="flex items-center gap-2">
            <Pill>{n.kind}</Pill>
            <span className="text-xs text-muted tabular-nums">{day(n.date)}</span>
          </span>
        </li>
      ))}
    </ul>
  )
}
