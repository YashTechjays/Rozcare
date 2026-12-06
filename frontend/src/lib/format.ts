// Display helpers shared by console components.

// Name of the ticketing / CRM system (Salesforce or Freshdesk), set once /api/config loads.
let ticketProvider = 'Ticketing'

export function setTicketProvider(name: string | undefined): void {
  if (name) ticketProvider = name
}

export function getTicketProvider(): string {
  return ticketProvider
}

export function syncLabel(status: string | undefined): { text: string; tone: 'neutral' | 'amber' | 'teal' } {
  switch (status) {
    case 'synced':
      return { text: `${ticketProvider} synced`, tone: 'teal' }
    case 'sync_failed':
      return { text: `${ticketProvider} sync failed`, tone: 'amber' }
    case 'disabled':
      return { text: `${ticketProvider} not configured`, tone: 'neutral' }
    default:
      return { text: `${ticketProvider} syncing…`, tone: 'neutral' }
  }
}

export function timeOf(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' })
}
