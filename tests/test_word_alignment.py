"""The word mark must follow the voice one-to-one, numbers and dates included.

`align_words` used to fall back to spreading every word by length whenever the model's
phoneme groups did not number the same as the words - which any number, date, price or
lone dash causes - so a whole sentence was marked by guesswork. These tests replay the
groups Kokoro produced for real sentences (recorded 2026-12-08 from kokoro-v1.0 with
af_heart) against the phonemes espeak gives each word on its own, so they run without
the model.
"""
from __future__ import annotations

import hashlib
import unittest
from types import SimpleNamespace

from murmur import text as textmod
from murmur.engine import TTSEngine

# word (stripped) -> what the model's tokenizer phonemizes it to on its own
LEXICON = {
    "In": "ˈɪn", "1984,": "nˈaɪntiːnhˈʌndɹɪd ˈeɪɾi fˈɔːɹ,", "Dr.": "dˈɑːktɚ.",
    "Smith": "smˈɪθ", "paid": "pˈeɪd", "$3.50": "dˈɑːlɚ θɹˈiː pɔɪnt fˈaɪv zˈiəɹoʊ",
    "for": "fˈɔːɹ", "12": "twˈɛlv", "apples": "ˈæpəlz", "-": "", "a": "ɐ",
    "well-known": "wˈɛlnˈoʊn", "bargain.": "bˈɑːɹɡɪn.",
    "He": "hˈiː", "read": "ɹˈiːd", "pages": "pˈeɪdʒᵻz", "10-20": "tˈɛn dˈæʃ twˈɛnti",
    "on": "ˈɔn", "at": "ˈæt", "5:30": "fˈaɪv:θˈɜːɾi", "p.m.": "pˈiː.ˈɛm.",
    "The": "ðə", "quick": "kwˈɪk", "fox.": "fˈɑːks.",
}


def lexicon(word: str) -> str:
    return LEXICON[word]


def timed(phonemes: str, step: float = 0.2) -> list[tuple[float, float, str]]:
    """Groups laid end to end, one per space-separated chunk, `step` seconds each."""
    return [
        (round(i * step, 3), round(i * step + step * 0.9, 3), chunk)
        for i, chunk in enumerate(phonemes.split())
    ]


