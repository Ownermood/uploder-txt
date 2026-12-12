"""Checks for how TXT lines turn into topics and captions.

Runs with the standard library only:  python -m unittest discover -s tests -v
The helpers are read straight from modules/drm_handler.py, so the bot's
Telegram libraries are not needed here.
"""
import ast
import html
import os
import re
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WANT = {"_dm_bar", "_dm_card", "_dm_started", "_dm_done", "_leading_groups", "_two_level", "_section_title", "_topic_group",
        "_split_topic", "_SMALL_CAPS", "_clat_caption", "_msg_link",
        "_chat_is_forum", "_NAME_DROP", "_file_title", "_pipeline_kind"}


def load_helpers():
    path = os.path.join(ROOT, "modules", "drm_handler.py")
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    code = "\n\n".join(
        ast.get_source_segment(src, n) for n in tree.body
        if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in WANT)
        or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in WANT for t in n.targets)))
    g = types.SimpleNamespace(CR="CLAT OWNER", CR_LINK="https://t.me/CLAT_OWNER")
    ns = {"re": re, "_html": html, "globals": g, "CREDIT": "X", "CREDIT_LINK": "https://t.me/x"}
    exec(code, ns)
    return ns


H = load_helpers()


def raw(line):
    """What the bot keeps before '://' for a TXT line."""
    return line.split("://", 1)[0]


class TopicTests(unittest.TestCase):
    def topic(self, line):
        return H["_topic_group"](raw(line), "N1")

    def split(self, line):
        return H["_split_topic"](raw(line), "N1")

    def test_single_group(self):
        line = "(Videos) AILET Strategy Session:https://x/y.m3u8"
        self.assertEqual(self.split(line), ("Videos", "AILET Strategy Session"))
        self.assertEqual(self.topic(line), "Videos")

    def test_batch_then_topic_then_title(self):
        line = "(Batch)(Topic) My Title:https://x/y.mp4"
        self.assertEqual(self.split(line), ("Topic", "My Title"))

    def test_section_topic_title(self):
        line = "(Legal Reasoning)(Law of Tort > Class 1):https://x/y.mp4"
        self.assertEqual(self.split(line), ("Law of Tort", "Class 1"))
        self.assertEqual(self.topic(line), "Legal Reasoning - Law of Tort")

    def test_section_repeats_topic(self):
        line = "(English Language)(English > Reading 1):https://x/y.mp4"
        self.assertEqual(self.topic(line), "English Language")

    def test_section_then_title(self):
        line = "[General Knowledge](Current Affairs - II - 4-May-2026):http://x/a b.pdf"
        self.assertEqual(self.split(line), ("General Knowledge", "Current Affairs - II - 4-May-2026"))
        self.assertEqual(self.topic(line), "General Knowledge")

    def test_title_with_brackets_inside(self):
        line = "[Logical Reasoning](OLET Logical Reasoning (cr) Evaluate By Sir):https://x/"
        self.assertEqual(self.split(line), ("Logical Reasoning", "OLET Logical Reasoning (cr) Evaluate By Sir"))

    def test_no_bracket(self):
        self.assertEqual(self.split("Plain title:https://x/y.mp4"), ("Untitled", "N1"))

    def test_many_lines_group_by_section(self):
        lines = ["[Legal](Class %d):https://x/%d.pdf" % (i, i) for i in range(5)]
        lines += ["[GK](Class %d):https://x/%d.mp4" % (i, i) for i in range(3)]
        self.assertEqual(sorted({self.topic(l) for l in lines}), ["GK", "Legal"])


class CaptionTests(unittest.TestCase):
    def test_index_caption(self):
        cap = H["_clat_caption"](7, "Session <1>", "Strategy", "**My Batch**")
        self.assertTrue(cap.startswith("<b>Index:</b> 007"))
        self.assertIn("<b>Title:</b> Session &lt;1&gt;", cap)
        self.assertIn("<b>Topic:</b> Strategy", cap)
        self.assertIn("<b>Batch:</b> My Batch", cap)
        self.assertIn('<a href="https://t.me/CLAT_OWNER">', cap)

    def test_untitled_topic_hidden(self):
        self.assertNotIn("Topic", H["_clat_caption"](1, "T", "Untitled", "B"))

    def test_message_links(self):
        self.assertEqual(H["_msg_link"](-1001234567890, None, 7), "https://t.me/c/1234567890/7")
        self.assertEqual(H["_msg_link"](-1001234567890, "MyChannel", 7), "https://t.me/MyChannel/7")
        self.assertIsNone(H["_msg_link"](12345, None, 7))


