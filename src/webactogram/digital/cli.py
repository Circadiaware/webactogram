"""Launcher for the offline digital actogram GUI and its local data directory."""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

from .editions import build_edition
from .store import ActogramStore, default_data_dir
from .service import DigitalActogramService
from .web import DigitalActogramHTTPServer


def build_parser():
    parser = argparse.ArgumentParser(
        prog="webactogram-gui",
        description="Open the offline WebActogram digital actogram. The existing webactogram CLI remains available unchanged.",
    )
    parser.add_argument("--data-dir", default=None, help="Local data directory (defaults to the per-user application data directory).")
    parser.add_argument("--port", type=int, default=0, help="Loopback port; default 0 chooses a free port.")
    parser.add_argument("--no-browser", action="store_true", help="Print the local URL without opening a browser.")
    parser.add_argument("--edition", choices=["personal", "participant"], default="personal", help="Build and serve the selected separate static edition artifact.")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    data_dir = args.data_dir or str(default_data_dir())
    if str(data_dir).endswith("actogram.sqlite3"):
        store_path = Path(data_dir)
        base_dir = store_path.parent
    else:
        base_dir = Path(data_dir)
        store_path = base_dir / "actogram.sqlite3"
    edition_dir = build_edition(args.edition, base_dir / "editions" / args.edition)
    store = ActogramStore(store_path)
    service = DigitalActogramService(store)
    server = DigitalActogramHTTPServer(("127.0.0.1", args.port), service, static_dir=edition_dir)
    port = server.server_address[1]
    url = "http://127.0.0.1:{}/".format(port)
    launch_url = url + "#token=" + server.token
    if args.no_browser:
        # Launcher/bootstrap channel only; the fragment is never sent in HTTP requests, Referer or server logs.
        print("WebActogram digital actogram launch URL: {}".format(launch_url), flush=True)
    else:
        print("WebActogram digital actogram is available locally at {}".format(url), flush=True)
    print("Data stays offline in the configured local data directory. Press Ctrl+C to stop.", flush=True)
    try:
        if not args.no_browser:
            try:
                webbrowser.open(launch_url)
            except Exception:
                pass
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
