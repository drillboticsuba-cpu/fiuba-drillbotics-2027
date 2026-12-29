"""Step 1 with OpenLab: connect and check the account.

Run from the repo root:
    python sandbox/openlab/01_connect.py

This is a SANDBOX: it is for learning the simulator. The real system connects via
OPC UA + D-WIS (interface/ folder).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # to import from the repo root

from sandbox.openlab._session import session  # noqa: E402

if __name__ == "__main__":
    s = session()
    print("Session connected:", s)
    print("If you see 'Login Succesfull' above, the credentials work.")
