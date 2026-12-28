import './style.css';

const tg = window.Telegram?.WebApp;
tg?.ready(); tg?.expand(); tg?.setHeaderColor?.('#090a0d'); tg?.setBackgroundColor?.('#090a0d');
const initData = tg?.initData || '';
const headers = { 'X-Telegram-Init-Data': initData, 'Content-Type': 'application/json' };
const $ = id => document.getElementById(id);
const modal = $('modal'), modalTitle = $('modal-title'), modalContent = $('modal-content');
let currentUser = null, plansCache = [];

function toast(message) {
  const el = $('toast'); el.textContent = message; el.classList.add('show');
  clearTimeout(toast.timer); toast.timer = setTimeout(() => el.classList.remove('show'), 3000);
}
let resultRetry = null;
function showResultNotice(type, title, description, buttonLabel='Закрыть', onAction=null) {
  document.querySelector('.result-notice-overlay')?.remove();
  resultRetry = onAction;
  const good = type === 'success';
  const mark = good
    ? '<svg viewBox="0 0 64 64" aria-hidden="true"><circle class="result-ring" cx="32" cy="32" r="27"/><path class="result-check" d="M18 33.5 27 42l19-21"/></svg>'
    : '<svg viewBox="0 0 64 64" aria-hidden="true"><circle class="result-ring" cx="32" cy="32" r="27"/><path class="result-cross" d="m22 22 20 20M42 22 22 42"/></svg>';
  const overlay=document.createElement('div');
  overlay.className='result-notice-overlay';
  overlay.innerHTML='<section class="result-notice '+(good?'is-success':'is-error')+'" role="alertdialog" aria-modal="true"><div class="result-mark">'+mark+'</div><h3>'+esc(title)+'</h3><p>'+esc(description)+'</p><button class="result-action" data-result-action>' + esc(buttonLabel) + '</button><button class="result-dismiss" data-result-dismiss aria-label="Закрыть">×</button></section>';
  document.body.appendChild(overlay);
  requestAnimationFrame(()=>overlay.classList.add('visible'));
}
function esc(value) { return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
async function api(path, options={}) {
  const res = await fetch(path, { ...options, headers: { ...headers, ...(options.headers || {}) } });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || 'Не удалось выполнить запрос');
  return data;
}
function showModal(title, html) {
  modalTitle.textContent = title; modalContent.innerHTML = html;
  modal.classList.add('open'); modal.setAttribute('aria-hidden','false'); document.body.classList.add('modal-open');
  modalContent.scrollTop = 0;
}
function closeModal() { modal.classList.remove('open'); modal.setAttribute('aria-hidden','true'); document.body.classList.remove('modal-open'); }
function setActive(tab) { document.querySelectorAll('[data-tab]').forEach(x=>x.classList.toggle('active',x.dataset.tab===tab)); }

