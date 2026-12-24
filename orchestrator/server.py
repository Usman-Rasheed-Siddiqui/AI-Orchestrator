"""Serves the page and connects it to the engine. Local computer only."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agents import ROLES, add_agent, load_agent, remove_agent, save_instructions, team
from .engine import Engine
from .talk import Talk

WEB = Path(__file__).parent / "web"


def create_app(agents_dir, folder, port):
    clients = set()
    changed = asyncio.Event()
    talkers = Path(agents_dir) / "talk"
    engine = Engine(agents_dir, folder, notify=changed.set)
    talk = Talk(talkers, folder, Path(agents_dir) / "memory.md", notify=changed.set)
    origins = {f"http://localhost:{port}", f"http://127.0.0.1:{port}"}

    def describe(directory, names, errors):
        agents = []
        for name in names:
            try:
                agent = load_agent(directory, name)
            except (OSError, ValueError) as error:
                errors.append(str(error))       # one bad file must not hide the others
                continue
            agents.append({"name": name, "provider": agent.provider, "model": agent.model,
                           "instructions": agent.instructions, "about": agent.about, "internet": agent.internet})
        return agents

    def snapshot():
        errors = []
        state = {**engine.state(), "agents": describe(agents_dir, ROLES, errors),
                 "talk": {**talk.state(), "agents": describe(talkers, team(talkers), errors)}}
        return {**state, "error": errors[0]} if errors else state

    async def broadcast():
        while True:
            await changed.wait()
            changed.clear()
            try:
                state = snapshot()
            except (OSError, ValueError) as error:
                state = {"error": str(error)}
            for client in list(clients):
                try:
                    await asyncio.wait_for(client.send_json(state), 5)
                except Exception:
                    clients.discard(client)
            await asyncio.sleep(0.05)

    def handle(data):
        action = data.get("action")
        text = str(data.get("text", "")).strip()
        task_id = data.get("id")
        online = data.get("internet") if isinstance(data.get("internet"), bool) else None
        if action == "start" and text:
            engine.start(text)
        elif action == "say" and text:
            engine.say_user(text)
        elif action == "add_task" and text:
            engine.add_task(text)
            if not engine.goal:
                engine.goal = text
        elif action == "edit_task":
            engine.edit_task(task_id, text)
        elif action == "delete_task":
            engine.delete_task(task_id)
        elif action == "move_up":
            engine.move_up(task_id)
        elif action == "set_folder" and text:
            path = Path(text).expanduser().resolve()
            if not path.exists() and data.get("create") is not True:
                return {"missing_folder": str(path)}      # the page asks the user first
            engine.set_folder(path)
            talk.set_folder(path)
        elif action == "save_agent" and data.get("name") in ROLES and text:
            save_instructions(agents_dir, data["name"], text, online)
        elif action in ("pause", "resume", "stop", "undo"):
            getattr(engine, action)()
        elif action == "talk_say" and text:
            talk.say_user(text)
        elif action == "talk_stop":
            talk.stop()
        elif action == "talk_new":
            talk.new_chat()
        elif action == "talk_save":
            talk.save_message(data.get("index"))
        elif action == "talk_notes":
            talk.memory.notes = text
        elif action == "talk_add_agent" and text:
            changed.set()
            return {"added": add_agent(talkers, str(data.get("name", "")), text, online is not False)}
        elif action == "talk_remove_agent":
            remove_agent(talkers, data.get("name"))
        elif action == "talk_save_agent" and data.get("name") in team(talkers) and text:
            save_instructions(talkers, data["name"], text, online)
        changed.set()

    @asynccontextmanager
    async def lifespan(app):
        sender = asyncio.create_task(broadcast())
        yield
        engine.stop(quiet=True)
        talk.stop(quiet=True)
        sender.cancel()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def always_fresh(request, call_next):
        # Without this, the browser may keep running an old version of the page.
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.websocket("/ws")
    async def socket(ws: WebSocket):
        # Other websites open in the same browser must not control the agents.
        if ws.headers.get("origin") not in origins:
            await ws.close(code=1008)
            return
        await ws.accept()
        clients.add(ws)
        changed.set()
        try:
            while True:
                data = await ws.receive_json()
                try:
                    reply = handle(data)
                    if reply:
                        await ws.send_json(reply)
                except (OSError, ValueError, AttributeError) as error:
                    await ws.send_json({"error": str(error)})
        except (WebSocketDisconnect, ValueError):
            pass
        finally:
            clients.discard(ws)

    app.mount("/", StaticFiles(directory=WEB, html=True))
    return app
