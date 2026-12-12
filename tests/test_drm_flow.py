"""Runs drm_handler() end to end with a fake bot, fake downloads and fake uploads:
a TXT file through the real setup card, and a single link through the quality picker.
Telegram, yt-dlp and the network are never touched.

Standard library only:  python -m unittest discover -s tests -v
"""
import asyncio
import os
import shutil
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EV = []


def _mod(name, **kw):
    m = types.ModuleType(name)
    m.__dict__.update(kw)
    sys.modules[name] = m
    return m


class _FloodWait(Exception):
    def __init__(self, value=1):
        self.value = value


class _AppxInfo:
    link_type = url = pdf_enc_key = uhs_version = xor_key = None
    needs_referer = False


class _Resp:
    def __init__(self, url):
        self.url, self.status_code = url, 404

    def json(self):
        raise ValueError("not json")


async def _dl_video(url, cmd, name, check_duration=True):
    EV.append(("dl_start", os.path.basename(name)))
    await asyncio.sleep(0.02)
    fn = f"{name}.mp4"
    open(fn, "w").write("v")
    EV.append(("download", os.path.basename(name)))
    return fn


async def _dl_file(url, dest, headers=None):
    EV.append(("dl_start", os.path.basename(dest)))
    await asyncio.sleep(0.02)
    open(dest, "w").write("p")
    EV.append(("download", os.path.basename(dest)))
    return dest


async def _send_vid(bot, m, cc, filename, wm, thumb, name, prog, ch, message_thread_id=None):
    assert os.path.isfile(filename), filename
    EV.append(("upload", os.path.basename(filename), ch, message_thread_id))
    await asyncio.sleep(0.1)
    EV.append(("up_end", os.path.basename(filename)))
    os.remove(filename)


async def _send_doc(bot, chat_id, document, caption, message_thread_id, **kw):
    assert os.path.isfile(document), document
    EV.append(("upload", os.path.basename(document), chat_id, message_thread_id))
    await asyncio.sleep(0.1)
    EV.append(("up_end", os.path.basename(document)))


async def _topic(db, user, chat_id, name):
    return {"Legal Reasoning - Law of Crime": 11, "Legal Reasoning - Law of Tort": 12}.get(name)


def _install_stubs():
    _mod("pyrogram", Client=object, filters=types.SimpleNamespace())
    _mod("pyrogram.enums", ParseMode=types.SimpleNamespace(HTML="html"))
    _mod("pyrogram.types", Message=object, InlineKeyboardButton=lambda *a, **k: (a, k),
         InlineKeyboardMarkup=lambda *a, **k: (a, k))
    _mod("pyrogram.errors", FloodWait=_FloodWait)
    for n in ("tgcrypto", "cloudscraper", "compat", "cw_helper"):
        _mod(n)
    _mod("custom_cipher", B64Cipher=object, Secret=object)
    _mod("cp_encn", decrypt_cp_encn_video=lambda *a: None)
    _mod("aiohttp", ClientSession=object)
    _mod("requests", get=lambda u, *a, **k: _Resp(u))
    _mod("vars", OWNER=1, CREDIT="CLAT OWNER", CREDIT_LINK="https://t.me/x", api_url="", api_token="", BOT_TOKEN="x")
    _mod("appx_al", classify_appx_link=lambda u: _AppxInfo(), get_ytdlp_appx_header_args=lambda: "",
         is_node_link=lambda u: False, resolve_isp_link=None, resolve_node_link=None, decrypt_xor=None,
         download_xor_pdf=None, download_cloudflare_pdf=None, zip_to_video=None)
    _mod("db", db=types.SimpleNamespace(is_admin=lambda x: True, is_user_authorized=lambda *a: True))
    _mod("saini", download_video=_dl_video, direct_download_file=_dl_file, send_vid=_send_vid)
    _mod("topic_handler", get_or_create_forum_topic=_topic, send_document_with_fallback=_send_doc,
         send_photo_with_fallback=None)

    async def wait_button(bot, msg, user_id, timeout=60):
        text = str(getattr(msg, "text", ""))
        return types.SimpleNamespace(data="tq|480" if "quality" in text else "tx|go")

    async def wait_input(*a, **k):
        return None, None
    _mod("ui", wait_button=wait_button, wait_input=wait_input)


class _Msg:
    n = 100

    def __init__(self, chat_id, text=""):
        _Msg.n += 1
        self.id, self.chat, self.text = _Msg.n, types.SimpleNamespace(id=chat_id), text

    async def delete(self, *a):
        pass

    async def edit_text(self, text, **k):
        self.text = text

    async def edit(self, text, **k):
        self.text = text

    async def pin(self, **k):
        pass

    async def reply_text(self, text, **k):
        EV.append(("reply", text[:80]))
        return _Msg(self.chat.id, text)


class _Bot:
    def __init__(self, kind):
        self.kind = kind

    async def send_message(self, chat_id, text, **k):
        if chat_id == 5:  # the user's own DM with the bot
            EV.append(("dm", text))
        elif "📂" in text:
            EV.append(("header", text))
        return _Msg(chat_id, text)

    async def get_me(self):
        return types.SimpleNamespace(username="b")

    async def get_chat(self, cid):
        return types.SimpleNamespace(id=cid, type=types.SimpleNamespace(name=self.kind), username=None)

    async def pin_chat_message(self, *a):
        pass

    async def delete_messages(self, *a):
        pass

    async def send_document(self, *a, **k):
        pass

    async def get_messages(self, *a):
        return None


