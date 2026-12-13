import os
import json
import requests
import gspread
from google.oauth2.service_account import Credentials

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
SPREADSHEET_ID = os.getenv(
    "SPREADSHEET_ID", "1N7jgoebeCk68d6Eg-YklPShwZ5bWPwlJkK69hW1oF5E"
)
WORKSHEET_NAME = os.getenv("WORKSHEET_NAME", "Customers")
APPS_SCRIPT_URL = os.getenv("APPS_SCRIPT_URL", "").strip()


def _get_worksheet():
    """Authenticate with Google Sheets using service account JSON from env or file."""
    creds_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if creds_json:
        info = json.loads(creds_json)
        creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    else:
        creds_file = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "service_account.json")
        creds = Credentials.from_service_account_file(creds_file, scopes=SCOPES)

    client = gspread.authorize(creds)
    sheet = client.open_by_key(SPREADSHEET_ID)
    return sheet.worksheet(WORKSHEET_NAME)


def is_existing_customer(phone: str) -> bool:
    """Check if a phone number already exists in the Customers sheet."""
    if APPS_SCRIPT_URL:
        try:
            resp = requests.get(
                APPS_SCRIPT_URL,
                params={"action": "check", "phone": str(phone).strip()},
                timeout=10,
            )
            return resp.json().get("exists", False)
        except Exception:
            return False

    try:
        ws = _get_worksheet()
        phones = ws.col_values(3)  # Column C = Phone
        return str(phone).strip() in [str(p).strip() for p in phones[1:]]
    except Exception:
        return False


def append_customer(
    date_str: str,
    name: str,
    phone: str,
    address: str,
    service: str,
    category: str = "New Customer",
    status: str = "Welcomed",
):
    """Append a new customer row to Avyaan_Customer_Hub via Apps Script or gspread."""
    if APPS_SCRIPT_URL:
        payload = {
            "date": date_str,
            "name": name,
            "phone": str(phone),
            "address": address,
            "service": service,
            "category": category,
            "status": status,
        }
        requests.post(APPS_SCRIPT_URL, json=payload, timeout=10)
        return

    ws = _get_worksheet()
    ws.append_row([date_str, name, str(phone), address, service, category, status])
