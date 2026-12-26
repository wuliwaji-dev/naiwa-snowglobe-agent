#!/usr/bin/env python3
"""NAIWA Snowglobe — a personal agent that lives on a Fly.io Sprite.

Built for Fly.io Hack-mas 2026 (Dec 26 2026 – Jan 1 2027).

Design rules that matter for judging:
1. Runs on a Sprite: one stdlib-only Python file, persistent disk state.
2. Uses a Sprites connector: the agent auto-discovers connectors through the
   Sprites gateway (Sprites 2: http://sprite.internal/v1/gateway,
   Sprites 1: https://api.sprites.dev/v1/gateway) and calls the model
   provider through that gateway. NO provider API key ever enters the Sprite.
3. Still useful with the connector down: a local rule-based brain handles
   memory, tasks and briefings, so the demo never dies on stage.

Run:  python3 agent.py            (PORT env, default 8080)
"""
import json, os, re, socket, time, urllib.request, urllib.error
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
STATE_FILE = DATA / "state.json"
START = time.time()

GATEWAYS = [
    os.environ.get("SPRITES_GATEWAY", "").rstrip("/"),
    "http://sprite.internal/v1/gateway",      # Sprites 2
    "https://api.sprites.dev/v1/gateway",     # Sprites 1
]
GATEWAYS = [g for g in GATEWAYS if g]

# Provider-key env names we prove are ABSENT from this Sprite.
KEY_NAMES = ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
             "GOOGLE_API_KEY", "BOX_API_KEY", "PINECONE_API_KEY",
             "APIFY_API_TOKEN", "DEEPGRAM_API_KEY", "OPENROUTER_API_KEY"]


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {"memories": [], "tasks": [], "log": []}


def save_state(s):
    STATE_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2))


STATE = load_state()


def http_json(url, payload=None, timeout=8):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json",
                 "User-Agent": "naiwa-snowglobe-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


_connector_cache = {"at": 0, "result": None}


def discover_connectors(force=False):
    """Ask the Sprites gateway which connectors this Sprite may use.

    Returns a sanitized summary — connector names/ids only, never secrets.
    """
    now = time.time()
    if not force and _connector_cache["result"] and now - _connector_cache["at"] < 60:
        return _connector_cache["result"]
    result = {"gateway": None, "connectors": [], "error": None}
    for gw in GATEWAYS:
        for suffix in ("/list", ""):
            try:
                body = http_json(gw + suffix, timeout=2)
            except Exception as e:  # gateway unreachable / not on a Sprite
                result["error"] = f"{gw}{suffix}: {type(e).__name__}"
                continue
            items = body if isinstance(body, list) else (
                body.get("connectors") or body.get("data") or
                body.get("connections") or [])
            found = []
            for it in items if isinstance(items, list) else []:
                if isinstance(it, dict):
                    found.append({
                        "provider": it.get("provider") or it.get("name") or "unknown",
                        "connection_id": it.get("connection_id") or it.get("id"),
                    })
                elif isinstance(it, str):
                    found.append({"provider": it, "connection_id": None})
            result = {"gateway": gw, "connectors": found, "error": None}
            _connector_cache.update(at=now, result=result)
            return result
    _connector_cache.update(at=now, result=result)
    return result


MODEL_PROVIDERS = ("gemini", "ollama", "openrouter", "openai", "anthropic",
                   "deepgram", "box", "pinecone", "apify")


