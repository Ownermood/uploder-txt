"""Settings and Features menus.

One Settings card shows every current value; each button opens one short step
and comes straight back to the card. Every "send me X" step has a Back button
and a time limit, so nothing waits forever or swallows the next message.

Old callback names (setttings, quality_720, cp_token_command, ...) are kept so
buttons on old messages still work.
"""
import os

from pyrogram import filters
from pyrogram.handlers import CallbackQueryHandler

import globals
import ui
from ui import LINE, btn, kb
from vars import CREDIT, CREDIT_LINK

QUALITY_RES = {"144": "256x144", "240": "426x240", "360": "640x360",
               "480": "854x480", "720": "1280x720", "1080": "1920x1080"}

BACK_SETTINGS = btn("⬅️ Back", "setttings")


def _on(value):
    return "On" if value else "Off"


def _short(text, n=28):
    text = str(text or "")
    return text if len(text) <= n else text[: n - 1] + "…"


def _caption_name():
    return {"/cc0": "Index", "/cc1": "Style 1", "/cc2": "Style 2"}.get(globals.caption, "Style 3")


CUSTOM_THUMB = os.path.abspath(os.path.join("settings_media", "custom_thumb.jpg"))


def _thumb_name():
    t = globals.thumb or "/d"
    if t == "/d":
        return "Auto (from video)"
    if t.startswith(("http://", "https://")) or t == CUSTOM_THUMB:
        return "Custom image"
    return "Send as file"


def _is_image_msg(msg):
    if getattr(msg, "photo", None):
        return True
    doc = getattr(msg, "document", None)
    return bool(doc and (getattr(doc, "mime_type", "") or "").startswith("image/"))


async def _save_thumb_photo(client, msg):
    """Download a sent photo (or image file) as the custom thumbnail. Returns the path or None."""
    os.makedirs(os.path.dirname(CUSTOM_THUMB), exist_ok=True)
    try:
        path = await client.download_media(msg, file_name=CUSTOM_THUMB)
    except Exception as e:
        print(f"Thumbnail photo download failed: {e}")
        return None
    return path if path and os.path.isfile(path) else None


def _token_state(value, unset):
    return "✓" if value and value not in (unset, "/d") else "✗"


def settings_text():
    return (
        f"<b>⚙️ Settings</b>\n{LINE}\n"
        f"🎞 <b>Quality:</b> {globals.quality}\n"
        f"📝 <b>Caption:</b> {_caption_name()}\n"
        f"🖋 <b>File name end:</b> {_short(globals.endfilename) if globals.endfilename != '/d' else 'Off'}\n"
        f"🌅 <b>Thumbnail:</b> {_thumb_name()}\n"
        f"💧 <b>Watermark:</b> {_short(globals.vidwatermark) if globals.vidwatermark != '/d' else 'Off'}\n"
        f"✍️ <b>Credit:</b> {_short(globals.CR)}\n"
        f"🏷 <b>Topic in caption:</b> {_on(globals.topic == '/yes')}\n"
        f"🔑 <b>Tokens:</b> CP {_token_state(globals.cptoken, 'cptoken')} • "
        f"PW {_token_state(globals.pwtoken, 'pwtoken')} • CW {_token_state(globals.cwtoken, '')}\n"
        f"{LINE}\n<i>These settings apply to every upload.</i>"
    )


def settings_keyboard():
    return kb(
        btn("🎞 Quality", "quality_command"), btn("📝 Caption", "caption_style_command"),
        btn("🖋 File name", "file_name_command"), btn("🌅 Thumbnail", "thummbnail_command"),
        btn("💧 Watermark", "video_watermark_command"), btn("✍️ Credit", "add_credit_command"),
        btn(f"🏷 Topic: {_on(globals.topic == '/yes')}", "topic_command"), btn("🔑 Tokens", "set_token_command"),
        btn("♻️ Reset", "resset_command"), btn("⬅️ Home", "back_to_main_menu"),
    )


