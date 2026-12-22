"""The Librarian's handoff to the Translator and the Reviewer (docs/LIBRARIAN.md section 4)."""
from __future__ import annotations

import unittest

from murmur.librarian import agent, handoff
from murmur.llm.provider import ChatResult
from tests.test_librarian import ScriptedProvider, call, last_tool_result, library
from tests.test_search import UNITS, temp_home

REVIEW_OK = ChatResult(text="[]", usage={"input_tokens": 50, "output_tokens": 5})


def draft(text: str) -> ChatResult:
    return ChatResult(text=text, usage={"input_tokens": 100, "output_tokens": 40})


class HandoffTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(agent.decline_all)
        home = temp_home()
        home.__enter__()
        self.addCleanup(home.__exit__, None, None, None)
        self.doc, _ = library()
        self.cite = f"{self.doc['id']}:0"

    def script(self, *middle, final="Here is the translation."):
        return self.free(ScriptedProvider([
            call("search_library", query="lighthouse keeper stairs"),
            call("translate_passage", cite=self.cite, target_lang="es"),
            *middle,
            ChatResult(text=final),
        ]))

    @staticmethod
    def free(provider):
        provider.cloud = False   # like LocalProvider: translations run without approval
        return provider


class LocalHandoffTests(HandoffTest):
    def test_translator_then_reviewer_and_the_librarian_gets_both(self) -> None:
        provider = self.script(draft("El farero subió las escaleras."), REVIEW_OK)
        result = agent.ask("Translate the first line into Spanish", provider)
        self.assertEqual("answered", result["status"])
        review = result["reviews"][0]
        self.assertEqual("El farero subió las escaleras.", review["draft"])
        self.assertEqual("es", review["targetLang"])
        self.assertTrue(review["reviewComplete"])
        summaries = [s["summary"] for s in result["steps"]]
        self.assertTrue(any("Translator" in s for s in summaries), summaries)
        self.assertTrue(any("Reviewer" in s for s in summaries), summaries)
        told = last_tool_result(provider.calls[-1]["messages"])
        self.assertEqual("El farero subió las escaleras.", told["draft"])
        # The book text reaches the Translator only inside its data delimiters.
        translator_call = provider.calls[2]["messages"]
        self.assertNotIn(UNITS[0], translator_call[0]["content"])
        self.assertIn("<book_text>", translator_call[1]["content"])
        self.assertIsNone(provider.calls[2]["tools"], "the Translator is given no tools")
        self.assertGreaterEqual(result["usage"]["input_tokens"], 150)

    def test_a_dropped_number_reaches_the_reader_as_needing_a_check(self) -> None:
        from murmur import store

        doc = store.create_doc("Ledger", "He paid 1,250 pounds.", units=["He paid 1,250 pounds."],
                               unit_pages=[0], page_count=0, toc=[])
        from murmur import search

        search.index_book(doc["id"])
        provider = self.free(ScriptedProvider([
            call("search_library", query="paid pounds"),
            call("translate_passage", cite=f"{doc['id']}:0", target_lang="es"),
            draft("Pagó 1.520 libras."), REVIEW_OK, ChatResult(text="Done."),
        ]))
        review = agent.ask("Translate the ledger line", provider)["reviews"][0]
        self.assertTrue(review["needsHuman"])
        self.assertIn("number", {i["type"] for i in review["issues"]})

    def test_the_glossary_for_that_language_is_used_and_checked(self) -> None:
        from murmur import notes

        glossary = notes.create_glossary("Lighthouse terms", "en", "es")
        notes.set_term(glossary["id"], "lighthouse", "faro", critical=True)
        provider = self.script(draft("La torre estaba encendida."), REVIEW_OK)
        review = agent.ask("Translate it", provider)["reviews"][0]
        self.assertEqual("Lighthouse terms", review["glossary"])
        self.assertIn("faro", provider.calls[2]["messages"][1]["content"])
        self.assertTrue(review["needsHuman"], "a missing critical term goes to the reader")
        self.assertIn("glossary", {i["type"] for i in review["issues"]})

    def test_an_unfinished_review_still_asks_for_a_person(self) -> None:
        provider = self.script(draft("El farero subió."), ChatResult(text="I think it is fine!"))
        review = agent.ask("Translate it", provider)["reviews"][0]
        self.assertFalse(review["reviewComplete"])
        self.assertTrue(review["needsHuman"])

    def test_refusals_unread_passage_and_unknown_language(self) -> None:
        provider = self.free(ScriptedProvider([
            call("translate_passage", cite=self.cite, target_lang="es"),
            ChatResult(text="I need to read it first."),
        ]))
        agent.ask("Translate", provider)
        self.assertIn("not a passage read", last_tool_result(provider.calls[-1]["messages"])["error"])
        provider = self.free(ScriptedProvider([
            call("search_library", query="lighthouse keeper stairs"),
            call("translate_passage", cite=self.cite, target_lang="klingon"),
            ChatResult(text="I cannot."),
        ]))
        agent.ask("Translate", provider)
        self.assertIn("not a language", last_tool_result(provider.calls[-1]["messages"])["error"])


