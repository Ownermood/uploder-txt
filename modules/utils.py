import random
import time
import math
import os
import asyncio
import collections
from vars import CREDIT
from pyrogram.errors import FloodWait
from datetime import datetime, timedelta

class Timer:  
    def __init__(self, time_between=4):  
        self.start_time = time.time()  
        self.time_between = time_between  

    def can_send(self):  
        if time.time() > (self.start_time + self.time_between):  
            self.start_time = time.time()  
            return True  
        return False  

# ── Rolling-window speed tracker ──────────────────────────────────────────────
class SpeedTracker:
    """Track real-time speed using a sliding window of the last N samples."""
    def __init__(self, window=8):
        self._samples = collections.deque(maxlen=window)   # (time, bytes)

    def update(self, current_bytes: int):
        self._samples.append((time.time(), current_bytes))

    @property
    def speed(self) -> float:
        if len(self._samples) < 2:
            return 0.0
        t0, b0 = self._samples[0]
        t1, b1 = self._samples[-1]
        dt = t1 - t0
        return (b1 - b0) / dt if dt > 0 else 0.0

# Global speed tracker (one per upload session – reset via SpeedTracker())
_speed_tracker = SpeedTracker()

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

# ── Animated upload bar ────────────────────────────────────────────────────────
_FILLED  = "█"
_EMPTY   = "░"
BAR_LEN  = 12

async def progress_bar(current, total, reply, start):
    if not timer.can_send():
        return

    now  = time.time()
    diff = now - start
    if diff < 0.5:
        return

    # update rolling speed
    _speed_tracker.update(current)
    speed = _speed_tracker.speed or (current / diff if diff > 0 else 0)

    perc_val = current * 100 / total if total else 0
    perc     = f"{perc_val:.1f}%"

    remaining_bytes = total - current
    eta  = hrt(remaining_bytes / speed, precision=2) if speed > 0 else "—"
    sp   = hrb(speed) + "/s"
    tot  = hrb(total)
    cur  = hrb(current)

    filled         = int(perc_val / 100 * BAR_LEN)
    bar            = _FILLED * filled + _EMPTY * (BAR_LEN - filled)

    try:
        await reply.edit(
            f"╭──⚡ 𝗨𝗣𝗟𝗢𝗔𝗗𝗜𝗡𝗚 ⚡──╮\n"
            f"┣ [{bar}] {perc}\n"
            f"┣ 🚀 Speed   : {sp}\n"
            f"┣ 📂 Done    : {cur} / {tot}\n"
            f"┣ ⏳ ETA     : {eta}\n"
            f"╰── 𖤓 {CREDIT} 𖤓 ──╯"
        )
    except FloodWait as e:
        await asyncio.sleep(e.value if hasattr(e, 'value') else e.x)
    except Exception:
        pass



# ───────── Download failure diagnosis (reason + fix in simple Hinglish) ─────────
_FAIL_RULES = [
    (("unsupported key format",),
     "\n✅ Login / Token — mil gaya\n✅ Video ID — mil gayi\n✅ Video link (playlist) — mil gaya\n"
     "❌ Video KEY — yahi problem hai\n\n"
     "👉 Portal ne is lecture ki key 'lock' (wrapped) format me di hai (64 bytes). "
     "Normal key 16 bytes ki hoti hai. Bot ye locked key nahi khol pata, isliye video decrypt nahi hua.",
     "\n1️⃣ Ye lecture Graphy / Origin app me offline download karke dekho.\n"
     "2️⃣ 1–2 din baad 🔄 Retry karo — kabhi portal normal key deta hai, tab download ho jayega.\n"
     "3️⃣ Baaki lectures pe koi asar nahi — woh normal upload hote rahenge."),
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
        else:
            fix = fix.replace("naya TXT extract karo", "🔄 Retry Failed Tasks dabao ya dobara Login karo").replace(
                "Naya TXT extract karo", "🔄 Retry Failed Tasks dabao ya dobara Login karo")
    return f"\n\n<b>📌 Kyu fail hua:</b> {reason}\n<b>✅ Kya karein:</b> {fix}"
