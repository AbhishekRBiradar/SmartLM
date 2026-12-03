import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  getCurrentUser,
  getStoredToken,
  loginUser,
  setStoredToken,
  setUnauthorizedHandler,
} from '../api'
import type { AuthUser } from '../types'

type AuthContextValue = {
  user: AuthUser | null
  token: string | null
  loading: boolean
  canSupervise: boolean
  isAdmin: boolean
  login: (username: string, password: string) => Promise<void>
  logout: () => void
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient()
  const [token, setTokenState] = useState<string | null>(() => getStoredToken())
  const [user, setUser] = useState<AuthUser | null>(null)
  const [loading, setLoading] = useState<boolean>(() => Boolean(getStoredToken()))

  const logout = useCallback(() => {
    setStoredToken(null)
    setTokenState(null)
    setUser(null)
    setLoading(false)
    qc.clear()
  }, [qc])

  useEffect(() => {
    setUnauthorizedHandler(logout)
    return () => setUnauthorizedHandler(null)
  }, [logout])

  useEffect(() => {
    if (!token) {
      setUser(null)
      setLoading(false)
      return
    }
    let active = true
    setLoading(true)
    getCurrentUser()
      .then((u) => {
        if (active) {
          setUser(u)
          setLoading(false)
        }
      })
      .catch(() => {
        if (active) logout()
      })
    return () => {
      active = false
    }
  }, [token, logout])

  const login = useCallback(
    async (username: string, password: string) => {
      const res = await loginUser(username, password)
      setStoredToken(res.access_token)
      setTokenState(res.access_token)
      setUser(res.user)
      setLoading(false)
      qc.clear()
    },
    [qc]
  )

  const role = user?.role?.toLowerCase()
  const canSupervise = role === 'admin' || role === 'supervisor'
  const isAdmin = role === 'admin'

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        loading,
        canSupervise,
        isAdmin,
        login,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
