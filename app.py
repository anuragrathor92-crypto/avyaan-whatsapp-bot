import threading
import os
import re
import json
import datetime
from collections import deque
import requests
import feedparser
from flask import Flask, request, jsonify, send_from_directory, Response
from dotenv import load_dotenv
from sheets_helper import append_customer, is_existing_customer

load_dotenv()

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "avyaan_verify_2026")
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID", "1530172053516995")
ADMIN_PHONE = os.getenv("ADMIN_PHONE", "919557777987")
GROUP_LINK = os.getenv("GROUP_LINK", "https://chat.whatsapp.com/HV4WAXTlCslJ9dBOuUFwzn")
YOUTUBE_LINK = os.getenv("YOUTUBE_LINK", "https://www.youtube.com/@anuragrathorofficial?sub_confirmation=1")
FACEBOOK_LINK = os.getenv("FACEBOOK_LINK", "https://www.facebook.com/anuragrathorofficial/")
INSTAGRAM_LINK = os.getenv("INSTAGRAM_LINK", "https://www.instagram.com/anuragrathor.official/")
CRM_DRIVE_URL = os.getenv(
    "CRM_DRIVE_URL",
    "https://drive.google.com/uc?export=download&id=1crG6TU6enzpdXiczMPDVXuZeAzuWUml2",
)

GRAPH_API_URL = f"https://graph.facebook.com/v25.0/{PHONE_NUMBER_ID}/messages"
RECENT_MEDIA_QUEUE = deque(maxlen=20)

TOKEN_STATE = {"date": "", "last_num": 0, "serving_code": "", "tokens": []}


def ensure_today_token_state():
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    if TOKEN_STATE.get("date") != today:
        pending = [t for t in TOKEN_STATE.get("tokens", []) if t.get("status") in ("waiting", "serving")]
        TOKEN_STATE["date"] = today
        if pending:
            TOKEN_STATE["tokens"] = pending
            max_num = max([int(t.get("num", 0) or 0) for t in pending] + [int(TOKEN_STATE.get("last_num", 0) or 0)])
            TOKEN_STATE["last_num"] = max_num
            if not any(t.get("code") == TOKEN_STATE.get("serving_code") for t in pending):
                TOKEN_STATE["serving_code"] = ""
        else:
            TOKEN_STATE["last_num"] = 0
            TOKEN_STATE["serving_code"] = ""
            TOKEN_STATE["tokens"] = []
    return TOKEN_STATE


def issue_server_token(name: str, phone: str, service: str, source: str = "WhatsApp"):
    st = ensure_today_token_state()
    st["last_num"] += 1
    num = st["last_num"]
    code = f"AVN-{num:03d}"
    tok = {
        "code": code,
        "num": num,
        "name": name or f"ग्राहक #{num}",
        "phone": phone[-10:] if len(phone) >= 10 else phone,
        "service": service or "CSC सेवा",
        "time": datetime.datetime.now().strftime("%H:%M"),
        "status": "waiting",
        "source": source,
    }
    st["tokens"].append(tok)
    return tok, st


def fetch_whatsapp_media(media_id: str):
    """Download incoming WhatsApp image or PDF bytes via Meta Graph API."""
    if not WHATSAPP_TOKEN or not media_id:
        return None, None
    try:
        headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
        meta_resp = requests.get(f"https://graph.facebook.com/v25.0/{media_id}", headers=headers, timeout=10).json()
        media_url = meta_resp.get("url")
        mime_type = meta_resp.get("mime_type", "application/octet-stream")
        if not media_url:
            return None, None
        file_resp = requests.get(media_url, headers=headers, timeout=15)
        if file_resp.status_code == 200:
            return file_resp.content, mime_type
    except Exception:
        pass
    return None, None


WHATSAPP_TEMPLATE_NAME = os.environ.get("WHATSAPP_TEMPLATE_NAME", "avyaan_token_alert").strip()
WHATSAPP_TEMPLATE_LANG = os.environ.get("WHATSAPP_TEMPLATE_LANG", "hi").strip() or "hi"
RECENT_USER_CHATS = {}
LAST_WA_STATUSES = []


WABA_ID = os.environ.get("WABA_ID", "").strip()
TEMPLATE_STATUS_CACHE = {"approved": False, "checked_at": 0.0, "status": "UNKNOWN"}


def check_template_approved(force: bool = False) -> bool:
    """Check Meta Graph API (cached 60s) if WHATSAPP_TEMPLATE_NAME is APPROVED."""
    import time
    if not WHATSAPP_TEMPLATE_NAME:
        return False
    now = time.time()
    if not force and (now - TEMPLATE_STATUS_CACHE["checked_at"]) < 60:
        return TEMPLATE_STATUS_CACHE["approved"]
    TEMPLATE_STATUS_CACHE["checked_at"] = now
    if WABA_ID and WHATSAPP_TOKEN:
        try:
            url = f"https://graph.facebook.com/v25.0/{WABA_ID}/message_templates"
            r = requests.get(
                url,
                headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
                params={"name": WHATSAPP_TEMPLATE_NAME},
                timeout=8,
            )
            data = r.json() if r.status_code == 200 else {}
            for item in data.get("data", []):
                if item.get("name") == WHATSAPP_TEMPLATE_NAME:
                    st = str(item.get("status", "")).upper()
                    TEMPLATE_STATUS_CACHE["status"] = st
                    TEMPLATE_STATUS_CACHE["approved"] = (st == "APPROVED")
                    return TEMPLATE_STATUS_CACHE["approved"]
        except Exception:
            pass
    return TEMPLATE_STATUS_CACHE["approved"]


def is_within_24h_window(phone: str) -> bool:
    ts = RECENT_USER_CHATS.get(phone)
    if not ts:
        return False
    return (datetime.datetime.now() - ts).total_seconds() < 86000


