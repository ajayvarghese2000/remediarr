"""Selections made in initial reports and follow-up Seerr comments."""

import pytest

from app.webhooks.quality import classify

STANDARD = {"hd", "1080p", "standard", "non-4k", "non 4k", "non4k"}
ULTRA = {"4k", "4 k", "uhd", "ultra hd", "ultra-hd", "2160p"}


@pytest.mark.parametrize(
    "message, expected",
    [
        ("its the 4k one thats broken", "4k"),
        ("It’s the 4K one that's broken.", "4k"),
        ("It's the 4K version", "4k"),
        ("The HD one has no audio", "standard"),
        ("Only the HD copy, please!", "standard"),
        ("The 1080p release", "standard"),
        ("Issue on the non‑4K version", "standard"),
        ("non 4k", "standard"),
        ("non4k", "standard"),
        ("The   Ultra HD  version", "4k"),
        ("UHD won't play", "4k"),
        ("4k isn't working.", "4k"),
        ("Can't play the HD copy", "standard"),
        ("2160p", "4k"),
        ("No DTS HD audio on the 4K copy", "4k"),
        ("Both audio and video are broken in HD", "standard"),
        ("Both", "both"),
        ("  BOTH! ", "both"),
        ("Both are broken.", "both"),
        ("Both versions are broken.", "both"),
        ("I get the same issue with both copies", "both"),
        ("Both the HD and the 4K version are affected", "both"),
        ("Both 4K and HD", "both"),
        ("HD and UHD are both broken", "both"),
    ],
)
@pytest.mark.parametrize("reply", [False, True])
def test_explicit_selection(message, expected, reply):
    assert classify(message, STANDARD, ULTRA, reply=reply) == expected


@pytest.mark.parametrize("message", ["It's both", "Both of them", "both please", "Both have no audio"])
def test_both_in_response_to_a_question(message):
    assert classify(message, STANDARD, ULTRA, reply=True) == "both"


@pytest.mark.parametrize(
    "message",
    [
        "4K works but HD is broken",
        "4K looks great, the other one is broken",
        "I haven't tried 4K, the other one is broken",
        "I can play 4K, the other one has no sound",
        "Anything but the HD one",
        "HD is good, this other one fails",
        "4K and HD",
        "UHD or HD",
        "Both HD and 4K work",
        "Not both versions",
        "Both versions are fine",
        "Both copies are there, only HD is broken",
        "Not the 4K one",
        "The HD one isn't broken",
        "4K has no issues",
        "Probably HD",
        "I think it's the 4K copy",
        "4K?",
    ],
)
def test_unclear_selection(message):
    assert classify(message, STANDARD, ULTRA, reply=True) == "ambiguous"


@pytest.mark.parametrize(
    "message",
    ["", "Thanks", "Both audio and video are broken", "HDMI port", "24kHz", "Both episodes have no audio"],
)
def test_unrelated_mentions(message):
    assert classify(message, STANDARD, ULTRA, reply=True) is None


def test_follow_up_about_equipment_does_not_choose_a_copy():
    for message in ("I use a 4K TV", "The picture on my 4K TV is broken", "Issue on a 4k projector"):
        assert classify(message, STANDARD, ULTRA, reply=True) is None


def test_custom_aliases_are_literal_and_must_be_distinct():
    assert classify("The new 2K+ copy is broken", {"2k+"}, {"8K"}) == "standard"
    assert classify("cinema", {"cinema"}, {"cinema"}) == "ambiguous"
    assert classify("HD", {"low"}, {"high"}) is None
    assert classify("non-4K", {"hd"}, {"4k"}) is None
    assert classify("Ultra HD", {"hd"}, {"4k"}) is None
    assert classify("Both versions of non-4K", {"hd"}, {"4k"}) is None


@pytest.mark.parametrize(
    "message",
    [
        "I can see both versions",
        "both are in my library",
        "both of them have sound",
        "Both episodes are broken",
        "Both have been tested",
        "I have both copies",
    ],
)
def test_mentioning_two_copies_is_not_enough(message):
    assert classify(message, STANDARD, ULTRA, reply=True) is None


@pytest.mark.parametrize(
    "message",
    [
        "The sound is broken on both",
        "Both of them won't play",
        "Both seem to be broken",
        "Both versions have no picture",
        "both please",
    ],
)
def test_natural_both_selection(message):
    assert classify(message, STANDARD, ULTRA, reply=True) == "both"


def test_word_ending_in_nt_is_not_a_negation():
    assert classify("The 4K version is silent", STANDARD, ULTRA, reply=True) == "4k"


@pytest.mark.parametrize(
    "message",
    [
        "I have both HD and 4K",
        "I have both versions but one is broken",
        "Both versions show up, only one has no audio",
        "There is no 4K version",
        "Both versions show up but the other one is broken",
    ],
)
def test_comparing_availability_does_not_select_either_library(message):
    for reply in (True, False):
        assert classify(message, STANDARD, ULTRA, reply=reply) in (None, "ambiguous")
