from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import Field

from opspilot.schemas.common import StrictModel
from opspilot.telemetry.repository import Signal


class Deviation(StrictModel):
    delta: float = Field(ge=0)
    ratio: float = Field(ge=0)


class AgentConfig(StrictModel):
    version: str
    prompt_version: str
    playbook_version: str
    followups_per_round: int = Field(ge=1, le=5)
    tool_timeout_seconds: float = Field(gt=0, le=30)
    max_interval_seconds: int
    max_hypotheses: int = Field(ge=1, le=5)
    change_lookback_seconds: int
    baseline_seconds: int
    signals: dict[Signal, Deviation]
    overview_signals: list[Signal] = [
        Signal.LATENCY_P95, Signal.ERROR_RATE, Signal.REQUEST_RATE,
    ]  # fmt: skip

    def state(self, signal: Signal, value: float | None, baseline: float | None) -> str:
        """abnormal | normal | no_data | no_baseline"""
        if value is None:
            return "no_data"
        if baseline is None:
            return "no_baseline"
        d = self.signals[signal]
        return "abnormal" if value - baseline > d.delta and value > d.ratio * baseline else "normal"


@lru_cache(maxsize=4)
def load_agent_config(path: str | Path) -> AgentConfig:
    return AgentConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
