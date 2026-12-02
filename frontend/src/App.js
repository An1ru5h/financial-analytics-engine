import React, { useState, useRef, useEffect } from 'react';
import './index.css';
import SuggestedPrompts from './components/SuggestedPrompts';
import ChatMessage from './components/ChatMessage';
import DatabaseInterface from './components/DatabaseInterface';
import { DataCloudIcon } from './components/DataCloudIcons';
import InviteModal from './components/InviteModal';
import ApiKeysModal from './components/ApiKeysModal';
import SidwellLogo from './components/SidwellLogo';
import ConversationItem from './components/ConversationItem';
import ConversationMenu from './components/ConversationMenu';
import RenameModal from './components/RenameModal';
import DeleteConfirmModal from './components/DeleteConfirmModal';
import ArchivedChatsModal from './components/ArchivedChatsModal';
import AuthModal from './components/AuthModal';
import Toast from './components/Toast';
import WorkflowLibrary from './components/close/WorkflowLibrary';
import CloseWorkspace from './components/close/CloseWorkspace';
import ConsolidationWorkspace from './components/consolidation/ConsolidationWorkspace';
import DocumentLibrary from './components/documents/DocumentLibrary';
import useActivityFeed from './hooks/useActivityFeed';
import useServerWakeup, { SLOW_AFTER_MS } from './hooks/useServerWakeup';
import { onAuthUserChange, completeCustomTokenSignIn, logOut } from './firebase';
import { API_ENDPOINTS, apiFetch, apiStream } from './config/api';

// There is deliberately no default user. A fabricated one made an
// unauthenticated visitor render as a signed-in owner: the account menu showed
// investor@sidwell.ai, and `me` claimed role "owner" with
// can_manage_permissions, so Invite-teammate and API-keys appeared before
// /api/me had answered -- and stayed if it never did. The backend returns 401
// for an anonymous caller (AUTH_OPTIONAL=false), so the UI must be able to say
// "not signed in" rather than guess.

const INVITE_PATH_PREFIX = '/invite/';
// Paths that open the Connectors tab directly. /connectors is where the
// QuickBooks OAuth callback lands; /sources is its older landing path.
const CONNECTORS_PATHS = ['/connectors', '/sources'];
// Consolidation is built and routable, but hidden from the sidebar: the buyer
// we target runs a single entity, so the nav entry is off-message for them.
// Set REACT_APP_CONSOLIDATION=true to show it again.
const CONSOLIDATION_IN_NAV = process.env.REACT_APP_CONSOLIDATION === 'true';

function readOAuthReturn() {
  if (typeof window === 'undefined') return null;
  const params = new URLSearchParams(window.location.search);
  const connectedId = params.get('quickbooks_connected') || params.get('xero_connected');
  const error = params.get('quickbooks_error') || params.get('xero_error');
  return connectedId || error ? { connectedId, error } : null;
}