async def show_settings(cq, toast=None):
    await ui.render(cq.message, settings_text(), settings_keyboard())
    await ui.answer(cq, toast)


async def ask(client, cq, prompt):
    """Show a prompt with a Back button and wait for one text message.
    Returns the text, or None if the user pressed Back or took too long."""
    await ui.render(cq.message, prompt, kb(BACK_SETTINGS))
    await ui.answer(cq)
    kind, got = await ui.wait_input(client, cq.message, cq.from_user.id, timeout=90)
    if kind != "text" or not got or not (got.text or "").strip():
        return None
    return got.text.strip()


# ── Pages ────────────────────────────────────────────────────────────────────
async def settings_home(client, cq):
    await show_settings(cq)


async def quality_page(client, cq):
    cur = globals.raw_text2
    buttons = [btn(f"{q}p" + (" ✓" if q == cur else ""), f"quality_{q}") for q in QUALITY_RES]
    await ui.render(cq.message, f"<b>🎞 Video quality</b>\n{LINE}\nTap one. Now: <b>{globals.quality}</b>",
                    kb(*buttons, footer=BACK_SETTINGS))
    await ui.answer(cq)


async def quality_set(client, cq):
    q = cq.data.split("_", 1)[1]
    if q in QUALITY_RES:
        globals.raw_text2 = q
        globals.quality = f"{q}p"
        globals.res = QUALITY_RES[q]
    await show_settings(cq, f"✅ Quality {globals.quality}")


async def caption_page(client, cq):
    text = (
        f"<b>📝 Caption style</b>\n{LINE}\n"
        "<b>Index</b> (default)\n<blockquote>Index: 001\nTitle: …\nTopic: …\nBatch: …\nExtracted By: ➥ 🌷 Credit 🌷 (link)</blockquote>\n"
        "<b>Style 1</b>\n<blockquote>🎥 VIDEO ID: 001\nTitle [480p].mkv\nBatch • Extracted by</blockquote>\n"
        "<b>Style 2</b>\n<blockquote>——— ✦ 001 ✦ ———\n🎞 Title • Resolution • Course</blockquote>\n"
        "<b>Style 3</b>\n<blockquote>001. Title [480p].mkv</blockquote>"
    )
    cur = _caption_name()
    await ui.render(cq.message, text, kb(
        *[btn(f"{n}" + (" ✓" if n == cur else ""), f"cap|{v}") for n, v in
          (("Index", "/cc0"), ("Style 1", "/cc1"), ("Style 2", "/cc2"), ("Style 3", "/cc3"))],
        BACK_SETTINGS,
    ))
    await ui.answer(cq)


async def caption_set(client, cq):
    globals.caption = cq.data.split("|", 1)[1]
    await show_settings(cq, f"✅ Caption {_caption_name()}")


async def file_name_page(client, cq):
    text = await ask(client, cq, f"<b>🖋 File name end</b>\n{LINE}\nSend text to add at the end of every file name.\nSend <code>/d</code> to turn it off.")
    if text is not None:
        globals.endfilename = "/d" if text.lower() == "/d" else text[:40]
    await show_settings(cq, "✅ Saved" if text is not None else None)


async def thumb_page(client, cq):
    await ui.render(cq.message, (
        f"<b>🌅 Thumbnail</b>\n{LINE}\n"
        f"Now: <b>{_thumb_name()}</b>\n\n"
        "<b>Auto</b> — taken from the video\n<b>Your image</b> — send a photo or an image link\n<b>Send as file</b> — upload videos as documents"
    ), kb(btn("🖼 Auto", "th|auto"), btn("🔗 Your image", "th|url"), btn("📄 Send as file", "th|file"), BACK_SETTINGS))
    await ui.answer(cq)


