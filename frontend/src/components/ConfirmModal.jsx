export default function ConfirmModal({ confirm, onAnswer }) {
  if (!confirm) return null;
  return (
    <div className="overlay">
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="cm-title">
        <h3 id="cm-title">⚠ Confirmation required</h3>
        <p>{confirm.message}</p>
        <div className="modal-actions">
          <button className="btn" onClick={() => onAnswer(false)}>Reject</button>
          <button className="btn primary" onClick={() => onAnswer(true)} autoFocus>Approve</button>
        </div>
      </div>
    </div>
  );
}