class CloudHandoffTests(HandoffTest):
    def cloud(self, provider):
        provider.cloud = True
        provider.model = "claude-opus-5-5"
        return provider

    def test_a_paid_translation_waits_for_approval_with_an_estimate(self) -> None:
        provider = self.cloud(self.script(draft("El farero subió."), REVIEW_OK))
        paused = agent.ask("Translate it", provider, writes=True)
        self.assertEqual("needs_approval", paused["status"])
        preview = paused["approval"]["preview"]
        self.assertEqual(2, preview["calls"])
        self.assertLess(preview["estimateUsd"], 0.10)
        self.assertEqual(2, len(provider.calls), "no paid call before approval")
        done = agent.resume(paused["thread"], {"decision": "approve"}, provider)
        self.assertEqual("El farero subió.", done["reviews"][0]["draft"])

    def test_declining_spends_nothing(self) -> None:
        provider = self.cloud(self.script(final="All right."))
        paused = agent.ask("Translate it", provider, writes=True)
        done = agent.resume(paused["thread"], {"decision": "decline"}, provider)
        self.assertEqual("All right.", done["answer"])
        self.assertEqual([], done["reviews"])
        self.assertEqual(3, len(provider.calls), "only the Librarian's own calls")

    def test_without_approval_rights_a_paid_translation_is_refused(self) -> None:
        provider = self.cloud(self.script(final="Not from here."))
        result = agent.ask("Translate it", provider)            # writes off
        self.assertEqual("answered", result["status"])
        self.assertIn("costs money", last_tool_result(provider.calls[-1]["messages"])["error"])


class ReviewFindingsTests(HandoffTest):
    def test_at_most_two_translations_a_turn(self) -> None:
        from murmur.llm.provider import ToolCall

        many = ChatResult(text="", stop_reason="tool_use", tool_calls=[
            ToolCall(id=f"t{i}", name="translate_passage",
                     arguments={"cite": self.cite, "target_lang": "es"}) for i in range(4)])
        provider = self.free(ScriptedProvider([
            call("search_library", query="lighthouse keeper stairs"), many,
            draft("Uno."), REVIEW_OK, draft("Dos."), REVIEW_OK, ChatResult(text="Two done.")]))
        result = agent.ask("Translate four times", provider)
        self.assertEqual(2, len(result["reviews"]))
        errors = [m for m in provider.calls[-1]["messages"] if m["role"] == "tool"
                  and "at most" in m["content"]]
        self.assertEqual(2, len(errors))

    def test_no_translation_starts_after_the_deadline(self) -> None:
        from unittest import mock
        from murmur.llm.openai_compat import TransportError

        provider = self.script(draft("x"), REVIEW_OK)
        clock = iter([0.0, 0.0, 0.0] + [agent.ASK_DEADLINE + 5] * 10)
        with mock.patch.object(agent, "_now", lambda: next(clock)):
            with self.assertRaises(TransportError):
                agent.ask("Translate it", provider)
        self.assertEqual(2, len(provider.calls), "the Translator was never called")

    def test_a_provider_that_does_not_say_is_treated_as_paid(self) -> None:
        provider = ScriptedProvider([call("search_library", query="lighthouse keeper stairs"),
                                     call("translate_passage", cite=self.cite, target_lang="es")])
        self.assertFalse(hasattr(provider, "cloud"))
        provider.model = "claude-opus-5-5"
        paused = agent.ask("Translate it", provider, writes=True)   # no `cloud` attribute
        self.assertEqual("needs_approval", paused["status"])

    def test_the_estimate_shows_a_worst_case_with_thinking(self) -> None:
        provider = self.script(final="ok")
        provider.cloud = True
        provider.model = "claude-opus-5-5"
        preview = agent.ask("Translate it", provider, writes=True)["approval"]["preview"]
        self.assertGreater(preview["estimateMaxUsd"], preview["estimateUsd"])
        self.assertGreater(preview["estimateMaxUsd"], 0.15)


class EstimateTests(unittest.TestCase):
    def test_estimate_is_cents_for_a_paragraph_and_none_for_an_unknown_model(self) -> None:
        cost = handoff.estimate_usd("x" * 800, "claude-opus-5-5")
        self.assertTrue(0.001 < cost < 0.05, cost)
        self.assertIsNone(handoff.estimate_usd("x", "some-other-model"))


if __name__ == "__main__":
    unittest.main()
