"""Generate an Argon2 hash for ADMIN_PASSWORD_HASH in .env.

Usage: python -m app.scripts.hash_password "your-password"
"""

from __future__ import annotations

import sys

from argon2 import PasswordHasher


def main() -> None:
    if len(sys.argv) != 2:
        print('Usage: python -m app.scripts.hash_password "your-password"')
        raise SystemExit(1)
    print(PasswordHasher().hash(sys.argv[1]))


if __name__ == "__main__":
    main()
