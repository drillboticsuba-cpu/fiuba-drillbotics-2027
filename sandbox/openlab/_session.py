"""OpenLab login without putting keys in the code.

Priority order:
  1. Environment variables OPENLAB_USER, OPENLAB_APIKEY, OPENLAB_LICENSE
     (on your computer: a .env file that is NOT committed; in Colab: the notebook secrets).
  2. If they are not set, the system keyring: the first time, openlab.http_client()
     asks for the credentials and stores them there.

Credentials are generated at live.openlab.app > User settings >
"Generate Python login script" (creates a new API key and replaces the previous one).
"""
from __future__ import annotations

import os
from pathlib import Path

import openlab


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env reader (no dependency on python-dotenv)."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def session():
    _load_dotenv()
    user, key, lic = (os.getenv("OPENLAB_USER"), os.getenv("OPENLAB_APIKEY"), os.getenv("OPENLAB_LICENSE"))
    if user and key:
        kwargs = {"username": user, "apikey": key}
        if lic:
            kwargs["licenseguid"] = lic
        return openlab.http_client(**kwargs)
    return openlab.http_client()          # uses / asks for the system keyring
