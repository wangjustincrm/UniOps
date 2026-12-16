// DEV ONLY: the address the demo backend takes the request to come from (X-Demo-Client-IP: P1.1b §10), so one browser
// tries the intranet and the outside. The server honours it only where it says so (/me's network.override: dev.sh
// sets DEMO_FAKE_CLIENT_IP=1); anywhere else the page shows no picker and sends nothing. PLACEHOLDERS matching dev.sh's
// NETWORK_ZONES (intranet=10.10.0.0/16), nothing real. "Real address": no header, the backend sees this browser
// through nginx (a trusted proxy in dev.sh).
export const NETWORKS = [
  { value: 'intranet', ip: '10.10.1.5', label: 'Intranet (10.10.1.5)' },
  { value: 'outside', ip: '203.0.113.9', label: 'Outside (203.0.113.9)' },
  { value: 'real', ip: null, label: 'Real address (as the server sees it)' },
] as const
export type DemoNetwork = (typeof NETWORKS)[number]['value']

const NET_KEY = 'demo-network'
export function currentNetwork(): DemoNetwork {
  const v = localStorage.getItem(NET_KEY)
  return NETWORKS.some((n) => n.value === v) ? (v as DemoNetwork) : 'intranet'
}
export function pickNetwork(n: DemoNetwork): void {
  localStorage.setItem(NET_KEY, n)
}
