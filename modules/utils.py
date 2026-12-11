import re
import time
import asyncio
import collections
from vars import CREDIT
from pyrogram.errors import FloodWait
from datetime import timedelta

class Timer:  
    def __init__(self, time_between=4):  
        self.start_time = time.time()  
        self.time_between = time_between  

    def can_send(self):  
        if time.time() > (self.start_time + self.time_between):  
            self.start_time = time.time()  
            return True  
        return False  

# ── Per-message upload progress state ─────────────────────────────────────────
class SpeedTracker:
    """Track one upload's speed without mixing concurrent uploads."""
    def __init__(self, window=8):
        self._samples = collections.deque(maxlen=window)

    def update(self, current_bytes: int):
        self._samples.append((time.monotonic(), current_bytes))

    @property
    def speed(self) -> float:
        if len(self._samples) < 2:
            return 0.0
        t0, b0 = self._samples[0]
        t1, b1 = self._samples[-1]
        dt = t1 - t0
        return max(0.0, (b1 - b0) / dt) if dt > 0 else 0.0


# Keyed by the progress message, so simultaneous uploads never share speed or throttle state.
_progress_states = {}
_progress_lock = asyncio.Lock()
_PROGRESS_INTERVAL = 4.0

def hrb(value, digits=2, delim="", postfix=""):  
    """Return a human-readable file size."""  
    if value is None:  
        return None  
    chosen_unit = "B"  
    for unit in ("KB", "MB", "GB", "TB"):  
        if value > 1000:  
            value /= 1024  
            chosen_unit = unit  
        else:  
            break  
    return f"{value:.{digits}f}" + delim + chosen_unit + postfix  

def hrt(seconds, precision=0):  
    """Return a human-readable time delta as a string."""  
    pieces = []  
    value = timedelta(seconds=max(0, seconds))

    if value.days:  
        pieces.append(f"{value.days}d")  

    seconds = value.seconds  

    if seconds >= 3600:  
        hours = int(seconds / 3600)  
        pieces.append(f"{hours}h")  
        seconds -= hours * 3600  

    if seconds >= 60:  
        minutes = int(seconds / 60)  
        pieces.append(f"{minutes}m")  
        seconds -= minutes * 60  

    if seconds > 0 or not pieces:  
        pieces.append(f"{seconds}s")  

    if not precision:  
        return " ".join(pieces)  

    return " ".join(pieces[:precision])  

timer = Timer()

# ── Shell safety ──────────────────────────────────────────────────────────────
# Download commands are built as shell strings with "..." quoting. Inside double
# quotes the shell still expands $( ), backticks and \, and a " ends the quote,
# so a crafted link or title in a TXT could run commands on the host.
_SHELL_URL_ESCAPES = {'"': "%22", "`": "%60", "$": "%24", "\\": "%5C"}
_SHELL_NAME_BAD = str.maketrans("", "", '"`$\\\'!;&<>\r\n')

def shell_safe_url(url: str) -> str:
    """Percent-encode the characters that can break out of a "quoted" shell arg."""
    if not url:
        return url
    url = "".join(url.split())  # links never contain whitespace
    for ch, rep in _SHELL_URL_ESCAPES.items():
        url = url.replace(ch, rep)
    return url

_KEY_PAIR = re.compile(r"^[0-9A-Za-z]+:[0-9A-Za-z]+$")


def safe_keys(keys_string):
    """Keep only well-formed KID:KEY pairs from a '--key a:b --key c:d' string.

    Keys can come from a TXT line (#keysV1=) or an API; anything else is dropped
    so it can't reach the shell."""
    if not keys_string:
        return ""
    pairs = [t for t in str(keys_string).split() if t != "--key" and _KEY_PAIR.match(t)]
    return " ".join(f"--key {k}" for k in pairs)


def shell_safe_name(name: str) -> str:
    """Drop characters from a file title that are special inside shell quotes."""
    return (name or "").translate(_SHELL_NAME_BAD).strip()

# ── Animated upload bar ────────────────────────────────────────────────────────
_FILLED  = "█"
_EMPTY   = "░"
BAR_LEN  = 12

