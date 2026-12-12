import asyncio
import html
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.parse
from typing import Any, Optional

from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.handlers import CallbackQueryHandler, MessageHandler
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from db import db as main_db
from origin_client import ALLOWED_QUALITIES, BASE as ORIGIN_BASE_URL, DEFAULT_QUALITY, OriginClient, is_valid_image
from topic_handler import (
    get_or_create_forum_topic,
    send_document_with_fallback,
    send_video_with_fallback,
)
from vars import CREDIT, CREDIT_LINK, OWNER
from utils import diagnose_failure
from origin_media_tools import download_public_video, unlock_pdf_file, MAX_PDF_BYTES

DIV = "━━━━━━━━━━━━━━━━━━━━"
BATCHES_PER_PAGE = 6
SECTIONS_PER_PAGE = 10
LECTURES_PER_PAGE = 10
MAX_CONCURRENT_JOBS = max(1, int(os.getenv("MAX_CONCURRENT_JOBS", "6") or "6"))

# Pyrogram get_me() is rate-limited; reuse the bot identity across handlers.
_BOT_ME_CACHE: dict[int, Any] = {}


async def _get_bot_me(client: Client) -> Any:
    cached = _BOT_ME_CACHE.get(id(client))
    if cached is not None:
        return cached
    me = getattr(client, "me", None)
    if me is None:
        me = await client.get_me()
    _BOT_ME_CACHE[id(client)] = me
    return me
WORK_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "origin_tmp")
SESSION_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "origin_sessions.db")

_SMALL_CAPS = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ",
)