function App() {
  const [messages, setMessages] = useState([]);
  const [inputValue, setInputValue] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  // Separate from isLoading: a turn can be loading before the stream has
  // opened, and only an open stream can be stopped.
  const [canStop, setCanStop] = useState(false);
  const [isSidebarOpen, setIsSidebarOpen] = useState(true);
  const [isHovered, setIsHovered] = useState(false);
  const [currentView, setCurrentView] = useState('chat'); // chat | database | workflows | close
  const [activeWorkflow, setActiveWorkflow] = useState(null);
  const [oauthResult, setOauthResult] = useState(null); // QuickBooks consent return

  // Navigation and responsive state
  const [isMobileDrawerOpen, setIsMobileDrawerOpen] = useState(false);
  const [isSmallScreen, setIsSmallScreen] = useState(typeof window !== 'undefined' ? window.innerWidth < 768 : false);

  // Auth state
  const [user, setUser] = useState(null);
  const [isUserMenuOpen, setIsUserMenuOpen] = useState(false);
  // false until Firebase has reported: "we don't know yet" is a real state and
  // is not the same as "signed out".
  const [authReady, setAuthReady] = useState(false);
  // null until /api/me answers. Every consumer reads it with `me?.`, so an
  // unknown account grants nothing instead of assuming owner.
  const [me, setMe] = useState(null);
  // /api/me failed rather than merely not having answered. Kept apart so the
  // menu can say so instead of showing a blank account as though it were real.
  const [meFailed, setMeFailed] = useState(false);
  // The sign-in dialog. AuthModal and firebase.js::signInWithGoogle were both
  // complete; nothing rendered or called them, because DEFAULT_USER made every
  // visitor look signed in so no button was ever needed.
  const [isAuthModalOpen, setIsAuthModalOpen] = useState(false);
  const [authError, setAuthError] = useState(null);

  // Dataset selection + persisted history
  const [datasets, setDatasets] = useState([]);
  const [selectedDatasetId, setSelectedDatasetId] = useState(null);
  const [history, setHistory] = useState([]);

  // Conversations state & active conversation session
  const [conversations, setConversations] = useState([]);
  const [currentConversationId, setCurrentConversationId] = useState(null);

  // UI state for Rename, Archive, Delete
  const [menuState, setMenuState] = useState({ isOpen: false, conversation: null, position: { top: 0, left: 0 } });
  const [renameModal, setRenameModal] = useState({ isOpen: false, conversation: null });
  const [deleteModal, setDeleteModal] = useState({ isOpen: false, conversation: null });
  const [isDeleteAllModalOpen, setIsDeleteAllModalOpen] = useState(false);
  const [isArchivedModalOpen, setIsArchivedModalOpen] = useState(false);
  const [toast, setToast] = useState({ message: null, undoAction: null });
  // The app's one poll. It only runs for a signed-in session, and it pauses
  // itself while the tab is hidden -- a tab left open for a week must not
  // keep waking a free-tier backend.
  const { dataVersion, lastSync } = useActivityFeed({ enabled: Boolean(user) });
  // Not gated on sign-in: a cold start is most likely on the very first load,
  // before anyone has signed in. /api/health/live needs no token.
  const { isWaking: serverWaking, recheck: recheckServer } = useServerWakeup();
  // A question still unanswered after a few seconds might be the model taking
  // its time, or it might be a server that went back to sleep. Rather than
  // guess from the delay, ask: the probe returns in milliseconds when warm.
  useEffect(() => {
    if (!isLoading) return undefined;
    const t = setTimeout(recheckServer, SLOW_AFTER_MS);
    return () => clearTimeout(t);
  }, [isLoading, recheckServer]);

  const [isInviteModalOpen, setIsInviteModalOpen] = useState(false);
  const [isApiKeysOpen, setIsApiKeysOpen] = useState(false);

  // Invite-link landing: no router in this app, so a plain pathname check.
  const [pendingInviteToken] = useState(() => {
    if (typeof window === 'undefined') return null;
    const { pathname } = window.location;
    return pathname.startsWith(INVITE_PATH_PREFIX)
      ? pathname.slice(INVITE_PATH_PREFIX.length).split('/')[0] || null
      : null;
  });

  const messagesEndRef = useRef(null);
  const streamAbortRef = useRef(null);

  const loadDatasets = async () => {
    try {
      const rows = await apiFetch(API_ENDPOINTS.datasets);
      setDatasets(rows || []);
      setSelectedDatasetId((cur) => cur ?? (rows && rows.length ? rows[0].id : null));
    } catch (e) {
      /* backend not reachable yet */
    }
  };

  /**
   * A sync finished. Say so, and mark the answers it affects -- do not change
   * them.
   *
   * Nothing is re-run automatically. Silently replacing numbers under someone
   * who is reading them, with an audit trail beside them that described the old
   * ones, would undo the whole point of this product. So the answer stands, it
   * is labelled, and re-running is the reader's decision.
   *
   * The match is per source: an answer is only stale if the source that just
   * synced is the one its data came from (audit_metadata.data_source_id) and
   * the sync is newer than the data the answer used.
   */
  useEffect(() => {
    if (!lastSync) return;
    const when = lastSync.created_at || null;
    const summary = lastSync.summary || null;
    setToast({
      message: summary ? `Data refreshed — ${summary}` : 'Data refreshed from a connected source',
      undoAction: null,
    });
    setDatasets([]);
    loadDatasets();
    setMessages((prev) => prev.map((m) => {
      const audit = m.audit_metadata;
      if (!audit || !audit.data_as_of) return m;                    // not built on synced data
      if (lastSync.data_source_id == null) return m;                // can't tell: don't claim
      if (audit.data_source_id !== lastSync.data_source_id) return m;
      if (when && new Date(when) <= new Date(audit.data_as_of)) return m;
      return { ...m, dataStale: { when, summary } };
    }));
    // loadDatasets is stable in practice and re-running on its identity would
    // refetch on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lastSync]);

  const STORAGE_KEY = 'sidwell_conversations';

  const loadLocalConversations = () => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      return raw ? JSON.parse(raw) : [];
    } catch {
      return [];
    }
  };

  const saveLocalConversations = (convs) => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(convs));
    } catch {
      /* ignore */
    }
  };

  const loadConversations = async () => {
    const cached = loadLocalConversations();
    if (cached.length > 0) {
      setConversations(cached);
    }
    try {
      const serverConvs = await apiFetch(API_ENDPOINTS.conversations);
      if (Array.isArray(serverConvs)) {
        const merged = serverConvs.map((sc) => {
          const match = cached.find((c) => c.id === sc.id);
          return {
            ...sc,
            isArchived: sc.is_archived ?? false,
            messages: match?.messages || [],
          };
        });
        setConversations(merged);
        saveLocalConversations(merged);
      }
    } catch (e) {
      /* backend unavailable or offline; cached is displayed */
    }
  };

  const loadHistory = async () => {
    try {
      const rows = await apiFetch(`${API_ENDPOINTS.history}?limit=50`);
      setHistory((rows || []).filter((r) => r.role === 'user'));
    } catch (e) {
      /* ignore */
    }
  };

  const loadMe = async () => {
    try {
      setMe(await apiFetch(API_ENDPOINTS.me));
      setMeFailed(false);
    } catch (e) {
      // Don't invent an account. Leaving `me` null keeps owner-only actions
      // hidden, and the flag lets the menu admit the call failed -- the empty
      // catch here is what used to make a fabricated identity persist for the
      // whole session.
      setMe(null);
      setMeFailed(true);
      // A 401 is not a fault, it is an answer: this deployment requires
      // sign-in and nobody is signed in. Ask, rather than letting every
      // later request fail one at a time. A deployment with
      // AUTH_OPTIONAL=true answers 200 here, so local development is
      // unaffected and no dialog appears.
      if (e && e.status === 401) {
        setIsAuthModalOpen(true);
      }
    }
  };

  // On sign-in: accept a pending invite (if the user arrived via an invite
  // link) *before* anything else touches the API, so a brand-new firebase
  // account joins the inviter's org instead of getting a fresh one of its
  // own.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (user && pendingInviteToken) {
        try {
          await apiFetch(API_ENDPOINTS.acceptInvite, { method: 'POST', body: { token: pendingInviteToken } });
        } catch (e) {
          /* invalid/expired/already-used invite — fall through to the user's own workspace */
        }
        window.history.replaceState({}, '', '/');
      }
      if (cancelled) return;
      await loadDatasets();
      loadConversations();
      loadHistory();
      loadMe();
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  // Backward compatibility: If no conversations exist yet but history is loaded,
  // group legacy queries into conversations so history is preserved.
  useEffect(() => {
    if (conversations.length === 0 && history.length > 0) {
      const synthetic = history.slice(0, 15).map((h, i) => ({
        id: h.session_id && h.session_id !== 'default' ? h.session_id : `conv_legacy_${h.id || i}`,
        title: (h.content || 'Analysis').trim().replace(/\n/g, ' ').slice(0, 50),
        messages: [{ role: 'user', content: h.content }],
        isArchived: false,
        created_at: h.created_at || new Date().toISOString(),
        updated_at: h.created_at || new Date().toISOString(),
      }));
      setConversations(synthetic);
      saveLocalConversations(synthetic);
    }
  }, [history]); // eslint-disable-line react-hooks/exhaustive-deps

  // Arrived on a Connectors deep link (e.g. back from QuickBooks consent):
  // open Data Sources → Connectors, hand it the OAuth result, and tidy the URL
  // back to the root. The hash is kept — it can carry a sign-in token that
  // completeCustomTokenSignIn still needs.
  useEffect(() => {
    if (window.location.pathname === '/close') {
      setCurrentView('close');
      return;
    }
    const oauthReturn = readOAuthReturn();
    if (CONNECTORS_PATHS.includes(window.location.pathname) || oauthReturn) {
      setCurrentView('database');
      if (oauthReturn) setOauthResult(oauthReturn);
      window.history.replaceState({}, '', `/${window.location.hash}`);
    }
  }, []);

  // Detect screen size changes
  useEffect(() => {
    const handleResize = () => setIsSmallScreen(window.innerWidth < 768);
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  // Finish a sign-in that started on the marketing site (sidwell.ai/signin),
  // which redirects here with a Firebase custom token in the URL fragment.
  useEffect(() => {
    completeCustomTokenSignIn()
      .then((r) => {
        // `attempted` is false on a normal visit: there was no token in the
        // URL and nothing to report.
        if (r && r.attempted && !r.success) {
          setAuthError(r.error || 'That sign-in link is invalid or has expired.');
          setIsAuthModalOpen(true);
        }
      })
      .catch(() => {
        setAuthError('Sign-in could not be completed. Please try again.');
        setIsAuthModalOpen(true);
      });
  }, []);

  // Listen to Firebase auth changes. There is no fallback user: signed out is
  // a state the UI shows, not an identity it invents.
  useEffect(() => {
    const unsubscribe = onAuthUserChange((currentUser) => {
      setUser(currentUser || null);
      setAuthReady(true);
      if (currentUser) {
        setIsAuthModalOpen(false);
        setAuthError(null);
      } else {
        // Nothing of the previous account may linger on screen.
        setMe(null);
        setMeFailed(false);
      }
    });
    return () => unsubscribe();
  }, []);

  const handleSignOut = async () => {
    setIsUserMenuOpen(false);
    const { error } = await logOut();
    if (error) {
      setToast({ message: "Couldn't sign out. Please try again.", undoAction: null });
      return;
    }
    // onAuthUserChange clears user/me; clear what is specific to the session.
    setMessages([]);
    setConversations([]);
    setCurrentConversationId(null);
    setHistory([]);
    setDatasets([]);
    setSelectedDatasetId(null);
    setCurrentView('chat');
  };

  // Computed state: sidebar is visually expanded if pinned open OR currently hovered
  const isExpanded = isSidebarOpen || isHovered;

  // Active vs Archived conversations
  const activeConversations = conversations.filter((c) => !c.isArchived);
  const archivedConversations = conversations.filter((c) => c.isArchived);
  const currentConversation = conversations.find((c) => c.id === currentConversationId);

  // Auto-scroll to bottom of chat
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  const handleSelectConversation = async (conv) => {
    setCurrentConversationId(conv.id);
    setCurrentView('chat');
    setIsMobileDrawerOpen(false);

    if (conv.datasetId) {
      setSelectedDatasetId(conv.datasetId);
    }

    if (conv.messages && conv.messages.length > 0) {
      setMessages(conv.messages);
    } else {
      try {
        const rows = await apiFetch(`${API_ENDPOINTS.history}?session_id=${conv.id}&limit=100`);
        const formatted = (rows || []).map((r) => ({
          role: r.role,
          content: r.content,
          data: r.payload?.data,
          plan: r.payload?.plan,
          pushdown_sql: r.payload?.pushdown_sql,
          audit_metadata: r.payload?.audit_metadata,
          evidence: r.payload?.evidence,
        }));
        setMessages(formatted);
        setConversations((prev) => {
          const updated = prev.map((c) => (c.id === conv.id ? { ...c, messages: formatted } : c));
          saveLocalConversations(updated);
          return updated;
        });
      } catch {
        setMessages([]);
      }
    }
  };

  const handleNewAnalysis = () => {
    setCurrentConversationId(null);
    setMessages([]);
    setCurrentView('chat');
    setIsMobileDrawerOpen(false);
  };

  const handleOpenWorkflow = (wf) => {
    setActiveWorkflow(wf || null);
    setCurrentView('close');
    setIsMobileDrawerOpen(false);
  };

  const handleOpenView = (view) => {
    if (view === 'close') setActiveWorkflow(null);
    setCurrentView(view);
    setIsMobileDrawerOpen(false);
  };

  const handleRenameConversation = async (id, newTitle) => {
    setConversations((prev) => {
      const updated = prev.map((c) => (c.id === id ? { ...c, title: newTitle } : c));
      saveLocalConversations(updated);
      return updated;
    });
    setToast({ message: `Chat renamed to "${newTitle}"`, undoAction: null });
    try {
      await apiFetch(API_ENDPOINTS.conversationById(id), {
        method: 'PATCH',
        body: { title: newTitle },
      });
    } catch {
      /* preserved in local state */
    }
  };

  const handleArchiveConversation = async (id) => {
    setConversations((prev) => {
      const updated = prev.map((c) => (c.id === id ? { ...c, isArchived: true } : c));
      saveLocalConversations(updated);
      return updated;
    });

    setToast({
      message: 'Conversation archived',
      undoAction: () => handleUnarchiveConversation(id, false),
    });

    try {
      await apiFetch(API_ENDPOINTS.conversationById(id), {
        method: 'PATCH',
        body: { is_archived: true },
      });
    } catch {
      /* preserved in local state */
    }
  };

  const handleUnarchiveConversation = async (id, showToast = true) => {
    setConversations((prev) => {
      const updated = prev.map((c) => (c.id === id ? { ...c, isArchived: false } : c));
      saveLocalConversations(updated);
      return updated;
    });

    if (showToast) {
      setToast({ message: 'Conversation restored', undoAction: null });
    }

    try {
      await apiFetch(API_ENDPOINTS.conversationById(id), {
        method: 'PATCH',
        body: { is_archived: false },
      });
    } catch {
      /* preserved in local state */
    }
  };

  const handleDeleteConversation = async (id) => {
    setConversations((prev) => {
      const updated = prev.filter((c) => c.id !== id);
      saveLocalConversations(updated);
      return updated;
    });

    if (currentConversationId === id) {
      setCurrentConversationId(null);
      setMessages([]);
    }

    setToast({ message: 'Conversation deleted', undoAction: null });

    try {
      await apiFetch(API_ENDPOINTS.conversationById(id), {
        method: 'DELETE',
      });
    } catch {
      /* preserved in local state */
    }
  };

  const handleDeleteAllConversations = async () => {
    const count = conversations.length;
    setConversations([]);
    saveLocalConversations([]);
    // Clear legacy history too, or the backward-compat effect rebuilds chats from it.
    setHistory([]);
    setCurrentConversationId(null);
    setMessages([]);
    setCurrentView('chat');

    try {
      await apiFetch(API_ENDPOINTS.conversations, { method: 'DELETE' });
      setToast({ message: count === 1 ? '1 chat deleted' : `${count} chats deleted`, undoAction: null });
    } catch {
      // The server still has them; reload so the sidebar shows what's really stored.
      setToast({ message: "Couldn't delete chats on the server. Please try again.", undoAction: null });
      loadConversations();
      loadHistory();
    }
  };

  const handleSendMessage = async (text, datasetIdOverride) => {
    if (!text.trim()) return;

    let convId = currentConversationId;
    let isNewConv = false;
    let convTitle = '';

    if (!convId) {
      convId = 'conv_' + Date.now() + '_' + Math.random().toString(36).substring(2, 7);
      convTitle = text.trim().replace(/\n/g, ' ').slice(0, 50);
      isNewConv = true;
      setCurrentConversationId(convId);
    }

    const userMsg = { role: 'user', content: text };
    setMessages(prev => [...prev, userMsg]);
    setInputValue('');
    setIsLoading(true);

    const now = new Date().toISOString();
    setConversations((prev) => {
      let updated;
      if (isNewConv) {
        const newConv = {
          id: convId,
          title: convTitle || 'New Analysis',
          messages: [userMsg],
          datasetId: datasetIdOverride ?? selectedDatasetId ?? null,
          isArchived: false,
          created_at: now,
          updated_at: now,
        };
        updated = [newConv, ...prev.filter((c) => c.id !== convId)];
      } else {
        updated = prev.map((c) =>
          c.id === convId
            ? {
                ...c,
                messages: [...(c.messages || []), userMsg],
                isArchived: false, // auto-unarchive if a new message is sent
                updated_at: now,
              }
            : c
        );
      }
      saveLocalConversations(updated);
      return updated;
    });

    const requestBody = {
      message: text,
      session_id: convId,
      dataset_id: datasetIdOverride ?? selectedDatasetId ?? undefined,
    };

    // The answer is built up in a plain object and copied into state. Keeping
    // the working copy outside React avoids reading stale state on every one
    // of what may be hundreds of token events.
    const draft = { role: 'assistant', content: '', isStreaming: true, question: text };
    let appended = false;
    let sawAnyEvent = false;

    const sync = () => {
      setMessages((prev) => {
        const next = [...prev];
        if (appended) next[next.length - 1] = { ...draft };
        else next.push({ ...draft });
        return next;
      });
      appended = true;
    };

    // ChatMessage is memoised and renders markdown, so a setState per token
    // would make a long answer crawl. Deltas are batched instead.
    let pending = '';
    let flushTimer = null;
    const flushTokens = () => {
      if (flushTimer != null) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      if (!pending) return;
      draft.content += pending;
      pending = '';
      sync();
    };
    const scheduleFlush = () => {
      if (flushTimer == null) flushTimer = setTimeout(flushTokens, 50);
    };

    const onEvent = (event) => {
      sawAnyEvent = true;
      switch (event.type) {
        case 'stage':
          draft.stages = [...(draft.stages || []), event];
          sync();
          break;
        case 'plan':
          draft.plan = event.plan;
          sync();
          break;
        case 'audit':
          draft.audit_metadata = event.audit_metadata;
          draft.pushdown_sql = event.pushdown_sql;
          sync();
          break;
        case 'data':
          // Arrives before the prose, so the chart is on screen while the
          // explanation is still being written.
          draft.data = event.data;
          sync();
          break;
        case 'token':
          pending += event.content;
          scheduleFlush();
          break;
        case 'error':
          // A dataset this client still remembers but the workspace no
          // longer has (deleted, or carried over from another org). Dropping
          // the selection here is what makes "Try again" able to succeed:
          // without it the retry sends the same dead id and fails the same
          // way, which left the conversation permanently stuck.
          if (event.code === 'dataset_not_found') setSelectedDatasetId(null);
          draft.error = {
            message: event.message || 'Something went wrong.',
            retryable: event.retryable !== false,
          };
          sync();
          break;
        case 'done':
          flushTokens();
          // done.text is authoritative: it is what the server persisted, so
          // the accumulated deltas are replaced rather than trusted.
          if (event.text) draft.content = event.text;
          if (event.evidence != null) draft.evidence = event.evidence;
          if (event.data != null) draft.data = event.data;
          if (event.plan != null) draft.plan = event.plan;
          if (event.pushdown_sql != null) draft.pushdown_sql = event.pushdown_sql;
          if (event.audit_metadata != null) draft.audit_metadata = event.audit_metadata;
          draft.isStreaming = false;
          sync();
          break;
        default:
          break;
      }
    };

    const controller = new AbortController();
    streamAbortRef.current = controller;
    setCanStop(true);

    try {
      await apiStream(API_ENDPOINTS.chatStream, {
        body: requestBody,
        onEvent,
        signal: controller.signal,
      });
      flushTokens();
    } catch (err) {
      flushTokens();
      if (err && err.name === 'AbortError') {
        // Stop was pressed. Whatever arrived is real model output, so it is
        // kept and labelled rather than thrown away.
        draft.stopped = true;
      } else if (!sawAnyEvent) {
        // Nothing arrived at all, so the stream itself is what failed. Fall
        // back to the plain endpoint rather than failing in front of someone:
        // a proxy that buffers SSE, or streaming turned off server-side,
        // should cost the reader nothing but the typing animation.
        try {
          const result = await apiFetch(API_ENDPOINTS.chat, { method: 'POST', body: requestBody });
          draft.content = result.text;
          draft.data = result.data;
          draft.plan = result.plan;
          draft.pushdown_sql = result.pushdown_sql;
          draft.audit_metadata = result.audit_metadata;
          draft.evidence = result.evidence;
        } catch (fallbackErr) {
          draft.error = {
            message: fallbackErr.isNetworkError
              ? fallbackErr.message
              : `Sorry, I couldn't complete that request: ${fallbackErr.message}`,
            // 402 means the AI provider account is out of credit. Offering
            // "Try again" for it sends the reader round a loop that cannot
            // end, so the button is withheld for that one status.
            retryable: fallbackErr.status !== 402,
          };
        }
      } else {
        // It died part-way through. Say so plainly; the figures that already
        // arrived were computed before the explanation and still stand.
        draft.error = {
          message: 'The answer stopped arriving before it was finished.',
          retryable: true,
        };
      }
    } finally {
      draft.isStreaming = false;
      sync();
      streamAbortRef.current = null;
      setCanStop(false);
      setIsLoading(false);

      // Written once, at the end. Saving per token would thrash localStorage.
      const finished = { ...draft };
      setConversations((prev) => {
        const updated = prev.map((c) =>
          c.id === convId
            ? {
                ...c,
                messages: [...(c.messages || []), finished],
                updated_at: new Date().toISOString(),
              }
            : c
        );
        saveLocalConversations(updated);
        return updated;
      });
    }
  };

  const handleStopStreaming = () => {
    if (streamAbortRef.current) streamAbortRef.current.abort();
  };

  const handleRetryMessage = (question) => {
    if (!question || isLoading) return;
    // Drop the failed turn so a retry does not leave two answers to the same
    // question sitting next to each other.
    setMessages((prev) => {
      const next = [...prev];
      while (next.length && next[next.length - 1].role === 'assistant') next.pop();
      if (next.length && next[next.length - 1].role === 'user') next.pop();
      return next;
    });
    handleSendMessage(question);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSendMessage(inputValue);
    }
  };


  const renderChatArea = (isMobileLayout = false) => (
    <div className="flex-1 flex flex-col relative bg-white min-w-0 h-full overflow-hidden">
      {/* Archived banner */}
      {currentConversation?.isArchived && (
        <div className="bg-amber-50 border-b border-amber-200/80 px-4 py-2.5 flex items-center justify-between text-xs text-amber-900 shrink-0 z-20">
          <div className="flex items-center gap-2">
            <svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-amber-700 shrink-0">
              <rect width="20" height="5" x="2" y="3" rx="1" />
              <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" />
              <path d="M10 12h4" />
            </svg>
            <span className="font-medium">This conversation is archived. New messages will automatically restore it.</span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              onClick={() => handleUnarchiveConversation(currentConversation.id)}
              className="font-semibold text-amber-800 hover:text-amber-950 underline cursor-pointer"
            >
              Unarchive
            </button>
            <span className="text-amber-300">·</span>
            <button
              onClick={() => setDeleteModal({ isOpen: true, conversation: currentConversation })}
              className="font-semibold text-rose-600 hover:text-rose-700 cursor-pointer"
            >
              Delete
            </button>
          </div>
        </div>
      )}

      {/* Messages / Canvas */}
      <div className={`flex-1 overflow-y-auto ${isMobileLayout ? 'p-3 pb-28' : 'p-4 md:p-8 pb-32'}`}>
        <div className={`${isMobileLayout ? 'w-full' : 'max-w-3xl mx-auto'} h-full flex flex-col`}>
          {messages.length === 0 ? (
            <SuggestedPrompts
              onSelectPrompt={handleSendMessage}
              onOpenWorkflow={handleOpenWorkflow}
            />
          ) : (
            <div className={isMobileLayout ? 'pb-24' : 'pb-32'}>
              {messages.map((msg, idx) => (
                <ChatMessage
                  key={idx}
                  message={msg}
                  isMobile={isMobileLayout}
                  datasetLabel={datasets.find((d) => d.id === selectedDatasetId)?.display_name}
                  orgName={me?.org_name}
                  onRetry={handleRetryMessage}
                  onRerun={handleRetryMessage}
                />
              ))}

              {/* Only until the first event lands. After that the answer
                  itself is on screen and growing, so a skeleton beneath it
                  would be claiming a second answer was also on its way. */}
              {isLoading && !messages.some((m) => m.isStreaming) && (
                <div className="w-full flex justify-start mb-6">
                  {serverWaking ? (
                    // The skeleton is replaced rather than captioned: two grey
                    // bars that pulse for a minute are what made a cold start
                    // look like a hang, and a caption under them would still
                    // leave the reader watching the bars.
                    <div className="pt-2 max-w-md" role="status" aria-live="polite">
                      <p className="text-sm font-medium text-slate-700">Waking up the server…</p>
                      <p className="mt-1 text-xs leading-relaxed text-slate-500">
                        It sleeps when nobody is using it, so the first question after a
                        quiet spell takes up to a minute. Your question is queued and will
                        run as soon as it is up — nothing is lost.
                      </p>
                    </div>
                  ) : (
                    <div className="pt-2">
                      <div className="h-4 bg-gray-100 rounded w-36 sm:w-48 animate-pulse mb-2"></div>
                      <div className="h-4 bg-gray-100 rounded w-24 sm:w-32 animate-pulse"></div>
                    </div>
                  )}
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
          )}
        </div>
      </div>

      {/* Input Area */}
      <div className={`absolute bottom-0 left-0 right-0 bg-gradient-to-t from-white via-white/95 to-transparent ${isMobileLayout ? 'pt-4 pb-3 px-3' : 'pt-10 pb-6 px-4 md:px-8'}`}>
        <div className={`${isMobileLayout ? 'w-full' : 'max-w-3xl mx-auto'} relative`}>
          <textarea
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask Sidwell..."
            aria-label="Ask Sidwell a question"
            className={`w-full bg-white border border-gray-300 rounded-2xl ${isMobileLayout ? 'pl-3.5 pr-11 py-3 text-sm' : 'pl-4 pr-12 py-4 text-[15px]'} shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent resize-none overflow-hidden`}
            rows={1}
            style={{ minHeight: isMobileLayout ? '46px' : '56px' }}
          />
          {canStop ? (
            <button
              onClick={handleStopStreaming}
              aria-label="Stop generating"
              title="Stop generating"
              className={`absolute ${isMobileLayout ? 'right-2.5 top-2.5 p-1.5' : 'right-3 top-3 p-2'} bg-slate-700 text-white rounded-xl hover:bg-slate-800 transition-colors`}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width={isMobileLayout ? "16" : "18"} height={isMobileLayout ? "16" : "18"} viewBox="0 0 24 24" fill="currentColor" stroke="none"><rect x="6" y="6" width="12" height="12" rx="1.5" /></svg>
            </button>
          ) : (
            <button
              onClick={() => handleSendMessage(inputValue)}
              disabled={!inputValue.trim() || isLoading}
              aria-label="Send message"
              title="Send message"
              className={`absolute ${isMobileLayout ? 'right-2.5 top-2.5 p-1.5' : 'right-3 top-3 p-2'} bg-blue-600 text-white rounded-xl hover:bg-blue-700 disabled:opacity-50 disabled:hover:bg-blue-600 transition-colors`}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width={isMobileLayout ? "16" : "18"} height={isMobileLayout ? "16" : "18"} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m22 2-7 20-4-9-9-4Z" /><path d="M22 2 11 13" /></svg>
            </button>
          )}
          <div className="text-center mt-1.5">
            <span className="text-[10px] sm:text-xs font-semibold text-slate-400 tracking-tight">
              Sidwell can make mistakes. Verify critical financial data.
            </span>
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex flex-col h-screen bg-white font-sans text-gray-900 overflow-hidden">

      {/* Mobile Drawer Trigger (shown only on small screens when desktop sidebar is hidden) */}
      <button
        onClick={() => setIsMobileDrawerOpen(true)}
        className="md:hidden fixed top-3 left-3 z-40 p-2 text-slate-600 hover:text-slate-900 bg-white/90 backdrop-blur-md border border-slate-200 rounded-xl shadow-xs transition-colors"
        title="Open navigation menu"
      >
        <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <line x1="3" y1="12" x2="21" y2="12" />
          <line x1="3" y1="6" x2="21" y2="6" />
          <line x1="3" y1="18" x2="21" y2="18" />
        </svg>
      </button>

      {/* Main Workspace Body */}
      <div className="flex-1 flex overflow-hidden min-w-0 relative">
        {/* Desktop Sidebar: naturally hidden on mobile (hidden md:flex) */}
        <div
          onMouseEnter={() => { if (!isSidebarOpen) setIsHovered(true); }}
          onMouseLeave={() => { if (!isSidebarOpen) setIsHovered(false); }}
          className={`bg-slate-50/95 backdrop-blur-md border-r border-slate-200/80 hidden md:flex flex-col transition-[width,box-shadow,background-color] duration-500 ease-in-out overflow-hidden shrink-0 ${isExpanded ? 'w-64' : 'w-[68px]'
            } ${!isSidebarOpen && isHovered ? 'shadow-2xl z-30' : ''}`}
        >
          {/* Brand Header */}
          <div className="h-16 px-4 border-b border-slate-200/60 flex items-center justify-between whitespace-nowrap overflow-hidden">
            <div className="flex items-center min-w-0">
              <div
                onClick={() => { if (!isSidebarOpen) setIsSidebarOpen(true); }}
                className="w-8 h-8 flex items-center justify-center shadow-xs shrink-0 cursor-pointer hover:opacity-90 transition-opacity"
                title={isSidebarOpen ? "Sidwell Finance" : "Click to pin sidebar"}
              >
                <SidwellLogo className="w-full h-full object-cover" />
              </div>
              <div className={`transition-all duration-500 ease-in-out overflow-hidden ${isExpanded ? 'opacity-100 max-w-[120px] ml-2.5' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
                <span className="font-bold tracking-tight text-slate-900 text-base">SIDWELL</span>
              </div>
            </div>
            <button
              onClick={() => {
                if (isSidebarOpen) {
                  setIsSidebarOpen(false);
                  setIsHovered(false);
                } else {
                  setIsSidebarOpen(true);
                }
              }}
              className={`text-slate-400 hover:text-slate-700 p-1.5 rounded-lg hover:bg-slate-200/60 transition-all duration-500 shrink-0 ${isExpanded ? 'opacity-100 scale-100' : 'opacity-0 scale-75 pointer-events-none'
                }`}
              title={isSidebarOpen ? "Collapse sidebar" : "Pin sidebar open"}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={`transition-transform duration-500 ${isSidebarOpen ? 'rotate-0' : 'rotate-180'}`}>
                <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
                <line x1="9" y1="3" x2="9" y2="21" />
              </svg>
            </button>
          </div>

          {/* Action Button */}
          <div className="p-3">
            <button
              onClick={handleNewAnalysis}
              className={`w-full flex items-center text-sm font-medium rounded-xl transition-all duration-500 shadow-xs border overflow-hidden ${isExpanded ? 'p-2.5 justify-start' : 'h-10 justify-center'
                } ${currentView === 'chat' && messages.length === 0
                  ? 'bg-blue-600 text-white border-blue-600 shadow-blue-500/20'
                  : 'bg-white hover:bg-slate-100 text-slate-800 border-slate-200 hover:border-slate-300'
                }`}
              title="New Analysis"
            >
              <div className="w-5 h-5 flex items-center justify-center shrink-0">
                <svg xmlns="http://www.w3.org/2000/svg" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
              </div>
              <span className={`transition-all duration-500 ease-in-out whitespace-nowrap overflow-hidden text-left ${isExpanded ? 'opacity-100 max-w-[130px] ml-2' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
                New Analysis
              </span>
            </button>
          </div>

          {/* Navigation & Recent History */}
          <div className="px-3 flex-1 overflow-y-auto overflow-x-hidden flex flex-col space-y-5">
            <div className="space-y-1">
              <button
                onClick={() => setCurrentView('chat')}
                className={`w-full flex items-center rounded-xl transition-all duration-300 overflow-hidden ${isExpanded ? 'p-2 space-x-3 text-left' : 'h-10 justify-center'
                  } ${currentView === 'chat'
                    ? 'bg-slate-200/80 text-slate-900 font-semibold'
                    : 'text-slate-600 hover:bg-slate-200/50 hover:text-slate-900'
                  }`}
                title="Ask Sidwell"
              >
                <div className="w-5 h-5 flex items-center justify-center shrink-0">
                  <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
                </div>
                <span className={`text-sm whitespace-nowrap overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[150px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                  Ask Sidwell
                </span>
              </button>

              {[
                {
                  view: 'documents',
                  label: 'Documents',
                  icon: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /></>,
                },
                {
                  view: 'close',
                  label: 'Monthly close',
                  icon: <><rect x="3" y="4" width="18" height="17" rx="2" /><path d="M3 9h18M8 2v4M16 2v4" /></>,
                },
                ...(CONSOLIDATION_IN_NAV ? [{
                  view: 'consolidation',
                  label: 'Consolidation',
                  icon: <><circle cx="6" cy="6" r="3" /><circle cx="18" cy="6" r="3" /><circle cx="12" cy="18" r="3" /><path d="M8 8l3 7M16 8l-3 7" /></>,
                }] : []),
              ].map((item) => (
                <button
                  key={item.view}
                  onClick={() => handleOpenView(item.view)}
                  className={`w-full flex items-center rounded-xl transition-all duration-300 overflow-hidden ${isExpanded ? 'p-2 space-x-3 text-left' : 'h-10 justify-center'
                    } ${currentView === item.view
                      ? 'bg-slate-200/80 text-slate-900 font-semibold'
                      : 'text-slate-600 hover:bg-slate-200/50 hover:text-slate-900'
                    }`}
                  title={item.label}
                >
                  <div className="w-5 h-5 flex items-center justify-center shrink-0">
                    <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{item.icon}</svg>
                  </div>
                  <span className={`text-sm whitespace-nowrap overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[150px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                    {item.label}
                  </span>
                </button>
              ))}

              <button
                onClick={() => setCurrentView('database')}
                className={`w-full flex items-center rounded-xl transition-all duration-300 overflow-hidden ${isExpanded ? 'p-2 space-x-3 text-left' : 'h-10 justify-center'
                  } ${currentView === 'database'
                    ? 'bg-slate-200/80 text-slate-900 font-semibold'
                    : 'text-slate-600 hover:bg-slate-200/50 hover:text-slate-900'
                  }`}
                title="Data Sources"
              >
                <div className="w-5 h-5 flex items-center justify-center shrink-0">
                  <DataCloudIcon size={18} />
                </div>
                <div className={`flex items-center justify-between flex-1 overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[150px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                  <span className="text-sm whitespace-nowrap">Data Sources</span>
                  <span className="w-2 h-2 rounded-full bg-emerald-500 shrink-0 ml-1.5"></span>
                </div>
              </button>
            </div>

            {/* Conversations List */}
            <div className="flex-1 flex flex-col min-h-0">
              <div className={`text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-2 px-2 flex items-center justify-between transition-all duration-500 overflow-hidden ${isExpanded ? 'opacity-100 max-h-6' : 'opacity-0 max-h-0 pointer-events-none'}`}>
                <span>Recent Investigations</span>
                <div className="flex items-center gap-2">
                  {activeConversations.length > 0 && (
                    <span className="text-[10px] font-normal text-slate-400">
                      {activeConversations.length}
                    </span>
                  )}
                  {conversations.length > 0 && (
                    <button
                      onClick={() => setIsDeleteAllModalOpen(true)}
                      className="text-[10px] font-semibold normal-case tracking-normal text-slate-400 hover:text-rose-600 transition-colors"
                      title="Delete all chats"
                    >
                      Clear all
                    </button>
                  )}
                </div>
              </div>

              <div className="space-y-1 overflow-y-auto flex-1 pr-1">
                {activeConversations.length > 0 ? (
                  activeConversations.map((conv) => (
                    <ConversationItem
                      key={conv.id}
                      conversation={conv}
                      isActive={currentView === 'chat' && currentConversationId === conv.id}
                      isExpanded={isExpanded}
                      onSelect={handleSelectConversation}
                      onOpenMenu={(c, pos) => setMenuState({ isOpen: true, conversation: c, position: pos })}
                    />
                  ))
                ) : (
                  <div className={`px-2 py-3 text-center transition-all duration-500 ${isExpanded ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}>
                    <p className="text-[11px] text-slate-400 italic">No recent investigations</p>
                  </div>
                )}
              </div>

              {/* Archived chats button */}
              {archivedConversations.length > 0 && (
                <div className="pt-2 border-t border-slate-200/50 mt-1">
                  <button
                    onClick={() => setIsArchivedModalOpen(true)}
                    className={`w-full flex items-center rounded-xl text-slate-500 hover:text-slate-800 hover:bg-slate-200/50 transition-colors ${
                      isExpanded ? 'px-2.5 py-1.5 justify-between' : 'h-9 justify-center'
                    }`}
                    title={`Archived chats (${archivedConversations.length})`}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="shrink-0 text-slate-400">
                        <rect width="20" height="5" x="2" y="3" rx="1" />
                        <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" />
                        <path d="M10 12h4" />
                      </svg>
                      {isExpanded && <span className="text-xs font-medium truncate">Archived chats</span>}
                    </div>
                    {isExpanded && (
                      <span className="text-[10px] font-semibold bg-slate-200 text-slate-600 px-1.5 py-0.5 rounded-full">
                        {archivedConversations.length}
                      </span>
                    )}
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* User Account / Profile Footer */}
          <div className="p-3 border-t border-slate-200/60">
            <div className="relative">
              <button
                onClick={() => setIsUserMenuOpen(!isUserMenuOpen)}
                aria-label="Account menu"
                aria-haspopup="menu"
                aria-expanded={isUserMenuOpen}
                className={`w-full flex items-center rounded-xl hover:bg-slate-200/60 transition-all duration-300 ${isExpanded ? 'p-2 space-x-2.5 justify-start' : 'p-2 justify-center'
                  }`}
              >
                {user?.photoURL ? (
                  <img
                    src={user.photoURL}
                    alt="Profile"
                    className="w-7 h-7 rounded-full object-cover ring-1 ring-slate-300 shrink-0"
                  />
                ) : (
                  <div className="w-7 h-7 rounded-full bg-blue-600 text-white text-xs font-bold flex items-center justify-center shrink-0">
                    {((user?.displayName || user?.email || '?'))[0].toUpperCase()}
                  </div>
                )}
                <div className={`flex flex-col text-left overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[130px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                  <span className="text-xs font-semibold text-slate-800 truncate">
                    {user?.displayName || user?.email || (authReady ? 'Not signed in' : 'Checking…')}
                  </span>
                  <span className="text-[10px] text-slate-400 truncate">
                    {user?.displayName ? user?.email : ''}
                  </span>
                </div>
              </button>

              {isUserMenuOpen && isExpanded && (
                <div className="absolute bottom-full left-0 right-0 mb-2 bg-white rounded-xl shadow-xl border border-slate-200 p-1.5 z-50 animate-in fade-in zoom-in-95">
                  <div className="px-3 py-2 border-b border-slate-100">
                    <p className="text-xs font-semibold text-slate-900 truncate">
                      {user?.displayName || user?.email || (authReady ? 'Not signed in' : 'Checking…')}
                    </p>
                    <p className="text-[10px] text-slate-400 truncate">{user?.displayName ? user?.email : ''}</p>
                    {meFailed && (
                      <p className="mt-1 text-[10px] text-amber-700">
                        Couldn’t load your account. Some actions are hidden until it loads.
                      </p>
                    )}
                  </div>
                  {me?.role === 'owner' && (
                    <button
                      onClick={() => { setIsInviteModalOpen(true); setIsUserMenuOpen(false); }}
                      className="w-full mt-1 flex items-center space-x-2 px-3 py-2 text-xs text-slate-700 hover:bg-slate-100 rounded-lg transition-colors font-medium"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z" />
                      </svg>
                      <span>Invite teammate</span>
                    </button>
                  )}
                  {me?.role === 'owner' && (
                    <button
                      onClick={() => { setIsApiKeysOpen(true); setIsUserMenuOpen(false); }}
                      className="w-full flex items-center space-x-2 px-3 py-2 text-xs text-slate-700 hover:bg-slate-100 rounded-lg transition-colors font-medium"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z" />
                      </svg>
                      <span>API keys</span>
                    </button>
                  )}
                  {user ? (
                    <button
                      onClick={handleSignOut}
                      className="w-full mt-1 flex items-center space-x-2 px-3 py-2 text-xs text-slate-700 hover:bg-slate-100 rounded-lg transition-colors font-medium border-t border-slate-100 pt-2.5"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
                      </svg>
                      <span>Sign out</span>
                    </button>
                  ) : (
                    <button
                      onClick={() => { setIsUserMenuOpen(false); setIsAuthModalOpen(true); }}
                      className="w-full mt-1 flex items-center justify-center space-x-2 px-3 py-2 text-xs bg-blue-600 text-white hover:bg-blue-700 rounded-lg transition-colors font-semibold"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M11 16l-4-4m0 0l4-4m-4 4h14m-5 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
                      </svg>
                      <span>Sign in</span>
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Main Content Area: seamlessly responsive across Desktop and Mobile */}
        <div className="flex-1 flex flex-col min-w-0 overflow-hidden bg-white">
          {currentView === 'database' ? (
            <DatabaseInterface
              isMobile={isSmallScreen}
              user={user}
              authReady={authReady}
              onDataChanged={loadDatasets}
              dataVersion={dataVersion}
              onRequestSignIn={() => setIsAuthModalOpen(true)}
              oauthResult={oauthResult}
              onOAuthResultHandled={() => setOauthResult(null)}
              onOpenClose={() => handleOpenView('close')}
              onNavigateToChat={(prompt, datasetId) => {
                setCurrentView('chat');
                if (datasetId) setSelectedDatasetId(datasetId);
                if (prompt) {
                  handleSendMessage(prompt, datasetId);
                }
              }}
            />
          ) : currentView === 'workflows' ? (
            <WorkflowLibrary onOpenWorkflow={handleOpenWorkflow} />
          ) : currentView === 'close' ? (
            <CloseWorkspace
              key={activeWorkflow?.id || 'close'}
              workflowTitle={activeWorkflow?.title}
              onBackToWorkflows={activeWorkflow ? () => handleOpenView('workflows') : null}
              onOpenConnectors={() => handleOpenView('database')}
            />
          ) : currentView === 'consolidation' ? (
            <ConsolidationWorkspace />
          ) : currentView === 'documents' ? (
            <DocumentLibrary />
          ) : (
            renderChatArea(isSmallScreen)
          )}
        </div>
      </div>

      {/* Slide-out Mobile Navigation Drawer */}
      {isMobileDrawerOpen && (
        <div className="fixed inset-0 z-50 flex">
          {/* Backdrop */}
          <div
            onClick={() => setIsMobileDrawerOpen(false)}
            className="fixed inset-0 bg-slate-900/50 backdrop-blur-xs transition-opacity"
          />

          {/* Drawer Panel */}
          <div className="relative w-72 max-w-[80vw] bg-white h-full shadow-2xl flex flex-col z-10 animate-in slide-in-from-left duration-300">
            {/* Header */}
            <div className="h-16 px-4 border-b border-slate-100 flex items-center justify-between">
              <div className="flex items-center space-x-2.5">
                <div className="w-8 h-8 flex items-center justify-center shadow-xs">
                  <SidwellLogo className="w-full h-full object-cover" />
                </div>
                <div>
                  <span className="font-bold tracking-tight text-slate-900 text-base block leading-none">SIDWELL</span>
                  <span className="text-[10px] text-slate-400 font-medium">Financial Intelligence</span>
                </div>
              </div>
              <button
                onClick={() => setIsMobileDrawerOpen(false)}
                className="p-1.5 text-slate-400 hover:text-slate-700 hover:bg-slate-100 rounded-lg transition"
                title="Close menu"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>

            {/* New Analysis Action */}
            <div className="p-3">
              <button
                onClick={handleNewAnalysis}
                className="w-full flex items-center gap-2 px-3 py-2.5 text-sm font-semibold rounded-xl bg-blue-600 text-white shadow-xs hover:bg-blue-700 transition"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M12 5v14" /><path d="M5 12h14" />
                </svg>
                <span>New Analysis</span>
              </button>
            </div>

            {/* Nav List */}
            <div className="px-3 flex-1 overflow-y-auto space-y-4">
              <div className="space-y-1">
                <span className="px-2 text-[10px] font-bold text-slate-400 uppercase tracking-wider">Workspace</span>
                <button
                  onClick={() => { setCurrentView('chat'); setIsMobileDrawerOpen(false); }}
                  className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium transition ${currentView === 'chat'
                      ? 'bg-slate-100 text-slate-900 font-semibold'
                      : 'text-slate-600 hover:bg-slate-50'
                    }`}
                >
                  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                  </svg>
                  <span>Ask Sidwell</span>
                </button>

                {[
                  { view: 'documents', label: 'Documents' },
                  { view: 'close', label: 'Monthly close' },
                  { view: 'consolidation', label: 'Consolidation' },
                ].map((item) => (
                  <button
                    key={item.view}
                    onClick={() => { handleOpenView(item.view); setIsMobileDrawerOpen(false); }}
                    className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium transition ${currentView === item.view
                        ? 'bg-slate-100 text-slate-900 font-semibold'
                        : 'text-slate-600 hover:bg-slate-50'
                      }`}
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      {item.view === 'documents'
                        ? <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /></>
                        : item.view === 'close'
                        ? <><rect x="3" y="4" width="18" height="17" rx="2" /><path d="M3 9h18M8 2v4M16 2v4" /></>
                        : item.view === 'consolidation'
                        ? <><circle cx="6" cy="6" r="3" /><circle cx="18" cy="6" r="3" /><circle cx="12" cy="18" r="3" /><path d="M8 8l3 7M16 8l-3 7" /></>
                        : <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><path d="M17.5 14v7M14 17.5h7" /></>}
                    </svg>
                    <span>{item.label}</span>
                  </button>
                ))}

                <button
                  onClick={() => { setCurrentView('database'); setIsMobileDrawerOpen(false); }}
                  className={`w-full flex items-center justify-between px-3 py-2 rounded-lg text-sm font-medium transition ${currentView === 'database'
                      ? 'bg-slate-100 text-slate-900 font-semibold'
                      : 'text-slate-600 hover:bg-slate-50'
                    }`}
                >
                  <div className="flex items-center gap-2.5">
                    <DataCloudIcon size={16} />
                    <span>Data Sources</span>
                  </div>
                  <span className="w-2 h-2 rounded-full bg-emerald-500"></span>
                </button>
              </div>

              {/* Recent Investigations (mobile) */}
              <div className="space-y-1">
                <div className="flex items-center justify-between px-2">
                  <span className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Recent Investigations</span>
                  <div className="flex items-center gap-3">
                    {archivedConversations.length > 0 && (
                      <button
                        onClick={() => {
                          setIsArchivedModalOpen(true);
                          setIsMobileDrawerOpen(false);
                        }}
                        className="text-[10px] text-blue-600 hover:underline font-medium"
                      >
                        Archived ({archivedConversations.length})
                      </button>
                    )}
                    {conversations.length > 0 && (
                      <button
                        onClick={() => {
                          setIsDeleteAllModalOpen(true);
                          setIsMobileDrawerOpen(false);
                        }}
                        className="text-[10px] text-slate-500 hover:text-rose-600 font-medium"
                      >
                        Clear all
                      </button>
                    )}
                  </div>
                </div>
                {activeConversations.length > 0 ? (
                  <div className="space-y-1">
                    {activeConversations.map((conv) => (
                      <ConversationItem
                        key={conv.id}
                        conversation={conv}
                        isActive={currentView === 'chat' && currentConversationId === conv.id}
                        isExpanded={true}
                        onSelect={handleSelectConversation}
                        onOpenMenu={(c, pos) => setMenuState({ isOpen: true, conversation: c, position: pos })}
                      />
                    ))}
                  </div>
                ) : (
                  <p className="px-3 text-xs italic text-slate-400 py-1">No active investigations</p>
                )}
              </div>
            </div>

            {/* Footer User Auth */}
            <div className="p-3 border-t border-slate-100">
              <div className="flex items-center justify-between p-2 rounded-xl bg-slate-50">
                <div className="flex items-center space-x-2 min-w-0">
                  {user?.photoURL ? (
                    <img src={user.photoURL} alt="Avatar" className="w-8 h-8 rounded-full object-cover" />
                  ) : (
                    <div className="w-8 h-8 rounded-full bg-blue-600 text-white text-xs font-bold flex items-center justify-center">
                      {(user?.displayName || user?.email || '?')[0].toUpperCase()}
                    </div>
                  )}
                  <div className="min-w-0">
                    <p className="text-xs font-semibold text-slate-900 truncate">
                      {user?.displayName || user?.email || (authReady ? 'Not signed in' : 'Checking…')}
                    </p>
                    <p className="text-[10px] text-slate-500 truncate">{user?.displayName ? user?.email : ''}</p>
                  </div>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  {me?.role === 'owner' && (
                    <button
                      onClick={() => { setIsInviteModalOpen(true); setIsMobileDrawerOpen(false); }}
                      className="p-1.5 text-slate-500 hover:bg-slate-100 rounded-lg transition"
                      title="Invite teammate"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z" />
                      </svg>
                    </button>
                  )}
                  {me?.role === 'owner' && (
                    <button
                      onClick={() => { setIsApiKeysOpen(true); setIsMobileDrawerOpen(false); }}
                      className="p-1.5 text-slate-500 hover:bg-slate-100 rounded-lg transition"
                      title="API keys"
                      aria-label="API keys"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z" />
                      </svg>
                    </button>
                  )}
                  {user ? (
                    <button
                      onClick={() => { setIsMobileDrawerOpen(false); handleSignOut(); }}
                      className="p-1.5 text-slate-500 hover:bg-slate-100 rounded-lg transition"
                      title="Sign out"
                      aria-label="Sign out"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
                      </svg>
                    </button>
                  ) : (
                    <button
                      onClick={() => { setIsMobileDrawerOpen(false); setIsAuthModalOpen(true); }}
                      className="px-2.5 py-1.5 text-xs font-semibold bg-blue-600 text-white hover:bg-blue-700 rounded-lg transition"
                    >
                      Sign in
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}


      {/* Invite Teammate Modal */}
      <AuthModal
        isOpen={isAuthModalOpen}
        onClose={() => { setIsAuthModalOpen(false); setAuthError(null); }}
        initialError={authError}
        onAuthSuccess={() => { setAuthError(null); }}
      />

      <InviteModal isOpen={isInviteModalOpen} onClose={() => setIsInviteModalOpen(false)} />
      <ApiKeysModal isOpen={isApiKeysOpen} onClose={() => setIsApiKeysOpen(false)} />

      {/* Conversation Context Menu */}
      <ConversationMenu
        isOpen={menuState.isOpen}
        position={menuState.position}
        isArchived={menuState.conversation?.isArchived}
        onClose={() => setMenuState({ isOpen: false, conversation: null, position: { top: 0, left: 0 } })}
        onRename={() => {
          if (menuState.conversation) {
            setRenameModal({ isOpen: true, conversation: menuState.conversation });
          }
        }}
        onArchive={() => {
          if (menuState.conversation) {
            if (menuState.conversation.isArchived) {
              handleUnarchiveConversation(menuState.conversation.id);
            } else {
              handleArchiveConversation(menuState.conversation.id);
            }
          }
        }}
        onDelete={() => {
          if (menuState.conversation) {
            setDeleteModal({ isOpen: true, conversation: menuState.conversation });
          }
        }}
      />

      {/* Rename Modal */}
      <RenameModal
        isOpen={renameModal.isOpen}
        initialTitle={renameModal.conversation?.title || ''}
        onClose={() => setRenameModal({ isOpen: false, conversation: null })}
        onSave={(newTitle) => {
          if (renameModal.conversation) {
            handleRenameConversation(renameModal.conversation.id, newTitle);
          }
        }}
      />

      {/* Delete Confirmation Modal */}
      <DeleteConfirmModal
        isOpen={deleteModal.isOpen}
        chatTitle={deleteModal.conversation?.title || 'this conversation'}
        onClose={() => setDeleteModal({ isOpen: false, conversation: null })}
        onConfirm={() => {
          if (deleteModal.conversation) {
            handleDeleteConversation(deleteModal.conversation.id);
          }
        }}
      />

      {/* Delete All Chats Confirmation Modal */}
      <DeleteConfirmModal
        isOpen={isDeleteAllModalOpen}
        deleteAll
        chatCount={conversations.length}
        onClose={() => setIsDeleteAllModalOpen(false)}
        onConfirm={handleDeleteAllConversations}
      />

      {/* Archived Chats Management Modal */}
      <ArchivedChatsModal
        isOpen={isArchivedModalOpen}
        onClose={() => setIsArchivedModalOpen(false)}
        archivedConversations={archivedConversations}
        onOpenConversation={handleSelectConversation}
        onUnarchiveConversation={handleUnarchiveConversation}
        onDeleteConversation={(conv) => setDeleteModal({ isOpen: true, conversation: conv })}
      />

      {/* Floating Action Toast */}
      <Toast
        message={toast.message}
        undoAction={toast.undoAction}
        onClose={() => setToast({ message: null, undoAction: null })}
      />
    </div>
  );
}

export default App;

