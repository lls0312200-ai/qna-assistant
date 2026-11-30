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
  const metrics = metricsPanel(data.metrics);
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
    statusLine('AI 초안', data.ai_mode === 'openai' ? 'OpenAI 연결됨' : 'AI 연결 필요', data.ai_mode === 'openai' ? 'good' : 'warn'),
    statusLine('승인 지식', `${data.knowledge_active}개`),
    statusLine('유형별 정확도', qualityLabel(data.quality), data.quality?.stale ? 'warn' : ''), customer,
    isAdmin() ? link('운영 설정', 'settings', 'dashboard-panel-link') : null));
  root.replaceChildren(hero, stats, metrics, append(el('div', 'dashboard-grid'), recent, settings));
}

function elapsed(minutes) {
  if (minutes === null || minutes === undefined) return '기록 없음';
  if (minutes < 1) return '1분 미만';
  if (minutes < 60) return `${Math.round(minutes)}분`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}시간 ${Math.round(minutes % 60)}분`;
  return `${Math.floor(hours / 24)}일 ${hours % 24}시간`;
}

function metricsPanel(metrics) {
  const m = metrics || {total: 0, answered: 0, automatic: 0, grounded: 0, knowledge_from_replies: 0, average_minutes: null};
  const percent = (part, whole) => whole ? `${Math.round(part / whole * 100)}%` : '–';
  const tiles = el('div', 'metric-tiles');
  for (const [label, value, detail] of [
    ['답변 완료율', percent(m.answered, m.total), `전체 ${m.total}건 중 ${m.answered}건 게시`],
    ['평균 첫 답변 시간', elapsed(m.average_minutes), '접수부터 답변 게시까지'],
    ['근거 연결 답변', percent(m.grounded, m.answered), `승인 지식을 근거로 남긴 답변 ${m.grounded}건`],
    ['FAQ 자동 답변', `${m.automatic}건`, `답변에서 만든 지식 후보 ${m.knowledge_from_replies}건`],
  ]) {
    tiles.append(append(el('div', 'metric-tile'), el('span', '', label), el('strong', '', value), el('small', '', detail)));
  }
  return append(panel('운영 지표', 'MORU 고객 문의 기준 · 게시 시각은 답변 확정 시점입니다.'), tiles);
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
      const box = $('input', choice);
      box.addEventListener('change', event => {
        if (event.target.checked) selected.add(row.id);
        else selected.delete(row.id);
        state.dirty = true;
      });
      const useAnswer = button('이 답변으로 초안 쓰기', async () => {
        const draft = $('[name=draft]');
        if (!draft) return;
        if (draft.value.trim() && draft.value.trim() !== row.answer.trim()
          && !await confirmAction('초안을 바꿀까요?', '작성 중인 초안을 이 근거의 답변으로 바꿉니다.', '바꾸기')) return;
        draft.value = row.answer;
        box.checked = true;
        selected.add(row.id);
        state.dirty = true;
        draft.focus();
        toast('근거 답변을 초안에 넣었습니다. 조건을 확인한 뒤 저장하세요.');
      }, 'small subtle', 'file');
      source.append(append(el('div', 'source-actions'), choice, useAnswer));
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

function qualityLabel(quality) {
  if (!quality || !quality.status) return '평가 전';
  if (quality.status === 'running') return '평가 진행 중';
  const value = quality.accuracy === null || quality.accuracy === undefined ? '–' : `${quality.accuracy}%`;
  return quality.stale ? `${value} · 다시 평가 필요` : value;
}

const qualityCriteria = {
  exact: 'FAQ 질문과 같은 문장 → 그 FAQ 답변을 그대로 적용',
  paraphrase: '표현만 다른 질문 → AI가 정답 FAQ를 근거로 인용',
  no_evidence: 'FAQ에 없는 질문 → 답하지 않고 보류하거나 담당자 판단 요청',
  other_mode: '칼바람·아레나 등 → 협곡 기준 답을 단정하지 않음',
};
const qualityOutcome = {exact: '정확 일치', answer: '초안 작성', operator: '담당자 판단 요청', hold: '보류', error: '오류'};

function qualityEvaluationPanel(settings) {
  const state = settings.quality_evaluation || {status: 'none'};
  const summary = state.summary;
  const body = el('div', 'panel-body');
  body.append(el('p', '', '실제 OpenAI 연결로 문의 유형 네 가지를 평가합니다. 초안 저장이나 고객 게시는 하지 않으며, AI 호출은 약 40회로 월 AI 예산 안에서 실행됩니다.'));
  const criteria = el('ul', 'quality-criteria');
  for (const [kind, text] of Object.entries(qualityCriteria)) {
    const total = summary?.by_type?.[kind]?.total;
    criteria.append(el('li', '', `${({exact: '같은 질문', paraphrase: '말만 바꾼 질문', no_evidence: '근거 없는 질문', other_mode: '다른 모드 문의'})[kind]}${total ? ` (${total}건)` : ''} · ${text}`));
  }
  body.append(criteria);
  if (!settings.api_configured) body.append(notice('AI 연결이 필요합니다', '운영 설정 → 연결 · AI에서 OpenAI 연결을 확인한 뒤 평가할 수 있습니다.', 'warning'));
  if (state.stale) body.append(notice('지식·규칙·모델이 바뀌었습니다', '지난 결과는 현재 설정과 다를 수 있습니다. 다시 평가해 주세요.', 'warning'));
  if (summary) {
    const ready = summary.recommendation === 'exact_ready';
    body.append(notice(ready ? '정확 일치 자동 게시 조건을 충족했습니다' : '자동 게시는 보류를 권장합니다',
      ready ? '같은 질문은 모두 정확히 처리했고, 근거 없는 질문과 다른 모드 문의에서 단정한 답변이 없었습니다.'
        : '같은 질문 오답, 근거 없는 질문·다른 모드 문의의 단정 답변, 또는 오류가 있었습니다. 아래 사례를 확인하세요.', ready ? 'success' : 'warning'));
    body.append(dataTable(['유형', '사례', '통과', '보류', '담당자 판단', '오답', '정확도'],
      Object.entries(summary.by_type).map(([kind, row]) => [row.label, row.total, row.passed, row.held, row.operator,
        row.wrong + row.errors, row.accuracy === null ? '–' : `${row.accuracy}%`])));
    body.append(el('p', 'mini-note', `전체 ${summary.total}건 중 ${summary.passed}건 통과 (${summary.accuracy}%) · ${date(state.finished_at)} · 모델 ${state.model || '–'} · 규칙 버전 ${state.rules_version}`));
    const failed = (state.results || []).filter(row => !row.passed);
    if (failed.length) {
      const details = append(el('details', 'quality-failures'), el('summary', '', `확인할 사례 ${failed.length}건`));
      for (const row of failed) {
        details.append(append(el('div', 'quality-case'),
          el('strong', '', `${row.id} · ${qualityOutcome[row.outcome] || row.outcome}`),
          el('p', '', row.question || ''),
          el('small', '', [row.expected && `정답 근거 ${row.expected}`, row.cited?.length && `인용 ${row.cited.join(', ')}`, row.note].filter(Boolean).join(' · '))));
      }
      body.append(details);
    }
  } else if (state.status === 'running') {
    body.append(notice('평가가 중간에 멈췄습니다', `${state.done}/${state.total}건까지 진행했습니다. 이어서 실행할 수 있습니다.`, 'warning'));
  }
  const progress = el('p', 'inline-result');
  const run = async restart => {
    let result = await api('/quality-evaluation', 'POST', {restart});
    while (result.status === 'running') {
      progress.textContent = `평가 중 · ${result.done}/${result.total}건`;
      result = await api('/quality-evaluation', 'POST', {});
    }
    toast(`평가를 마쳤습니다. 전체 정확도 ${result.summary.accuracy}%`);
    await renderRoute(true);
  };
  const actions = append(el('div', 'actions'),
    button(summary ? '다시 평가' : '평가 실행', () => run(true), 'primary', 'shield'),
    state.status === 'running' ? button('이어서 실행', () => run(false)) : null);
  if (!settings.api_configured) actions.querySelectorAll('button').forEach(node => { node.disabled = true; });
  body.append(actions, progress);
  return append(panel('질문 유형별 정확도 평가', 'MORU 26.23 FAQ 기준 합성 사례 · 실제 고객 문의를 쓰지 않습니다.'), body);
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
