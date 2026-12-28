'use strict';

const $ = selector => document.querySelector(selector);
const make = (tag, text) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
};
const gold = amount => `${amount.toLocaleString('ko-KR')} G`;
const receiptToken = /^[A-Za-z0-9_-]{43}$/;
const inquiryForm = $('#inquiry');
const receiptSection = $('#receipt');
const receiptLink = $('#receipt-link');
const receiptStatus = $('#receipt-status');
const submitError = $('#submit-error');
const reply = $('#reply');
const replyBlock = $('#reply-block');
const draftPreview = $('#api-draft');
const draftButton = $('#request-draft');
const draftStatus = $('#api-draft-status');
let receiptView = 0;
let pendingToken = '';

// Receipt links are remembered only in this browser so a customer can find past inquiries.
const STORE_KEY = 'moru.inquiries.v1';
const MAX_SAVED = 20;
let mineLoaded = false;
const when = value => {
  const parsed = value ? new Date(value) : null;
  return parsed && !Number.isNaN(parsed.getTime())
    ? parsed.toLocaleString('ko-KR', {month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit'}) : '';
};

function savedInquiries() {
  try {
    const rows = JSON.parse(localStorage.getItem(STORE_KEY) || '[]');
    return Array.isArray(rows) ? rows.filter(row => row && receiptToken.test(row.token)) : [];
  } catch {
    return [];
  }
}

function writeSaved(rows) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(rows.slice(0, MAX_SAVED)));
  } catch {
    // Private windows may block storage; the receipt link still works.
  }
}

function rememberInquiry(token, title, createdAt) {
  const rows = savedInquiries().filter(row => row.token !== token);
  writeSaved([{token, title: String(title || '').slice(0, 120), created_at: createdAt || new Date().toISOString()}, ...rows]);
}

function forgetInquiry(token) {
  writeSaved(savedInquiries().filter(row => row.token !== token));
}

// Deleting withdraws the inquiry on the server, so MORU staff no longer see it either.
async function deleteInquiry(token, title) {
  const name = title ? `'${title}' 문의를` : '이 문의를';
  if (!confirm(`${name} 삭제할까요?\n삭제하면 MORU 담당자도 더 이상 볼 수 없고, 되돌릴 수 없어요.`)) return false;
  const response = await fetch('/api/customer/inquiries', {method: 'DELETE', headers: {'X-Inquiry-Receipt': token}});
  // 404 means it is already gone (deleted earlier or by staff); either way it leaves this list.
  if (!response.ok && response.status !== 404) {
    const result = await response.json().catch(() => ({}));
    throw new Error(typeof result.detail === 'string' ? result.detail : '문의를 삭제하지 못했어요. 잠시 후 다시 시도해 주세요.');
  }
  forgetInquiry(token);
  return true;
}

async function renderMine(notice = '') {
  const list = $('#mine-list');
  const status = $('#mine-status');
  const rows = savedInquiries();
  list.replaceChildren();
  if (!rows.length) {
    status.textContent = notice || '아직 이 브라우저에서 접수한 문의가 없어요.';
    return;
  }
  status.textContent = `문의 ${rows.length}건 · 답변 상태를 확인하고 있어요.`;
  const results = await Promise.all(rows.map(row => inquiryRequest(row.token).catch(error => ({error}))));
  list.replaceChildren();
  let answered = 0;
  rows.forEach((row, index) => {
    const result = results[index];
    const item = make('li');
    const open = make('a', result.title || row.title || '문의');
    open.href = '/shop#' + row.token;
    open.className = 'mine-title';
    const state = make('span', result.error ? '확인 불가' : result.answered ? '답변 완료' : '확인 중');
    state.className = 'mine-state' + (result.answered ? ' done' : '');
    answered += Number(Boolean(result.answered));
    const meta = make('small', [when(result.created_at || row.created_at), result.category].filter(Boolean).join(' · '));
    const remove = make('button', '문의 삭제');
    remove.type = 'button';
    remove.className = 'danger';
    remove.setAttribute('aria-label', `${open.textContent} 문의 삭제`);
    remove.addEventListener('click', async () => {
      remove.disabled = true;
      try {
        if (await deleteInquiry(row.token, open.textContent)) await renderMine('문의를 삭제했어요.');
      } catch (error) {
        status.textContent = error.message;
      } finally {
        remove.disabled = false;
      }
    });
    const head = make('div');
    head.className = 'mine-head';
    head.append(open, state);
    item.append(head, meta, remove);
    list.append(item);
  });
  status.textContent = `${notice ? notice + ' ' : ''}문의 ${rows.length}건 · 답변 완료 ${answered}건`;
}

