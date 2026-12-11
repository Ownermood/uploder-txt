"""Every helper.<name>(...) that the TXT flow calls must exist in saini.py.

A call to a missing helper only fails when that kind of link is uploaded,
so it is easy to miss. Standard library only.
"""
import ast
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def top_level_names(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    names = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, ast.Assign):
            names.update(t.id for t in n.targets if isinstance(t, ast.Name))
    return names


class HelperCallsTests(unittest.TestCase):
    def test_saini_helpers_exist(self):
        saini = top_level_names(os.path.join(ROOT, "modules", "saini.py"))
        for mod in ("drm_handler.py", "main.py"):
            src = open(os.path.join(ROOT, "modules", mod), encoding="utf-8").read()
            if "import saini as helper" not in src:
                continue
            called = set(re.findall(r"\bhelper\.([A-Za-z_]\w*)", src))
            missing = sorted(called - saini)
            self.assertEqual(missing, [], "%s calls helper functions that saini.py does not have" % mod)


if __name__ == "__main__":
    unittest.main()
