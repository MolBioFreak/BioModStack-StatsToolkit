import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildAnalysisCsv,
  buildGuidedFields,
  buildVisualization,
  initialRequestForTool,
  parseNumericSeries,
  requestFromDelimitedText,
  updateGuidedRequest,
} from '../node_modules/.tmp/status-tests/analysisWorkbench.js'

test('initial requests contain no seeded measurements or fabricated results', () => {
  const examples = {
    'inference.one_sample_t': { values: [9, 12, 11, 10], population_mean: 10, alpha: 0.05 },
    'inference.paired_t': { before: [10, 11], after: [9, 10], alpha: 0.05 },
    'inference.welch_t': { group1: [1, 2], group2: [3, 4], alpha: 0.05 },
    'models.simple_ols': { x_values: [1, 2], y_values: [3, 5] },
    'quality.individuals_limits': { values: [10, 11, 9] },
    'quality.individuals_capability': { values: [10, 11], lower_specification: 8, upper_specification: 12, target: 10 },
    'quality.process_capability': { values: [10, 11], subgroup_size: 2, lower_specification: 8, upper_specification: 12 },
    'doe.fit_quadratic_response_surface': { design_rows: [{ A: -1 }], response: [3] },
  }
  for (const [toolId, example] of Object.entries(examples)) {
    const request = initialRequestForTool(toolId, example)
    for (const value of Object.values(request)) {
      assert.ok(!Array.isArray(value) || value.length === 0, `${toolId} seeded an observation array`)
    }
  }
  assert.deepEqual(
    initialRequestForTool('doe.generate_design', { design_type: 'full_factorial', n_factors: 2, center_points: 1 }),
    { design_type: 'full_factorial', n_factors: 2, center_points: 1 },
  )
})

test('visual diagnostics state what decision they support', () => {
  const model = buildVisualization(
    'models.simple_ols',
    { x_values: [1, 2, 3], y_values: [3, 5, 7.2] },
    { result: { intercept: 0.87, slope: 2.1, r_squared: 0.998, slope_p_value: 0.002, slope_standard_error: 0.08, fitted: [2.97, 5.07, 7.17], residuals: [0.03, -0.07, 0.03] } },
  )
  assert.ok(model.panels.every((panel) => typeof panel.purpose === 'string' && panel.purpose.length > 30))
  assert.equal(model.panels.find((panel) => panel.kind === 'scatter-fit').xLabel, 'Predictor (X)')
  assert.equal(model.panels.find((panel) => panel.kind === 'residuals').yLabel, 'Residual (observed − fitted)')
})

test('parses pasted numeric series from commas tabs spaces and newlines', () => {
  assert.deepEqual(parseNumericSeries('1, 2\n3\t4 5'), [1, 2, 3, 4, 5])
  assert.throws(() => parseNumericSeries('1, nope, 3'), /not a finite number/i)
  assert.throws(() => parseNumericSeries('   '), /at least one number/i)
})

test('imports real tabular data into the selected tool request', () => {
  assert.deepEqual(
    requestFromDelimitedText('models.simple_ols', 'dose,response\n1,3\n2,5\n3,7'),
    { x_values: [1, 2, 3], y_values: [3, 5, 7] },
  )
  assert.deepEqual(
    requestFromDelimitedText('inference.paired_t', 'before\tafter\n10\t9\n12\t11'),
    { before: [10, 12], after: [9, 11], alpha: 0.05 },
  )
  assert.deepEqual(
    requestFromDelimitedText('quality.individuals_limits', 'measurement\n9.8\n10.1\n10.0'),
    { values: [9.8, 10.1, 10] },
  )
  assert.deepEqual(
    requestFromDelimitedText(
      'doe.fit_quadratic_response_surface',
      'A,B,response\n-1,-1,3.5\n-1,1,0\n1,-1,5.5',
    ),
    {
      design_rows: [
        { A: -1, B: -1 },
        { A: -1, B: 1 },
        { A: 1, B: -1 },
      ],
      response: [3.5, 0, 5.5],
    },
  )
  assert.throws(
    () => requestFromDelimitedText('doe.generate_design', 'A,B\n-1,-1'),
    /does not accept imported observations/i,
  )
})

