import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Download, FileSpreadsheet, Sparkles, Upload, X } from 'lucide-react'
import {
  downloadAuthenticatedFile,
  evaluateExternalApi,
  getDecisionSheetPath,
  getDelhiveryExportPath,
  getSheetTemplateXlsxPath,
  importCarrierSheet,
  submitExternalOutcomes,
} from '../api'
import { useAuth } from './AuthContext'
import { useToast } from './ToastContext'
import type {
  DelhiveryImportResult,
  ExternalEvaluateResponse,
  ExternalOutcomesResponse,
} from '../types'

const SAMPLE_API_SHIPMENTS = JSON.stringify(
  [
    {
      master_awb: 'API-DEMO-901',
      customer_name: 'Vikram Sethi Dock',
      customer_type: 'B2BC',
      pincode: '560037',
      promised_date: '2025-08-11',
      sla_deadline: '2025-08-13',
      hub_arrival_date: '2025-08-09',
      payment_mode: 'cod',
      cod_amount: 3200,
      weight_kg: 19.5,
      shipment_size: 'bulky',
      shipment_type: 'heavy',
      expected_box_count: 1,
      scanned_box_count: 1,
    },
    {
      master_awb: 'API-DEMO-902',
      customer_name: 'Asha Menon',
      customer_type: 'B2C',
      pincode: '560001',
      expected_box_count: 3,
      scanned_box_count: 1,
    },
  ],
  null,
  2
)

const SAMPLE_OUTCOMES = JSON.stringify(
  [
    {
      master_awb: 'SLM-CONF-1',
      attempt_outcome: 'success',
      terminal_state: 'DELIVERED',
    },
    {
      master_awb: 'SLM-EARLY-COD',
      attempt_outcome: 'customer_unavailable',
      failure_reason: 'customer_unavailable',
    },
  ],
  null,
  2
)

