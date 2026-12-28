'use strict';

const $ = (selector, parent = document) => parent.querySelector(selector);
const state = { me: null, route: '', page: '', dirty: false, settingsTab: 'general' };
const categoryNames = { 아이템: '아이템', 장화: '장화', '구매·판매': '구매·판매', '포지션 퀘스트': '포지션 퀘스트', 배송: '배송', 교환반품: '교환·반품', 사이즈: '사이즈', 상품: '상품', 환불: '환불', 결제: '결제', 기타: '기타', usage: '서비스 이용', hours: '이용 시간', policy: '운영 정책', refund: '환불 / 결제', account: '계정', other: '기타' };
const statusNames = { review: '검토 대기', draft: '초안 작성', sending: '게시 중', confirm: '게시 확인 필요', posted: '답변 완료', external: '외부 답변', candidate: '승인 대기', active: '승인됨', inactive: '비활성', pending: '발송 대기', sent: '발송 완료', failed: '발송 실패', skipped: '미발송', retry: '재시도 대기' };
const connectionNames = { connected: '모의 연결 정상', ok: '모의 연결 정상', demo: '모의 연결', offline: '연결 끊김', disconnected: '연결 전', unknown: '미확인', error: '연결 오류', auth_error: '인증 오류' };
const icons = {
  dashboard: ['M3 3h7v7H3z', 'M14 3h7v7h-7z', 'M3 14h7v7H3z', 'M14 14h7v7h-7z'],
  inbox: ['M4 4h16v16H4z', 'M4 13h5l2 3h2l2-3h5'],
  book: ['M4 3h13a3 3 0 0 1 3 3v15H7a3 3 0 0 1-3-3V3z', 'M4 17h16', 'M8 7h7', 'M8 11h7'],
  demo: ['M3 4h18v15H3z', 'M3 8h18', 'M7 6h.01', 'M10 6h.01', 'M8 12l-2 2 2 2', 'M16 12l2 2-2 2'],
  bell: ['M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9', 'M10 21h4'],
  audit: ['M6 3h12v18H6z', 'M9 7h6', 'M9 11h6', 'M9 15h4'],
  settings: ['M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8', 'M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z'],
  refresh: ['M20 7v5h-5', 'M4 17v-5h5', 'M6 7a7 7 0 0 1 12-1l2 6', 'M18 17a7 7 0 0 1-12 1l-2-6'],
  plus: ['M12 5v14', 'M5 12h14'], check: ['M5 12l4 4L19 6'], clock: ['M12 8v5l3 2', 'M12 3a9 9 0 1 0 .001 0'],
  arrow: ['M5 12h14', 'M14 7l5 5-5 5'], search: ['M10.5 3a7.5 7.5 0 1 0 .001 0', 'M16 16l5 5'],
  spark: ['M12 3l2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5z'],
  shield: ['M12 3l8 3v6c0 5-8 9-8 9s-8-4-8-9V6z', 'M8 12l3 3 5-6'], info: ['M12 3a9 9 0 1 0 .001 0', 'M12 11v6', 'M12 7h.01'],
  link: ['M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2', 'M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2'],
  file: ['M6 3h8l4 4v14H6z', 'M14 3v5h4', 'M9 12h6', 'M9 16h6'],
};
function el(tag, className, text) { const node = document.createElement(tag); if (className) node.className = className; if (text !== undefined && text !== null) node.textContent = String(text); return node; }
function icon(name, size = 18) { const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); for (const [k, v] of Object.entries({ width: size, height: size, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(k, v); for (const d of icons[name] || icons.file) { const path = document.createElementNS(svg.namespaceURI, 'path'); path.setAttribute('d', d); svg.append(path); } return svg; }
function append(parent, ...children) { children.flat().filter(Boolean).forEach(child => parent.append(child)); return parent; }
function badge(status, text) { return el('span', `badge ${status || ''}`, text || statusNames[status] || status || '미확인'); }
function date(value, short = false) { if (!value) return '아직 없음'; const parsed = new Date(value); return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString('ko-KR', short ? { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false } : { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }); }
function category(value) { return categoryNames[value] || value || '미분류'; }
function isAdmin() { return state.me?.user?.role === 'admin'; }
function money(value) { return `${Number(value || 0).toLocaleString('ko-KR')}원`; }
function toast(message, error = false) { const item = el('div', `toast${error ? ' error' : ''}`); const close = el('button', '', '×'); close.setAttribute('aria-label', '알림 닫기'); close.onclick = () => item.remove(); append(item, icon(error ? 'info' : 'check', 17), el('span', '', message), close); $('#toast-region').append(item); setTimeout(() => item.remove(), error ? 9000 : 5000); }
async function api(path, method = 'GET', body) { const opts = { method, credentials: 'same-origin', headers: { Accept: 'application/json' } }; if (method !== 'GET') opts.headers['X-CSRF-Token'] = state.me?.csrf || ''; if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); } const response = await fetch(`/api${path}`, opts); let value; try { value = await response.json(); } catch { value = null; } if (!response.ok) { if (response.status === 401 && state.me?.user) { state.me = { setup_required: false, user: null, csrf: null }; state.dirty = false; showAuth(); } const detail = typeof value?.detail === 'string' ? value.detail : Array.isArray(value?.detail) ? value.detail.map(x => x.msg).join(', ') : `요청을 처리하지 못했습니다 (${response.status}).`; throw new Error(detail); } return value; }
function button(text, action, kind = '', iconName) { const node = el('button', `button ${kind}`); node.type = 'button'; if (iconName) node.append(icon(iconName, 15)); node.append(el('span', '', text)); if (action) node.addEventListener('click', async event => { if (node.disabled) return; node.disabled = true; node.classList.add('busy'); try { await action(event); } catch (error) { toast(error.message || '처리 중 오류가 발생했습니다.', true); } finally { node.disabled = false; node.classList.remove('busy'); } }); return node; }
function link(text, route, className = 'section-link') { const node = el('a', className, text); node.href = `#${route}`; return node; }
function empty(title, detail = '새로운 내용이 생기면 여기에 표시됩니다.', iconName = 'inbox') { return append(el('div', 'empty'), icon(iconName, 29), el('strong', '', title), el('span', '', detail)); }
function panel(title, description, action) { const node = el('section', 'panel'); const header = el('div', 'panel-header'); append(header, append(el('div'), el('h2', '', title), description ? el('p', '', description) : null), action); node.append(header); return node; }
function heading(title, subtitle, actions = [], eyebrow = 'Q&A WORKSPACE') { const row = el('div', 'page-heading'); append(row, append(el('div'), el('div', 'eyebrow', eyebrow), el('h1', '', title), el('p', 'subtitle', subtitle)), append(el('div', 'heading-actions'), actions)); return row; }
function notice(title, description, kind = '') { return append(el('div', `notice ${kind}`), icon(kind === 'success' ? 'check' : 'info', 18), append(el('div'), el('strong', '', title), el('span', '', description))); }
function statusLine(name, value, type = '') { return append(el('div', 'status-line'), el('span', '', name), el('strong', type, value)); }
let fieldIndex = 0;
function field(label, name, value = '', opts = {}) { const holder = el('label', 'field'); const labelText = el('span', 'field-label', label); if (opts.required) labelText.append(el('span', 'required', '*')); const input = el(opts.type === 'textarea' ? 'textarea' : opts.options ? 'select' : 'input', opts.className || ''); input.name = name; input.id = `field-${++fieldIndex}`; holder.htmlFor = input.id; if (opts.options) { for (const [val, text] of Object.entries(opts.options)) { const option = el('option', '', text); option.value = val; input.append(option); } } else if (opts.type !== 'textarea') input.type = opts.type || 'text'; input.value = value ?? ''; for (const key of ['required', 'readOnly', 'min', 'max', 'minLength', 'maxLength', 'placeholder', 'autocomplete', 'rows', 'step']) if (opts[key] !== undefined) input[key] = opts[key]; if (opts.dirty) input.addEventListener('input', () => state.dirty = true); append(holder, labelText, input, opts.hint ? el('small', 'field-hint', opts.hint) : null); return holder; }
function check(label, name, checked = false, opts = {}) { const wrapper = el('label', 'check-label'); const input = el('input'); input.type = 'checkbox'; input.name = name; input.checked = !!checked; if (opts.dirty) input.onchange = () => state.dirty = true; append(wrapper, input, el('span', '', label)); return wrapper; }
function formValues(form) { return Object.fromEntries(new FormData(form)); }
function onSubmit(form, action) { form.addEventListener('submit', async event => { event.preventDefault(); const submit = $('button[type=submit]', form); if (submit?.disabled) return; if (submit) submit.disabled = true; try { await action(formValues(form)); } catch (error) { toast(error.message, true); } finally { if (submit) submit.disabled = false; } }); }
function submit(text, kind = 'primary', iconName) { const node = button(text, null, kind, iconName); node.type = 'submit'; return node; }
function modal(title, subtitle, content) { const body = $('#modal-body'); body.replaceChildren(); const close = el('button', 'close-button', '×'); close.type = 'button'; close.setAttribute('aria-label', '창 닫기'); close.onclick = () => $('#modal').close(); append(body, append(el('div', 'modal-header'), append(el('div'), el('h2', '', title), subtitle ? el('p', '', subtitle) : null), close), append(el('div', 'modal-content'), content)); $('#modal').showModal(); }
function confirmAction(title, message, confirmText = '확인') { return new Promise(resolve => { const content = el('div'); const finish = value => { $('#modal').removeEventListener('close', closed); $('#modal').close(); resolve(value); }; const closed = () => resolve(false); append(content, el('p', 'confirm-message', message), append(el('div', 'modal-actions'), button('취소', () => finish(false)), button(confirmText, () => finish(true), 'primary'))); modal(title, '', content); $('#modal').addEventListener('close', closed, { once: true }); }); }
function resultBlock(title, result) { const block = el('div', 'result-panel'); block.append(el('h3', '', title)); if (typeof result === 'string') block.append(el('p', '', result)); else { const labels = { passed: '평가 통과', total: '전체 항목', correct: '통과 항목', score: '점수', accuracy: '정확도', precision: '정밀도', recall: '재현율', eligible: '자동 답변 가능', posted: '게시 완료', skipped: '보류', failed: '실패', processed: '처리', scanned: '검사', created: '신규 수집', updated: '변경 반영', baseline: '기존 문의', dry_run: '게시 없는 검증', reason: '판단 이유', message: '결과', mode: '모드', synthetic: '합성 데이터 평가', total_questions: '문의 수', new_questions: '신규 문의', status: '상태' }; const entries = Object.entries(result || {}); for (const [key, value] of entries) { const row = el('div'); const name = labels[key] || key; append(row, el('strong', '', `${name}: `), el('span', '', typeof value === 'object' ? JSON.stringify(value, null, 2) : typeof value === 'boolean' ? (value ? '예' : '아니요') : value)); block.append(row); } if (!entries.length) block.append(el('p', '', '처리가 완료되었습니다.')); } return block; }
function showResult(title, result) { modal(title, '실행 결과', resultBlock('처리 내역', result)); }

