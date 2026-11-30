// Company single sign-on over OpenID Connect (authorization code + PKCE).
//
// Used when the backend reports AUTH_PROVIDER=oidc (GET /api/auth/config),
// typically in a private deployment. The browser signs in with the firm's
// identity provider (Entra ID, Okta ...) and sends the ID token as the bearer
// token; the backend verifies it against the provider's keys. No client secret
// is involved, and tokens live in sessionStorage (gone when the tab closes).

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL
  || (process.env.NODE_ENV === 'production' ? 'https://sidwell-backend-hjfr.onrender.com' : 'http://localhost:8000');

export const CALLBACK_PATH = '/auth/callback';
const STORE = 'sidwell.oidc';
const PENDING = 'sidwell.oidc.pending';

let configPromise = null;
const listeners = new Set();

export function loadAuthConfig() {
  if (!configPromise) {
    // Anything other than a clear "oidc" from the server means the usual Firebase sign-in.
    configPromise = (typeof fetch === 'function'
      ? fetch(`${API_BASE_URL}/api/auth/config`).then((r) => (r.ok ? r.json() : { provider: 'firebase' }))
      : Promise.resolve({ provider: 'firebase' })
    ).catch(() => ({ provider: 'firebase' }));
  }
  return configPromise;
}

let discoveryPromise = null;
async function discovery(cfg) {
  if (!discoveryPromise) {
    discoveryPromise = fetch(`${cfg.issuer}/.well-known/openid-configuration`).then((r) => {
      if (!r.ok) throw new Error('Could not reach the sign-in provider.');
      return r.json();
    });
  }
  return discoveryPromise;
}

function b64url(bytes) {
  let s = '';
  bytes.forEach((b) => { s += String.fromCharCode(b); });
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function randomString(n = 32) {
  const a = new Uint8Array(n);
  window.crypto.getRandomValues(a);
  return b64url(a);
}

async function challengeFor(verifier) {
  const digest = await window.crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return b64url(new Uint8Array(digest));
}

export function decodeJwt(token) {
  try {
    const part = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    const json = decodeURIComponent(atob(part).split('').map((c) => `%${(`00${c.charCodeAt(0).toString(16)}`).slice(-2)}`).join(''));
    return JSON.parse(json);
  } catch {
    return null;
  }
}

function read() {
  try { return JSON.parse(sessionStorage.getItem(STORE) || 'null'); } catch { return null; }
}

function write(v) {
  try {
    if (v) sessionStorage.setItem(STORE, JSON.stringify(v)); else sessionStorage.removeItem(STORE);
  } catch { /* storage blocked: the session just won't survive a reload */ }
  const u = currentUser();
  listeners.forEach((cb) => cb(u));
}

function validToken() {
  const s = read();
  if (!s || !s.id_token) return null;
  const claims = decodeJwt(s.id_token);
  if (!claims || !claims.exp || claims.exp * 1000 < Date.now() + 30000) return null;
  return s.id_token;
}

export function currentUser() {
  const t = validToken();
  if (!t) return null;
  const c = decodeJwt(t);
  return {
    uid: `oidc|${c.sub}`,
    email: c.email || c.preferred_username || null,
    displayName: c.name || c.preferred_username || c.email || 'Signed in',
    photoURL: null,
    sso: true,
  };
}

export async function getToken() {
  return validToken();
}

export async function login() {
  const cfg = await loadAuthConfig();
  const d = await discovery(cfg);
  const verifier = randomString(48);
  const state = randomString(16);
  const nonce = randomString(16);
  const redirectUri = `${window.location.origin}${CALLBACK_PATH}`;
  sessionStorage.setItem(PENDING, JSON.stringify({ verifier, state, nonce, redirectUri, returnTo: window.location.pathname }));
  const url = new URL(d.authorization_endpoint);
  Object.entries({
    response_type: 'code', client_id: cfg.client_id, redirect_uri: redirectUri, scope: cfg.scopes || 'openid profile email',
    state, nonce, code_challenge: await challengeFor(verifier), code_challenge_method: 'S256',
  }).forEach(([k, v]) => url.searchParams.set(k, v));
  window.location.assign(url.toString());
}

// Finish sign-in when the provider redirects back. Returns { attempted, success, error }.
export async function completeLogin() {
  if (window.location.pathname !== CALLBACK_PATH) return { attempted: false, success: false, error: null };
  const params = new URLSearchParams(window.location.search);
  let pending = null;
  try { pending = JSON.parse(sessionStorage.getItem(PENDING) || 'null'); } catch { /* ignore */ }
  sessionStorage.removeItem(PENDING);
  window.history.replaceState(null, '', (pending && pending.returnTo) || '/');
  if (params.get('error')) return { attempted: true, success: false, error: params.get('error_description') || params.get('error') };
  if (!pending || params.get('state') !== pending.state) {
    return { attempted: true, success: false, error: 'Sign-in could not be verified. Please try again.' };
  }
  try {
    const cfg = await loadAuthConfig();
    const d = await discovery(cfg);
    const res = await fetch(d.token_endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        grant_type: 'authorization_code', code: params.get('code'), redirect_uri: pending.redirectUri,
        client_id: cfg.client_id, code_verifier: pending.verifier,
      }),
    });
    const tokens = await res.json();
    if (!res.ok || !tokens.id_token) throw new Error(tokens.error_description || 'The sign-in provider refused the sign-in.');
    const claims = decodeJwt(tokens.id_token);
    if (!claims || claims.nonce !== pending.nonce) throw new Error('Sign-in could not be verified. Please try again.');
    write({ id_token: tokens.id_token });
    return { attempted: true, success: true, error: null };
  } catch (e) {
    return { attempted: true, success: false, error: e.message };
  }
}

export async function logout() {
  const s = read();
  write(null);
  try {
    const cfg = await loadAuthConfig();
    const d = await discovery(cfg);
    if (d.end_session_endpoint && s && s.id_token) {
      const url = new URL(d.end_session_endpoint);
      url.searchParams.set('id_token_hint', s.id_token);
      url.searchParams.set('post_logout_redirect_uri', window.location.origin);
      window.location.assign(url.toString());
    }
  } catch { /* signed out locally either way */ }
}

export function subscribe(cb) {
  listeners.add(cb);
  cb(currentUser());
  return () => listeners.delete(cb);
}