def send_whatsapp_template(to_phone: str, template_name: str, params=None, lang_code: str = None) -> dict:
    """Send an approved Meta Utility Template (works 24x7 even without prior customer message)."""
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        return {"error": "WHATSAPP_TOKEN or PHONE_NUMBER_ID not configured"}
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    tpl = {
        "name": template_name,
        "language": {"code": lang_code or WHATSAPP_TEMPLATE_LANG},
    }
    if params:
        tpl["components"] = [{
            "type": "body",
            "parameters": [{"type": "text", "text": str(p)[:120]} for p in params],
        }]
    payload = {
        "messaging_product": "whatsapp",
        "to": to_phone,
        "type": "template",
        "template": tpl,
    }
    resp = requests.post(GRAPH_API_URL, headers=headers, json=payload, timeout=15)
    return resp.json()


def send_whatsapp_smart(to_phone: str, message_text: str, template_params=None) -> dict:
    """Send free-form text if inside 24h window (or no template set), else send approved Utility Template."""
    tpl_err = None
    if WHATSAPP_TEMPLATE_NAME and not is_within_24h_window(to_phone):
        res = send_whatsapp_template(to_phone, WHATSAPP_TEMPLATE_NAME, params=template_params)
        if isinstance(res, dict) and "messages" in res:
            TEMPLATE_STATUS_CACHE["approved"] = True
            TEMPLATE_STATUS_CACHE["status"] = "APPROVED"
            res["_mode"] = "template"
            return res
        tpl_err = res
        LAST_WA_STATUSES.append({
            "to": to_phone,
            "status": "template_api_error",
            "errors": [res.get("error", res) if isinstance(res, dict) else str(res)],
            "time": datetime.datetime.now().strftime("%H:%M:%S"),
        })
        if len(LAST_WA_STATUSES) > 50:
            del LAST_WA_STATUSES[:-50]
    res = send_whatsapp_text(to_phone, message_text)
    if isinstance(res, dict) and "error" in res and WHATSAPP_TEMPLATE_NAME and not tpl_err:
        tpl_res = send_whatsapp_template(to_phone, WHATSAPP_TEMPLATE_NAME, params=template_params)
        if isinstance(tpl_res, dict) and "messages" in tpl_res:
            tpl_res["_mode"] = "template_fallback"
            return tpl_res
    if isinstance(res, dict):
        res["_mode"] = "text"
        if tpl_err:
            res["_template_error"] = tpl_err
    return res


def send_whatsapp_text(to_phone: str, message_text: str) -> dict:
    """Send a text message using Meta Official WhatsApp Cloud API."""
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        return {"error": "WHATSAPP_TOKEN or PHONE_NUMBER_ID not configured"}

    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to_phone,
        "type": "text",
        "text": {"preview_url": True, "body": message_text},
    }
    resp = requests.post(GRAPH_API_URL, headers=headers, json=payload, timeout=15)
    return resp.json()


@app.route("/", methods=["GET"])
def health():
    return jsonify({"status": "running", "service": "Avyaan Technology WhatsApp Bot"})




@app.route("/cm", methods=["GET"])
@app.route("/cm-kamal", methods=["GET"])
@app.route("/book", methods=["GET"])
@app.route("/appointment", methods=["GET"])
@app.route("/token", methods=["GET"])
def cm_kamal_booking_page():
    """Short public appointment booking page for CM Kamal Yojana."""
    return """<!DOCTYPE html>
<html lang="hi">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CM कमल योजना टोकन — AVYAAN TECHNOLOGY</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:linear-gradient(135deg,#064e3b,#0f172a);font-family:system-ui,-apple-system,sans-serif;color:#0f172a;display:flex;align-items:center;justify-content:center;padding:14px}
.card{max-width:440px;width:100%;background:#fff;border-radius:24px;padding:22px;box-shadow:0 24px 48px rgba(0,0,0,0.45)}
.hdr{background:linear-gradient(135deg,#ea580c,#c2410c);color:#fff;padding:16px;border-radius:16px;text-align:center;margin-bottom:14px}
.hdr h1{margin:0;font-size:20px;font-weight:900}
.hdr p{margin:4px 0 0;font-size:12.5px;opacity:.95}
.docs{background:#fff7ed;border:1.5px solid #fed7aa;border-radius:14px;padding:11px 14px;font-size:12.5px;color:#7c2d12;margin-bottom:14px;line-height:1.5}
label{display:block;font-size:12.5px;font-weight:800;color:#334155;margin:10px 0 4px}
input{width:100%;padding:11px 13px;border:1.5px solid #cbd5e1;border-radius:12px;font-size:15px;outline:none}
input:focus{border-color:#ea580c}
.btn{width:100%;margin-top:16px;padding:14px;border:none;border-radius:14px;background:linear-gradient(135deg,#16a34a,#15803d);color:#fff;font-size:16px;font-weight:900;cursor:pointer}
.btn:disabled{opacity:.6}
.res{display:none;margin-top:16px;background:#ecfdf5;border:2px solid #10b981;border-radius:18px;padding:18px;text-align:center}
.tok{font-size:44px;font-weight:950;color:#065f46;margin:6px 0}
.meta{font-size:13.5px;color:#064e3b;line-height:1.6}
.err{display:none;margin-top:12px;background:#fef2f2;border:1px solid #fecaca;color:#991b1b;padding:10px;border-radius:12px;font-size:13px;font-weight:700}
.foot{text-align:center;margin-top:14px;font-size:11.5px;color:#64748b}
</style>
</head>
<body>
<div class="card">
  <div class="hdr">
    <h1>🪷 CM कमल योजना — ऑनलाइन टोकन</h1>
    <p>AVYAAN TECHNOLOGY • 76 कुंवरपुर, बरेली</p>
  </div>
  <form id="cmForm" onsubmit="bookCmToken(event)">
    <label>पूरा नाम *</label>
    <input id="cmName" type="text" required placeholder="जैसे: राकेश कुमार">
    <label>मोबाइल नंबर (10 अंक) *</label>
    <input id="cmPhone" type="tel" maxlength="10" required placeholder="जैसे: 9876543210">
    <label>पता / मोहल्ला / गाँव (वैकल्पिक)</label>
    <input id="cmCity" type="text" placeholder="जैसे: कुंवरपुर, बरेली">
    <button class="btn" id="cmBtn" type="submit">🎫 मेरा टोकन बुक करें</button>
  </form>
  <div class="err" id="cmErr"></div>
  <div class="res" id="cmRes">
    <div style="font-size:13px;font-weight:800;color:#047857">✅ आपका अपॉइंटमेंट / टोकन कन्फर्म हो गया!</div>
    <div class="tok" id="resCode">AVN-001</div>
    <div class="meta" id="resMeta"></div>
  </div>
  <div class="foot">सहायता के लिए संपर्क: 📞 9557777987</div>
</div>
<script>
async function bookCmToken(e){
  e.preventDefault();
  const btn = document.getElementById("cmBtn");
  const errEl = document.getElementById("cmErr");
  const resEl = document.getElementById("cmRes");
  errEl.style.display = "none";
  const name = document.getElementById("cmName").value.trim();
  const phone = document.getElementById("cmPhone").value.replace(/\D/g, "").slice(-10);
  const city = document.getElementById("cmCity").value.trim() || "बरेली";
  if(phone.length !== 10){
    errEl.textContent = "कृपया सही 10-अंकों का मोबाइल नंबर डालें।";
    errEl.style.display = "block";
    return;
  }
  btn.disabled = true; btn.textContent = "टोकन बन रहा है...";
  try{
    const r = await fetch("/api/cm-kamal-book", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name, phone, city})
    });
    const d = await r.json();
    if(d && d.ok && d.token){
      document.getElementById("cmForm").style.display = "none";
      document.getElementById("resCode").textContent = d.token.code;
      const waTxt = encodeURIComponent(`नमस्ते AVYAAN TECHNOLOGY! मेरा CM कमल योजना टोकन नंबर ${d.token.code} है (नाम: ${d.token.name})।`);
      document.getElementById("resMeta").innerHTML =
        `<b>नाम:</b> ${d.token.name}<br>` +
        `<b>सेवा:</b> ${d.token.service}<br>` +
        `<b>अभी चल रहा टोकन:</b> ${d.serving_code || "जल्द शुरू"}<br>` +
        `<b>आपसे आगे प्रतीक्षा में:</b> ${d.waiting_ahead} लोग<br>` +
        (d.duplicate ? `<div style="margin-top:6px;color:#b45309;font-weight:700">ℹ️ आपका यह टोकन पहले से सक्रिय है।</div>` : "") +
        `<a href="https://wa.me/918272880987?text=${waTxt}" target="_blank" style="display:inline-block;margin-top:12px;padding:10px 16px;background:#16a34a;color:#fff;border-radius:12px;text-decoration:none;font-weight:800;font-size:13.5px">💬 WhatsApp पर टोकन सेव करें</a>`;
      resEl.style.display = "block";
    }else{
      errEl.textContent = (d && d.error) || "टोकन बुक नहीं हो सका, कृपया पुनः प्रयास करें।";
      errEl.style.display = "block";
    }
  }catch(ex){
    errEl.textContent = "नेटवर्क त्रुटि, कृपया पुनः प्रयास करें।";
    errEl.style.display = "block";
  }finally{
    btn.disabled = false; btn.textContent = "🎫 मेरा टोकन बुक करें";
  }
}
</script>
</body></html>""", 200