def ask_connector_model(prompt):
    """Call a model through the Sprites connector gateway.

    The gateway attaches the stored credential; this process never sees it.
    Tries OpenAI-compatible chat-completions shapes used by the common
    model connectors. Returns (text, provider) or (None, reason).
    """
    disc = discover_connectors()
    if not disc["connectors"]:
        return None, "no connector granted to this Sprite yet"
    ordered = sorted(disc["connectors"],
                     key=lambda c: MODEL_PROVIDERS.index(c["provider"].lower())
                     if c["provider"].lower() in MODEL_PROVIDERS else 99)
    last_err = "no model-shaped connector"
    for conn in ordered:
        provider, cid = conn["provider"].lower(), conn["connection_id"]
        if not cid:
            continue
        base = f"{disc['gateway']}/{provider}/{cid}"
        payload = {"model": os.environ.get("AGENT_MODEL", "default"),
                   "messages": [
                       {"role": "system", "content":
                        "You are NAIWA, a warm, sharp personal agent living on "
                        "a Fly.io Sprite. Answer in the user's language "
                        "(English, Simplified/Traditional Chinese, Malay or "
                        "Cantonese). Be concise and concrete; judge work by "
                        "money actually earned, not activity."},
                       {"role": "user", "content": prompt}]}
        for path in ("/v1/chat/completions", "/chat/completions",
                     "/v1beta/openai/chat/completions"):
            try:
                body = http_json(base + path, payload, timeout=30)
                text = body["choices"][0]["message"]["content"].strip()
                if text:
                    return text, provider
            except Exception as e:
                last_err = f"{provider}{path}: {type(e).__name__}"
    return None, last_err


def box_sync():
    """Use the Box connector (partner prize) through the gateway: prove the
    OAuth credential works off-Sprite by reading the Box user and ensuring a
    'NAIWA Snowglobe' folder exists for briefings. No Box token on disk."""
    disc = discover_connectors()
    box = next((c for c in disc["connectors"]
                if c["provider"].lower() == "box" and c["connection_id"]), None)
    if not box:
        return None, "Box connector not granted to this Sprite"
    base = f"{disc['gateway']}/box/{box['connection_id']}"
    last = ""
    for prefix in ("/2.0", ""):
        try:
            me = http_json(base + prefix + "/users/me", timeout=15)
            name = me.get("name") or me.get("login") or "Box user"
            try:
                folder = http_json(base + prefix + "/folders",
                                   {"name": "NAIWA Snowglobe",
                                    "parent": {"id": "0"}}, timeout=15)
                fid = folder.get("id", "?")
                return (f"Box connector OK via gateway: signed in as {name}; "
                        f"folder 'NAIWA Snowglobe' ready (id {fid}). "
                        "The Box OAuth token never touched this Sprite."), "box"
            except urllib.error.HTTPError as e:
                if e.code == 409:  # folder already exists
                    return (f"Box connector OK via gateway: signed in as {name}; "
                            "'NAIWA Snowglobe' folder already exists. "
                            "The Box OAuth token never touched this Sprite."), "box"
                raise
        except Exception as e:
            last = f"{prefix}: {type(e).__name__}"
    return None, f"Box gateway call failed ({last})"


def github_sync():
    """Use the GitHub connector (OAuth, key off-Sprite) through the gateway:
    who am I, and what repos can this personal agent tend?"""
    disc = discover_connectors()
    gh = next((c for c in disc["connectors"]
               if c["provider"].lower() == "github" and c["connection_id"]), None)
    if not gh:
        return None, "GitHub connector not granted to this Sprite"
    base = f"{disc['gateway']}/github/{gh['connection_id']}"
    try:
        me = http_json(base + "/user", timeout=15)
        repos = http_json(base + "/user/repos?sort=updated&per_page=5", timeout=15)
        names = ", ".join(r.get("full_name", "?") for r in repos) or "none yet"
        return (f"GitHub connector OK via gateway: signed in as {me.get('login')} "
                f"({me.get('html_url')}). Recent repos I can tend: {names}. "
                "The GitHub OAuth token never touched this Sprite."), "github"
    except Exception as e:
        return None, f"GitHub gateway call failed ({type(e).__name__})"


def briefing():
    today = datetime.now(timezone.utc).strftime("%A %Y-%m-%d")
    open_tasks = [t for t in STATE["tasks"] if not t.get("done")]
    lines = [f"🧶 Snowglobe briefing — {today} (UTC)",
             f"Open tasks: {len(open_tasks)} · Memories kept: {len(STATE['memories'])}"]
    for t in open_tasks[:5]:
        lines.append(f"  • {t['text']}")
    if STATE["memories"]:
        lines.append("Latest memory: " + STATE["memories"][-1]["text"])
    lines.append("Rule of the house: money actually earned > submissions made.")
    return "\n".join(lines)


