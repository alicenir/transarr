"""For somebody who lost both the phone and the recovery codes: switches the second step of the sign-in off.

Run inside the container, so only someone who already controls the server can: python -m app.unlock
The password stays as it is.
"""
from __future__ import annotations

import sqlite3
import sys

from .config import get_settings
from .services.backup import _db_file


def main() -> int:
    file = _db_file(get_settings())
    if file is None or not file.exists():
        print("The database was not found.")
        return 1
    with sqlite3.connect(file, timeout=30) as db:
        n = db.execute("UPDATE users SET totp_on = 0, totp_enc = NULL, totp_last = 0, recovery_json = NULL WHERE totp_on = 1").rowcount
    db.close()
    print("Two-step sign-in is off. Sign in with your password." if n else "Two-step sign-in was not on.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
