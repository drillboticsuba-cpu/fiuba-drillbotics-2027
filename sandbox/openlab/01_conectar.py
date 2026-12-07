"""Paso 1 con OpenLab: conectarse y ver la cuenta.

Correr desde la raíz del repo:
    python sandbox/openlab/01_conectar.py

Esto es SANDBOX: sirve para aprender el simulador. El sistema real se conecta por
OPC UA + D-WIS (carpeta interface/).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # para importar desde la raíz

from sandbox.openlab._sesion import session  # noqa: E402

if __name__ == "__main__":
    s = session()
    print("Sesión conectada:", s)
    print("Si ves 'Login Succesfull' arriba, las credenciales funcionan.")
