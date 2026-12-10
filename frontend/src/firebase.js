import { initializeApp } from "firebase/app";
import { 
  getAuth, 
  GoogleAuthProvider, 
  signInWithPopup, 
  signInWithEmailAndPassword, 
  createUserWithEmailAndPassword, 
  signOut,
  onAuthStateChanged,
  updateProfile,
  signInWithCustomToken
} from "firebase/auth";
import * as oidc from "./auth/oidc";

// When the backend uses the firm's own sign-in (AUTH_PROVIDER=oidc), every
// auth function below hands off to auth/oidc.js instead of Firebase.
const usingOidc = async () => (await oidc.loadAuthConfig()).provider === "oidc";

// Firebase configuration for gen-lang-client-0909859049
export const firebaseConfig = {
  apiKey: "AIzaSyCO-r3KY8biKp3qnBFPjuGT73jkRNAlJeM",
  authDomain: "gen-lang-client-0909859049.firebaseapp.com",
  projectId: "gen-lang-client-0909859049",
  storageBucket: "gen-lang-client-0909859049.firebasestorage.app",
  messagingSenderId: "213275553959",
  appId: "1:213275553959:web:79bce6104d2096b2a8eb82"
};

// Initialize Firebase App
export const app = initializeApp(firebaseConfig);

// Initialize Firebase Authentication
export const auth = getAuth(app);
export const googleProvider = new GoogleAuthProvider();


// Friendly copy for the Firebase Auth error codes users are most likely to hit,
// so the UI never has to show a raw "Firebase: Error (auth/xxx)." string.
const AUTH_ERROR_MESSAGES = {
  'auth/invalid-credential': 'Incorrect email or password.',
  'auth/wrong-password': 'Incorrect email or password.',
  'auth/user-not-found': 'No account found with that email.',
  'auth/email-already-in-use': 'An account with that email already exists — try signing in instead.',
  'auth/weak-password': 'Please choose a password with at least 6 characters.',
  'auth/invalid-email': "That doesn't look like a valid email address.",
  'auth/too-many-requests': 'Too many attempts. Please wait a moment and try again.',
  'auth/popup-blocked': 'Your browser blocked the sign-in popup. Please allow popups for this site and try again.',
  'auth/popup-closed-by-user': 'Sign-in was cancelled.',
  'auth/cancelled-popup-request': 'Sign-in was cancelled.',
  'auth/network-request-failed': 'Network error — check your connection and try again.',
  'auth/user-disabled': 'This account has been disabled. Contact support for help.',
  'auth/unauthorized-domain': `Google sign-in isn't enabled for ${typeof window !== 'undefined' ? window.location.hostname : 'this site'}. ` +
    'Add it under Firebase console → Authentication → Settings → Authorized domains.',
  'auth/operation-not-allowed': 'This sign-in method is turned off. Enable it under Firebase console → Authentication → Sign-in method.',
  'auth/invalid-custom-token':'Your sign-in link is invalid or has expired. Please request a new one.',
  'auth/custom-token-mismatch': 'Your sign-in link is invalid or has expired. Please request a new one.',
};

function friendlyAuthError(error) {
  const code = error && error.code;
  if (code && AUTH_ERROR_MESSAGES[code]) return AUTH_ERROR_MESSAGES[code];
  const raw = (error && error.message) || '';
  const cleaned = raw.replace(/^Firebase:\s*/, '').replace(/\s*\(auth\/[^)]+\)\.?$/, '').trim();
  if (cleaned && cleaned !== 'Error') return cleaned;
  return code ? `Sign-in failed (${code}). Please try again.` : 'Something went wrong. Please try again.';
}

/**
 * Sign in with Google Popup
 */
export const signInWithGoogle = async () => {
  if (await usingOidc()) {
    try {
      await oidc.login();
      return { user: null, error: null };
    } catch (error) {
      return { user: null, error: error.message };
    }
  }
  try {
    const result = await signInWithPopup(auth, googleProvider);
    return { user: result.user, error: null };
  } catch (error) {
    console.error("Error signing in with Google:", error);
    return { user: null, error: friendlyAuthError(error) };
  }
};

/**
 * Sign in with Email and Password
 */
export const signInWithEmail = async (email, password) => {
  try {
    const userCredential = await signInWithEmailAndPassword(auth, email, password);
    return { user: userCredential.user, error: null };
  } catch (error) {
    console.error("Error signing in with email/password:", error);
    return { user: null, error: friendlyAuthError(error) };
  }
};

/**
 * Sign up with Email and Password
 */
export const signUpWithEmail = async (email, password, displayName = "") => {
  try {
    const userCredential = await createUserWithEmailAndPassword(auth, email, password);
    if (displayName && userCredential.user) {
      await updateProfile(userCredential.user, { displayName });
    }
    return { user: userCredential.user, error: null };
  } catch (error) {
    console.error("Error creating user with email/password:", error);
    return { user: null, error: friendlyAuthError(error) };
  }
};

/**
 * Sign out current user
 */
export const logOut = async () => {
  if (await usingOidc()) {
    await oidc.logout();
    return { success: true, error: null };
  }
  try {
    await signOut(auth);
    return { success: true, error: null };
  } catch (error) {
    console.error("Error signing out:", error);
    return { success: false, error: error.message };
  }
};

/**
 * Complete a sign-in started on the marketing site (sidwell.ai/signin).
 *
 * That flow ends by redirecting here with a Firebase custom token in the URL
 * fragment (`#t=...`). Fragments are never sent to a server, so the token stays
 * out of access logs and Referer headers — but it is still in the address bar,
 * so we strip it from the URL and from history as soon as it is exchanged.
 *
 * Returns { attempted, success, error }: `attempted` is false when there was no
 * token in the URL at all (the common case — most visits aren't via this flow).
 */
export const completeCustomTokenSignIn = async () => {
  if (await usingOidc()) return oidc.completeLogin();
  const hash = window.location.hash || "";
  const match = hash.match(/[#&]t=([^&]+)/);
  if (!match) return { attempted: false, success: false, error: null };

  const token = decodeURIComponent(match[1]);
  // Clear it immediately so a refresh or a shared URL can't replay it.
  window.history.replaceState(null, "", window.location.pathname + window.location.search);

  try {
    await signInWithCustomToken(auth, token);
    return { attempted: true, success: true, error: null };
  } catch (error) {
    console.error("Custom-token sign-in failed:", error);
    return { attempted: true, success: false, error: friendlyAuthError(error) };
  }
};

/**
 * Auth state listener
 */
export const onAuthUserChange = (callback) => {
  let unsubscribe = () => {};
  let cancelled = false;
  usingOidc().then((isOidc) => {
    if (cancelled) return;
    unsubscribe = isOidc ? oidc.subscribe(callback) : onAuthStateChanged(auth, callback);
  });
  return () => { cancelled = true; unsubscribe(); };
};

/**
 * Current Firebase ID token, or null when signed out.
 */
export const getIdToken = async () => {
  if (await usingOidc()) return oidc.getToken();
  try {
    return auth.currentUser ? await auth.currentUser.getIdToken() : null;
  } catch (e) {
    return null;
  }
};
