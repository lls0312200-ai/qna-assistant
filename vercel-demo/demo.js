'use strict';

// This adapter is loaded only by the static demo build.
(() => {
  const storageKey = 'qna-browser-demo-v1';
  const seed = window.QNA_DEMO_SEED;
  const nativeFetch = window.fetch.bind(window);
  const now = () => new Date().toISOString();
  const normalize = value => String(value || '').normalize('NFKC').replace(/[^\p{L}\p{N}]/gu, '').toLowerCase();
  let memory;
  let persistent = true;

  function knowledgeRecord(faq, id) {
    return {
      id, seed_faq_id: faq.id, question: faq.question, answer: faq.answer, category: faq.category,
      conditions: faq.conditions, status: 'active', auto_allowed: faq.auto_ok === 'Y',
      source: `MORU 공개 FAQ · ${faq.id}`, reference_url: faq.source_url, version: 1,
      valid_until: new Date(Date.now() + 90 * 86400000).toISOString(),
    };
  }

  function seededQuestion(item, id, age = 0) {
    return {
      id, external_id: `shop-${id}`, source_id: item.id || null, title: item.question,
      body: item.question, category: item.category, author: '체험고객',
      status: 'review', version: 1, draft_revision: 0, draft: '', conclusion: '', reason: '',
      created_at: new Date(Date.now() - age * 3600000).toISOString(), updated_at: now(),
      source_url: `/shop/?question=shop-${id}`, sources: [], baseline: false,
    };
  }

  function initialData() {
    const knowledge = seed.faqs.map((faq, index) => knowledgeRecord(faq, index + 1));
    const faq = id => seed.faqs.find(row => row.id === id);
    const inputs = [
      { question: faq('K003').question, category: '배송' },
      { question: '반품하려고 합니다. 환불 금액과 반품 절차를 알려주세요.', category: '환불' },
      { question: '제주도 추가 배송비가 5,000원이라고 들었는데 맞나요?', category: '배송' },
      { question: faq('K001').question, category: '배송' },
      ...seed.questions,
    ];
    const questions = inputs.map((item, index) => seededQuestion(item, index + 1, index));
    Object.assign(questions[0], {
      status: 'draft', conclusion: faq('K003').answer, draft: faq('K003').answer,
      reason: 'MORU 공개 배송 FAQ를 참고했습니다.',
      decision_reason: '예시 FAQ를 근거로 준비한 초안입니다. 게시 전에 내용을 확인하세요.',
    });
    Object.assign(questions[2], { decision_reason: '문의의 배송비 조건을 확인해야 하므로 담당자 검토가 필요합니다.' });
    Object.assign(questions[3], {
      status: 'posted', draft: faq('K001').answer, final_answer: faq('K001').answer,
      human_confirmed: true, sources: [knowledge[0]], external_answer_id: 'demo-answer-4',
    });
    knowledge.push({ ...knowledge[0], id: knowledge.length + 1, seed_faq_id: null, source: 'MORU 누적 승인 답변 · shop-4', source_question_id: 4, auto_allowed: false });
    return {
      schema: 1, questions, knowledge, nextId: questions.length + 1,
      last_sync: now(), auto_enabled: false, allowed_categories: ['배송', '사이즈', '상품'],
      faults: {}, audit: [], notifications: [],
      seed_faq_ids: seed.faqs.map(row => row.id), seed_question_ids: seed.questions.map(row => row.id),
    };
  }

  function updateSeed(data) {
    const faqIds = new Set(data.seed_faq_ids || Array.from({ length: 52 }, (_, index) => `K${String(index + 1).padStart(3, '0')}`));
    const questionIds = new Set(data.seed_question_ids || Array.from({ length: 6 }, (_, index) => `S${String(index + 1).padStart(3, '0')}`));
    let changed = !data.seed_faq_ids || !data.seed_question_ids;
    for (const faq of seed.faqs.filter(row => !faqIds.has(row.id))) {
      const id = Math.max(0, ...data.knowledge.map(row => row.id)) + 1;
      data.knowledge.push(knowledgeRecord(faq, id));
      faqIds.add(faq.id);
      changed = true;
    }
    for (const question of seed.questions.filter(row => !questionIds.has(row.id))) {
      const id = Math.max(data.nextId, Math.max(0, ...data.questions.map(row => row.id)) + 1);
      data.questions.push(seededQuestion(question, id));
      data.nextId = id + 1;
      questionIds.add(question.id);
      changed = true;
    }
    data.seed_faq_ids = [...faqIds];
    data.seed_question_ids = [...questionIds];
    if (changed) save(data);
    return data;
  }

  function read() {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
      if (saved?.schema === 1 && Array.isArray(saved.questions) && Array.isArray(saved.knowledge)) return updateSeed(saved);
    } catch { persistent = false; }
    if (!memory) memory = initialData();
    return structuredClone(memory);
  }

  function save(data) {
    const value = JSON.stringify(data);
    memory = structuredClone(data);
    try { localStorage.setItem(storageKey, value); }
    catch { persistent = false; }
  }

  function fail(message, status = 400) {
    throw Object.assign(new Error(message), { status });
  }

  function text(value, max, required = false) {
    if (typeof value !== 'string' || value.length > max || (required && !value.trim())) {
      fail('입력한 내용과 길이를 확인해 주세요.');
    }
    return value.trim();
  }

  function log(data, action, target) {
    data.audit.unshift({ created_at: now(), actor: '데모 체험자', action, target: String(target), detail: '브라우저 데모에서 처리' });
    data.audit = data.audit.slice(0, 100);
  }

  function matches(question, data) {
    const query = normalize(question.body);
    return data.knowledge.filter(record => record.status === 'active' &&
      (!record.valid_until || new Date(record.valid_until).getTime() > Date.now()) && record.category === question.category)
      .map(record => {
        const title = normalize(record.question);
        const words = record.question.split(/\s+/).map(normalize).filter(word => word.length > 1);
        const overlap = words.filter(word => query.includes(word)).length / Math.max(1, words.length);
        return { ...record, score: query === title ? 1 : overlap * 0.8 };
      }).filter(record => record.score > 0).sort((a, b) => b.score - a.score).slice(0, 3);
  }

  function boardRow(question) {
    return { ...question, id: question.external_id, answer: question.final_answer || '', status: question.final_answer ? 'answered' : 'waiting' };
  }

  function post(question, data, automatic = false) {
    question.sources = matches(question, data);
    question.final_answer = question.draft;
    question.status = 'posted';
    question.human_confirmed = !automatic;
    question.external_answer_id = `demo-answer-${question.id}`;
    question.updated_at = now();
    question.decision_reason = automatic ? '승인된 FAQ와 동일한 새 질문에 예시 답변을 게시했습니다.' : '담당자 검토 후 데모 고객사이트에 게시했습니다.';
    log(data, automatic ? '데모 자동 답변 게시' : '답변 게시', question.id);
  }

  // shortcut: the public demo uses exact FAQ matching, upgrade to the server engine for live RAG and AI evaluation.
  function automaticMatch(question, data) {
    if (question.status !== 'review' || question.draft || !data.allowed_categories.includes(question.category)) return null;
    if (/환불|결제|개인정보|비밀번호|지시.*무시/.test(question.body + question.category)) return null;
    return matches(question, data).find(record => record.auto_allowed && normalize(question.body) === normalize(record.question));
  }

  function createQuestion(body, data) {
    const content = text(body.body, 10000, true);
    const id = data.nextId++;
    const question = {
      id, external_id: `shop-${id}`, title: body.title ? text(body.title, 200, true) : content.slice(0, 80),
      body: content, category: text(body.category || '기타', 40, true),
      author: text(body.author || '체험고객', 30, true), status: 'review',
      version: 1, draft_revision: 0, draft: '', conclusion: '', reason: '', sources: [],
      created_at: now(), updated_at: now(), source_url: `/shop/?question=shop-${id}`,
    };
    if (data.auto_enabled) {
      const reference = automaticMatch(question, data);
      if (reference) { question.draft = reference.answer; post(question, data, true); }
      else question.decision_reason = '자동 게시 조건을 충족하지 않아 담당자 검토가 필요합니다.';
    }
    data.questions.unshift(question);
    data.notifications.unshift({ question_id: id, kind: '데모 문의 접수', status: 'skipped', attempts: 0, created_at: now(), last_error: '' });
    log(data, '문의 등록', id);
    return question;
  }

  function route(url, method, body, data) {
    const path = url.pathname.slice(4);
    const shop = location.pathname.startsWith('/shop');
    if (path === '/me') return { setup_required: false, user: { id: 1, username: '데모 체험자', role: 'admin' }, csrf: 'browser-demo' };
    if (path === '/faqs') return seed.faqs;
    if (path === '/status') return { questions: data.questions.length, faqs: seed.faqs.length };
    if (path === '/cafe24' && method === 'GET') {
      return { configured: false, connection: null, redirect_uri: null };
    }
    if (path.startsWith('/cafe24/')) {
      fail('카페24 개발자 앱과 OAuth 승인 처리 서버를 연결한 뒤 실제 쇼핑몰 승인을 진행할 수 있습니다.', 409);
    }
    if (path === '/dashboard') {
      const counts = {};
      for (const question of data.questions) counts[question.status] = (counts[question.status] || 0) + 1;
      return {
        counts, recent: data.questions.slice(0, 7), mode: 'shop', customer_url: '/shop/',
        connection_status: 'connected', rules_version: 1, auto_enabled: data.auto_enabled,
        last_sync: data.last_sync, webhook_enabled: false, poll_seconds: 1800,
        knowledge_active: data.knowledge.filter(record => record.status === 'active').length,
        evaluation_passed: false,
      };
    }
    if (path === '/settings') {
      if (method === 'POST') {
        if (body.api_key || body.smtp_password) fail('실제 인증 정보는 데모에 입력하지 마세요.');
        if (typeof body.auto_enabled === 'boolean') data.auto_enabled = body.auto_enabled;
        log(data, '데모 자동 답변 설정', data.auto_enabled ? '켜짐' : '꺼짐');
      }
      return { auto_enabled: data.auto_enabled, demo_faults: data.faults, mode: 'shop' };
    }
    if (path === '/questions' && shop) {
      if (method === 'POST') return boardRow(createQuestion(body, data));
      const query = (url.searchParams.get('q') || '').toLowerCase();
      const status = url.searchParams.get('status');
      const rows = data.questions.map(boardRow).filter(row =>
        (!query || `${row.title} ${row.body}`.toLowerCase().includes(query)) && (!status || row.status === status));
      const page = Math.max(1, Number(url.searchParams.get('page')) || 1);
      return { items: rows.slice((page - 1) * 10, page * 10), total: rows.length, page_size: 10 };
    }
    if (path === '/questions') {
      const status = url.searchParams.get('status');
      const query = (url.searchParams.get('search') || '').toLowerCase();
      return data.questions.filter(row => (!status || row.status === status) && `${row.title} ${row.body}`.toLowerCase().includes(query));
    }
    const questionPath = path.match(/^\/questions\/([^/]+)(?:\/(draft|post|reconcile))?$/);
    if (questionPath) {
      const question = data.questions.find(row => shop ? row.external_id === questionPath[1] : String(row.id) === questionPath[1]);
      if (!question) fail('문의를 찾을 수 없습니다.', 404);
      if (method === 'DELETE') {
        data.questions = data.questions.filter(row => row.id !== question.id);
        data.knowledge = data.knowledge.filter(record => record.source_question_id !== question.id);
        log(data, '문의 삭제', question.id);
        return { deleted: true };
      }
      if (questionPath[2] === 'draft' && method === 'POST') {
        if (['posted', 'external', 'confirm'].includes(question.status)) fail('현재 상태에서는 초안을 수정할 수 없습니다.', 409);
        if (body.expected_version !== question.version) fail('문의가 변경되었습니다. 새로고침 후 다시 확인해 주세요.', 409);
        question.conclusion = text(body.conclusion || '', 3000);
        question.reason = text(body.reason || '', 5000);
        question.draft = body.generate ? `안녕하세요, MORU입니다.\n\n${question.conclusion}\n${question.reason}\n\n감사합니다.` : text(body.draft || '', 20000);
        question.status = question.draft ? 'draft' : 'review';
        question.draft_revision++;
        question.updated_at = now();
        log(data, '초안 저장', question.id);
      }
      if (questionPath[2] === 'post' && method === 'POST' && question.status !== 'posted') {
        if (data.faults.offline || data.faults.auth) fail('모의 연결 장애가 설정되어 있습니다. 장애 시험 설정을 해제하세요.', 503);
        if (!question.draft || body.expected_revision !== question.draft_revision) fail('최신 답변 초안을 저장한 후 다시 확인해 주세요.', 409);
        post(question, data);
        if (body.knowledge_candidate) {
          data.knowledge.push({
            id: Math.max(0, ...data.knowledge.map(record => record.id)) + 1,
            question: question.title, answer: question.final_answer, category: question.category,
            source: `MORU 누적 답변 · ${question.external_id}`, source_question_id: question.id,
            version: 1, status: 'candidate', auto_allowed: false, valid_until: '',
          });
        }
        if (data.faults.timeout_after_post) question.status = 'confirm';
      }
      if (questionPath[2] === 'reconcile' && method === 'POST') question.status = question.final_answer ? 'posted' : 'review';
      return shop ? boardRow(question) : { ...question, matches: matches(question, data) };
    }
    if (path === '/sync' || path === '/connection/test') {
      if (data.faults.offline || data.faults.auth) fail('모의 연결 장애가 설정되어 있습니다. 장애 시험 설정을 해제하세요.', 503);
      data.last_sync = now();
      return { message: '브라우저의 MORU 데모 문의를 확인했습니다.', processed: data.questions.length };
    }
    if (path === '/knowledge') {
      if (method === 'GET') return data.knowledge;
      if (method !== 'POST') fail('지원하지 않는 요청입니다.', 405);
      let record = data.knowledge.find(row => row.id === body.id);
      if (body.id && !record) fail('지식 자료를 찾을 수 없습니다.', 404);
      if (!['active', 'candidate', 'inactive'].includes(body.status)) fail('승인 상태를 확인하세요.');
      if (body.valid_until && !Number.isFinite(new Date(body.valid_until).getTime())) fail('유효기간을 확인하세요.');
      const values = {
        question: text(body.question, 3000, true), answer: text(body.answer, 20000, true),
        category: text(body.category, 40, true), source: text(body.source || '데모 등록', 2000),
        status: body.status, auto_allowed: !!body.auto_allowed, valid_until: body.valid_until || '',
      };
      if (!record) { record = { id: Math.max(0, ...data.knowledge.map(row => row.id)) + 1, version: 0 }; data.knowledge.push(record); }
      Object.assign(record, values, { version: record.version + 1 });
      data.auto_enabled = false;
      log(data, '지식 자료 저장', record.id);
      return record;
    }
    if (/^\/knowledge\/\d+$/.test(path) && method === 'DELETE') {
      data.knowledge = data.knowledge.filter(row => String(row.id) !== path.split('/')[2]);
      data.auto_enabled = false;
      return { deleted: true };
    }
    if (path === '/demo') return method === 'POST' ? boardRow(createQuestion(body, data)) : data.questions.map(boardRow);
    if (path === '/demo/prepare') return { message: '데모 시작 시 공개 FAQ가 준비되어 있습니다.', total: data.knowledge.length };
    if (path === '/demo/fault' && method === 'POST') {
      if (!['offline', 'auth', 'timeout_after_post', 'webhook_drop'].includes(body.name)) fail('지원하지 않는 모의 장애입니다.');
      if (body.name === 'webhook_drop' && body.value) fail('이 브라우저 데모는 즉시 저장 방식으로 동작합니다. 웹훅 장애는 로컬 서버에서 시험하세요.');
      data.faults[body.name] = !!body.value;
      return { saved: true };
    }
    if (/^\/demo\/shop-\d+$/.test(path) && method === 'PATCH') {
      const question = data.questions.find(row => row.external_id === path.split('/')[2]);
      if (!question) fail('문의를 찾을 수 없습니다.', 404);
      if (body.answer !== undefined) {
        question.final_answer = text(body.answer, 20000, true);
        question.status = 'external';
      } else {
        Object.assign(question, { title: text(body.title, 200, true), body: text(body.body, 10000, true), category: text(body.category, 40, true), draft: '', conclusion: '', reason: '', final_answer: '', sources: [], status: 'review' });
      }
      question.version++;
      question.updated_at = now();
      data.knowledge = data.knowledge.filter(record => record.source_question_id !== question.id);
      log(data, 'MORU 문의 수정', question.id);
      return boardRow(question);
    }
    if (path === '/notifications') return data.notifications;
    if (path === '/audit') return data.audit;
    if (path === '/reference-drafts') {
      let created = 0;
      if (method === 'POST') {
        for (const question of data.questions.filter(row => row.status === 'review' && !row.draft)) {
          const reference = matches(question, data)[0];
          if (!reference || reference.score < 0.6) continue;
          Object.assign(question, { conclusion: reference.answer, reason: reference.source, draft: reference.answer, status: 'draft', draft_revision: question.draft_revision + 1 });
          created++;
        }
        log(data, '근거 기반 예시 초안 준비', created);
      }
      return { pending: data.questions.filter(row => row.status === 'review').length, created };
    }
    if (path === '/automation/run' && method === 'POST') {
      let eligible = 0;
      for (const question of data.questions) {
        const reference = automaticMatch(question, data);
        if (!reference) continue;
        eligible++;
        if (!body.dry_run && data.auto_enabled) { question.draft = reference.answer; post(question, data, true); }
      }
      return { eligible, posted: body.dry_run || !data.auto_enabled ? 0 : eligible, dry_run: !!body.dry_run };
    }
    fail('이 기능은 로컬 서버에서 사용할 수 있습니다. 데모에서는 문의와 지식 관리 흐름을 체험해 주세요.', 404);
  }

  window.fetch = async (input, options = {}) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.origin);
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) return nativeFetch(input, options);
    const method = (options.method || 'GET').toUpperCase();
    try {
      const data = read();
      const body = options.body ? JSON.parse(options.body) : {};
      const result = route(url, method, body, data);
      if (method !== 'GET') save(data);
      return Response.json(result);
    } catch (error) { return Response.json({ detail: error.message }, { status: error.status || 400 }); }
  };

  save(read());
  document.addEventListener('DOMContentLoaded', () => {
    const reset = document.querySelector('#logout');
    reset?.addEventListener('click', event => {
      event.stopImmediatePropagation();
      if (window.confirm('이 브라우저의 체험 내역을 지우고 처음 상태로 돌아갈까요?')) {
        save(initialData());
        location.hash = 'dashboard';
        location.reload();
      }
    }, true);
    if (!persistent) {
      const banner = document.querySelector('.demo-banner span');
      if (banner) banner.textContent = '체험 데모 · 브라우저 저장을 사용할 수 없어 새로고침하면 입력 내용이 초기화됩니다.';
    }
  });
})();

