export const BOOTLOADER_DURATION_MS = 900;

export function scheduleBootloaderCompletion(onComplete, timers = globalThis) {
  let finished = false;
  const timerId = timers.setTimeout(() => {
    if (finished) return;
    finished = true;
    onComplete();
  }, BOOTLOADER_DURATION_MS);

  return () => {
    if (finished) return;
    finished = true;
    timers.clearTimeout(timerId);
  };
}
