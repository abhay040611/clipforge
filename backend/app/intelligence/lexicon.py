"""Cue words used by the structure and heuristic layers. English, Hinglish (Latin script) and Hindi (Devanagari).

These are interpretable signals, not a model: every score that uses them names the cue in its rationale.
"""
from __future__ import annotations

import re

FILLERS = {"um", "umm", "uh", "uhh", "er", "erm", "hmm", "like", "basically", "actually", "matlab", "yaani",
           "toh", "accha", "haan", "हाँ", "तो", "मतलब", "यानी", "अच्छा"}
WARMUP_STARTS = ("so", "okay", "ok", "alright", "all right", "yeah", "right", "well", "anyway", "um", "uh",
                 "toh", "accha", "haan", "तो", "अच्छा", "हाँ", "welcome back", "hey guys", "hi guys", "hello everyone")
DISCOURSE_SHIFT = ("anyway", "moving on", "next", "another thing", "let's talk about", "now let's", "the other",
                   "speaking of", "ab baat karte", "ab dekhte", "doosri baat", "अब बात", "दूसरी बात", "अब देखते")
BACK_REFERENCE_STARTS = {"that", "this", "it", "he", "she", "they", "them", "which", "those", "these", "and", "but",
                         "because", "also", "woh", "wo", "ye", "yeh", "isliye", "aur", "lekin", "वो", "ये", "इसलिए",
                         "और", "लेकिन"}
CONTRAST = {"but", "however", "actually", "instead", "yet", "except", "unlike", "lekin", "par", "magar",
            "लेकिन", "पर", "मगर"}
STRONG_CLAIM = {"never", "always", "nobody", "everyone", "every", "nothing", "only", "biggest", "worst", "best",
                "most", "truth", "wrong", "myth", "lie", "secret", "mistake", "impossible", "guaranteed", "must",
                "kabhi", "hamesha", "sabse", "sach", "galat", "galti", "raaz", "kabhi nahi", "कभी", "हमेशा", "सबसे",
                "सच", "गलत", "गलती", "राज़", "राज"}
OPINION = ("i think", "i believe", "in my opinion", "the truth is", "honestly", "here's the thing", "the reality is",
           "most people", "people don't realize", "nobody tells you", "mera manna", "sach bolu", "sach toh yeh",
           "मेरा मानना", "सच तो यह", "लोग नहीं समझते")
CURIOSITY = {"why", "how", "secret", "reason", "turns out", "what happened", "guess", "surprising", "realized",
             "discovered", "kyun", "kaise", "kya", "raaz", "pata chala", "क्यों", "कैसे", "क्या", "पता चला"}
EMOTION = {"love", "hate", "scared", "afraid", "terrified", "cried", "crying", "angry", "furious", "shocked",
           "heartbroken", "proud", "ashamed", "amazing", "incredible", "devastated", "happy", "sad", "fear", "pain",
           "excited", "insane", "crazy", "unbelievable", "dar", "pyaar", "gussa", "khush", "dukh", "rona", "royi",
           "roya", "dard", "डर", "प्यार", "गुस्सा", "खुश", "दुख", "रोना", "दर्द", "हैरान"}
INTENSIFIERS = {"so", "really", "extremely", "absolutely", "completely", "totally", "literally", "bahut", "bilkul",
                "ekdum", "बहुत", "बिल्कुल", "एकदम"}
STORY = ("when i was", "i remember", "one day", "years ago", "back then", "at that time", "that's when", "suddenly",
         "and then", "the next day", "i was", "we were", "ek baar", "jab main", "us din", "tab", "एक बार", "जब मैं",
         "उस दिन", "तब")
CONCLUSION = ("that's why", "that is why", "so the lesson", "the lesson", "and that's", "bottom line", "in the end",
              "which means", "so remember", "the point is", "that's the", "isliye", "toh yaad rakho", "matlab yeh",
              "इसलिए", "तो याद रखो", "सीख यह")
STEPS = ("first", "second", "third", "step one", "step two", "number one", "the trick", "here's how", "how to",
         "pehla", "doosra", "पहला", "दूसरा", "तरीका")
HUMOR = {"haha", "lol", "joke", "funny", "laugh", "laughing", "hilarious", "[laughter]", "(laughs)"}
TRAILING_BAD_ENDS = {"and", "but", "so", "because", "or", "the", "a", "to", "of", "aur", "lekin", "toh", "ki",
                     "का", "की", "और", "लेकिन", "तो"}
QUESTION_MARKS = ("?", "？", "क्या")

_TOKEN = re.compile(r"[\wऀ-ॿ']+", re.UNICODE)


def tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


def has_phrase(text_lower: str, phrases) -> list[str]:
    return [p for p in phrases if p in text_lower]


def has_word(toks: list[str], words: set) -> list[str]:
    return sorted({t for t in toks if t in words})


def has_number(text: str) -> bool:
    return bool(re.search(r"\d|\b(one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|million|"
                          r"billion|percent|lakh|crore|lakhs|crores)\b|लाख|करोड़", text.lower()))
