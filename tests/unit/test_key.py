import httpx
import asyncio

API_KEY = "[ENCRYPTION_KEY]"

async def list_and_test():
    # Step 1: List available models that support generateContent
    print("Fetching available models for this key...")
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={API_KEY}"
        )
    
    if resp.status_code != 200:
        print(f"Failed to list models: {resp.status_code} {resp.text[:200]}")
        return

    models = resp.json().get("models", [])
    # Only keep models that support generateContent
    gen_models = [
        m["name"].replace("models/", "")
        for m in models
        if "generateContent" in m.get("supportedGenerationMethods", [])
    ]
    print(f"Found {len(gen_models)} generateContent-capable models.")
    
    # Step 2: Test the most likely candidates in order of preference
    preferred = [
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemini-3.1-flash-lite",
    ]
    # Filter to only models actually available
    to_test = [m for m in preferred if m in gen_models]
    # Add any remaining flash models not in preferred list
    extras = [m for m in gen_models if "flash" in m and m not in to_test][:3]
    to_test.extend(extras)

    print(f"\nTesting {len(to_test)} models...")
    working_model = None
    async with httpx.AsyncClient(timeout=15) as client:
        for model in to_test:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={API_KEY}"
            payload = {"contents": [{"parts": [{"text": "Say hello in 3 words."}]}]}
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                print(f"  [OK] {model} -> '{text.strip()[:60]}'")
                working_model = model
                break
            else:
                msg = resp.json().get("error", {}).get("message", "")[:100]
                print(f"  [FAIL {resp.status_code}] {model} -> {msg}")
            await asyncio.sleep(1)

    print()
    if working_model:
        print(f">>> SET IN .env: GOOGLE_MODEL={working_model}")
    else:
        print(">>> No working model found. Check billing at https://ai.google.dev/gemini-api/docs/rate-limits")

asyncio.run(list_and_test())
