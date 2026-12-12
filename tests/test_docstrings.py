"""Check that the .pyi stubs carry the same docstrings as the compiled modules.

Editors show the docstrings of the stubs, Sphinx and help() those of the
extensions, so both must say the same. The test needs no SQL Server.
"""

import ast
import importlib
import inspect
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "pymssql"

STUBS = [
    ("_pymssql.pyi", "pymssql._pymssql"),
    ("_mssql.pyi", "pymssql._mssql"),
    ("exceptions.pyi", "pymssql.exceptions"),
]

MISSING = object()

_DESCRIPTOR_TYPES = (
    "wrapper_descriptor",
    "method_descriptor",
    "builtin_function_or_method",
    "getset_descriptor",
    "member_descriptor",
    "method-wrapper",
)


def _generic_docs():
    """Docstrings that CPython gives special methods without a docstring of their own."""
    class Plain:
        pass

    docs = set()
    for tp in (object, int, list, dict, str, type(iter([])), BaseException, Exception, type,
               Plain):
        for value in vars(tp).values():
            if type(value).__name__ in _DESCRIPTOR_TYPES and value.__doc__:
                docs.add(value.__doc__)
    return docs


GENERIC_DOCS = _generic_docs()


def runtime_doc(owner, name, is_module):
    """Return the cleaned docstring of owner.name, None if it has none, or MISSING.

    Class members are looked up in the class's own namespace only, so that
    inherited docstrings do not count. Instances (e.g. ``_mssql.NoParams``) and
    plain data have no docstring of their own.
    """
    if is_module:
        obj = getattr(owner, name, MISSING)
    else:
        obj = vars(owner).get(name, MISSING)
    if obj is MISSING:
        return MISSING
    if isinstance(obj, type):
        doc = vars(obj).get("__doc__")
    elif inspect.isroutine(obj) or inspect.isdatadescriptor(obj):
        doc = obj.__doc__
    else:
        return None
    if not doc or doc in GENERIC_DOCS:
        return None
    return inspect.cleandoc(doc)


def _decorator_names(node):
    names = set()
    for dec in node.decorator_list:
        if isinstance(dec, ast.Name):
            names.add(dec.id)
        elif isinstance(dec, ast.Attribute):
            names.add(dec.attr)
    return names


def _string_expr(node):
    if (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ):
        return inspect.cleandoc(node.value.value)
    return None


def stub_docs(tree, module):
    """Map the qualified name of each comparable stub entry to (stub doc, runtime object owner).

    Entries are module-level ``def``/``class``, class-level ``def`` (for a
    property only the getter) and annotated class attributes, whose docstring is
    the string literal that follows them. For an ``@overload`` group the
    docstring of the first overload that has one is used.
    """
    result = {}

    def walk(body, owner, is_module, prefix):
        for index, node in enumerate(body):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                decorators = _decorator_names(node)
                if decorators & {"setter", "deleter"}:
                    continue
                qualname = prefix + node.name
                doc = ast.get_docstring(node)
                if "overload" in decorators and qualname in result:
                    if result[qualname][0] is None and doc is not None:
                        result[qualname] = (doc, owner, is_module, node.name)
                    continue
                result[qualname] = (doc, owner, is_module, node.name)
            elif isinstance(node, ast.ClassDef):
                qualname = prefix + node.name
                result[qualname] = (ast.get_docstring(node), owner, is_module, node.name)
                cls = getattr(owner, node.name, None)
                if isinstance(cls, type):
                    walk(node.body, cls, False, qualname + ".")
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and not is_module
            ):
                following = body[index + 1] if index + 1 < len(body) else None
                doc = _string_expr(following) if following is not None else None
                result[prefix + node.target.id] = (doc, owner, is_module, node.target.id)

    walk(tree.body, module, True, "")
    return result


def stub_aliases(tree):
    """Return {alias: target} for module-level ``alias = target`` assignments."""
    aliases = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Name)
        ):
            aliases[node.targets[0].id] = node.value.id
    return aliases


def _is_public(name):
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def runtime_documented(module):
    """Yield (qualname, owner, is_module, name) for documented public runtime objects."""
    for name, obj in vars(module).items():
        if not _is_public(name) or name.startswith("__"):
            continue
        if not (isinstance(obj, type) or inspect.isroutine(obj)):
            continue
        if getattr(obj, "__module__", None) != module.__name__:
            continue
        canonical = getattr(obj, "__name__", name)
        if canonical != name and getattr(module, canonical, None) is obj:
            # An alias such as MssqlConnection; the canonical name is checked.
            continue
        if runtime_doc(module, name, True) is not None:
            yield name, module, True, name
        if isinstance(obj, type):
            for member in vars(obj):
                if not _is_public(member) or member in ("__doc__", "__module__"):
                    continue
                if runtime_doc(obj, member, False) not in (None, MISSING):
                    yield f"{name}.{member}", obj, False, member


def _report(stub, title, items):
    lines = [f"{stub}: {len(items)} {title}:"]
    for qualname, stub_text, runtime_text in items:
        lines.append(f"--- {qualname}")
        lines.append(f"stub:\n{stub_text}")
        lines.append(f"runtime:\n{runtime_text}")
    return "\n".join(lines)


@pytest.mark.parametrize("stub,module_name", STUBS)
def test_stub_docstrings_match_runtime(stub, module_name):
    path = SRC / stub
    if not path.exists():
        pytest.skip(f"stub {path} not found")
    module = importlib.import_module(module_name)
    tree = ast.parse(path.read_text(encoding="utf-8"))

    mismatches = []
    for qualname, (doc, owner, is_module, name) in stub_docs(tree, module).items():
        expected = runtime_doc(owner, name, is_module)
        if expected is MISSING:
            continue
        if doc != expected:
            mismatches.append((f"{module_name}.{qualname}", doc, expected))

    assert not mismatches, _report(stub, "docstrings differ from the runtime", mismatches)


@pytest.mark.parametrize("stub,module_name", STUBS)
def test_runtime_docstrings_are_in_stub(stub, module_name):
    path = SRC / stub
    if not path.exists():
        pytest.skip(f"stub {path} not found")
    module = importlib.import_module(module_name)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    in_stub = stub_docs(tree, module)
    aliases = stub_aliases(tree)

    missing = []
    for qualname, owner, is_module, name in runtime_documented(module):
        if qualname in in_stub:
            continue
        target = aliases.get(qualname)
        if target is not None and getattr(module, qualname) is getattr(module, target, None):
            continue
        missing.append(
            (f"{module_name}.{qualname}", None, runtime_doc(owner, name, is_module))
        )

    assert not missing, _report(stub, "documented objects missing from the stub", missing)
