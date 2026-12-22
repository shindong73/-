import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {dirname,join} from "node:path";
import {fileURLToPath} from "node:url";
import {runInNewContext} from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "web");
const source = readFileSync(join(root, "view.js"), "utf8");
const first = source.indexOf("  const foreignHeadline = ");
const last = source.indexOf("  function show(item) {", first);
assert(first >= 0 && last > first, "broadcast eligibility section missing");
const allowed = runInNewContext(
  "(() => {" + source.slice(first, last) + " return allowBroadcast; })()"
);

assert.equal(allowed({
  kind:"politics",
  title:"새 후보자 다섯 명 발표",
  source_title:"[속보] 청와대 국정원장 강금실 지명"
}),true, "broadcast rewrite without an actor must not drop approved domestic news");
assert.equal(allowed({
  kind:"politics",
  title:"보건복지부가 지원 대상 확대 발표",
  source_title:"보건복지부, 지원 대상 확대 발표"
}),true, "verified national-ministry policy coverage should reach OBS");

assert.equal(allowed({
  kind:"politics",
  title:"국토교통부가 주택 공급계획 공개",
  source_title:"국토교통부, 주택 공급계획 공개"
}),true, "major national policy news should not be blocked by viewer");


assert.equal(allowed({
  kind:"politics",
  title:"이용철 법무부 장관 후보자 청문보고서, 국회 법사위에서 여당 주도로 채택",
  source_title:"법사위, 與 주도로 이용철 법무 후보자 청문보고서 채택",
  source:"MBC"
}), true, "confirmed law committee hearing-report adoption must pass OBS gate");
assert.equal(allowed({
  kind:"politics",
  title:"이용철 법무부 장관 후보자 청문보고서, 국회 법사위에서 여당 주도로 채택",
  source_title:"[단독] 법사위, 與 주도로 이용철 법무 후보자 청문보고서 채택",
  source:"MBC"
}), false, "exclusive report ban still overrides hearing event");
assert.equal(allowed({
  kind:"politics",
  title:"이용철 법무부 장관 후보자 청문보고서, 국회 법사위에서 채택",
  source_title:"법사위, 조국혁신당 주도로 이용철 법무 후보자 청문보고서 채택",
  source:"MBC"
}), false, "excluded party reports must stay blocked");

assert.equal(allowed({
  kind:"politics",
  title:"이 대통령, 이용철 법무장관 임명안 재가…3개월 공백 해소",
  source_title:"[속보] 이 대통령, 이용철 법무장관 임명안 재가‥공백 석 달여 만",
  source:"MBC"
}),true,"November 29 confirmed ministerial appointment must pass OBS viewer filters");
assert.equal(allowed({
  kind:"politics",
  title:"이 대통령, 이용철 법무장관 임명안 재가",
  source_title:"[속보] 李대통령, 이용철 법무부 장관 임명안 재가",
  source:"연합뉴스"
}),true,"Yonhap Sino-Korean presidential approval must be displayable");

assert.equal(allowed({
  kind:"politics",
  title:"최민희 중징계 처분, 당 윤리심판원 의결",
  source_title:'[속보] 민주 윤리심판원 "최민희, 당 품위 훼손‥중징계 의결"',
  source:"MBC"
}), true, "formally adopted high-profile ethics sanction must reach OBS");
assert.equal(allowed({
  kind:"politics",
  title:"최민희 중징계 처분, 당 윤리심판원 의결",
  source_title:'[단독] 민주 윤리심판원 "최민희, 당 품위 훼손‥중징계 의결"',
  source:"MBC"
}), false, "exclusive-label ban remains active for disciplinary news");

