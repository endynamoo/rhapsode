"""Paused runs in librarian.db: they survive a restart, and the file holds data only."""
from __future__ import annotations

import contextlib
import dataclasses
import sys
import unittest
from unittest import mock

from murmur.librarian import agent
from tests.test_librarian_approval import GateTest

CONSTRUCTED: list[str] = []


@dataclasses.dataclass
class Canary:
    """Stands in for any class an attacker might name in a tampered checkpoint. LangGraph
    stores a dataclass by module and name, and rebuilds it by calling the class."""

    value: str = ""

    def __post_init__(self) -> None:
        CONSTRUCTED.append(self.value)


class RestartTests(GateTest):
    def test_a_waiting_question_survives_a_restart_and_is_approved_once(self) -> None:
        from murmur import config

        provider = self.note_script(final="Saved after the restart.")
        paused = agent.ask("Save a note", provider, writes=True)
        self.assertTrue((config.HOME / agent.DB_NAME).exists())
        agent.close()                                   # the app quits
        listed = agent.pending()                        # and starts again
        self.assertEqual([paused["thread"]], [p["thread"] for p in listed])
        self.assertEqual("save_note", listed[0]["approval"]["tool"])
        done = agent.resume(paused["thread"], {"decision": "approve"}, provider)
        self.assertEqual("Saved after the restart.", done["answer"])
        self.assertEqual(1, len(self.notes.writes))
        agent.close()
        self.assertEqual([], agent.pending(), "an answered question is not waiting any more")

    def test_an_answered_question_leaves_no_checkpoint_behind(self) -> None:
        import sqlite3

        from murmur import config

        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        agent.resume(paused["thread"], {"decision": "decline"}, provider)
        agent.close()
        with contextlib.closing(sqlite3.connect(config.HOME / agent.DB_NAME)) as conn:
            left = conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
        self.assertEqual(0, left)


class StrictSerializerTests(unittest.TestCase):
    def test_a_planted_object_is_not_rebuilt(self) -> None:
        from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

        CONSTRUCTED.clear()
        module = sys.modules[__name__]
        with mock.patch.object(module, "__name__", "tests.test_librarian_persistence"):
            planted = JsonPlusSerializer(allowed_msgpack_modules=True).dumps_typed(
                {"messages": [Canary("pwned")]})
        CONSTRUCTED.clear()
        try:
            loaded = agent._serde().loads_typed(planted)
        except Exception:  # noqa: BLE001 - refusing outright is also fine
            loaded = None
        self.assertEqual([], CONSTRUCTED, "the planted class was constructed")
        if loaded is not None:
            self.assertNotIsInstance(loaded["messages"][0], Canary)

    def test_plain_state_round_trips(self) -> None:
        state = {"messages": [{"role": "assistant", "_raw": [
            {"type": "thinking", "thinking": "", "signature": "sig=="},
            {"type": "tool_use", "id": "toolu_1", "name": "save_note", "input": {"cite": "a:1"}}]}],
            "usage": {"input_tokens": 3}, "deadline": 12.5, "writes": True}
        serde = agent._serde()
        self.assertEqual(state, serde.loads_typed(serde.dumps_typed(state)))


if __name__ == "__main__":
    unittest.main()