@app.route("/api/cm-kamal-book", methods=["POST"])
def api_cm_kamal_book():
    """Book CM Kamal Yojana appointment directly into active live Token Queue (no duplicates)."""
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name", "")).strip()
    phone10 = "".join(ch for ch in str(payload.get("phone", "")) if ch.isdigit())[-10:]
    city = str(payload.get("city", "बरेली")).strip() or "बरेली"
    if len(phone10) != 10:
        return jsonify({"ok": False, "error": "सही 10-अंकों का मोबाइल नंबर डालें।"}), 400
    st = ensure_today_token_state()
    existing = next((t for t in st["tokens"] if t.get("phone") == phone10 and t.get("status") in ("waiting", "serving")), None)
    if existing:
        waiting_ahead = sum(1 for x in st["tokens"] if x.get("status") == "waiting" and int(x.get("num", 0) or 0) < int(existing.get("num", 0) or 0))
        return jsonify({"ok": True, "duplicate": True, "token": existing, "serving_code": st.get("serving_code") or "जल्द शुरू", "waiting_ahead": waiting_ahead}), 200
    tok, st = issue_server_token(name or "ग्राहक", phone10, "CM कमल योजना", source="CM-Kamal-QR")
    waiting_ahead = sum(1 for x in st["tokens"] if x.get("status") == "waiting" and int(x.get("num", 0) or 0) < int(tok.get("num", 0) or 0))
    cur_srv = st.get("serving_code") or "जल्द शुरू"
    def _bg_notify():
        try:
            append_customer("91" + phone10, name or "ग्राहक", "CM कमल योजना", city)
        except Exception:
            pass
        try:
            wa_msg = (
                f"🪷 *AVYAAN TECHNOLOGY — CM कमल योजना टोकन*\n\n"
                f"नमस्ते {tok['name']} जी! 🙏\n"
                f"आपका टोकन नंबर: *{tok['code']}*\n"
                f"सेवा: CM कमल योजना\n"
                f"अभी चल रहा टोकन: *{cur_srv}*\n"
                f"आपसे आगे प्रतीक्षा में: *{waiting_ahead}* लोग\n\n"
                f"📍 76 कुंवरपुर, बरेली"
            )
            send_whatsapp_smart("91" + phone10, wa_msg, template_params=[tok["name"], tok["code"], "CM कमल योजना", cur_srv, str(waiting_ahead)])
        except Exception:
            pass
    threading.Thread(target=_bg_notify, daemon=True).start()
    return jsonify({"ok": True, "duplicate": False, "token": tok, "serving_code": cur_srv, "waiting_ahead": waiting_ahead}), 200


