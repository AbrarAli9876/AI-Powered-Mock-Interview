
import os
import time
from dotenv import load_dotenv
from google import genai
from google.genai import types
from app.config import settings

load_dotenv()

API_KEYS = {
    "API KEY 1": settings.GEMINI_EVALUATION_API_KEY,
    "API KEY 2": os.getenv("GEMINI_EVALUATION_API_KEY_2"),
    "API KEY 3": os.getenv("GEMINI_EVALUATION_API_KEY_3"),
}

MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-helium",
]

print("\n========== GEMINI MODEL ACCESS TEST ==========\n")

for key_name, api_key in API_KEYS.items():

    if not api_key:
        print(f"\n{key_name}: NOT CONFIGURED")
        continue

    print(f"\n========== {key_name} ==========")

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=30000),
    )

    for model in MODELS:

        print(f"\nTesting model: {model}", flush=True)
        start_time = time.time()

        try:
            response = client.models.generate_content(
                model=model,
                contents="Reply with exactly one word: SUCCESS",
            )

            elapsed = time.time() - start_time

            print("STATUS: ACCESS GRANTED")
            print("RESPONSE:", response.text)
            print(f"TIME: {elapsed:.2f} seconds")

        except Exception as error:
            elapsed = time.time() - start_time

            print("STATUS: FAILED")
            print("ERROR:", str(error)[:300])
            print(f"TIME: {elapsed:.2f} seconds")

        print("-" * 50, flush=True) 

print("\n========== TEST COMPLETED ==========\n")
