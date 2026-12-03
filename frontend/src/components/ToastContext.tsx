import { createContext, useCallback, useContext, useState } from 'react'
import { AlertTriangle, CheckCircle2, Info, ShieldAlert, X } from 'lucide-react'

export type ToastTone = 'success' | 'info' | 'warn' | 'error'

type ToastItem = {
  id: number
  title: string
  detail?: string
  tone: ToastTone
}

type ToastContextValue = {
  pushToast: (toast: Omit<ToastItem, 'id'>) => void
}

const ToastContext = createContext<ToastContextValue>({
  pushToast: () => {},
})

let nextToastId = 1

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([])

  const dismiss = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id))
  }, [])

  const pushToast = useCallback((toast: Omit<ToastItem, 'id'>) => {
    const id = nextToastId++
    setToasts((prev) => [...prev.slice(-3), { ...toast, id }])
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id))
    }, 4200)
  }, [])

  return (
    <ToastContext.Provider value={{ pushToast }}>
      {children}
      <div className="toast-stack" aria-live="polite">
        {toasts.map((t) => {
          const Icon =
            t.tone === 'success'
              ? CheckCircle2
              : t.tone === 'warn'
                ? AlertTriangle
                : t.tone === 'error'
                  ? ShieldAlert
                  : Info
          return (
            <div key={t.id} className={`toast toast-${t.tone}`}>
              <div className="toast-icon">
                <Icon size={15} />
              </div>
              <div className="toast-body">
                <b>{t.title}</b>
                {t.detail && <small>{t.detail}</small>}
              </div>
              <button
                type="button"
                className="toast-close"
                onClick={() => dismiss(t.id)}
                aria-label="Dismiss notification"
              >
                <X size={13} />
              </button>
              <span className="toast-progress" />
            </div>
          )
        })}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast() {
  return useContext(ToastContext)
}
