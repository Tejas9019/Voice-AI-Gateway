"""
Unit tests for cost estimation and JWT security.
Pure functions – no I/O or mocking required.
"""

import pytest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta

from app.core.cost import CostEstimator, TurnCost, SessionCost
from app.core.security import create_access_token, decode_token, hash_password, verify_password


# ── Cost estimator ────────────────────────────────────────────────────────────

class TestCostEstimator:

    def setup_method(self):
        self.est = CostEstimator()

    def test_zero_usage_zero_cost(self):
        cost = self.est.estimate_turn()
        assert cost.stt_usd == 0.0
        assert cost.llm_usd == 0.0
        assert cost.tts_usd == 0.0
        assert cost.total_usd == 0.0

    def test_stt_cost_proportional_to_seconds(self):
        c1 = self.est.estimate_turn(stt_seconds=1.0)
        c2 = self.est.estimate_turn(stt_seconds=2.0)
        assert pytest.approx(c2.stt_usd, rel=1e-6) == c1.stt_usd * 2

    def test_llm_cost_input_plus_output(self):
        cost = self.est.estimate_turn(llm_input_tokens=1000, llm_output_tokens=500)
        assert cost.llm_usd > 0
        assert cost.stt_usd == 0.0
        assert cost.tts_usd == 0.0

    def test_tts_cost_proportional_to_chars(self):
        c = self.est.estimate_turn(tts_chars=100)
        assert c.tts_usd > 0

    def test_total_is_sum_of_components(self):
        cost = self.est.estimate_turn(
            stt_seconds=10,
            llm_input_tokens=1000,
            llm_output_tokens=500,
            tts_chars=300,
        )
        assert pytest.approx(cost.total_usd) == cost.stt_usd + cost.llm_usd + cost.tts_usd

    def test_to_dict_has_all_keys(self):
        cost = self.est.estimate_turn(stt_seconds=1)
        d = cost.to_dict()
        assert {"stt_usd", "llm_usd", "tts_usd", "total_usd"} == set(d.keys())


class TestSessionCost:

    def test_session_cost_accumulates_turns(self):
        sc = SessionCost()
        sc.add_turn(TurnCost(stt_usd=0.01, llm_usd=0.02, tts_usd=0.005))
        sc.add_turn(TurnCost(stt_usd=0.01, llm_usd=0.02, tts_usd=0.005))

        assert sc.total_usd == pytest.approx(0.07, rel=1e-6)
        assert len(sc.turns) == 2

    def test_session_cost_dict(self):
        sc = SessionCost()
        d = sc.to_dict()
        assert d["turns"] == 0
        assert d["total_usd"] == 0.0


# ── JWT Security ──────────────────────────────────────────────────────────────

class TestPasswordHashing:

    def test_hash_is_not_plain(self):
        plain = "supersecret"
        hashed = hash_password(plain)
        assert hashed != plain

    def test_verify_correct_password(self):
        plain = "supersecret"
        assert verify_password(plain, hash_password(plain))

    def test_verify_wrong_password(self):
        assert not verify_password("wrong", hash_password("correct"))


class TestJWT:

    def test_create_and_decode_token(self):
        token = create_access_token(user_id=42, username="alice")
        data = decode_token(token)
        assert data.user_id == 42
        assert data.username == "alice"

    def test_invalid_token_raises_value_error(self):
        with pytest.raises(ValueError, match="Invalid token"):
            decode_token("not.a.valid.token")

    def test_expired_token_raises_value_error(self):
        from jose import jwt
        from app.core.config import get_settings
        s = get_settings()

        payload = {
            "sub": "1",
            "username": "alice",
            "exp": datetime.now(timezone.utc) - timedelta(seconds=10),
            "iat": datetime.now(timezone.utc) - timedelta(minutes=5),
        }
        expired_token = jwt.encode(payload, s.jwt_secret_key, algorithm=s.jwt_algorithm)

        with pytest.raises(ValueError, match="expired"):
            decode_token(expired_token)

    def test_token_missing_fields_raises(self):
        from jose import jwt
        from app.core.config import get_settings
        s = get_settings()

        payload = {"exp": datetime.now(timezone.utc) + timedelta(hours=1)}
        bad_token = jwt.encode(payload, s.jwt_secret_key, algorithm=s.jwt_algorithm)

        with pytest.raises(ValueError):
            decode_token(bad_token)