TXT = ("(Legal Reasoning)(Law of Crime > 13-10-2026 Judgement Reading):https://cdn.example/v1/hls.m3u8?s=1\n"
       "(Legal Reasoning)(Law of Tort > LEGAL GK):https://cdn.example/p1.pdf\n"
       "(Legal Reasoning)(Law of Tort > NLSIU PYQ):https://cdn.example/p2.pdf\n"
       "(Legal Reasoning)(Law of Tort > 20-10-2026 Class):https://cdn.example/v2/hls.m3u8?s=2\n")


class DrmFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = dict(sys.modules)
        cls.cwd = os.getcwd()
        cls.work = tempfile.mkdtemp()
        os.chdir(cls.work)
        _install_stubs()
        sys.path.insert(0, os.path.join(ROOT, "modules"))
        sys.modules.pop("drm_handler", None)
        sys.modules.pop("globals", None)
        import drm_handler
        cls.D = drm_handler

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.cwd)
        shutil.rmtree(cls.work, ignore_errors=True)
        sys.path.remove(os.path.join(ROOT, "modules"))
        for k in list(sys.modules):
            if k not in cls.saved:
                del sys.modules[k]
        sys.modules.update(cls.saved)

    def setUp(self):
        EV.clear()

    def run_txt(self, kind, channel=-1001):
        work = self.work

        class UserMsg(_Msg):
            def __init__(self):
                super().__init__(5)
                self.document = types.SimpleNamespace(file_name="OG Batch.txt")
                self.text = None
                self.from_user = types.SimpleNamespace(id=5)

            async def download(self):
                p = os.path.join(work, "OG Batch.txt")
                open(p, "w").write(TXT)
                return p

        real_card = self.D.txt_setup_card

        async def card(bot, m, total, name, counts):  # the real card, with the target chat and Topic On set
            st = await real_card(bot, m, total, name, counts)
            st.update(channel=channel, topic=True)
            return st
        self.D.txt_setup_card = card
        try:
            asyncio.run(self.D.drm_handler(_Bot(kind), UserMsg()))
        finally:
            self.D.txt_setup_card = real_card
        return [e for e in EV if e[0] == "upload"]

    def test_txt_to_forum_group_uses_topics_and_clean_names(self):
        ups = self.run_txt("FORUM")
        self.assertEqual([u[1] for u in ups], ["13-10-2026 Judgement Reading.mp4", "LEGAL GK.pdf", "NLSIU PYQ.pdf", "20-10-2026 Class.mp4"])
        self.assertEqual([u[3] for u in ups], [11, 12, 12, 12])
        self.assertFalse([e for e in EV if e[0] == "header"])

    def test_txt_to_plain_group_uses_headers(self):
        ups = self.run_txt("SUPERGROUP")
        self.assertEqual(len(ups), 4)
        self.assertEqual([e[1] for e in EV if e[0] == "header"],
                         ["<b>📂 Legal Reasoning - Law of Crime</b>", "<b>📂 Legal Reasoning - Law of Tort</b>"])

    def test_dm_messages_are_short_cards(self):
        self.run_txt("SUPERGROUP")
        dms = [e[1] for e in EV if e[0] == "dm"]
        self.assertTrue(dms[0].startswith("<b>🚀 Batch started: 4 files</b>"), dms[0])
        self.assertTrue(dms[-1].startswith("<b>✅ Batch done: 4 of 4</b>"), dms[-1])
        self.assertIn("❌ 0 failed", dms[-1])
        cards = [e[1] for e in EV if e[0] == "reply" and "Downloading" in e[1]]
        self.assertTrue(cards and cards[0].startswith("<b>⬇️ Downloading 1 of 4</b>"), cards)
        for text in dms + [e[1] for e in EV if e[0] == "reply"]:
            for gone in ("Api Link", "Bot Made By", "𝐂𝐫𝐞𝐝𝐢𝐭", "Original Link"):
                self.assertNotIn(gone, text)

    def test_uploads_stay_in_order_while_next_file_downloads(self):
        self.run_txt("SUPERGROUP")
        names = [e[1] for e in EV if e[0] == "upload"]
        self.assertEqual(names, [e[1] for e in EV if e[0] == "up_end"])  # finished in the same order
        busy = 0
        for e in EV:
            busy += e[0] == "upload"
            busy -= e[0] == "up_end"
            self.assertLessEqual(busy, 1)  # one upload at a time
        # same topic: the next PDF downloaded while the one before was still uploading
        self.assertLess(EV.index(("dl_start", "NLSIU PYQ.pdf")), EV.index(("up_end", "LEGAL GK.pdf")))
        # the Law of Tort header came after the Law of Crime file finished uploading
        hdr = [k for k, e in enumerate(EV) if e[0] == "header" and "Tort" in e[1]][0]
        self.assertGreater(hdr, EV.index(("up_end", "13-10-2026 Judgement Reading.mp4")))
        left = os.path.join(self.work, "downloads", "_up")
        self.assertEqual(os.listdir(left) if os.path.isdir(left) else [], [])

    def test_single_link_goes_through_quality_picker(self):
        class LinkMsg(_Msg):
            def __init__(self):
                super().__init__(5, "https://cdn.example/v9/hls.m3u8?s=9")
                self.document = None
                self.from_user = types.SimpleNamespace(id=5)
        asyncio.run(self.D.drm_handler(_Bot("PRIVATE"), LinkMsg()))
        self.assertEqual(len([e for e in EV if e[0] == "upload"]), 1, EV)


if __name__ == "__main__":
    unittest.main()
