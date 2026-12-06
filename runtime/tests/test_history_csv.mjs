import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {dirname,join} from 'node:path';
import {fileURLToPath} from 'node:url';

const root=join(dirname(fileURLToPath(import.meta.url)),'..','web');
const source=readFileSync(join(root,'history.js'),'utf8');
const start=source.indexOf('  function csvCell(value) {');
const end=source.indexOf('  function exportCsv() {',start);
assert.ok(start>=0 && end>start, 'CSV escaping function missing');
const csvCell=new Function(source.slice(start,end)+'return csvCell;')();
assert.equal(csvCell('normal " quote'), '"normal "" quote"');
for(const input of ['=HYPERLINK("https://phishing.example")','+CMD','-1+3','@SUM(1,2)','\t=2+2','  =2+2']) {
  const result=csvCell(input);
  assert.ok(result.startsWith('"\''), 'unsafe CSV spreadsheet formula: '+input);
}
assert.equal(csvCell('국회 예산안 통과'),'"국회 예산안 통과"');
assert.ok(source.includes('마지막 정상 기록 유지'), 'Remote failure should retain previous records');
assert.ok(source.includes('last_news_source_success_at'), 'RSS heartbeat must be monitored');
assert.ok(source.includes('Array.isArray(data.delivery_log)'), 'Selected headlines must load from encrypted server feed');
assert.ok(source.includes("const displayedIds=new Set(displayed.map(r=>r.id))"), 'Server selection and actual captions must be reconciled');
const html=readFileSync(join(root,'history.html'),'utf8');
assert.ok(html.includes('id="selected"'), 'Selected headlines need a separate audit table');
assert.ok(html.includes('id="shown"'), 'Actual displayed captions need a separate table');
assert.ok(html.includes('id="rejected"') && html.includes('id="rejected-pages"'),
  'Encrypted rejection audit must have a separate paginated table');
assert.ok(source.includes('Array.isArray(data.rejection_log)'),
  'Rejected titles must load only from decrypted private feed');
assert.ok(source.includes('pager(\'rejected-pages\''),
  'Rejected article table must paginate for long audit histories');
assert.ok(html.includes('오늘 자동 수집에서 제외된 기사'),
  'Audit panel must explicitly distinguish excluded articles from selected news');
assert.ok(html.includes('id="selected-pages"') && html.includes('id="shown-pages"'),
  'Both server selected and actual shown captions must have independent page controls');
assert.ok(source.includes('const PAGE_SIZE = 15;'), 'Paginate audit results 15 per page');
assert.ok(source.includes('filtered.slice((shownPage-1)*PAGE_SIZE,shownPage*PAGE_SIZE)'),
  'Limit actual displayed caption table to the current page');
assert.ok(source.includes('selectedRows.slice((selectedPage-1)*PAGE_SIZE,selectedPage*PAGE_SIZE)'),
  'Limit server selection table to the current page');
assert.ok(source.includes("pager('selected-pages'") && source.includes("pager('shown-pages'"),
  'Both tables have working previous/next page buttons');
assert.ok(html.includes('id="manual-caption-text"') && html.includes('id="manual-open"'),
  'History site must show operator caption entry and GitHub submission handoff');
assert.ok(source.includes('actions/workflows/refresh.yml') &&
          source.includes('navigator.clipboard.writeText(title)'),
  'Only a GitHub-authenticated workflow can submit operator-entered captions');

console.log('CSV formula safety and history-state regression tests OK');

const timeoutStart=source.indexOf('  async function fetchJsonWithTimeout(');
const timeoutEnd=source.indexOf('  async function loadRemote()',timeoutStart);
assert.ok(timeoutStart>=0 && timeoutEnd>timeoutStart);
const createFetch=new Function('fetch',source.slice(timeoutStart,timeoutEnd)+'return fetchJsonWithTimeout;');
const stalled=createFetch((_url,opts)=>new Promise((_resolve,reject)=>{
  opts.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true});
}));
await assert.rejects(stalled('https://example.invalid',{},5),/서버 응답 시간 초과/);
const stalledBody=createFetch(async (_url,opts)=>({ok:true,json:()=>new Promise((_resolve,reject)=>{
  opts.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true});
})}));
await assert.rejects(stalledBody('https://example.invalid',{},5),/서버 응답 시간 초과/);
const successful=createFetch(async()=>({ok:true,json:async()=>({entries:[]})}));
assert.deepEqual(await successful('https://example.invalid',{},100),{entries:[]});
const failed=createFetch(async()=>({ok:false,status:503}));
await assert.rejects(failed('https://example.invalid'),/HTTP 503/);
assert.ok(source.includes('fetchJsonWithTimeout(LOG_API') && source.includes("fetchJsonWithTimeout('./data/payload.enc.json"));
console.log('History request timeout and retry safety tests OK');
