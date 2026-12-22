"""Start the app: python -m orchestrator"""
import argparse
import threading
import webbrowser
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from .server import create_app

PROJECT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(prog="orchestrator")
    parser.add_argument("--folder", default=str(PROJECT / "workspace"), help="folder the agents work in")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    load_dotenv(PROJECT / ".env")
    app = create_app(PROJECT / "agents", args.folder, args.port)
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [f"http://localhost:{args.port}"]).start()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
