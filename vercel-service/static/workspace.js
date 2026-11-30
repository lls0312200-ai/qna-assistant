'use strict';

const inboxStates = [['', '전체'], ['review', '검토 대기'], ['draft', '초안'],
  ['confirm', '게시 확인 필요'], ['posted', '완료']];

function inboxLink({status = '', q = '', channel = 'customer', id = ''} = {}) {
  const params = new URLSearchParams({channel});
  if (status) params.set('status', status);
  if (q) params.set('q', q);
  return `questions${id ? '/' + id : ''}?${params}`;
}

async function renderDashboard(root) {
  const data = await api('/dashboard');
  if (root !== $('#content').firstElementChild) return;
  root.classList.add('dashboard-page');
  const hero = append(el('header', 'dashboard-hero'),
    append(el('div', 'dashboard-hero-copy'), el('h1', '', '문의 운영'),
      el('p', '', 'MORU 고객센터로 접수된 문의를 확인하고 답변하세요.')),
    append(el('div', 'dashboard-actions'), link('문의함 열기', inboxLink(), 'button primary')));
  const stats = el('div', 'stats');
  for (const [key, label, image, tone] of [
    ['review', '검토 대기', 'inbox', 'violet'], ['draft', '답변 초안', 'file', ''],
    ['posted', '답변 완료', 'check', 'green'], ['confirm', '게시 확인 필요', 'clock', 'orange'],
  ]) {
    const card = link('', inboxLink({status: key}), `stat ${tone}`);
    stats.append(append(card, append(el('div', 'stat-label'), el('span', '', label), icon(image)),
      append(el('div', 'stat-value', Number(data.counts[key] || 0).toLocaleString('ko-KR')), el('small', '', '건'))));
  }
  const recent = panel('최근 고객 문의', '', link('전체 문의', inboxLink()));
  if (!data.questions.length) recent.append(empty('접수된 고객 문의가 없습니다', '새 문의가 들어오면 여기에 표시됩니다.'));
  for (const q of data.questions) {
    const row = link('', inboxLink({id: q.id}), 'question-row');
    recent.append(append(row, append(el('div', 'question-row-main'), el('h3', '', q.title),
      append(el('p'), el('span', '', category(q.category)), el('span', '', date(q.created_at, true)))), badge(q.status)));
  }
  const customer = el('a', 'dashboard-panel-link', 'MORU 고객센터 열기');
  customer.href = '/shop';
  const settings = append(panel('운영 상태'), append(el('div', 'panel-body'),
    statusLine('고객센터', '접수 중', 'good'),
    statusLine('고객 자동 답변', data.customer_auto_enabled ? '켜짐' : '담당자 검토 후 게시'),
    statusLine('초안 작성', data.ai_mode === 'openai' ? 'OpenAI 연결됨' : '승인 FAQ 및 직접 작성'),
    statusLine('승인 지식', `${data.knowledge_active}개`), customer,
    isAdmin() ? link('운영 설정', 'settings', 'dashboard-panel-link') : null));
  root.replaceChildren(hero, stats, append(el('div', 'dashboard-grid'), recent, settings));
}