assert.equal(allowed({
  kind:"politics",
  title:"이재명 대통령, 김용범에 자본시장 개혁 전권 부여…핵심 국정과제로 강조",
  source_title:"[속보]李대통령 “김용범에 자본시장 개혁 전권 부여…핵심 국정과제”",
  source:"연합뉴스"
}),true, "Lee president direct capital-market reform quote must reach OBS");
assert.equal(allowed({
  kind:"politics",
  title:"이 대통령, 핵심지역 집값 하락 진단…전월세 장기 안정 전망",
  source_title:'[속보] 李대통령 "핵심지 부동산 놀랄 정도 떨어져…전월세 장기적 안정"',
  source:"연합뉴스"
}),true, "fresh president housing quote safely paraphrased by collector passes OBS validation");
assert.equal(allowed({
  kind:"politics",
  title:"이 대통령, 핵심지역 집값 하락 진단…전월세 장기 안정 전망",
  source_title:'[단독] 李대통령 "핵심지 부동산 놀랄 정도 떨어져…전월세 장기적 안정"',
  source:"연합뉴스"
}),false, "exclusive-source tag still blocks housing quotes");

assert.equal(allowed({
  kind:"politics",
  title:"오늘 밤 특보 임의 표시",
  source_title:"",
  source:"직접 입력",is_manual:true,id:"manual-test-a"
}),true, "GitHub-authenticated user authored headline needs no publisher rewrite");
assert.equal(allowed({
  kind:"politics", title:"미국 의회, 예산안 최종 의결", source_title:"",
  source:"직접 입력",is_manual:true,id:"manual-international"
}),true,"authenticated manual caption is independent of the automatic geographic filter");
assert.equal(allowed({
  kind:"politics", title:"미국 의회, 예산안 최종 의결",
  source_title:"미국 의회에서 예산안 마지막 표결 완료", source:"KBS"
}),false,"the geographic filter still applies to automatically collected legacy news");
assert.equal(allowed({
  kind:"politics",
  title:"선관위 부정선거 언급",
  source_title:"",
  source:"직접 입력",is_manual:true,id:"manual-test-b"
}),false,"user excluded topic cannot enter via manual item");
assert.equal(allowed({
  kind:"politics",
  title:"임의 입력 자막",
  source_title:"",
  source:"직접 입력",is_manual:false,id:"manual-test-c"
}),false,"manual gate cannot be bypassed without is_manual marker");

assert.equal(allowed({
  kind:"politics",title:"정부 인사 발표",
  source_title:'국힘 "수능마저 못 믿는 나라…최교진 사퇴로 끝날 일 아냐"'
}),false, "do not let a shortened caption bypass a party-opinion rejection");

assert.equal(allowed({
  kind:"politics",title:"국회 예산안 가결",
  source_title:"미국 의회 선거 결과 발표"
}),false, "foreign source must not become a domestic headline");

assert.equal(allowed({
  kind:"politics",
  title:"국회가 주요 법안 처리 결정",
  source_title:"[속보] 조국혁신당, 국회 주요 법안 처리 결정"
}),false,"innovation party articles must be blocked even after headline paraphrasing");
assert.equal(allowed({
  kind:"politics",
  title:"정부가 주요 정책 발표",
  source_title:"혁신당 정책 관련 정부 주요 발표"
}),false,"every innovation-party reference must be excluded");

assert.equal(allowed({kind:"politics",title:"국회 예산안 가결"}),false,
  "legacy unsourced articles must not replay publisher originals");
assert.equal(allowed({kind:"earthquake",title:"한반도 인근 규모 4.3 지진 발생"}),false,
  "old non-test earthquake captions must never replay");
assert.equal(allowed({kind:"earthquake",title:"한반도 인근 규모 4.4 지진 발생",
  source:"USGS",id:"usgs-old-event"}),false,"USGS completely blocked");
assert.equal(allowed({kind:"warning",title:"울릉도 경계경보 발령",
  source_title:"울릉도 경계경보 발령",source:"USGS"}),false,
  "USGS cannot re-enter through a different caption kind");
for (const kind of ["politics","earthquake"]) {
  const sample = {id:"test-mock",kind,title:"[테스트] 모의 속보",source:"방송 테스트 · 실제 뉴스 아님",is_test:true};
  assert.equal(allowed(sample),true, "both workflow samples can display without a publisher title");
  assert.equal(allowed({...sample,title:"모의 속보"}),false,"test captions must be visibly marked");
  assert.equal(allowed({...sample,source:"KBS"}),false,"a publisher cannot use the test path");
}

