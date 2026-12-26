"""For somebody who lost both the phone and the recovery codes: switches the second step of the sign-in off.

Run inside the container, so only someone who already controls the server can: python -m app.unlock [username]
The password stays as it is.
"""
from __future__ import annotations

import sqlite3
import sys

from .config import get_settings
from .services.backup import _db_file


def main(name: str | None = None) -> int:
    file = _db_file(get_settings())
    if file is None or not file.exists():
        print("The database was not found.")
        return 1
    with sqlite3.connect(file, timeout=30) as db:
        names = [n for (n,) in db.execute("SELECT username FROM users WHERE totp_on = 1 ORDER BY id")]
        chosen = [n for n in names if name is None or n.casefold() == name.strip().casefold()]
        if len(chosen) == 1:
            db.execute("UPDATE users SET totp_on = 0, totp_enc = NULL, totp_last = 0, recovery_json = NULL WHERE username = ?", chosen)
    db.close()
    if len(chosen) > 1:
        print("Several users have two-step sign-in. Add the username, in quotes if it has a space: python -m app.unlock NAME")
        print("Users: " + ", ".join(names))
        return 1
    print(f"Two-step sign-in is off for {chosen[0]}. Sign in with your password." if chosen else "Two-step sign-in was not on.")
    return 0


if __name__ == "__main__":
    sys.exit(main(" ".join(sys.argv[1:]) or None))