class OriginSessionStore:
    """Lightweight thread-safe SQLite store for Origin/Graphy accounts, user prefs, and history."""

    def __init__(self, db_path: str = SESSION_DB_PATH):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS origin_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    email TEXT NOT NULL,
                    password TEXT NOT NULL,
                    base_url TEXT NOT NULL DEFAULT 'https://www.origincoaching.co.in',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    active_course_id TEXT DEFAULT '',
                    active_batch_name TEXT DEFAULT '',
                    updated_at INTEGER NOT NULL,
                    UNIQUE(user_id, email, base_url)
                );
                CREATE TABLE IF NOT EXISTS origin_prefs (
                    user_id INTEGER PRIMARY KEY,
                    video_quality TEXT NOT NULL DEFAULT '480p',
                    extracted_by TEXT NOT NULL DEFAULT 'CLAT OWNER',
                    footer_url TEXT NOT NULL DEFAULT 'https://t.me/CLAT_OWNER',
                    footer_label TEXT NOT NULL DEFAULT '➥ 🌷 𝐂𝐋𝐀𝐓 𝐎𝐖𝐍𝐄𝐑 🌷',
                    target_chat_id INTEGER NOT NULL DEFAULT 0,
                    send_thumbnail INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS origin_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    section TEXT NOT NULL,
                    batch_name TEXT NOT NULL,
                    quality TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                """
            )
            self._conn.commit()

    def save_account(
        self,
        user_id: int,
        email: str,
        password: str,
        base_url: str = ORIGIN_BASE_URL,
        course_id: str = "",
        batch_name: str = "",
    ) -> None:
        clean_base = (base_url or ORIGIN_BASE_URL).strip().rstrip("/")
        now = int(time.time())
        with self._lock:
            self._conn.execute("UPDATE origin_accounts SET is_active = 0 WHERE user_id = ?", (user_id,))
            self._conn.execute(
                """
                INSERT INTO origin_accounts (user_id, email, password, base_url, is_active, active_course_id, active_batch_name, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(user_id, email, base_url) DO UPDATE SET
                    password = excluded.password,
                    is_active = 1,
                    active_course_id = CASE WHEN excluded.active_course_id != '' THEN excluded.active_course_id ELSE origin_accounts.active_course_id END,
                    active_batch_name = CASE WHEN excluded.active_batch_name != '' THEN excluded.active_batch_name ELSE origin_accounts.active_batch_name END,
                    updated_at = excluded.updated_at
                """,
                (user_id, email.strip(), password, clean_base, course_id, batch_name, now),
            )
            self._conn.commit()

    def get_active_account(self, user_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM origin_accounts WHERE user_id = ? ORDER BY is_active DESC, updated_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_accounts(self, user_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, user_id, email, base_url, is_active, active_course_id, active_batch_name FROM origin_accounts WHERE user_id = ? ORDER BY is_active DESC, updated_at DESC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def switch_account(self, user_id: int, acc_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM origin_accounts WHERE user_id = ? AND id = ?",
                (user_id, acc_id),
            ).fetchone()
            if not row:
                return None
            self._conn.execute("UPDATE origin_accounts SET is_active = 0 WHERE user_id = ?", (user_id,))
            self._conn.execute(
                "UPDATE origin_accounts SET is_active = 1, updated_at = ? WHERE user_id = ? AND id = ?",
                (int(time.time()), user_id, acc_id),
            )
            self._conn.commit()
            return dict(row)

    def remove_account(self, user_id: int, acc_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM origin_accounts WHERE user_id = ? AND id = ?",
                (user_id, acc_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_active_course(self, user_id: int, course_id: str, batch_name: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE origin_accounts SET active_course_id = ?, active_batch_name = ?, updated_at = ? WHERE user_id = ? AND is_active = 1",
                (course_id, batch_name, int(time.time()), user_id),
            )
            self._conn.commit()

    def get_prefs(self, user_id: int) -> dict[str, Any]:
        default_by = (CREDIT or "CLAT OWNER").strip() or "CLAT OWNER"
        default_url = (CREDIT_LINK or "https://t.me/CLAT_OWNER").strip() or "https://t.me/CLAT_OWNER"
        with self._lock:
            row = self._conn.execute("SELECT * FROM origin_prefs WHERE user_id = ?", (user_id,)).fetchone()
            if row:
                d = dict(row)
                d["send_thumbnail"] = bool(d.get("send_thumbnail", 1))
                return d
            self._conn.execute(
                """
                INSERT INTO origin_prefs (user_id, video_quality, extracted_by, footer_url, footer_label, target_chat_id, send_thumbnail)
                VALUES (?, ?, ?, ?, ?, 0, 1)
                """,
                (user_id, DEFAULT_QUALITY, default_by, default_url, f"➥ 🌷 {default_by} 🌷"),
            )
            self._conn.commit()
            return {
                "user_id": user_id,
                "video_quality": DEFAULT_QUALITY,
                "extracted_by": default_by,
                "footer_url": default_url,
                "footer_label": f"➥ 🌷 {default_by} 🌷",
                "target_chat_id": 0,
                "send_thumbnail": True,
            }

    def update_prefs(self, user_id: int, **updates: Any) -> dict[str, Any]:
        cur = self.get_prefs(user_id)
        allowed = {"video_quality", "extracted_by", "footer_url", "footer_label", "target_chat_id", "send_thumbnail"}
        cols = []
        vals = []
        for k, v in updates.items():
            if k in allowed:
                cols.append(f"{k} = ?")
                vals.append(int(v) if k == "send_thumbnail" else v)
                cur[k] = bool(v) if k == "send_thumbnail" else v
        if cols:
            vals.append(user_id)
            with self._lock:
                self._conn.execute(f"UPDATE origin_prefs SET {', '.join(cols)} WHERE user_id = ?", vals)
                self._conn.commit()
        return cur

    def add_history(self, user_id: int, title: str, section: str, batch_name: str, quality: str, status: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO origin_history (user_id, title, section, batch_name, quality, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, title[:140], section[:100], batch_name[:120], quality[:20], status[:40], int(time.time())),
            )
            self._conn.commit()

    def get_history(self, user_id: int, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT title, section, batch_name, quality, status FROM origin_history WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]


store = OriginSessionStore()
_runtime_clients: dict[int, OriginClient] = {}
_user_state: dict[int, dict[str, Any]] = {}
_cancel_events: dict[int, threading.Event] = {}
_client_lock = asyncio.Lock()
_job_sem = asyncio.Semaphore(MAX_CONCURRENT_JOBS)


def _ustate(user_id: int) -> dict[str, Any]:
    return _user_state.setdefault(user_id, {"selected": set(), "multi_mode": False, "dash_page": 0, "lec_page": 0})


def _is_auth(user_id: int, bot_username: str) -> bool:
    if user_id == OWNER or main_db.is_admin(user_id):
        return True
    return bool(main_db.is_user_authorized(user_id, bot_username))


async def _get_client(user_id: int, force_refresh: bool = False) -> Optional[OriginClient]:
    async with _client_lock:
        if not force_refresh and user_id in _runtime_clients:
            return _runtime_clients[user_id]
    rec = store.get_active_account(user_id)
    if not rec:
        return None
    client = await asyncio.to_thread(
        OriginClient,
        rec["email"],
        rec["password"],
        rec.get("active_course_id") or None,
        rec.get("base_url") or ORIGIN_BASE_URL,
    )
    async with _client_lock:
        _runtime_clients[user_id] = client
    return client


def _clean_by(raw: Any) -> str:
    """Single short line for 'Extracted By'; falls back to CREDIT if junk was saved."""
    default_by = (CREDIT or "CLAT OWNER").strip() or "CLAT OWNER"
    val = str(raw or "").strip().splitlines()[0].strip() if str(raw or "").strip() else ""
    val = val.strip("➥🌷 ").strip()
    if not val or len(val) > 40 or re.search(r"(?i)index:|title:|batch:|extracted by", val):
        return default_by
    return val


def _format_caption(index: int, title: str, topic: str, batch_name: str, prefs: dict[str, Any]) -> str:
    seq = f"{max(1, int(index)):03d}"
    clean_title = html.escape((title or "Untitled Lecture").strip())
    clean_topic = html.escape((topic or clean_title).strip())
    clean_batch = html.escape((batch_name or "Course Batch").strip())
    clean_by = html.escape(_clean_by(prefs.get("extracted_by")))
    clean_url = html.escape((prefs.get("footer_url") or CREDIT_LINK or "https://t.me/CLAT_OWNER").strip(), quote=True)
    return (
        f"<b>Index:</b> {seq}\n\n"
        f"<b>Title:</b> {clean_title}\n\n"
        f"<b>Topic:</b> {clean_topic}\n\n"
        f"<b>Batch:</b> {clean_batch}\n\n"
        f'<b>Extracted By:</b> <a href="{clean_url}">➥ 🌷 {clean_by} 🌷</a>'
    )


async def _safe_edit(msg: Message, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None, parse_mode: Optional[ParseMode] = None) -> Message:
    try:
        if msg.photo:
            return await msg.edit_caption(caption=text[:1024], reply_markup=reply_markup, parse_mode=parse_mode)
        return await msg.edit_text(text=text[:4096], reply_markup=reply_markup, parse_mode=parse_mode, disable_web_page_preview=True)
    except Exception:
        return await msg.reply_text(text=text[:4096], reply_markup=reply_markup, parse_mode=parse_mode, disable_web_page_preview=True)


def _welcome_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔐 Login to Origin Coaching", callback_data="og_login_origin")],
        [InlineKeyboardButton("🌐 Login to Custom Graphy Site", callback_data="og_login_custom")],
        [InlineKeyboardButton("⚙️ Origin Settings", callback_data="og_settings")],
        [InlineKeyboardButton("🧰 Video / PDF Tools", callback_data="og_tools")],
        [InlineKeyboardButton("🏠 Main Menu", callback_data="back_to_main_menu")],
    ])


def _batches_kb(batches: list[dict[str, Any]], active_cid: str = "", page: int = 0) -> InlineKeyboardMarkup:
    total = len(batches)
    max_p = max(0, (total - 1) // BATCHES_PER_PAGE)
    page = max(0, min(page, max_p))
    start, end = page * BATCHES_PER_PAGE, (page + 1) * BATCHES_PER_PAGE

    rows = []
    for idx in range(start, min(end, total)):
        b = batches[idx]
        mark = " ✓" if active_cid and b["id"] == active_cid else ""
        rows.append([InlineKeyboardButton(f"🎓 {b['title'][:42]}{mark}", callback_data=f"og_batch:{idx}")])
    if max_p > 0:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("« Prev", callback_data=f"og_bpage:{page - 1}"))
        if page < max_p:
            nav.append(InlineKeyboardButton("View More »", callback_data=f"og_bpage:{page + 1}"))
        if nav:
            rows.append(nav)
    rows.append([InlineKeyboardButton("🚀 Saare Batches A-Z (sirf naye)", callback_data="og_all_batches")])
    rows.append([
        InlineKeyboardButton("🔄 Refresh Batches", callback_data="og_refresh_batches"),
        InlineKeyboardButton("👤 Accounts / Login", callback_data="og_accounts"),
    ])
    rows.append([
        InlineKeyboardButton("⚙️ Origin Settings", callback_data="og_settings"),
        InlineKeyboardButton("📥 My Downloads", callback_data="og_downloads"),
    ])
    rows.append([InlineKeyboardButton("🧰 Video / PDF Tools", callback_data="og_tools")])
    rows.append([InlineKeyboardButton("🏠 Main Menu", callback_data="back_to_main_menu")])
    return InlineKeyboardMarkup(rows)


def _dashboard_kb(sec_names: list[str], sec_map: dict[str, list[dict[str, Any]]], total_items: int, page: int = 0) -> InlineKeyboardMarkup:
    total_secs = len(sec_names)
    max_p = max(0, (total_secs - 1) // SECTIONS_PER_PAGE)
    page = max(0, min(page, max_p))
    start, end = page * SECTIONS_PER_PAGE, (page + 1) * SECTIONS_PER_PAGE

    rows = []
    for idx in range(start, min(end, total_secs)):
        name = sec_names[idx]
        vids = sec_map[name]
        pdfs = sum(1 for v in vids if (v.get("item_type") or "").lower() == "pdf")
        lecs = len(vids) - pdfs
        cnt = f"{lecs}L • {pdfs}P" if (pdfs and lecs) else (f"{pdfs} PDFs" if pdfs else f"{lecs}L")
        rows.append([InlineKeyboardButton(f"{idx + 1}. 📁 {name[:36]} ({cnt})", callback_data=f"og_sec:{idx}")])
    if max_p > 0:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("« Prev", callback_data=f"og_dpage:{page - 1}"))
        nav.append(InlineKeyboardButton(f"Page {page + 1}/{max_p + 1}", callback_data=f"og_dpage:{page}"))
        if page < max_p:
            nav.append(InlineKeyboardButton("Next »", callback_data=f"og_dpage:{page + 1}"))
        rows.append(nav)
    rows.append([
        InlineKeyboardButton(f"🚀 Extract Full Batch ({total_items})", callback_data="og_confirm_full"),
        InlineKeyboardButton("📄 Export TXT", callback_data="og_export_txt"),
    ])
    rows.append([
        InlineKeyboardButton("🔄 Refresh", callback_data="og_refresh_dash"),
        InlineKeyboardButton("🔙 Back to Batches", callback_data="og_batches"),
    ])
    return InlineKeyboardMarkup(rows)


def _lectures_kb(s_idx: int, vids: list[dict[str, Any]], multi: bool, sel_ids: set[str], page: int = 0) -> InlineKeyboardMarkup:
    total = len(vids)
    max_p = max(0, (total - 1) // LECTURES_PER_PAGE)
    page = max(0, min(page, max_p))
    start, end = page * LECTURES_PER_PAGE, (page + 1) * LECTURES_PER_PAGE

    rows = []
    for i in range(start, min(end, total)):
        v = vids[i]
        vid = v["id"]
        is_pdf = (v.get("item_type") or "").lower() == "pdf"
        ic = "📄 " if is_pdf else "🎬 "
        t = (v.get("title") or f"Lecture {i + 1}").strip()
        if multi:
            box = "☑" if vid in sel_ids else "☐"
            rows.append([InlineKeyboardButton(f"{box} {i + 1}. {ic}{t[:46]}", callback_data=f"og_tog:{s_idx}:{i}")])
        else:
            rows.append([InlineKeyboardButton(f"{i + 1}. {ic}{t[:50]}", callback_data=f"og_lec:{s_idx}:{i}")])
    if max_p > 0:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("« Prev", callback_data=f"og_lpage:{s_idx}:{page - 1}"))
        nav.append(InlineKeyboardButton(f"{page + 1}/{max_p + 1}", callback_data=f"og_lpage:{s_idx}:{page}"))
        if page < max_p:
            nav.append(InlineKeyboardButton("Next »", callback_data=f"og_lpage:{s_idx}:{page + 1}"))
        rows.append(nav)
    if multi:
        cnt = sum(1 for v in vids if v["id"] in sel_ids)
        rows.append([
            InlineKeyboardButton(f"📥 Download Selected ({cnt})", callback_data=f"og_dl_sel:{s_idx}"),
            InlineKeyboardButton("🧹 Clear", callback_data=f"og_clear:{s_idx}"),
        ])
        rows.append([InlineKeyboardButton("🔙 Back", callback_data=f"og_sec:{s_idx}")])
    else:
        rows.append([
            InlineKeyboardButton("☑️ Select Multiple", callback_data=f"og_multi:{s_idx}:{page}"),
            InlineKeyboardButton(f"🚀 Download Section ({total})", callback_data=f"og_dl_sec:{s_idx}"),
        ])
        rows.append([InlineKeyboardButton("🔙 Back to Sections", callback_data="og_dash")])
    return InlineKeyboardMarkup(rows)


def _format_page_items(vids: list[dict[str, Any]], page: int) -> str:
    start = page * LECTURES_PER_PAGE
    end = min(len(vids), start + LECTURES_PER_PAGE)
    lines = []
    for i in range(start, end):
        v = vids[i]
        ic = "📄" if (v.get("item_type") or "").lower() == "pdf" else "🎬"
        lines.append(f"{i + 1}. {ic} {v.get('title') or f'Lecture {i + 1}'}")
    return "\n".join(lines)


async def _show_batches(bot: Client, user_id: int, target_msg: Message, force_refresh: bool = False, page: int = 0) -> None:
    st = _ustate(user_id)
    try:
        client = await _get_client(user_id, force_refresh=force_refresh)
        if not client:
            await _safe_edit(
                target_msg,
                f"Welcome to Origin / Graphy Extractor\n{DIV}\nLogin to your enrolled account to fetch batches, lectures & PDFs automatically.\n{DIV}",
                reply_markup=_welcome_kb(),
            )
            return
        batches = None if force_refresh else st.get("batches")
        if not batches:
            await _safe_edit(target_msg, "⏳ Fetching your enrolled batches...")
            batches = await asyncio.to_thread(client.discover_batches)
            st["batches"] = batches
        st["batch_page"] = page
        if not batches:
            await _safe_edit(
                target_msg,
                "No enrolled batches found for this account.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Refresh Batches", callback_data="og_refresh_batches")],
                    [InlineKeyboardButton("👤 Switch / Add Account", callback_data="og_accounts")],
                ]),
            )
            return
        if not client.course_id:
            client.course_id = batches[0]["id"]
            store.set_active_course(user_id, batches[0]["id"], batches[0].get("title", ""))

        text = (
            f"YOUR ENROLLED BATCHES\n{DIV}\n"
            f"👤 {client.email}\n"
            f"Select a batch below ({len(batches)} found):\n{DIV}"
        )
        kb = _batches_kb(batches, active_cid=client.course_id, page=page)
        await _safe_edit(target_msg, text, reply_markup=kb)
    except Exception as exc:
        await _safe_edit(
            target_msg,
            f"❌ Failed to load batches: {html.escape(str(exc))[:500]}" + diagnose_failure(exc, origin=True),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Retry", callback_data="og_refresh_batches")]]),
        )


async def _show_dashboard(bot: Client, user_id: int, target_msg: Message, force_refresh: bool = False, page: int = 0) -> None:
    st = _ustate(user_id)
    try:
        client = await _get_client(user_id)
        if not client:
            await _show_batches(bot, user_id, target_msg)
            return
        catalog = None if force_refresh else st.get("catalog")
        if not catalog or catalog.get("course_id") != client.course_id:
            await _safe_edit(target_msg, "⏳ Loading batch sections & lectures...")
            catalog = await asyncio.to_thread(client.scan_catalog)
            st["catalog"] = catalog
        batch_name = catalog.get("batch_name") or "Selected Batch"
        store.set_active_course(user_id, client.course_id, batch_name)
        sec_map: dict[str, list[dict[str, Any]]] = catalog.get("sections") or {}
        sec_names = list(sec_map.keys())
        st["sections"] = sec_map
        st["dash_page"] = page
        st["multi_mode"] = False
        st["selected"] = set()

        all_items = [x for v in sec_map.values() for x in v]
        pdfs = sum(1 for x in all_items if (x.get("item_type") or "").lower() == "pdf")
        lecs = len(all_items) - pdfs
        max_p = max(1, (len(sec_names) + SECTIONS_PER_PAGE - 1) // SECTIONS_PER_PAGE)

        text = (
            f"🎓 {batch_name}\n{DIV}\n"
            f"📁 Sections: {len(sec_names)} (Page {page + 1}/{max_p})\n"
            f"🎬 Lectures: {lecs} | 📄 PDFs: {pdfs}\n\n"
            f"Select a section in portal order:\n{DIV}"
        )
        kb = _dashboard_kb(sec_names, sec_map, len(all_items), page=page)
        await _safe_edit(target_msg, text, reply_markup=kb)
    except Exception as exc:
        await _safe_edit(
            target_msg,
            f"❌ Failed to load batch: {html.escape(str(exc))[:500]}" + diagnose_failure(exc, origin=True),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Batches", callback_data="og_batches")]]),
        )


async def _ask_destination_and_run(bot: Client, user_id: int, msg: Message, items: list[tuple[str, dict[str, Any]]]) -> None:
    st = _ustate(user_id)
    st["pending_items"] = items
    if msg.chat.id < 0:
        bname = (st.get("catalog") or {}).get("batch_name") or "Selected Batch"
        await _run_origin_engine(bot, user_id, msg.chat.id, msg.chat.id, items, bname)
        return
    prefs = store.get_prefs(user_id)
    saved_gc = int(prefs.get("target_chat_id") or 0)
    pdfs = sum(1 for _, v in items if (v.get("item_type") or "").lower() == "pdf")
    lecs = len(items) - pdfs
    rows = [[InlineKeyboardButton("👥 Enter Group / GC ID (Auto-Topics)", callback_data="og_dest_gc")]]
    if saved_gc < 0:
        rows.append([InlineKeyboardButton(f"⚡ Use Saved GC ({saved_gc})", callback_data="og_dest_saved")])
    rows.append([InlineKeyboardButton("📩 Upload Here (DM)", callback_data="og_dest_dm")])
    rows.append([InlineKeyboardButton("❌ Cancel", callback_data="og_dash")])
    await _safe_edit(
        msg,
        f"📍 Select Upload Destination\n{DIV}\n🎬 Lectures: {lecs} | 📄 PDFs: {pdfs}\n\nSend Forum Group ID for Auto-Topics or upload in DM:\n{DIV}",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def _run_origin_engine(
    bot: Client,
    user_id: int,
    control_chat_id: int,
    upload_chat_id: int,
    items: list[tuple[str, dict[str, Any]]],
    batch_name: str,
) -> None:
    total = len(items)
    if total == 0:
        return {"total": 0, "completed": 0, "failed": 0, "reasons": []}
    prefs = store.get_prefs(user_id)
    req_q = prefs["video_quality"]
    cancel_ev = threading.Event()
    _cancel_events[user_id] = cancel_ev
    me = await _get_bot_me(bot)
    bot_username = me.username or "bot"

    if total > 1:
        await bot.send_message(
            control_chat_id,
            f"Processing Your Batch\n{DIV}\nBatch: {batch_name}\nTotal tasks: {total}\nQuality: {req_q}\nStatus: Processing...\n{DIV}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop All", callback_data="og_stop")]]),
        )

    # Pre-create Forum Topics in clean portal sequence when uploading to a Forum GC
    topic_map: dict[str, Optional[int]] = {}
    topic_index: list[tuple[str, int]] = []
    if upload_chat_id < 0:
        for sec_name, _ in items:
            key = sec_name.lower()
            if key not in topic_map:
                tid = await get_or_create_forum_topic(main_db, bot_username, upload_chat_id, sec_name[:120])
                topic_map[key] = tid
                if tid:
                    topic_index.append((sec_name, tid))

    stats = {"completed": 0, "failed": 0}
    failed_items: list[tuple[str, dict[str, Any]]] = []
    fail_reasons: list[tuple[str, str]] = []
    stat_lock = asyncio.Lock()

    async def _process_one(idx: int, sec_name: str, lec: dict[str, Any]) -> None:
        if cancel_ev.is_set():
            return
        async with _job_sem:
            if cancel_ev.is_set():
                return
            vid = lec["id"]
            title = (lec.get("title") or f"Lecture {idx}").strip()
            itype = (lec.get("item_type") or "video").strip().lower()
            q_lbl = "PDF" if itype == "pdf" else req_q
            status_msg = await bot.send_message(
                control_chat_id,
                f"Processing Your Lecture\n{DIV}\nTitle: {title}\nBatch: {batch_name}\nQuality: {q_lbl}\nStatus: Processing...",
            )
            job_dir = os.path.join(WORK_ROOT, f"u{user_id}_{vid}_{idx}")
            try:
                client = await _get_client(user_id)
                if not client:
                    raise RuntimeError("Active session expired. Please login again.")
                lec_cid = lec.get("course_id") or client.course_id
                if itype == "pdf":
                    media = await asyncio.to_thread(
                        client.prepare_pdf_media, vid, job_dir, title, lec_cid, None, cancel_ev.is_set
                    )
                else:
                    media = await asyncio.to_thread(
                        client.prepare_lecture_media, vid, job_dir, req_q, None, cancel_ev.is_set, title, lec_cid, itype
                    )

                is_pdf = bool(media.get("is_pdf"))
                fpath = media["file_path"] if is_pdf else media["mp4_path"]
                final_title = (media.get("title") or title).strip()
                size_mb = os.path.getsize(fpath) / (1024 * 1024)
                caption = _format_caption(idx, final_title, sec_name or media.get("topic") or final_title, batch_name, prefs)
                if is_pdf and media.get("pdf_password"):
                    caption += f"\n🔐 <b>PDF Password:</b> <code>{media['pdf_password']}</code>"

                tid = topic_map.get(sec_name.lower()) if upload_chat_id < 0 else None
                try:
                    await status_msg.edit_text(f"📤 Uploading: {final_title} ({size_mb:.1f} MB)")
                except Exception:
                    pass

                if is_pdf:
                    if tid:
                        await send_document_with_fallback(
                            bot, upload_chat_id, fpath, caption, tid, parse_mode=ParseMode.HTML
                        )
                    else:
                        await bot.send_document(upload_chat_id, document=fpath, caption=caption, parse_mode=ParseMode.HTML)
                else:
                    thumb = media.get("thumb_path") if (prefs["send_thumbnail"] and is_valid_image(media.get("thumb_path"))) else None
                    if tid:
                        await send_video_with_fallback(
                            bot, upload_chat_id, fpath, caption, tid, thumb=thumb, supports_streaming=True, parse_mode=ParseMode.HTML
                        )
                    else:
                        await bot.send_video(
                            upload_chat_id, video=fpath, caption=caption, thumb=thumb, supports_streaming=True, parse_mode=ParseMode.HTML
                        )

                store.add_history(user_id, final_title, sec_name, batch_name, media.get("quality") or q_lbl, "Completed")
                mark_seen(user_id, [_item_key(lec, client.course_id)])
                async with stat_lock:
                    stats["completed"] += 1
                try:
                    await status_msg.delete()
                except Exception:
                    pass
            except Exception as exc:
                if cancel_ev.is_set():
                    try:
                        await status_msg.delete()
                    except Exception:
                        pass
                    return
                store.add_history(user_id, title, sec_name, batch_name, q_lbl, "Failed")
                async with stat_lock:
                    stats["failed"] += 1
                    failed_items.append((sec_name, lec))
                    fail_reasons.append((title, str(exc)))
                try:
                    icon = "⚠️" if type(exc).__name__ == "UnsupportedStreamError" else "❌"
                    await status_msg.edit_text(f"{icon} {html.escape(title)}\n⚠️ Error: {html.escape(str(exc))[:500]}" + diagnose_failure(exc, origin=True), parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            finally:
                shutil.rmtree(job_dir, ignore_errors=True)

    tasks = [asyncio.create_task(_process_one(i, sec, lec)) for i, (sec, lec) in enumerate(items, start=1)]
    await asyncio.gather(*tasks, return_exceptions=True)

    st = _ustate(user_id)
    if failed_items:
        st["last_failed"] = failed_items
        st["last_failed_batch"] = batch_name
        st["last_failed_upload_chat"] = upload_chat_id
    else:
        st.pop("last_failed", None)

    if total == 1 and stats["completed"] == 1:
        done_text = (
            f"Download Completed Successfully\n{DIV}\n"
            f"Title: {items[0][1].get('title') or 'Lecture'}\n"
            f"Batch: {batch_name}\nStatus: Completed"
        )
    else:
        done_text = (
            f"Download Summary\n{DIV}\nBatch: {batch_name}\n"
            f"Total tasks: {total}\nCompleted tasks: {stats['completed']}\nFailed tasks: {stats['failed']}"
        )
    rows: list[list[InlineKeyboardButton]] = []
    if failed_items:
        rows.append([InlineKeyboardButton(f"🔄 Retry Failed Tasks ({len(failed_items)})", callback_data="og_retry_failed")])
    rows.append([
        InlineKeyboardButton("🔙 Back to Sections", callback_data="og_dash"),
        InlineKeyboardButton("📥 My Downloads", callback_data="og_downloads"),
    ])
    rows.append([InlineKeyboardButton("🏠 Main Menu", callback_data="back_to_main_menu")])
    await bot.send_message(control_chat_id, done_text, reply_markup=InlineKeyboardMarkup(rows))

    # Send clickable All Available Topics index card for Forum GC uploads
    if upload_chat_id < 0 and topic_index:
        short_cid = str(abs(upload_chat_id))
        if short_cid.startswith("100") and len(short_cid) > 10:
            short_cid = short_cid[3:]
        lines = [f"🏷️ <b>All Available Topics for {html.escape(batch_name)}:</b>", "━━━━━━━━━━━━━━━━━━"]
        for sname, tid in topic_index:
            clean_s = sname.strip()
            lines.append(f"📂 <b>{html.escape(clean_s.upper())}</b>")
            lines.append(f'└─⪼ <a href="https://t.me/c/{short_cid}/{tid}">{html.escape(clean_s.lower().translate(_SMALL_CAPS))}</a>')
        idx_html = "\n".join(lines)
        for tgt in ({upload_chat_id, control_chat_id}):
            for pos in range(0, len(idx_html), 3900):
                try:
                    await bot.send_message(tgt, idx_html[pos : pos + 3900], parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                except Exception:
                    pass
    return {"total": total, "completed": stats["completed"], "failed": stats["failed"], "reasons": fail_reasons}


async def _do_login_flow(bot: Client, user_id: int, chat_id: int, custom_domain: bool = False) -> None:
    base_url = ORIGIN_BASE_URL
    try:
        if custom_domain:
            dom_msg = await bot.ask(chat_id, "🌐 Send your Graphy site URL (e.g. `https://www.origincoaching.co.in`):", timeout=120)
            raw_dom = (dom_msg.text or "").strip().rstrip("/")
            if not raw_dom.startswith(("http://", "https://")):
                raw_dom = f"https://{raw_dom}"
            _p = urllib.parse.urlparse(raw_dom)
            if not _p.netloc or "." not in _p.netloc:
                await bot.send_message(chat_id, "❌ Invalid site URL. Tap Login again to retry.", reply_markup=_welcome_kb())
                return
            base_url = f"{_p.scheme}://{_p.netloc}"

        email_msg = await bot.ask(chat_id, "📧 Send your registered **Email**:", timeout=120)
        email = (email_msg.text or "").strip()
        if not email or "@" not in email:
            await bot.send_message(chat_id, "❌ Invalid email. Tap Login again to retry.", reply_markup=_welcome_kb())
            return

        pass_msg = await bot.ask(chat_id, "🔑 Send your **Password** (will be auto-deleted immediately):", timeout=120)
        password = (pass_msg.text or "").strip()
        try:
            await pass_msg.delete()
        except Exception:
            pass
        if not password:
            await bot.send_message(chat_id, "❌ Empty password. Tap Login again.", reply_markup=_welcome_kb())
            return

        status = await bot.send_message(chat_id, "⏳ Authenticating & discovering your batches...")
        client = await asyncio.to_thread(OriginClient, email, password, None, base_url)
        batches = await asyncio.to_thread(client.discover_batches)
        first_id = batches[0]["id"] if batches else ""
        first_title = batches[0]["title"] if batches else ""
        if first_id:
            client.course_id = first_id
        async with _client_lock:
            _runtime_clients[user_id] = client
        store.save_account(user_id, email, password, base_url=client.base_url, course_id=first_id, batch_name=first_title)
        st = _ustate(user_id)
        st["batches"] = batches
        st.pop("catalog", None)
        await status.edit_text(
            f"Login Successful\n{DIV}\nYour account has been connected successfully.\nFound **{len(batches)}** enrolled batch(es).\n{DIV}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📚 View My Batches", callback_data="og_batches")]]),
        )
    except asyncio.TimeoutError:
        await bot.send_message(chat_id, "⏱️ Login timed out. Tap Login again whenever ready.", reply_markup=_welcome_kb())
    except Exception as exc:
        await bot.send_message(
            chat_id,
            f"❌ Login Failed: {html.escape(str(exc))[:500]}" + diagnose_failure(exc, origin=True),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Retry Login", callback_data="og_login_custom" if custom_domain else "og_login_origin")],
                [InlineKeyboardButton("🏠 Main Menu", callback_data="back_to_main_menu")],
            ]),
        )


# ───────────────────────── Auto / All-batches engine ─────────────────────────
_auto_tasks: dict[int, asyncio.Task] = {}
_scan_lock: dict[int, asyncio.Lock] = {}

with store._lock:
    store._conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS origin_seen (
            user_id INTEGER NOT NULL, item_key TEXT NOT NULL, PRIMARY KEY (user_id, item_key)
        );
        CREATE TABLE IF NOT EXISTS origin_auto (
            user_id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL DEFAULT 0,
            hours REAL NOT NULL DEFAULT 24, enabled INTEGER NOT NULL DEFAULT 0, last_run INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    store._conn.commit()


def _item_key(lec: dict[str, Any], course_id: str = "") -> str:
    return f"{lec.get('course_id') or course_id or ''}:{lec.get('id')}"


def mark_seen(user_id: int, keys: list[str]) -> None:
    with store._lock:
        store._conn.executemany("INSERT OR IGNORE INTO origin_seen (user_id, item_key) VALUES (?, ?)", [(user_id, k) for k in keys])
        store._conn.commit()


def seen_keys(user_id: int) -> set[str]:
    with store._lock:
        return {r[0] for r in store._conn.execute("SELECT item_key FROM origin_seen WHERE user_id = ?", (user_id,))}


def auto_get(user_id: int) -> Optional[dict[str, Any]]:
    with store._lock:
        r = store._conn.execute("SELECT * FROM origin_auto WHERE user_id = ?", (user_id,)).fetchone()
    return dict(r) if r else None


def auto_set(user_id: int, **kw: Any) -> None:
    cur = auto_get(user_id) or {"user_id": user_id, "chat_id": 0, "hours": 24, "enabled": 0, "last_run": 0}
    cur.update({k: v for k, v in kw.items() if v is not None})
    with store._lock:
        store._conn.execute(
            "INSERT OR REPLACE INTO origin_auto (user_id, chat_id, hours, enabled, last_run) VALUES (?, ?, ?, ?, ?)",
            (user_id, int(cur["chat_id"]), float(cur["hours"]), int(bool(cur["enabled"])), int(cur["last_run"])),
        )
        store._conn.commit()


async def _scan_all(user_id: int) -> list[tuple[str, list[tuple[str, dict[str, Any]]]]]:
    """Return [(batch_name, [(section, item), ...]), ...] for every enrolled batch (portal order)."""
    client = await _get_client(user_id, force_refresh=True)
    if not client:
        raise RuntimeError("Active session expired. Please login again.")
    lock = _scan_lock.setdefault(user_id, asyncio.Lock())
    async with lock:
        batches = await asyncio.to_thread(client.discover_batches)
        if not batches:
            raise RuntimeError("No course available for this account.")
        original = client.course_id
        out = []
        try:
            for b in batches:
                client.course_id = b["id"]
                cat = await asyncio.to_thread(client.scan_catalog)
                bname = cat.get("batch_name") or b.get("title") or "Batch"
                items = []
                for sname, vs in (cat.get("sections") or {}).items():
                    for v in vs:
                        v.setdefault("course_id", b["id"])
                        items.append((f"{bname[:40]} • {sname}"[:120], v))
                out.append((bname, items))
        finally:
            client.course_id = original
        return out


async def _baseline(user_id: int) -> int:
    data = await _scan_all(user_id)
    keys = [_item_key(v) for _, items in data for _, v in items]
    mark_seen(user_id, keys)
    return len(keys)


async def _report_owner(bot: Client, user_id: int, text: str) -> None:
    for tgt in {OWNER, user_id}:
        try:
            for pos in range(0, len(text), 3900):
                await bot.send_message(tgt, text[pos:pos + 3900], parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        except Exception:
            pass


async def run_all_batches(bot: Client, user_id: int, control_chat_id: int, upload_chat_id: int,
                          only_new: bool = True, label: str = "Saare Batches") -> None:
    started = time.time()
    try:
        data = await _scan_all(user_id)
    except Exception as exc:
        await _report_owner(bot, user_id, f"❌ <b>{label}: portal scan fail</b>\n{html.escape(str(exc))[:400]}" + diagnose_failure(exc, origin=True))
        return
    seen = seen_keys(user_id) if only_new else set()
    lines, tot_up, tot_fail, all_reasons = [], 0, 0, []
    for bname, items in data:
        todo = [(s, v) for s, v in items if _item_key(v) not in seen]
        if not todo:
            lines.append(f"✅ {html.escape(bname)}: kuch naya nahi")
            continue
        res = await _run_origin_engine(bot, user_id, control_chat_id, upload_chat_id, todo, bname) or {}
        if user_id in _cancel_events and _cancel_events[user_id].is_set():
            lines.append("🛑 User ne Stop kiya.")
            break
        tot_up += res.get("completed", 0)
        tot_fail += res.get("failed", 0)
        all_reasons += res.get("reasons", [])
        lines.append(f"📚 {html.escape(bname)}: {len(todo)} naye → ✅ {res.get('completed', 0)} | ❌ {res.get('failed', 0)}")
    mins = (time.time() - started) / 60
    rep = [f"📊 <b>{label} — Report</b>", DIV, *lines, DIV,
           f"✅ Uploaded: {tot_up} | ❌ Failed: {tot_fail} | ⏱ {mins:.0f} min"]
    if all_reasons:
        rep.append("\n<b>Fail kyu hue:</b>")
        for t, e in all_reasons[:10]:
            rep.append(
                f"\n🎬 <b>{html.escape(t[:60])}</b>\n"
                f"⚠️ Error: <code>{html.escape(str(e))[:200]}</code>"
                + diagnose_failure(e, origin=True)
            )
        if len(all_reasons) > 10:
            rep.append(f"\n…aur {len(all_reasons) - 10} fail. 🔄 Retry Failed Tasks dabao.")
    await _report_owner(bot, user_id, "\n".join(rep))


async def _auto_loop(bot: Client, user_id: int) -> None:
    while True:
        a = auto_get(user_id)
        if not a or not a["enabled"]:
            return
        wait = a["last_run"] + a["hours"] * 3600 - time.time()
        if wait > 0:
            await asyncio.sleep(min(wait, 600))
            continue
        auto_set(user_id, last_run=int(time.time()))
        try:
            await run_all_batches(bot, user_id, user_id, int(a["chat_id"]) or user_id, only_new=True, label="🤖 Auto Check")
        except Exception as exc:
            await _report_owner(bot, user_id, f"⚠️ Auto check error: {html.escape(str(exc))[:300]}")


def _start_auto(bot: Client, user_id: int) -> None:
    t = _auto_tasks.get(user_id)
    if t and not t.done():
        return
    _auto_tasks[user_id] = asyncio.create_task(_auto_loop(bot, user_id))


def start_origin_auto(bot: Client) -> None:
    """Call after bot.start(): resumes every saved auto-mode user."""
    with store._lock:
        uids = [r[0] for r in store._conn.execute("SELECT user_id FROM origin_auto WHERE enabled = 1")]
    for uid in uids:
        _start_auto(bot, uid)


def register_origin_handlers(bot: Client) -> None:
    """Attach all Origin Coaching / Graphy commands & callbacks to the Pyrogram bot."""

    async def cmd_origin(client: Client, m: Message) -> None:
        me = await _get_bot_me(client)
        if not _is_auth(m.from_user.id, me.username or ""):
            return
        if store.get_active_account(m.from_user.id):
            st_msg = await m.reply_text("⏳ Loading your enrolled batches...")
            await _show_batches(client, m.from_user.id, st_msg, force_refresh=False, page=0)
        else:
            await m.reply_text(
                f"Welcome to Origin / Graphy Extractor\n{DIV}\nLogin to your enrolled account to extract batches, lectures & PDFs.\n{DIV}",
                reply_markup=_welcome_kb(),
            )

    async def cmd_oauto(client: Client, m: Message) -> None:
        me = await client.get_me()
        uid = m.from_user.id
        if not _is_auth(uid, me.username or ""):
            return
        args = (m.text or "").split()[1:]
        sub = (args[0].lower() if args else "status")
        if sub == "off":
            auto_set(uid, enabled=False)
            t = _auto_tasks.pop(uid, None)
            if t:
                t.cancel()
            await m.reply_text("🛑 Auto mode OFF.")
            return
        if sub == "on":
            if not store.get_active_account(uid):
                await m.reply_text("Pehle /origin se login karo.")
                return
            hours = 24.0
            if len(args) > 1:
                try:
                    hours = max(0.5, float(args[1]))
                except ValueError:
                    pass
            upload_all = len(args) > 2 and args[2].lower() == "all"
            gc = int(store.get_prefs(uid).get("target_chat_id") or 0)
            target = gc if gc < 0 else m.chat.id
            auto_set(uid, enabled=True, chat_id=target, hours=hours)
            if not upload_all:
                w = await m.reply_text("⏳ Portal scan kar raha hoon (purane lectures 'seen' mark honge, sirf NAYE upload honge)...")
                try:
                    n = await _baseline(uid)
                    await w.edit_text(f"✅ {n} purane items mark ho gaye.")
                except Exception as exc:
                    await w.edit_text(f"⚠️ Baseline fail: {exc}")
            _start_auto(client, uid)
            await m.reply_text(
                f"🤖 Auto mode ON\n{DIV}\n⏰ Har {hours:g} ghante portal check\n📤 Upload: {target}\n"
                f"📊 Report: Owner ko\n{DIV}\nBand karne ke liye: /oauto off"
            )
            return
        a = auto_get(uid)
        if a and a["enabled"]:
            last = time.strftime("%d %b %H:%M", time.localtime(a["last_run"])) if a["last_run"] else "abhi nahi"
            await m.reply_text(f"🤖 Auto: ON | Har {a['hours']:g} ghante | Upload: {a['chat_id']} | Last check: {last}")
        else:
            await m.reply_text(
                "🤖 Auto: OFF\n\n<b>Use:</b>\n<code>/oauto on</code> → har 24 ghante naye lecture upload (ya <code>/oauto on 12</code> = 12 ghante)\n"
                "<code>/oauto on 24 all</code> → purane bhi sab upload + aage naye\n<code>/oauto off</code> → band\n\n"
                "Upload Origin Settings wale saved GC me hoga (nahi hai to isi chat me).",
                parse_mode=ParseMode.HTML,
            )

    async def cmd_odebug(client: Client, m: Message) -> None:
        me = await _get_bot_me(client)
        if not _is_auth(m.from_user.id, me.username or ""):
            return
        oc = await _get_client(m.from_user.id)
        if not oc:
            await m.reply_text("Not logged in to Origin/Graphy. Use /origin to login first.")
            return
        status = await m.reply_text("⏳ Running Origin API diagnostics...")
        def _run() -> str:
            hdrs = {"Accept": "application/json, text/html, */*", "X-Requested-With": "XMLHttpRequest"}
            if oc.auth_token:
                hdrs["Authorization"] = oc.auth_token
            u = f"{oc.base_url}/s/mycourses/get?skip=0&limit=50&queryData=%7B%7D&isVerticalFilters=false&categoryLevel=0&archived=false"
            try:
                snip = oc._http_get_bytes(u, headers=hdrs, timeout=12).decode("utf-8", "ignore")[:500]
            except Exception as e:
                snip = f"ERR: {e}"
            bs = oc.discover_batches()
            dom = ""
            if bs:
                try:
                    th = oc._http_get_bytes(f"{oc.base_url}/s/courses/{bs[0]['id']}/take", headers=hdrs, timeout=15).decode("utf-8", "ignore")
                    ms = list(re.finditer(r"<div\s+[^>]*class=[\"'][^\"']*\b(courseItem|courseSubItem)\b", th))
                    dom = f"items={len(ms)}\n" + "\n---\n".join(th[x.start():x.start() + 700] for x in ms[:3])
                except Exception as e:
                    dom = f"ERR: {e}"
            return (f"Batches ({len(bs)}):\n" + "\n".join(f"- {b['title']}" for b in bs)
                    + f"\n\n/s/mycourses/get:\n{snip[:300]}\n\n/take DOM sample:\n{dom}")
        rep = await asyncio.to_thread(_run)
        await status.edit_text(rep[:4000], parse_mode=ParseMode.DISABLED)

    async def on_origin_callback(client: Client, cq: CallbackQuery) -> None:
        user_id = cq.from_user.id
        me = await _get_bot_me(client)
        if not _is_auth(user_id, me.username or ""):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await cq.answer()
        data = cq.data or ""
        msg = cq.message
        st = _ustate(user_id)

        if data == "og_tools":
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🎬 Download Direct Video / HLS", callback_data="og_tool_video")],
                [InlineKeyboardButton("🔓 Unlock PDF (Known Password)", callback_data="og_tool_pdf")],
                [InlineKeyboardButton("🔙 Back", callback_data="og_batches" if store.get_active_account(user_id) else "og_open")],
            ])
            await _safe_edit(
                msg,
                f"🧰 Origin Media Tools\n{DIV}\n"
                "• Direct public MP4 / standard non-DRM M3U8 downloader\n"
                "• PDF unlock using a password you already have\n\n"
                "DRM/protected streams aur unknown-password PDFs supported nahi hain.",
                reply_markup=kb,
            )
            return

        if data == "og_tool_video":
            os.makedirs(WORK_ROOT, exist_ok=True)
            work_dir = tempfile.mkdtemp(prefix=f"origin_tool_video_{user_id}_", dir=WORK_ROOT)
            status = None
            try:
                url_msg = await client.ask(
                    msg.chat.id,
                    "🎬 Send direct public .mp4 or standard non-DRM .m3u8 URL (120 sec timeout):",
                    timeout=120,
                )
                media_url = (url_msg.text or "").strip()
                status = await client.send_message(msg.chat.id, "⏳ Checking link and downloading video...")
                path, title = await asyncio.to_thread(download_public_video, media_url, work_dir)
                size = os.path.getsize(path)
                caption = f"🎬 <b>{html.escape(title[:180])}</b>\n<code>{size / (1024 * 1024):.1f} MB</code>"
                try:
                    await client.send_video(
                        msg.chat.id, video=path, caption=caption,
                        parse_mode=ParseMode.HTML, supports_streaming=True,
                    )
                except Exception:
                    await client.send_document(
                        msg.chat.id, document=path, caption=caption,
                        parse_mode=ParseMode.HTML,
                    )
                try:
                    await status.delete()
                except Exception:
                    pass
            except asyncio.TimeoutError:
                await client.send_message(msg.chat.id, "⏱️ Video tool timed out. Open Video / PDF Tools to retry.")
            except Exception as exc:
                await client.send_message(msg.chat.id, f"❌ Video download failed: {html.escape(str(exc))}", parse_mode=ParseMode.HTML)
            finally:
                if status:
                    try:
                        await status.delete()
                    except Exception:
                        pass
                shutil.rmtree(work_dir, ignore_errors=True)
            return

        if data == "og_tool_pdf":
            os.makedirs(WORK_ROOT, exist_ok=True)
            work_dir = tempfile.mkdtemp(prefix=f"origin_tool_pdf_{user_id}_", dir=WORK_ROOT)
            try:
                pdf_msg = await client.ask(
                    msg.chat.id,
                    "📄 Send the PDF document (maximum 100 MB):",
                    filters=filters.document,
                    timeout=120,
                )
                doc = pdf_msg.document
                if not doc or not (doc.file_name or "").lower().endswith(".pdf"):
                    raise ValueError("Please .pdf document hi upload karein.")
                if doc.file_size and doc.file_size > MAX_PDF_BYTES:
                    raise ValueError("PDF 100 MB limit se badi hai.")
                source_path = await pdf_msg.download(file_name=os.path.join(work_dir, "source.pdf"))
                if not source_path or not os.path.isfile(source_path):
                    raise RuntimeError("PDF download nahi ho saki.")
                pass_msg = await client.ask(
                    msg.chat.id,
                    "🔑 PDF ka existing password bhejein. Password message auto-delete hoga:",
                    timeout=120,
                )
                password = (pass_msg.text or "").strip()
                try:
                    await pass_msg.delete()
                except Exception:
                    pass
                output_path = os.path.join(work_dir, "unlocked.pdf")
                await asyncio.to_thread(unlock_pdf_file, source_path, password, output_path)
                await client.send_document(
                    msg.chat.id, document=output_path,
                    caption="✅ Unlocked PDF copy ready.",
                )
            except asyncio.TimeoutError:
                await client.send_message(msg.chat.id, "⏱️ PDF tool timed out. Open Video / PDF Tools to retry.")
            except Exception as exc:
                await client.send_message(msg.chat.id, f"❌ PDF unlock failed: {html.escape(str(exc))}", parse_mode=ParseMode.HTML)
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)
            return

        if data == "og_open":
            if store.get_active_account(user_id):
                await _show_batches(client, user_id, msg, force_refresh=False, page=0)
            else:
                await _safe_edit(
                    msg,
                    f"Welcome to Origin / Graphy Extractor\n{DIV}\nLogin to your enrolled account to extract batches, lectures & PDFs.\n{DIV}",
                    reply_markup=_welcome_kb(),
                )
            return

        if data == "og_login_origin":
            await _do_login_flow(client, user_id, msg.chat.id, custom_domain=False)
            return

        if data == "og_login_custom":
            await _do_login_flow(client, user_id, msg.chat.id, custom_domain=True)
            return

        if data == "og_batches":
            await _show_batches(client, user_id, msg, force_refresh=False, page=int(st.get("batch_page", 0)))
            return

        if data == "og_refresh_batches":
            await _show_batches(client, user_id, msg, force_refresh=True, page=0)
            return

        if data.startswith("og_bpage:"):
            p = int(data.split(":", 1)[1])
            await _show_batches(client, user_id, msg, force_refresh=False, page=p)
            return

        if data.startswith("og_batch:"):
            b_idx = int(data.split(":", 1)[1])
            batches = st.get("batches") or []
            if 0 <= b_idx < len(batches):
                chosen = batches[b_idx]
                oc = await _get_client(user_id)
                if oc:
                    await asyncio.to_thread(oc.select_batch, chosen["id"], chosen.get("title", ""))
                    store.set_active_course(user_id, chosen["id"], chosen.get("title", ""))
                    st.pop("catalog", None)
                    await _show_dashboard(client, user_id, msg, force_refresh=False, page=0)
            return

        if data == "og_dash":
            await _show_dashboard(client, user_id, msg, force_refresh=False, page=int(st.get("dash_page", 0)))
            return

        if data == "og_refresh_dash":
            await _show_dashboard(client, user_id, msg, force_refresh=True, page=0)
            return

        if data.startswith("og_dpage:"):
            p = int(data.split(":", 1)[1])
            await _show_dashboard(client, user_id, msg, force_refresh=False, page=p)
            return

        if data == "og_export_txt":
            sec_map = st.get("sections") or {}
            bname = (st.get("catalog") or {}).get("batch_name") or "Batch"
            all_vids = [v for vs in sec_map.values() for v in vs]
            if not all_vids:
                await client.send_message(msg.chat.id, "No items found to export.")
                return
            oc = await _get_client(user_id)
            if not oc:
                return
            m_pdfs = sum(1 for v in all_vids if (v.get("item_type") or "").lower() == "pdf")
            status = await client.send_message(msg.chat.id, f"⏳ Resolving links...\n🎬 Lectures: {len(all_vids) - m_pdfs} | 📄 PDFs: {m_pdfs}")
            await asyncio.to_thread(oc.resolve_stream_urls_batch, all_vids)
            lines, ep, el = [], 0, 0
            for sname, vs in sec_map.items():
                for v in vs:
                    surl = (v.get("stream_url") or "").strip()
                    if not surl:
                        continue
                    t = (v.get("title") or "Lecture").strip()
                    if v.get("pdf_password"):
                        t = f"{t} [Pass: {v['pdf_password']}]"
                    lines.append(f"({sname}) {t}: {surl}")
                    if (v.get("item_type") or "").lower() == "pdf":
                        ep += 1
                    else:
                        el += 1
            try:
                await status.delete()
            except Exception:
                pass
            if not lines:
                await client.send_message(msg.chat.id, "No streamable links found.")
                return
            safe = re.sub(r"[^A-Za-z0-9._ -]+", "_", bname).strip(" ._")[:60] or "batch"
            with tempfile.TemporaryDirectory() as td:
                tp = os.path.join(td, f"{safe}.txt")
                with open(tp, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
                await client.send_document(
                    msg.chat.id,
                    document=tp,
                    caption=f"📄 {bname}\n📚 Sections: {len(sec_map)}\n🎬 Lectures: {el} | 📄 PDFs: {ep}\n📦 Total Links: {len(lines)}",
                )
            return

        if data == "og_all_batches":
            prefs = store.get_prefs(user_id)
            gc = int(prefs.get("target_chat_id") or 0)
            target = gc if gc < 0 else msg.chat.id
            await _safe_edit(msg, f"🚀 Saare batches A-Z shuru...\nUpload: {target}\n(Jo pehle upload ho chuka woh skip hoga)")
            asyncio.create_task(run_all_batches(client, user_id, msg.chat.id, target, only_new=True, label="Saare Batches A-Z"))
            return

        if data == "og_confirm_full":
            sec_map = st.get("sections") or {}
            items = [(sname, v) for sname, vs in sec_map.items() for v in vs]
            if items:
                await _ask_destination_and_run(client, user_id, msg, items)
            return

        if data.startswith(("og_sec:", "og_lpage:", "og_lec:", "og_dl_one:", "og_multi:", "og_tog:", "og_clear:", "og_dl_sel:", "og_dl_sec:")):
            sec_map = st.get("sections") or {}
            sec_names = list(sec_map.keys())
            sel_ids: set[str] = st.setdefault("selected", set())
            if not sec_names:
                await _show_dashboard(client, user_id, msg, force_refresh=True, page=0)
                return

            if data.startswith("og_sec:"):
                s_idx = int(data.split(":", 1)[1])
                if 0 <= s_idx < len(sec_names):
                    sname = sec_names[s_idx]
                    vids = sec_map[sname]
                    st["lec_page"] = 0
                    st["multi_mode"] = False
                    max_p = max(1, (len(vids) + LECTURES_PER_PAGE - 1) // LECTURES_PER_PAGE)
                    body = _format_page_items(vids, 0)
                    await _safe_edit(msg, f"📁 {sname}\n📄 Page 1/{max_p} • {len(vids)} items\n{DIV}\n{body}\n{DIV}", reply_markup=_lectures_kb(s_idx, vids, False, sel_ids, 0))
                return

            if data.startswith("og_lpage:"):
                _, ss, ps = data.split(":")
                s_idx, p = int(ss), int(ps)
                if 0 <= s_idx < len(sec_names):
                    sname = sec_names[s_idx]
                    vids = sec_map[sname]
                    st["lec_page"] = p
                    multi = bool(st.get("multi_mode"))
                    max_p = max(1, (len(vids) + LECTURES_PER_PAGE - 1) // LECTURES_PER_PAGE)
                    body = _format_page_items(vids, p)
                    await _safe_edit(msg, f"📁 {sname}\n📄 Page {p + 1}/{max_p} • {len(vids)} items\n{DIV}\n{body}\n{DIV}", reply_markup=_lectures_kb(s_idx, vids, multi, sel_ids, p))
                return

            if data.startswith("og_lec:"):
                _, ss, ls = data.split(":")
                s_idx, l_idx = int(ss), int(ls)
                if 0 <= s_idx < len(sec_names):
                    sname = sec_names[s_idx]
                    vids = sec_map[sname]
                    if 0 <= l_idx < len(vids):
                        v = vids[l_idx]
                        p = int(st.get("lec_page", 0))
                        kb = InlineKeyboardMarkup([
                            [InlineKeyboardButton("📥 Download This Item", callback_data=f"og_dl_one:{s_idx}:{l_idx}")],
                            [InlineKeyboardButton("☑️ Select Multiple", callback_data=f"og_multi:{s_idx}:{p}")],
                            [InlineKeyboardButton("🚀 Download Full Section", callback_data=f"og_dl_sec:{s_idx}")],
                            [InlineKeyboardButton("🔙 Back", callback_data=f"og_lpage:{s_idx}:{p}")],
                        ])
                        await _safe_edit(msg, f"Choose Your Action\n{DIV}\nTitle: {v['title']}\nSection: {sname}\n{DIV}", reply_markup=kb)
                return

            if data.startswith("og_dl_one:"):
                _, ss, ls = data.split(":")
                s_idx, l_idx = int(ss), int(ls)
                if 0 <= s_idx < len(sec_names):
                    sname = sec_names[s_idx]
                    vids = sec_map[sname]
                    if 0 <= l_idx < len(vids):
                        await _ask_destination_and_run(client, user_id, msg, [(sname, vids[l_idx])])
                return

            if data.startswith("og_multi:"):
                _, ss, ps = data.split(":")
                s_idx, p = int(ss), int(ps)
                if 0 <= s_idx < len(sec_names):
                    sname = sec_names[s_idx]
                    vids = sec_map[sname]
                    st["multi_mode"] = True
                    st["lec_page"] = p
                    body = _format_page_items(vids, p)
                    await _safe_edit(msg, f"☑️ Select Multiple ({sname})\n{DIV}\n{body}\n{DIV}", reply_markup=_lectures_kb(s_idx, vids, True, sel_ids, p))
                return

            if data.startswith("og_tog:"):
                _, ss, ls = data.split(":")
                s_idx, l_idx = int(ss), int(ls)
                if 0 <= s_idx < len(sec_names):
                    vids = sec_map[sec_names[s_idx]]
                    if 0 <= l_idx < len(vids):
                        vid = vids[l_idx]["id"]
                        if vid in sel_ids:
                            sel_ids.remove(vid)
                        else:
                            sel_ids.add(vid)
                        p = int(st.get("lec_page", 0))
                        await msg.edit_reply_markup(_lectures_kb(s_idx, vids, True, sel_ids, p))
                return

            if data.startswith("og_clear:"):
                s_idx = int(data.split(":", 1)[1])
                sel_ids.clear()
                if 0 <= s_idx < len(sec_names):
                    vids = sec_map[sec_names[s_idx]]
                    p = int(st.get("lec_page", 0))
                    await msg.edit_reply_markup(_lectures_kb(s_idx, vids, True, sel_ids, p))
                return

            if data.startswith("og_dl_sel:"):
                s_idx = int(data.split(":", 1)[1])
                if 0 <= s_idx < len(sec_names):
                    sname = sec_names[s_idx]
                    chosen = [(sname, v) for v in sec_map[sname] if v["id"] in sel_ids]
                    if not chosen:
                        await cq.answer("Select at least 1 item first!", show_alert=True)
                        return
                    await _ask_destination_and_run(client, user_id, msg, chosen)
                return

            if data.startswith("og_dl_sec:"):
                s_idx = int(data.split(":", 1)[1])
                if 0 <= s_idx < len(sec_names):
                    sname = sec_names[s_idx]
                    await _ask_destination_and_run(client, user_id, msg, [(sname, v) for v in sec_map[sname]])
                return

        if data == "og_dest_dm":
            items = st.pop("pending_items", None) or []
            bname = (st.get("catalog") or {}).get("batch_name") or "Selected Batch"
            if items:
                asyncio.create_task(_run_origin_engine(client, user_id, msg.chat.id, msg.chat.id, items, bname))
            return

        if data == "og_dest_saved":
            items = st.pop("pending_items", None) or []
            bname = (st.get("catalog") or {}).get("batch_name") or "Selected Batch"
            gc_id = int(store.get_prefs(user_id).get("target_chat_id") or 0)
            target = gc_id if gc_id < 0 else msg.chat.id
            if items:
                asyncio.create_task(_run_origin_engine(client, user_id, msg.chat.id, target, items, bname))
            return

        if data == "og_dest_gc":
            items = st.pop("pending_items", None) or []
            bname = (st.get("catalog") or {}).get("batch_name") or "Selected Batch"
            if not items:
                return
            try:
                gmsg = await client.ask(
                    msg.chat.id,
                    "👥 Send your Telegram Forum Group / GC ID (e.g. `-1001234567890`):\n(Make sure Bot is Admin with **Manage Topics** ON!)",
                    timeout=120,
                )
                raw_gid = (gmsg.text or "").strip()
                if not re.fullmatch(r"-100\d{6,15}|-\d{6,15}", raw_gid):
                    await client.send_message(msg.chat.id, "❌ Invalid Group ID.")
                    return
                gc_id = int(raw_gid)
                store.update_prefs(user_id, target_chat_id=gc_id)
                asyncio.create_task(_run_origin_engine(client, user_id, msg.chat.id, gc_id, items, bname))
            except asyncio.TimeoutError:
                await client.send_message(msg.chat.id, "⏱️ Timed out waiting for Group ID.")
            return

        if data == "og_stop":
            ev = _cancel_events.get(user_id)
            if ev:
                ev.set()
            await client.send_message(msg.chat.id, "🛑 Stopping remaining Origin downloads...")
            return

        if data == "og_retry_failed":
            failed = st.pop("last_failed", None) or []
            bname = st.get("last_failed_batch") or "Selected Batch"
            up_chat = int(st.get("last_failed_upload_chat") or msg.chat.id)
            if failed:
                asyncio.create_task(_run_origin_engine(client, user_id, msg.chat.id, up_chat, failed, bname))
            return

        if data == "og_downloads":
            hist = store.get_history(user_id, limit=12)
            txt = f"📥 My Origin Downloads\n{DIV}\n" + ("\n".join(f"{i}. {h['title'][:34]} [{h['quality']}] — {h['status']}" for i, h in enumerate(hist, 1)) if hist else "No downloads yet.")
            await _safe_edit(msg, txt, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Batches", callback_data="og_batches")]]))
            return

        if data == "og_accounts":
            accs = store.list_accounts(user_id)
            rows = []
            lines = [f"👤 Linked Origin / Graphy Accounts\n{DIV}"]
            for i, a in enumerate(accs, 1):
                mark = " ✓" if a["is_active"] else ""
                lines.append(f"{i}. {a['email']}{mark}")
                rows.append([
                    InlineKeyboardButton(f"Switch: {a['email'][:24]}", callback_data=f"og_use_acc:{a['id']}"),
                    InlineKeyboardButton("🗑️", callback_data=f"og_rm_acc:{a['id']}"),
                ])
            rows.append([
                InlineKeyboardButton("➕ Add Origin Account", callback_data="og_login_origin"),
                InlineKeyboardButton("🌐 Custom Graphy", callback_data="og_login_custom"),
            ])
            rows.append([InlineKeyboardButton("🔙 Back to Batches", callback_data="og_batches")])
            await _safe_edit(msg, "\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))
            return

        if data.startswith("og_use_acc:"):
            aid = int(data.split(":", 1)[1])
            if store.switch_account(user_id, aid):
                async with _client_lock:
                    _runtime_clients.pop(user_id, None)
                st.pop("batches", None)
                st.pop("catalog", None)
                await _show_batches(client, user_id, msg, force_refresh=True, page=0)
            return

        if data.startswith("og_rm_acc:"):
            aid = int(data.split(":", 1)[1])
            store.remove_account(user_id, aid)
            async with _client_lock:
                _runtime_clients.pop(user_id, None)
            st.pop("batches", None)
            await _show_batches(client, user_id, msg, force_refresh=True, page=0)
            return

        if data == "og_settings":
            p = store.get_prefs(user_id)
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton(f"🎬 Video Quality: {p['video_quality']}", callback_data="og_qual_menu")],
                [InlineKeyboardButton(f"✍️ Extracted By: {_clean_by(p['extracted_by'])[:20]}", callback_data="og_set_by")],
                [InlineKeyboardButton("👤 Linked Accounts", callback_data="og_accounts")],
                [InlineKeyboardButton("🔙 Back to Batches", callback_data="og_batches")],
            ])
            await _safe_edit(msg, f"⚙️ Origin / Graphy Settings\n{DIV}\nQuality: {p['video_quality']}\nExtracted By: {_clean_by(p['extracted_by'])}\n{DIV}", reply_markup=kb)
            return

        if data == "og_qual_menu":
            cur_q = store.get_prefs(user_id)["video_quality"]
            rows = [[InlineKeyboardButton(f"{q}{' ✓' if q == cur_q else ''}", callback_data=f"og_setq:{q}")] for q in ALLOWED_QUALITIES]
            rows.append([InlineKeyboardButton("🔙 Back", callback_data="og_settings")])
            await _safe_edit(msg, "🎬 Select default video quality:", reply_markup=InlineKeyboardMarkup(rows))
            return

        if data.startswith("og_setq:"):
            q = data.split(":", 1)[1]
            if q in ALLOWED_QUALITIES:
                store.update_prefs(user_id, video_quality=q)
            await _safe_edit(msg, f"✅ Default quality set to **{q}**.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Settings", callback_data="og_settings")]]))
            return

        if data == "og_set_by":
            try:
                ans = await client.ask(msg.chat.id, "✍️ Send new **Extracted By** name:", timeout=90)
                raw = (ans.text or "").strip()
                val = _clean_by(raw)
                if raw and val == _clean_by("") and raw.strip("➥🌷 ").strip() != val:
                    await client.send_message(msg.chat.id, "❌ Sirf naam bhejo (1 line, max 40 letters). Default rakha gaya.")
                store.update_prefs(user_id, extracted_by=val, footer_label=f"➥ 🌷 {val} 🌷")
                await client.send_message(msg.chat.id, f"✅ Extracted By: ➥ 🌷 {val} 🌷", parse_mode=ParseMode.DISABLED)
            except asyncio.TimeoutError:
                pass
            return

    bot.add_handler(MessageHandler(cmd_origin, filters.command(["origin", "ologin"])))
    bot.add_handler(MessageHandler(cmd_odebug, filters.command("odebug")))
    bot.add_handler(MessageHandler(cmd_oauto, filters.command("oauto")))
    bot.add_handler(CallbackQueryHandler(on_origin_callback, filters.regex(r"^og_")))
