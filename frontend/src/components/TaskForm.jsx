import { useState } from 'react';

export default function TaskForm({ running, disabled, onRun, onStop }) {
  const [text, setText] = useState('');
  const submit = (e) => {
    e.preventDefault();
    if (text.trim() && !running) onRun(text.trim());
  };
  return (
    <form className="card task-form" onSubmit={submit}>
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="e.g. search flights from Hyderabad to Delhi tomorrow"
        disabled={running}
        aria-label="Task"
      />
      {running ? (
        <button type="button" className="btn danger" onClick={onStop}>■ Stop</button>
      ) : (
        <button className="btn primary" disabled={disabled || !text.trim()}>▶ Run</button>
      )}
    </form>
  );
}