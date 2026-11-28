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
            f"╭──⚡ 𝗨𝗣𝗟𝗢𝗔𝗗𝗜𝗡𝗚 ⚡──╮\\n"
            f"┣ [{bar}] {percent_value:.1f}%\\n"
            f"┣ 🚀 Speed   : {speed_text}\\n"
            f"┣ 📂 Done    : {current_text} / {total_text}\\n"
            f"┣ ⏳ ETA     : {eta}\\n"
            f"╰── 𖤓 {CREDIT} 𖤓 ──╯"
        )
    except FloodWait as exc:
        await asyncio.sleep(exc.value if hasattr(exc, "value") else exc.x)
    except Exception:
        pass
    finally:
        if total and current >= total:
            async with _progress_lock:
                _progress_states.pop(message_key, None)
