"""Start the app: python -m orchestrator"""
import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from .server import create_app

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8765


def open_port(wanted=None):
    """Reserve a port on this computer. Without a wanted port, use the first free one."""
    for port in [wanted] if wanted else range(DEFAULT_PORT, DEFAULT_PORT + 20):
        sock = socket.socket()
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):     # Windows: never share a port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
            return sock, port
        except OSError:
            sock.close()
    sys.exit(f"Port {wanted} is already in use." if wanted else "No free port found.")


def main():
    parser = argparse.ArgumentParser(prog="orchestrator")
    parser.add_argument("--folder", default=str(PROJECT / "workspace"), help="folder the agents work in")
    parser.add_argument("--port", type=int, help=f"default: first free port from {DEFAULT_PORT}")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    load_dotenv(PROJECT / ".env")
    sock, port = open_port(args.port)
    app = create_app(PROJECT / "agents", args.folder, port)
    url = f"http://127.0.0.1:{port}"
    print(f"Orchestrator is running at {url}  (Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])


if __name__ == "__main__":
    main()
