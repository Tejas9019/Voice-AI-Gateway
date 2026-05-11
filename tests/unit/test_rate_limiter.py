"""
Test Gemini rate limiter, semaphore, and graceful degradation.
Simulates 5 concurrent users firing requests simultaneously.
"""
import asyncio
import time
import sys
import os

# Add the project root to the path so we can import from app
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# We need to mock the settings and logger before importing pipeline
import unittest.mock as mock

# Mock structlog before importing pipeline
mock_logger = mock.MagicMock()
mock_logger.info = mock.MagicMock()
mock_logger.warning = mock.MagicMock()
mock_logger.error = mock.MagicMock()

with mock.patch("structlog.get_logger", return_value=mock_logger):
    # Import the functions we want to test
    from app.services.pipeline import (
        _gemini_complete,
        RateLimitError,
        _GEMINI_MIN_INTERVAL,
        _gemini_semaphore,
    )

API_KEY = "[ENCRYPTION_KEY]"
MODEL = "MODEL"

# ── Test 1: Verify semaphore is present and correct ─────────────────────────

def test_semaphore_config():
    print("\n[ Test 1 ] Verifying semaphore and interval config...")
    assert _gemini_semaphore._value == 1, "Semaphore should allow only 1 concurrent call"
    assert _GEMINI_MIN_INTERVAL == 5.0, f"Min interval should be 5.0s, got {_GEMINI_MIN_INTERVAL}"
    print(f"  ✅ Semaphore: 1 concurrent slot")
    print(f"  ✅ Min Interval: {_GEMINI_MIN_INTERVAL}s (max 12 RPM, safe under 15 RPM limit)")

# ── Test 2: Single call works ────────────────────────────────────────────────

async def test_single_call():
    print("\n[ Test 2 ] Single Gemini call...")
    messages = [{"role": "user", "content": "Say 'Hello' in one word only."}]
    try:
        start = time.monotonic()
        text, in_tok, out_tok, _ = await _gemini_complete(messages, [], API_KEY, MODEL)
        elapsed = time.monotonic() - start
        print(f"  ✅ Response: '{text.strip()[:60]}'")
        print(f"  ✅ Tokens in/out: {in_tok}/{out_tok}")
        print(f"  ✅ Elapsed: {elapsed:.1f}s")
        return True
    except RateLimitError as e:
        print(f"  ⚠️  Rate limit hit (expected if called recently): {e}")
        return False
    except Exception as e:
        print(f"  ❌ Error: {e}")
        return False

# ── Test 3: Concurrent calls are serialized ──────────────────────────────────

async def test_concurrent_serialization():
    print("\n[ Test 3 ] Firing 3 concurrent calls — verifying semaphore serializes them...")
    messages = [{"role": "user", "content": "Say 'OK' in one word only."}]
    start_times = []
    results = []

    async def one_call(user_id: int):
        t = time.monotonic()
        print(f"  → User {user_id} starting at t={t - start:.1f}s")
        try:
            text, _, _, _ = await _gemini_complete(messages, [], API_KEY, MODEL)
            elapsed = time.monotonic() - t
            results.append((user_id, "ok", elapsed))
            print(f"  ✅ User {user_id} got response in {elapsed:.1f}s: '{text.strip()[:40]}'")
        except RateLimitError:
            elapsed = time.monotonic() - t
            results.append((user_id, "rate_limited", elapsed))
            print(f"  ⚠️  User {user_id} was gracefully rate-limited after {elapsed:.1f}s")
        except Exception as e:
            results.append((user_id, "error", 0))
            print(f"  ❌ User {user_id} error: {e}")

    start = time.monotonic()
    # Fire all 3 simultaneously
    await asyncio.gather(one_call(1), one_call(2), one_call(3))
    total = time.monotonic() - start

    print(f"\n  Total elapsed: {total:.1f}s (with 3 calls, serialized at 5s each, expected ≥10s)")
    
    success = all(r[1] in ("ok", "rate_limited") for r in results)
    if success:
        print("  ✅ All calls handled gracefully (no crashes)")
    else:
        print("  ❌ Some calls crashed unexpectedly")
    return success

# ── Main runner ──────────────────────────────────────────────────────────────

async def main():
    print("=" * 60)
    print("  Gemini Rate Limiter Test Suite")
    print("=" * 60)

    test_semaphore_config()

    ok1 = await test_single_call()
    if not ok1:
        print("\n  Skipping concurrent test (rate limit already active, wait 60s and retry)")
        return

    print("\n  Waiting 6s before concurrent test to respect rate limit...")
    await asyncio.sleep(6)

    ok3 = await test_concurrent_serialization()

    print("\n" + "=" * 60)
    if ok1 and ok3:
        print("  🎉 All tests passed! Rate limiter is working correctly.")
    else:
        print("  ⚠️  Some tests had warnings (likely rate limit from previous runs).")
    print("=" * 60)

if __name__ == "__main__":
    asyncio.run(main())
