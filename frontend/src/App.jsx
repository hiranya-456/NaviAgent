import { useState } from 'react';
import { useHealth } from './useHealth';
import { useTask } from './useTask';
import Header from './components/Header';
import TaskForm from './components/TaskForm';
import ActionLog from './components/ActionLog';
import ScreenshotViewer from './components/ScreenshotViewer';
import ConfirmModal from './components/ConfirmModal';
import ResultPanel from './components/ResultPanel';

export default function App() {
  const online = useHealth();
  const t = useTask();
  const [selected, setSelected] = useState(null); // null = follow latest

  const run = (task) => { setSelected(null); t.start(task); };
  const shownStep = selected ?? t.latestShot;

  return (
    <div className="app">
      <Header online={online} />
      <main className="container">
        {online === false && (
          <div className="banner error">
            Backend is offline. Start the FastAPI server and check VITE_API_URL.
          </div>
        )}
        <TaskForm running={t.running} disabled={online === false} onRun={run} onStop={t.stop} />
        {t.error && <div className="banner error" role="alert">⚠ {t.error}</div>}

        <div className="grid">
          <ActionLog
            steps={t.steps}
            selected={selected}
            onSelect={setSelected}
            hasShot={(n) => n in t.screenshots}
            running={t.running}
          />
          <div className="right">
            <ScreenshotViewer
              screenshots={t.screenshots}
              shownStep={shownStep}
              isLatest={selected === null}
              onLatest={() => setSelected(null)}
              running={t.running}
            />
            <ResultPanel results={t.results} summary={t.summary} stopped={t.stopped} />
          </div>
        </div>
      </main>
      <ConfirmModal confirm={t.confirm} onAnswer={t.answer} />
    </div>
  );
}