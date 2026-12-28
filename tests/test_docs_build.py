"""Build the Sphinx documentation and fail on any warning.

The API reference is generated from the docstrings of the extensions by
cython-sphinx-plugin, so a docstring change can break the documentation. The
build reads the sources only; it needs neither a SQL Server nor network access.
"""

import io
import re
from pathlib import Path

import pytest

sphinx = pytest.importorskip("sphinx")
pytest.importorskip("cython_sphinx_plugin")
for _extension in ("myst_parser", "sphinx_rtd_theme", "sphinx_copybutton",
                   "sphinx_toggleprompt"):
    pytest.importorskip(_extension)
pytest.importorskip("setuptools_scm")

from packaging.version import Version  # noqa: E402

if Version(sphinx.__version__) < Version("9.0.4"):
    pytest.skip(
        f"the docs need Sphinx >= 9.0.4, found {sphinx.__version__}",
        allow_module_level=True,
    )

from sphinx.application import Sphinx  # noqa: E402

DOCS = Path(__file__).resolve().parents[1] / "docs"

# Targets in other projects' inventories; intersphinx is off so the test works offline.
INTERSPHINX_PREFIXES = ("python:", "gevent:")

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_WARNING_START = re.compile(r"^\S.*?: (WARNING|ERROR|CRITICAL|SEVERE): ", re.MULTILINE)


def _split_warnings(text):
    """Split the warning stream into one entry per warning, keeping continuation lines."""
    starts = [m.start() for m in _WARNING_START.finditer(text)]
    if not starts:
        return [text.strip()] if text.strip() else []
    entries = []
    head = text[: starts[0]].strip()
    if head:
        entries.append(head)
    for begin, end in zip(starts, starts[1:] + [len(text)]):
        entries.append(text[begin:end].strip())
    return entries


def _is_intersphinx_reference(warning):
    """Whether the warning is an unresolved reference into an intersphinx inventory."""
    match = re.search(r"(?:undefined label|target not found): '?([^'\s\[]+)", warning)
    return bool(match) and match.group(1).startswith(INTERSPHINX_PREFIXES)


def test_docs_build_without_warnings(tmp_path):
    if not (DOCS / "conf.py").exists():
        pytest.skip(f"no Sphinx project at {DOCS}")
    stream = io.StringIO()
    app = Sphinx(
        srcdir=str(DOCS),
        confdir=str(DOCS),
        outdir=str(tmp_path / "out"),
        doctreedir=str(tmp_path / "doctrees"),
        buildername="dummy",
        confoverrides={"intersphinx_mapping": {}},
        status=None,
        warning=stream,
        freshenv=True,
    )
    app.build(force_all=True)

    output = _ANSI.sub("", stream.getvalue())
    warnings = [
        w for w in _split_warnings(output) if not _is_intersphinx_reference(w)
    ]
    assert not warnings, (
        f"{len(warnings)} Sphinx warning(s) building {DOCS}:\n" + "\n".join(warnings)
    )
