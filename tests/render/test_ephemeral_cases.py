"""Seeding the emitter's chat mirror: a seeded history shows up in the next session-state snapshot."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from trid3nt_server.render.pipeline_emitter import PipelineEmitter
from trid3nt_contracts import new_ulid




class _CapturingSink:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def __call__(self, text: str) -> None:
        self.frames.append(json.loads(text))

    def session_frames(self) -> list[dict[str, Any]]:
        return [f for f in self.frames if f["type"] == "session-state"]




def test_seed_chat_history_carries_into_next_snapshot() -> None:
    """A seeded chat history shows up in the next session-state snapshot."""
    sink = _CapturingSink()
    emitter = PipelineEmitter(session_id=new_ulid(), sink=sink)

    seeded = [
        {"role": "user", "content": "first turn"},
        {"role": "agent", "content": "ack"},
    ]
    emitter.seed_chat_history(seeded)
    asyncio.run(emitter.emit_session_state())

    frames = sink.session_frames()
    assert len(frames) == 1
    assert frames[0]["payload"]["chat_history"] == seeded


def test_seed_chat_history_defensive_copy() -> None:
    """seed_chat_history takes a copy; later caller mutation must not bleed in."""
    sink = _CapturingSink()
    emitter = PipelineEmitter(session_id=new_ulid(), sink=sink)

    seeded = [{"role": "user", "content": "only turn"}]
    emitter.seed_chat_history(seeded)
    seeded.append({"role": "agent", "content": "MUTATED AFTER SEED"})

    asyncio.run(emitter.emit_session_state())
    frames = sink.session_frames()
    assert frames[0]["payload"]["chat_history"] == [
        {"role": "user", "content": "only turn"}
    ]


def test_seed_chat_history_none_is_empty() -> None:
    """seed_chat_history(None) is tolerated and yields an empty history."""
    sink = _CapturingSink()
    emitter = PipelineEmitter(session_id=new_ulid(), sink=sink)

    emitter.seed_chat_history(None)  # type: ignore[arg-type]
    asyncio.run(emitter.emit_session_state())
    frames = sink.session_frames()
    assert frames[0]["payload"]["chat_history"] == []
