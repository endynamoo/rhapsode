"""The automation endpoint for workflow tools such as n8n (docs/LIBRARIAN.md section 10)."""
from __future__ import annotations

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from murmur.librarian import agent, automation, tools
from murmur.llm.provider import ChatResult
from tests.test_librarian import ScriptedProvider, call, library
from tests.test_search import temp_home


class AutomationTest(unittest.TestCase):
    def setUp(self) -> None:
        from murmur import server, store

        self.addCleanup(agent.decline_all)
        home = temp_home()
        self.home = home.__enter__()
        self.addCleanup(home.__exit__, None, None, None)
        self.doc, _ = library()
        store.set_settings({"librarianEnabled": True})
        self.local = TestClient(server.app, client=("127.0.0.1", 5), base_url="http://127.0.0.1:8765")

    def answering(self, *, cloud: bool = False):
        provider = ScriptedProvider([
            call("search_library", query="lighthouse keeper stairs"),
            lambda m, t: ChatResult(text=f"The keeper climbs [{self.doc['id']}:0]."),
        ])
        provider.cloud = cloud
        if cloud:
            provider.name, provider.model = "claude", "claude-opus-5-5"
        return provider

    def run_with(self, token, question="Who climbs?"):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.local.post("/api/librarian/run", json={"question": question}, headers=headers)


class TokenTests(AutomationTest):
    def test_the_token_is_shown_once_and_only_its_hash_is_kept(self) -> None:
        made = self.local.post("/api/librarian/automation", json={}).json()
        token = made["token"]
        self.assertTrue(token.startswith(automation.PREFIX))
        self.assertFalse(made["allowCloud"])
        status = self.local.get("/api/librarian/automation").json()
        self.assertNotIn("token", status)
        self.assertNotIn(token, self.local.get("/api/settings").text)
        automation.close()
        agent.close()
        for path in self.home.glob("*.db*"):
            self.assertNotIn(token.encode(), path.read_bytes(), path.name)

    def test_no_token_a_wrong_token_and_a_revoked_token_are_refused(self) -> None:
        self.assertEqual(401, self.run_with(None).status_code)
        token = self.local.post("/api/librarian/automation", json={}).json()["token"]
        self.assertEqual(401, self.run_with(token + "x").status_code)
        self.assertEqual(401, self.run_with("rla_" + "A" * 43).status_code)
        self.local.delete("/api/librarian/automation")
        self.assertEqual(401, self.run_with(token).status_code)

    def test_another_device_cannot_create_or_use_a_token(self) -> None:
        from murmur import server

        token = self.local.post("/api/librarian/automation", json={}).json()["token"]
        with mock.patch.object(server, "PUBLIC", True), mock.patch.object(server, "TOKEN", "t" * 20):
            remote = TestClient(server.app, client=("192.168.1.30", 5),
                                base_url="http://192.168.1.30:8765")
            remote.cookies.set("murmur_token", "t" * 20)
            self.assertEqual(403, remote.post("/api/librarian/automation", json={}).status_code)
            self.assertEqual(403, remote.post("/api/librarian/run", json={"question": "q"},
                                              headers={"Authorization": f"Bearer {token}"}).status_code)


class RunTests(AutomationTest):
    def test_a_run_answers_with_sources_and_is_never_offered_writes(self) -> None:
        token = self.local.post("/api/librarian/automation", json={}).json()["token"]
        provider = self.answering()
        with mock.patch("murmur.librarian_api._provider", return_value=provider):
            reply = self.run_with(token)
        self.assertEqual(200, reply.status_code, reply.text[:300])
        body = reply.json()
        self.assertTrue(body["grounded"])
        self.assertEqual(f"{self.doc['id']}:0", body["citations"][0]["cite"])
        self.assertNotIn("steps", body)
        offered = {spec["name"] for spec in provider.calls[0]["tools"]}
        self.assertFalse(offered & tools.WRITES)

    def test_the_cloud_model_only_when_the_token_allows_it(self) -> None:
        cloud = self.answering(cloud=True)
        local = self.answering()
        token = self.local.post("/api/librarian/automation", json={"allowCloud": False}).json()["token"]
        with mock.patch("murmur.librarian_api._provider", return_value=cloud), \
                mock.patch("murmur.llm.provider.LocalProvider", return_value=local):
            self.assertEqual("scripted", self.run_with(token).json()["provider"])
        self.assertEqual([], cloud.calls, "no paid call without the token's permission")
        token = self.local.post("/api/librarian/automation", json={"allowCloud": True}).json()["token"]
        cloud = self.answering(cloud=True)
        with mock.patch("murmur.librarian_api._provider", return_value=cloud):
            reply = self.run_with(token).json()
        self.assertEqual("claude", reply["provider"])
        self.assertIsNotNone(reply["costUsd"])

    def test_a_run_can_wait_for_a_new_book_to_be_indexed(self) -> None:
        from tests.test_search import make_doc

        token = self.local.post("/api/librarian/automation", json={}).json()["token"]
        fresh = make_doc("Fresh Arrival", ["The zebra keeper counted seven quiet zebras."])
        provider = ScriptedProvider([
            call("search_library", query="zebra keeper"),
            lambda m, t: ChatResult(text=f"Seven zebras [{fresh['id']}:0]."),
        ])
        provider.cloud = False
        with mock.patch("murmur.librarian_api._provider", return_value=provider):
            reply = self.local.post("/api/librarian/run", headers={"Authorization": f"Bearer {token}"},
                                    json={"question": "How many zebras?", "waitForIndexSeconds": 60})
        body = reply.json()
        self.assertEqual(200, reply.status_code, reply.text[:300])
        self.assertTrue(body["grounded"], body)
        self.assertEqual([], body["stillIndexing"])
        self.assertEqual(422, self.local.post("/api/librarian/run", json={
            "question": "q", "waitForIndexSeconds": 9999},
            headers={"Authorization": f"Bearer {token}"}).status_code)

    def test_the_librarian_switched_off_refuses_after_the_token_check(self) -> None:
        from murmur import store

        token = self.local.post("/api/librarian/automation", json={}).json()["token"]
        store.set_settings({"librarianEnabled": False})
        self.assertEqual(401, self.run_with("wrong").status_code)
        self.assertEqual(404, self.run_with(token).status_code)


class WorkflowFileTests(unittest.TestCase):
    """docs/n8n/new-book-digest.json must keep matching the API it calls."""

    def test_the_example_workflow_calls_real_routes_and_reads_real_fields(self) -> None:
        import json
        import re
        from pathlib import Path

        from murmur import server

        flow = json.loads((Path(__file__).resolve().parent.parent / "docs" / "n8n"
                           / "new-book-digest.json").read_text(encoding="utf-8"))
        paths = server.app.openapi()["paths"]
        urls = [n["parameters"]["url"] for n in flow["nodes"] if "url" in n["parameters"]]
        self.assertEqual(2, len(urls))
        for url in urls:
            path = re.sub(r"^https?://[^/]+", "", url)
            self.assertIn("post", paths.get(path, {}), path)
        email = [n for n in flow["nodes"] if n["type"].endswith("emailSend")][0]["parameters"]
        for field in ("answer", "citations"):
            self.assertIn(f"$json.{field}", email["text"])
        run = [n for n in flow["nodes"] if n["parameters"].get("url", "").endswith("/run")][0]
        self.assertIn("waitForIndexSeconds", run["parameters"]["jsonBody"])
        self.assertEqual("httpHeaderAuth", run["parameters"]["genericAuthType"])


if __name__ == "__main__":
    unittest.main()
