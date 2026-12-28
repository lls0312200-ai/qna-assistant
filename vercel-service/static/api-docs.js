'use strict';
const url=location.origin+'/v1/drafts';
const q='주말에도 상담할 수 있나요?';
const examples={
  curl:[
    'curl -X POST '+url,
    '  -H "Authorization: Bearer $QNA_API_KEY"',
    '  -H "Content-Type: application/json"',
    '  -d \''+JSON.stringify({question:q})+'\''
  ].join(' \\\n'),
  python:[
    'import json, os, urllib.request',
    '',
    'req = urllib.request.Request(',
    '    "'+url+'",',
    '    data=json.dumps({"question": "'+q+'"}).encode(),',
    '    headers={',
    '        "Authorization": "Bearer " + os.environ["QNA_API_KEY"],',
    '        "Content-Type": "application/json",',
    '    },',
    ')',
    'with urllib.request.urlopen(req, timeout=60) as response:',
    '    result = json.load(response)',
    '    print(result["draft"] if result["status"] == "draft" else "담당자 검토")'
  ].join('\n'),
  node:[
    '// Node.js 18+ (ES module)',
    'const response = await fetch("'+url+'", {',
    '  method: "POST",',
    '  headers: {',
    '    Authorization: "Bearer " + process.env.QNA_API_KEY,',
    '    "Content-Type": "application/json"',
    '  },',
    '  body: JSON.stringify({question: "'+q+'"}),',
    '  signal: AbortSignal.timeout(60000)',
    '});',
    'if (!response.ok) throw new Error("API " + response.status);',
    'const result = await response.json();',
    'console.log(result.status === "draft" ? result.draft : "담당자 검토");'
  ].join('\n')
};
const snippet=document.querySelector('#snippet');
snippet.textContent=examples.curl;
const buttons=document.querySelectorAll('[data-example]');
for (const b of buttons) b.onclick=()=>{
  snippet.textContent=examples[b.dataset.example];
  buttons.forEach(option=>option.setAttribute('aria-pressed',String(option===b)));
};
const copy=document.querySelector('#copy');
copy.onclick=async()=>{
  try {await navigator.clipboard.writeText(snippet.textContent);copy.textContent='복사 완료';}
  catch {copy.textContent='직접 복사해 주세요';}
  setTimeout(()=>{copy.textContent='코드 복사';},2000);
};
