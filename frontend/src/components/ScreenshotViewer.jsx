export default function ScreenshotViewer({ screenshots, shownStep, isLatest, onLatest, running }) {
  const img = shownStep != null ? screenshots[shownStep] : null;
  return (
    <section className="card shot">
      <div className="shot-head">
        <h2>Screenshot {shownStep != null && <span className="muted">· step {shownStep}</span>}</h2>
        {!isLatest && <button className="btn small" onClick={onLatest}>Jump to latest</button>}
      </div>
      <div className="shot-frame">
        {img ? (
          <img src={`data:image/png;base64,${img}`} alt={`Browser screenshot at step ${shownStep}`} />
        ) : (
          <p className="muted">
            {shownStep != null ? 'No screenshot for this step.'
              : running ? 'Waiting for a screenshot…' : 'Screenshots will appear here.'}
          </p>
        )}
      </div>
    </section>
  );
}