async def thumb_set(client, cq):
    choice = cq.data.split("|", 1)[1]
    if choice == "auto":
        globals.thumb = "/d"
    elif choice == "file":
        globals.thumb = "No"
    elif choice == "url":
        await ui.render(cq.message, f"<b>🖼 Send your thumbnail</b>\n{LINE}\nSend a photo, or an image link (http:// or https://)",
                        kb(BACK_SETTINGS))
        await ui.answer(cq)
        kind, got = await ui.wait_input(client, cq.message, cq.from_user.id, timeout=90, keep=True)
        if kind != "text" or not got:
            return await show_settings(cq)
        if _is_image_msg(got):
            path = await _save_thumb_photo(client, got)
            try:
                await got.delete()
            except Exception:
                pass
            if not path:
                return await show_settings(cq, "⚠️ Could not save that photo, try again")
            globals.thumb = path
        else:
            text = (got.text or "").strip()
            try:
                await got.delete()
            except Exception:
                pass
            if text.startswith(("http://", "https://")):
                globals.thumb = text
            else:
                return await show_settings(cq, "⚠️ Send a photo or an image link")
    await show_settings(cq, f"✅ Thumbnail: {_thumb_name()}")


async def watermark_page(client, cq):
    text = await ask(client, cq, f"<b>💧 Video watermark</b>\n{LINE}\nSend the watermark text.\nSend <code>/d</code> to turn it off.")
    if text is not None:
        globals.vidwatermark = "/d" if text.lower() == "/d" else text[:60]
    await show_settings(cq, "✅ Saved" if text is not None else None)


async def credit_page(client, cq):
    text = await ask(client, cq, (
        f"<b>✍️ Credit</b>\n{LINE}\nNow: {globals.CR} ({globals.CR_LINK})\n\n"
        "Send <code>Name*@username</code> or just <code>Name</code>.\nSend <code>/d</code> for default."
    ))
    if text is not None:
        if text.lower() == "/d":
            globals.CR, globals.CR_LINK = f"{CREDIT}", f"{CREDIT_LINK}"
        elif "*" in text:
            name, user = (p.strip() for p in text.split("*", 1))
            if user.startswith("@"):
                link = f"https://t.me/{user[1:]}"
            elif user.startswith(("http://", "https://")):
                link = user
            else:
                link = f"https://t.me/{user}"
            globals.CR, globals.CR_LINK = name or globals.CR, link
        else:
            globals.CR = text
    await show_settings(cq, "✅ Saved" if text is not None else None)


async def topic_toggle(client, cq):
    globals.topic = "/d" if globals.topic == "/yes" else "/yes"
    await show_settings(cq, f"✅ Topic in caption {_on(globals.topic == '/yes')}")


async def tokens_page(client, cq):
    await ui.render(cq.message, (
        f"<b>🔑 Tokens</b>\n{LINE}\n"
        f"Classplus: {_token_state(globals.cptoken, 'cptoken')}\n"
        f"Physics Wallah: {_token_state(globals.pwtoken, 'pwtoken')}\n"
        f"Careerwill: {_token_state(globals.cwtoken, '')}\n\nTap one to set or clear it."
    ), kb(btn("Classplus", "cp_token_command"), btn("Physics Wallah", "pw_token_command"),
          btn("Careerwill", "cw_token_command"), BACK_SETTINGS))
    await ui.answer(cq)


def _token_handler(attr, label, unset, default_fn=None):
    async def handler(client, cq):
        text = await ask(client, cq, f"<b>🔑 {label} token</b>\n{LINE}\nSend the token.\nSend <code>/d</code> to clear it.")
        if text is not None:
            if text.lower() == "/d":
                setattr(globals, attr, default_fn() if default_fn else unset)
            else:
                setattr(globals, attr, text)
        await show_settings(cq, f"✅ {label} token saved" if text is not None else None)
    return handler


