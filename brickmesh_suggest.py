#!/usr/bin/env python3
"""BrickMesh — podpowiedzi na klawiaturze OSK (offline).

Moduł czysty: tylko stdlib (re), bez pygame, sieci i sprzętu.
Podpowiedzi działają w terenie, bez WiFi — słownik budowany jest
lokalnie z tego, co użytkownik sam napisał, plus nazwy kontaktów
i mała wbudowana lista najczęstszych polskich słów. Nic nie jest
wysyłane nigdzie.

Źródła (w kolejności rankingu):
1. komendy po "/" — /advert, /ping, /trace, /login, /clear,
2. nazwy kontaktów / węzłów / pokoi (zachowana oryginalna pisownia),
3. słowa z własnych wiadomości (chat_history.json), po częstości,
4. wbudowana lista najczęstszych polskich słów.

Wybór podpowiedzi na Bricku: Select (przycisk 14) przełącza
podświetlenie między 3 podpowiedziami, Start (przycisk 13)
wstawia podświetloną podpowiedź. L1/R1 w OSK są zajęte
(Shift / Spacja), więc nie mogą wybierać podpowiedzi —
to udokumentowano też w About.
"""

import re

SLASH_COMMANDS = ["/advert", "/ping", "/trace", "/login", "/clear"]

# Najczęstsze polskie słowa — mała lista startowa, żeby podpowiedzi
# działały, zanim użytkownik nazbierze własnej historii. Pisownia
# z polskimi znakami: podpowiedź wstawia słowo w całości, więc
# użytkownik dostaje też znaki, których nie ma na klawiaturze OSK.
COMMON_POLISH_WORDS = [
    "i", "nie", "tak", "to", "jest", "na", "w", "do", "się", "co",
    "cześć", "dzięki", "dziękuję", "proszę", "hej", "witaj",
    "dzisiaj", "jutro", "wczoraj", "teraz", "później", "rano",
    "jak", "gdzie", "kiedy", "dlaczego", "bardzo", "trochę",
    "dobrze", "świetnie", "super", "ok", "rozumiem", "jasne",
    "może", "chyba", "pewnie", "niestety", "na", "pewno",
    "spotkanie", "wiadomość", "pytanie", "odpowiedź", "sprawa",
    "Gorzów", "kalendarz", "wydarzenie", "koncert", "impreza",
    "radio", "repeater", "pokój", "kanał", "zasięg", "antena",
    "bateria", "ładowanie", "połączenie", "hasło", "kontakt",
    "czekam", "wracam", "jadę", "jestem", "będę", "muszę",
    "możesz", "chcesz", "widzisz", "słyszysz", "napisz",
    "zobacz", "sprawdź", "daj", "dajcie", "daj znać",
    "dziś", "wieczorem", "rano", "południu", "nocy",
    "dom", "praca", "miasto", "ulica", "plac", "park",
]

_WORD_RE = re.compile(r"[A-Za-zĄąĆćĘęŁłŃńÓóŚśŹźŻż]+")
# Linie systemowe / znaczniki czatu, które nie są słowami użytkownika.
_SKIP_TOKENS = {"system", "you", "nie", "doszło"}


def word_frequencies(messages):
    """Policz słowa z linii czatu -> {słowo (małe litery): liczba}.

    Pomija znaczniki czasu "[12-11 20:00]", nadawców "<You>" /
    "<Nazwa>", gwiazdki "*" i komendy ("/ping" liczone osobno).
    Słowa krótsze niż 2 znaki są pomijane (za dużo szumu)."""
    freq = {}
    for line in messages or []:
        if not isinstance(line, str):
            continue
        for word in _WORD_RE.findall(line):
            w = word.lower()
            if len(w) < 2 or w in _SKIP_TOKENS:
                continue
            freq[w] = freq.get(w, 0) + 1
    return freq


def current_word(draft):
    """Aktualnie pisane słowo: token po ostatniej spacji.

    Końcówka ze spacją albo pusty draft -> "" (brak podpowiedzi).
    Komenda "/pi" zwraca "/pi" (prefiks komendy)."""
    if not draft or draft.endswith(" "):
        return ""
    token = draft.rsplit(" ", 1)[-1]
    return token


def suggest(draft, freq=None, contacts=None):
    """Do 3 podpowiedzi dla aktualnie pisanego słowa.

    freq: dict słowo->liczba (z word_frequencies).
    contacts: lista nazw (kontakty/węzły/pokoje).
    Zwraca listę max 3 słów w oryginalnej pisowni."""
    word = current_word(draft)
    if not word:
        return []
    low = word.lower()
    if word.startswith("/"):
        return [c for c in SLASH_COMMANDS if c.startswith(low)][:3]
    if len(word) < 2:
        return []
    out = []

    def _add(candidate):
        if candidate and candidate.lower() != low and candidate.lower() not in [o.lower() for o in out]:
            out.append(candidate)

    # 1. Kontakty / węzły / pokoje — dokładne dopasowanie prefiksu.
    for name in contacts or []:
        if isinstance(name, str) and name.lower().startswith(low):
            _add(name)
        if len(out) >= 3:
            return out
    # 2. Własne słowa, po częstości (remis: alfabetycznie).
    for w, _c in sorted((freq or {}).items(), key=lambda kv: (-kv[1], kv[0])):
        if w.startswith(low):
            _add(w)
        if len(out) >= 3:
            return out
    # 3. Wbudowana lista polskich słów (w kolejności listy).
    for w in COMMON_POLISH_WORDS:
        if w.lower().startswith(low):
            _add(w)
        if len(out) >= 3:
            return out
    return out


def apply_suggestion(draft, suggestion, add_space=True):
    """Zamień aktualnie pisane słowo na podpowiedź.

    W czacie (add_space=True) dokleja spację, żeby można było
    pisać dalej; w polach typu nazwa/hasło — bez spacji."""
    if not suggestion:
        return draft
    word = current_word(draft)
    if not word:
        return draft
    base = draft[: len(draft) - len(word)]
    return base + suggestion + (" " if add_space else "")
