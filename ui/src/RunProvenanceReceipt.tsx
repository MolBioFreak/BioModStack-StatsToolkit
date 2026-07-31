import type { RunDetail } from './durableApi.js'

export function RunProvenanceReceipt({ run }: { run: RunDetail }) {
  const completed = run.status === 'completed' ? run.provenance : null
  return (
    <div className="provenance-grid">
      {completed ? (
        <>
          <article>
            <h5>Kernel implementation</h5>
            <dl>
              <div><dt>Module</dt><dd><code>{completed.kernel.module}</code></dd></div>
              <div><dt>Callable</dt><dd><code>{completed.kernel.callable}</code></dd></div>
              <div><dt>Version</dt><dd>{completed.kernel.version}</dd></div>
            </dl>
          </article>
          <article>
            <h5>Engine package</h5>
            <dl>
              <div><dt>Package</dt><dd>{completed.engine.package}</dd></div>
              <div><dt>Method</dt><dd><code>{completed.engine.method}</code></dd></div>
              <div><dt>Version</dt><dd>{completed.engine.version}</dd></div>
            </dl>
          </article>
        </>
      ) : null}
      <article>
        <h5>Deployment runtime</h5>
        <dl>
          <div><dt>Source revision</dt><dd><code>{run.deployment.source_revision}</code></dd></div>
          <div><dt>Image digest</dt><dd><code>{run.deployment.image_digest}</code></dd></div>
          {completed ? (
            <>
              <div><dt>Python</dt><dd>{completed.runtime.python}</dd></div>
              <div><dt>NumPy</dt><dd>{completed.runtime.numpy}</dd></div>
              <div><dt>Application</dt><dd>{completed.runtime.application}</dd></div>
            </>
          ) : null}
        </dl>
      </article>
    </div>
  )
}
