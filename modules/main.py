import os
import re
import sys
import time
import asyncio

# Python 3.12+/3.14 compatibility for Pyrogram/pyromod sync-to-async wrappers
try:
    asyncio.get_event_loop()
except RuntimeError:
    asyncio.set_event_loop(asyncio.new_event_loop())
import json
import pytz
import requests
# Add root directory to path to allow imports from root modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import m3u8
import subprocess
import urllib
import urllib.parse
import yt_dlp
import tgcrypto
import cloudscraper
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from base64 import b64encode, b64decode
from logs import logging
from bs4 import BeautifulSoup
import saini as helper
from html_handler import html_handler
from drm_handler import drm_handler
import globals
# Import database and auth modules
from db import db
import auth
from broadcast import broadcast_handler, broadusers_handler
from text_handler import text_to_txt
from youtube_handler import ytm_handler, y2t_handler, getcookies_handler, cookies_handler
import origin_handler
import settings_menu
import ui
from utils import progress_bar
from vars import api_url, api_token, token_cp, adda_token, photologo, photoyt, photocp, photozip, START_PIC
from vars import API_ID, API_HASH, BOT_TOKEN, OWNER, CREDIT, CREDIT_LINK, OWNER_ID, ADMINS, AUTH_MESSAGES, cookies_file_path
from aiohttp import ClientSession
from subprocess import getstatusoutput
from aiohttp import web
import random
import compat  # noqa: F401  (pyrofork listen/ask shim)
from pyrogram import Client, filters
from pyrogram.types import Message, InputMediaPhoto
from pyrogram.errors import FloodWait, PeerIdInvalid, UserIsBlocked, InputUserDeactivated
from pyrogram.errors.exceptions.bad_request_400 import StickerEmojiInvalid
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
import aiohttp
import aiofiles
import zipfile
import shutil
import ffmpeg

# Initialize the bot
bot = Client(
    "bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    max_concurrent_transmissions=10,
)

# Register authentication command handlers
from pyrogram.handlers import MessageHandler
bot.add_handler(MessageHandler(auth.add_user_cmd, filters.command("add") & filters.private))
bot.add_handler(MessageHandler(auth.remove_user_cmd, filters.command("remove") & filters.private))
bot.add_handler(MessageHandler(auth.list_users_cmd, filters.command("users") & filters.private))
bot.add_handler(MessageHandler(auth.my_plan_cmd, filters.command("plan") & filters.private))

# ── Settings guard ────────────────────────────────────────────────────────────
# Settings are shared by every user (globals), so only Premium users and admins
# may open or change them. Runs before the normal handlers (group -1).
_SETTINGS_CALLBACKS = (
    r"^(setttings|thummbnail_command|wattermark_command|set_token_command|"
    r"caption_style_command|file_name_command|viideo_thumbnail_command|"
    r"pddf_thumbnail_command|add_credit_command|cp_token_command|pw_token_command|"
    r"cw_token_command|video_watermark_command|pdf_watermark_command|"
    r"quality_command|quality_\d+|topic_command|resset_command|"
    r"cap\|.*|th\|.*|rst\|.*)$"
)

@bot.on_callback_query(filters.regex(_SETTINGS_CALLBACKS), group=-1)
async def _settings_guard(client, callback_query):
    uid = callback_query.from_user.id
    try:
        allowed = uid == OWNER or db.is_admin(uid) or db.is_user_authorized(uid, (await client.get_me()).username)
    except Exception:
        allowed = False
    if not allowed:
        try:
            await callback_query.answer("🔒 Settings are for Premium users only.", show_alert=True)
        except Exception:
            pass
        callback_query.stop_propagation()

# Register Origin / Graphy Extractor & Login handlers
origin_handler.register_origin_handlers(bot)
settings_menu.register(bot)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
BANNER = START_PIC
LINE = "━━━━━━━━━━━━━━━━━━━━"

def main_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔐 Origin / Graphy Login", callback_data="og_open")],
        [InlineKeyboardButton("📚 Commands", callback_data="cmd_command"), InlineKeyboardButton("⚙️ Settings", callback_data="setttings")],
        [InlineKeyboardButton("💎 Features", callback_data="feat_command"), InlineKeyboardButton("👑 Premium", callback_data="upgrade_command")],
        [InlineKeyboardButton("💬 Support", url=f"tg://openmessage?user_id={OWNER}"), InlineKeyboardButton("📢 Channel", url="https://t.me/+2y45kqIrSg5iYTI1")],
    ])

