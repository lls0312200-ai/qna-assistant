import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

const files = await Promise.all(['dist/static/demo-seed.js', 'demo.js'].map(name => readFile(new URL(name, import.meta.url), 'utf8')));
const storage = new Map();
const sandbox = {
  URL, Response, structuredClone, console,
  location: { origin: 'https://demo.example', pathname: '/' },
  localStorage: { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) },
  document: { addEventListener() {} },
  fetch() { throw new Error('Demo tried to call a real API'); },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const file of files) vm.runInContext(file, sandbox);
const initial = JSON.parse([...storage.values()][0]);
const initialQuestionCount = sandbox.QNA_DEMO_SEED.questions.length + 4;
const initialKnowledgeCount = sandbox.QNA_DEMO_SEED.faqs.length + 1;

async function request(path, method = 'GET', body) {
  const response = await sandbox.fetch(`/api${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body) });
  return { status: response.status, data: await response.json() };
}

assert.equal((await request('/me')).data.user.role, 'admin');
const cafe24 = await request('/cafe24');
assert.equal(cafe24.status, 200);
assert.equal(cafe24.data.configured, false);
assert.equal(cafe24.data.connection, null);
assert.equal((await request('/cafe24/prepare', 'POST', { mall_id: 'example' })).status, 409);
const demoIndex = await readFile(new URL('dist/index.html', import.meta.url), 'utf8');
const demoApp = await readFile(new URL('dist/static/app.js', import.meta.url), 'utf8');
assert.ok(demoIndex.includes('/static/onboarding.js?v=3'), 'Cafe24 renderer must be included in the demo');
assert.ok(demoIndex.includes('href="https://qna-assistant.vercel.app/admin"'), 'Administrator login must lead to the authenticated server');
assert.ok(demoApp.includes('await renderDemoConnection(root,params)'), 'Site connection must preserve OAuth route parameters');
assert.equal((await request('/knowledge')).data.length, initialKnowledgeCount);
const original = (await request('/questions/1')).data;
assert.ok(original.matches.length > 0);
const saved = await request('/questions/1/draft', 'POST', {
  expected_version: original.version, conclusion: original.conclusion, reason: original.reason,
  draft: original.draft, generate: false,
});
assert.equal(saved.status, 200);
const posted = await request('/questions/1/post', 'POST', { expected_revision: saved.data.draft_revision, knowledge_candidate: true });
assert.equal(posted.data.status, 'posted');
assert.ok(posted.data.sources.length > 0);
await request('/questions/1/post', 'POST', { expected_revision: saved.data.draft_revision, knowledge_candidate: true });
let records = (await request('/knowledge')).data;
assert.equal(records.length, initialKnowledgeCount + 1, 'Retry must not create another knowledge candidate');
const candidate = records.find(row => row.status === 'candidate');
assert.equal(candidate.auto_allowed, false);
await request('/knowledge', 'POST', { ...candidate, status: 'active' });
records = (await request('/questions/1')).data.matches;
assert.ok(records.some(row => row.source_question_id === 1), 'Approved accumulated answer must become evidence');

sandbox.location.pathname = '/shop/';
const shopQuestion = (await request('/questions/shop-1')).data;
assert.equal(shopQuestion.answer, original.draft, 'Customer site must show the posted operator answer');
assert.equal((await request('/questions?page=1')).data.total, initialQuestionCount);
const created = (await request('/questions', 'POST', { body: '새 문의입니다', category: '상품', author: '체험' })).data;
assert.ok(created.id.startsWith('shop-'));
sandbox.location.pathname = '/';
assert.ok((await request('/questions')).data.some(row => row.external_id === created.id));

const faq = sandbox.QNA_DEMO_SEED.faqs.find(row => row.id === 'K003');
await request('/settings', 'POST', { auto_enabled: true });
const automatic = (await request('/demo', 'POST', { body: faq.question, category: faq.category })).data;
assert.equal(automatic.answer, faq.answer);
const held = (await request('/demo', 'POST', { body: '제주도 배송비 5,000원이 맞나요?', category: '배송' })).data;
assert.equal(held.answer, '', 'A different numeric condition must remain held');
const refund = (await request('/demo', 'POST', { body: '제 주문 환불을 처리해주세요', category: '환불' })).data;
assert.equal(refund.answer, '');
assert.equal((await request('/settings', 'POST', { api_key: 'never-store-a-secret' })).status, 400);
assert.ok(![...storage.values()].some(value => value.includes('never-store-a-secret')));
assert.equal((await request('/demo', 'POST', { body: 'x'.repeat(10001), category: '배송' })).status, 400);
assert.equal((await request('/questions/99999')).status, 404);

await request('/demo/shop-1', 'PATCH', { title: '변경된 문의', body: '기존 근거를 바꾼 문의', category: '상품' });
assert.ok(!(await request('/knowledge')).data.some(row => row.source_question_id === 1));
await request('/demo/fault', 'POST', { name: 'offline', value: true });
assert.equal((await request('/sync', 'POST', {})).status, 503);
await request('/demo/fault', 'POST', { name: 'offline', value: false });
assert.equal((await request('/sync', 'POST', {})).status, 200);

const legacy = structuredClone(initial);
delete legacy.seed_faq_ids;
delete legacy.seed_question_ids;
legacy.knowledge = legacy.knowledge.filter(row => !row.seed_faq_id || Number(row.seed_faq_id.slice(1)) <= 52);
legacy.knowledge.find(row => row.source_question_id === 4).id = 53;
legacy.questions = legacy.questions.slice(0, 10);
legacy.questions[0].draft = '운영자가 작성한 초안';
legacy.nextId = 11;
storage.set('qna-browser-demo-v1', JSON.stringify(legacy));
const upgraded = (await request('/knowledge')).data;
assert.equal(upgraded.length, initialKnowledgeCount);
assert.equal(new Set(upgraded.map(row => row.id)).size, upgraded.length, 'FAQ update must not collide with accumulated answer IDs');
assert.equal((await request('/questions/1')).data.draft, '운영자가 작성한 초안');
assert.equal((await request('/questions')).data.length, initialQuestionCount);
assert.equal((await request('/questions')).data.length, initialQuestionCount, 'Repeated reads must not duplicate imported examples');
const addition = upgraded.find(row => row.seed_faq_id === 'K053');
await request(`/knowledge/${addition.id}`, 'DELETE');
assert.ok(!(await request('/knowledge')).data.some(row => row.seed_faq_id === 'K053'), 'Deleted bundled data must remain deleted');
console.log('Passed demo workflow, cross-page data, evidence approval, retry, auto-reply guards, and secret rejection checks.');
