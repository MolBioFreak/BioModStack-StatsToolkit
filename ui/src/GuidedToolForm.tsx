import { useEffect, useMemo, useRef, useState } from 'react'
import {
  buildGuidedFields,
  requestFromDelimitedText,
  updateGuidedRequest,
  type GuidedField,
  type JsonObject,
} from './analysisWorkbench'

type GuidedToolFormProps = {
  toolId: string
  schema: Record<string, unknown>
  request: JsonObject
  onRequestChange: (request: JsonObject) => void
  onValidationError: (error: string | null) => void
}

const IMPORTABLE_TOOLS = new Set([
  'doe.fit_quadratic_response_surface',
  'inference.one_sample_t',
  'inference.paired_t',
  'inference.welch_t',
  'models.simple_ols',
  'quality.individuals_limits',
  'quality.individuals_capability',
  'quality.process_capability',
])

function requestCounts(request: JsonObject): string[] {
  const counts: string[] = []
  for (const [key, value] of Object.entries(request)) {
    if (Array.isArray(value)) counts.push(`${value.length} ${key.replaceAll('_', ' ')}`)
  }
  return counts
}

function FieldEditor({
  field,
  draft,
  error,
  onChange,
}: {
  field: GuidedField
  draft: string
  error?: string
  onChange: (value: string) => void
}) {
  const inputId = `guided-${field.key}`
  return (
    <label className={`guided-field field-${field.kind}`} htmlFor={inputId}>
      <span className="field-heading">
        <strong>{field.label}</strong>
        {field.required ? <i>Required</i> : <i>Optional</i>}
      </span>
      {field.kind === 'select' || field.kind === 'boolean' ? (
        <select id={inputId} value={draft} onChange={(event) => onChange(event.target.value)}>
          {(field.kind === 'boolean' ? ['false', 'true'] : field.options).map((option) => (
            <option key={option} value={option}>{option.replaceAll('_', ' ')}</option>
          ))}
        </select>
      ) : ['numeric-series', 'string-series', 'design-table', 'record-table', 'json'].includes(field.kind) ? (
        <textarea
          id={inputId}
          className="guided-series"
          spellCheck={false}
          value={draft}
          rows={field.kind === 'design-table' || field.kind === 'record-table' || field.kind === 'json' ? 8 : 6}
          onChange={(event) => onChange(event.target.value)}
          aria-invalid={Boolean(error)}
        />
      ) : (
        <input
          id={inputId}
          type={field.kind === 'number' ? 'number' : 'text'}
          value={draft}
          min={field.minimum}
          max={field.maximum}
          step="any"
          onChange={(event) => onChange(event.target.value)}
          aria-invalid={Boolean(error)}
        />
      )}
      {field.help ? <small>{field.help}</small> : null}
      {error ? <span className="field-error">{error}</span> : null}
    </label>
  )
}

export function GuidedToolForm({
  toolId,
  schema,
  request,
  onRequestChange,
  onValidationError,
}: GuidedToolFormProps) {
  const fields = useMemo(
    () => buildGuidedFields(toolId, schema, request),
    [request, schema, toolId],
  )
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [importStatus, setImportStatus] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    setDrafts(Object.fromEntries(fields.map((field) => [field.key, String(field.value)])))
    setFieldErrors({})
    setImportStatus(null)
    onValidationError(null)
    // Tool identity is the reset boundary. Request updates are handled locally below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toolId])

  const updateField = (field: GuidedField, source: string) => {
    setDrafts((current) => ({ ...current, [field.key]: source }))
    try {
      const next = updateGuidedRequest(request, field, source)
      setFieldErrors((current) => {
        const updated = { ...current }
        delete updated[field.key]
        return updated
      })
      onValidationError(null)
      onRequestChange(next)
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Invalid field value'
      setFieldErrors((current) => ({ ...current, [field.key]: message }))
      onValidationError(message)
    }
  }

  const importFile = async (file: File) => {
    try {
      const imported = requestFromDelimitedText(toolId, await file.text())
      const merged = { ...request, ...imported }
      onRequestChange(merged)
      setDrafts(
        Object.fromEntries(
          buildGuidedFields(toolId, schema, merged).map((field) => [field.key, String(field.value)]),
        ),
      )
      setFieldErrors({})
      onValidationError(null)
      setImportStatus(`Imported ${file.name}`)
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Unable to import data'
      setImportStatus(null)
      onValidationError(message)
    } finally {
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  const counts = requestCounts(request)
  return (
    <div className="guided-form">
      <div className="guided-form-heading">
        <div>
          <p className="eyebrow">Guided setup</p>
          <h4>Configure analysis</h4>
          <p>Paste measurements directly or import a real CSV/TSV file. The executable JSON stays synchronized below.</p>
        </div>
        {IMPORTABLE_TOOLS.has(toolId) ? (
          <>
            <input
              ref={fileInput}
              className="visually-hidden"
              type="file"
              tabIndex={-1}
              aria-hidden="true"
              accept=".csv,.tsv,.txt,text/csv,text/tab-separated-values,text/plain"
              onChange={(event) => {
                const file = event.target.files?.[0]
                if (file) void importFile(file)
              }}
            />
            <button className="import-button" type="button" onClick={() => fileInput.current?.click()}>
              Import CSV / TSV
            </button>
          </>
        ) : null}
      </div>
      {counts.length > 0 || importStatus ? (
        <div className="data-summary">
          {counts.map((count) => <span key={count}>{count}</span>)}
          {importStatus ? <strong>{importStatus}</strong> : null}
        </div>
      ) : null}
      <div className="guided-fields">
        {fields.map((field) => (
          <FieldEditor
            key={field.key}
            field={field}
            draft={drafts[field.key] ?? String(field.value)}
            error={fieldErrors[field.key]}
            onChange={(source) => updateField(field, source)}
          />
        ))}
      </div>
    </div>
  )
}
