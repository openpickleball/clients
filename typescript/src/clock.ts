// SPDX-License-Identifier: Apache-2.0

/** The longest delay a JavaScript timer takes. A longer one would fire at once. */
export const LONGEST_TIMER_SECONDS = 2_147_483;

/** Time, in seconds. One object, so a test can replace it. */
export const clock = {
  now: (): number => performance.now() / 1000,

  sleep: (seconds: number, signal: AbortSignal): Promise<void> =>
    new Promise((resolve, reject) => {
      signal.throwIfAborted();
      const stop = () => {
        clearTimeout(timer);
        reject(signal.reason);
      };
      const timer = setTimeout(() => {
        signal.removeEventListener("abort", stop);
        resolve();
      }, seconds * 1000);
      signal.addEventListener("abort", stop, { once: true });
    }),
};
