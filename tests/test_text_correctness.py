"""Text correctness from docs/REVIEW-2026-12.md (B1, B3, B4, B12).

Each input here was reproduced failing on main 63cfb7a before the fix.
"""
from __future__ import annotations

import unittest

from murmur import extract, store, text, translate


class NonLatinScriptsTests(unittest.TestCase):
    """B1: only Latin letters, digits and kana/CJK counted as readable."""

    SAMPLES = {
        "ru": "Привет, мир. Это длинное предложение для проверки чтения вслух.",
        "el": "Γεια σου κόσμε. Αυτή είναι μια μεγάλη πρόταση για τη δοκιμή ανάγνωσης.",
        "ko": "안녕하세요. 이것은 소리 내어 읽기를 시험하기 위한 긴 한국어 문장입니다.",
        "ar": "مرحبا بالعالم. هذه جملة طويلة لاختبار القراءة بصوت عال في التطبيق.",
        "he": "שלום עולם. זהו משפט ארוך כדי לבדוק את הקריאה בקול רם ביישום.",
        "hi": "नमस्ते दुनिया। यह ज़ोर से पढ़ने की जाँच के लिए एक लंबा वाक्य है।",
    }

    def test_every_script_produces_units(self) -> None:
        for lang, sample in self.SAMPLES.items():
            with self.subTest(lang=lang):
                units = text.split_units(sample)
                self.assertTrue(units, f"{lang} produced nothing readable")
                self.assertEqual(text.normalize(sample).split(),
                                 " ".join(units).split(), "no words may be lost")

    def test_words_are_counted_in_every_script(self) -> None:
        self.assertEqual(2, text.word_count("Привет мир"))
        self.assertEqual(2, text.word_count("Γεια σου"))
        self.assertEqual(3, text.word_count("hello, wide world"))

    def test_a_danda_ends_a_sentence(self) -> None:
        units = text.split_units(
            "यह पहला वाक्य है जो काफी लंबा होना चाहिए ताकि वह अकेला रहे। "
            "यह दूसरा वाक्य है जो भी काफी लंबा होना चाहिए ताकि वह अलग हो।"
        )
        self.assertEqual(2, len(units))

    def test_punctuation_alone_is_still_not_readable(self) -> None:
        self.assertEqual([], text.split_units("... --- !!! ???"))

    def test_a_russian_book_can_be_saved(self) -> None:
        # The store refused it as "Nothing readable was found in that document."
        self.assertTrue(text.split_units(self.SAMPLES["ru"] * 3))


class MarkdownOnlyForMarkdownTests(unittest.TestCase):
    """B3: clean_markdown ran on every format and ate real text."""

    def test_angle_brackets_survive_in_plain_text(self) -> None:
        units = text.split_units("Use a <b and c> here please, it matters a great deal to us.")
        self.assertIn("<b and c>", " ".join(units))

    def test_a_leading_number_survives_in_plain_text(self) -> None:
        units = text.split_units("1. The first rule of the house is that nobody runs inside.")
        self.assertTrue(" ".join(units).startswith("1."))

    def test_markdown_is_still_cleaned_when_asked(self) -> None:
        units = text.split_units("## Title\n\n**Bold** words and a [link](http://x) here, read aloud.",
                                 markdown=True)
        joined = " ".join(units)
        self.assertNotIn("**", joined)
        self.assertNotIn("http://x", joined)

    def test_pasted_text_is_still_cleaned(self) -> None:
        # Quick read and pasted text come from chat apps and notes: markdown is common.
        self.assertTrue(store._PASTED_IS_MARKDOWN)


class RtfSurrogateTests(unittest.TestCase):
    """B4: RTF writes non-BMP characters as a surrogate pair of \\u escapes."""

    def test_an_emoji_survives_and_encodes(self) -> None:
        result = extract._rtf_to_text(rb"{\rtf1 hi \u-10179?\u-8704? there}")
        self.assertIn("\U0001F600", result)
        result.encode("utf-8")

    def test_a_lone_surrogate_is_dropped(self) -> None:
        result = extract._rtf_to_text(rb"{\rtf1 a \u-10179? b}")
        result.encode("utf-8")

    def test_negative_bmp_escapes_still_decode(self) -> None:
        # Word writes U+F000-range and CJK as negative 16-bit numbers too.
        self.assertIn("\u4e2d", extract._rtf_to_text(rb"{\rtf1 \u20013?}"))
        self.assertIn("\uff21", extract._rtf_to_text(rb"{\rtf1 \u-223?}"))


class TranslationQuotesTests(unittest.TestCase):
    """B12: stripping quotes from the model's answer removed real dialogue quotes."""

    def test_a_dialogue_line_keeps_its_quotes(self) -> None:
        source = "“Yes,” he said."
        self.assertEqual("“Oui,” dit-il.", translate._unwrap("“Oui,” dit-il.", source))

    def test_a_wrapped_answer_is_unwrapped(self) -> None:
        self.assertEqual("Bonjour le monde.",
                         translate._unwrap('"Bonjour le monde."', "Hello world."))
        self.assertEqual("Bonjour.", translate._unwrap("«Bonjour.»", "Hello."))

    def test_hindi_has_a_language_name(self) -> None:
        self.assertEqual("Hindi", translate.LANGUAGE_NAMES.get("hi"))


if __name__ == "__main__":
    unittest.main()
