import { useEffect, useMemo, useRef, useState } from 'react'
import {
  buildGuidedFields,
  requestFromDelimitedText,
  updateGuidedRequest,
  type GuidedField,
  type JsonObject,
} from './analysisWorkbench'
import type { Dataset } from './durableApi'
import { describeDatasetBinding, type DatasetVariableRole } from './toolCatalog'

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

type DatasetBindingFormProps = {
  toolId: string
  schema: Record<string, unknown>
  exampleRequest: JsonObject
  dataset: Dataset
  bindings: Record<string, string[]>
  parameters: JsonObject
  onBindingsChange: (bindings: Record<string, string[]>) => void
  onParametersChange: (parameters: JsonObject) => void
  onValidationError: (error: string | null) => void
  onSwitchToDirect: () => void
}

export function DatasetBindingForm({
  toolId,
  schema,
  exampleRequest,
  dataset,
  bindings,
  parameters,
  onBindingsChange,
  onParametersChange,
  onValidationError,
  onSwitchToDirect,
}: DatasetBindingFormProps) {
  const descriptor = useMemo(
    () => describeDatasetBinding(toolId, schema, exampleRequest),
    [exampleRequest, schema, toolId],
  )
  const parameterFields = useMemo(
    () => buildGuidedFields(toolId, descriptor.parameterSchema, parameters),
    [descriptor.parameterSchema, parameters, toolId],
  )
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [manualObjectives, setManualObjectives] = useState(false)

  useEffect(() => {
    setDrafts(Object.fromEntries(parameterFields.map((field) => [field.key, String(field.value)])))
    setFieldErrors({})
    setManualObjectives(false)
    onValidationError(null)
    // Reset drafts only when tool or bound dataset changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toolId, dataset.dataset_version_id])

  const updateParameterField = (field: GuidedField, source: string) => {
    if (field.key === 'objectives') setManualObjectives(true)
    setDrafts((current) => ({ ...current, [field.key]: source }))
    try {
      const next = updateGuidedRequest(parameters, field, source)
      setFieldErrors((current) => {
        const updated = { ...current }
        delete updated[field.key]
        return updated
      })
      onValidationError(null)
      onParametersChange(next)
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Invalid parameter value'
      setFieldErrors((current) => ({ ...current, [field.key]: message }))
      onValidationError(message)
    }
  }

  const syncParetoObjectives = (nextSelectedIds: string[]) => {
    if (toolId !== 'ranking.pareto_front' || manualObjectives) return
    const colMap = new Map(dataset.columns.map((column) => [column.column_id, column.display_name]))
    const generated = nextSelectedIds.map((id) => ({
      key: colMap.get(id) ?? id,
      direction: 'max',
      weight: 1.0,
    }))
    const nextParams = { ...parameters, objectives: generated }
    onParametersChange(nextParams)
    setDrafts((current) => ({ ...current, objectives: JSON.stringify(generated, null, 2) }))
  }

  const setSingleColumn = (role: DatasetVariableRole, columnId: string) => {
    const next = { ...bindings }
    if (columnId) next[role.key] = [columnId]
    else delete next[role.key]
    onValidationError(null)
    onBindingsChange(next)
  }

  const toggleMultiColumn = (role: DatasetVariableRole, columnId: string, checked: boolean) => {
    const current = new Set(bindings[role.key] ?? [])
    if (checked) current.add(columnId)
    else current.delete(columnId)
    const ordered = dataset.columns
      .map((column) => column.column_id)
      .filter((id) => current.has(id))
    const next = { ...bindings }
    if (ordered.length > 0) next[role.key] = ordered
    else delete next[role.key]
    onValidationError(null)
    onBindingsChange(next)
    if (role.key === 'rows') syncParetoObjectives(ordered)
  }

  const setAllMultiColumns = (role: DatasetVariableRole, selectAll: boolean) => {
    const ordered = selectAll ? dataset.columns.map((column) => column.column_id) : []
    const next = { ...bindings }
    if (ordered.length > 0) next[role.key] = ordered
    else delete next[role.key]
    onValidationError(null)
    onBindingsChange(next)
    if (role.key === 'rows') syncParetoObjectives(ordered)
  }

  return (
    <div className="guided-form dataset-binding-form">
      <div className="guided-form-heading">
        <div>
          <p className="eyebrow">Dataset column binding</p>
          <h4>Bind columns from {dataset.name}</h4>
          <p>
            Map server dataset columns directly to analysis variables ({dataset.shape.rows.toLocaleString()} rows × {dataset.shape.columns} columns · <code>{dataset.dataset_version_id}</code>).
          </p>
        </div>
        <button className="secondary-button" type="button" onClick={onSwitchToDirect}>
          Use direct guided inputs
        </button>
      </div>

      {descriptor.roles.length === 0 ? (
        <div className="binding-notice">
          <p>This workflow accepts scalar or nested summary parameters directly rather than tabular dataset columns. Switch to Direct guided inputs to run it.</p>
        </div>
      ) : (
        <div className="binding-roles">
          {descriptor.roles.map((role) => {
            const selected = bindings[role.key] ?? []
            if (role.mode === 'single') {
              const selectId = `bind-${role.key}`
              return (
                <label className="guided-field binding-role" htmlFor={selectId} key={role.key}>
                  <span className="field-heading">
                    <strong>{role.label}</strong>
                    <i>{role.required ? 'Required · 1 column' : 'Optional · 1 column'}</i>
                  </span>
                  <select
                    id={selectId}
                    value={selected[0] ?? ''}
                    onChange={(event) => setSingleColumn(role, event.target.value)}
                  >
                    <option value="">— Select dataset column —</option>
                    {dataset.columns.map((column) => (
                      <option key={column.column_id} value={column.column_id}>
                        {column.display_name}{column.display_name !== column.column_id ? ` (${column.column_id})` : ''}
                      </option>
                    ))}
                  </select>
                  {role.help ? <small>{role.help}</small> : null}
                </label>
              )
            }
            return (
              <fieldset className="guided-field binding-role binding-role-multi" key={role.key}>
                <legend className="field-heading">
                  <strong>{role.label}</strong>
                  <i>{role.required ? `Required · ${selected.length} selected` : `Optional · ${selected.length} selected`}</i>
                </legend>
                <div className="binding-role-actions">
                  <button
                    className="secondary-button binding-mini-button"
                    type="button"
                    onClick={() => setAllMultiColumns(role, true)}
                  >
                    Select all ({dataset.columns.length})
                  </button>
                  <button
                    className="secondary-button binding-mini-button"
                    type="button"
                    onClick={() => setAllMultiColumns(role, false)}
                    disabled={selected.length === 0}
                  >
                    Clear
                  </button>
                </div>
                <div className="column-checklist">
                  {dataset.columns.map((column) => {
                    const checked = selected.includes(column.column_id)
                    return (
                      <label className={`column-checkbox ${checked ? 'checked' : ''}`} key={column.column_id}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(event) => toggleMultiColumn(role, column.column_id, event.target.checked)}
                        />
                        <span>
                          <strong>{column.display_name}</strong>
                          {column.display_name !== column.column_id ? <code>{column.column_id}</code> : null}
                        </span>
                      </label>
                    )
                  })}
                </div>
                {role.help ? <small>{role.help}</small> : null}
              </fieldset>
            )
          })}
        </div>
      )}

      {parameterFields.length > 0 ? (
        <div className="binding-parameters">
          <div className="binding-parameters-heading">
            <p className="eyebrow">Method parameters</p>
          </div>
          <div className="guided-fields">
            {parameterFields.map((field) => (
              <FieldEditor
                key={field.key}
                field={field}
                draft={drafts[field.key] ?? String(field.value)}
                error={fieldErrors[field.key]}
                onChange={(source) => updateParameterField(field, source)}
              />
            ))}
          </div>
        </div>
      ) : null}
    </div>
  )
}
