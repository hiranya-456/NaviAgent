import { useEffect, useRef } from 'react';

const ICON = { success: '✓', failed: '✕', retrying: '↻' };

export default function ActionLog({ steps, selected, onSelect, hasShot, running }) {
  const endRef = useRef(null);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [steps.length]);

  return (
    <section className="card log">
      <h2>Action log</h2>
      {steps.length === 0 ? (
        <p className="muted">{running ? 'Waiting for the first step…' : 'No steps yet. Run a task to begin.'}</p>
      ) : (
        <ol className="timeline">
          {steps.map((s) => (
            <li key={s.step}>
              <button
                className={`step ${s.status} ${selected === s.step ? 'selected' : ''}`}
                onClick={() => onSelect(s.step)}
              >
                <span className={`badge ${s.status}`}>{ICON[s.status] ?? '•'}</span>
                <span className="step-body">
                  <span className="step-title">
                    <b>#{s.step}</b> {s.action}
                    {hasShot(s.step) && <span className="cam" title="Has screenshot"> 📷</span>}
                  </span>
                  <span className="step-detail">{s.detail}</span>
                </span>
              </button>
            </li>
          ))}
          <div ref={endRef} />
        </ol>
      )}
    </section>
  );
}