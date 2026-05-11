"""
Cost estimation – pure calculation, no I/O.
All pricing comes from Settings so it can be overridden via env vars.
"""

from dataclasses import dataclass, field
from app.core.config import get_settings


@dataclass
class TurnCost:
    stt_usd: float = 0.0
    llm_usd: float = 0.0
    tts_usd: float = 0.0

    @property
    def total_usd(self) -> float:
        return self.stt_usd + self.llm_usd + self.tts_usd

    def to_dict(self) -> dict:
        return {
            "stt_usd": round(self.stt_usd, 8),
            "llm_usd": round(self.llm_usd, 8),
            "tts_usd": round(self.tts_usd, 8),
            "total_usd": round(self.total_usd, 8),
        }


@dataclass
class SessionCost:
    turns: list[TurnCost] = field(default_factory=list)

    def add_turn(self, turn: TurnCost) -> None:
        self.turns.append(turn)

    @property
    def total_usd(self) -> float:
        return sum(t.total_usd for t in self.turns)

    @property
    def stt_usd(self) -> float:
        return sum(t.stt_usd for t in self.turns)

    @property
    def llm_usd(self) -> float:
        return sum(t.llm_usd for t in self.turns)

    @property
    def tts_usd(self) -> float:
        return sum(t.tts_usd for t in self.turns)

    def to_dict(self) -> dict:
        return {
            "turns": len(self.turns),
            "stt_usd": round(self.stt_usd, 8),
            "llm_usd": round(self.llm_usd, 8),
            "tts_usd": round(self.tts_usd, 8),
            "total_usd": round(self.total_usd, 8),
        }


class CostEstimator:
    """Stateless cost calculator – depends only on settings."""

    def __init__(self) -> None:
        s = get_settings()
        self._stt_rate = s.cost_stt_per_second
        self._llm_in_rate = s.cost_llm_input_per_token
        self._llm_out_rate = s.cost_llm_output_per_token
        self._tts_rate = s.cost_tts_per_char

    def estimate_turn(
        self,
        stt_seconds: float = 0.0,
        llm_input_tokens: int = 0,
        llm_output_tokens: int = 0,
        tts_chars: int = 0,
    ) -> TurnCost:
        return TurnCost(
            stt_usd=stt_seconds * self._stt_rate,
            llm_usd=(
                llm_input_tokens * self._llm_in_rate
                + llm_output_tokens * self._llm_out_rate
            ),
            tts_usd=tts_chars * self._tts_rate,
        )


# Module-level singleton (cheap, stateless)
cost_estimator = CostEstimator()
