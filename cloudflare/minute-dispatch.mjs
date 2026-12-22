/**
 * Cloudflare Cron Trigger for the existing OBS headline collector.
 * Cron: * * * * * (UTC, once per minute)
 * Secret: GITHUB_DISPATCH_TOKEN (fine-grained PAT, repo Actions: write only).
 */
const API_URL = "https://api.github.com/repos/shindong73/-/actions/workflows/refresh.yml/dispatches";

let tokenCache = null;
async function broadcastDetails(env, fetcher = fetch) {
  const clientId = String(env.YOUTUBE_CLIENT_ID || "").trim();
  const clientSecret = String(env.YOUTUBE_CLIENT_SECRET || "").trim();
  const refreshToken = String(env.YOUTUBE_REFRESH_TOKEN || "").trim();
  if (!clientId || !clientSecret || !refreshToken)
    throw new Error("YouTube OAuth secrets missing");
  if (!tokenCache || tokenCache.expiresAt < Date.now()+60000) {
    const r = await fetcher("https://oauth2.googleapis.com/token", {
      method:"POST", headers:{"Content-Type":"application/x-www-form-urlencoded"},
      body:new URLSearchParams({client_id:clientId,client_secret:clientSecret,
        refresh_token:refreshToken,grant_type:"refresh_token"})
    });
    if (!r.ok) throw new Error("YouTube OAuth HTTP " + r.status);
    const body=await r.json();
    if (!body.access_token) throw new Error("YouTube OAuth response missing token");
    tokenCache={access:body.access_token,expiresAt:Date.now()+Number(body.expires_in||3600)*1000};
  }
  const r=await fetcher("https://www.googleapis.com/youtube/v3/liveBroadcasts?part=id,snippet,status&broadcastStatus=active&broadcastType=all&maxResults=50",
    {headers:{Authorization:"Bearer "+tokenCache.access}});
  if (!r.ok) { if(r.status===401) tokenCache=null;
    throw new Error("YouTube live status HTTP "+r.status); }
  const data=await r.json();
  if (!Array.isArray(data.items)) throw new Error("Invalid YouTube response");
  const active = data.items.filter(item=>item.status?.lifeCycleStatus==="live");
  if (!active.length) return {live:false};
  // Use the real YouTube start and identity, never the timestamp of a polling job.
  // If more than one broadcast is active, the newest one is the conservative floor.
  const sessions = active.map(item=>({
    id: typeof item.id === "string" ? item.id : "",
    start: Date.parse(item.snippet?.actualStartTime || "")
  }));
  if (sessions.some(item=>!item.id || !Number.isFinite(item.start) ||
      item.start <= 0 || item.start > Date.now()+300000))
    throw new Error("Active YouTube broadcast has no valid identity/start time");
  sessions.sort((a,b)=>b.start-a.start || a.id.localeCompare(b.id));
  const session=sessions[0];
  return {live:true,broadcast_id:session.id,started_at:new Date(session.start).toISOString()};
}
async function isBroadcastLive(env, fetcher = fetch) {
  return (await broadcastDetails(env,fetcher)).live;
}
async function requestCollection(env, fetcher = fetch, task = "live") {
  const token = String(env.GITHUB_DISPATCH_TOKEN || "").trim();
  if (!token) throw new Error("GITHUB_DISPATCH_TOKEN secret is missing");
  const response = await fetcher(API_URL, {
    method: "POST",
    headers: {
      "Accept": "application/vnd.github+json",
      "Authorization": "Bearer " + token,
      "Content-Type": "application/json",
      "X-GitHub-Api-Version": "2026-03-10",
      "User-Agent": "korean-obs-news-cron"
    },
    body: JSON.stringify({ref:"main", inputs:{task}})
  });
  if (!response.ok) {
    // Never print a secret, request headers, or error response body.
    throw new Error("GitHub workflow dispatch failed: HTTP " + response.status);
  }
  console.log("Dispatched GitHub news collection: HTTP " + response.status);
}

// On a cron error, request an independent authenticated health check.
// Throttle with the existing KV namespace; no additional writes in normal operation.
const HEALTH_DISPATCH_URL = "https://api.github.com/repos/shindong73/-/actions/workflows/news-health.yml/dispatches";
const HEALTH_THROTTLE_KEY = "health:alert-cooldown-v1";
let lastHealthDispatchAt = 0;
async function requestHealthCheck(env, fetcher=fetch, now=Date.now()) {
  if (lastHealthDispatchAt && now-lastHealthDispatchAt < 30*60000) return false;
  const token=String(env.GITHUB_DISPATCH_TOKEN || "").trim();
  if (!token) return false;
  const kv=env.CAPTION_LOGS;
  if (kv?.get) {
    try {if(await kv.get(HEALTH_THROTTLE_KEY)) return false;} catch (_) {}
  }
  const response=await fetcher(HEALTH_DISPATCH_URL,{
    method:"POST",headers:{"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json",
      "Content-Type":"application/json","X-GitHub-Api-Version":"2026-03-10","User-Agent":"korean-obs-news-health"},
    body:JSON.stringify({ref:"main"})
  });
  if(!response.ok) throw new Error("Health workflow dispatch HTTP "+response.status);
  lastHealthDispatchAt=now;
  if(kv?.put) {
    try {await kv.put(HEALTH_THROTTLE_KEY,"1",{expirationTtl:1800});} catch (_) {}
  }
  return true;
}
export { requestCollection, isBroadcastLive, broadcastDetails, requestHealthCheck };


/**
 * Optional encrypted caption-display audit API.
 * Requires the CAPTION_LOGS KV binding and CAPTION_LOG_SECRET Secret.
 * Secret must match the long passphrase already used by the overlay.
 * Only encrypted entries are persisted (never plaintext headlines).
 */
