"""One OpenAI-compatible client for every provider."""
import asyncio
import os
import re

from openai import APIConnectionError, AsyncOpenAI, BadRequestError, InternalServerError, RateLimitError

PROVIDERS = {
    "gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    "groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1"),
    "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
}
NAMES = {"gemini": "Gemini", "groq": "Groq", "openrouter": "OpenRouter"}
RETRY_PAUSE = 10
GARBLED = ("parsing failed", "tool_use_failed", "tool choice is none")   # a model tried to use a tool it lacks
WAIT_TEXT = re.compile(r"(?:try again|retry) in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)(ms|s))?", re.I)


class ModelError(Exception):
    """A model call failed in a way the user should be told about.

    `wait` is how many seconds until the provider's limit resets, or None if it is not a limit.
    """

    def __init__(self, message, wait=None):
        super().__init__(message)
        self.wait = wait


def wait_seconds(error):
    """How long a rate limit error asks us to wait."""
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    try:
        return float(headers.get("retry-after"))
    except (TypeError, ValueError):
        pass
    match = WAIT_TEXT.search(str(error))
    if match and any(match.groups()):
        hours, minutes, seconds, unit = match.groups()
        seconds = float(seconds or 0) / (1000 if unit == "ms" else 1)
        return int(hours or 0) * 3600 + int(minutes or 0) * 60 + seconds
    return RETRY_PAUSE


async def chat(provider, model, system, prompt, retries=1):
    env_name, url = PROVIDERS[provider]
    name = NAMES.get(provider, provider)
    key = os.getenv(env_name)
    if not key:
        raise ModelError(f"{env_name} is missing from .env.")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    async with AsyncOpenAI(api_key=key, base_url=url, timeout=60, max_retries=0) as client:
        for attempt in range(retries + 1):
            try:
                reply = await client.chat.completions.create(model=model, messages=messages)
                text = reply.choices[0].message.content if reply.choices else None
                if text:
                    return text
                problem = f"{name} sent an empty reply."
            except RateLimitError as error:
                if "request too large" in str(error).lower():       # waiting would not help
                    raise ModelError(f"{name}'s free plan does not allow a request this large for {model}.") from error
                raise ModelError(f"{name}'s free limit was reached.", wait_seconds(error)) from error
            except BadRequestError as error:
                if not any(sign in str(error).lower() for sign in GARBLED):
                    raise ModelError(f"{name} ({model}) refused the request: {str(error)[:200]}") from error
                problem = f"{name}'s model sent a reply that could not be read."
            except InternalServerError:
                problem = f"{name} is overloaded right now."
            except APIConnectionError:
                problem = f"{name} did not answer."
            except Exception as error:
                raise ModelError(f"{name} ({model}) refused the request: {str(error)[:200]}") from error
            if attempt < retries:
                await asyncio.sleep(RETRY_PAUSE)
    raise ModelError(problem)
