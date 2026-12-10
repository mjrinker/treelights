/* Demo mode: a pretend Pi and a pretend tree, all inside the browser.
   It replaces fetch() for /api/ calls, so the real page runs unchanged. Nothing leaves your computer.
   It imitates app.py closely enough to try everything, but it is not the real backend. */
(function(){
"use strict";
const KEY = "tl-demo";
const DAYS = ["mon","tue","wed","thu","fri","sat","sun"];
const HOUR = 3600000;
const PARTS_6639 = [[6,true],[6,false],[3,true],[9,false]];
// made-up sun times, so sun-based schedules have something to show
const SUN = {dawn:"06:50", sunrise:"07:20", noon:"12:00", sunset:"16:45", dusk:"17:15", nightfall:"18:20"};

const uid = () => Math.random().toString(16).slice(2, 10);
const pad = n => String(n).padStart(2, "0");
const isoDay = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

function fresh(){
  const clock = t => ({type:"clock", time:t});
  return {
    hidden: [],
    presets: [
      {id:uid(), name:"Cozy evening", steps:["on","mode3","level2"]},
      {id:uid(), name:"Party", steps:["on","mode8","level4"]},
      {id:uid(), name:"Slow glow", steps:["on","mode6","level3"]},
    ],
    schedules: [
      {id:uid(), name:"Evening lights", when:clock("17:30"), time:"17:30", days:DAYS, steps:["on","mode4","level3"], enabled:true},
      {id:uid(), name:"Bedtime", when:clock("22:45"), time:"22:45", days:DAYS, steps:["off"], enabled:true},
    ],
    timers: [], skips: {},
    power: [{id:uid(), action:"shutdown", time:"01:15", days:DAYS, enabled:true, tree_on:true}],
    settings: {lat:40, lon:-105, place:"Demo town", log_remote:true,
               notify:{enabled:false, server:"https://ntfy.sh", topic:"", has_token:false, events:{}}},
    vacation: {on:false, until:null, sim:{on:true, from:{type:"sun", event:"sunset", offset:0}, to:clock("22:30"), modes:[1,2,3,4,5,6]}},
    device: {on:true, mode:"mode4", level:3, timer:null, timer_end:null, as_of:Date.now(), source:"app"},
    history: [], log: [], started: Date.now(),
  };
}
let S;
try{ S = JSON.parse(localStorage.getItem(KEY)); }catch(e){}
if(!S || !S.device) S = fresh();
const save = () => { try{ localStorage.setItem(KEY, JSON.stringify(S)); }catch(e){} };

function log(source, text, ok = true, detail = ""){
  S.log.unshift({t:Date.now(), source, text, ok, ...(detail ? {detail} : {})});
  S.log.length = Math.min(S.log.length, 100);
}

/* ---------- the pretend tree ---------- */
let signals = [];  // what the "IR LEDs" sent, newest first
function press(step){
  const d = S.device, now = Date.now();
  const ignored = d.on === false && step !== "on" && step !== "off";
  signals.unshift({step, ignored, t:now});
  signals.length = Math.min(signals.length, 6);
  if(ignored) return;  // like the real tree: while off, only On does anything
  if(step === "on") d.on = true;
  else if(step === "off"){ d.on = false; d.timer = d.timer_end = d.timer_start = null; }
  else if(step.startsWith("mode")) d.mode = step;
  else if(step.startsWith("level")) d.level = +step.slice(5);
  else if(step === "dim") d.level = Math.max(1, (d.level || 3) - 1);
  else if(step === "brighten") d.level = Math.min(4, (d.level || 3) + 1);
  else if(step === "timer6" || step === "timer8"){ d.timer = step; d.timer_end = now + (step === "timer6" ? 6 : 8) * HOUR; d.timer_start = null; }
  else if(step === "timer6639"){ d.timer = step; d.timer_start = now; d.timer_end = null; }
  else if(step === "timer_clear") d.timer = d.timer_end = d.timer_start = null;
  d.as_of = now;
}
function run(steps, source, detail = "", remember = true){
  const before = [S.device.mode, S.device.level];
  let i = 0;
  const next = ()=>{
    while(i < steps.length){
      const x = steps[i++];
      if(x.startsWith("wait:")){ setTimeout(next, +x.slice(5) * 1000); break; }
      press(x);
      log(source, stepLabel(x), true, detail);
    }
    if(remember && (before[0] !== S.device.mode || before[1] !== S.device.level) && i >= steps.length){
      S.history = [{mode:before[0], level:before[1]}, {mode:S.device.mode, level:S.device.level}];
    }
    save(); drawTree();
  };
  next();
}
function device(){
  const d = S.device, now = Date.now();
  const out = {on:d.on, mode:d.mode, level:d.level, timer:d.timer, as_of:d.as_of, source:d.source, timer_end:d.timer_end};
  if(d.timer === "timer6639" && d.timer_start){
    const cycle = 24 * HOUR, since = now - d.timer_start;
    let pos = since % cycle, t = 0;
    for(let i = 0; i < 4; i++){
      const [hours, lit] = PARTS_6639[i];
      t += hours * HOUR;
      if(pos < t){
        out.timer_end = d.timer_start + Math.floor(since / cycle) * cycle + t;
        out.timer_part = {n:i + 1, of:4, hours, on:lit};
        break;
      }
    }
  }
  out.back = S.history.length >= 2 ? S.history[0] : null;
  return out;
}

/* ---------- schedules and timers ---------- */
function at(spec, day){
  const [h, m] = (spec.type === "sun" ? SUN[spec.event] || "17:00" : spec.time).split(":").map(Number);
  const d = new Date(day); d.setHours(h, m + (spec.type === "sun" ? spec.offset || 0 : 0), 0, 0);
  return d;
}
function nextRun(days, spec, skip){
  const now = new Date();
  for(let i = 0; i < 15; i++){
    const day = new Date(now); day.setDate(now.getDate() + i);
    const t = at(spec, day);
    if(days.includes(DAYS[(t.getDay() + 6) % 7]) && t > now && isoDay(day) !== skip) return {at_ms:t.getTime(), date:isoDay(day)};
  }
  return null;
}
function nextInfo(s){
  if(!s.enabled) return null;
  const spec = s.when || {type:"clock", time:s.time};
  const first = nextRun(s.days, spec);
  if(first && S.skips[s.id] === first.date) return {...nextRun(s.days, spec, first.date), skipping:first};
  return first;
}
const due = {};  // schedule id -> when it should next fire
function tick(){
  const now = Date.now(), d = S.device;
  if(d.timer_end && d.timer !== "timer6639" && now >= d.timer_end){ d.on = false; d.timer = d.timer_end = null; save(); }
  for(const s of S.schedules){
    const n = s.enabled ? nextRun(s.days, s.when || {type:"clock", time:s.time}) : null;
    const was = due[s.id];
    due[s.id] = n;
    if(was && n && was.at_ms !== n.at_ms && was.at_ms <= now && now - was.at_ms < 60000){
      if(S.vacation.on || S.skips[s.id] === was.date) log("schedule", "Skipped", true, s.name);
      else run(s.steps, "schedule", s.name);
      delete S.skips[s.id];
    }
  }
  for(const t of S.timers.filter(t => t.run_at_ms <= now)){
    S.timers = S.timers.filter(x => x !== t);
    if(!S.vacation.on) run(t.steps, "timer", t.name);
    save();
    if(typeof load === "function") load();
  }
  drawTree();
}

/* ---------- the pretend API ---------- */
const ok = body => [200, body];
const bad = (error, code = 400) => [code, {error}];
function state(){
  const today = new Date();
  return {
    hidden:S.hidden, presets:S.presets,
    schedules:S.schedules.map(s => ({...s, next:nextInfo(s)})),
    timers:[...S.timers].sort((a, b) => a.run_at_ms - b.run_at_ms),
    settings:S.settings, vacation:S.vacation, pin_set:false,
    sun_today:Object.fromEntries(Object.entries(SUN).map(([k, v]) => [k, at({type:"clock", time:v}, today).getTime()])),
    power:S.power.map(p => ({...p, next_ms:p.enabled ? nextRun(p.days, {type:"clock", time:p.time})?.at_ms : null})),
    power_allowed:true,
    remote:{available:true, enabled:S.settings.log_remote, state:S.settings.log_remote ? "running" : "off", why:""},
    device:device(), now_ms:Date.now(),
  };
}
// add, change and delete for the simple lists
function crud(list, method, id, body){
  if(method === "POST"){ const item = {...body, id:uid()}; S[list].push(item); return ok(item); }
  if(method === "PUT"){ S[list] = S[list].map(x => x.id === id ? {...body, id} : x); return ok({...body, id}); }
  S[list] = S[list].filter(x => x.id !== id); return ok({ok:true});
}
function handle(method, path, body){
  const [, , what, id, verb] = path.split("/");
  if(what === "auth") return id === "status" ? ok({pin_set:false, authed:true}) : bad("PINs are turned off in the demo");
  if(what === "state") return ok(state());
  if(what === "device") return ok(device());
  if(what === "press"){ run([id], "app"); return ok({ok:true, device:device()}); }
  if(what === "last-state"){
    if(S.history.length < 2) return bad("Nothing to go back to yet");
    const [old, cur] = S.history;
    run([...(S.device.on ? [] : ["on"]), ...(old.mode ? [old.mode] : []), ...(old.level ? ["level" + old.level] : [])], "app", "Last state", false);
    S.history = [cur, old];
    return ok({ok:true, device:device()});
  }
  if(what === "hidden"){ S.hidden = body; return ok({ok:true}); }
  if(what === "presets"){
    if(verb === "run"){ const p = S.presets.find(x => x.id === id); run(p.steps, "preset", p.name); return ok({ok:true, device:device()}); }
    return crud("presets", method, id, body);
  }
  if(what === "schedules"){
    const s = S.schedules.find(x => x.id === id);
    if(verb === "run"){ run(s.steps, "schedule", s.name + " (run now)"); return ok({ok:true, device:device()}); }
    if(verb === "skip"){
      const n = nextRun(s.days, s.when || {type:"clock", time:s.time});
      if(body.skip && n) S.skips[id] = n.date; else delete S.skips[id];
      return ok({ok:true, next:nextInfo(s)});
    }
    if(body && body.when && body.when.type === "clock") body.time = body.when.time;
    return crud("schedules", method, id, body);
  }
  if(what === "power"){
    if(body && !(body.days || []).length) return bad("Pick at least one day");
    return crud("power", method, id, body);
  }
  if(what === "timers"){
    if(method === "DELETE") return crud("timers", method, id);
    const when = body.in_seconds != null ? Date.now() + body.in_seconds * 1000 : new Date(body.at).getTime();
    if(!(when > Date.now())) return bad("That time has already passed");
    if(!(body.steps || []).length) return bad("Add at least one step");
    if((body.start_steps || []).length) run(body.start_steps, "timer", "started");
    return crud("timers", "POST", null, {name:body.name || "Timer", steps:body.steps, run_at_ms:when});
  }
  if(what === "vacation"){
    S.vacation = {on:!!body.on, until:body.until || null, sim:body.sim || S.vacation.sim};
    log("system", "Vacation mode " + (S.vacation.on ? "on" : "off"));
    return ok({ok:true, vacation:S.vacation});
  }
  if(what === "settings"){ Object.assign(S.settings, body); return ok(S.settings); }
  if(what === "notify"){
    if(id === "test") return bad("The demo doesn't send real alerts");
    const {token, ...rest} = body;
    S.settings.notify = {...S.settings.notify, ...rest};
    return ok(S.settings.notify);
  }
  if(what === "remote"){ S.settings.log_remote = !!body.enabled; return ok({enabled:S.settings.log_remote}); }
  if(what === "log"){ if(method === "DELETE") S.log = []; return ok({entries:S.log}); }
  if(what === "status") return ok({now_ms:Date.now(), tz:"", ntp:true, uptime:93600 + Math.floor((Date.now() - S.started) / 1000),
    app_uptime:Math.floor((Date.now() - S.started) / 1000), wifi:{connected:true, dbm:-55, ssid:"Demo Wi-Fi"}, cpu_temp:41.2,
    tx:"pretend", rx:"pretend", last_fail:null, last_ok_ms:Date.now(), fails_24h:0});
  return bad("Not part of the demo", 404);
}
const realFetch = window.fetch.bind(window);
window.fetch = async (url, opts = {})=>{
  if(typeof url !== "string" || !url.startsWith("/api/")) return realFetch(url, opts);
  const method = opts.method || "GET";
  const [status, body] = handle(method, url.split("?")[0], opts.body ? JSON.parse(opts.body) : null);
  if(method !== "GET") save();
  return new Response(JSON.stringify(body), {status, headers:{"Content-Type":"application/json"}});
};

/* ---------- the slide-out tree ---------- */
let panel, drawn = "";
function drawTree(){
  if(!panel) return;
  const d = device();
  const lit = d.on && !(d.timer_part && !d.timer_part.on);
  const m = d.mode ? MODES[+d.mode.slice(4) - 1] : MODES[2];
  const key = [lit, d.mode, d.level].join();
  if(key !== drawn){  // only redraw on a change, so the animations don't keep starting over
    drawn = key;
    const stage = panel.querySelector(".demo-tree");
    stage.dataset.level = d.level || 3;
    stage.innerHTML = treeSvg(PALETTE[m[0] - 1], lit, d.level || 3, m[3]);
    document.querySelector("#demoTab i").className = lit ? "lit" : "";
  }
  panel.querySelector(".demo-now").textContent = lit ? `${m[1]} · brightness ${d.level || 3}` : "The tree is off";
  const list = panel.querySelector(".demo-signals");
  list.replaceChildren(...signals.map(s=>{
    const li = document.createElement("li");
    li.textContent = stepLabel(s.step) + (s.ignored ? " (ignored: the tree is off)" : "");
    return li;
  }));
}
document.addEventListener("DOMContentLoaded", ()=>{
  const tab = document.createElement("button");
  tab.id = "demoTab";
  tab.setAttribute("aria-controls", "demoPanel");
  tab.setAttribute("aria-expanded", "false");
  tab.innerHTML = `<i></i><span>Tree</span>`;
  panel = document.createElement("aside");
  panel.id = "demoPanel";
  panel.setAttribute("aria-label", "Pretend tree");
  panel.inert = true;
  panel.innerHTML = `<div class="demo-head"><h2>Pretend tree</h2><button id="demoClose" aria-label="Close">×</button></div>
    <div class="demo-tree"></div>
    <p class="demo-now"></p>
    <h3>Signals received</h3>
    <ul class="demo-signals"></ul>
    <p class="demo-note">This is a demo. Nothing is sent to real lights, and your changes are saved only in this browser.</p>
    <button id="demoReset">Reset the demo</button>`;
  document.body.append(tab, panel);
  const open = on=>{
    document.body.classList.toggle("demo-open", on);
    tab.setAttribute("aria-expanded", on);
    panel.inert = !on;
  };
  tab.onclick = ()=>open(!document.body.classList.contains("demo-open"));
  panel.querySelector("#demoClose").onclick = ()=>open(false);
  panel.querySelector("#demoReset").onclick = ()=>{ localStorage.removeItem(KEY); location.reload(); };
  document.addEventListener("keydown", e=>{ if(e.key === "Escape") open(false); });
  if(matchMedia("(min-width:900px)").matches) open(true);
  drawTree();
  setInterval(tick, 1000);
});
})();
