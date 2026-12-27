import './style.css';

const tg = window.Telegram?.WebApp;
tg?.ready();
tg?.expand();
const initData = tg?.initData || '';
const headers = { 'X-Telegram-Init-Data': initData };
const $ = (id) => document.getElementById(id);
const panel = $('panel');

function toast(message) {
  const el = $('toast'); el.textContent = message; el.classList.add('show');
  setTimeout(() => el.classList.remove('show'), 2600);
}
async function api(path) {
  const res = await fetch(path, { headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || 'Ошибка запроса');
  return data;
}
function renderPanel(title, subtitle, body = '') {
  panel.innerHTML = `<div class="panel-head"><div><span class="eyebrow">BAT-ПОМОЩНИК</span><h2>${escapeHtml(title)}</h2></div><span class="status-dot"></span></div><p class="muted">${escapeHtml(subtitle)}</p>${body}`;
}
async function openTab(tab) {
  document.querySelectorAll('[data-tab]').forEach(x => x.classList.toggle('active', x.dataset.tab === tab));
  if (tab === 'home') return renderPanel('Добро пожаловать', 'Выберите раздел, чтобы открыть инструменты Bat-Помощника.');
  if (tab === 'services') return renderPanel('Сервисы', 'Управление подключёнными инструментами.', '<div class="empty-state">Сервисы будут доступны после настройки интеграций.</div>');
  if (tab === 'activity') {
    try {
      const items = await api('/api/activity');
      const body = items.length ? items.map(x => `<div class="activity-row"><b>${escapeHtml(x.title || x.event_type)}</b><small>${escapeHtml(x.event_type)} · ${escapeHtml(JSON.stringify(x.details || {}))}</small></div>`).join('') : '<div class="empty-state">Пока нет событий.</div>';
      renderPanel('Активность', 'Последние действия аккаунта.', body);
    } catch (e) { renderPanel('Активность', e.message); }
  }
  if (tab === 'subscriptions') {
    try {
      const plans = await api('/api/plans');
      const body = plans.map(p => `<div class="activity-row"><b>${escapeHtml(p.title)}</b><small>${escapeHtml(p.service)} · ${p.price_stars} ⭐</small></div>`).join('') || '<div class="empty-state">Тарифы пока не добавлены.</div>';
      renderPanel('Подписки', 'Доступные тарифные планы.', body);
    } catch (e) { renderPanel('Подписки', e.message); }
  }
  if (tab === 'profile') {
    try {
      const me = await api('/api/me');
      renderPanel('Профиль', 'Профиль подтверждён через Telegram.', `<div class="activity-row"><b>${escapeHtml([me.first_name, me.last_name].filter(Boolean).join(' '))}</b><small>@${escapeHtml(me.username || 'без username')}</small></div><div class="activity-row"><b>Telegram ID</b><small>${me.telegram_id}</small></div><div class="activity-row"><b>Статус</b><small>${me.is_admin ? 'Администратор' : 'Пользователь'}</small></div>`);
    } catch (e) { renderPanel('Профиль', e.message); }
  }
}
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
document.querySelectorAll('[data-tab]').forEach(btn => btn.addEventListener('click', () => openTab(btn.dataset.tab)));
(async () => {
  if (!initData) { $('hello').textContent = 'Откройте приложение через Telegram-бота, чтобы войти.'; $('balance').textContent = '—'; return; }
  try {
    const me = await api('/api/me');
    $('hello').textContent = `Здравствуйте, ${me.first_name || 'пользователь'}.`;
    $('balance').textContent = me.balance ?? '0';
    $('avatar').textContent = (me.first_name || 'B').slice(0,1).toUpperCase();
  } catch (e) { $('hello').textContent = 'Не удалось подтвердить Telegram-сессию. Проверьте настройки бота.'; toast(e.message); }
})();
