import os
from os import environ

# Load .env (repo root or modules/). Works even if python-dotenv isn't installed.
def _load_env_files():
    here = os.path.dirname(os.path.abspath(__file__))
    paths = [os.path.join(os.getcwd(), ".env"), os.path.join(os.path.dirname(here), ".env"), os.path.join(here, ".env")]
    seen = set()
    for path in paths:
        path = os.path.abspath(path)
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        try:
            from dotenv import load_dotenv
            load_dotenv(path, override=False)
            continue
        except ImportError:
            pass
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key, val = key.strip(), val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val


_load_env_files()


def _int_env(name, default):
    raw = (environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        _bad.append(f"{name} must be a number (got something else)")
        return default


_bad = []

API_ID = _int_env("API_ID", 0)
API_HASH = environ.get("API_HASH", "")
BOT_TOKEN = environ.get("BOT_TOKEN", "")

OWNER = _int_env("OWNER", 8938138545)
CREDIT = environ.get("CREDIT", '𝐂𝐋𝐀𝐓 𝐎𝐖𝐍𝐄𝐑')
CREDIT_LINK = environ.get("CREDIT_LINK", 'https://t.me/CLAT_OWNER')
cookies_file_path = os.getenv("cookies_file_path", "youtube_cookies.txt")

# MongoDB Configuration
MONGO_URL = environ.get("MONGO_URL", "")
DATABASE_NAME = environ.get("DATABASE_NAME", "eagle")

# Owner and Admin Configuration
OWNER_ID = _int_env("OWNER_ID", OWNER)
OWNER_ID2 = _int_env("OWNER_ID2", 8494053059)
ADMINS = [OWNER_ID, OWNER_ID2]  # Can be extended via environment
  
#WEBHOOK = True  # Don't change this
#PORT = int(os.environ.get("PORT", 8080))  # Default to 8000 if not set


# ── Startup validation ────────────────────────────────────────────────────────
_missing = []
if not API_ID and not any(b.startswith("API_ID") for b in _bad):
    _missing.append("API_ID      -> number from https://my.telegram.org/apps")
if not API_HASH:
    _missing.append("API_HASH    -> text from https://my.telegram.org/apps")
if not BOT_TOKEN:
    _missing.append("BOT_TOKEN   -> token from @BotFather")
if _missing or _bad:
    import sys
    print("\n❌ Bot can't start. Fix these in your .env file (copy .env.example to .env first):")
    for item in _missing + _bad:
        print(f"   • {item}")
    print("Then run again:  python3 modules/main.py\n")
    sys.exit(1)
if not MONGO_URL:
    print("ℹ️ MONGO_URL not set: users/settings will be saved in local_bot_db.json on this device.")

# ── API endpoints ─────────────────────────────────────────────────────────────
api_url = "http://master-api-v3.vercel.app/"
api_token = environ.get("API_TOKEN", "")
token_cp = environ.get("TOKEN_CP", "")
adda_token = environ.get("ADDA_TOKEN", "")
START_PIC = environ.get("START_PIC", "https://i.ibb.co/zTPJFct8/photo-2025-04-25-12-55-01-7497233558289776672.jpg").strip() or "https://i.ibb.co/zTPJFct8/photo-2025-04-25-12-55-01-7497233558289776672.jpg"
photologo = START_PIC #https://envs.sh/GV0.jpg
photoyt = START_PIC #https://envs.sh/GVi.jpg
photocp = START_PIC
photozip = START_PIC
# .....,.....,.......,...,.......,....., .....,.....,.......,...,.

# Message Templates for Authentication
AUTH_MESSAGES = {
    "subscription_active": """<b>🎉 Subscription Activated!</b>

<blockquote>Your subscription has been activated and will expire on {expiry_date}.
You can now use the bot!</blockquote>

Type /start to start uploading """,

    "subscription_expired": """<b>⚠️ Your Subscription Has Ended</b>

<blockquote>Your access to the bot has been revoked as your subscription period has expired.
Please contact the admin to renew your subscription.</blockquote>""",

    "user_added": """<b>✅ User Added Successfully!</b>

<blockquote>👤 Name : {name}
🆔 USER ID : {user_id}
📅 EXPIRY : {expiry_date}</blockquote>""",

    "user_removed": """<b>✅ User Removed Successfully !</b>

<blockquote>User ID {user_id} has been removed from authorized users.</blockquote>""",

    "access_denied": """<b>⚠️ Access Denied!</b>

<blockquote>You are not authorized to use this bot.
Please contact the admin to get access.</blockquote>""",

    "not_admin": "⚠️ You are not authorized to use this command!",
    
    "invalid_format": """❌ <b>Invalid Format!</b>

<blockquote>Use format: {format}</blockquote>"""
}