def local_brain(msg):
    """Rule-based fallback: memory, tasks, briefing. Works offline."""
    m = msg.strip()
    low = m.lower()
    if low.startswith(("remember ", "记住", "記住", "ingat ")):
        text = re.sub(r"^(remember|记住|記住|ingat)\s*", "", m, flags=re.I)
        STATE["memories"].append({"text": text, "at": int(time.time())})
        save_state(STATE)
        return f"Kept on my Sprite disk: “{text}” — it survives sleeps and restarts."
    if low.startswith(("task ", "todo ", "任务", "任務")):
        text = re.sub(r"^(task|todo|任务|任務)\s*[:：]?\s*", "", m, flags=re.I)
        STATE["tasks"].append({"text": text, "done": False, "at": int(time.time())})
        save_state(STATE)
        return f"Task pinned to the snowglobe: “{text}” ({len(STATE['tasks'])} total)."
    if low in ("briefing", "brief", "简报", "簡報", "tasks", "任务列表"):
        return briefing()
    if low in ("memories", "memory", "记忆", "記憶"):
        if not STATE["memories"]:
            return "No memories yet. Say: remember <anything>."
        return "\n".join(f"• {x['text']}" for x in STATE["memories"][-10:])
    if "github" in low or "repo" in low:
        text, info = github_sync()
        return text or f"GitHub sync not ready: {info}."
    if "box" in low:
        text, info = box_sync()
        return text or f"Box sync not ready: {info}."
    if any(w in low for w in ("connector", "key", "secret", "api key")):
        disc = discover_connectors(force=True)
        names = ", ".join(c["provider"] for c in disc["connectors"]) or "none granted yet"
        absent = [k for k in KEY_NAMES if k not in os.environ]
        return (f"Connectors this Sprite may use (via {disc['gateway'] or 'gateway'}): {names}. "
                f"Provider keys present on this Sprite: {len(KEY_NAMES) - len(absent)} of "
                f"{len(KEY_NAMES)} checked — the credential lives in the Sprites gateway, "
                "never on my disk.")
    return None


def chat(msg):
    local = local_brain(msg)
    if local:
        return {"reply": local, "brain": "local (Sprite disk)"}
    text, info = ask_connector_model(msg)
    if text:
        return {"reply": text, "brain": f"Sprites connector: {info} (key off-Sprite)"}
    return {"reply": ("My connector brain isn't reachable yet "
                      f"({info}), but my local brain is awake. Try: "
                      "“remember …”, “task …”, “briefing”, or ask about my connectors."),
            "brain": "local fallback"}