def back_btn(cb="back_to_main_menu", text="⬅️ Back"):
    return [InlineKeyboardButton(text, callback_data=cb)]

def home_caption(first_name, user_id, status_line=""):
    return (
        f"<b>👋 Hey <a href='tg://user?id={user_id}'>{first_name}</a>!</b>\n"
        f"<b>Welcome to Uploader Bot</b> 🚀\n"
        f"{LINE}\n"
        f"<blockquote>📄 Send a <b>.txt</b> file or any link —\n"
        f"I'll download it and upload it straight to Telegram.</blockquote>\n"
        f"{status_line}"
        f"{LINE}\n"
        f"<i>Tap a button below to get started 👇</i>"
    )

async def show_page(callback_query, caption, keyboard):
    # Edit the caption/text in place (fast, no photo re-upload on every tap).
    try:
        await ui.render(callback_query.message, caption, keyboard)
    except Exception:
        pass
    await ui.answer(callback_query)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command("start"))
async def start(bot, m: Message):
    try:
        user_id = m.chat.id
        me = await bot.get_me()
        bot_username = me.username
        name = m.from_user.first_name

        loading = f"<b>👋 Hey {name}!</b>\n\n⏳ <i>Getting things ready…</i>\n<code>▰▰▰▱▱▱▱▱▱▱</code>"
        has_photo = False
        try:
            msg = await bot.send_photo(chat_id=m.chat.id, photo=BANNER, caption=loading)
            has_photo = True
        except Exception:
            msg = await m.reply_text(loading)

        async def edit_msg(text, reply_markup=None):
            if has_photo:
                await msg.edit_caption(text, reply_markup=reply_markup)
            else:
                await msg.edit_text(text, reply_markup=reply_markup, disable_web_page_preview=True)

        is_authorized = db.is_user_authorized(user_id, bot_username)
        is_admin = db.is_admin(user_id)

        if is_admin:
            status = "👑 <b>Plan :</b> Owner / Admin\n"
        elif is_authorized:
            info = db.get_user_expiry_info(user_id, bot_username)
            days = f" • <b>{info['days_left']}</b> days left" if info else ""
            status = f"💎 <b>Plan :</b> Premium{days}\n"
        else:
            status = (f"🆓 <b>Plan :</b> Free\n"
                      f"🔓 <i>Send /id to {CREDIT} to unlock Premium</i>\n")

        await edit_msg(home_caption(name, m.from_user.id, status), reply_markup=main_keyboard())
    except Exception as e:
        print(f"Start handler error: {e}")
        try:
            await m.reply_text(f"⚠️ Error: {e}")
        except Exception:
            pass

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_callback_query(filters.regex("back_to_main_menu"))
async def back_to_main_menu(client, callback_query):
    u = callback_query.from_user
    await show_page(callback_query, home_caption(u.first_name, u.id), main_keyboard())

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_callback_query(filters.regex("cmd_command"))
async def cmd(client, callback_query):
    caption = (
        f"<b>📚 Commands Menu</b>\n{LINE}\n"
        f"<blockquote>Pick a category to see what I can do.</blockquote>"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 User", callback_data="user_command"), InlineKeyboardButton("🛡️ Owner", callback_data="owner_command")],
        back_btn(),
    ])
    await show_page(callback_query, caption, keyboard)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_callback_query(filters.regex("user_command"))
async def help_button(client, callback_query):
    keyboard = InlineKeyboardMarkup([back_btn("cmd_command")])
    caption = (
        f"<b>👤 User Commands</b>\n{LINE}\n"
        f"<b>🚀 Main</b>\n"
        f"<blockquote>/start — Home &amp; status\n"
        f"/origin — Origin / Graphy batches\n"
        f"/ologin — Login to Origin / Graphy\n"
        f"/y2t — YouTube ➜ .txt\n"
        f"/ytm — YouTube ➜ .mp3\n"
        f"/t2t — Text ➜ .txt\n"
        f"/t2h — .txt ➜ .html\n"
        f"/stop — Cancel running task</blockquote>\n"
        f"<b>🧰 Tools</b>\n"
        f"<blockquote>/cookies — Update YT cookies\n"
        f"/id — Get chat / user ID\n"
        f"/info — Your details\n"
        f"/logs — Bot activity</blockquote>\n"
        f"<b>💡 Tip:</b> <i>Just send a link or a .txt file — I'll handle the rest.</i>\n"
        f"{LINE}\n<i>⚡ Made by {CREDIT}</i>"
    )
    await show_page(callback_query, caption, keyboard)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_callback_query(filters.regex("owner_command"))
