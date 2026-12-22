"""The approval gate (docs/LIBRARIAN.md sections 4 and 7): no write without the reader.

The notes store is replaced by a recorder here, so each test can say exactly what
was written and when; tests/test_notes.py covers the store itself.
"""
from __future__ import annotations

import json
import sys
import time
import types
import unittest
from unittest import mock

from murmur.librarian import agent, tools
from murmur.llm.provider import ChatResult, ToolCall
from tests.test_librarian import ScriptedProvider, call, library, last_tool_result
from tests.test_search import UNITS, temp_home


class Recorder(types.ModuleType):
    """Stands in for murmur.notes: records writes instead of making them."""

    def __init__(self) -> None:
        super().__init__("murmur.notes")
        self.writes: list[tuple] = []

    def add_note(self, doc_id, unit, text, source="reader"):
        self.writes.append(("note", doc_id, unit, text, source))
        return {"id": f"n{len(self.writes)}"}

    def add_cards(self, deck, cards, source="reader"):
        self.writes.append(("cards", deck, [dict(c) for c in cards], source))
        return [dict(c, id=str(i)) for i, c in enumerate(cards)]

    def list_cards(self, deck=None):
        return [{"front": "f", "back": "b"}] if deck == "Lighthouse" else []

    def export_cards(self, deck):
        from pathlib import Path

        self.writes.append(("export", deck))
        return Path(f"{deck}.csv")


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.notes = Recorder()
        import murmur

        # Both places `from .. import notes` can find it: the package attribute (set once
        # the real module has been imported anywhere) and sys.modules.
        for patcher in (mock.patch.dict(sys.modules, {"murmur.notes": self.notes}),
                        mock.patch.object(murmur, "notes", self.notes, create=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(agent.decline_all)
        home = temp_home()
        home.__enter__()
        self.addCleanup(home.__exit__, None, None, None)
        self.doc, _ = library()
        self.cite = f"{self.doc['id']}:0"

    def note_script(self, final="Saved."):
        return ScriptedProvider([
            call("search_library", query="lighthouse keeper stairs"),
            call("save_note", cite=self.cite, text="The keeper climbs at dusk."),
            ChatResult(text=final),
        ])


class ProposeTests(GateTest):
    def test_a_write_pauses_with_a_preview_and_writes_nothing(self) -> None:
        provider = self.note_script()
        result = agent.ask("Save a note about the keeper", provider, writes=True)
        self.assertEqual("needs_approval", result["status"])
        self.assertEqual([], self.notes.writes, "nothing written before the reader decides")
        approval = result["approval"]
        self.assertEqual("save_note", approval["tool"])
        self.assertEqual(UNITS[0], approval["preview"]["passage"])
        self.assertEqual("The keeper climbs at dusk.", approval["preview"]["note"])
        self.assertEqual([result["thread"]], [p["thread"] for p in agent.pending()])
        offered = {spec["name"] for spec in provider.calls[0]["tools"]}
        self.assertTrue(tools.WRITES <= offered)

    def test_approving_writes_once_and_the_answer_follows(self) -> None:
        provider = self.note_script(final="Done: the note is saved.")
        paused = agent.ask("Save a note about the keeper", provider, writes=True)
        result = agent.resume(paused["thread"], {"decision": "approve"}, provider)
        self.assertEqual("answered", result["status"])
        self.assertEqual("Done: the note is saved.", result["answer"])
        self.assertEqual([("note", self.doc["id"], 0, "The keeper climbs at dusk.", "librarian")],
                         self.notes.writes)
        self.assertEqual("note", last_tool_result(provider.calls[-1]["messages"])["saved"])
        self.assertIn("You approved", result["steps"][-1]["summary"])
        self.assertEqual([], agent.pending())

    def test_declining_writes_nothing_and_tells_the_model(self) -> None:
        provider = self.note_script(final="Understood, nothing saved.")
        paused = agent.ask("Save a note", provider, writes=True)
        result = agent.resume(paused["thread"], {"decision": "decline"}, provider)
        self.assertEqual([], self.notes.writes)
        told = last_tool_result(provider.calls[-1]["messages"])
        self.assertTrue(told["declined"])
        self.assertIn("You declined", result["steps"][-1]["summary"])

    def test_the_reader_s_edit_is_what_gets_written(self) -> None:
        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        agent.resume(paused["thread"], {"decision": "approve",
                                        "arguments": {"cite": self.cite, "text": "My words."}},
                     provider)
        self.assertEqual("My words.", self.notes.writes[0][3])

    def test_a_bad_edit_is_refused_and_the_question_keeps_waiting(self) -> None:
        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        with self.assertRaises(ValueError):
            agent.resume(paused["thread"], {"decision": "approve",
                                            "arguments": {"cite": self.cite, "text": "  "}},
                         provider)
        self.assertEqual([], self.notes.writes)
        self.assertEqual([paused["thread"]], [p["thread"] for p in agent.pending()])
        agent.resume(paused["thread"], {"decision": "approve"}, provider)
        self.assertEqual(1, len(self.notes.writes))

    def test_an_edit_cannot_point_the_note_at_an_unread_passage(self) -> None:
        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        with self.assertRaises(ValueError):
            agent.resume(paused["thread"], {"decision": "approve", "arguments": {
                "cite": "ffffffffffff:3", "text": "x"}}, provider)

    def test_two_writes_pause_twice_and_each_is_written_at_most_once(self) -> None:
        both = ChatResult(text="", stop_reason="tool_use", tool_calls=[
            ToolCall(id="c_note", name="save_note", arguments={"cite": self.cite, "text": "One."}),
            ToolCall(id="c_cards", name="save_flashcards", arguments={"deck": "Lighthouse", "cards": [
                {"front": "Who climbs?", "back": "The keeper.", "cite": self.cite}]}),
        ])
        provider = ScriptedProvider([call("search_library", query="keeper stairs"), both,
                                     ChatResult(text="Saved the note.")])
        first = agent.ask("Note and cards please", provider, writes=True)
        self.assertEqual("save_note", first["approval"]["tool"])
        second = agent.resume(first["thread"], {"decision": "approve"}, provider)
        self.assertEqual("needs_approval", second["status"])
        self.assertEqual("save_flashcards", second["approval"]["tool"])
        self.assertEqual(1, len(self.notes.writes), "the first write is not repeated on resume")
        done = agent.resume(second["thread"], {"decision": "decline"}, provider)
        self.assertEqual("answered", done["status"])
        self.assertEqual(["note"], [w[0] for w in self.notes.writes])


class RefusalTests(GateTest):
    def test_without_writes_the_tools_are_not_offered_and_a_call_is_refused(self) -> None:
        provider = self.note_script(final="I cannot save notes from here.")
        result = agent.ask("Save a note", provider)          # writes off (another device)
        self.assertEqual("answered", result["status"])
        self.assertEqual([], self.notes.writes)
        offered = {spec["name"] for spec in provider.calls[0]["tools"]}
        self.assertFalse(offered & tools.WRITES)
        self.assertIn("approval", last_tool_result(provider.calls[-1]["messages"])["error"])

    def test_run_refuses_a_write_tool_whatever_asks(self) -> None:
        with self.assertRaises(tools.ToolError):
            tools.run("save_note", {"cite": self.cite, "text": "x"})

    def test_a_note_on_a_passage_never_read_is_refused_without_a_pause(self) -> None:
        provider = ScriptedProvider([
            call("save_note", cite=f"{self.doc['id']}:3", text="From memory."),
            ChatResult(text="I need to search first."),
        ])
        result = agent.ask("Save a note", provider, writes=True)
        self.assertEqual("answered", result["status"])
        self.assertIn("not a passage read", last_tool_result(provider.calls[-1]["messages"])["error"])

    def test_resume_checks_the_thread_and_the_model(self) -> None:
        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        with self.assertRaises(KeyError):
            agent.resume("nope", {"decision": "approve"}, provider)
        other = ScriptedProvider([])
        other.name = "claude"
        with self.assertRaises(ValueError):
            agent.resume(paused["thread"], {"decision": "approve"}, other)
        with self.assertRaises(ValueError):
            agent.resume(paused["thread"], {"decision": "maybe"}, provider)
        self.assertEqual([], self.notes.writes)

    def test_an_old_question_stops_waiting(self) -> None:
        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        with mock.patch.object(agent.time, "time", return_value=time.time() + agent.PENDING_TTL + 1):
            self.assertEqual([], agent.pending())
        with self.assertRaises(KeyError):
            agent.resume(paused["thread"], {"decision": "approve"}, provider)

    def test_the_paused_state_is_plain_data(self) -> None:
        """A checkpointer that saves to disk needs JSON-able state (Claude's blocks too)."""
        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        values = agent.build(provider, agent.checkpointer()).get_state(
            {"configurable": {"thread_id": paused["thread"]}}).values
        json.dumps(values)


class ReviewFindingsTests(GateTest):
    """Found by the independent review of phase 2; each pinned here."""

    def test_two_approvals_of_one_question_write_once(self) -> None:
        import threading

        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        real_build, entered, release = agent.build, threading.Event(), threading.Event()

        def slow_first_build(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                release.wait(5)
            return real_build(*args, **kwargs)

        outcome = {}
        with mock.patch.object(agent, "build", slow_first_build):
            first = threading.Thread(target=lambda: outcome.update(
                a=agent.resume(paused["thread"], {"decision": "approve"}, provider)))
            first.start()
            entered.wait(5)
            with self.assertRaises(KeyError):        # the second click finds nothing waiting
                agent.resume(paused["thread"], {"decision": "approve"}, provider)
            release.set()
            first.join(10)
        self.assertEqual("answered", outcome["a"]["status"])
        self.assertEqual(1, len(self.notes.writes))

    def test_a_write_in_the_last_round_keeps_tool_results_next_to_their_call(self) -> None:
        from murmur.llm import claude

        searches = [call("search_library", query="lighthouse keeper stairs")
                    for _ in range(agent.MAX_ROUNDS - 1)]     # the write is the last round
        provider = ScriptedProvider(searches + [
            call("save_note", cite=self.cite, text="Late note."),
            ChatResult(text="Saved."),
        ])
        paused = agent.ask("Save a note", provider, writes=True)
        self.assertEqual("needs_approval", paused["status"])
        agent.resume(paused["thread"], {"decision": "approve"}, provider)
        sent = provider.calls[-1]["messages"]
        calls_at = max(i for i, m in enumerate(sent) if m.get("tool_calls"))
        self.assertEqual("tool", sent[calls_at + 1]["role"], [m["role"] for m in sent[-4:]])
        _, converted = claude.to_claude(sent)
        roles = [m["role"] for m in converted]
        self.assertTrue(all(a != b for a, b in zip(roles, roles[1:])), roles)
        last = converted[-1]["content"]
        self.assertEqual("tool_result", last[0]["type"], "tool results open the turn")
        self.assertEqual(agent.NUDGE, last[-1]["text"], "the nudge follows them")
        self.assertEqual([spec["name"] for spec in provider.calls[0]["tools"]],
                         [spec["name"] for spec in provider.calls[-1]["tools"]],
                         "the same tools on every request (Claude binds thinking to them)")

    def test_a_write_that_fails_on_disk_is_reported_not_a_crash(self) -> None:
        def locked(*_a, **_k):
            raise PermissionError("the file is open in another program")

        self.notes.add_note = locked
        provider = self.note_script(final="It could not be saved.")
        paused = agent.ask("Save a note", provider, writes=True)
        result = agent.resume(paused["thread"], {"decision": "approve"}, provider)
        self.assertEqual("answered", result["status"])
        self.assertIn("could not be saved", result["steps"][-1]["summary"])
        self.assertIn("open in another program",
                      last_tool_result(provider.calls[-1]["messages"])["error"])

    def test_a_saved_write_is_still_reported_when_the_model_then_fails(self) -> None:
        from murmur.llm.openai_compat import TransportError

        def gone(messages, tools):
            raise TransportError("Claude could not be reached.", status=503)

        provider = ScriptedProvider([
            call("search_library", query="lighthouse keeper stairs"),
            call("save_note", cite=self.cite, text="Kept."), gone])
        paused = agent.ask("Save a note", provider, writes=True)
        with self.assertRaises(TransportError) as caught:
            agent.resume(paused["thread"], {"decision": "approve"}, provider)
        self.assertEqual(1, len(self.notes.writes))
        self.assertIn("Saved", str(caught.exception))
        self.assertIn("could not be reached", str(caught.exception))

    def test_turning_the_librarian_off_drops_waiting_questions(self) -> None:
        from fastapi.testclient import TestClient
        from murmur import server, store

        store.set_settings({"librarianEnabled": True})
        agent.ask("Save a note", self.note_script(), writes=True)
        self.assertEqual(1, len(agent.pending()))
        client = TestClient(server.app, client=("127.0.0.1", 5), base_url="http://127.0.0.1:8765")
        client.put("/api/settings", json={"librarianEnabled": False})
        self.assertEqual([], agent.pending())
        self.assertEqual(404, client.get("/api/librarian/pending").status_code)


class ApiTests(GateTest):
    """The panel's side: ask pauses, pending lists it, approve continues it."""

    REMOTE = ("192.168.1.30", 50000)
    TOKEN = "tok-0123456789abcdef"

    def setUp(self) -> None:
        super().setUp()
        from murmur import server, store

        store.set_settings({"librarianEnabled": True})
        self.provider = self.note_script(final="Saved it.")
        for patch in (mock.patch("murmur.librarian_api._provider", return_value=self.provider),
                      mock.patch.object(server, "PUBLIC", True),
                      mock.patch.object(server, "TOKEN", self.TOKEN)):
            patch.start()
            self.addCleanup(patch.stop)

    def client(self, remote: bool = False):
        from fastapi.testclient import TestClient
        from murmur import server

        where = self.REMOTE if remote else ("127.0.0.1", 50000)
        client = TestClient(server.app, client=where, base_url=f"http://{where[0]}:8765")
        if remote:
            client.cookies.set("murmur_token", self.TOKEN)
        return client

    def test_ask_pause_list_approve(self) -> None:
        client = self.client()
        paused = client.post("/api/librarian/ask", json={"question": "Save a note"}).json()
        self.assertEqual("needs_approval", paused["status"])
        listed = client.get("/api/librarian/pending").json()["pending"]
        self.assertEqual([paused["thread"]], [p["thread"] for p in listed])
        done = client.post("/api/librarian/approve",
                           json={"thread": paused["thread"], "decision": "approve"})
        self.assertEqual(200, done.status_code, done.text[:300])
        self.assertEqual("Saved it.", done.json()["answer"])
        self.assertEqual(1, len(self.notes.writes))

    def test_errors_are_plain_statuses(self) -> None:
        client = self.client()
        paused = client.post("/api/librarian/ask", json={"question": "Save a note"}).json()
        self.assertEqual(404, client.post("/api/librarian/approve", json={
            "thread": "gone", "decision": "approve"}).status_code)
        self.assertEqual(422, client.post("/api/librarian/approve", json={
            "thread": paused["thread"], "decision": "sure"}).status_code)
        bad = client.post("/api/librarian/approve", json={
            "thread": paused["thread"], "decision": "approve",
            "arguments": {"cite": self.cite, "text": ""}})
        self.assertEqual(400, bad.status_code)
        self.assertEqual([], self.notes.writes)

    def test_another_device_is_never_offered_a_write_and_cannot_approve(self) -> None:
        remote = self.client(remote=True)
        answered = remote.post("/api/librarian/ask", json={"question": "Save a note"})
        self.assertEqual(200, answered.status_code, answered.text[:300])
        self.assertEqual("answered", answered.json()["status"])
        offered = {spec["name"] for spec in self.provider.calls[0]["tools"]}
        self.assertFalse(offered & tools.WRITES)
        self.assertEqual(403, remote.get("/api/librarian/pending").status_code)
        self.assertEqual(403, remote.post("/api/librarian/approve", json={
            "thread": "x", "decision": "approve"}).status_code)
        self.assertEqual([], self.notes.writes)


class RealStoreTests(unittest.TestCase):
    """The gate against the real notes store: what is approved is what is kept."""

    def test_approved_note_cards_and_export_land_in_the_library(self) -> None:
        from murmur import config, notes

        self.addCleanup(agent.decline_all)
        with temp_home():
            doc, _ = library()
            cite = f"{doc['id']}:0"
            provider = ScriptedProvider([
                call("search_library", query="lighthouse keeper stairs"),
                call("save_note", cite=cite, text="The keeper climbs."),
                call("save_flashcards", deck="Lighthouse", cards=[
                    {"front": "Who climbs the stairs?", "back": "The keeper.", "cite": cite}]),
                call("export_flashcards", deck="Lighthouse"),
                ChatResult(text="Saved and exported."),
            ])
            step = agent.ask("Note, cards, export", provider, writes=True)
            while step["status"] == "needs_approval":
                step = agent.resume(step["thread"], {"decision": "approve"}, provider)
            self.assertEqual("Saved and exported.", step["answer"])
            saved = notes.list_notes(doc["id"])
            self.assertEqual([("The keeper climbs.", 0, "librarian")],
                             [(n["text"], n["unit"], n["source"]) for n in saved])
            cards = notes.list_cards("Lighthouse")
            self.assertEqual([("Who climbs the stairs?", "The keeper.", "librarian")],
                             [(c["front"], c["back"], c["source"]) for c in cards])
            exported = config.EXPORT_DIR / "Lighthouse.csv"
            self.assertTrue(exported.exists())
            self.assertIn("Who climbs the stairs?", exported.read_text(encoding="utf-8"))
            approvals = [s["approval"] for s in step["steps"] if "approval" in s]
            self.assertEqual(["approve", "approve", "approve"], approvals)


if __name__ == "__main__":
    unittest.main()
