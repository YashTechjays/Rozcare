// Display helpers shared by console components.

export function syncLabel(status: string | undefined): { text: string; tone: 'neutral' | 'amber' | 'teal' } {
  switch (status) {
    case 'synced':
      return { text: 'Freshdesk synced', tone: 'teal' }
    case 'sync_failed':
      return { text: 'Freshdesk sync failed', tone: 'amber' }
    case 'disabled':
      return { text: 'Freshdesk not configured', tone: 'neutral' }
    default:
      return { text: 'Freshdesk syncing…', tone: 'neutral' }
  }
}

export function timeOf(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' })
}
