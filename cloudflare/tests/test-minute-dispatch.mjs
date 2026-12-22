import assert from "node:assert/strict";
import worker, {requestCollection, isBroadcastLive} from "../minute-dispatch.mjs";

const secret="only-a-test-token";
const calls=[];
const mockFetch=async(url,opts)=>{calls.push({url,opts});return{ok:true,status:204};};
await requestCollection({GITHUB_DISPATCH_TOKEN:secret},mockFetch);
assert.equal(calls.length,1);
assert.equal(calls[0].url,
  "https://api.github.com/repos/shindong73/-/actions/workflows/refresh.yml/dispatches");
assert.equal(calls[0].opts.method,"POST");
assert.equal(calls[0].opts.headers.Authorization,"Bearer "+secret);
assert.deepEqual(JSON.parse(calls[0].opts.body),
  {ref:"main",inputs:{task:"live"}});
assert.equal((await worker.fetch()).status,404);
await assert.rejects(requestCollection({},mockFetch),/secret is missing/);
await assert.rejects(
  requestCollection({GITHUB_DISPATCH_TOKEN:secret},async()=>({ok:false,status:403})),
  /HTTP 403/
);
console.log("Cloudflare minute dispatch tests OK");

const logSecret = "unit-test-caption-secret-at-least-32-characters";
const kvSaved=new Map();
const kv={
  async put(key, val, opts) {kvSaved.set(key,opts.metadata);},
  async list({prefix,limit}) {
    return {keys:[...kvSaved].filter(([k])=>k.startsWith(prefix))
      .sort(([a],[b])=>a.localeCompare(b)).slice(0,limit)
      .map(([name,metadata])=>({name,metadata})),list_complete:true};
  }
};
const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(logSecret));
const hash=[...new Uint8Array(digest)].map(x=>x.toString(16).padStart(2,"0")).join("");
const env={CAPTION_LOG_SECRET:logSecret,CAPTION_LOGS:kv};
const url="https://test.example.workers.dev/caption-log";
const origin="https://shindong73.github.io";
const entry={
  id:"a".repeat(64), started_at:new Date().toISOString(),
  v:1, iv:"AAECAwQFBgcICQoL",ct:"AAECAwQFBgcICQoLDA0ODxAREhMUFRYX"
};
const headers={"Authorization":"Bearer "+hash,"Origin":origin,"Content-Type":"application/json"};
const put=await worker.fetch(new Request(url,{method:"POST",headers,body:JSON.stringify(entry)}),env);
assert.equal(put.status,201);
assert.equal(kvSaved.size,1);
const get=await worker.fetch(new Request(url,{headers}),env);
assert.equal(get.status,200);
assert.equal(get.headers.get("Access-Control-Allow-Origin"),origin);
const results=await get.json();
assert.equal(results.entries.length,1);
assert.equal(results.entries[0].started_at,entry.started_at);
assert.equal(results.entries[0].ct,entry.ct);
const unauthorized=await worker.fetch(new Request(url,{headers:{"Authorization":"Bearer invalid","Origin":origin}}),env);
assert.equal(unauthorized.status,401);
const noStore=await worker.fetch(new Request(url,{headers}),{CAPTION_LOG_SECRET:logSecret});
assert.equal(noStore.status,503);
const wrongOrigin=await worker.fetch(new Request(url,{headers:{...headers,Origin:"https://evil.example"}}),env);
assert.equal(wrongOrigin.status,403);
assert.equal((await worker.fetch(new Request("https://test.example.workers.dev/"),env)).status,404);
console.log("Encrypted caption display logging API tests OK");

const healthUrl = "https://test.example.workers.dev/health";
const health = await worker.fetch(new Request(healthUrl),{GITHUB_DISPATCH_TOKEN:secret});
assert.equal(health.status,200);
assert.equal(health.headers.get("Cache-Control"),"no-store");
assert.equal((await health.json()).github_token_configured,true);
const noTokenHealth=await worker.fetch(new Request(healthUrl),{});
assert.equal((await noTokenHealth.json()).github_token_configured,false);
assert.equal((await worker.fetch(new Request(healthUrl,{method:"POST"}),{})).status,404);
// Exercise actual scheduled() invocation without sending a real API request.
const actualStart=new Date(Date.now()-600000).toISOString();
const liveBroadcast={id:"video-test",status:{lifeCycleStatus:"live"},snippet:{actualStartTime:actualStart}};
const oldFetch = globalThis.fetch;
const ytEnv={GITHUB_DISPATCH_TOKEN:secret,YOUTUBE_CLIENT_ID:"test-id",
  YOUTUBE_CLIENT_SECRET:"test-secret",YOUTUBE_REFRESH_TOKEN:"test-refresh"};
