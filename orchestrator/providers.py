"""One OpenAI-compatible client for every provider."""
import asyncio
import os

from openai import APIConnectionError, AsyncOpenAI, InternalServerError, RateLimitError

PROVIDERS = {
    "gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    "groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1"),
    "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
}


class ModelError(Exception):
    """A model call failed in a way the user should be told about."""


async def chat(provider, model, system, prompt, retries=2):
    env_name, url = PROVIDERS[provider]
    key = os.getenv(env_name)
    if not key:
        raise ModelError(f"{env_name} is missing from .env")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    async with AsyncOpenAI(api_key=key, base_url=url, timeout=120, max_retries=0) as client:
        for attempt in range(retries + 1):
            try:
                reply = await client.chat.completions.create(model=model, messages=messages)
                text = reply.choices[0].message.content if reply.choices else None
                if text:
                    return text
                problem = "empty reply"
            except (RateLimitError, InternalServerError, APIConnectionError) as error:
                problem = str(error)
            except Exception as error:
                raise ModelError(f"{provider} ({model}): {str(error)[:300]}") from error
            if attempt < retries:
                await asyncio.sleep(10 * (attempt + 1))
    raise ModelError(f"{provider} ({model}): {problem[:300]}")
