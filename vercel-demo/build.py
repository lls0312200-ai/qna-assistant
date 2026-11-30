"""Build the browser-only Vercel demo from the existing application assets."""

import csv
import json
import shutil
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / 'dist'
(OUT / 'static').mkdir(parents=True, exist_ok=True)
(OUT / 'shop' / 'static').mkdir(parents=True, exist_ok=True)

with (ROOT / 'data' / 'knowledge.csv').open(encoding='utf-8-sig', newline='') as source:
    faqs = list(csv.DictReader(source))
with (ROOT / 'data' / 'demo_questions.csv').open(encoding='utf-8-sig', newline='') as source:
    inquiries = list(csv.DictReader(source))
questions = inquiries[:6] + [row for row in inquiries if row['id'].startswith('P')]

seed = json.dumps({'faqs': faqs, 'questions': questions}, ensure_ascii=False)
(OUT / 'static' / 'demo-seed.js').write_text('window.QNA_DEMO_SEED = ' + seed + ';\n', encoding='utf-8')
for name in ('style.css', 'dashboard.css', 'onboarding.css', 'onboarding.js'):
    shutil.copyfile(ROOT / 'static' / name, OUT / 'static' / name)
for name in ('demo.js', 'demo.css'):
    shutil.copyfile(HERE / name, OUT / 'static' / name)

index = (ROOT / 'static' / 'index.html').read_text(encoding='utf-8')
index = index.replace('<title>문의 데스크 · Q&A Assistant</title>', '<title>문의 데스크 · 체험 데모</title>')
index = index.replace('  <script src="/static/onboarding.js?v=3" defer></script>',
                      '  <link rel="stylesheet" href="/static/demo.css">\n'
                      '  <script src="/static/demo-seed.js" defer></script>\n'
                      '  <script src="/static/demo.js?v=2" defer></script>\n'
                      '  <script src="/static/onboarding.js?v=3" defer></script>')
index = index.replace('/static/app.js?v=4', '/static/app.js?v=6')
index = index.replace('href="/admin"', 'href="https://qna-assistant.vercel.app/admin"')
index = index.replace('  <script src="/static/reference-drafts.js?v=2" defer></script>\n', '')
index = index.replace('로컬 작업 공간', '브라우저 체험 공간').replace('모의 게시판</span>', '체험 데모</span>')
index = index.replace('로그아웃</button>', '데모 초기화</button>')
index = index.replace('<main id="content"', '<div class="demo-banner"><span>체험 데모 · 예시 답변을 사용하며, 입력 내용은 이 브라우저에 저장됩니다.</span><a href="/shop/" target="_blank" rel="noopener">MORU 체험 사이트</a><a href="https://qna-assistant.vercel.app/">운영 서비스 열기</a></div><main id="content"')
index = index.replace('모의 사이트에서 안전하게 검증하는 답변 워크플로', 'FAQ와 누적된 승인 답변을 근거로 이어지는 고객 응대')
(OUT / 'index.html').write_text(index, encoding='utf-8')

app = (ROOT / 'static' / 'app.js').read_text(encoding='utf-8')
replacements = {
    "await renderConnectionWizard(root,params)": "await renderDemoConnection(root,params)",
    "await renderSettings(root,params)": "await renderDemoSettings(root)",
    'API 키 미설정 시 결론과 이유를 조합한 모의 템플릿을 사용합니다.': '체험 데모에서는 입력한 결론과 이유를 조합한 예시 초안을 만듭니다.',
    '게시 대상은 로컬 모의 Q&A입니다.': '게시 대상은 이 브라우저의 MORU 데모입니다.',
    '등록·수정·답변은 이 PC의 모의 게시판에만 저장됩니다. 기존 예제 답변은 가상의 서비스 안내입니다.': '등록·수정·답변은 이 브라우저에 저장됩니다. MORU 고객사이트에서도 같은 내용을 확인할 수 있습니다.',
    "statusLine('주기 확인', `${Math.round((data.poll_seconds || 1800) / 60)}분마다`)": "statusLine('데이터 보관', '이 브라우저')",
    "const evaluation = panel('자동 답변 평가', '');": "const evaluation = panel('데모 자동 답변', '');",
    "badge(passed ? 'active' : 'review', passed ? '평가 통과' : '평가 확인 필요'),": "badge(data.auto_enabled ? 'active' : 'review', data.auto_enabled ? '예시 자동 답변 켜짐' : '예시 자동 답변 꺼짐'),",
    "link('평가 및 자동화 설정 →'": "link('데모 자동화 설정'",
}
for before, after in replacements.items():
    assert before in app, f'Demo build needs updating for changed application text: {before}'
    app = app.replace(before, after)
(OUT / 'static' / 'app.js').write_text(app, encoding='utf-8')

shop = (ROOT / 'mock_shop' / 'static' / 'index.html').read_text(encoding='utf-8')
shop = shop.replace('href="/static/', 'href="/shop/static/').replace('src="/static/', 'src="/shop/static/')
shop = shop.replace('  <script src="/shop/static/app.js" defer></script>',
                    '  <script src="/static/demo-seed.js" defer></script>\n'
                    '  <script src="/static/demo.js" defer></script>\n'
                    '  <script src="/shop/static/app.js" defer></script>')
shop = shop.replace('href="/"', 'href="/shop/"').replace('http://127.0.0.1:8765/', '/')
shop = shop.replace('수업용 모의 쇼핑몰입니다. 실제 주문·결제는 처리하지 않습니다.',
                    '체험용 쇼핑몰 · 문의는 이 브라우저에 저장됩니다. 개인정보는 입력하지 마세요.')
shop = shop.replace('로컬 시연용', '브라우저 체험용')
(OUT / 'shop' / 'index.html').write_text(shop, encoding='utf-8')
for name in ('app.js', 'style.css'):
    shutil.copyfile(ROOT / 'mock_shop' / 'static' / name, OUT / 'shop' / 'static' / name)
shutil.copyfile(HERE / 'vercel.json', OUT / 'vercel.json')
shutil.copyfile(HERE / '.vercelignore', OUT / '.vercelignore')
print(f'Built browser demo with {len(faqs)} FAQs at {OUT}')
