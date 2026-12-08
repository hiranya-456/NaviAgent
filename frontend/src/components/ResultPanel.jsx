const fmt = (d) => (typeof d === 'string' ? d : JSON.stringify(d, null, 2));

export default function ResultPanel({ results, summary, stopped }) {
  const empty = results.length === 0 && summary == null && !stopped;
  return (
    <section className="card results">
      <h2>Results</h2>
      {empty && <p className="muted">Extracted data and the final summary will appear here.</p>}
      {stopped && <p className="notice">Task stopped by you.</p>}
      {results.map((r, i) => <pre key={i} className="code">{fmt(r)}</pre>)}
      {summary != null && (
        <div className="summary"><h3>Summary</h3><p>{summary || 'Task completed.'}</p></div>
      )}
    </section>
  );
}