async def progress_bar(current, total, reply, start):
    """Update progress independently for each upload message."""
    message_key = (
        getattr(getattr(reply, "chat", None), "id", None),
        getattr(reply, "id", id(reply)),
    )
    now = time.monotonic()

    async with _progress_lock:
        state = _progress_states.get(message_key)
        if state is None:
            state = {"tracker": SpeedTracker(), "last_update": 0.0}
            _progress_states[message_key] = state
        if now - state["last_update"] < _PROGRESS_INTERVAL and current < total:
            return
        state["last_update"] = now
        tracker = state["tracker"]
        tracker.update(current)

    elapsed = max(0.0, time.time() - start)
    speed = tracker.speed or (current / elapsed if elapsed > 0 else 0.0)
    percent_value = min(100.0, (current * 100 / total)) if total else 0.0
    remaining = max(0, total - current)
    eta = hrt(remaining / speed, precision=2) if speed > 0 else "—"
    speed_text = f"{hrb(speed)}/s"
    total_text = hrb(total) or "0 B"
    current_text = hrb(current) or "0 B"
    filled = min(BAR_LEN, int(percent_value / 100 * BAR_LEN))
    bar = _FILLED * filled + _EMPTY * (BAR_LEN - filled)

    try:
        await reply.edit(
            f"╭──⚡ 𝗨𝗣𝗟𝗢𝗔𝗗𝗜𝗡𝗚 ⚡──╮\n"
            f"┣ [{bar}] {percent_value:.1f}%\n"
            f"┣ 🚀 Speed   : {speed_text}\n"
            f"┣ 📂 Done    : {current_text} / {total_text}\n"
            f"┣ ⏳ ETA     : {eta}\n"
            f"╰── 𖤓 {CREDIT} 𖤓 ──╯"
        )
    except FloodWait as exc:
        # Don't pause the upload itself: just skip progress edits until Telegram allows them again.
        wait = exc.value if hasattr(exc, "value") else exc.x
        async with _progress_lock:
            if message_key in _progress_states:
                _progress_states[message_key]["last_update"] = time.monotonic() + float(wait or 0)
    except Exception:
        pass
    finally:
        if total and current >= total:
            async with _progress_lock:
                _progress_states.pop(message_key, None)



# ───────── Download failure diagnosis (reason + fix in simple Hinglish) ─────────
_FAIL_RULES = [
    (("unsupported key format",),
     "\n✅ Login / Token — mil gaya\n✅ Video ID — mil gayi\n✅ Video link (playlist) — mil gaya\n"
     "❌ Video KEY — yahi problem hai\n\n"
     "👉 Portal ne is lecture ki key 'lock' (wrapped) format me di hai (64 bytes). "
     "Normal key 16 bytes ki hoti hai. Bot ye locked key nahi khol pata, isliye video decrypt nahi hua.",
     ""),
    (("cancelled by user",), "⏹ Tumne khud cancel kiya.", "Dobara start karna ho to phir se select karo."),
    # ── Video ID / lecture ──
    (("contenthashid", "invalid lecture reference", "video id", "videoid", "invalid id", "no video found"),
     "🆔 Video ID nahi mili ya galat hai.", "Link adhoora/badla hua hai — TXT ka original link use karo ya naya TXT extract karo."),
    (("stream source unavailable", "upcoming live", "processing"),
     "📡 Lecture abhi ready nahi (live class aane wali hai ya video process ho rahi hai).", "Kuch ghante baad dobara try karo."),
    # ── Key / DRM ──
    (("decryption keys missing", "keys missing", "no key", "invalid key", "wrong key", "key not found", "bad key"),
     "🗝 Video ki decryption KEY nahi mili ya galat hai.", "Sahi key wala link do (url*key) ya naya TXT extract karo jisme key ho."),
    (("mpd url missing", "mpd"), "📄 Video ki MPD (stream file) nahi mili.", "Link expire/galat hai — naya TXT extract karo."),
    (("uses drm protection", "cannot be downloaded"), "🔐 Ye lecture DRM-protected hai, bina key ke download nahi ho sakta.",
     "Ise skip karo, ya key wala link milne par try karo."),
    # ── Token ──
    (("golden eagle", "no url in response", "failed to sign", "api failure"), "🔏 Token se link sign nahi ho paya.",
     "Token expire ho sakta hai — TXT bhejte waqt 'Enter Working Token' step par naya token do, thodi der baad try karo."),
    (("token",), "🎫 Token ki problem hai (missing/galat/expire).", "TXT bhejte waqt 'Enter Working Token' step par naya PW/CP/CW token do, phir dobara try karo."),
    # ── Merge ──
    (("merged video file not found", "merge failed", "merge", "concat", "muxing"),
     "🧩 Video aur audio jodne (merge) me problem hui.", "Dobara try karo; baar baar ho to key galat ho sakti hai ya storage full hai — check karo."),
    # ── Login / account ──
    (("authentication failed", "invalid email or password", "email and password are required"),
     "🙅 Login fail — email ya password galat hai.", "Sahi email/password se dobara Login karo."),
    (("no course available", "apkid not found", "no course selected", "please select a batch"),
     "📚 Account me course nahi mila / batch select nahi hua.", "Sahi account se login karo aur pehle batch select karo."),
    # ── PDF ──
    (("pdf download url unavailable", "pdf file is empty"), "📄 PDF available nahi hai ya khali hai.",
     "Portal par check karo PDF upload hui hai ya nahi; baad me try karo."),
    (("invalid credential", "wrong password", "incorrect password", "invalid password", "invalid email", "user not found"),
     "🙅 Email ya password galat hai.", "Sahi email/password se dobara Login karo (spelling, capital letters check karo)."),
    (("session expired", "token expired", "jwt", "logged out", "login again", "not logged in"),
     "⌛ Login session expire ho gaya.", "Logout karke dobara Login karo, phir batch select karo."),
    (("not enrolled", "no batches", "no course", "not purchased", "access denied"),
     "📚 Is account me ye batch/course enrolled nahi hai.", "Wahi account use karo jisme batch kharida hai."),
    (("403", "forbidden"), "🔒 Link ka access mana hai (403). Token/signature expire ho gaya.",
     "Naya TXT extract karo ya sahi token daalo, phir dobara try karo."),
    (("401", "unauthorized"), "🔑 Login/Token galat ya expire hai (401).",
     "TXT bhejte waqt 'Enter Working Token' step par naya token do ya app me dobara login karke extract karo."),
    (("404", "not found"), "❓ Video server par nahi mili (404). Link galat/delete ho gaya.",
     "TXT me link check karo; naya batch extract karo."),
    (("410", "expired", "signature"), "⌛ Link expire ho chuka hai.",
     "Link time-limited tha — fresh TXT extract karke turant upload karo."),
    (("429", "too many requests", "rate limit"), "🚦 Server ne bahut requests ki wajah se rok diya (429).",
     "5-10 minute ruk ke dobara try karo, ya ek saath kam links bhejo."),
    (("500", "502", "503", "504", "bad gateway", "service unavailable"), "🛠 Video server abhi down hai.",
     "Thodi der baad dobara try karo."),
    (("timed out", "timeout", "read timed"), "🐢 Server ne time par jawab nahi diya (timeout).",
     "Internet/server slow hai — dobara try karo ya kam quality (480p/360p) chuno."),
    (("name resolution", "getaddrinfo", "dns", "connection refused", "connection reset", "network is unreachable"),
     "🌐 Network/DNS problem — server se connect nahi ho paya.",
     "Internet check karo, VPS/Termux restart karo, phir try karo."),
    (("no space", "errno 28"), "💾 Storage full hai.",
     "Purani files delete karo (downloads folder saaf karo), phir try karo."),
    (("0 bytes", "moov atom", "invalid data", "corrupt"), "📦 File adhoori/kharab download hui.",
     "Dobara try karo; baar baar ho to link encrypted/DRM ho sakta hai — sahi key wala TXT use karo."),
    (("drm", "widevine", "invalid key", "no key", "decrypt", "mp4decrypt"), "🔐 Video DRM/encrypted hai, key nahi mili ya galat hai.",
     "Key ke saath link do (url*key format) ya proper extractor se naya TXT nikalo."),
    (("m3u8 file nahi", "m3u8"), "📄 Playlist (m3u8) nahi mili.",
     "Link expire/galat hai — naya TXT extract karo."),
    (("requested format", "format is not available"), "🎞 Chuni hui quality available nahi hai.",
     "Doosri quality (720/480/360) select karke dobara bhejo."),
    (("sign in to confirm", "cookies"), "🍪 YouTube cookies chahiye / expire ho gayi.",
     "/cookies se fresh YouTube cookies upload karo."),
    (("private video", "video unavailable", "has been removed"), "🚫 Video private ya hata di gayi hai.",
     "Ye video download nahi ho sakti — skip karo."),
    (("ffmpeg",), "⚙️ FFmpeg video jodne/convert karne me fail hua.",
     "Dobara try karo; server par ffmpeg install hona chahiye."),
]