test('builds guided controls from the discovered contract instead of requiring raw JSON', () => {
  const schema = {
    required: ['design_type', 'n_factors'],
    properties: {
      design_type: { type: 'string', enum: ['full_factorial', 'box_behnken'] },
      n_factors: { type: 'integer', minimum: 1, maximum: 8 },
      center_points: { type: 'integer', minimum: 0, maximum: 100 },
    },
  }
  const fields = buildGuidedFields('doe.generate_design', schema, {
    design_type: 'full_factorial',
    n_factors: 2,
    center_points: 1,
  })
  assert.deepEqual(
    fields.map(({ key, kind, required }) => ({ key, kind, required })),
    [
      { key: 'design_type', kind: 'select', required: true },
      { key: 'n_factors', kind: 'number', required: true },
      { key: 'center_points', kind: 'number', required: false },
    ],
  )

  const vectorFields = buildGuidedFields(
    'inference.welch_t',
    {
      required: ['group1', 'group2'],
      properties: {
        group1: { type: 'array', items: { type: 'number' } },
        group2: { type: 'array', items: { type: 'number' } },
        alpha: { type: 'number' },
      },
    },
    { group1: [1, 2], group2: [3, 4], alpha: 0.05 },
  )
  assert.equal(vectorFields[0].kind, 'numeric-series')
  assert.equal(vectorFields[1].kind, 'numeric-series')
  assert.equal(vectorFields[0].value, '1\n2')
})

test('guided field edits produce the exact executable request object', () => {
  const base = { values: [1, 2], lower_specification: 0, upper_specification: 3, target: 1.5 }
  const valuesField = {
    key: 'values', label: 'Measurements', kind: 'numeric-series', required: true,
    value: '1\n2', options: [], help: '',
  }
  const targetField = {
    key: 'target', label: 'Target', kind: 'number', required: false,
    value: 1.5, options: [], help: '',
  }
  assert.deepEqual(updateGuidedRequest(base, valuesField, '4, 5\n6'), {
    ...base,
    values: [4, 5, 6],
  })
  assert.deepEqual(updateGuidedRequest(base, targetField, ''), {
    values: [1, 2], lower_specification: 0, upper_specification: 3,
  })

  const designField = {
    key: 'design_rows', label: 'Design matrix', kind: 'design-table', required: true,
    value: '', options: [], help: '',
  }
  assert.deepEqual(
    updateGuidedRequest({ response: [2, 4] }, designField, 'A,B\n-1,0\n1,0.5'),
    { response: [2, 4], design_rows: [{ A: -1, B: 0 }, { A: 1, B: 0.5 }] },
  )
})

test('expanded methods have typed guided controls for booleans labels predictors and bounded JSON', () => {
  const schema = {
    required: ['response', 'group_ids'],
    properties: {
      response: { type: 'array', items: { type: 'number' } },
      group_ids: { type: 'array', items: { type: 'string' } },
      numeric_predictors: { type: 'array', items: { type: 'object', additionalProperties: { type: 'number' } } },
      categorical_predictors: { type: 'array', items: { type: 'object', additionalProperties: { type: 'string' } } },
      interactions: { type: 'array', items: { type: 'array', items: { type: 'string' } } },
      paired: { type: 'boolean' },
    },
  }
  const request = {
    response: [1, 2], group_ids: ['g1', 'g2'],
    numeric_predictors: [{ dose: 1 }, { dose: 2 }],
    categorical_predictors: [{ batch: 'A' }, { batch: 'B' }],
    interactions: [['dose', 'batch']], paired: false,
  }
  const fields = buildGuidedFields('models.linear_mixed_effects', schema, request)
  assert.deepEqual(Object.fromEntries(fields.map((field) => [field.key, field.kind])), {
    response: 'numeric-series', group_ids: 'string-series', numeric_predictors: 'record-table',
    categorical_predictors: 'record-table', interactions: 'json', paired: 'boolean',
  })
  const byKey = Object.fromEntries(fields.map((field) => [field.key, field]))
  assert.deepEqual(updateGuidedRequest(request, byKey.group_ids, 'subject 1\nsubject 2'), {
    ...request, group_ids: ['subject 1', 'subject 2'],
  })
  assert.deepEqual(
    updateGuidedRequest(request, byKey.categorical_predictors, 'batch\ncontrol\ntreated').categorical_predictors,
    [{ batch: 'control' }, { batch: 'treated' }],
  )
  assert.equal(updateGuidedRequest(request, byKey.paired, 'true').paired, true)
  assert.deepEqual(updateGuidedRequest(request, byKey.interactions, '[["dose","batch"]]').interactions, [['dose', 'batch']])
  assert.deepEqual(
    initialRequestForTool('inference.one_way_anova', { values: [1, 2], groups: ['a', 'b'] }),
    { values: [1, 2], groups: ['a', 'b'] },
  )
})