@app.route("/tv", methods=["GET"])
def tv_token_display():
    """Standalone live TV / waiting-area display screen for Avyaan Technology."""
    return """<!DOCTYPE html>
<html lang="hi">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AVYAAN TECHNOLOGY — लाइव टोकन स्क्रीन</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:linear-gradient(135deg,#020617,#0f172a,#1e1b4b);color:#fff;font-family:system-ui,-apple-system,sans-serif;display:flex;flex-direction:column;justify-content:space-between;padding:24px}
.top{display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid rgba(255,255,255,0.12);padding-bottom:14px}
.brand{font-size:28px;font-weight:900;letter-spacing:.5px;color:#34d399}
.sub{font-size:14px;color:#cbd5e1}
.btn{background:#10b981;color:#022c22;border:none;padding:10px 18px;border-radius:12px;font-weight:800;font-size:14px;cursor:pointer}
.main{display:grid;grid-template-columns:1.2fr 1fr;gap:24px;margin:20px 0;flex:1}
@media(max-width:900px){.main{grid-template-columns:1fr}}
.now{background:rgba(16,185,129,0.12);border:3px solid #10b981;border-radius:28px;padding:30px;display:flex;flex-direction:column;justify-content:center;align-items:center;text-align:center}
.now-lbl{font-size:20px;font-weight:800;color:#6ee7b7;letter-spacing:1px}
.now-code{font-size:110px;font-weight:950;line-height:1.05;color:#fff;margin:14px 0;text-shadow:0 8px 30px rgba(16,185,129,0.45)}
.now-name{font-size:34px;font-weight:800;color:#fde68a}
.now-svc{font-size:20px;color:#cbd5e1;margin-top:8px}
.queue{background:rgba(255,255,255,0.06);border:2px solid rgba(255,255,255,0.12);border-radius:28px;padding:24px}
.q-title{font-size:20px;font-weight:800;color:#93c5fd;margin:0 0 16px}
.q-item{display:flex;justify-content:space-between;align-items:center;background:rgba(255,255,255,0.07);padding:14px 18px;border-radius:16px;margin-bottom:10px;font-size:20px;font-weight:700}
.q-code{background:#2563eb;color:#fff;padding:6px 14px;border-radius:10px;font-weight:900}
.foot{display:flex;justify-content:space-between;align-items:center;font-size:14px;color:#94a3b8;border-top:1px solid rgba(255,255,255,0.12);padding-top:12px}
</style>
</head>
<body>
<div class="top">
  <div>
    <div class="brand">AVYAAN TECHNOLOGY (CSC Hub)</div>
    <div class="sub">76 कुंवरपुर, बरेली • जन सेवा केंद्र लाइव कतार</div>
  </div>
  <div style="display:flex;gap:12px;align-items:center">
    <div id="clock" style="font-size:18px;font-weight:700;color:#e2e8f0"></div>
    <button class="btn" id="voiceBtn" onclick="toggleVoice()">🔊 आवाज़: बंद (चालू करें)</button>
  </div>
</div>
<div class="main">
  <div class="now">
    <div class="now-lbl">अभी चल रहा टोकन (NOW SERVING)</div>
    <div class="now-code" id="nowCode">---</div>
    <div class="now-name" id="nowName">प्रतीक्षा करें...</div>
    <div class="now-svc" id="nowSvc"></div>
  </div>
  <div class="queue">
    <div class="q-title">अगली प्रतीक्षा कतार (<span id="waitCount">0</span> लोग)</div>
    <div id="qList">कोई टोकन प्रतीक्षा में नहीं</div>
  </div>
</div>
<div class="foot">
  <div>WhatsApp पर टोकन पाने के लिए +91 82728 80987 पर "टोकन" भेजें</div>
  <div id="stats">कुल आज: 0 | पूर्ण: 0</div>
</div>
<script>
let voiceOn = false, lastSpoken = "";
function toggleVoice(){
  voiceOn = !voiceOn;
  document.getElementById("voiceBtn").textContent = voiceOn ? "🔊 आवाज़: चालू है" : "🔊 आवाज़: बंद (चालू करें)";
}
function speak(txt){
  if(!voiceOn || !window.speechSynthesis) return;
  try{
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(txt);
    u.lang = "hi-IN"; u.rate = 0.92;
    window.speechSynthesis.speak(u);
  }catch(e){}
}
async function refreshTv(){
  try{
    const r = await fetch("/api/tokens");
    const d = await r.json();
    const toks = d.tokens || [];
    const srv = toks.find(t => t.code === d.serving_code) || toks.find(t => t.status === "serving");
    const waiting = toks.filter(t => t.status === "waiting");
    const doneCnt = toks.filter(t => t.status === "done").length;
    document.getElementById("nowCode").textContent = srv ? srv.code : "---";
    document.getElementById("nowName").textContent = srv ? (srv.name + " जी") : "काउंटर तैयार है";
    document.getElementById("nowSvc").textContent = srv ? srv.service : "";
    document.getElementById("waitCount").textContent = waiting.length;
    document.getElementById("stats").textContent = "कुल टोकन: " + toks.length + " | पूर्ण: " + doneCnt;
    if(srv && srv.code !== lastSpoken){
      lastSpoken = srv.code;
      speak("टोकन नंबर " + srv.code.replace("AVN-", "") + ", " + srv.name + " जी, कृपया काउंटर पर आएं।");
    }
    const qEl = document.getElementById("qList");
    if(!waiting.length){ qEl.innerHTML = "<div style='color:#94a3b8'>अभी कोई प्रतीक्षा में नहीं है</div>"; }
    else{
      qEl.innerHTML = waiting.slice(0, 6).map(t => `<div class="q-item"><span>${t.name}</span><span class="q-code">${t.code}</span></div>`).join("");
    }
  }catch(e){}
}
setInterval(() => { document.getElementById("clock").textContent = new Date().toLocaleTimeString("hi-IN"); }, 1000);
setInterval(refreshTv, 4000);
refreshTv();
</script>
</body></html>""", 200


@app.route("/crm", methods=["GET"])
def crm_hub():
    """Serve local all_in_one_csc_hub.html from repo first (always up to date), with Drive fallback."""
    local_hub = os.path.join(BASE_DIR, "all_in_one_csc_hub.html")
    if os.path.exists(local_hub):
        resp = send_from_directory(BASE_DIR, "all_in_one_csc_hub.html")
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return resp

    if CRM_DRIVE_URL:
        try:
            r = requests.get(CRM_DRIVE_URL, timeout=10)
            if r.status_code == 200 and "<html" in r.text.lower():
                return Response(
                    r.content,
                    status=200,
                    mimetype="text/html",
                    headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
                )
        except Exception:
            pass

    resp = send_from_directory(BASE_DIR, "crm.html")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