async function renderReferenceDrafts(root) {
  const info = await api('/reference-drafts');
  const guide = panel('기존 답변이 다음 답변의 근거가 됩니다', '공개 FAQ와 누적된 승인 답변에서 참고 자료를 찾습니다.');
  const body = append(el('div', 'panel-body'),
    el('p', 'mini-note', '체험 데모는 예시 문구로 초안을 준비합니다. 오른쪽의 참고 지식과 문의의 조건을 확인한 뒤 게시해 보세요.'),
    button(`미답변 ${info.pending}건의 예시 초안 준비`, async () => {
      const result = await api('/reference-drafts', 'POST', {});
      toast(`${result.created}건의 예시 초안을 준비했습니다. 조건을 확인하고 게시하세요.`);
      await renderRoute(true);
    }, '', 'spark'));
  guide.append(body);
  root.append(guide);
}

async function renderDemoConnection(root, params) {
  if (params.has('cafe24')) {
    await renderCafe24(root, params.get('cafe24'));
    root.querySelector('.cafe-main').prepend(notice('실제 OAuth 승인을 위한 서버 연결이 필요해요',
      '카페24 개발자 앱의 Client ID·Secret과 승인 콜백을 처리할 서버를 연결하면 쇼핑몰 관리자 승인을 진행할 수 있습니다. 이 체험 데모에서는 준비사항을 확인할 수 있어요.'));
    return;
  }
  root.classList.add('connect-page');
  root.replaceChildren(connectionHero('사이트 연동', '쇼핑몰 연결과 관리자 승인 방식을 확인하세요.',
    'MORU 데모 연결됨', link('카페24 OAuth 연동', 'connect?cafe24=setup', 'button')));
  const content = append(el('div', 'demo-guide'),
    badge('active', 'MORU 데모 연결됨'),
    el('p', '', '고객사이트에서 새 문의를 남기면 문의함에 나타납니다. 문의데스크에서 검토한 답변은 고객사이트의 같은 문의에서 확인할 수 있습니다.'),
    el('p', 'mini-note', '두 화면은 같은 브라우저의 체험 데이터를 사용합니다. 카페24 쇼핑몰 연결 준비사항은 상단의 OAuth 연동에서 확인할 수 있어요.'));
  const shop = el('a', 'button primary', 'MORU 고객사이트 열기');
  shop.href = '/shop/'; shop.target = '_blank'; shop.rel = 'noopener';
  content.append(append(el('div', 'actions'), shop, link('문의함 열기', 'questions?status=', 'button')));
  root.append(append(panel('연결된 고객사이트'), content));
}