test('expanded inference and model results use truthful non-t-test visualizations', () => {
  const anova = buildVisualization(
    'inference.one_way_anova',
    { values: [1, 2, 4, 5], groups: ['a', 'a', 'b', 'b'] },
    { result: { method: 'welch_anova', statistic: 8.2, p_value: 0.02, eta_squared: 0.4, significant: true, n_analyzed: 4, warnings: [] } },
  )
  assert.equal(anova.family, 'statistical inference')
  assert.ok(anova.panels.some((panel) => panel.kind === 'distribution'))
  const model = buildVisualization(
    'models.multiple_ols', { response: [2, 4, 6] },
    { result: { method: 'multiple_ols', r_squared: 0.99, fitted: [2.1, 3.9, 6], residuals: [-0.1, 0.1, 0], coefficients: [{ term: 'dose', estimate: 2, p_value: 0.01 }], alpha: 0.05, n_analyzed: 3, warnings: [] } },
  )
  assert.ok(model.panels.some((panel) => panel.kind === 'coefficient-bars'))
  assert.ok(model.panels.some((panel) => panel.kind === 'observed-fitted'))
  assert.ok(model.panels.some((panel) => panel.kind === 'residuals'))
})

test('builds inference visualizations with sample distributions and decision metrics', () => {
  const model = buildVisualization(
    'inference.welch_t',
    { group1: [1, 2, 3, 4], group2: [4, 6, 8, 10], alpha: 0.05 },
    {
      tool_id: 'inference.welch_t',
      result: {
        statistic: -3.12,
        p_value: 0.031,
        significant: true,
        effect_size: -2.2,
        estimates: { mean_group1: 2.5, mean_group2: 7 },
        sample_sizes: [4, 4],
      },
    },
  )
  assert.equal(model.family, 'inference')
  assert.equal(model.metrics.find((metric) => metric.label === 'Decision').value, 'Significant')
  assert.ok(model.panels.some((panel) => panel.kind === 'distribution'))
  assert.ok(model.panels.some((panel) => panel.kind === 'comparison'))
})

test('builds regression fit and residual visualizations from real inputs and outputs', () => {
  const model = buildVisualization(
    'models.simple_ols',
    { x_values: [1, 2, 3], y_values: [3, 5, 7.2] },
    {
      result: {
        intercept: 0.87,
        slope: 2.1,
        r_squared: 0.998,
        slope_p_value: 0.002,
        fitted: [2.97, 5.07, 7.17],
        residuals: [0.03, -0.07, 0.03],
      },
    },
  )
  assert.equal(model.family, 'regression')
  assert.ok(model.panels.some((panel) => panel.kind === 'scatter-fit'))
  assert.ok(model.panels.some((panel) => panel.kind === 'residuals'))
})

