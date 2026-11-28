"""Devanagari -> Hinglish (Latin script) for captions, the way people type Hindi in chats: "यह सच है" -> "yah sach hai".

Rule-based and readable rather than scholarly: no diacritics, final schwa dropped, long ā written "aa" only in
closed syllables ("काम" -> "kaam", "हमारे" -> "hamare"). Latin text passes through unchanged.
"""
from __future__ import annotations

VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
          "ओ": "o", "औ": "au", "ऑ": "o"}
MATRAS = {"ा": "aa", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
          "ॉ": "o"}
CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
        "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
        "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "d", "ढ़": "rh", "फ़": "f"}
NUKTA = {"क": "q", "ख": "kh", "ग": "gh", "ज": "z", "ड": "d", "ढ": "rh", "फ": "f"}
SIGNS = {"ं": "n", "ँ": "n", "ः": "h", "।": ".", "॥": "."}
DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}
VIRAMA, NUKTA_SIGN = "्", "़"
COMMON = {"है": "hai", "हैं": "hain", "में": "mein", "मैं": "main", "नहीं": "nahi", "क्या": "kya", "यह": "yah",
          "वह": "vah", "और": "aur", "भी": "bhi", "तो": "toh", "हम": "hum", "आप": "aap", "कि": "ki", "की": "ki",
          "का": "ka", "के": "ke", "को": "ko", "से": "se", "पर": "par", "था": "tha", "थी": "thi", "हो": "ho"}


def _word(w: str) -> str:
    core = w.strip(".,!?।॥\"'")
    if core in COMMON:
        return w.replace(core, COMMON[core])
    out: list[str] = []
    i, n = 0, len(w)
    while i < n:
        ch = w[i]
        if ch in CONS:
            base = CONS[ch]
            if i + 1 < n and w[i + 1] == NUKTA_SIGN:
                base = NUKTA.get(ch, base)
                i += 1
            nxt = w[i + 1] if i + 1 < n else ""
            if nxt == VIRAMA:
                out.append(base)
                i += 2
                continue
            if nxt in MATRAS:
                v = MATRAS[nxt]
                # ā in an open syllable reads as plain "a" in everyday Hinglish (हमारे -> hamare)
                after = w[i + 2] if i + 2 < n else ""
                if v == "aa" and after in CONS and (i + 3 < n and w[i + 3] in MATRAS):
                    v = "a"
                out.append(base + v)
                i += 2
                continue
            # inherent schwa: dropped at the end of a word, kept otherwise
            end = (not nxt) or nxt in SIGNS or not ("ऀ" <= nxt <= "ॿ")
            out.append(base if end and len(out) > 0 else base + "a")
            i += 1
            continue
        if ch in VOWELS:
            out.append(VOWELS[ch])
        elif ch in SIGNS:
            out.append(SIGNS[ch])
        elif ch in DIGITS:
            out.append(DIGITS[ch])
        elif ch not in (VIRAMA, NUKTA_SIGN):
            out.append(ch)
        i += 1
    return "".join(out)


def has_devanagari(text: str) -> bool:
    return any("ऀ" <= c <= "ॿ" for c in text)


def to_hinglish(text: str) -> str:
    if not has_devanagari(text):
        return text
    return " ".join(_word(w) for w in text.split(" "))