function helpContent() {
 return `<div class="info-card"><h3>🚀 Как запустить приложение</h3><p>Откройте Telegram-бота Bat-Помощник и нажмите <b>/start</b>, затем «Открыть приложение». Вход выполнится автоматически через Telegram.</p></div>
 <div class="info-card"><h3>🔗 Как подключить сервис</h3><p>Перейдите в «Сервисы», выберите доступный инструмент и следуйте подсказкам. Бот должен быть добавлен в нужный чат или канал, а необходимые права — выданы его администрацией.</p></div>
 <div class="info-card"><h3>⭐ Как оплатить тариф</h3><p>Откройте «Тарифы», выберите услугу и срок, нажмите «Оплатить ⭐». Telegram покажет официальный счёт в Stars. После подтверждения платежа приложение получит уведомление и активирует тариф.</p><p class="muted">Не отправляйте Stars переводом на личные аккаунты. Оплата проводится только через официальный счёт Telegram.</p></div>
 <div class="info-card"><h3>🛟 Если что-то не работает</h3><p>Сделайте скриншот ошибки и напишите в поддержку. Никому не сообщайте код входа, пароль или токен бота.</p><button class="primary-btn" data-action="support">Открыть поддержку</button></div>
 <div class="info-card"><h3>📡 Статус подключения</h3><p>Если экран сообщает, что Telegram-сессия не подтверждена, закройте Mini App и заново откройте его кнопкой в боте. Обычная ссылка в браузере не заменяет запуск из Telegram.</p></div>`;
}
async function openSection(tab) {
 setActive(tab);
 if (tab==='home') { showModal('Главная', '<div class="info-card"><h3>Добро пожаловать</h3><p>Выберите нужный инструмент в центре управления. Каждый раздел открывается отдельным окном.</p><button class="primary-btn" data-action="plans">Посмотреть тарифы</button></div>'); return; }
 if (tab==='services') { showModal('Сервисы', '<div class="service-card"><div class="service-symbol">✦</div><h3>Рекламные кампании</h3><p>Создавайте черновики объявлений и подключайте чаты, где бот получил права администратора.</p><button class="primary-btn" data-action="campaigns">Открыть кампании</button></div><div class="service-card"><div class="service-symbol">↩</div><h3>Автоответы</h3><p>Настройки автоответов для сообщений, которые получает сам бот. Автоответы от имени личного аккаунта Telegram не поддерживаются Bot API.</p><button class="primary-btn" data-action="autoReply">Настроить автоответы</button></div><div class="info-card"><b>Честный статус</b><p>Черновики и подключение целей доступны. Автоматическая отправка по расписанию ещё не включена: для неё нужен отдельный надёжный worker.</p></div>'); return; }
 if (tab==='activity') {
   showModal('Активность','<div class="loading-state">Загружаем историю…</div>');
   try { const items=await api('/api/activity'); modalContent.innerHTML=items.length?items.map(x=>`<div class="list-row"><b>${esc(x.title||x.event_type)}</b><small>${esc(x.event_type)} · ${esc(new Date(x.created_at).toLocaleString('ru-RU'))}</small></div>`).join(''):'<div class="empty-state">Пока нет событий. Здесь появятся платежи и действия в сервисах.</div>'; }
   catch(e){modalContent.innerHTML=`<div class="empty-state">${esc(e.message)}</div>`;} return;
 }
 if (tab==='subscriptions') { await showPlans(); return; }
 if (tab==='profile') {
   showModal('Профиль','<div class="loading-state">Загружаем профиль…</div>');
   try { const me=currentUser||await api('/api/me'); currentUser=me; modalContent.innerHTML=`<div class="profile-card"><div class="profile-avatar">${esc((me.first_name||'B').slice(0,1).toUpperCase())}</div><h3>${esc([me.first_name,me.last_name].filter(Boolean).join(' '))}</h3><p class="muted">@${esc(me.username||'без username')}</p></div><div class="list-row"><b>Telegram ID</b><small>${esc(me.telegram_id)}</small></div><div class="list-row"><b>Баланс</b><small>${esc(me.balance)} ⭐</small></div><div class="list-row"><b>Уровень доступа</b><small>${me.is_admin?'Администратор':'Пользователь'}</small></div>${me.is_admin?'<button class="primary-btn" data-action="admin">Открыть админ-панель</button>':''}<button class="secondary-btn" data-action="promo">Ввести промокод</button><button class="secondary-btn" data-action="guide">Инструкция и подключение</button><button class="secondary-btn" data-action="support">Связаться с поддержкой</button>`; }
   catch(e){modalContent.innerHTML=`<div class="empty-state">${esc(e.message)}</div>`;} return;
 }
}
async function showPlans() {
 showModal('Тарифы и оплата','<div class="loading-state">Получаем тарифы…</div>');
 try {
  plansCache=await api('/api/plans');
  const groups=[['campaign','Рекламные кампании'],['auto_reply','Автоответы']];
  modalContent.innerHTML=groups.map(([key,title])=>{
   const rows=plansCache.filter(p=>p.service===key);
   if(!rows.length) return '';
   return `<div class="plan-group"><h3>${title}</h3>${rows.map(p=>`<article class="plan-card"><div><b>${esc(p.title)}</b><small>${p.duration_hours?esc(p.duration_hours)+' часов':esc(p.duration_days)+' дней'}</small></div><div class="plan-buy"><strong>${esc(p.price_stars)} ⭐</strong><button class="buy-btn" data-buy="${esc(p.code)}">Оплатить</button></div></article>`).join('')}</div>`;
  }).join('')+'<p class="muted legal-note">Платёж проходит через Telegram Stars (XTR). Не закрывайте окно оплаты до завершения операции. Тариф активируется только после подтверждения Telegram.</p>';
 } catch(e){modalContent.innerHTML=`<div class="empty-state">${esc(e.message)}</div>`;}
}
async function buyPlan(code, button) {
 if(!initData){showResultNotice('error','Нужен вход через Telegram','Откройте Mini App из официального бота.');return;}
 button.disabled=true; button.textContent='Создаём счёт…';
 try {
  const invoice=await api('/api/payments/invoice',{method:'POST',body:JSON.stringify({plan_code:code})});
  if(!invoice.invoice_url) throw new Error('Telegram не вернул ссылку на оплату');
  if(tg?.openInvoice) tg.openInvoice(invoice.invoice_url, status=>{
   const retry=()=>buyPlan(code,{disabled:false,textContent:'Оплатить'});
   if(status==='paid'){
    showResultNotice('success','Оплата прошла успешно','Тариф оплачен на '+invoice.amount+' ⭐. Telegram подтвердил платёж.','Готово',()=>openSection('subscriptions'));
   } else if(status==='failed'){
    showResultNotice('error','Оплата не прошла','Платёж не был подтверждён. Деньги не считаются списанными.','Повторить оплату',retry);
   } else if(status==='cancelled'){
    showResultNotice('error','Заказ отменён','Вы закрыли окно оплаты. Можно попробовать ещё раз.','Повторить оплату',retry);
   }
  });
  else window.open(invoice.invoice_url,'_blank','noopener');
 } catch(e){
  showResultNotice('error','Не удалось создать счёт',e.message,'Повторить',()=>buyPlan(code,{disabled:false,textContent:'Оплатить'}));
 } finally {button.disabled=false;button.textContent='Оплатить';}
}
async function openAutoReply() {
 showModal('Автоответы','<div class="loading-state">Загружаем настройки…</div>');
 try {
  const [settings,rules,chats]=await Promise.all([api('/api/auto-reply/settings'),api('/api/auto-reply/rules'),api('/api/auto-reply/chats')]);
  const selected=new Set((settings.selected_chat_ids||[]).map(String));
  const chatHtml=chats.length?chats.map(c=>'<label class="chat-select-row"><input type="checkbox" name="selected_chat_ids" value="'+esc(c.chat_id)+'" '+(selected.has(String(c.chat_id))?'checked':'')+'><span><b>'+esc(c.chat_title)+'</b><small>'+esc(c.chat_type)+' · права администратора подтверждены</small></span><i class="check-indicator">✓</i></label>').join(''):'<div class="empty-state">Нет подключённых чатов. Добавьте бота в группу, выдайте ему права администратора и откройте раздел заново.</div>';
  const ruleHtml=rules.length?rules.map(r=>'<div class="list-row"><b>'+esc(r.trigger_text)+'</b><small>'+esc(r.match_type)+' → '+esc(r.reply_text)+'</small><button class="secondary-btn" data-auto-delete="'+esc(r.id)+'">Удалить правило</button></div>').join(''):'<div class="empty-state">Правил пока нет.</div>';
  modalContent.innerHTML='<form id="auto-settings-form"><div class="info-card"><h3>Состояние автоответчика</h3><label class="switch-row"><input type="checkbox" name="enabled" '+(settings.enabled?'checked':'')+'><span class="switch-ui"></span><span>Автоответчик включён</span></label><label>Режим</label><select name="mode"><option value="offline" '+(settings.mode==='offline'?'selected':'')+'>Не в сети</option><option value="busy" '+(settings.mode==='busy'?'selected':'')+'>Занят</option><option value="scheduled" disabled>По расписанию — скоро</option></select><label>Ответ по умолчанию</label><textarea name="default_reply" rows="3" maxlength="1000" placeholder="Ответ, если ни одно правило не подошло…">'+esc(settings.default_reply||'')+'</textarea><p class="muted legal-note">Пока используются режимы «Не в сети» и «Занят». Расписание и GPT-ответы не включены.</p></div><div class="info-card"><h3>Где отвечать</h3><p class="muted">Выберите только те группы, в которых хотите включить автоответы.</p><div class="chat-select-list">'+chatHtml+'</div></div><button class="primary-btn" type="submit">Сохранить настройки</button></form><div class="info-card"><h3>Правила ответов</h3><form id="auto-rule-form"><label>Если сообщение содержит</label><input name="trigger_text" maxlength="300" required placeholder="Например: цена"><label>Ответ бота</label><textarea name="reply_text" rows="3" maxlength="1000" required placeholder="Например: Напишите администратору…"></textarea><label>Тип совпадения</label><select name="match_type"><option value="contains">Содержит фразу</option><option value="exact">Полное совпадение</option><option value="starts_with">Начинается с</option></select><button class="primary-btn" type="submit">Добавить правило</button></form></div><div class="info-card"><h3>Мои правила</h3>'+ruleHtml+'</div><p class="muted legal-note">Работает через Telegram Bot API от имени бота. Личная Telegram-сессия, пароль и коды входа не используются.</p>';
 } catch(e) { modalContent.innerHTML='<div class="empty-state">'+esc(e.message)+'</div>'; }
}
async function openCampaigns() {
 showModal('Рекламные кампании','<div class="loading-state">Загружаем кампании и чаты…</div>');
 try {
  const [campaigns,targets]=await Promise.all([api('/api/campaigns'),api('/api/campaign-targets')]);
  const targetHtml=targets.length?targets.map(t=>'<div class="list-row"><b>'+esc(t.chat_title)+'</b><small>'+esc(t.chat_type)+' · '+(t.is_enabled&&t.posting_permission_verified?'Подключён и проверен':'Нет прав или отключён')+'</small></div>').join(''):'<div class="empty-state">Пока нет подключённых чатов. Добавьте бота в группу или канал и выдайте ему права администратора — цель появится здесь автоматически.</div>';
  const campaignHtml=campaigns.length?campaigns.map(c=>'<div class="list-row"><b>'+esc(c.title)+'</b><small>'+esc(c.status)+' · '+esc(new Date(c.created_at).toLocaleString('ru-RU'))+'</small><p>'+esc(c.message_text)+'</p></div>').join(''):'<div class="empty-state">Черновиков пока нет.</div>';
  modalContent.innerHTML='<div class="info-card"><h3>Подключённые чаты</h3>'+targetHtml+'</div><div class="info-card"><h3>Новый черновик</h3><form id="campaign-create-form"><label>Название</label><input name="title" maxlength="120" required placeholder="Например, Новогоднее объявление"><label>Текст публикации</label><textarea name="message_text" maxlength="4000" rows="4" required placeholder="Текст сообщения…"></textarea><label>Подпись кнопки (необязательно)</label><input name="button_label" maxlength="64" placeholder="Подробнее"><label>Ссылка кнопки (необязательно)</label><input name="button_url" type="url" placeholder="https://example.com"><button class="primary-btn" type="submit">Сохранить черновик</button></form></div><div class="info-card"><h3>Мои кампании</h3>'+campaignHtml+'</div><p class="muted legal-note">Публикации пока сохраняются как черновики. Автоматическая рассылка не запускается.</p>';
 } catch(e) { modalContent.innerHTML='<div class="empty-state">'+esc(e.message)+'</div>'; }
}
async function openAdmin(view='overview') {
 showModal('Админ-панель','<div class="loading-state">Загружаем данные…</div>');
 try {
  const overview=await api('/api/admin/overview');
  const nav='<div class="admin-nav"><button class="secondary-btn" data-admin-view="overview">Обзор</button><button class="secondary-btn" data-admin-view="users">Пользователи</button><button class="secondary-btn" data-admin-view="payments">Платежи</button><button class="secondary-btn" data-admin-view="subscriptions">Подписки</button><button class="secondary-btn" data-admin-view="plans">Тарифы</button><button class="secondary-btn" data-admin-view="promos">Промокоды</button></div>';
  let body='';
  if(view==='overview') body='<div class="admin-stats">'+[['Пользователи',overview.users_total],['Новые за 7 дней',overview.users_week],['Активные подписки',overview.subscriptions_active],['Успешные платежи',overview.payments_paid],['Оборот Stars',overview.stars_revenue+' ⭐'],['Кампании',overview.campaigns_total]].map(([k,v])=>'<div class="info-card"><small>'+esc(k)+'</small><h2>'+esc(v)+'</h2></div>').join('')+'</div>';
  if(view==='users') { const rows=await api('/api/admin/users'); body=rows.length?rows.map(u=>'<div class="list-row"><b>'+esc([u.first_name,u.last_name].filter(Boolean).join(' ')||'Пользователь')+' · '+(u.username?'@'+esc(u.username):esc(u.telegram_id))+'</b><small>ID '+esc(u.telegram_id)+' · Баланс '+esc(u.balance_stars)+' ⭐ · '+(u.is_blocked?'Заблокирован':'Активен')+'</small><button class="secondary-btn" data-admin-block="'+esc(u.telegram_id)+'" data-blocked="'+(!u.is_blocked)+'">'+(u.is_blocked?'Разблокировать':'Заблокировать')+'</button></div>').join(''):'<div class="empty-state">Пользователей пока нет.</div>'; }
  if(view==='payments') { const rows=await api('/api/admin/payments'); body=rows.length?rows.map(p=>'<div class="list-row"><b>'+esc(p.first_name||'Пользователь')+' · '+esc(p.total_amount)+' ⭐</b><small>ID '+esc(p.telegram_id)+' · '+esc(p.status)+' · '+esc(new Date(p.created_at).toLocaleString('ru-RU'))+'</small></div>').join(''):'<div class="empty-state">Платежей пока нет.</div>'; }
  if(view==='subscriptions') { const rows=await api('/api/admin/subscriptions'); body=rows.length?rows.map(x=>'<div class="list-row"><b>'+esc(x.plan_title||x.plan_code)+'</b><small>'+esc(x.first_name||'Пользователь')+' · ID '+esc(x.telegram_id)+' · '+esc(x.status)+' · '+(x.ends_at?esc(new Date(x.ends_at).toLocaleString('ru-RU')):'Без срока окончания')+'</small></div>').join(''):'<div class="empty-state">Подписок пока нет.</div>'; }
  if(view==='plans') { const rows=await api('/api/admin/plans'); body=rows.map(p=>'<div class="list-row"><b>'+esc(p.title)+' · '+esc(p.price_stars)+' ⭐</b><small>'+esc(p.code)+' · '+(p.is_active?'Включён':'Отключён')+'</small><button class="secondary-btn" data-admin-plan="'+esc(p.code)+'" data-active="'+(!p.is_active)+'">'+(p.is_active?'Отключить':'Включить')+'</button></div>').join(''); }
  if(view==='promos') {
   const rows=await api('/api/admin/promos');
   const list=rows.length?rows.map(p=>'<div class="list-row"><b>'+esc(p.code)+' · '+esc(p.bonus_stars)+' ⭐</b><small>'+esc(p.uses_count)+' использований'+(p.max_uses?' / '+esc(p.max_uses):'')+' · '+(p.is_active?'Активен':'Отключён')+'</small></div>').join(''):'<div class="empty-state">Промокодов пока нет.</div>';
   body='<div class="info-card"><h3>Создать промокод</h3><form id="admin-promo-form"><label>Код</label><input name="code" maxlength="40" required placeholder="BATSTART"><label>Бонус, Stars</label><input name="bonus_stars" type="number" min="1" required placeholder="25"><label>Лимит использований (необязательно)</label><input name="max_uses" type="number" min="1" placeholder="Без лимита"><button class="primary-btn" type="submit">Создать</button></form></div>'+list;
  }
  modalContent.innerHTML=nav+body;
 } catch(e) { modalContent.innerHTML='<div class="empty-state">'+esc(e.message)+'</div>'; }
}
function action(name) {
 if(name==='admin') openAdmin();
 if(name==='campaigns') openCampaigns();
 if(name==='autoReply') openAutoReply();
 if(name==='guide') showModal('Инструкция',helpContent());
 if(name==='support') showModal('Поддержка',`<div class="info-card"><h3>Нужна помощь?</h3><p>Опишите, что произошло, укажите раздел приложения и приложите скриншот ошибки.</p><a class="primary-btn link-btn" href="https://t.me/unowem" target="_blank" rel="noopener">Написать в поддержку ↗</a></div><div class="info-card"><b>Безопасность</b><p>Поддержка никогда не попросит у вас пароль, код Telegram или токен бота.</p></div>`);
 if(name==='promo') showModal('Промокод','<div class="info-card"><p>Введите промокод. Если он активен, бонус Stars будет зачислен на внутренний баланс.</p><form id="promo-form"><label>Промокод</label><input name="code" maxlength="40" required autocomplete="off" placeholder="Например, BATSTART"><button class="primary-btn" type="submit">Активировать</button></form></div>');
 if(name==='topup') showModal('Пополнение и оплата',`<div class="info-card"><h3>Оплата услуг Stars</h3><ol><li>Откройте раздел «Тарифы».</li><li>Выберите нужную услугу и срок.</li><li>Нажмите «Оплатить» и подтвердите счёт в Telegram.</li><li>Дождитесь статуса успешной оплаты — тариф включится автоматически.</li></ol></div><div class="info-card"><h3>Пополнение баланса</h3><p>Отдельное пополнение внутреннего кошелька пока не включено. Сейчас Stars оплачивают выбранный тариф напрямую — не переводите средства вручную.</p></div><button class="primary-btn" data-action="plans">Перейти к тарифам</button>`);
 if(name==='plans') showPlans();
 if(name==='profile') openSection('profile');
}
document.addEventListener('click',e=>{
 const resultAction=e.target.closest('[data-result-action]');
 const resultDismiss=e.target.closest('[data-result-dismiss]');
 if(resultAction){const fn=resultRetry;document.querySelector('.result-notice-overlay')?.remove();resultRetry=null;if(fn)fn();return;}
 if(resultDismiss){document.querySelector('.result-notice-overlay')?.remove();resultRetry=null;return;}
 const resultBackdrop=e.target.classList?.contains('result-notice-overlay');
 if(resultBackdrop){document.querySelector('.result-notice-overlay')?.remove();resultRetry=null;return;}
 const close=e.target.closest('[data-close]'); if(close){closeModal();return;}
 const tab=e.target.closest('[data-tab]'); if(tab){openSection(tab.dataset.tab);return;}
 const act=e.target.closest('[data-action]'); if(act){action(act.dataset.action);return;}
 const buy=e.target.closest('[data-buy]'); if(buy){buyPlan(buy.dataset.buy,buy);return;}
 const adminView=e.target.closest('[data-admin-view]'); if(adminView){openAdmin(adminView.dataset.adminView);return;}
 const block=e.target.closest('[data-admin-block]'); if(block){const id=block.dataset.adminBlock,blocked=block.dataset.blocked==='true';block.disabled=true;api('/api/admin/users/'+id+'/block',{method:'POST',body:JSON.stringify({blocked})}).then(()=>openAdmin('users')).catch(err=>toast(err.message));return;}
 const plan=e.target.closest('[data-admin-plan]'); if(plan){const code=plan.dataset.adminPlan,active=plan.dataset.active==='true';plan.disabled=true;api('/api/admin/plans/'+encodeURIComponent(code)+'/status',{method:'POST',body:JSON.stringify({active})}).then(()=>openAdmin('plans')).catch(err=>toast(err.message));return;}
});
document.addEventListener('click',e=>{
 const del=e.target.closest('[data-auto-delete]');
 if(del){del.disabled=true;api('/api/auto-reply/rules/'+del.dataset.autoDelete,{method:'DELETE'}).then(()=>openAutoReply()).catch(err=>toast(err.message));}
});
document.addEventListener('submit',async e=>{
 if(e.target?.id==='admin-promo-form') {
  e.preventDefault(); const form=e.target,button=form.querySelector('button[type="submit"]');
  const max=form.elements.max_uses.value;
  const data={code:form.elements.code.value,bonus_stars:Number(form.elements.bonus_stars.value),max_uses:max?Number(max):null};
  button.disabled=true;button.textContent='Создаём…';
  try{await api('/api/admin/promos',{method:'POST',body:JSON.stringify(data)});showResultNotice('success','Промокод создан','Код сохранён и готов к активации.','Продолжить',()=>openAdmin('promos'));}
  catch(err){showResultNotice('error','Не удалось создать промокод',err.message,'Повторить',()=>openAdmin('promos'));button.disabled=false;button.textContent='Создать';}
  return;
 }
 if(e.target?.id==='promo-form') {
  e.preventDefault(); const form=e.target,button=form.querySelector('button[type="submit"]');
  button.disabled=true;button.textContent='Проверяем…';
  try{const result=await api('/api/promos/redeem',{method:'POST',body:JSON.stringify({code:form.elements.code.value})});currentUser=await api('/api/me');$('balance').textContent=currentUser.balance??'0';showResultNotice('success','Баланс успешно пополнен','На ваш баланс зачислено '+result.bonus_stars+' ⭐.','Открыть профиль',()=>openSection('profile'));}
  catch(err){showResultNotice('error','Не удалось активировать промокод',err.message,'Повторить',()=>action('promo'));button.disabled=false;button.textContent='Активировать';}
  return;
 }
 if(e.target?.id==='auto-settings-form') {
  e.preventDefault(); const form=e.target, button=form.querySelector('button[type="submit"]');
  const data={enabled:form.elements.enabled.checked,mode:form.elements.mode.value,default_reply:form.elements.default_reply.value,timezone:'Europe/Berlin',selected_chat_ids:Array.from(form.querySelectorAll('input[name="selected_chat_ids"]:checked')).map(x=>Number(x.value))};
  button.disabled=true;button.textContent='Сохраняем…';
  try{await api('/api/auto-reply/settings',{method:'PUT',body:JSON.stringify(data)});showResultNotice('success','Настройки сохранены','Автоответчик будет работать только в выбранных чатах.','Понятно',()=>openAutoReply());}
  catch(err){toast(err.message);button.disabled=false;button.textContent='Сохранить настройки';}
  return;
 }
 if(e.target?.id==='auto-rule-form') {
  e.preventDefault(); const form=e.target,button=form.querySelector('button[type="submit"]');
  const data=Object.fromEntries(new FormData(form).entries());
  button.disabled=true;button.textContent='Добавляем…';
  try{await api('/api/auto-reply/rules',{method:'POST',body:JSON.stringify(data)});showResultNotice('success','Правило добавлено','Новое условие сохранено.','Готово',()=>openAutoReply());}
  catch(err){showResultNotice('error','Не удалось добавить правило',err.message,'Повторить',()=>openAutoReply());button.disabled=false;button.textContent='Добавить правило';}
  return;
 }
 if(e.target?.id!=='campaign-create-form') return;
 e.preventDefault();
 const form=e.target, button=form.querySelector('button[type="submit"]');
 const data=Object.fromEntries(new FormData(form).entries());
 button.disabled=true; button.textContent='Сохраняем…';
 try { await api('/api/campaigns',{method:'POST',body:JSON.stringify(data)}); showResultNotice('success','Черновик сохранён','Кампания добавлена в список черновиков.','Открыть кампании',()=>openCampaigns()); }
 catch(err) { showResultNotice('error','Не удалось сохранить черновик',err.message,'Повторить',()=>openCampaigns()); button.disabled=false; button.textContent='Сохранить черновик'; }
});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeModal();});
$('avatar').addEventListener('click',()=>openSection('profile'));
(async()=>{
 if(!initData){$('hello').textContent='Откройте приложение через Telegram-бота, чтобы войти.';$('balance').textContent='—';return;}
 try{currentUser=await api('/api/me');$('hello').textContent=`Здравствуйте, ${currentUser.first_name||'пользователь'}.`;$('balance').textContent=currentUser.balance??'0';$('avatar').textContent=(currentUser.first_name||'B').slice(0,1).toUpperCase();}
 catch(e){$('hello').textContent='Не удалось подтвердить Telegram-сессию. Откройте приложение из бота.';toast(e.message);}
})();