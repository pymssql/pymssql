# -*- coding: utf-8 -*-
"""
Install optional test dependencies from binary wheels only.

Each requirement in dev/requirements-test-optional.txt is installed with
``pip install --only-binary=:all:``. When an interpreter has no wheel for a
package (or for one of its dependencies), the package is skipped instead of
being compiled from its sdist; the tests that need it skip themselves.

The script always exits with code 0, so a missing wheel never fails a CI job.
Set LOG_LEVEL=WARNING to silence everything but skipped packages.
"""

import argparse
import logging
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import time
from typing import List, Optional

DEFAULT_REQUIREMENTS = Path(__file__).resolve().parent / "requirements-test-optional.txt"
PIP_TAIL_LINES = 10

log = logging.getLogger("install_optional_test_deps")


def read_requirements(path: Path) -> List[str]:
    """Return the requirement lines of *path*, without blank and comment lines."""
    log.debug("reading requirements from %s", path)
    requirements = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        requirements.append(line)
    log.debug("requirements: %s", requirements)
    return requirements


def install(requirement: str) -> bool:
    """Install *requirement* from binary wheels only; return True on success."""
    # ":all:" also applies to the dependencies (zope.interface, greenlet, ...):
    # naming only the top-level packages would still compile those from source.
    cmd = [sys.executable, "-m", "pip", "install", "--only-binary=:all:", requirement]
    log.info("installing %s: %s", requirement, " ".join(cmd))
    start = time.monotonic()
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    elapsed = time.monotonic() - start
    if proc.returncode == 0:
        log.info("installed %s (%.1f s)", requirement, elapsed)
        log.debug("pip output:\n%s", proc.stdout)
        return True
    log.warning("skipped %s: no binary wheel for this interpreter (%.1f s)",
                requirement, elapsed)
    tail = proc.stdout.splitlines()[-PIP_TAIL_LINES:]
    log.warning("pip exit code %d, last lines of output:\n%s",
                proc.returncode, "\n".join(tail))
    return False


def parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--requirements", type=Path, default=DEFAULT_REQUIREMENTS,
                        help="requirements file to read (default: %(default)s)")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "DEBUG").upper(),
        format="install_optional_test_deps: %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    args = parse_args(argv)
    log.info("interpreter: %s", sys.version.replace("\n", " "))
    log.info("platform: %s, executable: %s", sysconfig.get_platform(), sys.executable)

    installed = []
    skipped = []
    for requirement in read_requirements(args.requirements):
        if install(requirement):
            installed.append(requirement)
        else:
            skipped.append(requirement)

    log.info("summary: installed: %s, skipped: %s", installed, skipped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
