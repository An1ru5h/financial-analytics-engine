import { useEffect, useRef } from 'react';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

// Dialogs can stack (a connect flow opened from the details panel, a
// confirm opened from either), so only the topmost one handles keys.
const openStack = [];

/**
 * Accessible-dialog behaviour for a container ref: moves focus into it on
 * open, keeps Tab cycling inside it, closes on Escape, and hands focus back
 * to whatever was focused before it opened.
 */
export default function useDialog(isOpen, onClose) {
  const ref = useRef(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!isOpen) return undefined;
    const token = {};
    openStack.push(token);
    const previouslyFocused = document.activeElement;
    const node = ref.current;
    const first = node && (node.querySelector('[data-autofocus]') || node.querySelector(FOCUSABLE));
    if (first) first.focus();

    const onKeyDown = (e) => {
      if (openStack[openStack.length - 1] !== token) return;
      if (e.key === 'Escape') {
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab' || !ref.current) return;
      const items = Array.from(ref.current.querySelectorAll(FOCUSABLE)).filter((el) => el.offsetParent !== null);
      if (!items.length) return;
      const firstEl = items[0];
      const lastEl = items[items.length - 1];
      if (e.shiftKey && document.activeElement === firstEl) {
        e.preventDefault();
        lastEl.focus();
      } else if (!e.shiftKey && document.activeElement === lastEl) {
        e.preventDefault();
        firstEl.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      const i = openStack.indexOf(token);
      if (i !== -1) openStack.splice(i, 1);
      if (previouslyFocused && document.contains(previouslyFocused) && typeof previouslyFocused.focus === 'function') {
        previouslyFocused.focus();
      }
    };
  }, [isOpen]);

  return ref;
}