async function renderQuestions(root, params, selectedId) {
  const channel = params.get('channel') === 'test' ? 'test' : 'customer';
  const status = params.get('status') || '';
  const q = params.get('q') || '';
  const filters = {channel, status, q};
  const query = new URLSearchParams({channel, status, search: q});
  const rows = await api('/questions?' + query);
  if (root !== $('#content').firstElementChild) return;
  const sources = append(el('div', 'tabs'),
    link('고객 문의', inboxLink(), `tab${channel === 'customer' ? ' active' : ''}`),
    link('내부 시험', inboxLink({channel: 'test'}), `tab${channel === 'test' ? ' active' : ''}`));
  const statuses = el('div', 'tabs');
  for (const [key, label] of inboxStates) {
    statuses.append(link(label, inboxLink({...filters, status: key}), `tab${status === key ? ' active' : ''}`));
  }
  const search = el('form', 'search-box');
  const input = el('input');
  input.type = 'search';
  input.value = q;
  input.maxLength = 200;
  input.placeholder = '제목 또는 문의 내용 검색';
  input.setAttribute('aria-label', '문의 검색');
  append(search, icon('search', 16), input, submit('검색', 'small'));
  search.addEventListener('submit', event => {
    event.preventDefault();
    location.hash = inboxLink({...filters, q: input.value.trim()});
  });
  root.replaceChildren(heading('문의함', '문의 내용과 근거를 확인하고 답변을 게시하세요.',
    channel === 'test' ? [button('시험 게시판 수집', syncAndRefresh, '', 'refresh')] : []),
    sources, append(el('div', 'toolbar inquiry-toolbar'), statuses, search));

  const list = panel('문의 목록', `${rows.length}건`);
  const listBody = el('div', 'inquiry-list');
  const id = selectedId || rows[0]?.id;
  for (const row of rows) {
    const item = link('', inboxLink({...filters, id: row.id}),
      `inquiry-item${String(row.id) === String(id) ? ' selected' : ''}`);
    listBody.append(append(item, badge(row.status), el('span', 'category-label', category(row.category)),
      el('h3', '', row.title), el('p', '', date(row.created_at, true))));
  }
  list.append(rows.length ? listBody : empty('표시할 문의가 없습니다', '검색어나 상태를 바꿔 보세요.'));
  const layout = append(el('div', 'inquiry-layout'), list);
  root.append(layout);
  if (!id) return;

  const item = await api('/questions/' + id);
  if (root !== $('#content').firstElementChild) return;
  const detail = panel(item.title, `#${item.id} · ${date(item.created_at)}`);
  const body = append(el('div', 'detail-body'),
    append(el('div', 'tag-row'), badge(item.status), el('span', 'category-label', category(item.category))),
    el('div', 'original-question', item.body));
  if (item.decision_reason) body.append(notice('처리 상태', item.decision_reason));
  const completed = ['posted', 'external'].includes(item.status);
  const confirming = ['sending', 'confirm'].includes(item.status);
  const evidence = panel(completed ? '게시 당시 근거' : '답변 근거',
    completed ? '게시할 때 저장한 내용과 버전입니다.' : '답변에 사용한 자료를 선택해 저장하세요.');
  evidence.classList.add('evidence-panel');
  const records = new Map((completed ? item.sources : [...item.sources, ...(item.matches || [])]).map(row => [row.id, row]));
  const selected = new Set(item.sources.filter(row => records.get(row.id)?.version === row.version).map(row => row.id));
  for (const row of records.values()) {
    const source = el('div', 'source-card');
    append(source, el('h3', '', row.question), el('p', '', row.answer),
      el('div', 'source-origin', `${row.source || '승인 지식'} · 버전 ${row.version}`));
    if (!completed && !confirming) {
      const choice = check('답변 근거로 사용', String(row.id), selected.has(row.id));
      $('input', choice).addEventListener('change', event => {
        if (event.target.checked) selected.add(row.id);
        else selected.delete(row.id);
        state.dirty = true;
      });
      source.append(choice);
    }
    evidence.append(source);
  }
  if (!records.size) evidence.append(empty(completed ? '저장된 근거가 없습니다' : '일치하는 승인 지식이 없습니다', item.search_error || ''));
  if (completed) {
    append(body, el('h3', '', '게시된 답변'), el('div', 'response-block', item.final_answer),
      el('p', 'mini-note', item.human_confirmed ? '담당자 검토 후 게시' : '게시 내역'));
  } else if (confirming) {
    body.append(button('게시 결과 확인', async () => {
      await api(`/questions/${id}/reconcile`, 'POST', {});
      await renderRoute(true);
    }, 'primary'));
  } else {
    body.append(replyEditor(item, selected, records));
  }
  if (isAdmin()) body.append(button('문의 삭제', async () => {
    if (!await confirmAction('문의를 삭제할까요?', '문의 원문과 확인 링크의 답변이 삭제됩니다.', '삭제')) return;
    await api('/questions/' + id, 'DELETE');
    state.dirty = false;
    location.hash = inboxLink(filters);
  }, 'danger small'));
  detail.append(body);
  layout.append(detail, evidence);
}