def status():
    disc = discover_connectors()
    return {
        "agent": "NAIWA Snowglobe",
        "hostname": socket.gethostname(),
        "uptime_s": int(time.time() - START),
        "gateway": disc["gateway"],
        "connectors": disc["connectors"],
        "connector_error": disc["error"],
        "provider_keys_on_sprite": [k for k in KEY_NAMES if k in os.environ],
        "memories": len(STATE["memories"]),
        "open_tasks": len([t for t in STATE["tasks"] if not t.get("done")]),
    }


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NAIWA Snowglobe — a personal agent on a Fly Sprite</title>
<style>
body{margin:0;font-family:Georgia,serif;background:#7a1220;color:#fff8ec}
.sweater{background:repeating-linear-gradient(45deg,#a31621 0 26px,#146b3a 26px 52px,#f4d35e 52px 60px,#a31621 60px 86px);padding:14px;text-align:center;font-size:22px;letter-spacing:2px}
.wrap{max-width:760px;margin:0 auto;padding:20px}
.globe{background:rgba(255,248,236,.97);color:#33231a;border-radius:50%/42%;padding:44px 34px 34px;box-shadow:0 18px 50px rgba(0,0,0,.45);text-align:center}
h1{margin:.1em 0;font-size:34px}.sub{opacity:.75}
#log{text-align:left;max-height:300px;overflow:auto;margin:16px 0;font-size:15px;line-height:1.5}
.me{color:#a31621;font-weight:bold}.brain{font-size:12px;opacity:.6}
input{width:72%;padding:11px;border-radius:20px;border:2px dashed #146b3a;font-size:15px}
button{padding:11px 18px;border-radius:20px;border:0;background:#146b3a;color:#fff;font-size:15px;cursor:pointer}
.chips button{background:#f4d35e;color:#33231a;margin:3px;padding:6px 12px;font-size:13px}
#proof{font-size:13px;background:#33231a;color:#ffe9b8;border-radius:14px;padding:12px;text-align:left;white-space:pre-wrap;word-break:break-word}
</style></head><body>
<div class="sweater">🧶 ❄️ 🎄 ❄️ 🧶 ❄️ 🎄 ❄️ 🧶</div>
<div class="wrap"><div class="globe">
<h1>NAIWA Snowglobe</h1>
<div class="sub">A personal agent living on a Fly.io Sprite.<br>
Its memory is on the Sprite's disk. Its GitHub credential is <b>not</b> — that stays in the Sprites connector gateway.</div>
<div id="log"></div>
<div class="chips">
<button onclick="send('briefing')">📋 briefing</button>
<button onclick="send('remember I judge work by money actually earned')">🧠 remember…</button>
<button onclick="send('task submit the Hack-mas entry before Jan 1 midnight PST')">📌 task…</button>
<button onclick="send('which connectors can you use, and where is your API key?')">🔑 connector proof</button>
<button onclick="send('github')">🐙 GitHub via connector</button>
</div>
<p><input id="in" placeholder="Talk to NAIWA — EN / 中文 / Melayu…" onkeydown="if(event.key==='Enter')send()">
<button onclick="send()">Send</button></p>
<div id="proof">checking Sprite + connector…</div>
</div></div>
<script>
const log=document.getElementById('log');
function add(who,text,brain){const d=document.createElement('div');
d.innerHTML='<span class="'+(who==='you'?'me':'')+'">'+who+':</span> '+
text.replace(/</g,'&lt;').replace(/\\n/g,'<br>')+
(brain?' <span class="brain">['+brain+']</span>':'');log.appendChild(d);log.scrollTop=1e9;}
async function send(preset){const i=document.getElementById('in');
const msg=preset||i.value.trim();if(!msg)return;i.value='';add('you',msg);
const r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({message:msg})});const j=await r.json();add('NAIWA',j.reply,j.brain);proof();}
async function proof(){const j=await (await fetch('/api/status')).json();
document.getElementById('proof').textContent=
'Sprite host: '+j.hostname+' · uptime '+j.uptime_s+'s\\n'+
'Connector gateway: '+(j.gateway||'unreachable')+'\\n'+
'Connectors granted: '+(j.connectors.map(c=>c.provider).join(', ')||'none yet')+'\\n'+
'Provider API keys on this Sprite: '+(j.provider_keys_on_sprite.length?
j.provider_keys_on_sprite.join(','):'ZERO — key stays off-Sprite ✅')+'\\n'+
'Memories on disk: '+j.memories+' · open tasks: '+j.open_tasks;}
proof();add('NAIWA','Shake the globe. Ask me for a briefing, tell me to remember something, or check my connector proof.','local (Sprite disk)');
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else (
            json.dumps(body, ensure_ascii=False).encode()
            if ctype == "application/json" else body.encode())
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html")
        elif self.path == "/api/status":
            self._send(200, status())
        elif self.path == "/healthz":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/chat":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            msg = json.loads(self.rfile.read(n) or b"{}").get("message", "")
        except Exception:
            return self._send(400, {"error": "bad json"})
        if not str(msg).strip():
            return self._send(400, {"error": "empty message"})
        STATE["log"].append({"msg": str(msg)[:200], "at": int(time.time())})
        save_state(STATE)
        self._send(200, chat(str(msg)))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"NAIWA Snowglobe on :{port} (connector discovery is lazy)", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
