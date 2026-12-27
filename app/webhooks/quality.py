"""Identify which copy a viewer is reporting without guessing between libraries."""

import re

STANDARD = {"hd", "1080p", "1080", "standard", "regular", "non-4k", "non 4k", "non4k",
            "non-4 k", "non 4 k", "sd version", "normal quality"}
ULTRA = {"4k", "4 k", "uhd", "ultra hd", "ultra-hd", "2160p"}


# Negating successful playback describes a fault. Other negations can rule out
# the named version, so ask before acting on them.
_NEGATIVE = r"(?:not|never|cannot|(?:is|are|does|do|did|wo|ca|could|was|were|would|should|have|has|had)n'?t)"
_PLAYBACK_FAILURE = re.compile(rf"\b{_NEGATIVE} (?:work|play|load|start|stream|open)(?:ing)?\b")
_UNCLEAR = re.compile(
    rf"\?|\b(?:{_NEGATIVE}|neither|either|except|instead|unsure|uncertain|maybe|perhaps|possibly|"
    r"probably|guess|think|idk|if|might|could be|works?|working|plays|fine|okay|ok|perfect(?:ly)?|"
    r"fixed|unaffected|good|great|anything but|can (?:play|watch|stream|open)|"
    r"(?:the )?other (?:one|copy|version|release|file|stream)|no (?:issues?|problems?|faults?))\b"
)
_FAULT = re.compile(
    r"\b(?:broken|broke|bad|wrong|fake|fails?|failed|failing|failure|corrupt(?:ed)?|missing|"
    r"problems?|issues?|errors?|affected|freez(?:es|ing)|stuck|stutters?|buffer(?:s|ing)|"
    r"glitch(?:es|ing)?|silent|distorted|blurry|choppy|pixelated|black screen|out of sync|"
    r"no (?:audio|video|picture|sound|subs?|subtitles?))\b"
)
_COPIES = r"(?:copies|versions|qualities|resolutions|libraries|editions|releases|formats)"
_BOTH_COPIES = rf"both (?:of )?(?:the )?{_COPIES}"
_PAIR = r"(?:the )?@(?: (?:one|version|copy))? (?:and|&) (?:the )?@"
_BOTH_LABELS = re.compile(rf"\bboth {_PAIR}|{_PAIR} (?:{_COPIES} )?(?:are )?both\b")
_SINGLE_ANSWER = re.compile(
    r"(?:(?:it'?s|it is|it was|i mean|on|in|only|just|yes|definitely|the) )*"
    r"@(?: (?:one|copy|version|release|file|stream|library))?(?:,? (?:only|please|thanks|is the one|for me))?"
)


def _normalise(text: str) -> str:
    text = " ".join(text.casefold().split()).replace("’", "'")
    return re.sub(r"[‐‑–—]", "-", text)


def _both(message: str, reply: bool) -> bool:
    """Distinguish both copies from reports of multiple symptoms or episodes."""
    if re.fullmatch(rf"(?:both|{_BOTH_COPIES})(?:,? please)?", message):
        return True
    if re.fullmatch(r"both (?:(?:are|were) )?(?:broken|affected)", message):
        return True
    fault = _FAULT.search(message)
    if fault and re.search(rf"\b{_BOTH_COPIES}\b", message):
        return True
    if not reply:
        return False
    if re.fullmatch(
        r"(?:(?:it'?s|it is|on|please|please fix|fix) )?both(?: of them)?(?:,? (?:please|thanks))?", message
    ):
        return True
    return bool(
        fault
        and re.search(
            r"^both(?: of them)? (?:have|had|keep|are|were|seem|suffer|broken)\b"
            r"|\b(?:on|in|with|for|affects?) both(?: of them)?$",
            message,
        )
    )


def classify(text: str, standard: set[str], ultra: set[str], *, reply: bool = False) -> str | None:
    """Return standard, 4k, both, ambiguous, or None for unrelated text."""
    if not text:
        return None
    # DTS-HD describes the audio track, regardless of the video resolution.
    text = re.sub(r"\bdts[- ]hd\b *", "", _normalise(text)).strip(" .!,")
    standard = {_normalise(word) for word in standard if word.strip()}
    ultra = {_normalise(word) for word in ultra if word.strip()}

    # Match complete phrases once. A longer alias such as "non-4K" or
    # "Ultra HD" must consume the shorter quality word inside it.
    configured = standard | ultra
    words = sorted(configured | STANDARD | ULTRA, key=len, reverse=True)
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, words)) + r")(?!\w)")
    matches = set(pattern.findall(text))
    # A disabled phrase must never fall back to the shorter alias inside it.
    if matches - configured:
        return None
    masked = pattern.sub("@", text.replace("@", " "))

    message = _PLAYBACK_FAILURE.sub("broken", text)
    if not matches and not re.search(r"\bboth\b", text):
        return None
    # A display or playback device does not identify the file being watched.
    if re.search(r"@[- ]+(?:tv|television|display|monitor|projector|screen|stick|player)\b", masked):
        return None
    if _UNCLEAR.search(message) or re.search(r"\bno @", masked) or matches & standard & ultra:
        return "ambiguous"

    # Bare lists can be comparisons. Require an explicit selection of both.
    if matches & standard and matches & ultra:
        if not _BOTH_LABELS.search(masked):
            return "ambiguous"
        message = _PLAYBACK_FAILURE.sub("broken", _BOTH_LABELS.sub("both copies", masked))
        matches.clear()
    if _both(message, reply):
        if matches or re.search(r"\b(?:only|one of|one is|one has|the other|but)\b", message):
            return "ambiguous"
        return "both"

    # A follow-up can be an unrelated comment about the viewer's equipment.
    if not matches or (reply and not (_SINGLE_ANSWER.fullmatch(masked) or _FAULT.search(message))):
        return None
    return "standard" if matches & standard else "4k"
