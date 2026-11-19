import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export interface HrUser {
  id: string
  email: string
  full_name: string
  role: string
  department_id: string | null
}

interface AuthState {
  user: HrUser | null
  token: string | null
  refreshToken: string | null
  isAuthenticated: boolean
  logout: () => void
}

export const useHrAuth = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      token: null,
      refreshToken: null,
      isAuthenticated: false,
      logout: () => set({ token: null, refreshToken: null, user: null, isAuthenticated: false }),
    }),
    { name: 'hr-auth' },
  ),
)
