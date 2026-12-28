'use strict';
const $ = selector => document.querySelector(selector);
const base = '/api/workspace';
const management = location.pathname === '/admin/workspaces';
let csrf = '', signingUp = location.hash === '#register', editing = null;
const names = {free:'무료',starter:'스타터',pro:'프로',custom:'맞춤'};
const due = stamp => new Date(stamp*1000).toLocaleDateString('ko-KR');
let cases = [], evaluating = false;
const evalURL = base+'/evaluations';
const format = value => value.toLocaleString('ko-KR', {maximumFractionDigits: 4});
function el(tag, text, cls) {
  const entry = document.createElement(tag);
  if (text !== undefined) entry.textContent = text;
  if (cls) entry.className = cls;
  return entry;
}
function message(text, error = false) {
  const box = $('#message');
  box.textContent = text;
  box.className = error ? 'error' : '';
  box.hidden = !text;
}
function action(target, fn, event = 'click') {
  const node = typeof target === 'string' ? $(target) : target;
  node.addEventListener(event, async e => {
    e.preventDefault();
    const button = e.submitter || node;
    if (button.disabled) return;
    button.disabled = true;
    message('');
    node.closest('dialog')?.querySelector('.error')?.remove();
    try { await fn(e); }
    catch (error) {
      const modal = $('dialog[open]');
      if (modal) {
        const warning = el('p', error.message, 'error');
        warning.setAttribute('role','alert');
        modal.append(warning);
      } else message(error.message, true);
    } finally { button.disabled = false; }
  });
  return node;
}
async function api(path, method = 'GET', data) {
  const headers = {};
  if (data) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf;
  const res = await fetch(path, {method, headers, body: data && JSON.stringify(data), cache: 'no-store'});
  const body = await res.json();
  if (res.status === 401 && !management && csrf) {
    location.reload();
    throw new Error('세션이 만료되었습니다.');
  }
  if (!res.ok) {
    const error = new Error(typeof body.detail === 'string' ? body.detail : '입력 형식과 길이를 확인해 주세요.');
    error.status = res.status;
    throw error;
  }
  return body;
}
const fields = form => Object.fromEntries(new FormData(form));
function selectMode() {
  $('#company').hidden = !signingUp;
  const form = $('#identity').elements;
  form.name.disabled = !signingUp;
  form.name.required = signingUp;
  form.password.autocomplete = signingUp ? 'new-password' : 'current-password';
  $('#auth-title').textContent = signingUp ? '고객사 회원가입' : '고객사 로그인';
  $('#auth-sub').textContent = signingUp ? '회사 전용 공간을 만들고 첫 FAQ를 등록하세요. 등록 즉시 API로 답변을 받을 수 있어요.' : '문의데스크 운영 계정과 별도로 사용하는 계정입니다.';
  $('#submit-auth').textContent = signingUp ? '가입하고 시작하기' : '로그인';
  $('#mode').textContent = signingUp ? '이미 계정이 있어요' : '새 고객사 등록하기';
}
function reveal(token) {
  $('#secret').textContent = token;
  $('#copy-key').textContent = '키 복사';
  $('#reveal').showModal();
}
function editor(item) {
  editing = item?.id || null;
  const form = $('#editor');
  form.reset();
  form.querySelector('h2').textContent = item ? 'FAQ 수정' : 'FAQ 등록';
  if (item) for (const k of ['question','answer','category','source']) form.elements[k].value = item[k];
  $('#edit').showModal();
}
function row(label, detail, buttons) {
  const entry = el('div',undefined,'row');
  const info = el('div');
  info.append(el('strong',label),el('p',detail));
  const tools = el('div',undefined,'actions');
  tools.append(...buttons);
  entry.append(info,tools);
  return entry;
}
function drawKeys(keys) {
  const box = $('#keys');
  box.replaceChildren();
  $('#new-key').disabled = keys.length >= 5;
  if (!keys.length) box.append(el('p','아직 발급한 키가 없습니다.','empty'));
  for (const k of keys) {
    const path = base+'/keys/'+k.id;
    const rotate = action(el('button','교체'),async () => {
      if (!confirm('교체 즉시 이전 키는 중단됩니다. 계속할까요?')) return;
      reveal((await api(path+'/rotate','POST')).key);
      await load();
    });
    const remove = action(el('button','폐기','danger'),async () => {
      if (!confirm('이 키를 사용하는 모든 서버의 호출이 즉시 중단됩니다. 폐기할까요?')) return;
      await api(path,'DELETE');
      await load();
      message('키를 폐기했습니다.');
    });
    box.append(row(k.label+'   ••••'+k.suffix, k.last_used ? '마지막 사용 '+new Date(k.last_used).toLocaleString('ko-KR') : '아직 사용하지 않음',[rotate,remove]));
  }
}
function drawFaqs(faqs) {
  const box = $('#faqs');
  box.replaceChildren();
  $('#faq-count').textContent = faqs.length;
  if (!faqs.length) box.append(el('p','첫 번째 질문과 승인 답변을 등록해 주세요.','empty'));
  for (const f of faqs) {
    const remove = action(el('button','삭제','danger'),async () => {
      if (!confirm('이 FAQ를 삭제하고 검색에서 제외할까요?')) return;
      await api(base+'/faqs/'+f.id,'DELETE');
      await load();
    });
    box.append(row(f.question,'#'+f.id+' · '+f.answer,[action(el('button','수정'),()=>editor(f)),remove]));
  }
  const payload = {question:faqs[0]?.question || '주말에도 상담할 수 있나요?'};
  if (faqs[0]?.category) payload.category = faqs[0].category;
  // POSIX single-quote escaping for a customer-supplied example.
  const arg = JSON.stringify(payload).replaceAll("'", "'\\''");
  $('#example').textContent = [
    'curl -X POST '+location.origin+'/v1/drafts',
    '  -H "Authorization: Bearer $QNA_API_KEY"',
    '  -H "Content-Type: application/json"',
    "  -d '"+arg+"'"
  ].join(' '+String.fromCharCode(92)+'\n');
}
function draw(space) {
  $('#auth').hidden = true;
  $('#portal').hidden = $('#logout').hidden = false;
  $('#workspace-name').textContent = space.name;
  $('#plan-label').textContent = names[space.plan]+' · 요금제 관리 →';
  $('#account').textContent = 'API 워크스페이스  /  '+space.username;
  const u = space.usage;
  const box = $('#metrics');
  box.replaceChildren();
  for (const [title, value, unit, detail] of [
    [space.valid_until?'이용권 호출':'이번 달 호출',u.calls,' / '+format(space.monthly_limit)+'건','이번 시간 '+format(u.hour_calls)+' / '+format(space.hourly_limit)+'건'],
    ['생성한 초안',u.drafts,'건','검토 요청 '+format(u.reviews)+'건  ·  오류 '+format(u.failures)+'건'],
    ['AI 예상 비용',u.estimated_krw,' / '+format(space.budget_krw)+'원','정산 대기 '+format(u.pending_krw)+'원 포함'],
    ['AI 사용량',u.tokens,' 토큰',space.budget_krw ? '예산 범위에서 사용' : 'FAQ 일치 방식만 사용']
  ]) {
    const stat = el('article');
    const metric = el('div');
    metric.append(el('b',format(value)),el('span',unit));
    stat.append(el('span',title),metric,el('small',detail));
    box.append(stat);
  }
  $('#meter-info').textContent = (space.valid_until?'이용권 만료일 '+due(space.valid_until)+' · ':u.month+' UTC 기준입니다. ') + (space.budget_krw ? '예상 비용은 운영자가 설정한 단가 기준입니다.' : '표현이 다른 질문에 AI를 사용하려면 운영자에게 예산 배정을 요청하세요.');
  drawKeys(space.keys);
  drawFaqs(space.faqs);
  const options = $('#expected');
  const selected = options.value;
  options.replaceChildren(new Option('담당자 검토로 넘기기',''));
  for (const f of space.faqs) {
    const option=new Option((f.category?'['+f.category+'] ':'')+f.question,f.id);
    option.dataset.category=f.category;
    options.append(option);
  }
  options.value=selected;
  if (options.selectedIndex<0) options.selectedIndex=0;
  updatePhrase();
  for (const k of ['tone','exception_policy']) $('#rules').elements[k].value = space.rules[k];
}
async function load() {
  const workspace = await api(base);
  csrf = workspace.csrf;
  const initial=$('#portal').hidden;
  draw(workspace);
  await drawQuality();
  if (initial && location.hash && ['#quality','#new-faq','#new-key'].includes(location.hash)) {
    document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }
}
async function admin() {
  $('#area').textContent = 'API 고객사 관리';
  csrf = (await api('/api/me')).csrf;
  const customers = await api('/api/admin/workspaces');
  $('#manage').hidden = false;
  const box = $('#customers');
  box.replaceChildren();
  if (!customers.length) box.append(el('p','등록된 고객사가 없습니다.','empty'));
  for (const c of customers) {
    const card = el('form',undefined,'card');
    const u = c.usage;
    card.append(el('h2',c.name+'  /  '+c.username+'  ·  '+names[c.plan]),
      el('p',c.valid_until?'만료 '+due(c.valid_until)+' · 이용권 '+format(c.monthly_limit)+'건 · AI 예산 '+format(c.budget_krw)+'원':'기본 한도 적용 중'),
      el('p','사용 '+format(u.calls)+'건  ·  이번 시간 '+u.hour_calls+'건  ·  초안 '+u.drafts+'건  ·  검토 '+u.reviews+'건  ·  오류 '+u.failures+'건'),
      el('p','예상 '+format(u.estimated_krw)+'원 (대기 '+format(u.pending_krw)+'원 포함)  ·  '+format(u.tokens)+' 토큰'));
    const line = el('div',undefined,'limits');
    for (const [key,title,max] of [['hourly_limit','시간당 호출 한도',100000],['monthly_limit','월 호출 한도',10000000],['budget_krw','월 AI 예산 (원)',1000000]]) {
      const label = el('label',title);
      const input = el('input');
      Object.assign(input,{name:key,type:'number',min:key==='budget_krw'?0:1,max,value:c.base_limits[key],required:true});
      label.append(input);
      line.append(label);
    }
    const enabled = el('input');
    Object.assign(enabled,{type:'checkbox',checked:c.enabled});
    const label = el('label','이용 허용','toggle');
    label.prepend(enabled);
    line.append(label,el('button','설정 저장','primary'));
    card.append(line);
    action(card,async () => {
      const values = Object.fromEntries(Object.entries(fields(card)).map(([k,v])=>[k,Number(v)]));
      if (!enabled.checked && c.enabled && !confirm('이 고객사의 로그인과 API 사용을 중지할까요?')) return;
      await api('/api/admin/workspaces/'+c.id,'PUT',{...values,enabled:enabled.checked});
      message(c.name+' 설정을 저장했습니다.');
      c.enabled = enabled.checked;
    },'submit');
    box.append(card);
  }
}
action('#mode',()=>{ signingUp = !signingUp; selectMode(); });
action('#identity',async e=>{
  await api(base+(signingUp?'/register':'/login'),'POST',fields(e.target));
  e.target.reset();
  await load();
},'submit');
action('#logout',async()=>{ await api(base+'/logout','POST'); history.replaceState(null,'',location.pathname); location.reload(); });
action('#new-faq',()=>editor(null));
action('#editor',async e=>{
  await api(base+'/faqs'+(editing?'/'+editing:''),editing?'PUT':'POST',fields(e.target));
  $('#edit').close();
  await load();
  message('승인한 FAQ를 저장했습니다.');
},'submit');
action('#rules',async e=>{
  await api(base+'/rules','PUT',fields(e.target));
  message('답변 규칙을 저장했습니다.');
},'submit');
action('#new-key',()=>{ $('#issuer').reset(); $('#new').showModal(); });
action('#issuer',async e=>{
  const key = await api(base+'/keys','POST',fields(e.target));
  $('#new').close();
  reveal(key.key);
  await load();
},'submit');
for (const [btn,src] of [['#copy-call','#example'],['#copy-key','#secret']]) {
  action(btn,async()=>{
    await navigator.clipboard.writeText($(src).textContent);
    $(btn).textContent='복사 완료';
    if (btn==='#copy-call') setTimeout(()=>{$(btn).textContent='호출 예시 복사';},1800);
  });
}
for (const button of document.querySelectorAll('[data-close]')) action(button,()=>button.closest('dialog').close());
for (const modal of document.querySelectorAll('dialog')) modal.addEventListener('close',()=>{
  modal.querySelector('.error')?.remove();
  if (modal.id==='reveal') $('#secret').textContent = '';
});
action('#refresh',load);
action('#reload-admin',admin);
window.addEventListener('pageshow', e=>{ if (e.persisted) location.reload(); });
if (management) admin().catch(e=>message(e.message,true));
else load().catch(e=>{
  if (csrf) {message(e.message,true);return;}
  selectMode();
  $('#auth').hidden=false;
  if (e.status !== 401) message(e.message,true);
});

