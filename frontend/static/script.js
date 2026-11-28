/* ============================================================
   THE ARAAZ DELIGHTS — Frontend Script
   Connects to the existing FastAPI backend at /chat, /health,
   /session/reset. Zero backend modifications required.
   ============================================================ */

(function () {
  'use strict';

  /* ---- Configuration ---- */
  const API_BASE = window.location.origin;

  /* ---- Session Management ---- */
  let sessionId;
  let chatHistory = [];
  let isChatOpen = false;
  let isWaitingForReply = false;
  let suggestionsVisible = true;

  function generateSessionId() {
    // Match the existing Streamlit frontend: uuid4()[:8]
    return crypto.randomUUID().substring(0, 8);
  }

  function loadSession() {
    try {
      var storedId = localStorage.getItem('araaz_session_id');
      var stored = sessionStorage.getItem('araaz_session');
      if (stored) {
        var data = JSON.parse(stored);
        sessionId = storedId || data.sessionId || generateSessionId();
        chatHistory = data.messages || [];
      } else {
        sessionId = storedId || generateSessionId();
        chatHistory = [];
      }
      localStorage.setItem('araaz_session_id', sessionId);
      return;
    } catch (e) { /* ignore parse errors */ }
    sessionId = generateSessionId();
    chatHistory = [];
  }

  function saveSession() {
    try {
      localStorage.setItem('araaz_session_id', sessionId);
      sessionStorage.setItem('araaz_session', JSON.stringify({
        sessionId: sessionId,
        messages: chatHistory
      }));
    } catch (e) { /* storage full or private mode */ }
  }

  /* ---- Utilities ---- */
  function getGreeting() {
    const hour = new Date().getHours();
    if (hour < 12) return 'Good morning!';
    if (hour < 17) return 'Good afternoon!';
    return 'Good evening!';
  }

  /** Minimal Markdown → HTML (links, bold, italic, inline code, newlines) */
  function renderMarkdown(text) {
    let escaped = text
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');

    // Markdown links: [label](url) -> Clickable anchor
    escaped = escaped.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer" class="chat-link">$1</a>'
    );

    // Auto-detect "clicking here" or "by clicking here" if model didn't format as markdown link
    escaped = escaped.replace(
      /(?:by\s+)?(?:clicking\s+here|click\s+here)(?![^<]*>)/gi,
      '<a href="/auth/google?session_id=' + sessionId + '" target="_blank" rel="noopener noreferrer" class="chat-link">🔗 click here to connect Google Calendar</a>'
    );

    // Turn "Google Calendar: Saved to your calendar" into a direct 1-click link to Google Calendar
    escaped = escaped.replace(
      /(?:[📅🗓️]\s*)?\*\*Google Calendar:\*\*\s*(Saved to your calendar[^<\n]*)/gi,
      '<a href="https://calendar.google.com" target="_blank" rel="noopener noreferrer" class="chat-link">📅 View on Google Calendar ↗</a> $1'
    );

    return escaped
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/\*(.+?)\*/g, '<em>$1</em>')
      .replace(/`(.+?)`/g, '<code>$1</code>')
      .replace(/\n/g, '<br>');
  }

  /* ---- DOM References ---- */
  const navbar         = document.getElementById('navbar');
  const navLinks       = document.getElementById('navLinks');
  const hamburger      = document.getElementById('hamburger');
  const chatbotTrigger = document.getElementById('chatbotTrigger');
  const chatbotPanel   = document.getElementById('chatbotPanel');
  const chatbotMessages= document.getElementById('chatbotMessages');
  const chatInput      = document.getElementById('chatInput');
  const chatSendBtn    = document.getElementById('chatSendBtn');
  const chatSuggestions= document.getElementById('chatSuggestions');
  const chatbotMinimize= document.getElementById('chatbotMinimize');
  const chatbotClose   = document.getElementById('chatbotClose');
  const chatbotReset   = document.getElementById('chatbotReset');
  const calendarStatusPill = document.getElementById('calendarStatusPill');
  const lightbox       = document.getElementById('lightbox');
  const lightboxImg    = document.getElementById('lightboxImg');
  const lightboxClose  = document.getElementById('lightboxClose');

  async function checkCalendarStatus() {
    if (!calendarStatusPill) return;
    try {
      var res = await fetch(API_BASE + '/auth/status/' + sessionId);
      if (res.ok) {
        var data = await res.json();
        if (data.google_calendar_authorized) {
          calendarStatusPill.textContent = '📅 Calendar: Connected ↗';
          calendarStatusPill.classList.add('connected');
          calendarStatusPill.href = 'https://calendar.google.com';
          calendarStatusPill.target = '_blank';
          calendarStatusPill.rel = 'noopener noreferrer';
          calendarStatusPill.title = 'Open your Google Calendar in a new tab';
        } else {
          calendarStatusPill.textContent = '📅 Connect Calendar';
          calendarStatusPill.classList.remove('connected');
          calendarStatusPill.href = API_BASE + '/auth/google?session_id=' + sessionId;
          calendarStatusPill.target = '_blank';
          calendarStatusPill.title = 'Click to connect Google Calendar';
        }
      }
    } catch (e) { /* ignore */ }
  }

  // Collect every "reserve / open chatbot" button on the page
  const reserveBtns = [
    document.getElementById('navReserveBtn'),
    document.getElementById('heroReserveBtn'),
    document.getElementById('ctaReserveBtn'),
    ...document.querySelectorAll('.open-chatbot-link')
  ].filter(Boolean);


  /* ============================================================
     NAVIGATION
     ============================================================ */
  function handleScroll() {
    // Sticky navbar background
    navbar.classList.toggle('scrolled', window.scrollY > 60);

    // Active nav link based on scroll position
    const sections = document.querySelectorAll('section[id]');
    let currentId = '';
    sections.forEach(function (sec) {
      if (window.scrollY >= sec.offsetTop - 120) {
        currentId = sec.getAttribute('id');
      }
    });
    document.querySelectorAll('.nav-link').forEach(function (link) {
      link.classList.toggle('active', link.getAttribute('href') === '#' + currentId);
    });
  }

  window.addEventListener('scroll', handleScroll, { passive: true });

  // Mobile hamburger
  hamburger.addEventListener('click', function () {
    hamburger.classList.toggle('active');
    navLinks.classList.toggle('open');
  });

  // Close mobile menu on link click
  navLinks.querySelectorAll('.nav-link').forEach(function (link) {
    link.addEventListener('click', function () {
      hamburger.classList.remove('active');
      navLinks.classList.remove('open');
    });
  });


  /* ============================================================
     SCROLL REVEAL  (IntersectionObserver)
     ============================================================ */
  if ('IntersectionObserver' in window) {
    var revealObserver = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            entry.target.classList.add('visible');
            revealObserver.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: '0px 0px -40px 0px' }
    );
    document.querySelectorAll('.reveal').forEach(function (el) {
      revealObserver.observe(el);
    });
  } else {
    // Fallback: show everything immediately
    document.querySelectorAll('.reveal').forEach(function (el) {
      el.classList.add('visible');
    });
  }


  /* ============================================================
     GALLERY LIGHTBOX
     ============================================================ */
  document.querySelectorAll('.gallery-item img').forEach(function (img) {
    img.addEventListener('click', function () {
      // Load higher-resolution version
      lightboxImg.src = img.src.replace(/w=\d+/, 'w=1400');
      lightboxImg.alt = img.alt;
      lightbox.classList.add('open');
      document.body.style.overflow = 'hidden';
    });
  });

  function closeLightbox() {
    lightbox.classList.remove('open');
    document.body.style.overflow = '';
  }

  lightboxClose.addEventListener('click', closeLightbox);
  lightbox.addEventListener('click', function (e) {
    if (e.target === lightbox) closeLightbox();
  });


  /* ============================================================
     CHATBOT — UI
     ============================================================ */
  function openChatbot() {
    isChatOpen = true;
    chatbotPanel.classList.add('open');
    chatbotTrigger.classList.add('hidden');
    checkCalendarStatus();
    setTimeout(function () { chatInput.focus(); }, 350);
  }

  function closeChatbot() {
    isChatOpen = false;
    chatbotPanel.classList.remove('open');
    chatbotTrigger.classList.remove('hidden');
  }

  // Wire up all "reserve" buttons to open the chatbot
  reserveBtns.forEach(function (btn) {
    btn.addEventListener('click', function (e) {
      e.preventDefault();
      openChatbot();
    });
  });

  chatbotTrigger.addEventListener('click', openChatbot);
  chatbotTrigger.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openChatbot(); }
  });
  chatbotMinimize.addEventListener('click', closeChatbot);
  chatbotClose.addEventListener('click', closeChatbot);


  /* ============================================================
     CHATBOT — Messages
     ============================================================ */
  function addMessageToUI(role, text) {
    var msgDiv = document.createElement('div');
    msgDiv.className = 'chat-message ' + role;

    var avatar = document.createElement('div');
    avatar.className = 'chat-message-avatar';
    avatar.textContent = role === 'assistant' ? '✦' : '👤';
    avatar.setAttribute('aria-hidden', 'true');

    var content = document.createElement('div');
    content.className = 'chat-message-content';
    content.innerHTML = renderMarkdown(text);

    msgDiv.appendChild(avatar);
    msgDiv.appendChild(content);
    chatbotMessages.appendChild(msgDiv);
    scrollToBottom();
  }

  function showTypingIndicator() {
    var indicator = document.createElement('div');
    indicator.className = 'typing-indicator';
    indicator.id = 'typingIndicator';
    indicator.innerHTML =
      '<div class="chat-message-avatar" aria-hidden="true">✦</div>' +
      '<div class="typing-bubble">' +
        '<span class="typing-text">Typing</span>' +
        '<div class="typing-dots"><span></span><span></span><span></span></div>' +
      '</div>';
    chatbotMessages.appendChild(indicator);
    scrollToBottom();
  }

  function hideTypingIndicator() {
    var indicator = document.getElementById('typingIndicator');
    if (indicator) indicator.remove();
  }

  function scrollToBottom() {
    requestAnimationFrame(function () {
      chatbotMessages.scrollTop = chatbotMessages.scrollHeight;
    });
  }

  function hideSuggestions() {
    if (suggestionsVisible) {
      chatSuggestions.style.display = 'none';
      suggestionsVisible = false;
    }
  }

  function showSuggestions() {
    chatSuggestions.style.display = 'flex';
    suggestionsVisible = true;
  }


  /* ============================================================
     CHATBOT — API Communication
     ============================================================ */
  async function sendMessage(text) {
    text = text.trim();
    if (!text || isWaitingForReply) return;

    isWaitingForReply = true;
    chatSendBtn.disabled = true;
    hideSuggestions();

    // Add user message
    addMessageToUI('user', text);
    chatHistory.push({ role: 'user', text: text });
    chatInput.value = '';
    saveSession();

    // Show typing indicator
    showTypingIndicator();

    try {
      var response = await fetch(API_BASE + '/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: text,
          session_id: sessionId
        })
      });

      hideTypingIndicator();

      if (response.ok) {
        var data = await response.json();
        var reply = data.response || 'No response received.';
        addMessageToUI('assistant', reply);
        chatHistory.push({ role: 'assistant', text: reply });
        saveSession();
      } else {
        var errText = '⚠️ Server error (' + response.status + '). Please try again.';
        addMessageToUI('assistant', errText);
      }
    } catch (error) {
      hideTypingIndicator();
      addMessageToUI('assistant',
        '⚠️ Cannot connect to the server. Please make sure the backend is running (uvicorn main:app --reload).'
      );
    } finally {
      isWaitingForReply = false;
      chatSendBtn.disabled = false;
      chatInput.focus();
    }
  }


  /* ============================================================
     CHATBOT — Reset Conversation
     ============================================================ */
  chatbotReset.addEventListener('click', async function () {
    // Reset backend session memory
    try {
      await fetch(API_BASE + '/session/reset?session_id=' + encodeURIComponent(sessionId), {
        method: 'POST'
      });
    } catch (e) { /* ignore */ }

    // Clear messages while retaining the authorized session ID
    chatHistory = [];

    // Clear UI
    chatbotMessages.innerHTML = '';

    // Re-add greeting
    var greeting = getGreeting();
    var welcomeText = greeting + ' Welcome to **The Araaz Delights**. I\'m Aria, your AI Reservation Concierge. How may I assist you with your table booking today?';
    addMessageToUI('assistant', welcomeText);
    chatHistory.push({ role: 'assistant', text: welcomeText });

    // Show suggestions again
    showSuggestions();
    saveSession();
    checkCalendarStatus();
  });


  /* ============================================================
     EVENT LISTENERS
     ============================================================ */
  // Send on button click
  chatSendBtn.addEventListener('click', function () {
    sendMessage(chatInput.value);
  });

  // Send on Enter
  chatInput.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendMessage(chatInput.value);
    }
  });

  // Quick suggestion chips
  chatSuggestions.querySelectorAll('.suggestion-chip').forEach(function (chip) {
    chip.addEventListener('click', function () {
      sendMessage(chip.getAttribute('data-message'));
    });
  });

  // Escape key: close lightbox or chatbot
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      if (lightbox.classList.contains('open')) {
        closeLightbox();
      } else if (isChatOpen) {
        closeChatbot();
      }
    }
  });


  /* ============================================================
     INITIALIZATION
     ============================================================ */
  // Set footer year
  var yearEl = document.getElementById('currentYear');
  if (yearEl) yearEl.textContent = new Date().getFullYear();

  // Load persisted session
  loadSession();

  if (chatHistory.length > 0) {
    // Restore previous messages
    chatHistory.forEach(function (m) {
      addMessageToUI(m.role, m.text);
    });
    hideSuggestions();
  } else {
    // First visit: show welcome greeting
    var greeting = getGreeting();
    var welcomeText = greeting + ' Welcome to **The Araaz Delights**. I\'m Aria, your AI Reservation Concierge. How may I assist you with your table booking today?';
    addMessageToUI('assistant', welcomeText);
    chatHistory.push({ role: 'assistant', text: welcomeText });
    saveSession();
  }

  // Check OAuth callback parameters (only once after restoring history)
  var urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get('oauth_success') === '1') {
    var redirectSessionId = urlParams.get('session_id');
    if (redirectSessionId) {
      sessionId = redirectSessionId;
    }
    var successMsg = '🎉 **Google Calendar connected successfully!** Your table reservation has been synchronized to your Google Calendar with a 3-hour reminder.';
    addMessageToUI('assistant', successMsg);
    chatHistory.push({ role: 'assistant', text: successMsg });
    saveSession();
    setTimeout(openChatbot, 400);
    window.history.replaceState({}, document.title, window.location.pathname);
  } else if (urlParams.get('oauth_error')) {
    var errCode = urlParams.get('oauth_error');
    var errMsg = '⚠️ Google Calendar authorization was cancelled or failed (' + errCode + '). You can try connecting again anytime.';
    addMessageToUI('assistant', errMsg);
    chatHistory.push({ role: 'assistant', text: errMsg });
    saveSession();
    setTimeout(openChatbot, 400);
    window.history.replaceState({}, document.title, window.location.pathname);
  }

  // Initial scroll state & calendar status
  handleScroll();
  checkCalendarStatus();

})();
