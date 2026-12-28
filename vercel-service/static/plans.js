'use strict';
const $ = s => document.querySelector(s);
const endpoint = '/api/workspace';
const money = value => value.toLocaleString('ko-KR')+'원';
const fmt = value => value.toLocaleString('ko-KR');
const date = value => new Date(value*1000).toLocaleString('ko-KR');
const params = new URLSearchParams(location.search);
if (location.search) history.replaceState(null,'',location.pathname);
let workspace, catalog;
function node(tag,text,cls='') {
  const n = document.createElement(tag);
  n.textContent = text;
  n.className = cls;
  return n;
}
function message(text, error=false) {
  const box = $('#message');
  box.hidden = !text;
  box.className = error ? 'error' : '';
  box.textContent = text;
}
async function request(path, data) {
  const res = await fetch(endpoint+path, {method:data?'POST':'GET', cache:'no-store',
    headers:data ? {'Content-Type':'application/json','X-CSRF-Token':workspace.csrf} : {},
    body:data ? JSON.stringify(data) : undefined});
  if (res.status===401 && !path) return null;
  const body=await res.json();
  if (!res.ok) throw new Error(typeof body.detail==='string'?body.detail:'요청을 완료하지 못했습니다. 다시 로그인해 주세요.');
  return body;
}
function action(text, fn, cls='') {
  const b=node('button',text,cls);
  b.onclick=async()=>{
    b.disabled=true;
    try { await fn(); } catch(e) { message(e.message,true); }
    finally { b.disabled=false; }
  };
  return b;
}
function sdk() {
  if (window.TossPayments) return Promise.resolve();
  return new Promise((resolve,reject)=>{
    const script=document.createElement('script');
    script.src='https://js.tosspayments.com/v2/standard';
    script.onload=resolve;
    script.onerror=()=>reject(new Error('결제창을 불러올 수 없습니다.'));
    document.head.append(script);
  });
}
async function checkout(code,plan) {
  if (!confirm((catalog.mode==='test'?'[테스트] ':'')+plan.name+' 30일 이용권 '+money(plan.amount)+' 결제를 진행할까요? 자동 갱신되지 않습니다.')) return;
  await sdk();
  const order=await request('/orders',{plan:code});
  if(order.mode!==catalog.mode || order.amount!==plan.amount) throw new Error('판매 조건이 변경됐습니다. 새로고침해 주세요.');
  const toss=window.TossPayments(order.clientKey);
  const payment=toss.payment({customerKey:window.TossPayments.ANONYMOUS});
  const page=location.origin+'/developers/plans';
  try {
    await payment.requestPayment({
      method:'CARD',amount:{currency:'KRW',value:order.amount},orderId:order.orderId,orderName:order.orderName,
      successUrl:page+'?result=success',failUrl:page+'?result=failed',windowTarget:'self'
    });
  } catch {
    message('결제창이 닫혔거나 요청을 완료하지 못했습니다. 주문 내역을 확인하세요.',true);
  }
}
function displayPlans() {
  const mode=catalog.mode;
  $('#availability').textContent=mode==='off'?
    '무료는 지금 시작할 수 있어요. 유료 이용권은 판매 준비 중이며 가격과 한도는 변경될 수 있습니다.':
    mode==='test'?'테스트 결제 환경입니다. 실제 청구와 유료 한도 적용은 없습니다.':'1회 결제로 30일 동안 사용합니다. 자동 갱신이나 초과 청구는 없습니다.';
  const grid=$('#plan-grid');
  grid.replaceChildren();
  for(const [code,p] of Object.entries(catalog.plans)) {
    const current=workspace?.plan===code;
    const card=node('section','', 'card plan '+(current?'selected':''));
    const top=node('div','','title');
    top.append(node('h2',p.name));
    if(current) top.append(node('span','이용 중','badge'));
    else if (p.amount && mode==='off') top.append(node('span','출시 예정','badge muted'));
    const price=node('div','','price');
    price.append(node('strong',money(p.amount)), node('span',p.amount?' / 30일':' / 월'));
    const list=node('ul','');
    for(const text of [(p.amount?'30일 ':'월 ')+fmt(p.monthly_limit)+'건', '시간당 '+fmt(p.hourly_limit)+'건',
      p.budget_krw?'AI 예산 '+money(p.budget_krw):'승인 FAQ 일치 답변', '출처 표시 · 품질 평가']) list.append(node('li',text));
    card.append(top,price,list);
    if (!p.amount || current || !workspace) {
      const link=node('a',workspace?'워크스페이스 열기':p.amount?'로그인하고 확인하기':'무료로 시작하기', 'cta');
      link.href=workspace||p.amount?'/developers':'/developers#register';
      if(!p.amount||current||mode!=='off') card.append(link);
    } else if(mode!=='off' && !workspace.valid_until) {
      card.append(action(mode==='test'?'테스트 결제':'이용권 구매',()=>checkout(code,p),'primary'));
    }
    grid.append(card);
  }
  if (workspace) {
    $('#active').hidden=false;
    $('#current').textContent='현재 이용 중인 요금제 · '+(catalog.plans[workspace.plan]?.name||'맞춤 한도');
    $('#remaining').textContent='남은 호출 '+fmt(Math.max(0,workspace.monthly_limit-workspace.usage.calls))+'건  ·  AI 예산 잔액 '+
      money(Math.max(0,workspace.budget_krw-workspace.usage.estimated_krw))+(workspace.valid_until?'  ·  만료 '+date(workspace.valid_until):'');
  }
}
const labels={confirming:'승인 확인 중',failed:'승인 실패',paid:'결제 완료',tested:'테스트 완료',canceled:'취소'};
async function refresh() {
  workspace=await request('');
  displayPlans();
  if (!workspace) return;
  const history=await request('/orders');
  $('#history').hidden=!history.length;
  $('#orders').replaceChildren();
  for (const order of history) {
    const item=node('div','','row');
    const info=node('div','');
    info.append(node('strong',catalog.plans[order.plan].name+' · '+money(order.amount)+' · '+labels[order.status]),
      node('p',date(order.created)+'  /  '+order.order_id));
    item.append(info);
    if (['confirming','paid','tested'].includes(order.status) && order.mode===catalog.mode) {
      item.append(action('상태 조회',async()=>{
        const result=await request('/orders/'+order.order_id+'/refresh',{});
        message(labels[result.status]);
        await refresh();
      }));
    }
    $('#orders').append(item);
  }
}
async function init() {
  catalog=await request('/plans');
  if(params.get('result')==='success') {
    workspace=await request('');
    try {
      if(!workspace) throw new Error('결제 승인 전에 로그인이 만료되었습니다. 다시 로그인하고 주문 상태를 확인하세요.');
      const result=await request('/orders/confirm',{orderId:params.get('orderId'),amount:Number(params.get('amount')),paymentKey:params.get('paymentKey')});
      message(labels[result.status]+(result.status==='paid'?' · 30일 이용권을 적용했습니다.':''),result.status==='failed');
    } catch(e) { message(e.message,true); }
  } else if(params.get('result')==='failed') message('결제를 완료하지 않았습니다. 주문 내역을 확인하세요.',true);
  await refresh();
}
init().catch(e=>message(e.message,true));
