# SPDX-License-Identifier: AGPL-3.0-or-later
"""python -m aiswire: run the stream server (configuration from the environment; docs/DEPLOY.md)."""
from .server import main

raise SystemExit(main())