assert.equal(allowed({
  kind:"politics",
  title:"특검 출범 후 첫 구속…나머지 선관위 직원 7명 기각",
  source_title:"특검 출범 후 첫 구속…나머지 선관위 직원 7명 기각"
}),false, "no election commission story can appear");
assert.equal(allowed({
  kind:"politics",
  title:"특검 출범…직원 7명 기각",
  source_title:"[속보] 특검 출범 후 첫 구속…선관위 직원 7명 기각"
}),false, "source title exclusion must survive paraphrase");
assert.equal(allowed({
  kind:"politics",
  title:"정부가 선거 조작 수사 발표",
  source_title:"[속보] 정부, 부정선거 조사"
}),false, "fraud headlines must be excluded");
assert.equal(allowed({
  kind:"politics",
  title:"울산시가 이경식 울산경제자유구역청장 해임",
  source_title:"[속보] 울산시, 이경식 울산경제자유구역청장 해임"
}),false, "minor local-government appointment cannot reach OBS");
assert.equal(allowed({
  kind:"politics",
  title:"이 대통령이 신임 교육부 장관 지명",
  source_title:"[속보] 이 대통령, 신임 교육부 장관 지명"
}),true, "national cabinet changes remain eligible");
assert.equal(allowed({
  kind:"politics",
  title:"국회 예산안 가결",
  source_title:"[속보] 국회 예산안 가결"
}),false, "removing a breaking prefix is not a substantive rewrite");
assert.equal(allowed({
  kind:"politics",
  title:"국회가 예산안 가결",
  source_title:"[속보] 국회, 예산안 가결",
  source:"KBS"
}),true, "reworded headline is allowed regardless of internal audit source");


assert.equal(allowed({
  kind:"warning",title:"울릉도 경계경보 발령",
  source_title:"[속보] 러시아 군용기 접근에 울릉도 경계경보 발령"
}),true, "verified regional warning should be displayed as a warning only");
assert.equal(allowed({
  kind:"warning",title:"울릉도 경계경보 해제",
  source_title:"울릉군 경계경보 해제"
}),true, "cancellation must be allowed after the issuance");
assert.equal(allowed({
  kind:"warning",title:"북한 미사일 발사",
  source_title:"북한 미사일 발사"
}),false, "a military headline must never impersonate a warning");
assert.equal(allowed({
  kind:"warning",title:"울릉도 경계경보 발령",
  source_title:"북한 미사일 발사"
}),false, "a made-up warning cannot bypass source validation");
assert.equal(allowed({
  kind:"warning",title:"울릉도 경계경보 발령",
  source_title:"울릉도 경계경보 발령 모의훈련"
}),false, "drill headline must never be mistaken for real warning");
assert.equal(allowed({
  kind:"politics",title:"국회 북한 미사일 대응",
  source_title:"국회 북한 탄도미사일 관련 회의"
}),false, "missile news must be blocked in political feed too");

assert.equal(allowed({
  kind:"politics",
  title:"국회가 예산안 최종 가결",
  source_title:"[단독] 국회, 예산안 최종 가결"
}),false, "original exclusive tag blocks reworded caption");
assert.equal(allowed({
  kind:"warning",
  title:"울릉도 경계경보 발령",
  source_title:"【단독】 울릉도 경계경보 발령"
}),false, "exclusive tag also blocks otherwise real warning");
assert.equal(allowed({
  kind:"politics",
  title:"정부가 정책 발표",
  source_title:"(단독) 정부, 정책 발표"
}),false, "round-bracket exclusive reports blocked");
assert.equal(allowed({
  kind:"politics",
  title:"국회가 주요 법안 가결",
  source_title:"[속보] 국회, 주요 법안 가결"
}),true, "nonexclusive routine national law decision stays allowed");

assert.equal(allowed({
  kind:"politics",title:"핵심 규제 개편안 시행",
  source_title:"핵심 규제 개편안 공식 시행 발표",ai_approved:true
}),false,"historical AI approval must not bypass local editorial checks");
assert.equal(allowed({
  kind:"politics",title:"정부가 주요 예산 확정",
  source_title:"[단독] 정부, 주요 예산 확정",ai_approved:true
}),false,"[단독] remains blocked regardless of legacy AI flag");
assert.equal(allowed({
  kind:"politics",title:"위원회 관련 후속 조치 발표",
  source_title:"선관위, 부정선거 관련 후속 조치 발표",ai_approved:true
}),false,"user election exclusion remains blocked regardless of legacy AI flag");
assert.equal(allowed({
  kind:"politics",title:"새로운 지진 속보",
  source_title:"지진 발생 발표",source:"USGS",ai_approved:true
}),false,"USGS source remains blocked regardless of legacy AI flag");

