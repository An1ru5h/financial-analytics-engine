/* eslint-disable no-restricted-globals */
// The Web Worker that reads and masks files off the page's main thread.
import { runMaskJob } from './maskJob';

self.onmessage = async (e) => {
  const { id, ...msg } = e.data;
  try {
    self.postMessage({ id, ...(await runMaskJob(msg)) });
  } catch (err) {
    self.postMessage({ id, fatal: (err && err.message) || String(err) });
  }
};