class LayoutTests(unittest.TestCase):
    def test_files_in_place(self):
        for p in ("modules/main.py", "requirements.txt", "assets/vidwater.ttf", ".env.example"):
            self.assertTrue(os.path.exists(os.path.join(ROOT, p)), p)



class DmCardTests(unittest.TestCase):
    def test_card_is_six_short_lines(self):
        t = H["_dm_card"](1, 46, "13-10-2026 Judgement Reading", "Legal Reasoning - Law of Crime", "480p",
                     "OG Batch Clat27 (Live classes)", 0, 0)
        self.assertEqual(t.split("\n"), [
            "<b>⬇️ Downloading 1 of 46</b>",
            "<blockquote>13-10-2026 Judgement Reading</blockquote>",
            "📂 Legal Reasoning - Law of Crime",
            "🎞 480p · OG Batch Clat27 (Live classes)",
            "",
            "<code>░░░░░░░░░░░░</code> 2%  ·  ✅ 0  ❌ 0",
            "<i>/stop to stop</i>"])

    def test_card_escapes_and_skips_missing_topic(self):
        t = H["_dm_card"](46, 46, "A <b> & B", None, "720p", "X", 44, 2)
        self.assertIn("A &lt;b&gt; &amp; B", t)
        self.assertNotIn("📂", t)
        self.assertIn("████████████</code> 100%  ·  ✅ 44  ❌ 2", t)

    def test_done_message(self):
        self.assertEqual(H["_dm_done"]("OG", 46, 44, 2, 8).split("\n"), [
            "<b>✅ Batch done: 44 of 46</b>", "<blockquote>OG</blockquote>",
            "✅ 44 uploaded  ·  ❌ 2 failed", "📂 8 topics in the channel"])

if __name__ == "__main__":
    unittest.main()


class ForumAndTitleTests(unittest.TestCase):
    def test_forum_from_chat_type(self):
        forum = types.SimpleNamespace(type=types.SimpleNamespace(name="FORUM"))
        group = types.SimpleNamespace(type=types.SimpleNamespace(name="SUPERGROUP"))
        mono = types.SimpleNamespace(type=types.SimpleNamespace(name="MONOFORUM"))
        self.assertTrue(H["_chat_is_forum"](forum))
        self.assertFalse(H["_chat_is_forum"](group))
        self.assertFalse(H["_chat_is_forum"](mono))
        self.assertTrue(H["_chat_is_forum"](types.SimpleNamespace(is_forum=True)))

    def test_file_title_is_title_only(self):
        line = "(Legal Reasoning)(Law of Crime > 13-10-2026 Judgement Reading):https://x/y.m3u8"
        _, title = H["_split_topic"](raw(line), "N1")
        self.assertEqual(H["_file_title"](title), "13-10-2026 Judgement Reading")
        self.assertEqual(H["_file_title"]("Part 1: Intro / Basics"), "Part 1 Intro Basics")


class PipelineKindTests(unittest.TestCase):
    def test_kinds(self):
        k = H["_pipeline_kind"]
        self.assertEqual(k("https://player.vimeo.com/play/x/hls.m3u8?s=1"), "video")
        self.assertEqual(k("https://d2z1.cloudfront.net/a/b_PDF.pdf"), "pdf")
        self.assertIsNone(k("https://drive.google.com/file/d/x"))
        self.assertIsNone(k("https://x/a.jpg"))
        self.assertIsNone(k("https://x/drm/wv/a.mpd"))
        self.assertIsNone(k("https://x/v.m3u8", mpd="https://x/a.mpd", keys_string="--key a:b"))
        self.assertIsNone(k("https://x/v.m3u8", appx_flags=(False, True)))
        self.assertIsNone(k("https://cwmediabkt99.x/a.pdf"))
