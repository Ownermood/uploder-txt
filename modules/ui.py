"""Small UI helpers shared by the menus and the TXT upload flow.

- render():  edit a menu message whether it is a photo (caption) or plain text.
- wait_input(): wait for the user's next text message OR a button press on one
  message, with a timeout. Used so every "send me X" screen has a working
  Back/Cancel button and never waits forever.
"""
import asyncio

from pyrogram.enums import ListenerTypes
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

LINE = "━━━━━━━━━━━━━━━━━━"


def btn(text, data):
    return InlineKeyboardButton(text, callback_data=data)


def rows(*buttons, per_row=2):
    """Lay buttons out two per row (None entries are skipped)."""
    flat = [b for b in buttons if b is not None]
    return [flat[i:i + per_row] for i in range(0, len(flat), per_row)]


def kb(*buttons, per_row=2, footer=None):
    layout = rows(*buttons, per_row=per_row)
    if footer:
        layout.append(footer if isinstance(footer, list) else [footer])
    return InlineKeyboardMarkup(layout)


async def render(message, text, keyboard=None):
    """Edit a message in place. Photos get their caption edited (fast, no
    re-upload); text messages get their text edited."""
    try:
        if getattr(message, "photo", None) or getattr(message, "video", None) or getattr(message, "document", None):
            return await message.edit_caption(text, reply_markup=keyboard)
        return await message.edit_text(text, reply_markup=keyboard, disable_web_page_preview=True)
    except MessageNotModified:
        return message


async def answer(callback_query, text=None, alert=False):
    try:
        await callback_query.answer(text, show_alert=alert)
    except Exception:
        pass


async def wait_input(client, message, user_id, timeout=90, keep=False):
    """Wait for the user's next text message in this chat, or a button press on
    `message`. Returns ("text", Message), ("button", CallbackQuery) or
    ("timeout", None). The user's text message is deleted to keep the chat clean."""
    chat_id = message.chat.id
    t_msg = asyncio.ensure_future(client.listen(chat_id=chat_id, user_id=user_id, timeout=timeout))
    t_btn = asyncio.ensure_future(client.listen(
        listener_type=ListenerTypes.CALLBACK_QUERY,
        chat_id=chat_id, user_id=user_id, message_id=message.id, timeout=timeout,
    ))
    try:
        done, pending = await asyncio.wait({t_msg, t_btn}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in (t_msg, t_btn):
            if not t.done():
                t.cancel()
    for t in done:
        try:
            result = t.result()
        except (asyncio.TimeoutError, asyncio.CancelledError):
            continue
        except Exception:
            continue
        if result is None:
            continue
        if t is t_btn:
            await answer(result)
            return "button", result
        if not keep:  # keep=True: the caller still needs the message (e.g. to download a photo)
            try:
                await result.delete()
            except Exception:
                pass
        return "text", result
    return "timeout", None


async def wait_button(client, message, user_id, timeout=120):
    """Wait for a button press on `message` by `user_id`. Returns the
    CallbackQuery or None on timeout."""
    try:
        cq = await client.listen(
            listener_type=ListenerTypes.CALLBACK_QUERY,
            chat_id=message.chat.id, user_id=user_id, message_id=message.id, timeout=timeout,
        )
    except asyncio.TimeoutError:
        return None
    if cq is not None:
        await answer(cq)
    return cq
