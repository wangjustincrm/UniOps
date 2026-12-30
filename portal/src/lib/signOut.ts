import { loginPathFor } from './returnPath'

/**
 * Portal-side global sign-out.
 *
 * Portal is already on the correct origin so it can clear its own localStorage
 * key directly. EPMS/OA sessions on other origins are cleared by redirecting
 * those apps to this same origin's /logout route (see EPMS lib/signOut.ts).
 */
export function globalSignOut(): void {
  localStorage.removeItem('portal-auth')
  window.location.href = '/login'
}

/**
 * Sign-out because the session expired (an API answered 401): same as above,
 * but the sign-in page remembers the page the user was on, so signing in again
 * returns there instead of Home (ISS-0306, 30/11; see lib/returnPath.ts).
 */
export function signOutExpired(): void {
  localStorage.removeItem('portal-auth')
  window.location.href = loginPathFor(window.location.pathname + window.location.search)
}
