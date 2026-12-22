"""The Librarian's handoff to the Translator and the Reviewer (docs/LIBRARIAN.md section 4).

The Librarian decides *what* to translate: a passage it has read in this run, by its
cite. It hands the passage to the Translator (translator.py), which drafts, and the
draft to the Reviewer (reviewer.py), which never rewrites: it returns issues, and
marks the ones a person must check (numbers, negation, critical glossary terms).
Both use the same model as the Librarian; both steps are recorded for the activity
panel, and the draft with every issue goes back to the Librarian and to the panel.

On a cloud provider a translation costs the reader money (two more model calls), so
it goes through the approval gate first with an estimate, like a write. On the local
model it runs at once.
"""
from __future__ import annotations

from typing import Any

from .. import language
from . import reviewer, translator
from .tools import ToolError, _passage

SPEC: dict = {
    "name": "translate_passage",
    "description": (
        "Hand a passage you read in this conversation to the Translator, which drafts a "
        "translation, and the Reviewer, which checks the draft (numbers, negation, the "
        "reader's glossary) without rewriting it. Returns the draft and the Reviewer's "
        "issues. Use it when the reader asks for a translation. Language codes: "
        + ", ".join(language.LANGUAGES) + "."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "cite": {"type": "string", "description": "The cite id of the passage."},
            "target_lang": {"type": "string", "description": "e.g. 'es', 'fr', 'ja'."},
        },
        "required": ["cite", "target_lang"],
        "additionalProperties": False,
    },
}

NAME = SPEC["name"]
#: Rough output per input character, for the estimate (translations run a little long).
_OUTPUT_RATIO = 1.3


def _target(value: Any) -> str:
    try:
        code = translator.base_language(str(value or ""))
    except ValueError:
        code = None
    if code not in language.LANGUAGES:
        raise ToolError(f"{value!r} is not a language Rhapsode translates to "
                        f"({', '.join(language.LANGUAGES)}).")
    return code


def glossary(target_lang: str) -> tuple[str | None, list[dict]]:
    """The reader's glossary for this target language: (name, terms), or (None, []) when
    there is none or more than one (the Librarian cannot know which one is meant)."""
    from .. import notes

    matching = [g for g in notes.list_glossaries()
                if translator.base_language(g["targetLang"]) == target_lang]
    if len(matching) != 1:
        return None, []
    found = matching[0]
    return found["name"], [{"term": t["term"], "target": t["target"], "note": t["note"],
                            "critical": t["critical"]} for t in notes.terms(found["id"])]


def estimate_usd(text: str, model: str, *, worst: bool = False) -> float | None:
    """A rough cost for drafting and reviewing `text` on a Claude model.

    The typical figure counts the visible text only. Claude also thinks before it
    answers, billed as output, up to each call's output limit: `worst=True` counts both
    calls using their whole limit (what ClaudeProvider can be charged at most).
    """
    from ..llm import claude

    tokens_in = len(text) // 4 + 600          # the passage plus each call's instructions
    tokens_out = int(len(text) // 4 * _OUTPUT_RATIO) + 300
    # Translator: passage in, draft out. Reviewer: passage and draft in, issues out.
    usage = {"input_tokens": 2 * tokens_in + tokens_out, "output_tokens": tokens_out + 400}
    if worst:
        floor = claude.MIN_OUTPUT_TOKENS
        usage["output_tokens"] = (max(floor, min(8000, 512 + len(text)))   # the Translator
                                  + max(floor, 1500))                       # the Reviewer
    return claude.estimate_usd(usage, model)


def propose(arguments: dict, read: dict[str, dict], provider) -> dict:
    """Check a translate call and describe it (for the approval card on a cloud model)."""
    arguments = arguments if isinstance(arguments, dict) else {}
    doc_id, unit, passage = _passage(arguments.get("cite"), read)
    target = _target(arguments.get("target_lang"))
    name, _ = glossary(target)
    clean = {"cite": f"{doc_id}:{unit}", "target_lang": target}
    preview = {"title": f"Translate a passage of {passage.get('title') or 'a book'} into "
                        f"{language.NAMES.get(target, target)}",
               "book": passage.get("title", ""), "passage": passage.get("text", ""),
               "language": language.NAMES.get(target, target), "glossary": name,
               "calls": 2}
    model = getattr(provider, "model", "")
    cost = estimate_usd(passage.get("text", ""), model)
    if cost is not None:
        preview["estimateUsd"] = round(cost, 4)
        preview["estimateMaxUsd"] = round(estimate_usd(passage.get("text", ""), model,
                                                       worst=True), 4)
    return {"tool": NAME, "arguments": clean, "preview": preview}


def run(arguments: dict, read: dict[str, dict], provider) -> tuple[dict, list[dict], dict]:
    """Translate, then review. Returns (result for the model, steps, usage)."""
    doc_id, unit, passage = _passage(arguments.get("cite"), read)
    target = _target(arguments.get("target_lang"))
    name, terms = glossary(target)
    source = passage.get("text", "")
    try:
        drafted = translator.translate_passage(source, target, provider, terms)
    except ValueError as exc:
        raise ToolError(str(exc)) from None
    checked = reviewer.review(source, drafted["draft"], target, provider, terms)
    usage: dict = {}
    for part in (drafted["usage"], checked["usage"]):
        for key, value in part.items():
            usage[key] = usage.get(key, 0) + int(value or 0)
    target_name = language.NAMES.get(target, target)
    flagged = [i for i in checked["issues"] if i["severity"] == "high"]
    steps = [
        {"tool": "translator", "arguments": {"cite": arguments.get("cite"), "target_lang": target},
         "summary": f"Handed the passage to the Translator ({target_name}"
                    + (f", glossary \u201c{name}\u201d" if name else "") + ")",
         "error": None},
        {"tool": "reviewer", "arguments": {},
         "summary": (f"The Reviewer checked the draft: {len(checked['issues'])} "
                     f"issue{'s' * (len(checked['issues']) != 1)}"
                     + (f", {len(flagged)} for you to check" if checked["needs_human"] else "")
                     + ("" if checked["model_status"] in ("ok", "skipped")
                        else " (its model check did not finish; the fixed checks ran)")),
         "error": None},
    ]
    review_complete = checked["model_status"] == "ok"
    result = {
        "cite": f"{doc_id}:{unit}", "targetLang": target, "glossary": name,
        "draft": drafted["draft"],
        "issues": checked["issues"],
        # A review whose model pass failed is incomplete: say so, and ask for a person.
        "needsHuman": bool(checked["needs_human"] or not review_complete),
        "reviewComplete": review_complete,
        "cutOff": drafted.get("stop_reason") == "max_tokens",
        "note": ("The draft is model output and the issues are the Reviewer's. Give the "
                 "reader the draft and mention every issue marked for them to check."),
    }
    return result, steps, usage