test('builds control and capability views with scientific reference lines', () => {
  const control = buildVisualization(
    'quality.individuals_limits',
    { values: [10, 11, 9, 14] },
    {
      result: {
        center_line: 11,
        upper_limit: 13,
        lower_limit: 8,
        violations: [{ index: 3, value: 14 }],
      },
    },
  )
  const controlPanel = control.panels.find((panel) => panel.kind === 'control-chart')
  assert.deepEqual(controlPanel.referenceLines.map((line) => line.label), ['UCL', 'Center', 'LCL'])
  assert.equal(controlPanel.points[3].flagged, true)

  const capability = buildVisualization(
    'quality.process_capability',
    { values: [9.8, 10.1, 10], lower_specification: 9, upper_specification: 11, target: 10 },
    {
      result: {
        mean: 9.97,
        cp: 1.8,
        cpk: 1.7,
        pp: 2.0,
        ppk: 1.9,
        ppm_total: 0,
        is_capable: true,
        is_centered: true,
      },
    },
  )
  assert.equal(capability.family, 'capability')
  assert.ok(capability.panels.some((panel) => panel.kind === 'capability-strip'))
  assert.ok(capability.panels.some((panel) => panel.kind === 'distribution'))
})

test('builds DOE matrix and two-factor response-surface visualizations', () => {
  const design = buildVisualization(
    'doe.generate_design',
    { design_type: 'full_factorial', n_factors: 2, center_points: 1 },
    {
      result: {
        factor_names: ['X1', 'X2'],
        matrix: [[-1, -1], [-1, 1], [1, -1], [1, 1], [0, 0]],
        method: 'pydoe3_ff2n',
      },
    },
  )
  assert.equal(design.family, 'design')
  assert.ok(design.panels.some((panel) => panel.kind === 'design-matrix'))
  assert.ok(design.panels.some((panel) => panel.kind === 'factor-space'))

  const surface = buildVisualization(
    'doe.fit_quadratic_response_surface',
    {
      design_rows: [{ A: -1, B: -1 }, { A: 0, B: 0 }, { A: 1, B: 1 }],
      response: [3.5, 3, 5.5],
    },
    {
      result: {
        coefficients: { Intercept: 3, A: 1.8, B: -0.8, 'A^2': 0.5, 'B^2': 0.1, 'A:B': 0.8 },
        p_values: { Intercept: 0.01, A: 0.02, B: 0.04, 'A^2': 0.2, 'B^2': 0.8, 'A:B': 0.03 },
        r_squared: 0.99,
        adjusted_r_squared: 0.98,
        stationary_point: { A: 1.2, B: -2.1 },
        stationary_point_status: 'estimated_outside_coded_region',
        fitted: [3.4, 3, 5.4],
        residuals: [0.1, 0, 0.1],
      },
    },
  )
  assert.equal(surface.family, 'response-surface')
  assert.ok(surface.panels.some((panel) => panel.kind === 'surface-map'))
  assert.ok(surface.panels.some((panel) => panel.kind === 'observed-fitted'))
  assert.ok(surface.panels.some((panel) => panel.kind === 'coefficient-bars'))
})

test('exports the analysis table behind each visualization as CSV', () => {
  const olsCsv = buildAnalysisCsv(
    'models.simple_ols',
    { x_values: [1, 2], y_values: [3, 5] },
    { result: { fitted: [3.1, 4.9], residuals: [-0.1, 0.1] } },
  )
  assert.equal(olsCsv, 'index,x,y,fitted,residual\n1,1,3,3.1,-0.1\n2,2,5,4.9,0.1\n')

  const controlCsv = buildAnalysisCsv(
    'quality.individuals_limits',
    { values: [9, 10] },
    { result: { center_line: 9.5, upper_limit: 11, lower_limit: 8, violations: [] } },
  )
  assert.match(controlCsv, /^index,value,center_line,upper_limit,lower_limit,flagged/m)
  assert.match(controlCsv, /1,9,9.5,11,8,false/)

  const rsmCsv = buildAnalysisCsv(
    'doe.fit_quadratic_response_surface',
    { design_rows: [{ A: -1, B: 0 }, { A: 1, B: 0 }], response: [4, 8] },
    { result: { fitted: [4.2, 7.8], residuals: [-0.2, 0.2] } },
  )
  assert.equal(rsmCsv, 'run,A,B,response,fitted,residual\n1,-1,0,4,4.2,-0.2\n2,1,0,8,7.8,0.2\n')
})