async function inquiryRequest(token, options = {}) {
  const response = await fetch('/api/customer/inquiries', {
    ...options,
    headers: { 'Content-Type': 'application/json', 'X-Inquiry-Receipt': token },
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '입력한 내용을 확인해 주세요.');
  return result;
}

async function showReceipt(token) {
  const view = ++receiptView;
  $('#shop-content').hidden = true;
  receiptSection.hidden = false;
  receiptLink.value = `${location.origin}/shop#${token}`;
  $('#receipt-title').textContent = '';
  $('#receipt-meta').textContent = '';
  $('#receipt-body').hidden = true;
  receiptStatus.textContent = '접수 내역을 확인하고 있어요.';
  replyBlock.hidden = true;
  draftPreview.hidden = true;
  draftButton.disabled = false;
  draftStatus.textContent = '';
  $('#api-draft-text').hidden = true;
  $('#api-draft-evidence').hidden = true;
  try {
    const result = await inquiryRequest(token);
    if (view !== receiptView || location.hash.slice(1) !== token) return;
    rememberInquiry(token, result.title, result.created_at);
    $('#receipt-title').textContent = result.title;
    $('#receipt-meta').textContent = [result.category, when(result.created_at) && `${when(result.created_at)} 접수`]
      .filter(Boolean).join(' · ');
    $('#receipt-body').textContent = result.body || '';
    $('#receipt-body').hidden = !result.body;
    receiptStatus.textContent = result.answered ? '답변이 등록됐어요.' : '접수 완료 · 담당자가 확인 중이에요.';
    replyBlock.hidden = !result.answered;
    draftPreview.hidden = result.answered;
    reply.textContent = result.answer;
    $('#reply-meta').textContent = result.answered && when(result.answered_at) ? `${when(result.answered_at)} 답변` : '';
  } catch (error) {
    if (view === receiptView && location.hash.slice(1) === token) receiptStatus.textContent = error.message;
  }
}

draftButton.addEventListener('click', async () => {
  const token = location.hash.slice(1);
  const view = receiptView;
  const current = () => view === receiptView && location.hash.slice(1) === token;
  if (!receiptToken.test(token)) return;
  draftButton.disabled = true;
  draftStatus.textContent = '초안과 근거를 가져오고 있어요.';
  try {
    const response = await fetch('/v1/drafts', {method: 'POST', headers: {'X-Inquiry-Receipt': token}});
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '초안을 가져오지 못했어요.');
    if (!current()) return;
    draftStatus.textContent = result.status === 'needs_review' ? result.review_note : '초안과 근거를 가져왔어요.';
    if (result.status === 'needs_review') return;
    const draft = $('#api-draft-text');
    draft.textContent = result.draft;
    draft.hidden = false;
    const sources = $('#api-draft-sources');
    sources.replaceChildren();
    for (const entry of result.evidence) {
      const item = make('li');
      item.append(make('strong', entry.question), make('p', entry.reason));
      if (entry.source.startsWith('https://')) {
        const link = make('a', '출처 확인');
        link.href = entry.source;
        item.append(link);
      }
      sources.append(item);
    }
    $('#api-draft-evidence').hidden = false;
  } catch (error) {
    if (current()) {
      draftStatus.textContent = error.message || '초안을 가져오지 못했어요.';
      draftButton.disabled = false;
    }
  }
});

function updatePage() {
  const token = location.hash.slice(1);
  if (receiptToken.test(token)) {
    showReceipt(token);
  } else {
    receiptSection.hidden = true;
    $('#shop-content').hidden = false;
    if (!mineLoaded || token === 'mine') {
      mineLoaded = true;
      renderMine();
    }
    const destination = document.getElementById(token);
    if (destination) destination.scrollIntoView();
  }
}

inquiryForm.addEventListener('submit', async event => {
  event.preventDefault();
  const button = inquiryForm.querySelector('button');
  button.disabled = true;
  submitError.hidden = true;
  if (!pendingToken) {
    const bytes = crypto.getRandomValues(new Uint8Array(32));
    pendingToken = btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
  }
  try {
    const entry = Object.fromEntries(new FormData(inquiryForm));
    await inquiryRequest(pendingToken, {method: 'POST', body: JSON.stringify(entry)});
    rememberInquiry(pendingToken, entry.title);
    history.replaceState(null, '', '/shop#' + pendingToken);
    pendingToken = '';
    inquiryForm.reset();
    updatePage();
    receiptSection.scrollIntoView();
  } catch (error) {
    submitError.textContent = error.message;
    submitError.hidden = false;
  } finally {
    button.disabled = false;
  }
});

