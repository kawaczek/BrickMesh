"""Testy podpowiedzi OSK (brickmesh_suggest.py) — czysty moduł, bez pygame.

Podpowiedzi offline: komendy po "/", nazwy kontaktów, własne słowa
(po częstości), wbudowana lista polskich słów.
Uruchomienie: prosty runner wołający test_* (brak pytest).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_suggest import (
    COMMON_POLISH_WORDS,
    SLASH_COMMANDS,
    apply_suggestion,
    current_word,
    suggest,
    word_frequencies,
)


def test_word_frequencies_counts_own_words():
    msgs = [
        "[12-11 20:00] <You> cześć, jak zasięg?",
        "[12-11 20:01] <Alice> cześć! zasięg dobry",
        "[System] Waiting for MeshCore connection...",
    ]
    freq = word_frequencies(msgs)
    assert freq["cześć"] == 2
    assert freq["zasięg"] == 2
    assert freq["jak"] == 1
    # Znaczniki czatu nie są słowami.
    assert "you" not in freq
    assert "system" not in freq


def test_word_frequencies_skips_short_words():
    assert word_frequencies(["a b c d"]) == {}
    assert word_frequencies(["co jest?"]) == {"co": 1, "jest": 1}


def test_current_word():
    assert current_word("") == ""
    assert current_word("cześć ") == ""
    assert current_word("cześć jak") == "jak"
    assert current_word("/pi") == "/pi"
    assert current_word("hej /tr") == "/tr"


def test_suggest_slash_commands():
    assert suggest("/p", freq={}, contacts=[]) == ["/ping"]
    assert suggest("/", freq={}, contacts=[]) == SLASH_COMMANDS[:3]
    assert suggest("/l", freq={}, contacts=[]) == ["/login"]
    assert suggest("/xyz", freq={}, contacts=[]) == []


def test_suggest_contacts_first():
    out = suggest("fg", freq={"fgw": 5}, contacts=["FGW-JNC1-RPT", "Alice"])
    assert out[0] == "FGW-JNC1-RPT"


def test_suggest_own_words_by_frequency():
    freq = {"cześć": 5, "czekam": 2, "czerwony": 1}
    out = suggest("cz", freq=freq, contacts=[])
    assert out == ["cześć", "czekam", "czerwony"]


def test_suggest_common_polish_words_fallback():
    out = suggest("gor", freq={}, contacts=[])
    assert "Gorzów" in out


def test_suggest_max_three_and_no_duplicates():
    freq = {"cześć": 3}
    out = suggest("cz", freq=freq, contacts=["Cześć"])
    assert len(out) <= 3
    assert len({o.lower() for o in out}) == len(out)


def test_suggest_empty_or_too_short():
    assert suggest("", freq={}, contacts=[]) == []
    assert suggest("c", freq={"cześć": 1}, contacts=[]) == []
    assert suggest("cześć ", freq={}, contacts=[]) == []


def test_apply_suggestion_chat_adds_space():
    assert apply_suggestion("cze", "cześć") == "cześć "
    assert apply_suggestion("hej cze", "cześć") == "hej cześć "
    assert apply_suggestion("cze", "cześć", add_space=False) == "cześć"
    assert apply_suggestion("", "cześć") == ""


def test_common_words_list_not_empty():
    assert len(COMMON_POLISH_WORDS) >= 50
    assert "cześć" in COMMON_POLISH_WORDS
