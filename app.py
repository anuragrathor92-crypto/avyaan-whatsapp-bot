import os
import json
import datetime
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
GROUP_LINK = os.getenv("GROUP_LINK", "https://chat.whatsapp.com/HV4WAXTICsIJ9dBOuUFwzn")
CRM_DRIVE_URL = os.getenv(
    "CRM_DRIVE_URL",
    "https://drive.google.com/uc?export=download&id=1pHN-Z-7sqUccCoywiWWOwiZ6tcIoSteg",
)

GRAPH_API_URL = f"https://graph.facebook.com/v25.0/{PHONE_NUMBER_ID}/messages"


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


@app.route("/crm", methods=["GET"])
def crm_hub():
    """Serve Avyaan Technology All-in-One CSC Hub directly from Google Drive (live) with local fallback."""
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

    target = "all_in_one_csc_hub.html" if os.path.exists(os.path.join(BASE_DIR, "all_in_one_csc_hub.html")) else "crm.html"
    resp = send_from_directory(BASE_DIR, target)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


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
    """Handle incoming WhatsApp messages, auto-reply, and log to Google Sheet."""
    data = request.get_json(silent=True) or {}

    try:
        entries = data.get("entry", [])
        for entry in entries:
            for change in entry.get("changes", []):
                value = change.get("value", {})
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

                    today_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

                    if not is_existing_customer(from_phone):
                        welcome_msg = (
                            f"नमस्ते {contact_name} जी! 🙏\n"
                            f"Avyaan Technology में आपका स्वागत है।\n"
                            f"सरकारी योजनाओं व भर्तियों के रोज़ाना अपडेट के लिए हमारा ग्रुप जुड़ें:\n"
                            f"{GROUP_LINK}\n\n"
                            f"कृपया अपना *नाम, पता और काम* लिखकर भेजें।\n"
                            f"📞 कॉल पर बात करने के लिए *9557777987* पर संपर्क करें।"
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