let live = false;
globalThis.fetch = async(url,opts)=>{
  if(url.includes("oauth2.googleapis.com")) return {ok:true,json:async()=>({access_token:"test",expires_in:3600})};
  if(url.includes("youtube/v3/liveBroadcasts")) return {ok:true,json:async()=>({items:live?[liveBroadcast]:[]})};
  return mockFetch(url,opts);
};
try {
  assert.equal(await isBroadcastLive(ytEnv),false);
  const idle=[];
  await worker.scheduled({cron:"* * * * *"},ytEnv,{waitUntil(p){idle.push(p);}});
  await Promise.all(idle);
  assert.equal(calls.length,1);
  live=true;
  const promises=[];
  await worker.scheduled({cron:"* * * * *"},ytEnv,{
    waitUntil(p) {promises.push(p);}
  });
  assert.equal(promises.length,1);
  await Promise.all(promises);
  assert.equal(calls.length,2);
  assert.equal(JSON.parse(calls[1].opts.body).inputs.task,"ai_live");
} finally { globalThis.fetch=oldFetch; }
console.log("Cron scheduled() and read-only health endpoint tests OK");


const liveStatusUrl = "https://test.example.workers.dev/live-status";
assert.equal((await worker.fetch(new Request(liveStatusUrl),env)).status,401);
assert.equal((await worker.fetch(new Request(liveStatusUrl),{})).status,503);
const beforeFetch=globalThis.fetch;
try {
  const liveEnv={...env,YOUTUBE_CLIENT_ID:"test-id",YOUTUBE_CLIENT_SECRET:"test-secret",YOUTUBE_REFRESH_TOKEN:"test-refresh"};
  let liveNow=false;
  globalThis.fetch=async(url)=>{
    if(url.includes("oauth2.googleapis.com"))return {ok:true,json:async()=>({access_token:"test",expires_in:3600})};
    if(url.includes("youtube/v3/liveBroadcasts"))return {ok:true,json:async()=>({items:liveNow?[liveBroadcast]:[]})};
    throw Error("unexpected request");
  };
  const req=()=>new Request(liveStatusUrl,{headers:{Authorization:"Bearer "+hash}});
  assert.deepEqual(await (await worker.fetch(req(),liveEnv)).json(),{live:false});
  liveNow=true;
  assert.deepEqual(await (await worker.fetch(req(),liveEnv)).json(),
    {live:true,broadcast_id:"video-test",started_at:actualStart});
  globalThis.fetch=async(url)=>({ok:true,json:async()=>({items:[
    liveBroadcast,
    {id:"newer",status:{lifeCycleStatus:"live"},snippet:{actualStartTime:new Date(Date.now()-60000).toISOString()}},
    {id:"testing",status:{lifeCycleStatus:"testing"}}
  ]})});
  const latest=await (await worker.fetch(req(),liveEnv)).json();
  assert.equal(latest.broadcast_id,"newer");
  assert.equal(latest.live,true);
  globalThis.fetch=async()=>({ok:true,json:async()=>({items:[{id:"missing",status:{lifeCycleStatus:"live"}}]})});
  assert.equal((await worker.fetch(req(),liveEnv)).status,503);
  globalThis.fetch=async()=>{throw Error("network failure")};
  const bad=await worker.fetch(req(),liveEnv);
  assert.equal(bad.status,503);
  assert.deepEqual(await bad.json(),{live:false});
} finally {globalThis.fetch=beforeFetch;}

const {requestHealthCheck}=await import("../minute-dispatch.mjs");
const alerts=[];
const throttle=new Map();
const alertEnv={GITHUB_DISPATCH_TOKEN:"test",CAPTION_LOGS:{
  async get(k){return throttle.get(k)},
  async put(k,v,opts){assert.equal(opts.expirationTtl,1800);throttle.set(k,v);}
}};
const fakeAlert=async(url,opts)=>{alerts.push({url,opts});return {ok:true,status:204}};
assert.equal(await requestHealthCheck(alertEnv,fakeAlert,10000000),true);
assert.equal(await requestHealthCheck(alertEnv,fakeAlert,10001000),false);
assert.equal(await requestHealthCheck(alertEnv,fakeAlert,12000000),false);
assert.equal(alerts.length,1);
assert.ok(alerts[0].url.endsWith("/news-health.yml/dispatches"));
assert.deepEqual(JSON.parse(alerts[0].opts.body),{ref:"main"});
console.log("Health alert dispatch and cooldown tests OK");
