"""Inspect wiring of the selected control without matching source layout."""
import ast
from functools import partial
import inspect


def control_calls(control):
    """Return call sites, following only the variant bound by the entry module."""
    def walk(node):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == '_fresh_mode':
            for statement in node.body if control.args[0] else node.orelse:
                yield from walk(statement)
            return
        if isinstance(node, ast.Call):
            yield (ast.unparse(node.func), [ast.unparse(arg) for arg in node.args],
                   {kw.arg: ast.unparse(kw.value) for kw in node.keywords if kw.arg})
        for child in ast.iter_child_nodes(node):
            yield from walk(child)

    body = control.func if isinstance(control, partial) else control
    return list(walk(ast.parse(inspect.getsource(body))))