async def owner_help_button(client, callback_query):
    keyboard = InlineKeyboardMarkup([back_btn("cmd_command")])
    caption = (
        f"<b>🛡️ Owner Commands</b>\n{LINE}\n"
        f"<blockquote>/add <code>id</code> — Add user\n"
        f"/remove <code>id</code> — Remove user\n"
        f"/users — All users\n"
        f"/broadcast — Send to everyone\n"
        f"/broadusers — Broadcast list\n"
        f"/reset — Reset bot</blockquote>\n"
        f"{LINE}\n<i>⚡ Made by {CREDIT}</i>"
    )
    await show_page(callback_query, caption, keyboard)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_callback_query(filters.regex("upgrade_command"))
async def upgrade_button(client, callback_query):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 Buy Premium", url=f"tg://openmessage?user_id={OWNER}")],
        back_btn(),
    ])
    caption = (
        f"<b>👑 Premium Access</b>\n{LINE}\n"
        f"<b>Supported platforms</b>\n"
        f"<blockquote expandable>📚 Appx Zip + Encrypted URL\n"
        f"🎓 Classplus DRM + Non-DRM\n"
        f"🧑‍🏫 PhysicsWallah (login)\n"
        f"📚 CareerWill + PDF\n"
        f"🎓 Khan GS • Study IQ DRM\n"
        f"🚀 Appx + Appx Enc PDF\n"
        f"🎬 Vimeo • Brightcove • Zoom\n"
        f"🎓 VisionIAS • Utkarsh (Video + PDF)\n"
        f"🔐 All Non-DRM + AES URLs\n"
        f"🔑 MPD with known key <code>url?key=XX:XX</code></blockquote>\n"
        f"{LINE}\n<i>Tap <b>Buy Premium</b> to contact {CREDIT}</i>"
    )
    await show_page(callback_query, caption, keyboard)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
# Settings + Features menus live in settings_menu.py (registered above).

GUIDE_TEXT = (
    "<b>📖 Bot Guide — kya kaha milega</b>\n\n"
    "<b>📄 TXT file</b> → Bot ko seedha bhejo (har line: <code>Name:URL</code>).\n"
    "<b>⚡ TXT ke baad</b> → ek hi card aata hai: seedha <b>▶️ Start</b> dabao. Start number, naam, token, "
    "channel, topic sirf tab badlo jab zarurat ho. 15 min kuch na dabao to bot khud start kar deta hai.\n"
    "<b>🎫 Token</b> → Apne khud ke account se app/website me login karke milta hai. Card me "
    "<b>🎫 Token</b> button se do.\n"
    "<b>⚙️ Settings</b> → /start → Settings: quality, caption, thumbnail, watermark ek hi screen pe.\n"
    "<b>🟣 Origin</b> → /origin bhejo, apna email-password do. Token bot khud le leta hai.\n"
    "<b>🚀 Saare batches A-Z</b> → /origin → '🚀 Saare Batches A-Z' button (sirf naye upload honge).\n"
    "<b>🤖 Auto mode</b> → <code>/oauto on</code> = har 24 ghante naye lecture khud upload + Owner ko report. Band: /oauto off\n"
    "<b>🍪 YouTube cookies</b> → /getcookies se dekho, /cookies se nayi upload karo.\n"
    "<b>🆔 Chat/Group ID</b> → Group me /id bhejo.\n"
    "<b>📊 Status</b> → /status, logs → /logs, rokna → /stop.\n\n"
    "<b>❌ Download fail hua?</b> Fail message me neeche <b>📌 Kyu fail hua</b> aur "
    "<b>✅ Kya karein</b> likha aayega — wahi follow karo.\n"
    "<i>Note: DRM-protected lecture bina valid key ke download nahi hote.</i>"
)


@bot.on_message(filters.command(["guide", "help"]))
async def guide_command(client, message: Message):
    await message.reply_text(GUIDE_TEXT, disable_web_page_preview=True)


@bot.on_message(filters.command(["id"]))
async def id_command(client, message: Message):
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(text="Send to Owner", url=f"tg://openmessage?user_id={OWNER}")]])
    chat_id = message.chat.id
    text = f"<blockquote expandable><b>The ID of this chat id is:</b></blockquote>\n`{chat_id}`"
    
    if str(chat_id).startswith("-100"):
        await message.reply_text(text)
    else:
        await message.reply_text(text, reply_markup=keyboard)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,

