"""Catches the crash 'cannot access local variable X where it is not associated
with a value': an import inside a function whose name is also imported or defined
at module level. Python then treats the name as local for the WHOLE function, so
any use before that line (or inside a nested function) fails at run time.

Standard library only:  python -m unittest discover -s tests -v
"""
import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = [os.path.join(ROOT, "modules", f) for f in sorted(os.listdir(os.path.join(ROOT, "modules"))) if f.endswith(".py")]
FILES += [os.path.join(ROOT, f) for f in ("app.py", "db.py") if os.path.exists(os.path.join(ROOT, f))]


def module_names(tree):
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                names.add((a.asname or a.name).split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
    return names


def own_nodes(func):
    """Nodes in a function body, not inside nested functions, classes or lambdas."""
    stack = list(func.body)
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                stack.append(child)


def shadowing_imports(path):
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    tree = ast.parse(src)
    glob = module_names(tree)
    found = []
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        declared_global = {n for node in own_nodes(func) if isinstance(node, (ast.Global, ast.Nonlocal)) for n in node.names}
        for node in own_nodes(func):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    name = (a.asname or a.name).split(".")[0]
                    if name in glob and name not in declared_global:
                        found.append(f"{os.path.relpath(path, ROOT)}:{node.lineno} {func.name}() imports '{name}' again")
    return found


class LocalShadowingTests(unittest.TestCase):
    def test_no_function_reimports_a_module_level_name(self):
        problems = [p for f in FILES for p in shadowing_imports(f)]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