export function DelhiveryCsvModal({
  open,
  onClose,
  currentBatchId,
  currentState,
}: {
  open: boolean
  onClose: () => void
  currentBatchId?: string
  currentState?: string
}) {
  const qc = useQueryClient()
  const { pushToast } = useToast()
  const { user, canSupervise } = useAuth()

  const [tab, setTab] = useState<'SHEET' | 'API' | 'OUTCOMES'>('SHEET')
  const [filename, setFilename] = useState('carrier_shipments.xlsx')
  const [csvText, setCsvText] = useState('')
  const [excelBase64, setExcelBase64] = useState<string | null>(null)
  const [excelSizeKb, setExcelSizeKb] = useState<number>(0)
  const [autoAssign, setAutoAssign] = useState(true)
  const [dragOver, setDragOver] = useState(false)
  const [result, setResult] = useState<DelhiveryImportResult | null>(null)

  const [apiJsonText, setApiJsonText] = useState(SAMPLE_API_SHIPMENTS)
  const [apiMode, setApiMode] = useState<'hybrid' | 'rule'>('hybrid')
  const [apiPersist, setApiPersist] = useState(false)
  const [apiResult, setApiResult] = useState<ExternalEvaluateResponse | null>(null)

  const [outcomeJsonText, setOutcomeJsonText] = useState(SAMPLE_OUTCOMES)
  const [outcomeResult, setOutcomeResult] = useState<ExternalOutcomesResponse | null>(null)

  const importMut = useMutation({
    mutationFn: () =>
      importCarrierSheet({
        filename,
        csv_text: excelBase64 ? undefined : csvText,
        content_base64: excelBase64 ?? undefined,
        auto_assign_batches: autoAssign,
      }),
    onSuccess: (res) => {
      setResult(res)
      qc.invalidateQueries({ queryKey: ['shipments'] })
      qc.invalidateQueries({ queryKey: ['batches'] })
      qc.invalidateQueries({ queryKey: ['batchDetail'] })
      qc.invalidateQueries({ queryKey: ['summary'] })
      qc.invalidateQueries({ queryKey: ['auditLogs'] })
      qc.invalidateQueries({ queryKey: ['outcomeScorecard'] })
      pushToast({
        tone: 'success',
        title: `Imported ${res.rows_processed} row(s) from ${res.filename}`,
        detail: `${res.created_shipments} created · ${res.updated_shipments} updated · ${res.mps_shipments} MPS`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Sheet import failed', detail: err.message })
    },
  })

  const apiEvalMut = useMutation({
    mutationFn: async () => {
      let parsed: unknown
      try {
        parsed = JSON.parse(apiJsonText)
      } catch {
        throw new Error('Request payload must be valid JSON array of shipments')
      }
      const shipments = Array.isArray(parsed) ? parsed : [parsed]
      return evaluateExternalApi({
        mode: apiMode,
        persist: apiPersist,
        shipments: shipments as Array<Record<string, unknown>>,
      })
    },
    onSuccess: (res) => {
      setApiResult(res)
      if (res.persisted) {
        qc.invalidateQueries({ queryKey: ['shipments'] })
        qc.invalidateQueries({ queryKey: ['recommendations'] })
        qc.invalidateQueries({ queryKey: ['summary'] })
        qc.invalidateQueries({ queryKey: ['auditLogs'] })
      }
      pushToast({
        tone: 'success',
        title: `Evaluated ${res.count} external shipment(s)`,
        detail: res.persisted ? 'Persisted to active hub workspace' : 'Stateless API evaluation complete',
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Live API evaluation failed', detail: err.message })
    },
  })

  const outcomeMut = useMutation({
    mutationFn: async () => {
      let parsed: unknown
      try {
        parsed = JSON.parse(outcomeJsonText)
      } catch {
        throw new Error('Outcomes payload must be valid JSON array')
      }
      const outcomes = Array.isArray(parsed) ? parsed : [parsed]
      return submitExternalOutcomes({
        outcomes: outcomes as Array<Record<string, unknown>>,
      })
    },
    onSuccess: (res) => {
      setOutcomeResult(res)
      qc.invalidateQueries({ queryKey: ['shipments'] })
      qc.invalidateQueries({ queryKey: ['recommendations'] })
      qc.invalidateQueries({ queryKey: ['summary'] })
      qc.invalidateQueries({ queryKey: ['analyticsOverview'] })
      qc.invalidateQueries({ queryKey: ['outcomeScorecard'] })
      qc.invalidateQueries({ queryKey: ['auditLogs'] })
      pushToast({
        tone: 'success',
        title: `Logged ${res.attempts_logged} ground-truth outcome(s)`,
        detail: `${res.marked_delivered} delivered · ${res.marked_rto} RTO`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Outcome sync failed', detail: err.message })
    },
  })

  if (!open) return null

  const readFile = async (file: File | undefined) => {
    if (!file) return
    setFilename(file.name)
    setResult(null)
    if (file.name.toLowerCase().endsWith('.xlsx')) {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result || ''))
        reader.onerror = () => reject(new Error('Failed to read Excel workbook'))
        reader.readAsDataURL(file)
      })
      setExcelBase64(dataUrl)
      setExcelSizeKb(Math.max(1, Math.round(file.size / 1024)))
      setCsvText('')
    } else {
      setExcelBase64(null)
      setExcelSizeKb(0)
      setCsvText(await file.text())
    }
  }

  const canSubmitSheet = Boolean(excelBase64 || csvText.trim())

  return (
    <div className="cmd-backdrop" onClick={onClose} role="dialog" aria-modal="true">
      <div className="cmd-modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="inspector-head">
          <div>
            <small className="eyebrow">INTELLIGENCE SYNC · EXCEL / CSV, DECISION API &amp; OUTCOMES</small>
            <h3>Carrier Sheet Sync &amp; Live API</h3>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close modal">
            <X size={14} />
          </button>
        </div>

        <div className="pills mt-sm">
          <button
            type="button"
            className={tab === 'SHEET' ? 'pill active' : 'pill'}
            onClick={() => setTab('SHEET')}
          >
            Excel (.xlsx) &amp; CSV Sync
          </button>
          <button
            type="button"
            className={tab === 'API' ? 'pill active' : 'pill'}
            onClick={() => setTab('API')}
          >
            Live Decision API (/v1/evaluate)
          </button>
          <button
            type="button"
            className={tab === 'OUTCOMES' ? 'pill active' : 'pill'}
            onClick={() => setTab('OUTCOMES')}
          >
            Outcome Feedback (/v1/outcomes)
          </button>
        </div>

        {tab === 'SHEET' && (
          <div className="stack mt-sm">
            <div className="csv-export-strip">
              <button
                type="button"
                className="btn xs primary"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getDecisionSheetPath({ fmt: 'xlsx', mode: 'hybrid', batch_id: currentBatchId || undefined }),
                    'smartlm_decisions_hybrid.xlsx'
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'Decision export failed', detail: err.message })
                  )
                }
              >
                <Download size={13} /> Export AI Decisions (.xlsx)
              </button>
              <button
                type="button"
                className="btn xs"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getDecisionSheetPath({ fmt: 'csv', mode: 'hybrid', batch_id: currentBatchId || undefined }),
                    'smartlm_decisions_hybrid.csv'
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'Decision export failed', detail: err.message })
                  )
                }
              >
                <Download size={13} /> Export AI Decisions (.csv)
              </button>
              <button
                type="button"
                className="btn xs ghost"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getSheetTemplateXlsxPath(),
                    'smartlm_carrier_template.xlsx'
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'Excel template failed', detail: err.message })
                  )
                }
              >
                <FileSpreadsheet size={13} /> Template (.xlsx)
              </button>
              <button
                type="button"
                className="btn xs ghost"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getDelhiveryExportPath({
                      batch_id: currentBatchId || undefined,
                      state: currentState && currentState !== '__ALL__' ? currentState : undefined,
                      include_history: true,
                    }),
                    'smartlm_shipments_delhivery.csv'
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'CSV export failed', detail: err.message })
                  )
                }
              >
                <Download size={13} /> Delhivery (.csv)
              </button>
              <button
                type="button"
                className="btn xs ghost"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getDelhiveryExportPath({ template_only: true }),
                    'delhivery_template_117cols.csv'
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'Template download failed', detail: err.message })
                  )
                }
              >
                <FileSpreadsheet size={13} /> 117-col CSV template
              </button>
            </div>

            <label
              className={dragOver ? 'csv-dropzone active' : 'csv-dropzone'}
              onDragOver={(e) => {
                e.preventDefault()
                setDragOver(true)
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault()
                setDragOver(false)
                void readFile(e.dataTransfer.files[0])
              }}
            >
              <Upload size={18} />
              <b>Drop Excel (.xlsx), CSV, or TSV export here or click to browse</b>
              <small>
                Accepts generic carrier columns (`AWB`, `Consignee`, `Promise Date`, `Boxes`, `Weight (kg)`, `COD Amount`) and 117-col Delhivery sheets
              </small>
              <input
                type="file"
                accept=".xlsx,.csv,.tsv,.txt,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv,text/tab-separated-values"
                style={{ display: 'none' }}
                onChange={(e) => void readFile(e.target.files?.[0])}
              />
            </label>

            <div className="inline-controls">
              <span className="mono-chip">
                OPERATOR: {user?.username ?? '—'} ({user?.role.toUpperCase() ?? 'USER'})
              </span>
              <label className="checkbox-inline">
                <input
                  type="checkbox"
                  checked={autoAssign}
                  onChange={(e) => setAutoAssign(e.target.checked)}
                />
                <span>Auto-assign open Dispatch Batches from Batch / Bag seal</span>
              </label>
            </div>

            {excelBase64 ? (
              <div className="panel">
                <div className="inline-controls">
                  <span className="mono-chip">
                    EXCEL WORKBOOK LOADED · {filename} ({excelSizeKb} KB)
                  </span>
                  <button
                    type="button"
                    className="btn xs ghost"
                    onClick={() => {
                      setExcelBase64(null)
                      setExcelSizeKb(0)
                    }}
                  >
                    Clear workbook
                  </button>
                </div>
              </div>
            ) : (
              <textarea
                className="csv-textarea"
                rows={5}
                value={csvText}
                onChange={(e) => {
                  setCsvText(e.target.value)
                  setResult(null)
                }}
                placeholder="Or paste CSV / tab-separated carrier rows directly here (including header row)…"
              />
            )}

            {result && (
              <div className="panel slide-down">
                <small>IMPORT SUMMARY · {result.filename}</small>
                <div className="mix-grid mt-sm">
                  <div className="mix-cell">
                    <small>ROWS READ</small>
                    <b>{result.rows_processed}</b>
                  </div>
                  <div className="mix-cell">
                    <small>CREATED / UPDATED</small>
                    <b>
                      {result.created_shipments} / {result.updated_shipments}
                    </b>
                  </div>
                  <div className="mix-cell">
                    <small>PIECES / MPS</small>
                    <b>
                      {result.pieces_linked} / {result.mps_shipments}
                    </b>
                  </div>
                </div>
                {result.missing_piece_placeholders > 0 && (
                  <p className="muted-note mt-sm">
                    Flagged {result.missing_piece_placeholders} missing child piece placeholder(s) where Box/MPS Count exceeded uploaded rows.
                  </p>
                )}
                {result.warnings.length > 0 && (
                  <ul className="blockers mt-sm">
                    {result.warnings.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            <div className="form-actions">
              <button type="button" className="btn" onClick={onClose}>
                Close
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={!canSupervise || !canSubmitSheet || importMut.isPending}
                onClick={() => importMut.mutate()}
                title={!canSupervise ? 'Supervisor or Admin role required for sheet import' : undefined}
              >
                <Upload size={14} />
                {importMut.isPending ? 'Importing…' : `Import ${filename}`}
              </button>
            </div>
          </div>
        )}

        {tab === 'API' && (
          <div className="stack mt-sm">
            <div className="inline-controls">
              <span className="mono-chip">POST /integrations/v1/evaluate</span>
              <select
                className="select-sm"
                value={apiMode}
                onChange={(e) => setApiMode(e.target.value === 'rule' ? 'rule' : 'hybrid')}
              >
                <option value="hybrid">Hybrid (Rules + ML + Vision)</option>
                <option value="rule">Rule-Only</option>
              </select>
              <label className="checkbox-inline">
                <input
                  type="checkbox"
                  checked={apiPersist}
                  disabled={!canSupervise}
                  onChange={(e) => setApiPersist(e.target.checked)}
                />
                <span>Persist evaluated loads &amp; recommendations to hub DB</span>
              </label>
            </div>

            <textarea
              className="csv-textarea"
              rows={8}
              value={apiJsonText}
              onChange={(e) => setApiJsonText(e.target.value)}
            />

            {apiResult && (
              <div className="tablebox scorecard-table-wrap slide-down">
                <table>
                  <thead>
                    <tr>
                      <th>AWB</th>
                      <th>ACTION</th>
                      <th>READINESS</th>
                      <th>DELIVERY / RTO PROB</th>
                      <th>DECISION SUMMARY</th>
                    </tr>
                  </thead>
                  <tbody>
                    {apiResult.decisions.map((d) => (
                      <tr key={d.master_awb}>
                        <td className="mono">{d.master_awb}</td>
                        <td>
                          <span className="mono-chip">{d.action}</span>
                        </td>
                        <td className="mono">
                          {d.readiness_score}/100 ({d.urgency})
                        </td>
                        <td className="mono">
                          {d.predicted_probability !== null
                            ? `${Math.round(d.predicted_probability * 100)}% deliv`
                            : 'Rule'}{' '}
                          ·{' '}
                          {d.rto_probability !== null
                            ? `${Math.round(d.rto_probability * 100)}% RTO (${d.rto_risk_tier ?? 'low'})`
                            : 'No ML RTO'}
                        </td>
                        <td>{d.decision_summary}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="form-actions">
              <button type="button" className="btn" onClick={onClose}>
                Close
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={apiEvalMut.isPending}
                onClick={() => apiEvalMut.mutate()}
              >
                <Sparkles size={14} />
                {apiEvalMut.isPending ? 'Evaluating…' : 'Evaluate JSON Payload'}
              </button>
            </div>
          </div>
        )}

        {tab === 'OUTCOMES' && (
          <div className="stack mt-sm">
            <div className="inline-controls">
              <span className="mono-chip">POST /integrations/v1/outcomes</span>
              <span className="muted-note">
                Feed back courier attempt outcomes &amp; terminal DELIVERED/RTO states so /scorecard and ML retrain on real hub outcomes.
              </span>
            </div>

            <textarea
              className="csv-textarea"
              rows={7}
              value={outcomeJsonText}
              onChange={(e) => setOutcomeJsonText(e.target.value)}
            />

            {outcomeResult && (
              <div className="panel slide-down">
                <small>OUTCOME FEEDBACK SYNC</small>
                <div className="mix-grid mt-sm">
                  <div className="mix-cell">
                    <small>ATTEMPTS LOGGED</small>
                    <b>{outcomeResult.attempts_logged}</b>
                  </div>
                  <div className="mix-cell">
                    <small>DELIVERED / RTO</small>
                    <b>
                      {outcomeResult.marked_delivered} / {outcomeResult.marked_rto}
                    </b>
                  </div>
                  <div className="mix-cell">
                    <small>NOT FOUND</small>
                    <b>{outcomeResult.not_found_awbs.length}</b>
                  </div>
                </div>
              </div>
            )}

            <div className="form-actions">
              <button type="button" className="btn" onClick={onClose}>
                Close
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={!canSupervise || outcomeMut.isPending}
                onClick={() => outcomeMut.mutate()}
                title={!canSupervise ? 'Supervisor or Admin role required' : undefined}
              >
                <Upload size={14} />
                {outcomeMut.isPending ? 'Syncing outcomes…' : 'Submit Outcome Feedback'}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
