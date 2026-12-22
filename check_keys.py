import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

PROVIDERS = {
    "Gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    "Groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1"),
    "OpenRouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
}

for name, (env_name, url) in PROVIDERS.items():
    key = os.getenv(env_name)
    if not key:
        print(f"{name}: {env_name} is missing")
        continue
    try:
        client = OpenAI(api_key=key, base_url=url)
        if name == "OpenRouter":
            # Its model list is public, so check the key itself first.
            client.get("/key", cast_to=object)
        models = client.models.list()
        print(f"{name}: OK")
        for model in models:
            print("   ", model.id)
    except Exception as error:
        print(f"{name}: failed - {error}")
