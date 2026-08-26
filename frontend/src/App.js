import React, { useState, useRef, useEffect } from 'react';
import './index.css';
import SuggestedPrompts from './components/SuggestedPrompts';
import ChatMessage from './components/ChatMessage';
import DatabaseInterface from './components/DatabaseInterface';
import { DataCloudIcon } from './components/DataCloudIcons';
import AuthModal from './components/AuthModal';
import { onAuthUserChange, logOut } from './firebase';
import { API_ENDPOINTS } from './config/api';

function App() {
  const [messages, setMessages] = useState([]);
  const [inputValue, setInputValue] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isSidebarOpen, setIsSidebarOpen] = useState(true);
  const [isHovered, setIsHovered] = useState(false);
  const [currentView, setCurrentView] = useState('chat');
  
  // Auth state
  const [user, setUser] = useState(null);
  const [isAuthModalOpen, setIsAuthModalOpen] = useState(false);
  const [isUserMenuOpen, setIsUserMenuOpen] = useState(false);
  
  const messagesEndRef = useRef(null);

  // Listen to Firebase auth changes
  useEffect(() => {
    const unsubscribe = onAuthUserChange((currentUser) => {
      setUser(currentUser);
    });
    return () => unsubscribe();
  }, []);

  // Computed state: sidebar is visually expanded if pinned open OR currently hovered
  const isExpanded = isSidebarOpen || isHovered;

  // Auto-scroll to bottom of chat
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  const handleSendMessage = async (text) => {
    if (!text.trim()) return;
    
    const userMsg = { role: 'user', content: text };
    setMessages(prev => [...prev, userMsg]);
    setInputValue('');
    setIsLoading(true);

    try {
      const response = await fetch(API_ENDPOINTS.chat, {
        method: "POST",
        headers: { 
          "Content-Type": "application/json",
          ...(user ? { "Authorization": `Bearer ${await user.getIdToken()}` } : {})
        },
        body: JSON.stringify({ message: text })
      });
      
      if (!response.ok) throw new Error("API Request Failed");
      
      const result = await response.json();
      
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
    } catch (err) {
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: "Sorry, I encountered an error communicating with the financial engine. Please make sure the backend is running."
      }]);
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

  return (
    <div className="flex h-screen bg-white font-sans text-gray-900">
      
      {/* Sidebar - Smooth Slow ChatGPT-style Hover Animation */}
      <div 
        onMouseEnter={() => { if (!isSidebarOpen) setIsHovered(true); }}
        onMouseLeave={() => { if (!isSidebarOpen) setIsHovered(false); }}
        className={`bg-slate-50/95 backdrop-blur-md border-r border-slate-200/80 flex flex-col transition-[width,box-shadow,background-color] duration-500 ease-in-out overflow-hidden shrink-0 ${
          isExpanded ? 'w-64' : 'w-[68px]'
        } ${!isSidebarOpen && isHovered ? 'shadow-2xl z-30' : ''}`}
      >
        
        {/* Brand Header */}
        <div className="h-16 px-4 border-b border-slate-200/60 flex items-center justify-between whitespace-nowrap overflow-hidden">
          <div className="flex items-center min-w-0">
            {/* S Logo (Always fixed in place at the exact same location) */}
            <div 
              onClick={() => { if (!isSidebarOpen) setIsSidebarOpen(true); }}
              className="w-8 h-8 rounded-lg bg-gradient-to-tr from-blue-700 to-indigo-600 flex items-center justify-center text-white font-bold text-sm shadow-xs shrink-0 cursor-pointer"
              title={isSidebarOpen ? "Sidwell Finance" : "Click to pin sidebar"}
            >
              S
            </div>

            {/* Brand Title (Fades and expands gracefully) */}
            <div className={`transition-all duration-500 ease-in-out overflow-hidden ${isExpanded ? 'opacity-100 max-w-[120px] ml-2.5' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
              <span className="font-bold tracking-tight text-slate-900 text-base">SIDWELL</span>
            </div>
          </div>
          
          {/* Pin / Collapse Toggle Button */}
          <button 
            onClick={() => {
              if (isSidebarOpen) {
                setIsSidebarOpen(false);
                setIsHovered(false);
              } else {
                setIsSidebarOpen(true);
              }
            }}
            className={`text-slate-400 hover:text-slate-700 p-1.5 rounded-lg hover:bg-slate-200/60 transition-all duration-500 shrink-0 ${
              isExpanded ? 'opacity-100 scale-100' : 'opacity-0 scale-75 pointer-events-none'
            }`}
            title={isSidebarOpen ? "Collapse sidebar" : "Pin sidebar open"}
          >
            <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={`transition-transform duration-500 ${isSidebarOpen ? 'rotate-0' : 'rotate-180'}`}>
              <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
              <line x1="9" y1="3" x2="9" y2="21"/>
            </svg>
          </button>
        </div>

        {/* Action Button */}
        <div className="p-3">
          <button 
            onClick={() => { setMessages([]); setCurrentView('chat'); }}
            className={`w-full flex items-center text-sm font-medium rounded-xl transition-all duration-500 shadow-xs border overflow-hidden ${
              isExpanded ? 'p-2.5 justify-start' : 'h-10 justify-center'
            } ${
              currentView === 'chat' && messages.length === 0 
                ? 'bg-blue-600 text-white border-blue-600 shadow-blue-500/20' 
                : 'bg-white hover:bg-slate-100 text-slate-800 border-slate-200 hover:border-slate-300'
            }`}
            title="New Analysis"
          >
            <div className="w-5 h-5 flex items-center justify-center shrink-0">
              <svg xmlns="http://www.w3.org/2000/svg" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14"/><path d="M5 12h14"/></svg>
            </div>
            <span className={`transition-all duration-500 ease-in-out whitespace-nowrap overflow-hidden text-left ${isExpanded ? 'opacity-100 max-w-[130px] ml-2' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
              New Analysis
            </span>
          </button>
        </div>
        
        {/* Navigation & Recent History */}
        <div className="px-3 flex-1 overflow-y-auto overflow-x-hidden flex flex-col space-y-5">
          
          {/* Main Navigation */}
          <div className="space-y-1">
            <div className={`transition-all duration-500 ease-in-out overflow-hidden whitespace-nowrap px-1 ${isExpanded ? 'opacity-100 max-h-6 mb-1.5' : 'opacity-0 max-h-0 pointer-events-none'}`}>
              <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Workspace</span>
            </div>

            {/* Chat Nav Item */}
            <button 
              onClick={() => setCurrentView('chat')}
              className={`w-full flex items-center rounded-lg transition-all duration-500 overflow-hidden ${
                isExpanded ? 'p-2 justify-start text-sm font-medium' : 'h-10 justify-center'
              } ${
                currentView === 'chat' 
                  ? 'bg-slate-200/80 text-slate-900 font-semibold' 
                  : 'text-slate-600 hover:bg-slate-200/50 hover:text-slate-900'
              }`}
              title="Finance Chat"
            >
              <div className="w-5 h-5 flex items-center justify-center shrink-0">
                <svg xmlns="http://www.w3.org/2000/svg" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
              </div>
              <span className={`transition-all duration-500 ease-in-out whitespace-nowrap overflow-hidden text-left ${isExpanded ? 'opacity-100 max-w-[130px] ml-2' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
                Finance Chat
              </span>
            </button>

            {/* Company Data Cloud Nav Item */}
            <button 
              onClick={() => setCurrentView('database')}
              className={`w-full flex items-center rounded-lg transition-all duration-500 overflow-hidden relative ${
                isExpanded ? 'p-2 justify-between text-sm font-medium' : 'h-10 justify-center'
              } ${
                currentView === 'database' 
                  ? 'bg-slate-200/80 text-slate-900 font-semibold' 
                  : 'text-slate-600 hover:bg-slate-200/50 hover:text-slate-900'
              }`}
              title="Company Data Cloud"
            >
              <div className="flex items-center min-w-0">
                <div className="w-5 h-5 flex items-center justify-center shrink-0">
                  <DataCloudIcon size={19} />
                </div>
                <span className={`transition-all duration-500 ease-in-out whitespace-nowrap overflow-hidden text-left ${isExpanded ? 'opacity-100 max-w-[130px] ml-2' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
                  Data Cloud
                </span>
              </div>
              <span className={`flex h-2 w-2 relative shrink-0 transition-opacity duration-500 ${isExpanded ? 'opacity-100' : 'opacity-0'}`}>
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
                <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
              </span>
            </button>
          </div>

          {/* Recent Investigations */}
          <div className="space-y-1">
            <div className={`transition-all duration-500 ease-in-out overflow-hidden whitespace-nowrap px-1 flex justify-between items-center ${isExpanded ? 'opacity-100 max-h-6 mb-1.5' : 'opacity-0 max-h-0 pointer-events-none'}`}>
              <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Investigations</span>
              {messages.length > 0 && (
                <button onClick={() => setMessages([])} className="text-[10px] text-slate-400 hover:text-slate-600 transition-colors">Clear</button>
              )}
            </div>

            {messages.length > 0 ? (
              <div className="space-y-1">
                {messages.filter(m => m.role === 'user').slice(-4).map((msg, idx) => (
                  <button 
                    key={idx}
                    onClick={() => setCurrentView('chat')}
                    className={`w-full rounded-lg font-medium text-left truncate transition-all duration-500 flex items-center overflow-hidden ${
                      isExpanded 
                        ? 'p-2 text-xs text-slate-700 hover:bg-slate-200/60 justify-start' 
                        : 'h-10 justify-center text-slate-400 hover:bg-slate-200/40'
                    }`} 
                    title={msg.content}
                  >
                    <div className="w-5 h-5 flex items-center justify-center shrink-0">
                      <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-slate-400"><path d="m21 15-9-9-9 9"/></svg>
                    </div>
                    <span className={`transition-all duration-500 ease-in-out truncate ${isExpanded ? 'opacity-100 max-w-[150px] ml-2' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
                      {msg.content}
                    </span>
                  </button>
                ))}
              </div>
            ) : (
              <div className="flex items-center text-slate-400 overflow-hidden h-10 px-1">
                <div className="w-5 h-5 flex items-center justify-center shrink-0">
                  <svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
                </div>
                <span className={`text-xs italic transition-all duration-500 ease-in-out whitespace-nowrap overflow-hidden ${isExpanded ? 'opacity-100 max-w-[150px] ml-2' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
                  No active queries
                </span>
              </div>
            )}
          </div>
        </div>

        {/* User Account / Firebase Auth Section in Sidebar Footer */}
        <div className="p-3 border-t border-slate-200/70">
          {user ? (
            <div className="relative">
              <button
                onClick={() => setIsUserMenuOpen(!isUserMenuOpen)}
                className={`w-full flex items-center rounded-xl p-2 hover:bg-slate-200/60 transition-all duration-300 ${
                  isExpanded ? 'justify-between' : 'justify-center'
                }`}
                title={user.displayName || user.email}
              >
                <div className="flex items-center min-w-0">
                  {user.photoURL ? (
                    <img 
                      src={user.photoURL} 
                      alt="User Avatar" 
                      className="w-7 h-7 rounded-full object-cover shrink-0 ring-1 ring-slate-300"
                    />
                  ) : (
                    <div className="w-7 h-7 rounded-full bg-blue-600 text-white text-xs font-bold flex items-center justify-center shrink-0">
                      {(user.displayName || user.email || 'U')[0].toUpperCase()}
                    </div>
                  )}
                  <div className={`transition-all duration-500 ease-in-out overflow-hidden text-left ${isExpanded ? 'opacity-100 max-w-[130px] ml-2.5' : 'opacity-0 max-w-0 ml-0 pointer-events-none'}`}>
                    <p className="text-xs font-semibold text-slate-800 truncate">{user.displayName || 'Investor'}</p>
                    <p className="text-[10px] text-slate-500 truncate">{user.email}</p>
                  </div>
                </div>
                {isExpanded && (
                  <svg className="w-4 h-4 text-slate-400 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19 9l-7 7-7-7" />
                  </svg>
                )}
              </button>

              {/* User Dropdown Menu */}
              {isUserMenuOpen && (
                <div className="absolute bottom-full left-0 mb-2 w-56 bg-white rounded-xl shadow-xl border border-slate-100 p-1.5 z-50">
                  <div className="px-3 py-2 border-b border-slate-100">
                    <p className="text-xs font-semibold text-slate-900 truncate">{user.displayName || 'Firebase User'}</p>
                    <p className="text-[11px] text-slate-500 truncate">{user.email}</p>
                    <div className="mt-1 flex items-center space-x-1.5">
                      <span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
                      <span className="text-[10px] text-emerald-600 font-medium">Firebase Connected</span>
                    </div>
                  </div>
                  <button
                    onClick={handleSignOut}
                    className="w-full mt-1 flex items-center space-x-2 px-3 py-2 text-xs text-rose-600 hover:bg-rose-50 rounded-lg transition font-medium"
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
              className={`w-full flex items-center rounded-xl p-2 bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow-xs hover:shadow-md transition-all duration-300 active:scale-[0.98] ${
                isExpanded ? 'justify-start space-x-2 px-3' : 'justify-center'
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

      {currentView === 'database' ? (
        <DatabaseInterface />
      ) : (
        /* Main Chat Area */
        <div className="flex-1 flex flex-col relative bg-white min-w-0">
          
          {/* Top Bar with Project & Auth Indicators */}
          <div className="h-14 px-6 border-b border-slate-100 flex items-center justify-between shrink-0">
            <div className="flex items-center space-x-2">
              <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Financial Engine</span>
              <span className="text-slate-300">/</span>
              <span className="text-xs font-medium text-slate-600">Enterprise Mode</span>
            </div>
            
            <div className="flex items-center space-x-3">
              <div className="flex items-center space-x-1.5 px-2.5 py-1 rounded-full bg-slate-50 border border-slate-200/80 text-[11px] text-slate-600 font-medium">
                <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span>
                <span>Firebase: gen-lang-client-0909859049</span>
              </div>

              {!user ? (
                <button
                  onClick={() => setIsAuthModalOpen(true)}
                  className="text-xs font-semibold text-blue-600 hover:text-blue-700 bg-blue-50 hover:bg-blue-100/70 px-3 py-1.5 rounded-lg transition"
                >
                  Sign In
                </button>
              ) : (
                <div className="flex items-center space-x-2 text-xs text-slate-700 font-medium">
                  <span>{user.displayName || user.email}</span>
                </div>
              )}
            </div>
          </div>
        
          {/* Messages / Canvas */}
          <div className="flex-1 overflow-y-auto p-4 md:p-8">
            <div className="max-w-3xl mx-auto h-full flex flex-col">
              {messages.length === 0 ? (
                <SuggestedPrompts onSelectPrompt={handleSendMessage} />
              ) : (
                <div className="pb-32">
                  {messages.map((msg, idx) => (
                    <ChatMessage key={idx} message={msg} />
                  ))}
                  
                  {isLoading && (
                    <div className="w-full flex justify-start mb-8">
                      <div className="w-10 h-10 rounded-full bg-gray-100 animate-pulse flex items-center justify-center shrink-0 mr-4"></div>
                      <div className="pt-2">
                        <div className="h-4 bg-gray-100 rounded w-48 animate-pulse mb-2"></div>
                        <div className="h-4 bg-gray-100 rounded w-32 animate-pulse"></div>
                      </div>
                    </div>
                  )}
                  <div ref={messagesEndRef} />
                </div>
              )}
            </div>
          </div>

          {/* Input Area */}
          <div className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-white via-white to-transparent pt-10 pb-6 px-4 md:px-8">
            <div className="max-w-3xl mx-auto relative">
              <textarea
                value={inputValue}
                onChange={(e) => setInputValue(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask Sidwell..."
                className="w-full bg-white border border-gray-300 rounded-2xl pl-4 pr-12 py-4 shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent resize-none overflow-hidden text-[15px]"
                rows={1}
                style={{ minHeight: '56px' }}
              />
              <button
                onClick={() => handleSendMessage(inputValue)}
                disabled={!inputValue.trim() || isLoading}
                className="absolute right-3 top-3 p-2 bg-blue-600 text-white rounded-xl hover:bg-blue-700 disabled:opacity-50 disabled:hover:bg-blue-600 transition-colors"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/></svg>
              </button>
              <div className="text-center mt-2">
                <span className="text-xs text-gray-400">Sidwell can make mistakes. Verify critical financial data.</span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Firebase Authentication Modal */}
      <AuthModal 
        isOpen={isAuthModalOpen} 
        onClose={() => setIsAuthModalOpen(false)}
        onAuthSuccess={(loggedInUser) => {
          setUser(loggedInUser);
        }}
      />
    </div>
  );
}

export default App;

