"""Login a OpenLab sin poner claves en el código.

Orden de prioridad:
  1. Variables de entorno OPENLAB_USER, OPENLAB_APIKEY, OPENLAB_LICENSE
     (en la compu: archivo .env que NO se sube; en Colab: los secretos del notebook).
  2. Si no están, el llavero del sistema: la primera vez openlab.http_client()
     pide las credenciales y las guarda ahí.

Las credenciales se generan en live.openlab.app > User settings >
"Generate Python login script" (crea una API key nueva y reemplaza la anterior).
"""
from __future__ import annotations

import os
from pathlib import Path

import openlab


def _load_dotenv(path: str = ".env") -> None:
    """Lector mínimo de .env (sin depender de python-dotenv)."""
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
    return openlab.http_client()          # usa / pide el llavero del sistema