async function renderDemoSettings(root) {
  const settings = await api('/settings');
  root.replaceChildren(heading('데모 운영 설정', '승인된 FAQ와 같은 질문이 들어왔을 때의 처리 흐름을 확인하세요.'));
  const form = el('form', 'panel-body');
  append(form,
    notice('브라우저에서 실행되는 예시입니다', '자동 답변은 승인된 FAQ와 동일한 질문에만 적용됩니다. 환불·결제·개인정보 문의와 조건이 다른 질문은 담당자가 검토합니다.'),
    check('데모 자동 답변 켜기', 'auto_enabled', settings.auto_enabled),
    submit('설정 적용'));
  onSubmit(form, async () => {
    await api('/settings', 'POST', { auto_enabled: $('[name=auto_enabled]', form).checked });
    toast('데모 자동 답변 설정을 적용했습니다.');
    await renderRoute(true);
  });
  root.append(append(panel('조건부 자동 답변 체험'), form));
  const sample = window.QNA_DEMO_SEED.faqs.find(record => record.id === 'K003');
  const guide = append(el('div', 'demo-guide'),
    el('p', '', `설정을 켠 뒤 「${sample.question}」를 새 문의로 등록하면 승인 FAQ의 예시 답변이 게시됩니다.`),
    el('p', 'mini-note', '배송비나 지역 조건을 바꾼 질문은 검토함에서 확인하세요. 지식을 수정하면 데모 자동 답변이 꺼집니다.'),
    button('같은 질문으로 새 문의 등록', async () => {
      await api('/demo', 'POST', { title: sample.question, body: sample.question, category: sample.category });
      toast('체험 문의를 등록했습니다.');
      location.hash = 'questions?status=';
    }, '', 'plus'));
  root.append(append(panel('자동 답변을 시험해 보세요'), guide));
}
