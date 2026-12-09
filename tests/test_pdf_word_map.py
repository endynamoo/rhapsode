"""The PDF word box follows the spoken word, punctuation tokens included.

`highlightPdfWord` used to take the page word at "sentence start + token index",
but a sentence token that is only punctuation (a dash, an opening quote) has no
word box of its own, so every word after it was marked one box too far. The map is
pulled out of web/app.js and run in node, so this tests the code that ships.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "web" / "app.js"
NODE = shutil.which("node") or shutil.which(os.environ.get("NODE", "") or "node-not-set")


def function_source(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    depth = 0
    for index in range(source.index("{", start), len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError(f"{name} never closes")


@unittest.skipUnless(NODE, "node is not installed")
class PdfWordMapTests(unittest.TestCase):
    def run_map(self, unit: str, page_words: list[str], last_pos: int = 0):
        source = APP.read_text(encoding="utf-8")
        script = "\n".join([
            f"const state = {{ pdfLastPos: {last_pos} }};",
            function_source(source, "normalizeWordToken"),
            function_source(source, "pdfUnitMap"),
            f"const words = {json.dumps([{'text': w} for w in page_words])};",
            f"process.stdout.write(JSON.stringify(pdfUnitMap({json.dumps(unit)}, words)));",
        ])
        out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(0, out.returncode, out.stderr)
        return json.loads(out.stdout)

    def test_a_leading_dash_does_not_shift_the_sentence(self) -> None:
        page = ["Before.", "Yes,", "he", "said."]
        mapped = self.run_map("— Yes, he said.", page)
        # "—" borrows "Yes"; then Yes, he, said. land on their own boxes.
        self.assertEqual([1, 1, 2, 3], mapped)

    def test_punctuation_boxes_on_the_page_are_skipped_too(self) -> None:
        page = ["Intro", "—", "the", "end", "came."]
        self.assertEqual([2, 3, 4], self.run_map("the end came.", page))

    def test_a_sentence_not_on_the_page_maps_to_nothing(self) -> None:
        self.assertIsNone(self.run_map("Nowhere to be found.", ["Other", "words."]))

    def test_the_nearest_repeat_is_chosen(self) -> None:
        page = ["It", "was", "dark.", "Later.", "It", "was", "dark."]
        self.assertEqual([4, 5, 6], self.run_map("It was dark.", page, last_pos=4))

    def test_the_highlighter_uses_the_map(self) -> None:
        body = function_source(APP.read_text(encoding="utf-8"), "highlightPdfWord")
        self.assertIn("pdfUnitMap", body)
        self.assertNotRegex(body, re.compile(r"pdfUnitStart\s*\+"))


if __name__ == "__main__":
    unittest.main()