$('#refresh').addEventListener('click', updatePage);
$('#delete').addEventListener('click', async event => {
  const token = location.hash.slice(1);
  if (!receiptToken.test(token)) return;
  event.target.disabled = true;
  try {
    if (await deleteInquiry(token, $('#receipt-title').textContent)) {
      history.replaceState(null, '', '/shop#mine');
      receiptSection.hidden = true;
      $('#shop-content').hidden = false;
      mineLoaded = true;
      await renderMine('문의를 삭제했어요.');
      $('#mine').scrollIntoView();
    }
  } catch (error) {
    receiptStatus.textContent = error.message;
  } finally {
    event.target.disabled = false;
  }
});
$('#mine-refresh').addEventListener('click', renderMine);
$('#copy').addEventListener('click', async event => {
  try {
    await navigator.clipboard.writeText(receiptLink.value);
    event.target.textContent = '복사 완료';
  } catch {
    receiptLink.select();
  }
});
window.addEventListener('hashchange', updatePage);
updatePage();

function filters(container, options, callback) {
  for (const [value, label] of options) {
    const button = make('button', label);
    button.type = 'button';
    button.setAttribute('aria-pressed', String(value === ''));
    button.addEventListener('click', () => {
      container.querySelector('[aria-pressed="true"]').setAttribute('aria-pressed', 'false');
      button.setAttribute('aria-pressed', 'true');
      callback(value);
    });
    container.append(button);
  }
}

function showCatalog(data) {
  const {items, roles, boots} = data;
  const bootSet = new Set(boots);
  const memberships = new Map();
  for (const [role, group] of Object.entries(roles)) {
    for (const [id] of group.items) {
      memberships.set(id, [...(memberships.get(id) || []), role]);
    }
  }
  const all = [...memberships.keys(), ...boots];
  const selected = new Set();
  const spellblade = new Set(['3078', '3100']);
  let role = '';

  function renderBuild() {
    const list = $('#build-items');
    list.replaceChildren();
    if (!selected.size) {
      const message = make('li', '담긴 아이템이 없어요.');
      message.className = 'empty';
      list.append(message);
    }
    let total = 0;
    for (const id of selected) {
      const item = items[id];
      total += item.price;
      const row = make('li');
      const remove = make('button', '빼기');
      remove.type = 'button';
      remove.setAttribute('aria-label', item.name + ' 빼기');
      remove.addEventListener('click', () => {
        selected.delete(id);
        $('#build-status').textContent = item.name + '을(를) 빌드에서 뺐어요.';
        renderBuild();
        (list.querySelector('button') || $('#build-title')).focus();
      });
      row.append(make('span', item.name), remove);
      list.append(row);
    }
    $('#build-total').textContent = gold(total);
  }

  function addToBuild(id) {
    const existing = [...selected].find(other =>
      (bootSet.has(id) && bootSet.has(other)) || (spellblade.has(id) && spellblade.has(other)));
    const item = items[id];
    const status = $('#build-status');
    if (selected.has(id)) {
      status.textContent = '이미 빌드에 담긴 아이템이에요.';
      return;
    }
    if (existing) selected.delete(existing);
    selected.add(id);
    status.textContent = existing
      ? `${items[existing].name} 대신 ${item.name}을(를) 담았어요.`
      : `${item.name}을(를) 빌드에 담았어요.`;
    renderBuild();
  }

  function renderItems() {
    const term = $('#item-search').value.trim().toLowerCase();
    const choices = role === 'boots' ? boots : role ? roles[role].items.map(([id]) => id) : all;
    const shown = choices.filter(id => {
      const item = items[id];
      return [item.name, item.tag, item.description, ...item.from].join(' ').toLowerCase().includes(term);
    });
    const groupName = role === 'boots' ? '장화' : roles[role]?.name || '전체';
    $('#catalog-status').textContent = shown.length ? `${groupName} · ${shown.length}개` : '검색 조건에 맞는 아이템이 없어요.';
    const grid = $('#product-grid');
    grid.replaceChildren();
    for (const id of shown) {
      const item = items[id];
      const card = make('article');
      card.className = 'product';
      card.dataset.role = bootSet.has(id) ? 'boots' : role || memberships.get(id)[0];
      const ranks = memberships.get(id)?.map(position =>
        `${roles[position].name} ${roles[position].items.findIndex(([itemId]) => itemId === id) + 1}위`);
      const tag = make('div', ranks ? ranks.join(' · ') + '  /  ' + item.tag : item.tag);
      tag.className = 'product-tag';
      card.append(tag, make('h3', item.name), make('p', item.description));
      if (item.from.length) {
        const recipe = make('details');
        recipe.append(make('summary', item.reward ? '업그레이드 전 장화' : '조합 재료'), make('p', item.from.join(' + ')));
        card.append(recipe);
      }
      const actions = make('div');
      actions.className = 'product-actions';
      const price = make('strong', item.reward === 'upgrade' ? '퀘스트 보상' : item.reward === 'rune' ? '룬 보상' : gold(item.price));
      price.className = 'price';
      actions.append(price);
      if (!item.reward) {
        const add = make('button', '빌드에 담기');
        add.type = 'button';
        add.setAttribute('aria-label', item.name + ' 빌드에 담기');
        add.addEventListener('click', () => addToBuild(id));
        actions.append(add);
      }
      const inquiry = make('a', '아이템 문의');
      inquiry.href = '/shop#write';
      inquiry.className = 'item-inquiry';
      inquiry.setAttribute('aria-label', item.name + ' 문의');
      inquiry.addEventListener('click', () => {
        inquiryForm.elements.category.value = bootSet.has(id) ? '장화' : '아이템';
        inquiryForm.elements.title.value = `${item.name} 문의`;
        $('#contact-title').focus({preventScroll: true});
      });
      card.append(actions, inquiry);
      grid.append(card);
    }
  }

  filters($('#role-filters'), [['', '전체'], ...Object.entries(roles).map(([key, group]) => [key, group.name]), ['boots', '장화']], value => {
    role = value;
    renderItems();
  });
  $('#item-search').addEventListener('input', renderItems);
  renderItems();
  renderBuild();
}

