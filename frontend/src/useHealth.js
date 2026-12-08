import { useEffect, useState } from 'react';
import { getHealth } from './api';

export function useHealth(intervalMs = 5000) {
  const [online, setOnline] = useState(null); // null = checking

  useEffect(() => {
    let alive = true;
    const check = async () => {
      try {
        const h = await getHealth();
        if (alive) setOnline(h.status === 'ok');
      } catch {
        if (alive) setOnline(false);
      }
    };
    check();
    const id = setInterval(check, intervalMs);
    return () => { alive = false; clearInterval(id); };
  }, [intervalMs]);

  return online;
}