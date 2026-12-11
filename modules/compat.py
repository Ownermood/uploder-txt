"""Pyrofork compatibility layer.

The code base was written for pyrogram 2.0 + pyromod, where
``client.listen(chat_id, timeout=..)`` takes chat_id first and a timeout
raises ``asyncio.TimeoutError``. Pyrofork ships its own listener whose first
positional argument is ``filters`` and which raises ``ListenerTimeout``.
Importing this module once patches Client so both call styles keep working.
"""
import asyncio
import functools

from pyrogram import Client, filters as _filters_mod
from pyrogram.errors import ListenerTimeout

if not getattr(Client, "_compat_patched", False):
    _orig_listen = Client.listen
    _orig_ask = Client.ask

    @functools.wraps(_orig_listen)
    async def listen(self, *args, **kwargs):
        # old style: listen(chat_id, [filters], ...)
        if args and not isinstance(args[0], _filters_mod.Filter) and args[0] is not None:
            kwargs.setdefault("chat_id", args[0])
            args = args[1:]
            if args and isinstance(args[0], _filters_mod.Filter):
                kwargs.setdefault("filters", args[0])
                args = args[1:]
        try:
            return await _orig_listen(self, *args, **kwargs)
        except ListenerTimeout as e:
            raise asyncio.TimeoutError(str(e)) from e

    @functools.wraps(_orig_ask)
    async def ask(self, *args, **kwargs):
        try:
            return await _orig_ask(self, *args, **kwargs)
        except ListenerTimeout as e:
            raise asyncio.TimeoutError(str(e)) from e

    _orig_get_me = Client.get_me

    @functools.wraps(_orig_get_me)
    async def get_me(self):
        # Bot identity never changes while running; Pyrofork fills self.me at
        # start(). Reuse it so handlers don't call getMe on every message
        # (that call is what triggers FloodWait under load).
        me = getattr(self, "me", None)
        if me is not None:
            return me
        return await _orig_get_me(self)

    Client.listen = listen
    Client.ask = ask
    Client.get_me = get_me
    Client._compat_patched = True

listen = Client.listen  # keeps `from compat import listen` style working
