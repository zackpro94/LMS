// Bell menu: latest notifications, unread count, live updates and sound.
(function () {
  'use strict';

  const API_URL = '/api/notifications/';
  const BULK_URL = '/notifications/bulk/';
  const MARK_ALL_URL = '/notifications/mark-all-read/';
  const SOUND_KEY = 'notificationSoundEnabled';
  const POLL_MS = 60000;

  const el = (id) => document.getElementById(id);
  let filter = 'all';
  let lastUnread = null;          // null until the first load, so a page load never beeps
  let loading = null;
  const baseTitle = document.title.replace(/^\(\d+\+?\)\s*/, '');

  function csrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    }).then((r) => r.json());
  }

  function soundOn() {
    return localStorage.getItem(SOUND_KEY) !== 'false';
  }

  function playSound() {
    if (!soundOn()) return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.12].forEach((delay, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.type = 'sine';
        osc.frequency.value = i ? 1040 : 880;
        const t = ctx.currentTime + delay;
        gain.gain.setValueAtTime(0.18, t);
        gain.gain.exponentialRampToValueAtTime(0.001, t + 0.25);
        osc.start(t);
        osc.stop(t + 0.25);
      });
    } catch (e) { /* audio blocked until the person interacts with the page */ }
  }

  function updateSoundButton() {
    const btn = el('notifSoundBtn');
    if (!btn) return;
    btn.title = soundOn() ? 'Sound on (click to mute)' : 'Sound off (click to turn on)';
    btn.querySelector('i').className = soundOn() ? 'bi bi-volume-up' : 'bi bi-volume-mute';
  }

  function updateCounts(unread) {
    const badge = el('notificationCount');
    const pill = el('notifUnreadPill');
    const tab = el('notifTabUnread');
    const text = unread > 99 ? '99+' : String(unread);
    if (badge) {
      badge.textContent = text;
      badge.style.display = unread > 0 ? 'block' : 'none';
    }
    if (pill) {
      pill.textContent = `${text} new`;
      pill.style.display = unread > 0 ? 'inline-block' : 'none';
    }
    if (tab) tab.textContent = unread > 0 ? `(${text})` : '';
    document.title = unread > 0 ? `(${text}) ${baseTitle}` : baseTitle;
  }

  function ringBell() {
    const bell = document.querySelector('#notificationBtn .bi-bell');
    if (!bell) return;
    bell.classList.remove('notif-ring');
    void bell.offsetWidth;  // restart the animation
    bell.classList.add('notif-ring');
  }

  function emptyState() {
    const box = document.createElement('div');
    box.className = 'notif-empty';
    const icon = document.createElement('i');
    icon.className = filter === 'unread' ? 'bi bi-check2-circle' : 'bi bi-bell-slash';
    const text = document.createElement('div');
    text.textContent = filter === 'unread' ? "You're all caught up" : 'No notifications yet';
    box.append(icon, text);
    return box;
  }

  function itemFor(n) {
    const a = document.createElement('a');
    a.href = n.url;
    a.className = 'notif-item' + (n.is_read ? '' : ' unread');
    a.dataset.id = n.id;

    const icon = document.createElement('div');
    icon.className = `notif-item-icon bg-${n.color}-subtle text-${n.color}`;
    icon.innerHTML = `<i class="bi ${n.icon.replace(/[^\w-]/g, '')}"></i>`;

    const body = document.createElement('div');
    body.className = 'notif-item-body';
    const title = document.createElement('div');
    title.className = 'notif-item-title';
    title.textContent = n.title;
    const msg = document.createElement('div');
    msg.className = 'notif-item-message';
    msg.textContent = n.message;
    const meta = document.createElement('div');
    meta.className = 'notif-item-meta';
    meta.textContent = [n.time_ago, n.type_label, n.letter_ref].filter(Boolean).join(' · ');
    meta.title = new Date(n.created_at).toLocaleString();
    body.append(title, msg, meta);

    const side = document.createElement('div');
    side.className = 'notif-item-side';
    if (!n.is_read) {
      const dot = document.createElement('span');
      dot.className = 'notif-unread-dot';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'notif-mark-btn';
      btn.title = 'Mark as read';
      btn.innerHTML = '<i class="bi bi-check2"></i>';
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        post(BULK_URL, { action: 'read', ids: [n.id] }).then(() => load());
      });
      side.append(dot, btn);
    }

    a.append(icon, body, side);
    return a;
  }

  function render(list) {
    const box = el('notificationList');
    if (!box) return;
    box.replaceChildren();
    if (!list.length) {
      box.append(emptyState());
      return;
    }
    let day = null;
    list.forEach((n) => {
      if (n.day !== day) {
        day = n.day;
        const head = document.createElement('div');
        head.className = 'notif-day';
        head.textContent = day;
        box.append(head);
      }
      box.append(itemFor(n));
    });
  }

  function load() {
    if (loading) return loading;
    const url = filter === 'unread' ? `${API_URL}?filter=unread` : API_URL;
    loading = fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((data) => {
        if (lastUnread !== null && data.unread_count > lastUnread) {
          playSound();
          ringBell();
        }
        lastUnread = data.unread_count;
        updateCounts(data.unread_count);
        render(data.notifications);
      })
      .catch(() => { /* keep what is shown; the next poll retries */ })
      .finally(() => { loading = null; });
    return loading;
  }

  document.addEventListener('DOMContentLoaded', () => {
    if (!el('notificationBtn')) return;
    updateSoundButton();
    load();
    setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
    // A live notification arrived over the WebSocket (static/js/websocket.js)
    document.addEventListener('lms:notification', () => load());
    el('notificationBtn').addEventListener('show.bs.dropdown', () => load());

    document.querySelectorAll('.notif-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        document.querySelectorAll('.notif-tab').forEach((t) => t.classList.toggle('active', t === tab));
        filter = tab.dataset.filter;
        load();
      });
    });

    const markAll = el('markAllReadBtn');
    if (markAll) {
      markAll.addEventListener('click', () => {
        post(MARK_ALL_URL).then(() => load());
      });
    }

    const soundBtn = el('notifSoundBtn');
    if (soundBtn) {
      soundBtn.addEventListener('click', () => {
        localStorage.setItem(SOUND_KEY, soundOn() ? 'false' : 'true');
        updateSoundButton();
        if (soundOn()) playSound();
      });
    }
  });

  window.LMSNotifications = { reload: load };
})();