function showFaq(data) {
  const list = $('#faq-list');
  const more = $('#more-faq');
  let category = '';
  let max = 8;

  function render() {
    const needle = $('#faq-search').value.trim().toLowerCase();
    const shown = data.faq.filter(entry => (!category || entry.category === category)
      && `${entry.question} ${entry.answer}`.toLowerCase().includes(needle));
    $('#faq-status').textContent = shown.length ? `질문 ${shown.length}개` : '검색 결과가 없어요. 아이템 문의를 남겨 주세요.';
    const openIds = new Set([...list.querySelectorAll('details[open]')].map(entry => entry.dataset.id));
    list.replaceChildren();
    for (const entry of shown.slice(0, max)) {
      const details = make('details');
      details.dataset.id = entry.id;
      details.open = openIds.has(entry.id);
      const source = make('a', '근거 확인');
      source.href = data.sources[entry.source];
      details.append(make('summary', entry.question), make('p', entry.answer), source);
      list.append(details);
    }
    more.hidden = max >= shown.length;
  }

  filters($('#faq-filters'), [['', '전체'], ...[...new Set(data.faq.map(entry => entry.category))].map(value => [value, value])], value => {
    category = value;
    max = 8;
    render();
  });
  $('#faq-search').addEventListener('input', () => {
    max = 8;
    render();
  });
  more.addEventListener('click', () => {
    const firstNew = max;
    max += 8;
    render();
    list.children[firstNew]?.querySelector('summary').focus();
  });
  render();
}

fetch('/static/customer-data.json')
  .then(response => {
    if (!response.ok) throw new Error();
    return response.json();
  })
  .then(data => {
    $('#patch-label').textContent = `소환사의 협곡 · ${data.patch} 패치`;
    $('#patch-source').href = data.sources.patch;
    $('#ranking-source').href = data.sources.rank;
    $('#ranking-note').hidden = false;
    showCatalog(data);
    showFaq(data);
    const destination = document.getElementById(location.hash.slice(1));
    if (destination) destination.scrollIntoView();
  })
  .catch(() => {
    $('#catalog-status').textContent = '아이템을 불러오지 못했어요. 페이지를 새로고침해 주세요.';
    $('#faq-status').textContent = 'FAQ를 불러오지 못했어요.';
  });