class AlignmentTests(unittest.TestCase):
    def test_numbers_and_prices_own_every_group_they_expand_to(self) -> None:
        sentence = "In 1984, Dr. Smith paid $3.50 for 12 apples - a well-known bargain."
        # In context the model says "for" unstressed: the length term must still match it.
        spoken = ("ɪn nˈaɪntiːnhˈʌndɹɪd ˈeɪɾi fˈɔːɹ, dˈɑːktɚ. smˈɪθ pˈeɪd dˈɑːlɚ θɹˈiː "
                  "pɔɪnt fˈaɪv zˈiəɹoʊ fɔːɹ twˈɛlv ˈæpəlz ɐ wˈɛlnˈoʊn bˈɑːɹɡɪn.")
        groups = timed(spoken)
        words = textmod.align_words(sentence, groups, groups[-1][1], lexicon)

        self.assertEqual([w["text"].strip() for w in words], sentence.split())
        by_word = {w["text"].strip(): w for w in words}
        # "1984," is groups 1-3, "$3.50" groups 7-11, "12" group 13.
        self.assertEqual(by_word["1984,"]["start"], groups[1][0])
        self.assertEqual(by_word["1984,"]["end"], groups[3][1])
        self.assertEqual(by_word["$3.50"]["start"], groups[7][0])
        self.assertEqual(by_word["$3.50"]["end"], groups[11][1])
        self.assertEqual(by_word["12"]["start"], groups[13][0])
        self.assertEqual(by_word["bargain."]["end"], groups[-1][1])

    def test_a_silent_dash_is_never_the_word_at_any_moment(self) -> None:
        sentence = "In 1984, Dr. Smith paid $3.50 for 12 apples - a well-known bargain."
        spoken = ("ɪn nˈaɪntiːnhˈʌndɹɪd ˈeɪɾi fˈɔːɹ, dˈɑːktɚ. smˈɪθ pˈeɪd dˈɑːlɚ θɹˈiː "
                  "pɔɪnt fˈaɪv zˈiəɹoʊ fɔːɹ twˈɛlv ˈæpəlz ɐ wˈɛlnˈoʊn bˈɑːɹɡɪn.")
        words = textmod.align_words(sentence, timed(spoken), 4.0, lexicon)
        dash = next(i for i, w in enumerate(words) if w["text"].strip() == "-")
        # Zero length, starting with the next spoken word: the reader's "last word whose
        # start <= t" lookup then always picks "a", never the dash.
        self.assertEqual(words[dash]["start"], words[dash]["end"])
        self.assertEqual(words[dash]["start"], words[dash + 1]["start"])
        for t in [x / 100 for x in range(0, 400)]:
            current = max(i for i, w in enumerate(words) if w["start"] <= t or i == 0)
            self.assertNotEqual(current, dash, f"the dash is marked at t={t}")

    def test_dates_and_times(self) -> None:
        sentence = "He read pages 10-20 on 3/4/2021 at 5:30 p.m."
        local = dict(LEXICON)
        local["3/4/2021"] = "θɹˈiː slˈæʃ fˈɔːɹ slˈæʃ tˈuː θˈaʊzənd twˈɛnti wˈʌn"
        spoken = ("hiː ɹˈiːd pˈeɪdʒᵻz tˈɛn dˈæʃ twˈɛnti ˌɔn θɹˈiː slˈæʃ fˈɔːɹ slˈæʃ tˈuː "
                  "θˈaʊzənd twˈɛnti wˈʌn æt fˈaɪv:θˈɜːɾi pˈiː.ˈɛm.")
        groups = timed(spoken)
        words = textmod.align_words(sentence, groups, 4.0, local.__getitem__)
        by_word = {w["text"].strip(): w for w in words}
        self.assertEqual(by_word["10-20"]["start"], groups[3][0])
        self.assertEqual(by_word["on"]["start"], groups[6][0])
        self.assertEqual(by_word["3/4/2021"]["end"], groups[14][1])
        self.assertEqual(by_word["at"]["start"], groups[15][0])
        self.assertEqual(by_word["p.m."]["start"], groups[17][0])

    def test_starts_never_go_backwards(self) -> None:
        sentence = "In 1984, Dr. Smith paid $3.50 for 12 apples - a well-known bargain."
        # The model said one group less than expected at the end (it dropped a mark):
        # the partition must still be monotone and cover the sentence.
        spoken = ("ɪn nˈaɪntiːnhˈʌndɹɪd ˈeɪɾi fˈɔːɹ, dˈɑːktɚ. smˈɪθ pˈeɪd dˈɑːlɚ θɹˈiː "
                  "pɔɪnt fˈaɪv zˈiəɹoʊ fɔːɹ twˈɛlv ˈæpəlz ɐ wˈɛlnˈoʊn")
        words = textmod.align_words(sentence, timed(spoken), 4.0, lexicon)
        starts = [w["start"] for w in words]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(len(words), len(sentence.split()))

    def test_matching_counts_without_a_phonemizer_stay_one_to_one(self) -> None:
        groups = [(0.0, 0.2), (0.3, 0.5), (0.6, 0.9)]
        words = textmod.align_words("The quick fox.", groups, 1.0)
        self.assertEqual([(w["start"], w["end"]) for w in words], [(0.0, 0.2), (0.3, 0.5), (0.6, 0.9)])

    def test_a_failing_phonemizer_falls_back_instead_of_failing_the_sentence(self) -> None:
        def broken(word: str) -> str:
            raise RuntimeError("espeak went away")

        groups = [(0.0, 0.2, "ðə"), (0.3, 0.5, "kwˈɪk"), (0.6, 0.9, "fˈɑːks.")]
        words = textmod.align_words("The quick fox.", groups, 1.0, broken)
        self.assertEqual([w["start"] for w in words], [0.0, 0.3, 0.6])

    def test_no_groups_spreads_over_the_clip(self) -> None:
        words = textmod.align_words("The quick fox.", [], 3.0, lexicon)
        self.assertEqual(words[0]["start"], 0.0)
        self.assertAlmostEqual(words[-1]["end"], 3.0, places=2)

    def test_empty_text(self) -> None:
        self.assertEqual(textmod.align_words("   ", [(0.0, 1.0, "x")], 1.0, lexicon), [])


class GroupFoldingTests(unittest.TestCase):
    def test_groups_carry_their_phonemes(self) -> None:
        T = SimpleNamespace
        timings = [T(phoneme=p, start=s, end=e) for p, s, e in [
            ("ð", 0.0, 0.05), ("ə", 0.05, 0.1), (" ", 0.1, 0.12),
            ("k", 0.12, 0.2), ("w", 0.2, 0.25), (" ", 0.25, 0.3), (",", 0.3, 0.32),
        ]]
        self.assertEqual(
            TTSEngine._groups(timings),
            [(0.0, 0.1, "ðə"), (0.12, 0.25, "kw"), (0.3, 0.32, ",")],
        )

    def test_cjk_voices_get_no_word_phonemizer(self) -> None:
        engine = TTSEngine()
        engine._model = SimpleNamespace(tokenizer=SimpleNamespace(phonemize=lambda w, l: w))
        self.assertIsNone(engine._word_phonemizer("ja"))
        self.assertIsNone(engine._word_phonemizer("zh"))
        self.assertIsNotNone(engine._word_phonemizer("en-us"))

    def test_the_cache_key_moved_with_the_alignment(self) -> None:
        # Clips cached before this fix carry guessed timings; they must not be served.
        engine = TTSEngine()
        key_now = engine._key("Hello.", "af_heart")
        old = "kokoro-v1.0|g2p2|0.0|af_heart|Hello."
        self.assertNotEqual(key_now, hashlib.sha1(old.encode()).hexdigest()[:26])


if __name__ == "__main__":
    unittest.main()
