"""Check that pymssql can be imported without turning the GIL on.

A free-threaded Python turns the GIL on for the whole process when it imports an
extension module that does not declare that it can run without it.
"""

import os
import subprocess
import sys

from .helpers import free_threaded_build_required


@free_threaded_build_required
def test_import_leaves_the_gil_off():
    # A new process, because other modules imported by the tests can turn the GIL
    # on too. PYTHON_GIL=0 would keep the GIL off whatever pymssql declares.
    env = {name: value for name, value in os.environ.items() if name != 'PYTHON_GIL'}
    code = 'import sys, pymssql; print(sys._is_gil_enabled())'
    result = subprocess.run([sys.executable, '-c', code], env=env,
                            capture_output=True, text=True)
    # stderr has the warning that names the module.
    assert (result.returncode, result.stdout.strip()) == (0, 'False'), result.stderr