_ORIGIN_FIX = {
    "401": "Origin se Logout karke dobara Login karo (token expire ho gaya).",
    "403": "Dobara Login karo; phir bhi aaye to ye lecture tumhare account me locked hai.",
    "404": "Lecture portal se hat gaya ho sakta hai — batch refresh (🔄) karke dobara try karo.",
    "410": "Link expire hua — 🔄 Retry Failed Tasks dabao, bot naya link le lega.",
    "Token": "Origin se Logout karke dobara Login karo (naya token apne aap mil jayega).",
}


def diagnose_failure(err, url: str = "", origin: bool = False) -> str:
    """Return a short HTML block: why the download failed and how to fix it."""
    text = f"{err}".lower()
    for keys, reason, fix in _FAIL_RULES:
        if any(k in text for k in keys):
            break
    else:
        keys = ()
        reason = "🤔 Reason saaf nahi pata chala."
        fix = "Link browser me khol ke check karo chalta hai ya nahi; chalta ho to dobara try karo, warna naya TXT extract karo."
    if origin:
        code = next((c for c in _ORIGIN_FIX if c.lower() in keys), None)
        if code:
            fix = _ORIGIN_FIX[code]
        elif fix:
            fix = fix.replace("naya TXT extract karo", "🔄 Retry Failed Tasks dabao ya dobara Login karo").replace(
                "Naya TXT extract karo", "🔄 Retry Failed Tasks dabao ya dobara Login karo")
    out = f"\n\n<b>📌 Kyu fail hua:</b> {reason}"
    return out + (f"\n<b>✅ Kya karein:</b> {fix}" if fix else "")