const CAPTION_PATH = "/caption-log";
const ALLOWED_ORIGIN = "https://shindong73.github.io";
function hex(bytes) {
  return [...new Uint8Array(bytes)].map(n => n.toString(16).padStart(2, "0")).join("");
}
async function authDigest(secret) {
  return hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(secret)));
}
function apiHeaders(origin) {
  return {
    "Cache-Control": "no-store",
    "Vary": "Origin",
    ...(origin === ALLOWED_ORIGIN ? {
      "Access-Control-Allow-Origin": origin,
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Authorization, Content-Type",
      "Access-Control-Max-Age": "600"
    } : {})
  };
}
function responseJson(body, status, origin) {
  return new Response(JSON.stringify(body), {
    status, headers: {...apiHeaders(origin), "Content-Type": "application/json; charset=utf-8"}
  });
}
async function handleCaptionLog(request, env) {
  if (!request || !request.url) return new Response("Not found", {status:404});
  const url = new URL(request.url);
  if (url.pathname !== CAPTION_PATH) return new Response("Not found", {status:404});
  const origin = request.headers.get("Origin") || "";
  if (origin && origin !== ALLOWED_ORIGIN) return responseJson({error:"Origin denied"},403,origin);
  if (request.method === "OPTIONS") return new Response(null,{status:204,headers:apiHeaders(origin)});
  if (!["GET","POST"].includes(request.method)) return responseJson({error:"Method not allowed"},405,origin);
  const secret = String(env.CAPTION_LOG_SECRET || "");
  if (!env.CAPTION_LOGS || secret.length < 32)
    return responseJson({error:"Caption logging not configured"},503,origin);
  const expected = "Bearer " + await authDigest(secret);
  if (request.headers.get("Authorization") !== expected)
    return responseJson({error:"Not authorized"},401,origin);
  if (request.method === "GET") {
    const listed = await env.CAPTION_LOGS.list({prefix:"caption:",limit:500});
    return responseJson({
      entries:listed.keys.map(k => k.metadata).filter(m =>
        m && typeof m.started_at === "string" && m.v === 1
      ),
      has_more:!listed.list_complete
    },200,origin);
  }
  let data;
  try {data=await request.json();} catch (_) {return responseJson({error:"Invalid JSON"},400,origin);}
  if (!data || typeof data !== "object" || !/^[0-9a-f]{64}$/.test(data.id || "") ||
      data.v !== 1 || typeof data.started_at !== "string" ||
      !/^[A-Za-z0-9+/=]{12,64}$/.test(data.iv || "") ||
      !/^[A-Za-z0-9+/=]{24,850}$/.test(data.ct || "")) {
    return responseJson({error:"Invalid encrypted event"},400,origin);
  }
  const at = Date.parse(data.started_at);
  if (!Number.isFinite(at) || at < Date.now() - 30*86400000 || at > Date.now() + 300000)
    return responseJson({error:"Event time out of range"},400,origin);
  const metadata = {v:1,started_at:data.started_at,iv:data.iv,ct:data.ct};
  if (JSON.stringify(metadata).length > 1024)
    return responseJson({error:"Encrypted event too large"},413,origin);
  // Reverse timestamp makes KV's lexicographical listing newest-first.
  const reverse = String(9999999999999 - at).padStart(13,"0");
  const key = "caption:" + reverse + ":" + data.id;
  await env.CAPTION_LOGS.put(key,"",{
    metadata,expirationTtl:35*86400
  });
  return responseJson({saved:true},201,origin);
}

export default {
  async scheduled(controller, env, ctx) {
    // Logs show whether Cloudflare invoked the cron even if the GitHub API fails.
    console.log("OBS minute cron fired:", controller?.cron || "manual");
    ctx.waitUntil((async()=>{
      if (!await isBroadcastLive(env)) { console.log("YouTube offline; skip collection"); return; }
      await requestCollection(env, fetch, "ai_live");
    })().catch(async err => {
      // Do not start collection if the live check or dispatch failed.
      console.error("OBS GitHub dispatch error:", err instanceof Error ? err.message : "unknown");
      try { await requestHealthCheck(env); }
      catch (_) { console.error("Independent health check could not be dispatched"); }
      throw err;
    }));
  },
  async fetch(request, env) {
    if (!request?.url) return new Response("Not found", {status:404});
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/live-status") {
      // Private fresh status check for the collector, including delayed jobs.
      const secret = String(env?.CAPTION_LOG_SECRET || "");
      if (secret.length < 32) return responseJson({live:false},503,"");
      const expected = "Bearer " + await authDigest(secret);
      if (request.headers.get("Authorization") !== expected)
        return responseJson({live:false},401,"");
      try { return responseJson(await broadcastDetails(env),200,""); }
      catch (_) { return responseJson({live:false},503,""); }
    }
    if (request.method === "GET" && url.pathname === "/health") {
      // Read-only diagnostics; this endpoint never triggers GitHub Actions.
      return new Response(JSON.stringify({
        service:"OBS News Cron Trigger",
        version:"2026-12-22-broadcast-session-v4",
        youtube_oauth_configured:!!(env?.YOUTUBE_CLIENT_ID && env?.YOUTUBE_CLIENT_SECRET && env?.YOUTUBE_REFRESH_TOKEN),
        worker_deployed:true,
        github_token_configured:!!String(env?.GITHUB_DISPATCH_TOKEN || "").trim(),
        cron_status:"Check Cloudflare Triggers / Observability",
        dispatch_status:"Check GitHub Actions workflow_dispatch runs"
      }),{
        status:200,
        headers:{"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store"}
      });
    }
    return handleCaptionLog(request, env);
  }
};
