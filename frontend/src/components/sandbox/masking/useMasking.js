// Holds the real-name list for this browser tab only: in memory (a ref), never
// in localStorage or sessionStorage, never uploaded. A reload forgets it, and
// the screens then show tokens.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiFetch, API_ENDPOINTS } from '../../../config/api';
import createMaskWorker from './createMaskWorker';
import { makeUnmask } from './maskCore';

let seq = 0;

export default function useMasking() {
  const mappingRef = useRef({});
  const rulesRef = useRef(null);
  const workerRef = useRef(null);
  const [version, setVersion] = useState(0);

  useEffect(() => () => { if (workerRef.current) workerRef.current.terminate(); }, []);

  const rules = useCallback(async () => {
    if (!rulesRef.current) rulesRef.current = await apiFetch(API_ENDPOINTS.sandboxMaskingRules);
    return rulesRef.current;
  }, []);

  const runInWorker = useCallback((msg) => new Promise((resolve, reject) => {
    let w;
    try {
      w = workerRef.current || (workerRef.current = createMaskWorker());
    } catch (e) {
      reject(new Error('This browser couldn\'t start the masking worker, so nothing was uploaded.'));
      return;
    }
    seq += 1;
    const id = seq;
    const onMessage = (e) => {
      if (!e.data || e.data.id !== id) return;
      w.removeEventListener('message', onMessage);
      w.removeEventListener('error', onError);
      if (e.data.fatal) reject(new Error(e.data.fatal));
      else resolve(e.data);
    };
    const onError = (e) => {
      w.removeEventListener('message', onMessage);
      w.removeEventListener('error', onError);
      workerRef.current = null;
      reject(new Error(`Masking failed in this browser${e && e.message ? `: ${e.message}` : ''}. Nothing was uploaded.`));
    };
    w.addEventListener('message', onMessage);
    w.addEventListener('error', onError);
    w.postMessage({ ...msg, id });
  }), []);

  /** Mask files; nothing is kept until commit(). */
  const mask = useCallback(async (files, sensitive = {}) => {
    const r = await rules();
    return runInWorker({ files, rules: r, existingMapping: mappingRef.current, sensitive });
  }, [rules, runInWorker]);

  const commit = useCallback((mapping) => {
    mappingRef.current = { ...mapping };
    setVersion((v) => v + 1);
  }, []);
  const adopt = useCallback((names) => commit({ ...mappingRef.current, ...(names || {}) }), [commit]);
  const reset = useCallback(() => commit({}), [commit]);

  const unmask = useMemo(() => makeUnmask(mappingRef.current), [version]); // eslint-disable-line react-hooks/exhaustive-deps
  const hasMapping = useMemo(() => Object.keys(mappingRef.current).length > 0, [version]); // eslint-disable-line react-hooks/exhaustive-deps

  return { mask, commit, adopt, reset, unmask, hasMapping };
}
