"""Thumbnail setting: a sent photo or an image link both work (fake bot, no network)."""
import asyncio
import os
import shutil
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ThumbSettingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = dict(sys.modules)
        cls.cwd = os.getcwd()
        cls.work = tempfile.mkdtemp()
        os.chdir(cls.work)
        pyro = types.ModuleType("pyrogram")
        pyro.filters = types.SimpleNamespace(regex=lambda *a, **k: None)
        handlers = types.ModuleType("pyrogram.handlers")
        handlers.CallbackQueryHandler = lambda *a, **k: None
        ui = types.ModuleType("ui")
        ui.LINE = "—"
        ui.btn = lambda *a, **k: a
        ui.kb = lambda *a, **k: a
        cls.state = {"reply": None, "rendered": []}

        async def render(msg, text, markup=None):
            cls.state["rendered"].append(text)

        async def answer(cq, *a, **k):
            pass

        async def wait_input(client, message, user_id, timeout=90, keep=False):
            cls.state["keep"] = keep
            return "text", cls.state["reply"]
        ui.render, ui.answer, ui.wait_input = render, answer, wait_input
        vars_mod = types.ModuleType("vars")
        vars_mod.CREDIT, vars_mod.CREDIT_LINK, vars_mod.OWNER = "X", "https://t.me/x", 1
        sys.modules.update({"pyrogram": pyro, "pyrogram.handlers": handlers, "ui": ui, "vars": vars_mod})
        sys.path.insert(0, os.path.join(ROOT, "modules"))
        import globals as g  # noqa: E402
        import settings_menu as sm  # noqa: E402
        cls.g, cls.sm = g, sm

        async def show_settings(cq, note=None):
            cls.state["note"] = note
        sm.show_settings = show_settings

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
        self.g.thumb = "/d"
        self.state["note"] = None

    def run_set(self, reply):
        self.state["reply"] = reply
        cq = types.SimpleNamespace(data="th|url", message=object(), from_user=types.SimpleNamespace(id=1))

        class Client:
            async def download_media(self, msg, file_name):
                with open(file_name, "wb") as fh:
                    fh.write(b"\xff\xd8jpeg")
                return file_name
        asyncio.run(self.sm.thumb_set(Client(), cq))

    def msg(self, **kw):
        m = types.SimpleNamespace(**{"photo": None, "document": None, "text": None, "deleted": False, **kw})

        async def delete():
            m.deleted = True
        m.delete = delete
        return m

    def test_prompt_asks_for_photo_or_link(self):
        self.run_set(self.msg(text="hello"))
        self.assertIn("Send a photo, or an image link", self.state["rendered"][-1])

    def test_sent_photo_becomes_thumbnail(self):
        m = self.msg(photo=object())
        self.run_set(m)
        self.assertEqual(self.g.thumb, self.sm.CUSTOM_THUMB)
        self.assertTrue(os.path.isfile(self.g.thumb))
        self.assertTrue(m.deleted and self.state["keep"])
        self.assertEqual(self.sm._thumb_name(), "Custom image")

    def test_image_sent_as_file_works(self):
        self.run_set(self.msg(document=types.SimpleNamespace(mime_type="image/png")))
        self.assertEqual(self.g.thumb, self.sm.CUSTOM_THUMB)

    def test_link_still_works(self):
        self.run_set(self.msg(text="https://example.com/a.jpg"))
        self.assertEqual(self.g.thumb, "https://example.com/a.jpg")

    def test_other_text_is_refused(self):
        self.run_set(self.msg(text="hello"))
        self.assertEqual(self.g.thumb, "/d")
        self.assertEqual(self.state["note"], "⚠️ Send a photo or an image link")


if __name__ == "__main__":
    unittest.main()
