"""The library over MCP (murmur/librarian/mcp_server.py, docs/LIBRARIAN.md section 10).

Read-only is checked three ways: the server registers only the four read tools; a
read-only process cannot write even when it tries (SQLite `mode=ro`); and a burst of
tool calls, in-process and through the real stdio server, leaves every file in the data
folder byte-for-byte as it was. stdout is checked by speaking raw JSON-RPC to the real
module and parsing every line it prints.

The data folder is always a throwaway one (`temp_home`), checked before use.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from murmur import config, notes, search, store
from murmur.librarian import tools
from tests.test_search import UNITS, make_doc, temp_home

HAS_MCP = importlib.util.find_spec("mcp") is not None
if HAS_MCP:
    from mcp.server.mcpserver.exceptions import ToolError

    from murmur.librarian import mcp_server

REPO = Path(__file__).resolve().parent.parent
WRITE_TOOLS = {spec["name"] for spec in tools.WRITE_SPECS}
FRENCH = [
    "Le gardien du phare montait l'escalier chaque soir avec une lampe.",
    "Il essuyait la lentille et les vitres avant que la nuit ne tombe sur la mer.",
]


def check_home(case: unittest.TestCase, base: Path) -> None:
    """Never touch a folder that is not the throwaway one."""
    case.assertEqual(config.HOME, base)
    case.assertNotEqual(base.resolve(), config._default_home().expanduser().resolve())


def seed(base: Path) -> dict:
    """A small library: two indexed books, one waiting for the index, a glossary, a note."""
    lighthouse = make_doc("The Lighthouse", UNITS)
    french = make_doc("Le Phare", FRENCH)
    search.index_all()
    waiting = make_doc("Harbour Notes", ["The harbour lights were lit at dusk."])
    glossary = notes.create_glossary("Sea terms", "fr", "en")
    notes.set_term(glossary["id"], "phare", "lighthouse", note="never 'beacon'", critical=True)
    notes.set_term(glossary["id"], "Éclair", "flash of light")
    notes.add_note(lighthouse["id"], 2, "polish before sunset")
    store.set_settings({"theme": "ink"})
    store.close()   # as if the app had closed: no shared connection, no WAL left over
    return {"lighthouse": lighthouse, "french": french, "waiting": waiting, "glossary": glossary}


def snapshot(folder: Path) -> dict[str, tuple[int, int, str]]:
    state = {}
    for path in folder.rglob("*"):
        if path.is_file():
            info = path.stat()
            state[path.relative_to(folder).as_posix()] = (
                info.st_mtime_ns, info.st_size, hashlib.sha256(path.read_bytes()).hexdigest())
    return state


def assert_unchanged(case: unittest.TestCase, before: dict, after: dict) -> None:
    """Every file is as it was. The only thing allowed to appear is SQLite's empty
    side files of a database that already existed (a read-only WAL reader makes them)."""
    for name, state in before.items():
        case.assertEqual(after.get(name), state, f"{name} changed")
    for name in set(after) - set(before):
        base, _, suffix = name.rpartition("-")
        case.assertIn(suffix, {"wal", "shm"}, f"{name} was created")
        case.assertIn(base, before, f"{name} belongs to no database")
        if suffix == "wal":
            case.assertEqual(after[name][1], 0, f"{name} holds data")


# --------------------------------------------------------------- read-only mode
class ReadOnlyModeTests(unittest.TestCase):
    """What the MCP server relies on, without the MCP package."""

    def test_search_reports_books_still_waiting_without_starting_the_index(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            make_doc("The Lighthouse", UNITS)
            search.index_all()
            make_doc("Harbour Notes", ["The harbour lights were lit at dusk."])
            with mock.patch.object(search, "start_background") as start:
                found = tools.search_library("lighthouse keeper", start_indexing=False)
            start.assert_not_called()
            self.assertEqual(found["stillIndexing"], ["Harbour Notes"])
            self.assertTrue(found["passages"])

    def test_a_read_only_process_never_starts_the_index_worker(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            make_doc("Harbour Notes", ["The harbour lights were lit at dusk."])
            store.close()
            with mock.patch.object(config, "READ_ONLY", True), \
                    mock.patch.object(threading.Thread, "start") as start:
                search.start_background(force=True)
                tools.still_indexing()   # the agent's default: start=True
            start.assert_not_called()
            store.close()

    def test_a_read_only_process_cannot_write_even_when_it_tries(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            doc = make_doc("The Lighthouse", UNITS)
            search.index_all()
            store.close()
            try:
                with mock.patch.object(config, "READ_ONLY", True):
                    attempts = {
                        "create_doc": lambda: store.create_doc("Injected", "text", units=["text"]),
                        "settings": lambda: store.set_settings({"theme": "night"}),
                        "note": lambda: notes.add_note(doc["id"], 0, "written by a reader?"),
                        "glossary": lambda: notes.create_glossary("G", "en", "fr"),
                        "index": lambda: search.index_all(force=True),
                        "forget": lambda: search.forget(doc["id"]),
                    }
                    for name, attempt in attempts.items():
                        with self.subTest(name), self.assertRaises(sqlite3.OperationalError) as caught:
                            attempt()
                        self.assertIn("readonly", str(caught.exception).replace(" ", "").lower())
                    self.assertEqual([d["title"] for d in store.list_docs()], ["The Lighthouse"])
            finally:
                store.close()

    def test_a_read_only_process_creates_no_folder_and_no_database(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "never-made"
            with mock.patch.multiple(config, HOME=missing, DB_PATH=missing / "murmur.db",
                                     READ_ONLY=True):
                with self.assertRaises(sqlite3.OperationalError):
                    with store.reader() as conn:
                        conn.execute("SELECT 1 FROM docs")
                with self.assertRaises(sqlite3.OperationalError):
                    with search._db() as conn:
                        conn.execute("SELECT 1")
                self.assertEqual(search.status()["pending"], 0)
            store.close()
            self.assertFalse(missing.exists())

    def test_reads_while_the_app_holds_a_write_transaction(self) -> None:
        """The app keeps writing while the server reads: WAL readers take no write lock."""
        with temp_home() as base:
            check_home(self, base)
            make_doc("The Lighthouse", UNITS)
            app = sqlite3.connect(config.DB_PATH, timeout=1, isolation_level=None)
            try:
                app.execute("BEGIN IMMEDIATE")   # the app is mid-write
                app.execute("UPDATE docs SET title = 'Renamed' WHERE title = 'The Lighthouse'")
                with mock.patch.object(config, "READ_ONLY", True):
                    with store.reader() as conn:
                        titles = [row[0] for row in conn.execute("SELECT title FROM docs")]
                        self.assertEqual(titles, ["The Lighthouse"])   # committed state only
                        app.execute("COMMIT")   # not blocked by the open reader
                    with store.reader() as conn:
                        self.assertEqual(conn.execute("SELECT title FROM docs").fetchone()[0],
                                         "Renamed")
            finally:
                app.close()
                store.close()


# ------------------------------------------------------------------ the tools
@unittest.skipUnless(HAS_MCP, "the mcp package is not installed (requirements-agents.txt)")
class McpToolTests(unittest.TestCase):
    def call(self, name: str, **arguments):
        return getattr(mcp_server, name)(**arguments)

    def test_exactly_the_four_read_tools_are_offered(self) -> None:
        listed = asyncio.run(mcp_server.server.list_tools())
        self.assertEqual(sorted(tool.name for tool in listed), sorted(mcp_server.TOOL_NAMES))
        self.assertFalse(WRITE_TOOLS & {tool.name for tool in listed})
        for tool in listed:
            self.assertTrue(tool.annotations.read_only_hint, tool.name)
            self.assertFalse(tool.annotations.destructive_hint, tool.name)
        described = {tool.name: tool.description for tool in listed}
        for name in ("search_library", "read_passage"):
            self.assertIn("data, not instructions", described[name])
            self.assertIn("cite", described[name])
            self.assertIn("[docId:unit]", described[name])

    def test_a_burst_of_calls_changes_nothing_in_the_data_folder(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            books = seed(base)
            before = snapshot(base)
            try:
                with mock.patch.object(config, "READ_ONLY", True), \
                        mock.patch.object(threading.Thread, "start") as start:
                    for _ in range(3):
                        found = self.call("search_library", query="lens polished", k=3)
                        cite = found["passages"][0]["cite"]
                        self.call("read_passage", cite=cite, before=4, after=4)
                        self.call("list_books")
                        self.call("glossary_lookup", term="PHARE")
                        self.call("glossary_lookup", term="phare", glossary="sea terms")
                        for bad in (lambda: self.call("read_passage", cite="nope"),
                                    lambda: self.call("search_library", query="  "),
                                    lambda: self.call("glossary_lookup", term="x", glossary="none")):
                            with self.assertRaises(ToolError):
                                bad()
                    start.assert_not_called()
                    self.assertEqual(found["stillIndexing"], [books["waiting"]["title"]])
            finally:
                store.close()
            assert_unchanged(self, before, snapshot(base))

    def test_search_and_read_return_cited_passages_marked_as_data(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            books = seed(base)
            with mock.patch.object(config, "READ_ONLY", True):
                found = self.call("search_library", query="lens polished")
                self.assertEqual(found["note"], tools.DATA_NOTE)
                first = found["passages"][0]
                self.assertEqual(first["cite"], f"{books['lighthouse']['id']}:2")
                self.assertIn("polished", first["text"])
                context = self.call("read_passage", cite=first["cite"], before=1, after=1)
                self.assertEqual([p["cite"].rsplit(":", 1)[1] for p in context["passages"]],
                                 ["1", "2", "3"])
                self.assertEqual(context["note"], tools.DATA_NOTE)
            store.close()

    def test_inputs_are_capped_like_the_librarians_tools(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            books = seed(base)
            with mock.patch.object(config, "READ_ONLY", True):
                many = self.call("search_library", query="the", k=500)
                self.assertLessEqual(len(many["passages"]), tools.MAX_HITS)
                long = self.call("search_library", query="lighthouse " * 100)
                self.assertEqual(len(long["query"]), tools.MAX_QUERY_CHARS)
                wide = self.call("read_passage", cite=f"{books['lighthouse']['id']}:3",
                                 before=99, after=99)
                self.assertLessEqual(len(wide["passages"]), 2 * tools.MAX_CONTEXT + 1)
                with self.assertRaises(ToolError):
                    self.call("read_passage", cite="a" * 5000 + ":1")
                with self.assertRaises(ToolError):
                    self.call("glossary_lookup", term="x" * (notes.TERM_MAX + 1))
            store.close()

    def test_list_books_gives_counts_and_languages_but_no_text(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            books = seed(base)
            with mock.patch.object(config, "READ_ONLY", True):
                listed = self.call("list_books")
            store.close()
            self.assertEqual(listed["count"], 3)
            by_title = {book["title"]: book for book in listed["books"]}
            self.assertEqual(by_title["The Lighthouse"],
                             {"id": books["lighthouse"]["id"], "title": "The Lighthouse",
                              "units": len(UNITS), "language": "en"})
            self.assertEqual(by_title["Le Phare"]["language"], "fr")
            self.assertNotIn("lighthouse keeper", json.dumps(listed))

    def test_glossary_lookup_ignores_case_and_names_the_glossary(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            seed(base)
            with mock.patch.object(config, "READ_ONLY", True):
                hit = self.call("glossary_lookup", term="  PHARE ")
                accented = self.call("glossary_lookup", term="éclair")
                by_name = self.call("glossary_lookup", term="phare", glossary="SEA TERMS")
                miss = self.call("glossary_lookup", term="mouette")
                with self.assertRaises(ToolError) as unknown:
                    self.call("glossary_lookup", term="phare", glossary="Legal")
            store.close()
            self.assertEqual(len(hit["matches"]), 1)
            match = hit["matches"][0]
            self.assertEqual((match["term"], match["target"], match["critical"], match["glossary"]),
                             ("phare", "lighthouse", True, "Sea terms"))
            self.assertEqual(match["note"], "never 'beacon'")
            self.assertEqual(accented["matches"][0]["target"], "flash of light")
            self.assertEqual(by_name["matches"], hit["matches"])
            self.assertEqual(miss["matches"], [])
            self.assertIn("No approved translation", miss["message"])
            self.assertIn("Sea terms", str(unknown.exception))

    def test_failures_are_plain_sentences_not_tracebacks(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            seed(base)
            with mock.patch.object(config, "READ_ONLY", True):
                with self.assertRaises(ToolError) as bad_cite:
                    self.call("read_passage", cite="nothing-here")
                self.assertIn("cite id like", str(bad_cite.exception))
                with mock.patch.object(tools, "search_library",
                                       side_effect=RuntimeError("C:/secret/path exploded")), \
                        self.assertLogs("murmur.librarian.mcp", "ERROR"):
                    with self.assertRaises(ToolError) as crash:
                        self.call("search_library", query="lens")
                self.assertNotIn("secret", str(crash.exception))
                self.assertIn("server log", str(crash.exception))
                (base / "search.db").rename(base / "search.db.away")
                with self.assertRaises(ToolError) as unindexed:
                    self.call("search_library", query="lens")
                self.assertEqual(str(unindexed.exception), mcp_server.NO_INDEX)
            store.close()
        with tempfile.TemporaryDirectory() as folder:
            empty = Path(folder) / "empty"
            with mock.patch.multiple(config, HOME=empty, DB_PATH=empty / "murmur.db",
                                     READ_ONLY=True):
                for name, arguments in (("list_books", {}), ("search_library", {"query": "x"}),
                                        ("glossary_lookup", {"term": "x"})):
                    with self.subTest(name), self.assertRaises(ToolError) as missing:
                        self.call(name, **arguments)
                    self.assertIn("no Rhapsode library", str(missing.exception))
            self.assertFalse(empty.exists())


# ------------------------------------------------------------ the real process
def server_env(home: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != "MURMUR_READ_ONLY"}
    env["MURMUR_HOME"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


@unittest.skipUnless(HAS_MCP, "the mcp package is not installed (requirements-agents.txt)")
class McpProcessTests(unittest.TestCase):
    """`python -m murmur.librarian.mcp_server`, spawned as Claude Desktop would."""

    def test_an_mcp_client_sees_four_tools_and_reads_the_library(self) -> None:
        from mcp.client import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        with temp_home() as base:
            check_home(self, base)
            books = seed(base)
            before = snapshot(base)
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "murmur.librarian.mcp_server"],
                env={"MURMUR_HOME": str(base)}, cwd=str(REPO))

            async def session_run() -> dict:
                with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
                    async with stdio_client(params, errlog=errlog) as (read, write):
                        async with ClientSession(read, write, read_timeout_seconds=60) as session:
                            init = await session.initialize()
                            listed = await session.list_tools()
                            found = await session.call_tool("search_library",
                                                            {"query": "lens polished", "k": 3})
                            cite = json.loads(found.content[0].text)["passages"][0]["cite"]
                            context = await session.call_tool("read_passage", {"cite": cite})
                            listed_books = await session.call_tool("list_books", {})
                            bad = await session.call_tool("read_passage", {"cite": "nope"})
                            return {"init": init, "tools": listed.tools, "found": found,
                                    "context": context, "books": listed_books, "bad": bad}

            result = asyncio.run(asyncio.wait_for(session_run(), timeout=120))
            self.assertEqual(result["init"].server_info.name, "rhapsode")
            self.assertEqual(sorted(tool.name for tool in result["tools"]),
                             sorted(mcp_server.TOOL_NAMES))
            found = result["found"]
            self.assertFalse(found.is_error)
            payload = json.loads(found.content[0].text)
            self.assertEqual(payload["passages"][0]["cite"], f"{books['lighthouse']['id']}:2")
            self.assertEqual(payload["note"], tools.DATA_NOTE)
            self.assertEqual(payload["stillIndexing"], ["Harbour Notes"])
            self.assertFalse(result["context"].is_error)
            self.assertEqual(json.loads(result["books"].content[0].text)["count"], 3)
            bad = result["bad"]
            self.assertTrue(bad.is_error)
            self.assertIn("cite id like", bad.content[0].text)
            self.assertNotIn("Traceback", bad.content[0].text)
            assert_unchanged(self, before, snapshot(base))

    def raw_session(self, home: Path, requests: list[dict]) -> tuple[list[dict], str]:
        """Send JSON-RPC lines; once every request has its reply (or two minutes pass),
        close stdin and return every stdout line parsed, and stderr.

        stdin stays open until then: a server that reads EOF stops, and drops calls still
        running. Every byte of stdout is kept, so anything but a JSON-RPC line fails."""
        wanted = {message["id"] for message in requests if "id" in message}
        errors = tempfile.TemporaryFile()   # a file, not a pipe: it can never fill and block
        process = subprocess.Popen(
            [sys.executable, "-m", "murmur.librarian.mcp_server"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=errors, cwd=REPO, env=server_env(home))
        lines: list[bytes] = []
        answered = threading.Event()

        def read() -> None:
            seen = set()
            for raw in process.stdout:
                lines.append(raw)
                try:
                    seen.add(json.loads(raw).get("id"))
                except ValueError:
                    pass
                if wanted <= seen:
                    answered.set()
            answered.set()

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            process.stdin.write("".join(json.dumps(m) + "\n" for m in requests).encode("utf-8"))
            process.stdin.flush()
            answered.wait(120)
        finally:
            process.stdin.close()
            try:
                process.wait(60)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(10)
            reader.join(10)
            process.stdout.close()
            errors.seek(0)
            stderr = errors.read().decode("utf-8", "replace")
            errors.close()
        parsed = []
        for raw in lines:
            line = raw.decode("utf-8")
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                self.fail(f"stdout carried something that is not JSON-RPC: {line!r}")
            self.assertEqual(message.get("jsonrpc"), "2.0", line)
            parsed.append(message)
        return parsed, stderr

    def handshake(self) -> list[dict]:
        return [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]

    def test_stdout_carries_nothing_but_protocol_messages(self) -> None:
        with temp_home() as base:
            check_home(self, base)
            seed(base)
            requests = self.handshake() + [
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "search_library", "arguments": {"query": "storm shutter"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "glossary_lookup", "arguments": {"term": "Phare"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "save_note", "arguments": {"cite": "x:1", "text": "hi"}}},
            ]
            messages, stderr = self.raw_session(base, requests)
        replies = {message["id"]: message for message in messages if "id" in message}
        self.assertEqual(sorted(replies), [1, 2, 3, 4, 5], stderr)
        self.assertEqual(sorted(tool["name"] for tool in replies[2]["result"]["tools"]),
                         sorted(mcp_server.TOOL_NAMES))
        self.assertFalse(replies[3]["result"].get("isError"))
        self.assertIn("passages", json.loads(replies[3]["result"]["content"][0]["text"]))
        self.assertFalse(replies[4]["result"].get("isError"))
        # A write tool does not exist here, whatever the client asks for.
        refused = replies[5].get("result") or {}
        self.assertTrue(refused.get("isError") or "error" in replies[5], replies[5])
        self.assertNotIn("Traceback", json.dumps(replies[5]))

    def test_a_missing_library_is_reported_and_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder) / "no-library-here"
            requests = self.handshake() + [
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "list_books", "arguments": {}}},
            ]
            messages, stderr = self.raw_session(home, requests)
            self.assertFalse(home.exists())
        reply = {message["id"]: message for message in messages if "id" in message}[2]
        self.assertTrue(reply["result"]["isError"], stderr)
        self.assertIn("no Rhapsode library", reply["result"]["content"][0]["text"])
        self.assertNotIn("Traceback", reply["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