assert.equal(allowed({kind:"weather",title:"전국 날씨"}),false,
  "unsupported feed types must not reach the overlay");
assert.equal(allowed(null),false);

console.log("OBS rules-only display safeguards OK");

const aiApproved={kind:"politics",title:"정부, 새 국가 정책 공개",source_title:"정부가 새로운 국가 정책을 발표",source:"KBS",priority:90,caption_ready:true,review_engine:"openai-v1"};
assert.equal(allowed(aiApproved),true);
assert.equal(allowed({...aiApproved,caption_ready:false}),false);
assert.equal(allowed({...aiApproved,source:"unverified"}),false);
assert.equal(allowed({...aiApproved,title:aiApproved.source_title}),false);
assert.equal(allowed({...aiApproved,priority:100}),false);
assert.equal(allowed({...aiApproved,title:"bad\ncaption text"}),false);
console.log("AI-approved viewer gate tests OK");

const disasterApproved={...aiApproved,kind:"disaster",priority:110,title:"가상 공장 화재, 소방 대응 중",source_title:"가상 공장 대형 화재로 소방 대응"};
assert.equal(allowed(disasterApproved),true);
assert.equal(allowed({...disasterApproved,priority:90}),false);
assert.equal(allowed({...disasterApproved,kind:"politics"}),false);
assert.equal(allowed({...disasterApproved,source:"USGS"}),false);

const tragicFixture = {...aiApproved,source_title:"국가 원로 정치인 별세",title:"정치권, 원로 관련 소식 발표"};
assert.equal(allowed(tragicFixture),false);
assert.equal(allowed({...aiApproved,title:"원로 정치인 별세 소식 발표"}),false);
assert.equal(allowed({...disasterApproved,source_title:"대형 화재로 주민 사망",title:"대형 화재, 소방 대응 중"}),false);
assert.equal(allowed({...disasterApproved,source_title:"산불 확산에 당국, 인근 주민에게 대피령 발령",title:"소방 당국, 주민 긴급 대피령 발령"}),true);

assert.equal(allowed({...aiApproved,source_title:"윤석열 평양 무인기 항소심 징역 23년 감형",title:"윤석열, 2심서 징역 23년으로 감경"}),false);
assert.equal(allowed({...aiApproved,source_title:"법원 판결 이유 분석",title:"재판부, 판결 관련 설명"}),false);

const seen = {};
const kmaAllowed = runInNewContext("(() => {" + source.slice(first,last) + "return allowBroadcast;})()", {seen});
const published_at = "2026-12-22T14:58:24Z", event = "kma-"+published_at;
const quake = {kind:'earthquake',source:'기상청',published_at,event,id:event+'-0',sequence:0,
  priority:120,caption_ready:true,estimate:true,location:'충남 서천군 동쪽 9km 지역',magnitude10:40,
  title:'충남 서천군 동쪽 9km 지역 지진 발생…추정 규모 4.0',
  link:'https://www.weather.go.kr/w/wnuri-eqk-vol/eqk/warning.do'};
assert.ok(kmaAllowed(quake));
assert.ok(!kmaAllowed({...quake,source:'USGS'}));
assert.ok(!kmaAllowed({...quake,magnitude10:39,title:quake.title.replace('4.0','3.9')}));
const corrected = {...quake,sequence:1,id:event+'-1',magnitude10:36,estimate:false,
  title:'[정정] 충남 서천군 동쪽 9km 지역 지진 규모 4.0 → 3.6'};
assert.ok(!kmaAllowed(corrected));
seen[quake.id] = 1234;
assert.ok(kmaAllowed(corrected));
assert.ok(!kmaAllowed({...disasterApproved,source_title:'충남 서천 규모 3.6 지진 발생'}));