@app.route("/api/print-queue", methods=["GET"])
def get_print_queue():
    """Return recent incoming WhatsApp images/PDFs for 1-click Auto-Clean & Print in CRM."""
    items = [
        {
            "id": m["id"],
            "name": m["name"],
            "phone": m["phone"],
            "type": m["type"],
            "filename": m["filename"],
            "time": m["time"],
        }
        for m in RECENT_MEDIA_QUEUE
    ]
    return jsonify({"items": items}), 200


@app.route("/api/media/<media_id>", methods=["GET"])
def serve_queue_media(media_id):
    """Serve buffered WhatsApp image/PDF bytes to the CRM print enhancer."""
    for m in RECENT_MEDIA_QUEUE:
        if m["id"] == media_id:
            return Response(m["data"], status=200, mimetype=m["mime"])
    return jsonify({"error": "Not found"}), 404


@app.route("/follow", methods=["GET"])
def social_follow_hub():
    """Premium 4-button Social Follow & Group Join page for customers."""
    return f"""<!DOCTYPE html>
<html lang="hi">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AVYAAN TECHNOLOGY — जुड़ें व फॉलो करें</title>
<style>
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#0f172a,#1e1b4b);font-family:system-ui,sans-serif;padding:16px;color:#fff}}
.card{{max-width:400px;width:100%;background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.18);border-radius:24px;padding:28px 22px;text-align:center;box-shadow:0 20px 40px rgba(0,0,0,0.4)}}
h1{{margin:0 0 6px;font-size:22px;letter-spacing:0.5px}}
p{{margin:0 0 22px;font-size:13px;color:#cbd5e1}}
.btn{{display:block;text-decoration:none;color:#fff;font-weight:700;font-size:15px;padding:14px 18px;border-radius:14px;margin-bottom:12px;transition:transform .15s}}
.btn:active{{transform:scale(0.98)}}
.wa{{background:#16a34a}}.yt{{background:#dc2626}}.fb{{background:#2563eb}}.ig{{background:linear-gradient(45deg,#f58529,#dd2a7b,#8134af)}}
.foot{{margin-top:14px;font-size:12px;color:#94a3b8}}
</style>
</head>
<body>
<div class="card">
<h1>AVYAAN TECHNOLOGY</h1>
<p>सरकारी योजनाओं, भर्तियों व CSC अपडेट के लिए चारों से जुड़ें:</p>
<a class="btn wa" href="{GROUP_LINK}" target="_blank">🟢 WhatsApp ग्रुप जॉइन करें</a>
<a class="btn yt" href="{YOUTUBE_LINK}" target="_blank">🔴 YouTube Subscribe करें</a>
<a class="btn fb" href="{FACEBOOK_LINK}" target="_blank">🔵 Facebook Follow करें</a>
<a class="btn ig" href="{INSTAGRAM_LINK}" target="_blank">🟣 Instagram Follow करें</a>
<div class="foot">📍 76 कुंवरपुर, बरेली | 📞 9557777987</div>
</div>
</body></html>""", 200


@app.route("/privacy", methods=["GET"])
def privacy_policy():
    """Privacy Policy page for Meta App Publishing."""
    return (
        "<html><head><meta charset='utf-8'><title>Avyaan Technology - Privacy Policy</title></head>"
        "<body style='font-family:sans-serif;max-width:720px;margin:40px auto;line-height:1.6'>"
        "<h1>Avyaan Technology — Privacy Policy</h1>"
        "<p>Avyaan Technology collects customer contact details (name, phone number, address, and service inquiry) "
        "solely to respond to WhatsApp inquiries, share requested government scheme/job updates, and provide CSC services.</p>"
        "<p>We do not sell or share customer data with third parties. For data deletion requests, contact +91 9557777987.</p>"
        "</body></html>"
    ), 200




@app.route("/api/wa-debug", methods=["GET"])
def api_wa_debug():
    """Live Meta WhatsApp delivery status & config diagnostic."""
    return jsonify({
        "token_configured": bool(WHATSAPP_TOKEN),
        "phone_number_id_configured": bool(PHONE_NUMBER_ID),
        "template_name": WHATSAPP_TEMPLATE_NAME or "(not set - 24h window rule applies)",
        "auto_wa_ready": check_template_approved(),
        "template_status": TEMPLATE_STATUS_CACHE.get("status", "UNKNOWN"),
        "template_lang": WHATSAPP_TEMPLATE_LANG,
        "active_24h_customers_count": len(RECENT_USER_CHATS),
        "recent_delivery_statuses": LAST_WA_STATUSES[-15:],
    }), 200

SMS_GATEWAY_URL = os.environ.get("SMS_GATEWAY_URL", "https://www.traccar.org/sms/").strip() or "https://www.traccar.org/sms/"
SMS_GATEWAY_TOKEN = os.environ.get("SMS_GATEWAY_TOKEN", "").strip()


