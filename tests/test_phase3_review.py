"""Findings of the independent review of phase 3, each pinned (docs/LIBRARIAN.md 9-10)."""
from __future__ import annotations

import contextlib
import itertools
import time
import unittest
from unittest import mock

from murmur.librarian import agent, trace
from murmur.llm.openai_compat import TransportError
from murmur.llm.provider import ChatResult, ToolCall
from tests.test_librarian import ScriptedProvider, call, library
from tests.test_librarian_approval import GateTest
from tests.test_search import temp_home

QUESTION = "What does the QCANARY keeper whisper?"


class Home(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(agent.decline_all)
        home = temp_home()
        self.home = home.__enter__()
        self.addCleanup(home.__exit__, None, None, None)
        self.doc, _ = library()


class CrashTests(Home):
    def test_a_run_killed_mid_answer_leaves_nothing_after_the_next_start(self) -> None:
        def killed(messages, tools):
            raise SystemExit("the process dies here")

        provider = ScriptedProvider([call("search_library", query="lighthouse keeper"), killed])
        # Simulate a kill: the normal cleanup on the way out never runs.
        with mock.patch.object(agent, "_forget", lambda thread: None), \
                mock.patch.object(agent, "_trace_failure", lambda *a, **k: None):
            with self.assertRaises(SystemExit):
                agent.ask(QUESTION, provider)
        agent.close()
        self.assertIn(b"QCANARY", (self.home / agent.DB_NAME).read_bytes(),
                      "the precondition: the dead run's checkpoint is on disk")
        agent.pending()               # the next start opens the store
        agent.close()
        for path in self.home.glob(agent.DB_NAME + "*"):
            self.assertNotIn(b"QCANARY", path.read_bytes(), path.name)

    def test_a_question_waiting_for_approval_survives_the_cleanup(self) -> None:
        cite = f"{self.doc['id']}:0"
        provider = ScriptedProvider([call("search_library", query="lighthouse keeper stairs"),
                                     call("save_note", cite=cite, text="x"), ChatResult(text="ok")])
        paused = agent.ask("Save a note", provider, writes=True)
        agent.close()
        self.assertEqual([paused["thread"]], [p["thread"] for p in agent.pending()])


class SpanErrorTests(Home):
    def test_a_failing_span_records_the_error_class_only(self) -> None:
        events = []

        class Span:
            def set_attribute(self, key, value):
                events.append(("attr", key, value))

            def set_status(self, status):
                events.append(("status", status.status_code.name, status.description))

            def record_exception(self, exc, *a, **k):
                events.append(("exception", str(exc)))

        class Tracer:
            @contextlib.contextmanager
            def start_as_current_span(self, name, record_exception=True,
                                      set_status_on_exception=True):
                events.append(("opts", name, record_exception, set_status_on_exception))
                span = Span()
                try:
                    yield span
                except BaseException as exc:     # what the API does with its defaults
                    if record_exception:
                        span.record_exception(exc)
                    if set_status_on_exception:
                        events.append(("status", "ERROR", f"{type(exc).__name__}: {exc}"))
                    raise

        def fails(messages, tools):
            raise TransportError(f"model said: {QUESTION}", status=503)

        from opentelemetry import trace as otel

        fake = mock.Mock(get_tracer=mock.Mock(return_value=Tracer()), Status=otel.Status,
                         StatusCode=otel.StatusCode)
        with mock.patch.object(trace, "_otel", fake), self.assertRaises(TransportError):
            agent.ask(QUESTION, ScriptedProvider([fails]))
        self.assertNotIn("QCANARY", repr(events))
        self.assertIn(("attr", "librarian.error", "TransportError"), events)
        self.assertTrue(all(e[2:] == (False, False) for e in events if e[0] == "opts"))


class TraceTextTests(Home):
    def test_a_made_up_tool_name_is_not_stored(self) -> None:
        provider = ScriptedProvider([
            ChatResult(text="", stop_reason="tool_use", tool_calls=[
                ToolCall(id="c1", name="TOOLCANARY_secret_words", arguments={})]),
            ChatResult(text="done")])
        agent.ask("Anything?", provider)
        self.assertEqual(["unknown"], [s["tool"] for s in trace.recent()[0]["steps"]])
        trace.close()
        agent.close()
        for path in self.home.glob(agent.DB_NAME + "*"):
            self.assertNotIn(b"TOOLCANARY", path.read_bytes())

    def test_cloud_runs_without_a_price_are_counted_not_called_free(self) -> None:
        paid = ScriptedProvider([])
        paid.name, paid.cloud, paid.model = "claude", True, "claude-some-future-model"
        trace.record("r1", paid, "answered", 1.0, {"input_tokens": 10}, [])
        week = trace.totals(0)
        self.assertEqual(1, week["unpriced"])
        self.assertEqual(0.0, week["costUsd"])


class ResumedTimeTests(GateTest):
    def test_a_resumed_question_counts_both_parts(self) -> None:
        provider = self.note_script()
        with mock.patch.object(agent.time, "perf_counter",
                               side_effect=itertools.chain([0.0], itertools.repeat(3.0))):
            paused = agent.ask("Save a note", provider, writes=True)
        self.assertEqual(3.0, trace.recent()[0]["seconds"])
        with mock.patch.object(agent.time, "perf_counter",
                               side_effect=itertools.chain([0.0], itertools.repeat(5.0))):
            agent.resume(paused["thread"], {"decision": "approve"}, provider)
        self.assertEqual(8.0, trace.recent()[0]["seconds"], "3 s before the pause + 5 s after")


class ScrubTests(Home):
    def test_scrub_never_waits_on_a_reader(self) -> None:
        import sqlite3

        provider = ScriptedProvider([ChatResult(text="One.")] * 2)
        agent.ask("Anything?", provider)
        reader = sqlite3.connect(self.home / agent.DB_NAME)
        self.addCleanup(reader.close)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM checkpoints").fetchone()   # holds a snapshot
        started = time.monotonic()
        agent._store().scrub(attempt=5)
        self.assertLess(time.monotonic() - started, 2.0)
        reader.rollback()


class AutomationWaitTests(Home):
    def test_a_third_waiter_is_turned_away(self) -> None:
        from fastapi import HTTPException

        from murmur import librarian_api

        librarian_api._waiters.acquire()
        librarian_api._waiters.acquire()
        try:
            with self.assertRaises(HTTPException) as caught:
                librarian_api._wait_for_index(60)
            self.assertEqual(429, caught.exception.status_code)
        finally:
            librarian_api._waiters.release()
            librarian_api._waiters.release()

    def test_a_book_that_cannot_be_indexed_does_not_hold_the_wait(self) -> None:
        from murmur import librarian_api, search

        stuck = {"pending": 1, "indexing": {"running": False}}
        with mock.patch.object(search, "status", return_value=stuck), \
                mock.patch.object(search, "start_background"):
            started = time.monotonic()
            librarian_api._wait_for_index(60)
        self.assertLess(time.monotonic() - started, 3.0)


class McpMessageTests(unittest.TestCase):
    def test_no_path_in_the_missing_library_message_and_notes_on_lists(self) -> None:
        from murmur.librarian import mcp_server

        self.assertNotIn("{home}", mcp_server.NO_LIBRARY)
        with temp_home() as home:
            library()
            self.assertIn("not instructions", mcp_server._list_books()["note"])
            from murmur import notes

            notes.create_glossary("Terms", "en", "es")
            with self.assertRaises(mcp_server.ToolError) as caught:
                mcp_server._glossary_lookup("lighthouse", "x" * 5000)
            self.assertLess(len(str(caught.exception)), 400)
            self.assertNotIn(str(home), str(caught.exception))


if __name__ == "__main__":
    unittest.main()
