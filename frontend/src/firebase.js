import { initializeApp } from "firebase/app";
import { 
  getAuth, 
  GoogleAuthProvider, 
  signInWithPopup, 
  signInWithEmailAndPassword, 
  createUserWithEmailAndPassword, 
  signOut, 
  onAuthStateChanged,
  updateProfile
} from "firebase/auth";
import { getFirestore } from "firebase/firestore";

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

// Initialize Firestore Database
// Using the project's native Firestore instance
export const db = getFirestore(app, "ai-studio-09b0fb7d-a078-42d1-848b-cf2c0872a816");

/**
 * Sign in with Google Popup
 */
export const signInWithGoogle = async () => {
  try {
    const result = await signInWithPopup(auth, googleProvider);
    return { user: result.user, error: null };
  } catch (error) {
    console.error("Error signing in with Google:", error);
    return { user: null, error: error.message };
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
    return { user: null, error: error.message };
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
    return { user: null, error: error.message };
  }
};

/**
 * Sign out current user
 */
export const logOut = async () => {
  try {
    await signOut(auth);
    return { success: true, error: null };
  } catch (error) {
    console.error("Error signing out:", error);
    return { success: false, error: error.message };
  }
};

/**
 * Auth state listener
 */
export const onAuthUserChange = (callback) => {
  return onAuthStateChanged(auth, callback);
};

/**
 * Current Firebase ID token, or null when signed out.
 */
export const getIdToken = async () => {
  try {
    return auth.currentUser ? await auth.currentUser.getIdToken() : null;
  } catch (e) {
    return null;
  }
};
