// Web Worker for masking files in the browser. Kept in its own module so
// tests can replace it (jsdom has no Worker).
export default function createMaskWorker() {
  return new Worker(new URL('./maskWorker.js', import.meta.url));
}
