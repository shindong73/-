(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const secret = new URLSearchParams(location.hash.slice(1)).get('key') || '';
  const STORE = 'view-displayed-headlines-v1';
  // Fixed first-party Cloudflare endpoint; never send credentials to query-provided hosts.
  const LOG_API = new URLSearchParams(location.search).get('logApi') === 'off'
    ? '' : 'https://shindong-news-minute-trigger.kkireutv.workers.dev/caption-log';
  let remote = [], local = [], displayed = [], selected = [], rejected = [];
  let refreshing = false, remoteError = '', remoteLimited = false;
  let scanError = '', scanAt = '', newsSuccessAt = '', scanFailures = [];
  let selectionDiagnostics = {};
  let captionKeyPromise = null;
  const PAGE_SIZE = 15;
  let selectedPage = 1, shownPage = 1, rejectedPage = 1;
  const dateKst = value => {
    const n = Date.parse(value || '');
    return Number.isFinite(n) ? new Date(n).toLocaleString('ko-KR', {
      timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit',
      hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false
    }) : '—';
  };
  const fromBase64 = str => Uint8Array.from(atob(str), c => c.charCodeAt(0));
  const toHex = bytes => [...new Uint8Array(bytes)].map(n => n.toString(16).padStart(2,'0')).join('');
  function localLog() {
    try {
      const data = JSON.parse(localStorage.getItem(STORE) || '[]');
      return Array.isArray(data) ? data.filter(x => x && x.id && x.title && x.started_at && !x.is_test) : [];
    } catch (_) {return [];}
  }
  async function decryptFeed(enc) {
    if (!secret || !crypto.subtle || enc.v !== 1) throw Error('비밀키가 없거나 데이터 형식이 맞지 않습니다.');
    const material = await crypto.subtle.importKey('raw',new TextEncoder().encode(secret),
      'PBKDF2',false,['deriveKey']);
    const key = await crypto.subtle.deriveKey({
      name:'PBKDF2',salt:fromBase64(enc.salt),iterations:210000,hash:'SHA-256'
    },material,{name:'AES-GCM',length:256},false,['decrypt']);
    const bytes=await crypto.subtle.decrypt({
      name:'AES-GCM',iv:fromBase64(enc.iv),tagLength:128
    },key,fromBase64(enc.ct));
    return JSON.parse(new TextDecoder().decode(bytes));
  }
  function captionKey() {
    if (!captionKeyPromise) captionKeyPromise = (async () => {
      const material=await crypto.subtle.importKey('raw',new TextEncoder().encode(secret),
        'PBKDF2',false,['deriveKey']);
      return crypto.subtle.deriveKey({
        name:'PBKDF2',salt:new TextEncoder().encode('obs-caption-log-v1'),
        iterations:210000,hash:'SHA-256'
      },material,{name:'AES-GCM',length:256},false,['encrypt','decrypt']);
    })();
    return captionKeyPromise;
  }
  async function decryptShown(enc) {
    if (enc.v !== 1 || !enc.iv || !enc.ct) throw Error('Invalid encrypted caption');
    const bytes=await crypto.subtle.decrypt({
      name:'AES-GCM',iv:fromBase64(enc.iv),tagLength:128
    },await captionKey(),fromBase64(enc.ct));
    return JSON.parse(new TextDecoder().decode(bytes));
  }
  function cell(row,txt) {
    const td=document.createElement('td');
    td.textContent=String(txt ?? '');
    row.appendChild(td);
    return td;
  }
  function mergeLogs() {
    const unique=new Map();
    // Remote records are authoritative for syncing, but confirm only display start.
    for(const record of remote) unique.set(record.id+'|'+record.started_at,
      {...record,place:'중앙 저장'});
    for(const record of local) {
      const id=record.id+'|'+record.started_at;
      if(!unique.has(id)) unique.set(id,{...record,place:'현재 브라우저'});
    }
    displayed=[...unique.values()].sort((a,b)=>
      Date.parse(b.started_at)-Date.parse(a.started_at));
  }
  function pager(targetId, count, page, setPage) {
    const target=$(targetId);
    target.replaceChildren();
    const pages=Math.ceil(count/PAGE_SIZE);
    if(pages<=1) return;
    const button=(label,n,active=false,disabled=false)=>{
      const el=document.createElement('button');
      el.type='button';
      el.textContent=label;
      el.disabled=disabled;
      if(active) {
        el.classList.add('current-page');
        el.setAttribute('aria-current','page');
      }
      el.addEventListener('click',()=>{setPage(n);render();});
      target.appendChild(el);
    };
    const current=Math.max(1,Math.min(pages,page));
    button('이전',Math.max(1,current-1),false,current===1);
    const shown=new Set([1,pages]);
    for(let i=Math.max(1,current-2);i<=Math.min(pages,current+2);i++) shown.add(i);
    let previous=0;
    for(const n of [...shown].sort((a,b)=>a-b)){
      if(previous && n-previous>1){
        const ellipsis=document.createElement('span');
        ellipsis.textContent='…';
        ellipsis.setAttribute('aria-hidden','true');
        target.appendChild(ellipsis);
      }
      button(String(n),n,n===current);
      previous=n;
    }
    button('다음',Math.min(pages,current+1),false,current===pages);
  }
  function render() {
    const q=$('query').value.trim().toLowerCase();
    const filtered=displayed.filter(r => !q ||
      String(r.title||'').toLowerCase().includes(q) ||
      String(r.source||'').toLowerCase().includes(q));
    shownPage=Math.min(Math.max(1,shownPage),Math.max(1,Math.ceil(filtered.length/PAGE_SIZE)));
    const shown=$('shown');
    shown.replaceChildren();
    for(const r of filtered.slice((shownPage-1)*PAGE_SIZE,shownPage*PAGE_SIZE)) {
      const tr=document.createElement('tr');
      cell(tr,dateKst(r.started_at));
      cell(tr,r.source || '—');
      cell(tr,r.title);
      cell(tr,(Number(r.planned_duration_seconds)||30)+'초');
      cell(tr,r.place);
      shown.appendChild(tr);
    }
    if (!filtered.length) {
      const tr=document.createElement('tr');
      const td=cell(tr,'표시된 자막 기록이 없습니다.');
      td.colSpan=5; shown.appendChild(tr);
    }
    pager('shown-pages',filtered.length,shownPage,n=>{shownPage=n;});
    // The encrypted feed also carries an immutable server-selection trail.
    // Unlike the display log, selection is NOT proof that OBS showed it.
    const selectedRows=selected.filter(r => !q ||
      String(r.title||'').toLowerCase().includes(q) ||
      String(r.source||'').toLowerCase().includes(q));
    selectedPage=Math.min(Math.max(1,selectedPage),Math.max(1,Math.ceil(selectedRows.length/PAGE_SIZE)));
    const selectedBody=$('selected');
    selectedBody.replaceChildren();
    const displayedIds=new Set(displayed.map(r=>r.id));
    for(const r of selectedRows.slice((selectedPage-1)*PAGE_SIZE,selectedPage*PAGE_SIZE)) {
      const tr=document.createElement('tr');
      cell(tr,dateKst(r.detected_at || r.published_at));
      cell(tr,r.source || '—');
      cell(tr,r.title);
      cell(tr,displayedIds.has(r.id) ? '자막 표시 시작 확인' : '서버 선정 · 자막 표시 미확인');
      selectedBody.appendChild(tr);
    }
    if(!selectedRows.length) {
      const tr=document.createElement('tr');
      const td=cell(tr,'서버가 선정한 속보 기록이 없습니다.');
      td.colSpan=4; selectedBody.appendChild(tr);
    }
    pager('selected-pages',selectedRows.length,selectedPage,n=>{selectedPage=n;});
    // An encrypted, deduplicated audit of what automated RSS rejected.
    // Korean date (UTC+09:00) is deliberately computed from the article
    // publication time, not the last GitHub run's wall-clock time.
    const dayKst = value => {
      const stamp=Date.parse(value || '');
      return Number.isFinite(stamp)
        ? new Date(stamp + 9*3600000).toISOString().slice(0,10) : '';
    };
    const today=dayKst(new Date().toISOString());
    const rejectedRows=rejected.filter(r => dayKst(r.published_at)===today)
      .filter(r=> !q || String(r.title||'').toLowerCase().includes(q) ||
        String(r.source||'').toLowerCase().includes(q) ||
        String(r.reason||'').toLowerCase().includes(q));
    rejectedPage=Math.min(Math.max(1,rejectedPage),
      Math.max(1,Math.ceil(rejectedRows.length/PAGE_SIZE)));
    const rejectedBody=$('rejected');
    rejectedBody.replaceChildren();
    for(const r of rejectedRows.slice((rejectedPage-1)*PAGE_SIZE,
                                      rejectedPage*PAGE_SIZE)){
      const tr=document.createElement('tr');
      cell(tr,dateKst(r.published_at));
      cell(tr,r.source || '—');
      cell(tr,r.title);
      cell(tr,r.reason || '미분류');
      rejectedBody.appendChild(tr);
    }
    if(!rejectedRows.length){
      const tr=document.createElement('tr');
      const td=cell(tr,'오늘 기록된 제외 기사가 없습니다. 이 기록은 기능 배포 이후부터 누적됩니다.');
      td.colSpan=4; rejectedBody.appendChild(tr);
    }
    pager('rejected-pages',rejectedRows.length,rejectedPage,n=>{rejectedPage=n;});
    $('selected-count').textContent=selected.length+'건';
    $('shown-count').textContent=displayed.length+'건';
    $('remote-count').textContent=remote.length+'건';
    $('export').disabled=!displayed.length;
    const localOnly=displayed.filter(x=>x.place==='현재 브라우저').length;
    const notes=[];
    if(!LOG_API) notes.push('중앙 기록 연동이 설정되지 않아 이 브라우저의 표시 기록만 확인할 수 있습니다. OBS 브라우저 소스와 기록이 공유되지 않을 수 있습니다.');
    else if(remoteError) notes.push('중앙 기록 주의: '+remoteError+(remote.length?' (마지막 정상 기록 유지)':''));

    else notes.push('중앙 저장 기록 조회 성공. OBS 자막 화면에 표시가 시작된 기록이며 실제 생방송 송출 증명은 아닙니다.');
    if(remoteLimited) notes.push('최근 500건만 조회했습니다. 이전 기록은 조회 범위 밖에 있습니다.');
    if(localOnly) notes.push('현재 브라우저에만 남은 기록 '+localOnly+'건.');
    if(scanError) notes.push('수집 상태 확인 실패: '+scanError);
    else {
      if(scanAt && Date.now()-Date.parse(scanAt)>30*60000)
        notes.push('뉴스 서버 수집이 30분 이상 갱신되지 않았습니다.');
      if(scanFailures.length) notes.push('최근 수집 작업에 오류 '+scanFailures.length+'건이 있습니다.');
      if(Number.isFinite(selectionDiagnostics.rss_sources_ok)) {
        const stat=selectionDiagnostics;
        notes.push('최근 자동 수집: RSS 경로 '+stat.rss_sources_ok+'개 성공, '+
          '방송용 후보 '+(Number(stat.candidate_articles)||0)+'건, 새 선정 '+
          (Number(stat.newly_selected)||0)+'건.');
        if(stat.rss_sources_ok>0 && !stat.candidate_articles)
          notes.push('자동 수집은 정상이나 최근 검색 기사 중 필터·재작성 기준을 통과한 뉴스가 없습니다.');
      }
      if(newsSuccessAt && Date.now()-Date.parse(newsSuccessAt)>30*60000)
        notes.push('뉴스 RSS 수집 성공이 30분 이상 확인되지 않았습니다.');
    }
    $('status').textContent=notes.join(' ');
  }
  // Spreadsheet applications may execute formulas from untrusted article titles.
  // Force formula-looking values to plain text before quoting for CSV.
  function csvCell(value) {
    const raw=String(value ?? '');
    const safe=/^[\s\u200B-\u200D\uFEFF]*[=+\-@]/.test(raw) ? "'" + raw : raw;
    return '"' + safe.replaceAll('"','""') + '"';
  }
  function exportCsv() {
    const rows=[['표시 시작(KST)','언론사','화면에 표시된 자막','예정 시간(초)','기록 위치'],
      ...displayed.map(x=>[dateKst(x.started_at),x.source||'',x.title,
        x.planned_duration_seconds||30,x.place])];
    const csv='\uFEFF'+rows.map(r=>r.map(csvCell).join(',')).join('\r\n');
    const link=document.createElement('a');
    const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
    link.href=url;link.download='obs-actual-displayed-captions.csv';link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  // Time out both response headers and body. Preserve the previous successful
  // snapshot if either service stalls, and never keep refresh locked forever.
  async function fetchJsonWithTimeout(url, options = {}, timeoutMs = 10000) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, {...options, signal:controller.signal});
      if (!response.ok) throw Error('HTTP '+response.status);
      return await response.json();
    } catch (error) {
      if (controller.signal.aborted) throw Error('서버 응답 시간 초과 (새로고침으로 재시도)');
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }
  async function loadRemote() {
    remoteError='';
    if(!LOG_API) { remote=[]; return; }
    if(!secret) {remoteError='비밀키가 없습니다.';return;}
    try {
      const hash=toHex(await crypto.subtle.digest('SHA-256',
        new TextEncoder().encode(secret)));
      const data=await fetchJsonWithTimeout(LOG_API,{
        mode:'cors',cache:'no-store',headers:{Authorization:'Bearer '+hash}
      });
      if(!Array.isArray(data.entries)) throw Error('잘못된 기록 형식');
      const displayEntries=data.entries.filter(entry=>entry.iv?.length!==24);
      const values=await Promise.all(displayEntries.map(async entry => {
        try {
          const row=await decryptShown(entry);
          return row && row.id && row.title && row.started_at ? row : null;
        } catch (_) {return null;}
      }));
      // Only replace the last good snapshot after a successful fetch.
      remote=values.filter(Boolean);
      remoteLimited=!!data.has_more;
      const unreadable=displayEntries.length-remote.length;
      if(unreadable) remoteError='복호화할 수 없는 중앙 기록 '+unreadable+'건을 제외했습니다.';
    } catch(e) {remoteError=e?.message || '연결 오류';}
  }
  async function loadScan() {
    scanError='';
    if(!secret) {scanError='암호화 키가 없습니다.';return;}
    try {
      const envelope=await fetchJsonWithTimeout('./data/payload.enc.json?v='+Date.now(),{cache:'no-store'});
      const data=await decryptFeed(envelope);
      scanAt=data.last_scan_at || data.generated_at || '';
      newsSuccessAt=data.last_news_source_success_at || '';
      scanFailures=Array.isArray(data.last_check_errors) ? data.last_check_errors : [];
      selectionDiagnostics=data.selection_diagnostics && typeof data.selection_diagnostics==='object'
        ? data.selection_diagnostics : {};
      // Keep the authoritative selected feed separate from actual display logs.
      // The collection trail is visible even if the optional KV binding is absent.
      rejected=(Array.isArray(data.rejection_log) ? data.rejection_log : [])
        .filter(x=>x && x.id && x.title && x.reason && x.published_at)
        .sort((a,b)=>Date.parse(b.published_at)-Date.parse(a.published_at));
      selected=(Array.isArray(data.delivery_log) ? data.delivery_log : [])
        .filter(x=>x && x.id && x.title && !x.is_test)
        .sort((a,b)=>Date.parse(b.detected_at || b.published_at) -
                     Date.parse(a.detected_at || a.published_at));
    } catch(e) {scanError=e?.message || '연결 오류';}
  }
  async function refresh() {
    if(refreshing) return;
    refreshing=true;
    $('status').textContent='실제 자막 표시 기록 확인 중…';
    try {
      local=localLog();
      await Promise.all([loadRemote(),loadScan()]);
      mergeLogs();
      $('server-scan-at').textContent=dateKst(scanAt);
      $('news-success-at').textContent=dateKst(newsSuccessAt);
      $('checked-at').textContent=dateKst(new Date().toISOString());
      render();
    } catch (_) {
      $('status').textContent='기록창 처리 오류가 발생했습니다. 새로고침으로 재시도하세요.';
    } finally {
      refreshing=false;
    }
  }
  $('query').addEventListener('input',()=>{
    selectedPage=1; shownPage=1; rejectedPage=1; render();
  });

  // Section commands share the authenticated encrypted transport with display
  // events. A 16-byte IV and domain-specific AAD keep the two types distinct.
  const sectionStore='news-sections-v1';
  const encText=new TextEncoder();
  const base64=bytes=>btoa(String.fromCharCode(...bytes));
  const list=$('sec-list'), lines=$('sec-lines'), gap=$('sec-gap'), loop=$('sec-loop');
  const nameInput=$('sec-name'), feedback=$('sec-feedback');
  const message=text=>{feedback.textContent=text;};
  const drafts=new Map();
    const exclusiveTag = /[\[［【(（]\s*단독(?:\s*보도)?\s*[\]］】)）]/;
  const excludedPartyTopic = /조국\s*혁신당|혁신당/;
  const excludedElectionTopic = /선\s*관\s*위|선거\s*관리\s*위원회|부정\s*선거|선거\s*(?:조작|부정)|(?:사전\s*)?(?:투표|개표|투표지|투표함)\s*(?:조작|부정)|(?:조작|부정)\s*(?:투표|개표|투표지|투표함)/;
  const minorLocalPost = /경제자유구역청(?:장)?|부시장|부지사|부군수|부구청장|(?:시청|도청|군청|구청).{0,35}?(?:국장|과장|실장|본부장|센터장|사업소장)|(?:도시|관광|시설관리|교통|환경|개발|문화|체육)\s*(?:공사|공단|재단).{0,18}?(?:이사장|사장|대표|원장|본부장)|(?:시|도|군|구)\s*(?:산하|소속).{0,30}?(?:국장|과장|실장|본부장|센터장|이사장|사장|대표)/;
  const personnelAction = /사의|사표|사직서|사퇴|사임|경질|해임|교체|발탁|내정|지명|임명/;
  function excludedHeadline(text) {
    return exclusiveTag.test(text) || excludedElectionTopic.test(text) ||
      excludedPartyTopic.test(text) ||
      (personnelAction.test(text) && minorLocalPost.test(text));
  }

  function sectionRows(){
    return lines.value.split(/\r?\n/).map(x=>x.replace(/^\s*\[\s*속보\s*\]\s*/,'').trim().replace(/\s+/g,' ')).filter(Boolean);
  }
  const sectionLimit=850;
  const wireSize=bytes=>4*Math.ceil((bytes.length+16)/3);
  async function packSection(value){
    const raw=encText.encode(JSON.stringify(value));
    if(wireSize(raw)<=sectionLimit || typeof CompressionStream==='undefined')return raw;
    const stream=new Blob([raw]).stream().pipeThrough(new CompressionStream('gzip'));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }
  let summaryVersion=0;
  async function summarize(){
    const version=++summaryVersion;
    const rows=sectionRows();
    $('sec-summary').textContent=rows.length+'건 · 한 바퀴 '+rows.length*Number(gap.value)+'초 · '+(loop.checked?'반복':'한 번 재생');
    const label=$('sec-summary');
    try{
      const bytes=await packSection([rows,Number(gap.value),loop.checked]);
      if(version!==summaryVersion)return;
      const size=wireSize(bytes);
      label.textContent+=' · '+(bytes[0]===31?'압축 후 ':'')+'전송 '+size+'/'+sectionLimit+
        (size>sectionLimit?' · 용량 초과':' · 잔여 '+(sectionLimit-size));
    }catch(_){if(version===summaryVersion)label.textContent+=' · 용량 계산 실패';}
  }
  for(const el of [lines,gap,loop]) el.addEventListener('input',summarize);
  summarize();
  function options(selected){
    list.length=1;
    for(const name of drafts.keys()) list.add(new Option(name,name));
    list.value=selected;
  }
  list.onchange=()=>{
    const [rows,seconds,repeat]=drafts.get(list.value)||[[],25,true];
    nameInput.value=list.value; lines.value=rows.join('\n'); gap.value=seconds; loop.checked=repeat;
    summarize();
  };
  async function seal(value,domain,bytes=encText.encode(JSON.stringify(value))){
    const iv=crypto.getRandomValues(new Uint8Array(16));
    const ct=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:encText.encode(domain)},
      await captionKey(),bytes);
    return {iv:base64(iv),ct:base64(new Uint8Array(ct))};
  }
  async function restoreDrafts(){
    const raw=localStorage.getItem(sectionStore);
    if(!raw)return;
    const box=JSON.parse(raw);
    const data=await crypto.subtle.decrypt({name:'AES-GCM',iv:fromBase64(box.iv),additionalData:encText.encode(sectionStore)},
      await captionKey(),fromBase64(box.ct));
    for(const [k,v] of JSON.parse(new TextDecoder().decode(data)))drafts.set(k,v);
    options('');
  }
  const ready=restoreDrafts().catch(()=>{message('저장본을 열 수 없습니다. 주소의 키를 확인하세요.');return false;});
  function readSection(){
    const rows=sectionRows(), seconds=Number(gap.value);
    if(!rows.length||rows.some(x=>x.length>200||/[\x00-\x1f\x7f]/.test(x)))throw Error('한 줄당 1~200자로 입력하세요.');
    if(rows.some(x=>excludedHeadline(x)||/북한|미사일|탄도탄|발사체|ICBM|SLBM/i.test(x)))throw Error('제외 주제가 포함되어 있습니다.');
    if(!Number.isInteger(seconds)||seconds<5||seconds>300)throw Error('간격은 5~300초 사이의 정수로 입력하세요.');
    return [rows,seconds,loop.checked];
  }
  async function changeDraft(remove){
    try{
      if(!secret||await ready===false)throw Error('저장 키를 확인하세요.');
      const name=remove?list.value:nameInput.value.trim();
      if(!name)throw Error('섹션 이름을 입력하거나 저장본을 선택하세요.');
      const copy=new Map(drafts);
      if(remove){if(!confirm(name+' 저장본을 삭제할까요?'))return;copy.delete(name);}
      else copy.set(name,readSection());
      localStorage.setItem(sectionStore,JSON.stringify(await seal([...copy],sectionStore)));
      drafts.clear();for(const [k,v] of copy)drafts.set(k,v);
      options(remove?'':name);message(remove?'저장본을 삭제했습니다.':'저장했습니다. 송출 중인 내용은 그대로입니다.');
    }catch(e){message(e.message);}
  }
  $('sec-save').onclick=()=>changeDraft(false);
  $('sec-delete').onclick=()=>changeDraft(true);
  async function command(stop){
    const send=$('sec-send'), end=$('sec-stop');
    send.disabled=end.disabled=true;
    try{
      if(!secret||!LOG_API)throw Error('중앙 기록 연결과 주소의 키를 확인하세요.');
      const section=stop?null:readSection();
      const started_at=new Date().toISOString();
      const bytes=await packSection(section);
      if(wireSize(bytes)>sectionLimit){
        message('전송 전 용량 초과 ('+wireSize(bytes)+'/'+sectionLimit+'). '+(typeof CompressionStream==='undefined'?'압축을 지원하는 최신 브라우저에서 열어 주세요.':'문구를 줄이거나 나눠 주세요.'));
        return;
      }
      const box=await seal(section,'section-v1:'+started_at,bytes);
      const hash=toHex(await crypto.subtle.digest('SHA-256',encText.encode(secret)));
      message('명령 전송 중…');
      const result=await fetchJsonWithTimeout(LOG_API,{method:'POST',mode:'cors',cache:'no-store',
        headers:{Authorization:'Bearer '+hash,'Content-Type':'application/json'},
        body:JSON.stringify({v:1,id:toHex(crypto.getRandomValues(new Uint8Array(32))),started_at,...box})});
      if(!result.saved)throw Error('저장 응답을 확인하지 못했습니다.');
      message((stop?'종료':section[0].length+'건 단독 송출')+' 명령이 저장됐습니다. 송출 화면 반영을 확인하세요.');
    }catch(e){message('전송 결과를 확인할 수 없습니다. '+e.message);}
    finally{send.disabled=end.disabled=false;}
  }
  $('sec-send').onclick=()=>command(false);
  $('sec-stop').onclick=()=>command(true);
  $('manual-open').addEventListener('click',async()=>{
    const title=$('manual-caption-text').value.trim().replace(/\s+/g,' ');
    const feedback=$('manual-feedback');
    if(Array.from(title).length<1 || Array.from(title).length>200){
      feedback.textContent='문구를 1~200자로 입력해 주세요.';
      return;
    }
    if(/\[\s*단독\s*\]|선\s*관\s*위|선거\s*관리\s*위원회|부정\s*선거|조국\s*혁신당|혁신당|북한|미사일/i.test(title)){
      feedback.textContent='현재 제외하도록 설정된 주제는 수동 속보에도 입력할 수 없습니다.';
      return;
    }
    // Open synchronously during the click to avoid popup blockers after
    // awaiting Clipboard API permission.
    window.open('https://github.com/shindong73/-/actions/workflows/refresh.yml',
      '_blank','noopener,noreferrer');
    try {
      await navigator.clipboard.writeText(title);
      feedback.textContent='문구를 복사했습니다. GitHub에서 task: manual을 선택하고 caption_text에 붙여넣은 뒤 Run workflow를 누르세요.';
    } catch (_) {
      $('manual-caption-text').focus();
      $('manual-caption-text').select();
      feedback.textContent='클립보드 사용이 제한돼 문구를 선택했습니다. 직접 복사해 GitHub caption_text에 붙여넣어 주세요.';
    }
  });
  $('refresh').addEventListener('click',refresh);
  $('diagnose-view').addEventListener('click',()=>{
    // The secret remains in the fragment, never in the URL query or referrer.
    // Diagnosis never plays a caption or registers a display-start event.
    window.open('./view.html?diagnose=1'+location.hash,'_blank','noopener,noreferrer');
  });
  $('export').addEventListener('click',exportCsv);
  refresh();
  // Stay within Cloudflare KV free-list quota; manual refresh stays immediate.
  setInterval(() => { if (!document.hidden) refresh(); },180000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
})();
