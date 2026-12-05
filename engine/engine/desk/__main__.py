"""`python -m engine.desk`: serve the Factory Desk where engine.toml's `listen` says (127.0.0.1:8245 by default)
until stopped."""

from __future__ import annotations

import sys

from engine import settings as settings_mod
from engine.desk.server import Desk, make_server
from engine.factory import install


def main() -> int:
    settings = settings_mod.load()
    if problem := settings.address_problem():
        print(f"factory desk: not serving: {problem} (engine.toml)", file=sys.stderr)
        return 1
    host, port = settings.listen_host, settings.listen_port
    install.desk_token()  # made now, so `factory engine status` and the desk agree from the first visit
    desk = Desk()
    try:
        server = make_server(desk, port, host)
    except OSError as e:
        desk.close()
        print(f"factory desk: can't listen on {settings.listen}: {e.strerror} (listen in engine.toml)", file=sys.stderr)
        return 1
    print(f"factory desk: serving on {settings.listen} as {settings.desk_url}; open the link `factory engine desk` "
          "prints", file=sys.stderr)
    desk.warm()
    desk.report_self()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        desk.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
