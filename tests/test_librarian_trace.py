"""Traces of Librarian runs (docs/LIBRARIAN.md section 9): ids, counts and timings only."""
from __future__ import annotations

import contextlib
import unittest
from unittest import mock

from murmur.librarian import agent, trace
from murmur.llm.openai_compat import TransportError
from murmur.llm.provider import ChatResult
from tests.test_librarian import ScriptedProvider, call, library
from tests.test_librarian_approval import GateTest
from tests.test_search import UNITS, temp_home

QUESTION = "Which secret word does the zzqx keeper whisper?"


class TraceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(agent.decline_all)
        home = temp_home()
        self.home = home.__enter__()
        self.addCleanup(home.__exit__, None, None, None)
        self.doc, _ = library()


class RecordTests(TraceTest):
    def test_an_answer_is_traced_without_any_text(self) -> None:
        provider = ScriptedProvider([
            call("search_library", query="lighthouse keeper stairs"),
            lambda m, t: ChatResult(text=f"The keeper [{self.doc['id']}:0].",
                                    usage={"input_tokens": 120, "output_tokens": 30}),
        ])
        result = agent.ask(QUESTION, provider)
        runs = trace.recent()
        self.assertEqual(1, len(runs))
        run = runs[0]
        self.assertEqual("answered", run["status"])
        self.assertEqual(["search_library"], [s["tool"] for s in run["steps"]])
        self.assertEqual({"tool", "ms", "failed"}, set(run["steps"][0]))
        self.assertEqual(30, run["usage"]["output_tokens"])
        self.assertEqual(1, run["counts"]["citations"])
        self.assertIsNone(run["costUsd"], "ScriptedProvider is free here")
        self.assertIsNone(result["costUsd"])
        trace.close()
        agent.close()
        # Every file of librarian.db (the write-ahead log too): the run's checkpoint held
        # the question and passages while it ran; once answered, none of it remains.
        files = sorted(self.home.glob(trace.DB_NAME + "*"))
        self.assertTrue(files)
        for path in files:
            stored = path.read_bytes()
            for text in (QUESTION, "zzqx", UNITS[0], "lighthouse keeper stairs", "The keeper"):
                self.assertNotIn(text.encode(), stored, f"{text!r} in {path.name}")

    def test_a_paid_run_has_an_estimate(self) -> None:
        provider = ScriptedProvider([ChatResult(text="No idea.",
                                                usage={"input_tokens": 1000, "output_tokens": 500})] * 2)
        provider.cloud, provider.model = True, "claude-opus-5-5"
        result = agent.ask("Anything?", provider)
        self.assertAlmostEqual(result["costUsd"], trace.recent()[0]["costUsd"])
        self.assertGreater(result["costUsd"], 0.0)

    def test_a_failed_run_is_traced_with_its_error_class_only(self) -> None:
        def gone(messages, tools):
            raise TransportError("Claude could not be reached about zzqx.", status=503)

        with self.assertRaises(TransportError):
            agent.ask(QUESTION, ScriptedProvider([gone]))
        run = trace.recent()[0]
        self.assertEqual("error:TransportError:503", run["status"], "class and HTTP status only")
        self.assertNotIn("zzqx", repr(run))

    def test_old_runs_are_dropped(self) -> None:
        with mock.patch.object(trace, "KEEP", 3):
            for i in range(5):
                trace.record(f"r{i}", ScriptedProvider([]), "answered", 1.0, {}, [])
            self.assertEqual(3, len(trace.recent()))


class PausedRunTests(GateTest):
    def test_a_paused_and_resumed_question_is_one_row(self) -> None:
        provider = self.note_script()
        paused = agent.ask("Save a note", provider, writes=True)
        first = trace.recent()
        self.assertEqual(["needs_approval"], [r["status"] for r in first])
        agent.resume(paused["thread"], {"decision": "approve"}, provider)
        runs = trace.recent()
        self.assertEqual(1, len(runs))
        self.assertEqual("answered", runs[0]["status"])
        self.assertEqual(first[0]["started"], runs[0]["started"])
        self.assertEqual("approve", [s for s in runs[0]["steps"] if "approval" in s][0]["approval"])


class SpanTests(TraceTest):
    def test_spans_carry_names_and_counts_never_text(self) -> None:
        recorded: list[tuple[str, dict]] = []

        class Span:
            def __init__(self, name):
                self.attributes, self.name = {}, name

            def set_attribute(self, key, value):
                self.attributes[key] = value

        class Tracer:
            @contextlib.contextmanager
            def start_as_current_span(self, name, **options):
                span = Span(name)
                yield span
                recorded.append((name, span.attributes))

        fake = mock.Mock()
        fake.get_tracer.return_value = Tracer()
        provider = ScriptedProvider([call("search_library", query="lighthouse keeper stairs"),
                                     ChatResult(text="Answer.", usage={"input_tokens": 9})])
        with mock.patch.object(trace, "_otel", fake):
            agent.ask(QUESTION, provider)
        names = [name for name, _ in recorded]
        for expected in ("librarian.run", "librarian.model", "librarian.tool"):
            self.assertIn(expected, names)
        self.assertNotIn(QUESTION, repr(recorded))
        self.assertNotIn("lighthouse", repr(recorded))
        model = [a for n, a in recorded if n == "librarian.model"]
        self.assertEqual(9, model[-1]["librarian.input_tokens"])


class ApiTests(TraceTest):
    def test_runs_are_local_only_and_report_totals(self) -> None:
        from fastapi.testclient import TestClient
        from murmur import server

        trace.record("r1", ScriptedProvider([]), "answered", 1.0, {}, [])
        local = TestClient(server.app, client=("127.0.0.1", 5), base_url="http://127.0.0.1:8765")
        body = local.get("/api/librarian/runs").json()
        self.assertEqual(1, body["week"]["questions"])
        self.assertEqual("no-store", local.get("/api/librarian/runs").headers["cache-control"])
        with mock.patch.object(server, "PUBLIC", True), mock.patch.object(server, "TOKEN", "t" * 20):
            remote = TestClient(server.app, client=("192.168.1.30", 5), base_url="http://192.168.1.30:8765")
            remote.cookies.set("murmur_token", "t" * 20)
            self.assertEqual(403, remote.get("/api/librarian/runs").status_code)


if __name__ == "__main__":
    unittest.main()