def send_android_sms(phone10: str, message_text: str, sms_token: str = "", sms_url: str = "") -> dict:
    """Send free SMS via user's own Android SIM using Traccar SMS Gateway."""
    tok = (sms_token or SMS_GATEWAY_TOKEN).strip()
    url = (sms_url or SMS_GATEWAY_URL).strip() or "https://www.traccar.org/sms/"
    p10 = "".join(ch for ch in str(phone10) if ch.isdigit())[-10:]
    if not tok:
        return {"ok": False, "error": "SMS token not set"}
    if len(p10) != 10:
        return {"ok": False, "error": "Invalid 10-digit phone"}
    try:
        r = requests.post(
            url,
            headers={"Authorization": tok, "Content-Type": "application/json"},
            json={"to": "+91" + p10, "message": message_text},
            timeout=12,
        )
        ok = 200 <= r.status_code < 300
        return {"ok": ok, "status_code": r.status_code, "body": r.text[:200]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


UPI_PAYMENT_EVENTS = []


@app.route("/api/upi-webhook", methods=["GET", "POST"])
def api_upi_webhook():
    """Receive UPI credit SMS/notification from shop Android phone and serve latest event to CRM Soundbox."""
    if request.method == "GET":
        latest = UPI_PAYMENT_EVENTS[-1] if UPI_PAYMENT_EVENTS else None
        return jsonify({"ok": True, "latest": latest, "count": len(UPI_PAYMENT_EVENTS)}), 200
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = request.form.to_dict() if request.form else {}
    raw_text = str(
        payload.get("text")
        or payload.get("message")
        or payload.get("body")
        or payload.get("sms")
        or payload.get("content")
        or payload.get("msg")
        or ""
    ).strip()
    if raw_text and re.search(r"\b(?:debited|withdrawn|spent|sent\s+to)\b", raw_text, re.I) and not re.search(r"\b(?:credited|received)\b", raw_text, re.I):
        return jsonify({"ok": True, "ignored": "debit_sms"}), 200
    amt = payload.get("amount")
    if amt is None and raw_text:
        m = re.search(r"(?:rs\.?|inr|₹)\s*([0-9,]+(?:\.[0-9]{1,2})?)", raw_text, re.I)
        if not m:
            m = re.search(r"(?:credited\s+(?:by|with|for)|received)\s+(?:rs\.?|inr|₹)?\s*([0-9,]+(?:\.[0-9]{1,2})?)", raw_text, re.I)
        if m:
            amt = m.group(1).replace(",", "")
    try:
        amt_val = float(str(amt).replace(",", "")) if amt is not None else 0.0
    except Exception:
        amt_val = 0.0
    if amt_val <= 0:
        return jsonify({"ok": False, "error": "Amount not found"}), 400
    payer = str(payload.get("payer", "")).strip()
    if not payer and raw_text:
        pm = re.search(r"(?:from|trf\s+from)\s+([A-Za-z0-9 ._@-]{2,35})", raw_text, re.I)
        if pm:
            payer = pm.group(1).strip()
    ev = {
        "id": f"upi_{int(datetime.datetime.now().timestamp() * 1000)}",
        "amount": int(amt_val) if amt_val.is_integer() else round(amt_val, 2),
        "payer": payer,
        "time": datetime.datetime.now().strftime("%H:%M:%S"),
    }
    UPI_PAYMENT_EVENTS.append(ev)
    if len(UPI_PAYMENT_EVENTS) > 50:
        del UPI_PAYMENT_EVENTS[:-50]
    return jsonify({"ok": True, "event": ev}), 200


@app.route("/api/send-sms", methods=["POST"])
def api_send_sms():
    payload = request.get_json(silent=True) or {}
    phone = payload.get("phone", "")
    msg = str(payload.get("message", "")).strip()
    if not msg:
        name = str(payload.get("name", "Grahak")).strip() or "Grahak"
        service = str(payload.get("service", "CSC Seva")).strip() or "CSC Seva"
        status = str(payload.get("status", "Confirm")).strip() or "Confirm"
        msg = f"AVYAAN TECHNOLOGY: Namaste {name} ji, aapki seva {service} ({status}) darj ho gayi hai. - 76 Kunwarpur, Bareilly"
    res = send_android_sms(phone, msg, sms_token=payload.get("sms_token", ""), sms_url=payload.get("sms_url", ""))
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/send-whatsapp", methods=["POST"])
def api_send_whatsapp():
    """Send background WhatsApp message from CRM without any browser popup."""
    payload = request.get_json(silent=True) or {}
    raw_phone = "".join(ch for ch in str(payload.get("phone", "")) if ch.isdigit())
    if len(raw_phone) == 10:
        to_phone = "91" + raw_phone
    elif len(raw_phone) == 12 and raw_phone.startswith("91"):
        to_phone = raw_phone
    else:
        return jsonify({"ok": False, "error": "Invalid 10-digit phone"}), 400
    msg = str(payload.get("message", "")).strip()
    if not msg:
        name = str(payload.get("name", "ग्राहक")).strip() or "ग्राहक"
        service = str(payload.get("service", "CSC सेवा")).strip() or "CSC सेवा"
        status = str(payload.get("status", "Pending")).strip() or "Pending"
        due = payload.get("due", 0)
        due_line = f"\nबकाया राशि: ₹{due}" if str(due).isdigit() and int(due) > 0 else ""
        msg = (
            f"✅ *AVYAAN TECHNOLOGY — रजिस्ट्रेशन कन्फर्म*\n\n"
            f"नमस्ते {name} जी! 🙏\n"
            f"आपका विवरण हमारे सिस्टम में दर्ज हो गया है:\n"
            f"सेवा: *{service}*\n"
            f"स्थिति: *{status}*{due_line}\n\n"
            f"📍 76 कुंवरपुर, बरेली | 📞 9557777987"
        )
    st_tok = ensure_today_token_state()
    cur_srv_now = st_tok.get("serving_code") or "जल्द शुरू"
    wait_cnt_now = sum(1 for x in st_tok["tokens"] if x.get("status") == "waiting")
    tpl_params = [
        str(payload.get("name", "ग्राहक")).strip() or "ग्राहक",
        str(payload.get("token_code", payload.get("status", "रजिस्टर्ड"))).strip() or "रजिस्टर्ड",
        str(payload.get("service", "अन्य CSC सेवा")).strip() or "अन्य CSC सेवा",
        cur_srv_now,
        str(wait_cnt_now),
    ]
    res = send_whatsapp_smart(to_phone, msg, template_params=tpl_params)
    ok = isinstance(res, dict) and ("messages" in res)
    return jsonify({"ok": ok, "wa_result": res}), (200 if ok else 502)

@app.route("/api/tokens", methods=["GET", "POST"])
def handle_tokens_api():
    st = ensure_today_token_state()
    if request.method == "GET":
        ready = check_template_approved()
        out = dict(st)
        out["auto_wa_ready"] = ready
        out["template_status"] = TEMPLATE_STATUS_CACHE.get("status", "UNKNOWN")
        return jsonify(out), 200
    payload = request.get_json(silent=True) or {}
    action = payload.get("action", "")
    wa_result = None
    sms_result = None

    if action == "reset":
        st["last_num"] = 0
        st["serving_code"] = ""
        st["tokens"] = []
    elif action == "add" and isinstance(payload.get("token"), dict):
        tok = payload["token"]
        if not any(t.get("code") == tok.get("code") for t in st["tokens"]):
            st["tokens"].append(tok)
            st["last_num"] = max(st["last_num"], int(tok.get("num", 0) or 0))
            phone10 = str(tok.get("phone", "")).strip()
            if payload.get("send_whatsapp", True) and len(phone10) == 10:
                cur_srv = st.get("serving_code") or "जल्द शुरू"
                waiting_ahead = sum(1 for x in st["tokens"] if x.get("status") == "waiting" and x.get("num", 0) < int(tok.get("num", 0) or 0))
                wa_msg = (
                    f"🎫 *AVYAAN TECHNOLOGY — टोकन / अपॉइंटमेंट कन्फर्म*\n\n"
                    f"नमस्ते {tok.get('name', 'ग्राहक')} जी! 🙏\n"
                    f"आपका टोकन नंबर: *{tok.get('code')}*\n"
                    f"सेवा: {tok.get('service', 'CSC सेवा')}\n"
                    f"अभी चल रहा टोकन: *{cur_srv}*\n"
                    f"आपसे आगे प्रतीक्षा में: *{waiting_ahead}* लोग\n\n"
                    f"📍 76 कुंवरपुर, बरेली"
                )
                wa_result = send_whatsapp_smart("91" + phone10, wa_msg, template_params=[tok.get("name", "ग्राहक"), tok.get("code", "AVN-001"), tok.get("service", "अन्य CSC सेवा"), cur_srv, str(waiting_ahead)])
            if payload.get("send_sms") and len(phone10) == 10:
                cur_srv = st.get("serving_code") or "Jald Shuru"
                waiting_ahead = sum(1 for x in st["tokens"] if x.get("status") == "waiting" and x.get("num", 0) < int(tok.get("num", 0) or 0))
                sms_msg = f"AVYAAN TECHNOLOGY: Namaste {tok.get('name', 'Grahak')} ji, Token: {tok.get('code')}, Seva: {tok.get('service', 'CSC')}, Chal raha: {cur_srv}, Aage: {waiting_ahead} log. - Bareilly"
                sms_result = send_android_sms(phone10, sms_msg, sms_token=payload.get("sms_token", ""), sms_url=payload.get("sms_url", ""))
    elif action == "serve":
        code = payload.get("code", "")
        served_tok = None
        for t in st["tokens"]:
            if t.get("status") == "serving" and t.get("code") != code:
                t["status"] = "done"
            if t.get("code") == code:
                t["status"] = "serving"
                served_tok = t
        st["serving_code"] = code

        if payload.get("send_whatsapp", True) and served_tok:
            p10 = str(served_tok.get("phone", "")).strip()
            if len(p10) == 10:
                call_msg = (
                    f"🔔 *आपका नंबर आ गया है! — AVYAAN TECHNOLOGY*\n\n"
                    f"नमस्ते {served_tok.get('name', 'ग्राहक')} जी! 🙏\n"
                    f"आपका टोकन नंबर *{served_tok.get('code')}* अभी काउंटर पर बुलाया जा रहा है।\n"
                    f"कृपया तुरंत काउंटर पर आएं!\n\n"
                    f"📍 76 कुंवरपुर, बरेली"
                )
                wa_result = send_whatsapp_smart("91" + p10, call_msg, template_params=[served_tok.get("name", "ग्राहक"), served_tok.get("code", ""), served_tok.get("service", "CSC सेवा"), served_tok.get("code", ""), "0 (अभी काउंटर पर आएं)"])
        if payload.get("send_sms") and served_tok:
            p10_s = str(served_tok.get("phone", "")).strip()
            if len(p10_s) == 10:
                sms_call = f"AVYAAN TECHNOLOGY: Namaste {served_tok.get('name', 'Grahak')} ji, aapka Token {served_tok.get('code')} abhi counter par bulaya ja raha hai. Kripya turant counter par aayein!"
                sms_result = send_android_sms(p10_s, sms_call, sms_token=payload.get("sms_token", ""), sms_url=payload.get("sms_url", ""))

            # Notify next waiting customer to get ready
            waiting_list = [x for x in st["tokens"] if x.get("status") == "waiting"]
            if waiting_list:
                nxt = waiting_list[0]
                np10 = str(nxt.get("phone", "")).strip()
                if len(np10) == 10:
                    nxt_msg = (
                        f"⏳ *तैयार रहें — अगला नंबर आपका है!*\n\n"
                        f"नमस्ते {nxt.get('name', 'ग्राहक')} जी,\n"
                        f"अभी टोकन *{code}* चल रहा है। इसके तुरंत बाद आपका टोकन *{nxt.get('code')}* बुलाया जाएगा।\n\n"
                        f"📍 AVYAAN TECHNOLOGY, 76 कुंवरपुर, बरेली"
                    )
                    send_whatsapp_text("91" + np10, nxt_msg)
    elif action == "status":
        code = payload.get("code", "")
        new_status = payload.get("status", "done")
        target_tok = None
        for t in st["tokens"]:
            if t.get("code") == code:
                t["status"] = new_status
                target_tok = t
        if st.get("serving_code") == code and new_status != "serving":
            st["serving_code"] = ""
        if payload.get("send_whatsapp", True) and new_status == "done" and target_tok:
            p10 = str(target_tok.get("phone", "")).strip()
            if len(p10) == 10:
                done_msg = (
                    f"✅ *काम पूरा हुआ — AVYAAN TECHNOLOGY*\n\n"
                    f"धन्यवाद {target_tok.get('name', 'ग्राहक')} जी! 🙏\n"
                    f"आपका टोकन *{code}* ({target_tok.get('service', 'CSC सेवा')}) पूरा हो गया है।\n"
                    f"दोबारा सेवा का अवसर देने के लिए धन्यवाद!"
                )
                wa_result = send_whatsapp_text("91" + p10, done_msg)

    return jsonify({"status": "ok", "state": st, "wa_result": wa_result, "sms_result": sms_result}), 200


@app.route("/webhook", methods=["GET"])
def verify_webhook():
    """Meta Cloud API Webhook Verification."""
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        return challenge, 200
    return "Verification failed", 403


@app.route("/webhook", methods=["POST"])
def receive_message():
    """Handle incoming WhatsApp messages, media print queue, auto-reply, and log to Google Sheet."""
    data = request.get_json(silent=True) or {}

    try:
        entries = data.get("entry", [])
        for entry in entries:
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for st_item in value.get("statuses", []):
                    LAST_WA_STATUSES.append({
                        "to": st_item.get("recipient_id"),
                        "status": st_item.get("status"),
                        "errors": st_item.get("errors", []),
                        "time": datetime.datetime.now().strftime("%H:%M:%S"),
                    })
                    if len(LAST_WA_STATUSES) > 50:
                        del LAST_WA_STATUSES[:-50]
                for in_msg in value.get("messages", []):
                    sender_num = in_msg.get("from")
                    if sender_num:
                        RECENT_USER_CHATS[sender_num] = datetime.datetime.now()
                messages = value.get("messages", [])
                contacts = value.get("contacts", [])

                if not messages:
                    continue

                contact_name = (
                    contacts[0].get("profile", {}).get("name", "Customer")
                    if contacts
                    else "Customer"
                )

                for msg in messages:
                    from_phone = msg.get("from", "")
                    msg_type = msg.get("type", "")
                    text_body = (
                        msg.get("text", {}).get("body", "").strip()
                        if msg_type == "text"
                        else f"[{msg_type}]"
                    )

                    # Capture incoming image or PDF into CRM Print Queue
                    if msg_type in ("image", "document"):
                        media_obj = msg.get(msg_type, {})
                        media_id = media_obj.get("id", "")
                        filename = media_obj.get("filename") or f"{msg_type}_{media_id[-6:]}"
                        raw_bytes, mime = fetch_whatsapp_media(media_id)
                        if raw_bytes:
                            RECENT_MEDIA_QUEUE.appendleft({
                                "id": media_id,
                                "name": contact_name,
                                "phone": from_phone,
                                "type": msg_type,
                                "filename": filename,
                                "time": datetime.datetime.now().strftime("%H:%M"),
                                "data": raw_bytes,
                                "mime": mime,
                            })

                    today_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

                    if not is_existing_customer(from_phone):
                        welcome_msg = (
                            f"नमस्ते {contact_name} जी! 🙏\n"
                            f"*AVYAAN TECHNOLOGY* में आपका स्वागत है।\n\n"
                            f"सरकारी योजनाओं व भर्तियों के रोज़ाना अपडेट के लिए अभी जुड़ें और फॉलो करें:\n"
                            f"🟢 *WhatsApp ग्रुप:* {GROUP_LINK}\n"
                            f"🔴 *YouTube (Subscribe):* {YOUTUBE_LINK}\n"
                            f"🔵 *Facebook (Follow):* {FACEBOOK_LINK}\n"
                            f"🟣 *Instagram (Follow):* {INSTAGRAM_LINK}\n\n"
                            f"कृपया अपना *नाम, पता और काम* लिखकर भेजें।\n"
                            f"👉 सभी 4 बटन एक साथ खोलें: https://avyaan-whatsapp-bot.onrender.com/follow\n"
                            f"📞 कॉल: *9557777987*"
                        )
                        send_whatsapp_text(from_phone, welcome_msg)
                        append_customer(
                            date_str=today_str,
                            name=contact_name,
                            phone=from_phone,
                            address="",
                            service=text_body[:200],
                            category="New Customer",
                            status="Welcomed",
                        )
                    else:
                        append_customer(
                            date_str=today_str,
                            name=contact_name,
                            phone=from_phone,
                            address="",
                            service=text_body[:200],
                            category="Returning Customer",
                            status="Message Received",
                        )

        return jsonify({"status": "ok"}), 200
    except Exception as exc:
        return jsonify({"status": "error", "detail": str(exc)}), 500


@app.route("/run-daily-bot", methods=["GET", "POST"])
def run_daily_yojana_bot():
    """Fetch latest govt schemes/jobs RSS updates and send a ready-to-forward digest to Admin."""
    feeds = [
        "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3",
    ]
    items = []
    for url in feeds:
        parsed = feedparser.parse(url)
        for entry in parsed.entries[:5]:
            title = entry.get("title", "").strip()
            link = entry.get("link", "").strip()
            if title:
                items.append(f"• {title}\n  लिंक: {link}")

    if not items:
        items.append("• आज कोई नया RSS अपडेट नहीं मिला।")

    today_date = datetime.datetime.now().strftime("%d-%m-%Y")
    digest = (
        f"📢 *Avyaan Technology — दैनिक अपडेट ({today_date})*\n\n"
        + "\n\n".join(items)
        + "\n\n📄 *आवश्यक सामान्य दस्तावेज़:* आधार कार्ड, मोबाइल नंबर, पासपोर्ट फोटो, बैंक पासबुक (योजनानुसार)।"
        + f"\n\n👉 हमारे ग्रुप से जुड़ें: {GROUP_LINK}"
    )

    result = send_whatsapp_text(ADMIN_PHONE, digest)
    return jsonify({"status": "sent_to_admin", "api_response": result}), 200


@app.route("/run-festival-bot", methods=["GET", "POST"])
def run_festival_bot():
    """Check today's date against festivals.json and send greeting to Admin for 1-click forward."""
    today_mmdd = datetime.datetime.now().strftime("%m-%d")
    festivals_path = os.path.join(BASE_DIR, "festivals.json")

    with open(festivals_path, "r", encoding="utf-8") as f:
        festivals = json.load(f)

    if today_mmdd in festivals:
        fest = festivals[today_mmdd]
        msg = (
            f"🎉 *{fest['name']} की हार्दिक शुभकामनाएँ!*\n\n"
            f"{fest['message']}\n\n"
            f"— *Avyaan Technology*"
        )
        result = send_whatsapp_text(ADMIN_PHONE, msg)
        return jsonify({"status": "festival_sent", "festival": fest["name"], "api_response": result}), 200

    return jsonify({"status": "no_festival_today", "date": today_mmdd}), 200


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port)