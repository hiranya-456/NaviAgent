export const BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000';

async function request(path, options = {}) {
  let res;
  try {
    res = await fetch(BASE + path, {
      headers: { 'Content-Type': 'application/json' },
      ...options,
    });
  } catch {
    throw new Error(`Cannot reach the backend at ${BASE}. Is it running?`);
  }
  if (!res.ok) {
    let msg;
    try {
      const body = await res.json();
      const d = body.detail ?? body.message;
      msg = typeof d === 'string' ? d : d ? JSON.stringify(d) : undefined;
    } catch { /* not JSON */ }
    throw new Error(msg || `Request failed (HTTP ${res.status})`);
  }
  return res.json();
}

export const getHealth = () => request('/health');
export const createTask = (task) =>
  request('/api/tasks', { method: 'POST', body: JSON.stringify({ task }) });
export const confirmAction = (taskId, confirm_id, approved) =>
  request(`/api/tasks/${taskId}/confirm`, {
    method: 'POST',
    body: JSON.stringify({ confirm_id, approved }),
  });
export const stopTask = (taskId) =>
  request(`/api/tasks/${taskId}/stop`, { method: 'POST' });
export const eventsUrl = (taskId) => `${BASE}/api/tasks/${taskId}/events`;