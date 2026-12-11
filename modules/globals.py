import os
from vars import OWNER, CREDIT, CREDIT_LINK
import asyncio

# ── Processing state ───────────────────────────────────────────────────────────
processing_request  = False
cancel_requested    = False

# ── Concurrency semaphore (max 3 parallel downloads) ──────────────────────────
download_semaphore  = asyncio.Semaphore(3)

# ── User settings (per session) ────────────────────────────────────────────────
caption      = '/cc0'   # Index / Title / Topic / Batch / Extracted By
endfilename  = '/d'
thumb        = '/d'
CR           = f"{CREDIT}"
CR_LINK      = f"{CREDIT_LINK}"
cwtoken      = os.getenv("CW_TOKEN_DEFAULT", "")
cptoken      = "cptoken"
pwtoken      = "pwtoken"
vidwatermark = '/d'
raw_text2    = '480'
quality      = '480p'
res          = '854x480'
topic        = '/yes'

# ── Auto-cleanup threshold (delete temp files older than X seconds) ─────────
CLEANUP_AGE_SECONDS = 3600   # 1 hour


# ── Per-user task state ────────────────────────────────────────────────────────
_task_states = {}

def start_task(user_id):
    """Register an active task for one Telegram user."""
    _task_states[user_id] = {"cancel_requested": False}

def request_cancel(user_id):
    """Request cancellation only for the caller's active task."""
    state = _task_states.get(user_id)
    if state is None:
        return False
    state["cancel_requested"] = True
    return True

def is_cancel_requested(user_id):
    state = _task_states.get(user_id)
    return bool(state and state.get("cancel_requested"))

def finish_task(user_id):
    _task_states.pop(user_id, None)

def is_processing(user_id=None):
    if user_id is None:
        return bool(_task_states)
    return user_id in _task_states
