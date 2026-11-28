import os
from vars import OWNER, CREDIT, CREDIT_LINK
import asyncio

# ── Processing state ───────────────────────────────────────────────────────────
processing_request  = False
cancel_requested    = False

# ── Concurrency semaphore (max 3 parallel downloads) ──────────────────────────
download_semaphore  = asyncio.Semaphore(3)

# ── User settings (per session) ────────────────────────────────────────────────
caption      = '/cc1'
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
