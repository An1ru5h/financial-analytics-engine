import React, { useState, useRef, useEffect } from 'react';
import './index.css';
import SuggestedPrompts from './components/SuggestedPrompts';
import ChatMessage from './components/ChatMessage';
import DatabaseInterface from './components/DatabaseInterface';
import { DataCloudIcon } from './components/DataCloudIcons';
import AuthModal from './components/AuthModal';
import InviteModal from './components/InviteModal';
import SidwellLogo from './components/SidwellLogo';
import { onAuthUserChange, logOut, completeCustomTokenSignIn } from './firebase';
import { API_ENDPOINTS, apiFetch, setActiveClientId } from './config/api';

const INVITE_PATH_PREFIX = '/invite/';

function App() {
  const [messages, setMessages] = useState([]);
  const [inputValue, setInputValue] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isSidebarOpen, setIsSidebarOpen] = useState(true);
  const [isHovered, setIsHovered] = useState(false);
  const [currentView, setCurrentView] = useState('chat');

  // Navigation and responsive state
  const [isMobileDrawerOpen, setIsMobileDrawerOpen] = useState(false);
  const [isSmallScreen, setIsSmallScreen] = useState(typeof window !== 'undefined' ? window.innerWidth < 768 : false);

  // Auth state
  const [user, setUser] = useState(null);
  const [isAuthModalOpen, setIsAuthModalOpen] = useState(false);
  const [isUserMenuOpen, setIsUserMenuOpen] = useState(false);
  const [authError, setAuthError] = useState(null);
  const [authReady, setAuthReady] = useState(false);
  const [me, setMe] = useState(null);

  // Dataset selection + persisted history
  const [datasets, setDatasets] = useState([]);
  const [selectedDatasetId, setSelectedDatasetId] = useState(null);
  const [history, setHistory] = useState([]);

  // Clients (a firm's end clients — the tenancy switcher)
  const [clients, setClients] = useState([]);
  const [selectedClientId, setSelectedClientId] = useState(null);
  const [isAddingClient, setIsAddingClient] = useState(false);
  const [newClientName, setNewClientName] = useState('');
  const [isInviteModalOpen, setIsInviteModalOpen] = useState(false);

  // Invite-link landing: no router in this app, so a plain pathname check.
  const [pendingInviteToken] = useState(() => {
    if (typeof window === 'undefined') return null;
    const { pathname } = window.location;
    return pathname.startsWith(INVITE_PATH_PREFIX)
      ? pathname.slice(INVITE_PATH_PREFIX.length).split('/')[0] || null
      : null;
  });

  const messagesEndRef = useRef(null);

  const loadDatasets = async () => {
    try {
      const rows = await apiFetch(API_ENDPOINTS.datasets);
      setDatasets(rows || []);
      setSelectedDatasetId((cur) => cur ?? (rows && rows.length ? rows[0].id : null));
    } catch (e) {
      /* backend not reachable yet */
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
    } catch (e) {
      /* backend not reachable yet */
    }
  };

  const loadClients = async () => {
    try {
      const rows = await apiFetch(API_ENDPOINTS.clients);
      setClients(rows || []);
      const active = rows && rows.length ? rows[0].id : null;
      setSelectedClientId(active);
      setActiveClientId(active);
      return active;
    } catch (e) {
      return null;
    }
  };

  // On sign-in: accept a pending invite (if the user arrived via an invite
  // link) *before* anything else touches the API, so a brand-new firebase
  // account joins the inviter's org instead of getting a fresh one of its
  // own; then load the client list (which sets the active X-Client-Id
  // apiFetch attaches everywhere) before loading datasets/history.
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
      await loadClients();
      if (cancelled) return;
      await loadDatasets();
      loadHistory();
      loadMe();
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  const handleSwitchClient = async (id) => {
    setSelectedClientId(id);
    setActiveClientId(id);
    setMessages([]);
    setSelectedDatasetId(null);
    await loadDatasets();
    loadHistory();
  };

  const handleCreateClient = async () => {
    const name = newClientName.trim();
    if (!name) return;
    try {
      const created = await apiFetch(API_ENDPOINTS.clients, { method: 'POST', body: { name } });
      setClients((prev) => [...prev, created]);
      setNewClientName('');
      setIsAddingClient(false);
      await handleSwitchClient(created.id);
    } catch (e) {
      /* leave the inline form open so the user can retry */
    }
  };

  // Detect screen size changes
  useEffect(() => {
    const handleResize = () => setIsSmallScreen(window.innerWidth < 768);
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  // Finish a sign-in that started on the marketing site (sidwell.ai/signin),
  // which redirects here with a Firebase custom token in the URL fragment.
  useEffect(() => {
    completeCustomTokenSignIn().then(({ attempted, success, error }) => {
      if (attempted && !success) {
        setAuthError(error || 'That sign-in link is invalid or has expired. Please sign in again.');
        setIsAuthModalOpen(true);
      }
    });
  }, []);

  // Listen to Firebase auth changes
  useEffect(() => {
    const unsubscribe = onAuthUserChange((currentUser) => {
      setUser(currentUser);
      setAuthReady(true);
    });
    return () => unsubscribe();
  }, []);

  // Computed state: sidebar is visually expanded if pinned open OR currently hovered
  const isExpanded = isSidebarOpen || isHovered;

  // Recent questions: persisted history when available, else the live session
  const recentQueries = (history.length
    ? history.map((h) => h.content)
    : messages.filter((m) => m.role === 'user').map((m) => m.content));

  // Auto-scroll to bottom of chat
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  const handleSendMessage = async (text, datasetIdOverride) => {
    if (!text.trim()) return;

    const userMsg = { role: 'user', content: text };
    setMessages(prev => [...prev, userMsg]);
    setInputValue('');
    setIsLoading(true);

    try {
      const result = await apiFetch(API_ENDPOINTS.chat, {
        method: 'POST',
        body: {
          message: text,
          dataset_id: datasetIdOverride ?? selectedDatasetId ?? undefined,
        },
      });

      const sidwellMsg = {
        role: 'assistant',
        content: result.text,
        data: result.data,
        plan: result.plan,
        pushdown_sql: result.pushdown_sql,
        audit_metadata: result.audit_metadata,
        evidence: result.evidence
      };

      setMessages(prev => [...prev, sidwellMsg]);
      loadHistory();
    } catch (err) {
      let content;
      if (err.status === 401) {
        content = 'Please sign in first — Sidwell needs you authenticated to query your data.';
      } else if (err.isNetworkError) {
        content = err.message;
      } else {
        content = `Sorry, I couldn't complete that request: ${err.message}`;
      }
      setMessages(prev => [...prev, { role: 'assistant', content }]);
      if (err.status === 401) setIsAuthModalOpen(true);
    } finally {
      setIsLoading(false);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSendMessage(inputValue);
    }
  };

  const handleSignOut = async () => {
    await logOut();
    setIsUserMenuOpen(false);
  };

  const renderChatArea = (isMobileLayout = false) => (
    <div className="flex-1 flex flex-col relative bg-white min-w-0 h-full overflow-hidden">
      {/* Messages / Canvas */}
      <div className={`flex-1 overflow-y-auto ${isMobileLayout ? 'p-3 pb-28' : 'p-4 md:p-8 pb-32'}`}>
        <div className={`${isMobileLayout ? 'w-full' : 'max-w-3xl mx-auto'} h-full flex flex-col`}>
          {messages.length === 0 ? (
            <SuggestedPrompts onSelectPrompt={handleSendMessage} />
          ) : (
            <div className={isMobileLayout ? 'pb-24' : 'pb-32'}>
              {messages.map((msg, idx) => (
                <ChatMessage
                  key={idx}
                  message={msg}
                  isMobile={isMobileLayout}
                  datasetLabel={datasets.find((d) => d.id === selectedDatasetId)?.display_name}
                  clientName={clients.find((c) => c.id === selectedClientId)?.name}
                  orgName={me?.org_name}
                />
              ))}

              {isLoading && (
                <div className="w-full flex justify-start mb-6">
                  <div className="pt-2">
                    <div className="h-4 bg-gray-100 rounded w-36 sm:w-48 animate-pulse mb-2"></div>
                    <div className="h-4 bg-gray-100 rounded w-24 sm:w-32 animate-pulse"></div>
                  </div>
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
          {datasets.length > 0 && (
            <div className="flex items-center gap-2 mb-2 px-1">
              <span className="text-[11px] font-semibold text-slate-400">Dataset</span>
              <select
                value={selectedDatasetId || ''}
                onChange={(e) => setSelectedDatasetId(Number(e.target.value))}
                className="text-xs border border-slate-200 rounded-lg px-2 py-1 bg-white text-slate-700 focus:outline-none focus:ring-1 focus:ring-blue-500"
              >
                {datasets.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.display_name} · {d.source_name}
                  </option>
                ))}
              </select>
            </div>
          )}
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
          <button
            onClick={() => handleSendMessage(inputValue)}
            disabled={!inputValue.trim() || isLoading}
            aria-label="Send message"
            title="Send message"
            className={`absolute ${isMobileLayout ? 'right-2.5 top-2.5 p-1.5' : 'right-3 top-3 p-2'} bg-blue-600 text-white rounded-xl hover:bg-blue-700 disabled:opacity-50 disabled:hover:bg-blue-600 transition-colors`}
          >
            <svg xmlns="http://www.w3.org/2000/svg" width={isMobileLayout ? "16" : "18"} height={isMobileLayout ? "16" : "18"} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m22 2-7 20-4-9-9-4Z" /><path d="M22 2 11 13" /></svg>
          </button>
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
              onClick={() => { setMessages([]); setCurrentView('chat'); }}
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
                title="Finance Chat"
              >
                <div className="w-5 h-5 flex items-center justify-center shrink-0">
                  <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
                </div>
                <span className={`text-sm whitespace-nowrap overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[150px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                  Finance Chat
                </span>
              </button>

              <button
                onClick={() => setCurrentView('database')}
                className={`w-full flex items-center rounded-xl transition-all duration-300 overflow-hidden ${isExpanded ? 'p-2 space-x-3 text-left' : 'h-10 justify-center'
                  } ${currentView === 'database'
                    ? 'bg-slate-200/80 text-slate-900 font-semibold'
                    : 'text-slate-600 hover:bg-slate-200/50 hover:text-slate-900'
                  }`}
                title="Company Data Cloud"
              >
                <div className="w-5 h-5 flex items-center justify-center shrink-0">
                  <DataCloudIcon size={18} />
                </div>
                <div className={`flex items-center justify-between flex-1 overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[150px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                  <span className="text-sm whitespace-nowrap">Company Data Cloud</span>
                  <span className="w-2 h-2 rounded-full bg-emerald-500 shrink-0 ml-1.5"></span>
                </div>
              </button>
            </div>

            {/* History */}
            <div className="flex-1 flex flex-col min-h-0">
              <div className={`text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-2 px-2 transition-all duration-500 overflow-hidden ${isExpanded ? 'opacity-100 max-h-6' : 'opacity-0 max-h-0 pointer-events-none'}`}>
                Recent Investigations
              </div>

              <div className="space-y-1 overflow-y-auto flex-1 pr-1">
                {recentQueries.length > 0 ? (
                  recentQueries.slice(-8).reverse().map((q, idx) => (
                    <button
                      key={idx}
                      onClick={() => { setCurrentView('chat'); handleSendMessage(q); }}
                      className={`w-full flex items-center rounded-lg hover:bg-slate-200/60 text-slate-600 hover:text-slate-900 transition-all duration-300 text-left overflow-hidden ${isExpanded ? 'px-2 py-1.5 space-x-2' : 'h-8 justify-center'
                        }`}
                      title={q}
                    >
                      <div className="w-4 h-4 flex items-center justify-center shrink-0 text-slate-400">
                        <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
                      </div>
                      <span className={`text-xs truncate transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[160px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                        {q}
                      </span>
                    </button>
                  ))
                ) : (
                  <div className={`px-2 py-3 text-center transition-all duration-500 ${isExpanded ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}>
                    <p className="text-[11px] text-slate-400 italic">No recent investigations</p>
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* Client Switcher (which of the firm's end clients is active) */}
          {isExpanded && user && clients.length > 0 && (
            <div className="px-3 pb-3">
              <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-1.5 px-0.5">
                Client
              </div>
              <div className="flex items-center gap-1.5">
                <select
                  value={selectedClientId || ''}
                  onChange={(e) => handleSwitchClient(Number(e.target.value))}
                  className="flex-1 min-w-0 text-xs border border-slate-200 rounded-lg px-2 py-1.5 bg-white text-slate-700 focus:outline-none focus:ring-1 focus:ring-blue-500"
                >
                  {clients.map((c) => (
                    <option key={c.id} value={c.id}>{c.name}</option>
                  ))}
                </select>
                <button
                  onClick={() => setIsAddingClient((v) => !v)}
                  title="Add a client"
                  aria-label="Add a client"
                  className="shrink-0 w-7 h-7 flex items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 hover:text-slate-900 hover:bg-slate-100 transition-colors"
                >
                  <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
                </button>
              </div>
              {isAddingClient && (
                <div className="flex items-center gap-1.5 mt-1.5">
                  <input
                    autoFocus
                    value={newClientName}
                    onChange={(e) => setNewClientName(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') handleCreateClient(); }}
                    placeholder="Client name"
                    className="flex-1 min-w-0 text-xs border border-slate-200 rounded-lg px-2 py-1.5 bg-white text-slate-700 focus:outline-none focus:ring-1 focus:ring-blue-500"
                  />
                  <button
                    onClick={handleCreateClient}
                    className="shrink-0 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg px-2.5 py-1.5"
                  >
                    Add
                  </button>
                </div>
              )}
            </div>
          )}

          {/* User Account / Profile Footer */}
          <div className="p-3 border-t border-slate-200/60">
            {!authReady ? (
              <div className={`w-full flex items-center rounded-xl p-2 ${isExpanded ? 'space-x-2.5' : 'justify-center'}`}>
                <div className="w-7 h-7 rounded-full bg-slate-200 animate-pulse shrink-0" />
                {isExpanded && <div className="h-3 w-20 rounded bg-slate-200 animate-pulse" />}
              </div>
            ) : user ? (
              <div className="relative">
                <button
                  onClick={() => setIsUserMenuOpen(!isUserMenuOpen)}
                  aria-label="Account menu"
                  aria-haspopup="menu"
                  aria-expanded={isUserMenuOpen}
                  className={`w-full flex items-center rounded-xl hover:bg-slate-200/60 transition-all duration-300 ${isExpanded ? 'p-2 space-x-2.5 justify-start' : 'p-2 justify-center'
                    }`}
                >
                  {user.photoURL ? (
                    <img
                      src={user.photoURL}
                      alt="Profile"
                      className="w-7 h-7 rounded-full object-cover ring-1 ring-slate-300 shrink-0"
                    />
                  ) : (
                    <div className="w-7 h-7 rounded-full bg-blue-600 text-white text-xs font-bold flex items-center justify-center shrink-0">
                      {(user.displayName || user.email || 'U')[0].toUpperCase()}
                    </div>
                  )}
                  <div className={`flex flex-col text-left overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[130px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                    <span className="text-xs font-semibold text-slate-800 truncate">
                      {user.displayName || 'Investor'}
                    </span>
                    <span className="text-[10px] text-slate-400 truncate">
                      {user.email}
                    </span>
                  </div>
                </button>

                {isUserMenuOpen && isExpanded && (
                  <div className="absolute bottom-full left-0 right-0 mb-2 bg-white rounded-xl shadow-xl border border-slate-200 p-1.5 z-50 animate-in fade-in zoom-in-95">
                    <div className="px-3 py-2 border-b border-slate-100">
                      <p className="text-xs font-semibold text-slate-900 truncate">{user.displayName || 'Investor'}</p>
                      <p className="text-[10px] text-slate-400 truncate">{user.email}</p>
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
                    <button
                      onClick={handleSignOut}
                      className="w-full mt-1 flex items-center space-x-2 px-3 py-2 text-xs text-rose-600 hover:bg-rose-50 rounded-lg transition-colors font-medium"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
                      </svg>
                      <span>Sign Out</span>
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <button
                onClick={() => setIsAuthModalOpen(true)}
                className={`w-full flex items-center rounded-xl p-2 bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow-xs hover:shadow-md transition-all duration-300 active:scale-[0.98] ${isExpanded ? 'justify-start space-x-2 px-3' : 'justify-center'
                  }`}
                title="Sign In with Firebase"
              >
                <svg className="w-4 h-4 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M11 16l-4-4m0 0l4-4m-4 4h14m-5 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h7a3 3 0 013 3v1" />
                </svg>
                <span className={`text-xs font-semibold whitespace-nowrap overflow-hidden transition-all duration-500 ${isExpanded ? 'opacity-100 max-w-[120px]' : 'opacity-0 max-w-0 pointer-events-none'}`}>
                  Sign In
                </span>
              </button>
            )}
          </div>
        </div>

        {/* Main Content Area: seamlessly responsive across Desktop and Mobile */}
        <div className="flex-1 flex flex-col min-w-0 overflow-hidden bg-white">
          {currentView === 'database' ? (
            <DatabaseInterface
              isMobile={isSmallScreen}
              user={user}
              authReady={authReady}
              onRequestSignIn={() => setIsAuthModalOpen(true)}
              onDataChanged={loadDatasets}
              onNavigateToChat={(prompt, datasetId) => {
                setCurrentView('chat');
                if (datasetId) setSelectedDatasetId(datasetId);
                if (prompt) {
                  handleSendMessage(prompt, datasetId);
                }
              }}
            />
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
                onClick={() => {
                  setMessages([]);
                  setCurrentView('chat');
                  setIsMobileDrawerOpen(false);
                }}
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
                  <span>Finance Chat</span>
                </button>

                <button
                  onClick={() => { setCurrentView('database'); setIsMobileDrawerOpen(false); }}
                  className={`w-full flex items-center justify-between px-3 py-2 rounded-lg text-sm font-medium transition ${currentView === 'database'
                      ? 'bg-slate-100 text-slate-900 font-semibold'
                      : 'text-slate-600 hover:bg-slate-50'
                    }`}
                >
                  <div className="flex items-center gap-2.5">
                    <DataCloudIcon size={16} />
                    <span>Company Data Cloud</span>
                  </div>
                  <span className="w-2 h-2 rounded-full bg-emerald-500"></span>
                </button>
              </div>

              {/* Recent Queries */}
              <div className="space-y-1">
                <div className="flex items-center justify-between px-2">
                  <span className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Recent Queries</span>
                  {messages.length > 0 && (
                    <button onClick={() => setMessages([])} className="text-[10px] text-slate-400 hover:text-slate-600">Clear</button>
                  )}
                </div>
                {recentQueries.length > 0 ? (
                  recentQueries.slice(-6).reverse().map((q, idx) => (
                    <button
                      key={idx}
                      onClick={() => { setCurrentView('chat'); setIsMobileDrawerOpen(false); handleSendMessage(q); }}
                      className="w-full text-left px-3 py-2 text-xs text-slate-700 hover:bg-slate-50 rounded-lg truncate block"
                    >
                      {q}
                    </button>
                  ))
                ) : (
                  <p className="px-3 text-xs italic text-slate-400 py-1">No active queries</p>
                )}
              </div>
            </div>

            {/* Client Switcher (mobile) */}
            {user && clients.length > 0 && (
              <div className="px-3 pb-3">
                <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-1.5 px-2">
                  Client
                </div>
                <div className="flex items-center gap-1.5 px-2">
                  <select
                    value={selectedClientId || ''}
                    onChange={(e) => handleSwitchClient(Number(e.target.value))}
                    className="flex-1 min-w-0 text-xs border border-slate-200 rounded-lg px-2 py-1.5 bg-white text-slate-700 focus:outline-none focus:ring-1 focus:ring-blue-500"
                  >
                    {clients.map((c) => (
                      <option key={c.id} value={c.id}>{c.name}</option>
                    ))}
                  </select>
                  <button
                    onClick={() => setIsAddingClient((v) => !v)}
                    title="Add a client"
                    aria-label="Add a client"
                    className="shrink-0 w-7 h-7 flex items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500"
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
                  </button>
                </div>
                {isAddingClient && (
                  <div className="flex items-center gap-1.5 mt-1.5 px-2">
                    <input
                      autoFocus
                      value={newClientName}
                      onChange={(e) => setNewClientName(e.target.value)}
                      onKeyDown={(e) => { if (e.key === 'Enter') handleCreateClient(); }}
                      placeholder="Client name"
                      className="flex-1 min-w-0 text-xs border border-slate-200 rounded-lg px-2 py-1.5 bg-white text-slate-700 focus:outline-none focus:ring-1 focus:ring-blue-500"
                    />
                    <button
                      onClick={handleCreateClient}
                      className="shrink-0 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg px-2.5 py-1.5"
                    >
                      Add
                    </button>
                  </div>
                )}
              </div>
            )}

            {/* Footer User Auth */}
            <div className="p-3 border-t border-slate-100">
              {!authReady ? (
                <div className="flex items-center gap-2 p-2 rounded-xl bg-slate-50">
                  <div className="w-8 h-8 rounded-full bg-slate-200 animate-pulse" />
                  <div className="h-3 w-24 rounded bg-slate-200 animate-pulse" />
                </div>
              ) : user ? (
                <div className="flex items-center justify-between p-2 rounded-xl bg-slate-50">
                  <div className="flex items-center space-x-2 min-w-0">
                    {user.photoURL ? (
                      <img src={user.photoURL} alt="Avatar" className="w-8 h-8 rounded-full object-cover" />
                    ) : (
                      <div className="w-8 h-8 rounded-full bg-blue-600 text-white text-xs font-bold flex items-center justify-center">
                        {(user.displayName || user.email || 'U')[0].toUpperCase()}
                      </div>
                    )}
                    <div className="min-w-0">
                      <p className="text-xs font-semibold text-slate-900 truncate">{user.displayName || 'Investor'}</p>
                      <p className="text-[10px] text-slate-500 truncate">{user.email}</p>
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
                    <button
                      onClick={() => { handleSignOut(); setIsMobileDrawerOpen(false); }}
                      className="p-1.5 text-rose-600 hover:bg-rose-50 rounded-lg transition"
                      title="Sign Out"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
                      </svg>
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  onClick={() => { setIsAuthModalOpen(true); setIsMobileDrawerOpen(false); }}
                  className="w-full py-2.5 px-3 bg-gradient-to-r from-blue-600 to-indigo-600 text-white rounded-xl text-xs font-semibold shadow-xs hover:shadow-md transition"
                >
                  Sign In with Firebase
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Firebase Authentication Modal */}
      <AuthModal
        isOpen={isAuthModalOpen}
        onClose={() => { setIsAuthModalOpen(false); setAuthError(null); }}
        initialError={authError}
        onAuthSuccess={(loggedInUser) => {
          setUser(loggedInUser);
          setAuthError(null);
        }}
      />

      {/* Invite Teammate Modal */}
      <InviteModal isOpen={isInviteModalOpen} onClose={() => setIsInviteModalOpen(false)} />
    </div>
  );
}

export default App;

