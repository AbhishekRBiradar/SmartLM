import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { Calendar, CheckCircle2, Clock, Command, MapPin, Moon, PackageCheck, ShieldCheck, Sun } from 'lucide-react'
import { getConfirmationPrompt, submitConfirmationChoice } from '../api'
import { useTheme } from '../components/ThemeContext'
import type { ConfirmationPrompt, CustomerConfirmationResult } from '../types'

type CustomerChoice = 'accept_early' | 'keep_promised' | 'reschedule' | 'change_address'

export default function CustomerConfirmPage() {
  const { token = '' } = useParams()
  const { theme, toggleTheme } = useTheme()

  const [prompt, setPrompt] = useState<ConfirmationPrompt | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [choice, setChoice] = useState<CustomerChoice>('accept_early')
  const [requestedDate, setRequestedDate] = useState('')
  const [requestedAddress, setRequestedAddress] = useState('')
  const [requestedPincode, setRequestedPincode] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [result, setResult] = useState<CustomerConfirmationResult | null>(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setLoadError(null)
    getConfirmationPrompt(token)
      .then((data) => {
        if (cancelled) return
        setPrompt(data)
        setChoice('accept_early')
        setRequestedDate(data.promised_date)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setLoadError(err instanceof Error ? err.message : 'Invalid or expired confirmation link')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!prompt) return
    setSubmitError(null)
    setSubmitting(true)
    try {
      const res = await submitConfirmationChoice(token, {
        preference: choice,
        requested_date: choice === 'reschedule' ? requestedDate : undefined,
        requested_address: choice === 'change_address' ? requestedAddress : undefined,
        requested_pincode: choice === 'change_address' && requestedPincode.trim() ? requestedPincode.trim() : undefined,
      })
      setResult(res)
    } catch (err: unknown) {
      setSubmitError(err instanceof Error ? err.message : 'Could not record delivery preference')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-topbar">
        <div className="brand">
          <div className="brandmark">
            <Command size={18} />
          </div>
          <div>
            <b>
              SMARTLM<span>AI</span>
            </b>
            <small>CUSTOMER DELIVERY CONFIRMATION</small>
          </div>
        </div>
        <button
          type="button"
          className="theme-toggle"
          onClick={toggleTheme}
          aria-label="Toggle light and dark theme"
        >
          {theme === 'light' ? <Moon size={14} /> : <Sun size={14} />}
          <span>{theme === 'light' ? 'Dark' : 'Light'}</span>
        </button>
      </div>

      <div className="auth-card panel">
        {loading && <div className="empty">Verifying signed confirmation link…</div>}

        {!loading && loadError && (
          <div className="stack">
            <div className="auth-head">
              <div className="metricicon amber">
                <Clock size={20} />
              </div>
              <div>
                <small className="eyebrow">CONFIRMATION LINK UNAVAILABLE</small>
                <h1>Link Expired or Already Used</h1>
                <p>{loadError}</p>
              </div>
            </div>
          </div>
        )}

        {!loading && prompt && !result && (
          <>
            <div className="auth-head">
              <div className="metricicon teal">
                <PackageCheck size={20} />
              </div>
              <div>
                <small className="eyebrow">SHIPMENT · {prompt.master_awb}</small>
                <h1>Confirm Delivery Preference</h1>
                <p>
                  Hello {prompt.customer_first_name} —{' '}
                  {prompt.is_early_arrival
                    ? `your shipment reached the hub ${prompt.days_early} day(s) ahead of your promised date (${prompt.promised_date}).`
                    : `please confirm your delivery readiness & address before our delivery executive departs.`}
                </p>
              </div>
            </div>

            <div className="stack mt-sm">
              <p className="detailrow">
                <span>Promised date</span>
                <b>{prompt.promised_date}</b>
              </p>
              <p className="detailrow">
                <span>Payment</span>
                <b>{prompt.payment_mode === 'cod' ? `Cash on Delivery (Rs. ${prompt.cod_amount})` : 'Prepaid'}</b>
              </p>
              {prompt.is_heavy && (
                <p className="detailrow">
                  <span>Handling class</span>
                  <b>Heavy / Oversize Parcel</b>
                </p>
              )}
            </div>

            <form className="stack mt-sm" onSubmit={handleSubmit}>
              <small className="eyebrow">CHOOSE YOUR PREFERENCE</small>

              <div className="auth-role-list">
                <button
                  type="button"
                  className={choice === 'accept_early' ? 'auth-role-btn active' : 'auth-role-btn'}
                  onClick={() => setChoice('accept_early')}
                >
                  <div>
                    <span>{prompt.is_early_arrival ? 'Accept early delivery' : 'Confirm today’s delivery'}</span>
                    {choice === 'accept_early' && <span className="mono-chip">SELECTED</span>}
                  </div>
                  <small>Receive parcel on {prompt.proposed_early_date ?? 'the next hub cycle'} at current address.</small>
                </button>

                <button
                  type="button"
                  className={choice === 'keep_promised' ? 'auth-role-btn active' : 'auth-role-btn'}
                  onClick={() => setChoice('keep_promised')}
                >
                  <div>
                    <span>Keep original delivery date</span>
                    {choice === 'keep_promised' && <span className="mono-chip">SELECTED</span>}
                  </div>
                  <small>Hold for scheduled delivery toward {prompt.promised_date}.</small>
                </button>

                <button
                  type="button"
                  className={choice === 'reschedule' ? 'auth-role-btn active' : 'auth-role-btn'}
                  onClick={() => setChoice('reschedule')}
                >
                  <div>
                    <span>Request another date</span>
                    {choice === 'reschedule' && <span className="mono-chip">SELECTED</span>}
                  </div>
                  <small>Select a preferred delivery date up to {prompt.max_reschedule_date}.</small>
                </button>

                <button
                  type="button"
                  className={choice === 'change_address' ? 'auth-role-btn active' : 'auth-role-btn'}
                  onClick={() => setChoice('change_address')}
                >
                  <div>
                    <span>Deliver to another address (Address B)</span>
                    {choice === 'change_address' && <span className="mono-chip">SELECTED</span>}
                  </div>
                  <small>Update destination address / PIN before rider dispatch to avoid missed route stops.</small>
                </button>
              </div>

              {choice === 'reschedule' && (
                <label className="stack-label">
                  <span>Preferred Delivery Date</span>
                  <div className="search auth-input">
                    <Calendar size={14} />
                    <input
                      type="date"
                      required
                      min={prompt.proposed_early_date ?? prompt.hub_arrival_date}
                      value={requestedDate}
                      onChange={(e) => setRequestedDate(e.target.value)}
                    />
                  </div>
                </label>
              )}

              {choice === 'change_address' && (
                <div className="stack">
                  <label className="stack-label">
                    <span>Alternate Delivery Address (Address B)</span>
                    <div className="search auth-input">
                      <MapPin size={14} />
                      <input
                        required
                        minLength={5}
                        value={requestedAddress}
                        onChange={(e) => setRequestedAddress(e.target.value)}
                        placeholder="Flat / street / office landmark…"
                      />
                    </div>
                  </label>
                  <label className="stack-label">
                    <span>New Postal / PIN Code</span>
                    <div className="search auth-input">
                      <MapPin size={14} />
                      <input
                        required
                        minLength={4}
                        maxLength={12}
                        value={requestedPincode}
                        onChange={(e) => setRequestedPincode(e.target.value)}
                        placeholder="e.g. 560037"
                      />
                    </div>
                  </label>
                </div>
              )}

              {submitError && <div className="error">{submitError}</div>}

              <button type="submit" className="btn primary full-width" disabled={submitting}>
                <ShieldCheck size={15} />
                {submitting ? 'Submitting preference…' : 'Submit delivery preference'}
              </button>
              <small className="muted-note">
                Signed single-use link · your preference is forwarded to SmartLM hub operations for dispatch verification.
              </small>
            </form>
          </>
        )}

        {result && (
          <div className="stack">
            <div className="auth-head">
              <div className="metricicon teal">
                <CheckCircle2 size={20} />
              </div>
              <div>
                <small className="eyebrow">RESPONSE RECORDED · {result.master_awb}</small>
                <h1>Preference Saved</h1>
                <p>{result.message}</p>
              </div>
            </div>
            <p className="detailrow">
              <span>Choice recorded</span>
              <b>{result.preference.replaceAll('_', ' ')}</b>
            </p>
            {result.requested_date && (
              <p className="detailrow">
                <span>Requested date</span>
                <b>{result.requested_date}</b>
              </p>
            )}
            {result.requested_address && (
              <p className="detailrow">
                <span>Requested Address B</span>
                <b>
                  {result.requested_address}
                  {result.requested_pincode ? ` (${result.requested_pincode})` : ''}
                </b>
              </p>
            )}
            <p className="detailrow">
              <span>Engine evaluation</span>
              <b>{result.decision_engine_action}</b>
            </p>
          </div>
        )}
      </div>
    </div>
  )
}
