import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Download, FileSpreadsheet, Upload, X } from 'lucide-react'
import { downloadAuthenticatedFile, getDelhiveryExportPath, importDelhiveryCsv } from '../api'
import { useAuth } from './AuthContext'
import { useToast } from './ToastContext'
import type { DelhiveryImportResult } from '../types'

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
  const [filename, setFilename] = useState('delhivery_export.csv')
  const [csvText, setCsvText] = useState('')
  const [autoAssign, setAutoAssign] = useState(true)
  const [dragOver, setDragOver] = useState(false)
  const [result, setResult] = useState<DelhiveryImportResult | null>(null)

  const importMut = useMutation({
    mutationFn: () =>
      importDelhiveryCsv({
        csv_text: csvText,
        filename,
        auto_assign_batches: autoAssign,
      }),
    onSuccess: (res) => {
      setResult(res)
      qc.invalidateQueries({ queryKey: ['shipments'] })
      qc.invalidateQueries({ queryKey: ['batches'] })
      qc.invalidateQueries({ queryKey: ['batchDetail'] })
      qc.invalidateQueries({ queryKey: ['summary'] })
      qc.invalidateQueries({ queryKey: ['auditLogs'] })
      pushToast({
        tone: 'success',
        title: `Imported ${res.rows_processed} Delhivery row(s)`,
        detail: `${res.created_shipments} created · ${res.updated_shipments} updated · ${res.mps_shipments} MPS`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'CSV import failed', detail: err.message })
    },
  })

  if (!open) return null

  const readFile = async (file: File | undefined) => {
    if (!file) return
    setFilename(file.name)
    setCsvText(await file.text())
    setResult(null)
  }

  return (
    <div className="cmd-backdrop" onClick={onClose} role="dialog" aria-modal="true">
      <div className="cmd-modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="inspector-head">
          <div>
            <small className="eyebrow">DELHIVERY 117-COLUMN CSV SYNC</small>
            <h3>Import / Export Delhivery CSV</h3>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close modal">
            <X size={14} />
          </button>
        </div>

        <div className="stack mt-sm">
          <div className="csv-export-strip">
            <button
              type="button"
              className="btn xs"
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
              <Download size={13} /> Export current shipments (.csv)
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
              <FileSpreadsheet size={13} /> Download 117-col template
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
            <b>Drop Delhivery CSV / TSV export here or click to browse</b>
            <small>
              Supports comma-separated `.csv` and tab-separated `.tsv` · Automatically groups MPS rows by `Master waybill number` &amp; `Waybill`
            </small>
            <input
              type="file"
              accept=".csv,.tsv,.txt,text/csv,text/tab-separated-values"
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
              <span>Auto-assign open Dispatch Batches from Dispatch Num / Bag seal no</span>
            </label>
          </div>

          <textarea
            className="csv-textarea"
            rows={5}
            value={csvText}
            onChange={(e) => {
              setCsvText(e.target.value)
              setResult(null)
            }}
            placeholder="Or paste Delhivery CSV / tab-separated table rows directly here (including header row)…"
          />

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
                  Flagged {result.missing_piece_placeholders} missing child piece placeholder(s) where MPS Count exceeded uploaded rows.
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
              disabled={!canSupervise || !csvText.trim() || importMut.isPending}
              onClick={() => importMut.mutate()}
              title={!canSupervise ? 'Supervisor or Admin role required for CSV import' : undefined}
            >
              <Upload size={14} />
              {importMut.isPending ? 'Importing…' : `Import ${filename}`}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
