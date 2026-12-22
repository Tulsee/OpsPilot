"""Drain3 template mining for unstructured logs, with a frozen vocabulary for evaluation."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

from drain3 import TemplateMiner
from drain3.masking import MaskingInstruction
from drain3.persistence_handler import PersistenceHandler
from drain3.template_miner_config import TemplateMinerConfig

UNKNOWN = "UNKNOWN"


class _Memory(PersistenceHandler):
    def __init__(self, state: bytes | None = None) -> None:
        self.state = state

    def save_state(self, state: bytes) -> None:
        self.state = state

    def load_state(self) -> bytes | None:
        return self.state


def _miner(memory: _Memory) -> TemplateMiner:
    cfg = TemplateMinerConfig()
    cfg.profiling_enabled = False
    cfg.drain_sim_th = 0.7
    cfg.parametrize_numeric_tokens = False
    cfg.masking_instructions = [
        MaskingInstruction(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{22}\b", "UUID"),
        MaskingInstruction(r"\b[0-9a-f]{16,}\b", "HEX"),
        MaskingInstruction(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b", "IP"),
        MaskingInstruction(r"\bblk_-?\d+\b", "BLK"),
        # whole numbers only: codes such as HTTP_503 stay intact
        MaskingInstruction(r"(?<![\w.-])-?\d+(?:\.\d+)?(?![\w])", "NUM"),
    ]
    return TemplateMiner(memory, cfg)


class LogTemplater:
    def __init__(self, miner: TemplateMiner, memory: _Memory) -> None:
        self._miner, self._memory = miner, memory
        self.templates = {
            self._id(c.get_template()): c.get_template() for c in miner.drain.clusters
        }
        joined = "\n".join(sorted(self.templates.values()))
        self.version = "tpl-" + hashlib.sha256(joined.encode()).hexdigest()[:12]

    @staticmethod
    def _id(template: str) -> str:
        return "T" + hashlib.sha256(template.encode()).hexdigest()[:12]

    @classmethod
    def fit(cls, messages: Iterable[str]) -> LogTemplater:
        memory = _Memory()
        miner = _miner(memory)
        for message in messages:
            miner.add_log_message(message)
        miner.save_state("fit")
        return cls(miner, memory)

    def template_id(self, message: str) -> str:
        cluster = self._miner.match(message)
        return self._id(cluster.get_template()) if cluster else UNKNOWN

    def save(self, path: Path) -> None:
        state = base64.b64encode(self._memory.state or b"").decode()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": self.version, "state": state}), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> LogTemplater:
        doc = json.loads(path.read_text(encoding="utf-8"))
        memory = _Memory(base64.b64decode(doc["state"]))
        return cls(_miner(memory), memory)
