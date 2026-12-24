import { useQueryClient } from '@tanstack/react-query'
import { createContext, use, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api } from '@/services/api'
import type { User } from '@/types/api'

interface Auth {
  user: User | null
  ready: boolean
  can: (permission: string) => boolean
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
}

const AuthContext = createContext<Auth | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [ready, setReady] = useState(false)
  const client = useQueryClient()

  useEffect(() => {
    const stop = api.subscribe((session) => {
      setUser(session?.user ?? null)
      if (!session) client.clear()
    })
    api.refresh().catch(() => null).finally(() => setReady(true))
    return stop
  }, [client])

  const value = useMemo<Auth>(() => ({
    user, ready,
    can: (permission) => user?.permissions.includes(permission) ?? false,
    login: (email, password) => api.login(email, password),
    logout: () => api.logout(),
  }), [user, ready])
  return <AuthContext value={value}>{children}</AuthContext>
}

export function useAuth(): Auth {
  const auth = use(AuthContext)
  if (!auth) throw new Error('useAuth needs an AuthProvider')
  return auth
}