function updatePhrase() {
  const field = $('#case-form').elements.phrase;
  field.disabled=!$('#expected').value;
  if (field.disabled) field.value='';
}
$('#expected').addEventListener('change',updatePhrase);
async function drawQuality() {
  const report=await api(evalURL);
  cases=report.cases;
  const box=$('#cases');
  box.replaceChildren();
  $('#score').textContent=report.checked?
    '통과율 '+report.pass_rate+'%   ·   '+report.checked+'건 중 '+report.passed+'건 통과   ·   전체 '+cases.length+'건':
    '평가 질문 '+cases.length+'건  ·  실행하면 통과율이 표시됩니다.';
  $('#run-all').disabled=!cases.length || evaluating;
  for (const item of cases) {
    const path=evalURL+'/'+item.id;
    const expected=item.expected_id?(item.expected_question||'삭제된 FAQ'):'담당자 검토';
    const remove=action(el('button','삭제','danger'),async()=>{
      if (evaluating || !confirm('평가 질문과 최근 결과를 삭제할까요?')) return;
      await api(path,'DELETE');
      await drawQuality();
    });
    const run=action(el('button','평가'),()=>evaluate([item]));
    run.disabled=remove.disabled=evaluating;
    const result=item.result;
    const reason=item.stale?'자료 변경 · 다시 평가 필요':result?(result.passed?'통과 · ':'미통과 · ')+result.reason:'평가 전';
    const line=row(item.question,'기대 결과 · '+expected+(item.phrase?' / 필수 문구 “'+item.phrase+'”':''),[run,remove]);
    line.firstChild.append(el('span',reason,'badge '+(item.stale||!result?'muted':result.passed?'good':'bad')));
    if(result) {
      const detail=el('details');
      detail.append(el('summary','최근 결과 · '+new Date(item.checked_at).toLocaleString('ko-KR')),
        el('p',result.draft||'답변을 보류했습니다.'),el('p','인용 FAQ 번호 · '+(result.cited.join(', ')||'없음')));
      line.firstChild.append(detail);
    }
    box.append(line);
  }
}
async function evaluate(items) {
  if (evaluating || !items.length) return;
  if (!confirm('평가 질문 '+items.length+'건을 실행할까요? 질문마다 호출 1건을 사용하고 AI 비용이 발생할 수 있습니다.')) return;
  evaluating=true;
  try {
    for (const [i,item] of items.entries()) {
      $('#score').textContent='품질 평가 진행 중  '+(i+1)+' / '+items.length;
      await api(evalURL+'/'+item.id+'/run','POST');
    }
    message('평가를 완료했습니다.');
  } finally {
    evaluating=false;
    await load();
  }
}
action('#run-all',()=>evaluate(cases));
action('#case-form',async e=>{
  const form=e.target;
  const data=fields(form);
  data.expected_id=Number(data.expected_id)||null;
  data.category=$('#expected').selectedOptions[0]?.dataset.category||'';
  await api(evalURL,'POST',data);
  form.reset();
  updatePhrase();
  await drawQuality();
},'submit');