async def reset_page(client, cq):
    await ui.render(cq.message, f"<b>♻️ Reset all settings to default?</b>\n{LINE}\nQuality, caption, thumbnail, watermark, credit, topic and tokens go back to default.",
                    kb(btn("✅ Yes, reset", "rst|yes"), BACK_SETTINGS))
    await ui.answer(cq)


async def reset_do(client, cq):
    globals.caption = '/cc0'
    globals.endfilename = '/d'
    globals.thumb = '/d'
    globals.CR = f"{CREDIT}"
    globals.CR_LINK = f"{CREDIT_LINK}"
    globals.cwtoken = os.getenv("CW_TOKEN_DEFAULT", "")
    globals.cptoken = "cptoken"
    globals.pwtoken = "pwtoken"
    globals.vidwatermark = '/d'
    globals.raw_text2 = '480'
    globals.quality = '480p'
    globals.res = '854x480'
    globals.topic = '/yes'
    await show_settings(cq, "✅ Settings reset")


# ── Features (one page) ──────────────────────────────────────────────────────
FEATURES_TEXT = (
    f"<b>💎 Features</b>\n{LINE}\n"
    "📄 <b>TXT upload</b> — send a .txt, tap ✅ Start\n"
    "🔗 <b>Single link</b> — send any link, pick quality\n"
    "📂 <b>Topic wise</b> — each topic in its own group topic\n"
    "📌 <b>Auto pin</b> — batch name pinned in your channel\n"
    "💧 <b>Watermark</b> — your text on every video\n"
    "🖋 <b>File name / Caption / Credit</b> — in ⚙️ Settings\n"
    "🎥 <b>YouTube</b> — /y2t (to .txt), /ytm (to .mp3)\n"
    "🌐 <b>HTML</b> — /t2h turns a .txt into a web page\n"
    "📝 <b>Text to .txt</b> — /t2t\n"
    "🛑 <b>Stop</b> — /stop ends your running task\n"
    "📢 <b>Broadcast</b> — /broadcast (owner)\n"
    "🖨 <b>Logs</b> — /logs (admin)"
)


async def features_page(client, cq):
    await ui.render(cq.message, FEATURES_TEXT, kb(btn("⚙️ Settings", "setttings"), btn("⬅️ Home", "back_to_main_menu")))
    await ui.answer(cq)


def register(bot):
    """Register all menu handlers. Anchored patterns so one callback can't
    trigger two handlers (old 'watermark_command' also matched 'video_watermark_command')."""
    routes = [
        (r"^setttings$", settings_home),
        (r"^quality_command$", quality_page),
        (r"^quality_(144|240|360|480|720|1080)$", quality_set),
        (r"^caption_style_command$", caption_page),
        (r"^cap\|/cc[0123]$", caption_set),
        (r"^file_name_command$", file_name_page),
        (r"^(thummbnail_command|viideo_thumbnail_command|pddf_thumbnail_command)$", thumb_page),
        (r"^th\|(auto|url|file)$", thumb_set),
        (r"^(video_watermark_command|wattermark_command|pdf_watermark_command)$", watermark_page),
        (r"^add_credit_command$", credit_page),
        (r"^topic_command$", topic_toggle),
        (r"^set_token_command$", tokens_page),
        (r"^cp_token_command$", _token_handler("cptoken", "Classplus", "cptoken")),
        (r"^pw_token_command$", _token_handler("pwtoken", "Physics Wallah", "pwtoken")),
        (r"^cw_token_command$", _token_handler("cwtoken", "Careerwill", "", lambda: os.getenv("CW_TOKEN_DEFAULT", ""))),
        (r"^resset_command$", reset_page),
        (r"^rst\|yes$", reset_do),
        (r"^(feat_command|pin_command|watermark_command|reset_command|logs_command|custom_command|"
         r"titlle_command|broadcast_command|txt_maker_command|yt_command|html_command)$", features_page),
    ]
    for pattern, func in routes:
        bot.add_handler(CallbackQueryHandler(func, filters.regex(pattern)))
