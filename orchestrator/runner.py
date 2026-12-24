"""What both modes share: one job at a time, stop, and calling models politely."""
import asyncio
import math

from .providers import ModelError, can_search, chat

MAX_WAIT = 45             # seconds to wait for a rate limit before using the backup model


class Runner:
    """`notify` is called whenever something visible changes. Subclasses write `_loop`."""

    def __init__(self, agents_dir, notify=lambda: None, chat=chat):
        self.agents_dir = agents_dir
        self.notify = notify
        self.chat = chat
        self.job = None
        self.messages = []
        self.status = "idle"   # idle | running | pausing | paused | stopped
        self.working = ""      # the agent whose turn it is

    def say(self, who, text, **extra):
        self.messages.append({"who": who, "text": text, **extra})
        self.notify()

    def stop(self, quiet=False):
        job, self.job = self.job, None
        if job:
            job.cancel()
        if self.status in ("idle", "stopped"):
            return
        self.status, self.working = "stopped", ""
        self._halted()
        if not quiet:
            self.say("system", "Run stopped.")

    def _halted(self):
        """Clean up after a run that did not finish."""

    def _launch(self):
        self.status = "running"
        self.job = asyncio.get_running_loop().create_task(self._run())
        self.notify()

    async def _loop(self):
        raise NotImplementedError

    async def _run(self):
        try:
            await self._loop()
            self.status = "idle"
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.say("system", f"The run stopped: {error}")
            self.status = "stopped"
            self._halted()
        self.working = ""
        self.job = None
        self.notify()

    async def _call(self, agent, prompt):
        """Ask the agent's model. Waits out short limits, then tries the backup models."""
        models = agent.models
        for index, (provider, model) in enumerate(models):
            options, text = {}, prompt
            if agent.search and can_search(provider, model):
                options = {"search": True}
            elif agent.search:
                text += "\n\nWeb search is not available this time. Say that you could not check the web."
            waited = False
            while True:
                try:
                    return await self.chat(provider, model, agent.instructions, text, **options)
                except ModelError as error:
                    if error.wait is not None and error.wait <= MAX_WAIT and not waited:
                        waited = True
                        seconds = math.ceil(error.wait) + 1
                        self.say("system", f"{error} Waiting {seconds} seconds.")
                        await asyncio.sleep(seconds)
                        continue
                    if index == len(models) - 1:
                        raise
                    self.say("system", f"{error} Using {models[index + 1][1]} instead.")
                    break
