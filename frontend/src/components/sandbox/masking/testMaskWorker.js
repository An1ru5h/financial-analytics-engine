// Test stand-in for createMaskWorker (jsdom has no Worker): runs the same
// job in-thread, with Node's crypto for the hashes. Mapped in package.json.
import { runMaskJob } from './maskJob';

const nodeCrypto = require('crypto');

const sha256 = async (bytes) => nodeCrypto.createHash('sha256').update(Buffer.from(bytes)).digest('hex');

export default function createMaskWorker() {
  const listeners = new Set();
  return {
    addEventListener: (type, fn) => { if (type === 'message') listeners.add(fn); },
    removeEventListener: (type, fn) => listeners.delete(fn),
    terminate: () => listeners.clear(),
    postMessage: (data) => {
      const { id, ...msg } = data;
      runMaskJob(msg, { sha256 })
        .then((out) => ({ id, ...out }))
        .catch((err) => ({ id, fatal: err.message }))
        .then((out) => setTimeout(() => listeners.forEach((fn) => fn({ data: out })), 0));
    },
  };
}
