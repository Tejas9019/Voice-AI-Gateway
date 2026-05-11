"""
Full pipeline test:
1. Validates the new Gemini key + model
2. Tests the rate limiter (semaphore + interval)
3. Simulates 3 concurrent users
"""
import httpx
import asyncio
import time
import sys
import os

API_KEY = "[ENCRYPTION_KEY]"
MODEL   = "MODEL"
URL     = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── Helpers ─────────────────────────────────────────────────────────────────

async def raw_call(prompt: str) -> tuple[int, str]:
    """Direct HTTP call — bypasses our rate limiter (used for sanity check)."""
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.post(
            URL,
            headers={"X-goog-api-key": API_KEY},
            json=payload,
        )
    if resp.status_code == 200:
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return 200, text.strip()
    return resp.status_code, resp.json().get("error", {}).get("message", "")[:120]

# ── Test 1: Key + Model Sanity ───────────────────────────────────────────────

async def test_key_and_model():
    print("\n[Test 1] Verifying API key + model...")
    code, text = await raw_call("Say 'Hello World' only, nothing else.")
    if code == 200:
        print(f"  PASS  Status 200 | Response: '{text[:60]}'")
        return True
    else:
        print(f"  FAIL  Status {code} | {text}")
        return False

# ── Test 2: Rate Limiter Config ──────────────────────────────────────────────

def test_rate_limiter_config():
    print("\n[Test 2] Verifying rate limiter config...")
    import unittest.mock as mock
    with mock.patch("structlog.get_logger", return_value=mock.MagicMock()):
        from app.services.pipeline import _GEMINI_MIN_INTERVAL, _gemini_semaphore, RateLimitError
    assert _GEMINI_MIN_INTERVAL == 5.0, f"Expected 5.0, got {_GEMINI_MIN_INTERVAL}"
    assert _gemini_semaphore._value == 1, "Semaphore should be 1"
    print(f"  PASS  Min interval: {_GEMINI_MIN_INTERVAL}s | Semaphore: 1 slot")
    print(f"  PASS  RateLimitError class exists and is importable")
    return True

# ── Test 3: Concurrent Calls via Pipeline Rate Limiter ──────────────────────

async def test_concurrent_with_rate_limiter():
    print("\n[Test 3] Firing 3 concurrent calls through pipeline rate limiter...")
    import unittest.mock as mock
    with mock.patch("structlog.get_logger", return_value=mock.MagicMock()):
        from app.services.pipeline import _gemini_complete, RateLimitError

    messages = [{"role": "user", "content": "Say 'OK' in one word only."}]
    results  = []
    start    = time.monotonic()

    async def one_call(uid: int):
        t = time.monotonic()
        print(f"  --> User {uid} starts at +{t - start:.1f}s")
        try:
            text, in_tok, out_tok, _ = await _gemini_complete(messages, [], API_KEY, MODEL)
            elapsed = time.monotonic() - t
            results.append(("ok", uid, elapsed))
            print(f"  PASS  User {uid} responded in {elapsed:.1f}s: '{text.strip()[:50]}'")
        except RateLimitError:
            elapsed = time.monotonic() - t
            results.append(("rate_limited", uid, elapsed))
            print(f"  WARN  User {uid} gracefully rate-limited after {elapsed:.1f}s")
        except Exception as e:
            results.append(("error", uid, 0))
            print(f"  FAIL  User {uid} crashed: {e}")

    await asyncio.gather(one_call(1), one_call(2), one_call(3))
    total = time.monotonic() - start

    print(f"\n  Total time: {total:.1f}s (3 serialized calls x 5s min = expected >=10s)")
    all_ok = all(r[0] in ("ok", "rate_limited") for r in results)
    if all_ok:
        print("  PASS  No crashes — all handled gracefully")
    else:
        print("  FAIL  Some calls crashed unexpectedly")
    return all_ok

# ── Main ─────────────────────────────────────────────────────────────────────

async def main():
    print("=" * 60)
    print("  Voice AI Gateway — Full Pipeline Test")
    print("=" * 60)

    ok1 = await test_key_and_model()
    if not ok1:
        print("\n  Cannot continue — fix the API key first.")
        return

    ok2 = test_rate_limiter_config()

    print("\n  Waiting 6s before concurrent test...")
    await asyncio.sleep(6)

    ok3 = await test_concurrent_with_rate_limiter()

    print("\n" + "=" * 60)
    if ok1 and ok2 and ok3:
        print("  ALL TESTS PASSED - Safe to rebuild Docker")
    else:
        print("  SOME TESTS FAILED - Check output above")
    print("=" * 60)

if __name__ == "__main__":
    asyncio.run(main())
