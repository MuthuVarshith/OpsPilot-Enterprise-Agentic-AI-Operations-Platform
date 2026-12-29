"""Runs in a separate container that has network access but never sees the project's code.

Only prebuilt wheels are accepted, so installing runs no code from the packages.
"""

import os
import subprocess
import sys

TARGET, DONE = "/deps", "/deps/.opspilot-complete"
if not os.path.exists(DONE):
    command = [sys.executable, "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check", "--no-input",
               "--only-binary", ":all:", "--no-compile", "--upgrade", "--target", TARGET, *sys.argv[1:]]  # fmt: skip
    code = subprocess.run(command, stdout=sys.stderr, check=False).returncode
    if code:
        sys.exit(code)
    subprocess.run(["chmod", "-R", "a+rX", TARGET], check=True)
    open(DONE, "w").close()
