# SPDX-License-Identifier: AGPL-3.0-or-later
"""python -m aiswire: run the stream server (configuration from the environment, as aiswire/server.py lists it).

python -m aiswire hash-password: type the admin password (never echoed) and get the ADMIN_PASSWORD_HASH value.
"""
import sys

if sys.argv[1:] == ["hash-password"]:
    from .admin import hash_password_cli

    raise SystemExit(hash_password_cli())
if sys.argv[1:]:
    print("usage: python -m aiswire [hash-password]", file=sys.stderr)
    raise SystemExit(2)

from .server import main  # noqa: E402

raise SystemExit(main())
