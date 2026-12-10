import React, { useEffect, useState } from 'react';
import SidwellLogo from '../SidwellLogo';
import { onAuthUserChange } from '../../firebase';
import SandboxFlow from './SandboxFlow';

/**
 * /demo: the quarter review on its own, with no sign-in. Only the sample
 * company runs here; using your own files sends you to the app to sign in.
 */
export default function DemoPage() {
  const [user, setUser] = useState(null);
  useEffect(() => onAuthUserChange((u) => setUser(u || null)), []);
  const toApp = () => { window.location.href = '/'; };
  return (
    <div className="h-screen flex flex-col bg-slate-50">
      <header className="no-print shrink-0 bg-white border-b border-slate-200 px-4 md:px-8 py-3 flex items-center justify-between">
        <a href="/" className="flex items-center gap-2.5">
          <SidwellLogo className="w-7 h-7 rounded-md" />
          <span className="font-bold text-slate-900">Sidwell</span>
        </a>
        <button type="button" onClick={toApp} className="text-sm font-semibold text-slate-700 hover:text-slate-900">
          {user ? 'Open the app' : 'Sign in'}
        </button>
      </header>
      <main className="flex-1 min-h-0">
        <SandboxFlow canUseOwnFiles={false} onRequestSignIn={toApp} />
      </main>
    </div>
  );
}