const pages = [ ['dashboard', '대시보드', 'dashboard'], ['connect', '사이트 연동', 'link'], ['questions', '문의함', 'inbox'], ['knowledge', '지식 자료', 'book'], ['demo', '시험 게시판', 'demo'], ['notifications', '알림 기록', 'bell'], ['audit', '감사 로그', 'audit'], ['settings', '운영 설정', 'settings'] ];
function showShell() {
  const adminEntry = $('#admin-entry');
  if (adminEntry) adminEntry.hidden = !isAdmin();
  const workspaceEntry = $('#workspace-entry');
  if (workspaceEntry) workspaceEntry.hidden = !isAdmin();
 $('#auth').hidden = true; $('#app').hidden = false; const nav = $('#navigation'); nav.replaceChildren(); for (const [route, title, image] of pages) { if (['settings', 'connect'].includes(route) && !isAdmin()) continue; if (route === 'notifications') nav.append(el('div', 'nav-separator')); const item = link('', route, 'nav-item'); item.dataset.page = route; append(item, icon(image, 17), el('span', '', title)); nav.append(item); } const user = state.me.user; if (state.me.hosted) $('.local-dot').textContent = '클라우드 작업 공간'; $('#user-panel').replaceChildren(append(el('div', 'user-info'), el('div', 'avatar', user.username.slice(0, 1).toUpperCase()), append(el('div'), el('strong', '', user.username), el('small', '', user.role === 'admin' ? '워크스페이스 관리자' : '답변 담당자')))); $('#today').textContent = new Date().toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric' }); }
function showAuth() { $('#app').hidden = true; const root = $('#auth'); root.hidden = false; root.replaceChildren(); const setup = !!state.me?.setup_required; const story = el('section', 'auth-story'); const brand = append(el('div', 'brand'), el('span', 'brand-mark', 'Q'), append(el('span', '', '문의 데스크'), el('small', '', 'Q&A ASSISTANT'))); append(story, brand, append(el('div'), append(el('h1'), document.createTextNode('반복되는 질문에,'), el('br'), document.createTextNode('일관된 답변을.')), el('p', '', '문의 수집부터 근거 확인, 초안 검토와 게시까지. 고객의 질문에 집중할 수 있는 작은 업무 공간입니다.'), append(el('div', 'auth-steps'), ...[['01', '문의 수집'], ['02', '근거 확인'], ['03', '답변 게시']].map(([n, text]) => append(el('span'), el('b', '', n), document.createTextNode(text))))), el('div', 'auth-credit', state.me?.hosted ? 'MORU 고객 문의 운영' : 'LOCAL WORKSPACE · DEMO ENVIRONMENT'));
  const card = el('div', 'auth-card'); append(card, badge('active', '운영 계정 로그인'), el('h2', '', setup ? '작업 공간을 시작하세요' : '다시 오신 것을 환영합니다'), el('p', '', setup ? '첫 관리자 계정을 만들면 모의 문의와 지식 자료로 바로 답변 흐름을 검증할 수 있습니다.' : '등록한 계정으로 로그인하여 문의를 확인하세요.'));
  const form = el('form'); append(form, field('아이디', 'username', setup ? 'admin' : '', { required: true, autocomplete: 'username', placeholder: '아이디 입력', maxLength: 80 }), field('비밀번호', 'password', '', { type: 'password', required: true, minLength: setup ? 10 : 1, autocomplete: setup ? 'new-password' : 'current-password', placeholder: setup ? '10자 이상 입력' : '비밀번호 입력', hint: setup ? '다른 서비스에서 사용하지 않는 비밀번호를 권장합니다.' : '' })); if (setup) form.append(field('비밀번호 확인', 'password_confirm', '', { type: 'password', required: true, autocomplete: 'new-password', placeholder: '비밀번호를 다시 입력' })); if (state.me?.setup_token_required) {
    form.append(field('초기 설정 코드', 'setup_token', '', { type: 'password', required: true, autocomplete: 'off' }));
  }
  form.append(submit(setup ? '관리자 계정 만들기' : '로그인', 'primary wide', 'arrow')); onSubmit(form, async values => { if (setup && values.password !== values.password_confirm) throw new Error('입력한 비밀번호가 일치하지 않습니다.'); const result = await api(setup ? '/setup' : '/login', 'POST', { username: values.username, password: values.password, setup_token: values.setup_token }); state.me = result?.user ? result : await api('/me'); state.dirty = false;
    if (location.pathname === '/admin' || new URLSearchParams(location.search).get('next') === 'admin') { location.assign('/admin'); return; }
    showShell(); await renderRoute(true); toast(setup ? '모의 작업 공간이 준비되었습니다.' : '로그인했습니다.'); }); const developers = el('a', 'section-link', 'API 고객사 회원가입 및 로그인 →');
    developers.href = '/developers';
    append(card, form, append(el('div', 'auth-footer'), developers)); append(root, story, append(el('div', 'auth-form-wrap'), card)); }

async function syncAndRefresh() { const data = await api('/sync', 'POST', {}); toast('모의 게시판 수집을 완료했습니다.'); await renderRoute(true); if (data?.error) toast(data.error, true); }
async function knowledgeEditor(record = {}) { const admin = isAdmin(); const form = el('form'); append(form, field('질문 / 지식 제목', 'question', record.question, { required: true, maxLength: 3000, placeholder: '예: 주말에도 서비스를 이용할 수 있나요?' }), field('승인 가능한 답변', 'answer', record.answer, { type: 'textarea', required: true, rows: 6, maxLength: 20000, placeholder: '고객에게 안내할 정확한 내용을 작성하세요.' }), append(el('div', 'form-row'), field('분류', 'category', record.category || 'usage', { options: categoryNames }), field('유효기간', 'valid_until', record.valid_until?.slice(0, 10) || '', { type: 'date', hint: '비워 두면 기본 90일 유효기간을 적용합니다.' })), field('출처', 'source', record.source || '관리자 등록', { maxLength: 2000, placeholder: '운영 정책 문서, FAQ 등' })); if (admin) append(form, field('승인 상태', 'status', record.status || 'candidate', { options: { candidate: '승인 대기', active: '승인됨 · 검색에 사용', inactive: '비활성' } }), check('자동 답변에 이 지식을 사용할 수 있음', 'auto_allowed', record.auto_allowed)); else form.append(notice('관리자 승인 후 사용됩니다', '담당자가 등록한 내용은 승인 대기 상태로 저장됩니다.')); append(form, el('div', 'modal-actions')); $('.modal-actions', form).append(button('취소', () => $('#modal').close()), submit(record.id ? '변경 저장' : '지식 등록', 'primary')); onSubmit(form, async values => { await api('/knowledge', 'POST', { ...values, id: record.id, status: admin ? values.status : 'candidate', auto_allowed: admin && $('[name=auto_allowed]', form).checked, valid_until: values.valid_until || '' }); $('#modal').close(); toast('지식 자료를 저장했습니다.'); await renderRoute(true); }); modal(record.id ? '지식 자료 수정' : '지식 자료 등록', '승인되고 유효한 지식만 답변 근거로 사용합니다.', form); }
async function renderKnowledge(root) { const records = await api('/knowledge'); root.replaceChildren(heading('지식 자료', '검증된 안내를 모으고, 일관된 답변의 근거를 관리하세요.', [isAdmin() ? button('MORU 패치 FAQ 등록', installMoruFaq, '', 'book') : null, button('새 지식 등록', () => knowledgeEditor(), 'primary', 'plus')], 'KNOWLEDGE BASE')); const active = records.filter(x => x.status === 'active').length; root.append(notice(`전체 ${records.length}개 · 승인 ${active}개 · 승인 대기 ${records.filter(x => x.status === 'candidate').length}개`, '지식을 승인하면 검색에 반영됩니다. 자동 답변에는 별도로 자동 사용을 허용한 유효한 지식만 사용합니다.')); const toolbar = el('div', 'toolbar'); const search = el('div', 'search-box'); const input = el('input'); input.type = 'search'; input.placeholder = '지식 자료 검색'; input.setAttribute('aria-label', '지식 자료 검색'); append(search, icon('search', 16), input); const filter = el('select'); filter.setAttribute('aria-label', '지식 상태 필터'); filter.style.width = '145px'; for (const [val, text] of Object.entries({ '': '전체 상태', active: '승인됨', candidate: '승인 대기', inactive: '비활성' })) { const option = el('option', '', text); option.value = val; filter.append(option); } append(toolbar, search, filter); root.append(toolbar); const grid = el('div', 'knowledge-grid'); root.append(grid); const draw = () => { const needle = input.value.toLowerCase(); const shown = records.filter(r => (!filter.value || r.status === filter.value) && `${r.question} ${r.answer} ${r.source}`.toLowerCase().includes(needle)); grid.replaceChildren(); if (!shown.length) { grid.append(append(el('div', 'panel'), empty('표시할 지식이 없습니다', '검색 조건을 바꾸거나 새로운 지식을 등록하세요.', 'book'))); return; } for (const record of shown) { const card = el('article', 'panel knowledge-card'); append(card, append(el('div', 'tag-row'), badge(record.status), el('span', 'category-label', category(record.category)), record.auto_allowed ? el('span', 'auto-tag', '자동 답변 허용') : null), el('h2', '', record.question), el('p', '', record.answer), append(el('div', 'metadata'), el('span', '', `${record.source || '출처 미지정'} · v${record.version || 1}`), el('span', '', record.valid_until ? `유효기간 ${record.valid_until.slice(0, 10)}` : '유효기간 제한 없음'))); const actions = el('div', 'actions'); append(actions, button('내용 수정', () => knowledgeEditor(record), 'small'), isAdmin() ? button(record.status === 'candidate' ? '승인' : '삭제', async () => { if (record.status === 'candidate') { await api('/knowledge', 'POST', { ...record, status: 'active' }); toast('지식 자료를 승인했습니다.'); } else { if (!await confirmAction('지식 자료를 삭제할까요?', `「${record.question}」 항목을 삭제하면 답변 검색에서 제외됩니다.`, '삭제')) return; await api(`/knowledge/${record.id}`, 'DELETE'); toast('지식 자료를 삭제했습니다.'); } await renderRoute(true); }, record.status === 'candidate' ? 'primary small' : 'danger small') : null); card.append(actions); grid.append(card); } }; input.oninput = draw; filter.onchange = draw; draw(); }

async function renderDemo(root) {
  const rows = await api('/demo');
  root.replaceChildren(heading('모의 Q&A 게시판', '고객이 남기는 질문과 사이트에 게시되는 답변을 직접 시험하세요.', [button('새 문의 등록', () => demoEditor(), 'primary', 'plus'), button('문의함으로 수집', syncAndRefresh, '', 'refresh')], 'SIMULATED SITE'));
  root.append(notice('실제 고객에게 전송되지 않습니다', state.me.hosted ? '등록·수정·답변은 클라우드의 모의 게시판에 저장됩니다.' : '등록·수정·답변은 이 PC의 모의 게시판에만 저장됩니다. 기존 예제 답변은 가상의 서비스 안내입니다.'));
  if (isAdmin()) {
    const tools = append(el('div', 'toolbar'), button('모의 FAQ 준비', async () => {
      if (!await confirmAction('모의 FAQ를 준비할까요?', '기본 예제 FAQ를 수집하고 검색 지식으로 승인합니다. 일반 FAQ에는 자동 사용을 허용하며, 민감 범주는 수동 처리로 남깁니다. 실제 서비스 정책으로 사용하지 마세요.', '모의 자료 준비')) return;
      showResult('모의 자료 준비', await api('/demo/prepare', 'POST', {}));
    }, '', 'book'), button('장애 시험 설정', async () => {
      const s = await api('/settings'); const form = el('form');
      for (const [name,label] of [['offline','연결 끊김'],['auth','인증 실패'],['timeout_after_post','게시 성공 후 응답 유실']]) form.append(check(label,name,s.demo_faults?.[name]));
      form.append(submit('장애 상태 적용'));
      onSubmit(form, async () => { for (const name of ['offline','auth','timeout_after_post']) await api('/demo/fault','POST',{name,value:$(`[name=${name}]`,form).checked}); $('#modal').close(); toast('모의 장애 설정을 적용했습니다.'); });
      modal('모의 장애 시험','시험 후에는 체크를 해제하여 정상 상태로 복원하세요.',form);
    }, '', 'settings'));
    root.append(tools);
  }
  const grid = el('div','knowledge-grid'); root.append(grid);
  for (const row of rows) {
    const card=append(el('article','panel knowledge-card'),append(el('div','tag-row'),badge(row.answer?'posted':'review',row.answer?'답변 있음':'답변 대기'),el('span','category-label',category(row.category))),el('h2','',row.title),el('p','original-question',row.body),el('p','mini-note',`게시판 #${row.id} · 버전 ${row.version}`));
    if (row.answer) card.append(el('div','response-block',row.answer));
    card.append(append(el('div','actions'),button('같은 질문 새로 등록',()=>demoEditor({...row,id:null,answer:''}),'small'),button('문의 수정',()=>demoEditor(row),'small'),!row.answer?button('외부 담당자 답변',async()=>{
      const form=el('form');append(form,field('사이트에 직접 작성할 답변','answer','',{type:'textarea',required:true,rows:5}),submit('외부 답변 등록'));
      onSubmit(form,async values=>{await api(`/demo/${row.id}`,'PATCH',values);$('#modal').close();toast('외부 답변을 등록했습니다.');await renderRoute(true);});modal('다른 담당자의 답변','이후 수집이나 게시 시 이미 답변된 문의로 감지됩니다.',form);
    },'small'):null));grid.append(card);
  }
}
function demoEditor(row={}) {
  const form=el('form');append(form,field('문의 제목','title',row.title||'',{required:true,maxLength:200}),field('문의 내용','body',row.body||'',{type:'textarea',required:true,maxLength:12000,rows:5}),field('분류','category',row.category||'usage',{options:categoryNames}),submit(row.id?'문의 수정':'새 문의 등록'));
  onSubmit(form,async values=>{await api(row.id?`/demo/${row.id}`:'/demo',row.id?'PATCH':'POST',values);$('#modal').close();toast('모의 게시판에 저장했습니다. 게시판 수집으로 반영하세요.');await renderRoute(true);});
  modal(row.id?'모의 문의 수정':'새 모의 문의','자동 답변 시험은 승인 FAQ와 같은 질문을 제목과 내용에 입력하세요.',form);
}
function dataTable(headers, rows) {
  const wrap=el('div','table-wrap'),table=el('table'),head=el('thead'),tr=el('tr'),body=el('tbody');
  headers.forEach(x=>tr.append(el('th','',x)));head.append(tr);table.append(head,body);
  for(const row of rows){const tr=el('tr');for(const value of row){const td=el('td');td.append(value instanceof Node?value:document.createTextNode(String(value??'')));tr.append(td);}body.append(tr);}
  wrap.append(table);return wrap;
}
async function renderNotifications(root){const rows=await api('/notifications');root.replaceChildren(heading('알림 기록','새 문의 알림과 이메일 전송 상태를 확인하세요.',isAdmin()?[button('대기 알림 지금 보내기',async()=>{const r=await api('/notifications/process','POST',{});toast(`메일 ${r.sent}건 전송 · 실패 ${r.failed}건 · 건너뜀 ${r.skipped}건`);await renderRoute(true);},'','refresh')]:[],'NOTIFICATIONS'));root.append(notice('새 문의마다 알림이 기록됩니다','SMTP를 연결하면 접수 즉시 메일을 보내고, 실패한 알림은 다시 시도합니다. 이미 답변한 문의와 24시간이 지난 알림은 보내지 않습니다. 고객 원문은 메일에 포함하지 않습니다.'));root.append(rows.length?dataTable(['문의','이벤트','전송 상태','시도','등록 시각','오류'],rows.map(r=>[link(`#${r.question_id}`,`questions/${r.question_id}`),r.kind,badge(r.status),r.attempts,date(r.created_at),r.last_error||'—'])):empty('알림이 없습니다'));}
async function renderAudit(root){const rows=await api('/audit');root.replaceChildren(heading('감사 로그','설정·승인·게시 변경과 처리 결과를 확인하세요.',[],'ACTIVITY'));root.append(rows.length?dataTable(['시각','작업자','작업','대상','상세'],rows.map(r=>[date(r.created_at),r.actor,r.action,r.target,r.detail])):empty('아직 기록이 없습니다'));}
async function renderSettings(root, params) {
  if (!isAdmin()) { root.replaceChildren(empty('관리자만 사용할 수 있습니다')); return; }
  const s=await api('/settings');state.settingsTab=params.get('tab')||'general';
  if (s.hosted && state.settingsTab === 'backup') state.settingsTab = 'general';
  root.replaceChildren(heading(location.pathname === '/admin' ? '관리자 설정' : '운영 설정','연결, 자동 답변, 알림과 데이터를 관리하세요.',[],'CONFIGURATION'));
  const tabs=el('div','tabs');for(const [id,label] of [['general','연결 · AI'],['automation','자동 답변'],['email','이메일'],['users','계정'],['backup','백업 · 복구']]) {
    if (s.hosted && id === 'backup') continue;
    tabs.append(link(label,`settings?tab=${id}`,`tab${state.settingsTab===id?' active':''}`));
  }
  root.append(tabs);
  if(state.settingsTab==='general'){
    const section=panel('연결 및 실행 환경','MORU 고객센터 접수와 외부 쇼핑몰 승인 설정을 확인하세요.');const form=el('form','panel-body');
    append(form,notice('MORU 고객센터 접수 중', '고객 문의는 문의함으로 들어옵니다. 카페24 OAuth 설정은 사이트 연동에서 확인하세요.'),field('메인 주소','main_url',s.main_url,{readOnly:true}),field('Q&A 주소','qna_url',s.qna_url,{readOnly:true}),field('수집 주기 (초)','poll_seconds',s.poll_seconds,{type:'number',min:300,max:86400,step:300,required:true,readOnly:s.hosted,hint:s.hosted ? 'Vercel 예약 작업이 하루 한 번(한국 시간 오전 9시대) 실행됩니다.' : '기본값 14,400초(약 4시간). 브라우저를 닫아도 서버 프로그램이 실행 중이면 계속 확인합니다.'}),el('p','mini-note',`${s.hosted ? '저장소' : '데이터 폴더'}: ${s.data_dir}`),append(el('div','actions'),s.hosted ? null : submit('수집 설정 저장'),button('연결 시험',async()=>showResult('연결 시험',await api('/connection/test','POST',{})),'')));
    onSubmit(form,async v=>{await api('/settings','POST',{poll_seconds:Number(v.poll_seconds)});toast('수집 설정을 저장했습니다.');});section.append(form);root.append(section);
    const ai=panel('OpenAI 연결',s.api_configured?'연결됨 · 승인 지식 검색과 검토용 초안에 유료 API를 사용합니다.':'연결 필요 · AI 초안과 질문 유형별 평가를 쓰려면 키가 필요합니다.');const af=el('form','panel-body');
    append(af,s.api_configured?notice('OpenAI로 근거 초안을 만듭니다','승인 지식을 임베딩으로 검색하고, 검색된 근거만 인용해 검토용 초안을 만듭니다. 게시는 항상 담당자가 확인합니다.','success'):notice('AI 연결이 필요합니다','문의데스크는 OpenAI 키를 기반으로 동작합니다. 키가 없으면 정확히 일치하는 FAQ 외에는 초안을 만들 수 없습니다.','warning'),field('OpenAI API 키','api_key','',{type:'password',autocomplete:'off',placeholder:s.api_configured?'변경할 때만 입력':'sk-로 시작하는 키 입력',hint:'암호화해 저장하며 저장된 키는 화면에 표시하지 않습니다.'}),field('월 AI 추정 예산 (원)','budget_krw',s.budget_krw,{type:'number',min:1,max:1000000,required:true}),el('p','mini-note',`이번 달 추정 사용액 ${money(s.usage?.estimated_krw)} / ${money(s.usage?.budget_krw)} · 보수적 단가 기준이며 실제 청구액과 다를 수 있습니다.`),append(el('div','actions'),submit('AI 설정 저장'),button('저장한 키 삭제',async()=>{if(!await confirmAction('OpenAI 키를 삭제할까요?','삭제하면 AI 초안과 질문 유형별 평가를 사용할 수 없습니다.','삭제'))return;await api('/settings','POST',{clear_api_key:true});toast('OpenAI 키를 삭제했습니다.');await renderRoute(true);},'danger')));
    onSubmit(af,async v=>{await api('/settings','POST',{api_key:v.api_key,budget_krw:Number(v.budget_krw)});toast('AI 설정을 저장했습니다.');await renderRoute(true);});ai.append(af);root.append(ai);
  }else if(state.settingsTab==='automation'){
    root.append(customerAutomationPanel(s), qualityEvaluationPanel(s));
    const rules=s.reply_rules||{};const lines=value=>(Array.isArray(value)?value:[]).join('\n');const parseLines=value=>String(value||'').split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
    const rulesPanel=panel('답변 규칙',`현재 규칙 버전 ${s.rules_version||0}`);const rulesForm=el('form','panel-body');
    append(rulesForm,notice('규칙이 없으면 자동 답변을 켤 수 없습니다','규칙을 바꾸면 기존 평가와 자동 모드가 해제되고, 저장된 초안은 다시 검토해야 합니다.'),field('말투','tone',rules.tone||'',{required:true,maxLength:500,placeholder:'예: 정중한 한국어 존댓말'}),field('예외 처리 기준','exception_policy',rules.exception_policy||'',{type:'textarea',required:true,maxLength:500,rows:3,placeholder:'예: 판단이 애매하면 자동 발송하지 않고 담당자에게 전달'}),field('금지 표현','forbidden_phrases',lines(rules.forbidden_phrases),{type:'textarea',rows:3,maxLength:5000,hint:'한 줄에 하나씩 입력합니다.'}),field('반드시 포함할 안내','required_phrases',lines(rules.required_phrases),{type:'textarea',rows:3,maxLength:5000,hint:'모든 답변에 꼭 들어가야 할 문구만 한 줄에 하나씩 입력합니다.'}),field('자동 답변 금지 주제','blocked_topics',lines(rules.blocked_topics),{type:'textarea',rows:3,maxLength:5000,placeholder:'환불\n결제\n개인정보',hint:'문의에 해당 문구가 있으면 담당자 검토로 보냅니다.'}),submit('답변 규칙 저장'));
    onSubmit(rulesForm,async v=>{await api('/settings','POST',{reply_rules:{tone:v.tone,exception_policy:v.exception_policy,forbidden_phrases:parseLines(v.forbidden_phrases),required_phrases:parseLines(v.required_phrases),blocked_topics:parseLines(v.blocked_topics)}});toast('답변 규칙을 저장했습니다. 자동 답변 평가는 다시 실행해야 합니다.');await renderRoute(true);});rulesPanel.append(rulesForm);root.append(rulesPanel);
    const p=panel('내부 시험 자동 답변','모의 평가를 통과한 뒤 켤 수 있습니다.');const body=el('div','panel-body');
    append(body,notice('승인 FAQ와 정확히 일치하고 현재 규칙을 통과한 문의만 자동 게시합니다','개별 판단·근거 없음·상충·만료·과거 문의·금지 주제는 담당자가 처리합니다. 내장 합성 평가는 실제 서비스 품질 검증을 대신하지 않습니다.'),statusLine('답변 규칙',s.rules_version?`버전 ${s.rules_version}`:'미설정',''),statusLine('자동 모드',s.auto_enabled?'켜짐':'꺼짐'),statusLine('모의 평가',s.evaluation_passed?'통과':'미통과'),append(el('div','actions'),button('내장 100건 평가',async()=>{const result=await api('/evaluate','POST',{});await renderRoute(true);showResult('합성 문의 평가 결과',result);},'', 'shield'),button('게시 없이 판단 시험',async()=>showResult('자동 판단 시험',await api('/automation/run','POST',{dry_run:true})),'')));
    const form=el('form');const autoCheck=check('조건을 충족한 새 문의에 자동 답변 게시','auto_enabled',s.auto_enabled);if(!s.rules_version)$('[name=auto_enabled]',autoCheck).disabled=true;form.append(autoCheck);for(const [key,label]of Object.entries({usage:'서비스 이용',hours:'이용 시간',policy:'운영 정책'}))form.append(check(label,key,(s.allowed_categories||[]).includes(key)));form.append(submit('자동화 설정 적용'));
    onSubmit(form,async()=>{await api('/settings','POST',{auto_enabled:$('[name=auto_enabled]',form).checked,allowed_categories:['usage','hours','policy'].filter(k=>$(`[name=${k}]`,form).checked)});toast('자동화 설정을 적용했습니다.');await renderRoute(true);});body.append(form,button('지금 자동 처리',async()=>{const r=await api('/automation/run','POST',{dry_run:false});showResult('자동 처리 결과',r);},'primary'));p.append(body);root.append(p);
    if(s.evaluation){const details={...s.evaluation};delete details.cases;root.append(resultBlock('최근 평가',details));}
  }else if(state.settingsTab==='email'){
    const p=panel('새 문의 메일 알림','고객 문의가 담당자 검토로 접수되면 바로 메일을 보냅니다. 문의 번호·분류·바로 가기 링크만 담고 고객 원문은 넣지 않습니다.');const form=el('form','panel-body');form.append(notice(s.smtp_configured?'메일 알림 켜짐':'메일 알림 꺼짐',s.smtp_configured?'자동 게시되지 않은 새 문의마다 수신자에게 메일을 보냅니다. 실패하면 1·5·15분 간격으로 다시 시도합니다.':'SMTP 서버와 수신 이메일을 저장하면 알림이 켜집니다. Gmail은 2단계 인증 후 발급한 앱 비밀번호와 smtp.gmail.com, 포트 587을 사용합니다.',s.smtp_configured?'success':''));
    for(const [name,label,type,value]of [['smtp_host','SMTP 서버','text',s.smtp_host],['smtp_port','포트 (STARTTLS 587 / SSL 465)','number',s.smtp_port||587],['smtp_user','SMTP 사용자','text',s.smtp_user],['smtp_password','SMTP 비밀번호 (변경 시 입력)','password',''],['smtp_from','발신 이메일','email',s.smtp_from],['smtp_to','수신 이메일 (쉼표로 최대 5명)','text',s.smtp_to],['smtp_app_url','메일 속 바로 가기 주소','url',s.smtp_app_url||location.origin]])form.append(field(label,name,value,{type,autocomplete:type==='password'?'off':undefined}));
    append(form,append(el('div','actions'),submit('이메일 설정 저장'),button('시험 메일 보내기',async()=>{showResult('시험 메일',await api('/notifications/test','POST',{}));},'')));onSubmit(form,async v=>{await api('/settings','POST',{...v,smtp_port:Number(v.smtp_port),smtp_tls:true});toast('이메일 설정을 저장했습니다.');});p.append(form);root.append(p);
  }else if(state.settingsTab==='users'){
    const users=await api('/users');root.append(notice('활성 계정 최대 5명','관리자는 설정·지식 승인·백업을 관리하고 CS 담당자는 문의를 처리합니다.'));
    root.append(dataTable(['아이디','권한','상태','관리'],users.map(u=>[u.username,u.role==='admin'?'관리자':'CS',u.active?'활성':'비활성',u.id===state.me.user.id?'현재 계정':button(u.active?'비활성화':'활성화',async()=>{await api(`/users/${u.id}`,'PATCH',{active:!u.active});await renderRoute(true);},'small')])));
    const p=panel('계정 추가'),form=el('form','panel-body');append(form,field('아이디','username','',{required:true,minLength:2,maxLength:40}),field('비밀번호','password','',{type:'password',required:true,minLength:10,maxLength:128,autocomplete:'new-password'}),field('권한','role','cs',{options:{cs:'CS 담당자',admin:'관리자'}}),submit('계정 생성'));onSubmit(form,async v=>{await api('/users','POST',v);toast('계정을 생성했습니다.');await renderRoute(true);});p.append(form);root.append(p);
  }else if(state.settingsTab==='backup'){
    const rows=await api('/backups');root.append(notice('암호화 백업 · 이 PC의 Windows 사용자에 연결','복구 전에 현재 데이터를 자동 백업합니다. 현재 계정·누적 사용량·삭제 기록을 보존하고 모든 세션과 자동 모드를 중단합니다. 마스터 키를 잃으면 백업을 복호화할 수 없습니다.'));
    root.append(button('지금 백업 만들기',async()=>{const r=await api('/backup','POST',{});toast(`백업 완료: ${r.filename}`);await renderRoute(true);},'primary','file'));
    root.append(rows.length?dataTable(['백업 파일','생성 시각','크기','복구'],rows.map(r=>[r.filename,date(r.created_at),`${Math.ceil(r.size/1024)} KB`,button('복구',async()=>{if(!await confirmAction('이 백업으로 복구할까요?','현재 데이터를 먼저 백업한 후 선택한 시점으로 복구합니다. 다시 로그인해야 합니다.','복구'))return;await api('/restore','POST',{filename:r.filename});state.me=await api('/me');showAuth();toast('복구 완료. 다시 로그인하세요.');},'small')])):empty('아직 백업이 없습니다'));
  }
}
async function renderHostedConnection(root, params) {
  if (!isAdmin()) {
    root.replaceChildren(empty('관리자만 사이트를 연결할 수 있습니다'));
    return;
  }
  if (params.has('cafe24')) {
    await renderCafe24(root, params.get('cafe24'));
    return;
  }
  root.classList.add('connect-page');
  const cafe24 = link('카페24 OAuth 연동', 'connect?cafe24=setup', 'button');
  root.replaceChildren(connectionHero('사이트 연동', 'MORU 접수와 카페24 게시판 연결을 관리하세요.', 'MORU 운영 중', cafe24));
  const customer = el('a', 'button primary', 'MORU 고객센터 열기');
  customer.href = '/shop';
  root.append(append(panel('MORU 고객센터', '고객이 남긴 문의는 문의함으로 들어오며, 답변은 고객의 확인 링크에서 제공됩니다.'),
    append(el('div', 'panel-body actions'), customer, link('고객 접수 보기', 'questions?status=customer', 'button'))));
}

async function installMoruFaq() {
  const {added} = await api('/knowledge/moru-candidates', 'POST', {});
  toast(added ? `MORU 패치 FAQ ${added}개를 등록했습니다.` : '현재 패치 FAQ가 이미 적용되어 있습니다.');
  await renderRoute(true);
}

async function renderRoute(force=false) {
  if(!state.me?.user)return;
  const route=location.hash.slice(1)||(location.pathname === '/admin' ? 'settings' : 'dashboard');
  if(!force&&state.dirty&&!await confirmAction('저장하지 않은 내용','현재 편집 내용을 저장하지 않고 이동할까요?','이동')){history.replaceState(null,'',`#${state.route||'dashboard'}`);return;}
  state.dirty=false;state.route=route;const [path,query='']=route.split('?');const [page,id]=path.split('/');state.page=page;
  const label=pages.find(p=>p[0]===page)?.[1]||'대시보드';$('#page-label').textContent=label;
  document.querySelectorAll('.nav-item').forEach(n=>n.classList.toggle('active',n.dataset.page===page));
  const root=el('div','page-view');$('#content').replaceChildren(root);root.append(el('p','mini-note','내용을 불러오는 중입니다…'));
  try{const params=new URLSearchParams(query);if(page==='connect')await renderHostedConnection(root,params);else if(page==='questions')await renderQuestions(root,params,id);else if(page==='knowledge')await renderKnowledge(root);else if(page==='demo')await renderDemo(root);else if(page==='settings')await renderSettings(root,params);else if(page==='notifications')await renderNotifications(root);else if(page==='audit')await renderAudit(root);else await renderDashboard(root);}catch(error){root.replaceChildren(notice('내용을 불러오지 못했습니다',error.message,'warning'),button('다시 시도',()=>renderRoute(true)));}
}
$('#logout').addEventListener('click',async()=>{try{await api('/logout','POST',{});state.me=await api('/me');state.dirty=false;
  if (location.pathname === '/admin') { location.replace('/?next=admin'); return; }
  showAuth();}catch(error){toast(error.message,true);}});
window.addEventListener('hashchange',()=>renderRoute());
window.addEventListener('beforeunload',event=>{if(state.dirty){event.preventDefault();event.returnValue='';}});
setInterval(()=>{if(state.me?.user&&state.page==='dashboard'&&!state.dirty&&!$('#modal').open&&document.visibilityState==='visible')renderRoute(true);},15000);
(async()=>{try{state.me=await api('/me');if(state.me.user){showShell();await renderRoute(true);}else showAuth();}catch(error){$('#auth').hidden=false;$('#auth').replaceChildren(notice('서버 연결 실패',error.message,'warning'));}})();
