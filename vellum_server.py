"""
Feet Detector · Vellum 写真图录

A paper-catalogue reading-room front-end served on top of the shared Atelier
API.  It imports studio_server only to register the existing /api/studio-*
routes (two-stage detection/evaluation, GPU CLIP scoring, manual score
overrides, export) and then swaps Flask's static folder to ``vellum/``.
No shared recognition code is modified by this entry point.
"""
from http.client import HTTPConnection
import os
from pathlib import Path
import sys
import threading
import webbrowser

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "local_lib"))

VELLUM_DIR = BASE / "vellum"
VELLUM_PORT = int(os.getenv("FEET_VELLUM_PORT", "5896"))
VELLUM_LAN_PORT = int(os.getenv("FEET_VELLUM_LAN_PORT", str(VELLUM_PORT + 1)))


if __name__ == "__main__":
    url = f"http://127.0.0.1:{VELLUM_PORT}/"
    conn = HTTPConnection("127.0.0.1", VELLUM_PORT, timeout=0.35)
    try:
        conn.request("GET", "/")
        resp = conn.getresponse()
        body = resp.read(2048)
        if b"Vellum" in body and b"Feet Detector" in body:
            if "--quiet" not in sys.argv:
                webbrowser.open(url)
            print(f"Feet Detector · Vellum 已在运行: {url}", flush=True)
            raise SystemExit(0)
    except (ConnectionRefusedError, TimeoutError, PermissionError, OSError):
        pass
    finally:
        conn.close()

from flask import send_from_directory  # noqa: E402

import studio_server  # noqa: E402,F401  (registers /api/studio-* shared routes)
import app as core  # noqa: E402
import networking  # noqa: E402

# studio_server points Flask at studio/; Vellum takes over the static root.
core.app.static_folder = str(VELLUM_DIR)


@core.app.get("/vellum/<path:filename>")
def vellum_asset(filename):
    return send_from_directory(VELLUM_DIR, filename, max_age=0)


def main() -> None:
    os.chdir(BASE)
    url = f"http://127.0.0.1:{VELLUM_PORT}/"

    from waitress import create_server

    server = create_server(core.app, host="127.0.0.1", port=VELLUM_PORT, threads=24)
    core.start()
    # Preload the fast detector only by default.
    if os.getenv("FEET_PRELOAD", "1") != "0":
        core.warm_async()
    threading.Thread(
        target=networking.serve_lan,
        args=(core.app, VELLUM_LAN_PORT),
        daemon=True,
    ).start()

    print(f"Feet Detector · Vellum 写真图录已启动: {url}", flush=True)
    if "--quiet" not in sys.argv:
        webbrowser.open(url)
    server.run()


if __name__ == "__main__":
    main()