@bot.on_message(filters.private & filters.command(["info"]))
async def info(bot: Client, update: Message):
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(text="📞 Contact", url=f"tg://openmessage?user_id={OWNER}")]])
    text = (
        f"╭────────────────╮\n"
        f"│✨ **Your Telegram Info**✨ \n"
        f"├────────────────\n"
        f"├🔹**Name :** `{update.from_user.first_name} {update.from_user.last_name if update.from_user.last_name else 'None'}`\n"
        f"├🔹**User ID :** @{update.from_user.username}\n"
        f"├🔹**TG ID :** `{update.from_user.id}`\n"
        f"├🔹**Profile :** {update.from_user.mention}\n"
        f"╰────────────────╯"
    )
    
    await update.reply_text(        
        text=text,
        disable_web_page_preview=True,
        reply_markup=keyboard
    )

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command(["logs"]))
async def send_logs(client: Client, m: Message):
    # Admin only check
    if not db.is_admin(m.chat.id):
        await m.reply_text("❌ **This command is only available to admins.**")
        return
    
    try:
        with open("logs.txt", "rb") as file:
            sent = await m.reply_text("**📤 Sending you ....**")
            await m.reply_document(document=file)
            await sent.delete()
    except Exception as e:
        await m.reply_text(f"**Error sending logs:**\n<blockquote>{e}</blockquote>")

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command(["reset"]))
async def restart_handler(_, m):
    if m.chat.id != OWNER:
        return
    else:
        await m.reply_text("𝐁𝐨𝐭 𝐢𝐬 𝐑𝐞𝐬𝐞𝐭𝐢𝐧𝐠...", True)
        os.execl(sys.executable, sys.executable, *sys.argv)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command("stop") & filters.private)
async def cancel_handler(client: Client, m: Message):
    bot_username = (await client.get_me()).username
    if not db.is_user_authorized(m.chat.id, bot_username):
        print(f"User ID not authorized", m.chat.id)
        await bot.send_message(
            m.chat.id, 
            f"<blockquote>__**Oopss! You are not a Premium member**__\n"
            f"__**PLEASE /upgrade YOUR PLAN**__\n"
            f"__**Send me your user id for authorization**__\n"
            f"__**Your User id**__ - `{m.chat.id}`</blockquote>\n"
        )
        return
    else:
        if globals.request_cancel(m.from_user.id):
            await m.reply_text("**🚦 Process cancel request received. Stopping after current process...**")
        else:
            await m.reply_text("**⚡ You have no active process to cancel.**")
            
# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command("broadcast") & filters.private)
async def call_broadcast_handler(client: Client, message: Message):
    await broadcast_handler(client, message)
    
# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command("broadusers") & filters.private)
async def call_broadusers_handler(client: Client, message: Message):
    await broadusers_handler(client, message)
    
# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command("cookies") & filters.private)
async def call_cookies_handler(client: Client, m: Message):
    # Cookies file is shared by everyone, so only Premium users and admins may replace it.
    bot_username = (await client.get_me()).username
    if not (db.is_admin(m.chat.id) or db.is_user_authorized(m.chat.id, bot_username)):
        await m.reply_text("❌ **Only Premium users can update cookies.**")
        return
    await cookies_handler(client, m)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command(["t2t"]))
async def call_text_to_txt(bot: Client, m: Message):
    await text_to_txt(bot, m)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command(["y2t"]))
async def call_y2t_handler(bot: Client, m: Message):
    await y2t_handler(bot, m)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command(["ytm"]))
async def call_ytm_handler(bot: Client, m: Message):
    await ytm_handler(bot, m)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....
@bot.on_message(filters.command("getcookies") & filters.private)
async def call_getcookies_handler(client: Client, m: Message):
    # Admin only check
    if not db.is_admin(m.chat.id):
        await m.reply_text("❌ **This command is only available to admins.**")
        return
    await getcookies_handler(client, m)

#...............…........# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command(["t2h"]))
async def call_html_handler(bot: Client, message: Message):
    await html_handler(bot, message)
    
# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.private & (filters.document | filters.text))
async def call_drm_handler(bot: Client, m: Message):
    await drm_handler(bot, m)
                          
# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,


# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
# ── Auto disk cleanup (runs every 30 min) ─────────────────────────────────────
import shutil as _shutil
import glob as _glob

