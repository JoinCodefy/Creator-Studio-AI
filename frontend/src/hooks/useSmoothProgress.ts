import { useEffect, useState } from 'react';

export function useSmoothProgress(
  backendPct: number,
  isRunning: boolean,
  isDone: boolean,
  resetKey?: string | null
): { displayPct: number; elapsedSec: number } {
  const [displayPct, setDisplayPct] = useState<number>(Math.max(0, backendPct || 0));
  const [elapsedSec, setElapsedSec] = useState<number>(0);

  useEffect(() => {
    setDisplayPct(Math.max(0, backendPct || 0));
    setElapsedSec(0);
  }, [resetKey]);

  useEffect(() => {
    if (isDone) {
      setDisplayPct(100);
      return;
    }
    setDisplayPct((prev) => Math.max(prev, Math.min(99, backendPct || 0)));
  }, [backendPct, isDone]);

  useEffect(() => {
    if (!isRunning || isDone) return;
    const tick = window.setInterval(() => {
      setDisplayPct((prev) => {
        const floor = Math.min(98.5, Math.max(1.5, backendPct || 0));
        const ceiling = Math.min(98.8, floor + 7.5);
        const cur = Math.max(prev, floor);
        if (cur >= ceiling) return cur;
        const delta = Math.max(0.06, (ceiling - cur) * 0.055);
        return Number(Math.min(ceiling, cur + delta).toFixed(1));
      });
    }, 300);

    const secTick = window.setInterval(() => {
      setElapsedSec((s) => s + 1);
    }, 1000);

    return () => {
      window.clearInterval(tick);
      window.clearInterval(secTick);
    };
  }, [isRunning, isDone, backendPct]);

  return {
    displayPct: isDone ? 100 : Math.min(99, Math.max(isRunning ? 2 : 0, Math.round(displayPct * 10) / 10)),
    elapsedSec,
  };
}