function replyEditor(item, selected, records) {
  const form = el('form');
  form.addEventListener('submit', event => event.preventDefault());
  const editVersion = {expected_version: item.version, expected_revision: item.draft_revision};
  const save = async (generate = false) => {
    const draft = $('[name=draft]', form).value.trim();
    if (!generate && !draft) throw new Error('답변 초안을 입력해 주세요.');
    const references = [...selected].map(id => ({id, version: records.get(id).version}));
    const result = await api(`/questions/${item.id}/draft`, 'POST', {
      ...editVersion, draft, references, generate,
      conclusion: $('[name=conclusion]', form).value, reason: $('[name=reason]', form).value,
    });
    editVersion.expected_revision = result.draft_revision;
    state.dirty = false;
    return result;
  };
  const prepare = button('승인 지식으로 초안 만들기', async () => {
    if ((state.dirty || item.draft) && !await confirmAction('새 초안을 만들까요?', '현재 답변 내용을 새 초안으로 바꿉니다.', '초안 만들기')) return;
    await api(`/questions/${item.id}/draft`, 'POST', {...editVersion, from_knowledge: true});
    state.dirty = false;
    await renderRoute(true);
  }, '', 'spark');
  const saveButton = button('초안 저장', async () => {
    await save();
    toast('초안을 저장했습니다.');
    await renderRoute(true);
  });
  const approved = check('답변과 적용 조건을 확인했습니다.', 'approved');
  const candidate = check('답변을 지식 승인 후보로 저장', 'candidate');
  const post = button(item.customer_received ? '고객에게 답변 게시' : '시험 답변 게시', async () => {
    if (!$('[name=approved]', form).checked) throw new Error('답변 검토 확인란을 선택해 주세요.');
    if (!await confirmAction('답변을 게시할까요?', item.customer_received
      ? '게시하면 고객이 문의 확인 링크에서 답변을 읽을 수 있습니다.' : '내부 시험 게시판에 답변이 표시됩니다.', '게시')) return;
    const saved = await save();
    await api(`/questions/${item.id}/post`, 'POST', {
      expected_revision: saved.draft_revision, knowledge_candidate: $('[name=candidate]', form).checked,
    });
    await renderRoute(true);
  }, 'primary', 'check');
  const refine = append(el('details', 'draft-refine'), el('summary', '', '결론과 이유로 초안 작성'),
    field('답변 결론', 'conclusion', item.conclusion, {dirty: true, maxLength: 3000}),
    field('답변 이유', 'reason', item.reason, {type: 'textarea', dirty: true, rows: 3, maxLength: 5000}),
    button('문장 다듬기', async () => { await save(true); await renderRoute(true); }));
  return append(form, field('답변 초안', 'draft', item.draft, {type: 'textarea', dirty: true, rows: 8, maxLength: 20000}),
    append(el('div', 'editor-actions'), prepare, saveButton),
    refine, append(el('div', 'approval-zone'), approved, candidate, post));
}

function customerAutomationPanel(settings) {
  const form = el('form', 'panel-body');
  append(form, el('p', '', '자동 사용을 허용한 FAQ와 정확히 일치하는 문의에 승인된 답변을 게시합니다. 다른 패치나 게임 모드의 문의는 담당자가 검토합니다.'),
    check('MORU 고객센터 자동 답변 켜기', 'customer_auto_enabled', settings.customer_auto_enabled),
    submit('설정 저장'));
  onSubmit(form, async () => {
    await api('/settings', 'POST', {customer_auto_enabled: $('[name=customer_auto_enabled]', form).checked});
    toast('MORU 자동 답변 설정을 저장했습니다.');
    await renderRoute(true);
  });
  return append(panel('MORU 고객센터 자동 답변'), form);
}