async def _auto_cleanup():
    """Delete temp files older than 1 hour every 30 minutes."""
    while True:
        await asyncio.sleep(1800)  # 30 min
        now = time.time()
        cleaned = 0
        for pattern in ["*.mp4", "*.mkv", "*.pdf", "*.jpg", "*.m4a", "*.webm", "*.mp3"]:
            for f in _glob.glob(pattern):
                try:
                    if os.path.isfile(f) and (now - os.path.getmtime(f)) > 3600:
                        os.remove(f)
                        cleaned += 1
                except Exception:
                    pass
        for d in ["downloads", "temp_zip_*"]:
            for folder in _glob.glob(d):
                try:
                    if os.path.isdir(folder) and (now - os.path.getmtime(folder)) > 3600:
                        _shutil.rmtree(folder, ignore_errors=True)
                        cleaned += 1
                except Exception:
                    pass
        if cleaned:
            print(f"🧹 Auto-cleanup: removed {cleaned} stale temp files")

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command(["status", "ping"]) & filters.private)
async def status_command(client: Client, m: Message):
    import psutil, platform
    cpu    = psutil.cpu_percent(interval=0.5)
    ram    = psutil.virtual_memory()
    disk   = psutil.disk_usage("/")
    uptime = time.time() - psutil.boot_time()
    h = int(uptime // 3600); mn = int((uptime % 3600) // 60)

    # Disk usage of downloads folder
    dl_size = sum(
        os.path.getsize(f) for f in _glob.glob("downloads/**/*", recursive=True)
        if os.path.isfile(f)
    ) if os.path.exists("downloads") else 0

    text = (
        f"⚡ **Bot Status** ⚡\n\n"
        f"🖥️ **CPU** : `{cpu:.1f}%`\n"
        f"🧠 **RAM** : `{ram.percent:.1f}%` ({ram.used // 1024**2} MB / {ram.total // 1024**2} MB)\n"
        f"💾 **Disk** : `{disk.percent:.1f}%` free `{disk.free // 1024**3} GB`\n"
        f"📂 **Temp** : `{dl_size // 1024**2} MB` in downloads/\n"
        f"⏱️ **Uptime** : `{h}h {mn}m`\n"
        f"🔄 **Processing** : `{'Yes 🔴' if globals.is_processing() else 'No 🟢'}`\n"
    )
    await m.reply_text(text)

# .....,.....,.......,...,.......,....., .....,.....,.......,...,.......,.....,
@bot.on_message(filters.command("clean") & filters.private)
async def clean_command(client: Client, m: Message):
    if not db.is_admin(m.chat.id):
        await m.reply_text("❌ Admin only command.")
        return
    msg = await m.reply_text("🧹 Cleaning temp files...")
    cleaned = 0
    for pattern in ["*.mp4", "*.mkv", "*.pdf", "*.jpg", "*.m4a", "*.webm", "*.mp3"]:
        for f in _glob.glob(pattern):
            try:
                os.remove(f); cleaned += 1
            except Exception:
                pass
    for folder in _glob.glob("downloads") + _glob.glob("origin_tmp") + _glob.glob("temp_zip_*"):
        try:
            _shutil.rmtree(folder, ignore_errors=True); cleaned += 1
        except Exception:
            pass
    await msg.edit(f"✅ Cleaned **{cleaned}** temp files!")


def reset_and_set_commands():
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/setMyCommands"
        requests.post(url, json={"commands": []}, timeout=10)
        commands = [
            {"command": "start",       "description": "✅ Check Alive the Bot"},
            {"command": "origin",      "description": "🎓 Origin / Graphy Batch Manager"},
            {"command": "ologin",      "description": "🔐 Login to Origin / Graphy"},
            {"command": "odebug",      "description": "🔍 Origin API Diagnostics"},
            {"command": "stop",        "description": "🚫 Stop the ongoing process"},
            {"command": "id",          "description": "🆔 Get Your ID"},
            {"command": "info",        "description": "ℹ️ Check Your Information"},
            {"command": "plan",        "description": "📋 Check Your Plan"},
            {"command": "status",      "description": "⚡ Bot Health & Disk Status"},
            {"command": "clean",       "description": "🧹 Clean Temp Files (Admin)"},
            {"command": "y2t",         "description": "🔪 YouTube → .txt Converter"},
            {"command": "ytm",         "description": "🎶 YouTube → .mp3 downloader"},
            {"command": "t2t",         "description": "📟 Text → .txt Generator"},
            {"command": "t2h",         "description": "🌐 .txt → .html Converter"},
            {"command": "cookies",     "description": "🍪 Upload YT Cookies"},
            {"command": "getcookies",  "description": "🔍 Get Current YT Cookies"},
            {"command": "logs",        "description": "🖨️ View Bot Activity"},
            {"command": "add",         "description": "▶️ Add Authorisation"},
            {"command": "remove",      "description": "⏸️ Remove Authorisation"},
            {"command": "users",       "description": "👥 All Premium Users"},
            {"command": "broadcast",   "description": "📢 Broadcast to All Users"},
            {"command": "broadusers",  "description": "👁️ All Broadcasting Users"},
            {"command": "reset",       "description": "✅ Reset the Bot"},
        ]
        requests.post(url, json={"commands": commands}, timeout=10)
    except Exception as e:
        print(f"[STARTUP] setMyCommands warning: {e}", flush=True)


def notify_owner():
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        data = {
            "chat_id": OWNER,
            "text": "🚀 𝐁𝐨𝐭 𝐑𝐞𝐬𝐭𝐚𝐫𝐭𝐞𝐝 𝐒𝐮𝐜𝐜𝐞𝐬𝐬𝐟𝐮𝐥𝐥𝐲 ✅\n⚡ Upgraded Engine v2.0 Active"
        }
        requests.post(url, data=data, timeout=10)
    except Exception as e:
        print(f"[STARTUP] notify_owner warning: {e}", flush=True)


import traceback as _traceback
import logging as _logging

def _handle_unhandled_exception(exc_type, exc_value, exc_tb):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        return
    _logging.critical("Unhandled exception caused crash:", exc_info=(exc_type, exc_value, exc_tb))

sys.excepthook = _handle_unhandled_exception


async def _run_forever():
    """Start Pyrogram/Pyrofork client cleanly, launch background tasks, and keep alive."""
    from pyrogram import idle

    if not getattr(bot, "is_connected", False):
        await bot.start()

    asyncio.create_task(_auto_cleanup())
    try:
        origin_handler.start_origin_auto(bot)
    except Exception as _e:
        print(f"⚠️ Origin auto-mode resume failed: {_e}", flush=True)

    # Confirm pyrogram is actually connected by querying Telegram via MTProto
    try:
        me = await bot.get_me()
        print(f"✅ @{me.username} (id={me.id}) is LIVE and listening!", flush=True)
        _logging.info(f"[STARTUP] Pyrogram connected as @{me.username} (id={me.id})")
        # Write live status to a file so the flask health page can show it
        try:
            with open("/app/bot_status.json", "w") as _sf:
                json.dump({
                    "connected": True,
                    "username": me.username,
                    "id": me.id,
                    "name": me.first_name,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                }, _sf)
        except Exception:
            pass
        # This message ONLY arrives if MTProto is truly working
        for _admin in {OWNER, OWNER_ID, *ADMINS}:
            try:
                await bot.send_message(
                    _admin,
                    f"✅ @{me.username} is LIVE and listening!\nSend /start or /origin to test."
                )
                break
            except Exception as e:
                _logging.warning(f"[STARTUP] Could not message {_admin}: {e}")
    except Exception as e:
        print(f"❌ [STARTUP] get_me() failed: {e}", flush=True)
        _logging.critical(f"[STARTUP] get_me() failed — pyrogram NOT connected: {e}")
        try:
            with open("/app/bot_status.json", "w") as _sf:
                json.dump({"connected": False, "error": str(e),
                           "time": time.strftime("%Y-%m-%d %H:%M:%S")}, _sf)
        except Exception:
            pass

    try:
        await idle()
    finally:
        print("🛑 Stopping bot...", flush=True)
        try:
            # stop() can hang on running downloads/background tasks — cap it
            await asyncio.wait_for(bot.stop(), timeout=5)
        except Exception:
            pass
        print("👋 Bot stopped.", flush=True)
        os._exit(0)


if __name__ == "__main__":
    # Remove stale session file to prevent conflicts on restart
    for _sf in ["bot.session", "bot.session-journal"]:
        try:
            if os.path.exists(_sf):
                os.remove(_sf)
        except Exception:
            pass

    # Delete webhook so MTProto long-polling can receive updates (keep pending)
    try:
        requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/deleteWebhook",
            data={"drop_pending_updates": "false"},
            timeout=10,
        )
    except Exception as e:
        print(f"[STARTUP] Webhook delete failed: {e}")

    reset_and_set_commands()
    notify_owner()
    try:
        bot.run(_run_forever())
    except KeyboardInterrupt:
        pass
    finally:
        os._exit(0)
