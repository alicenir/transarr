"""Exact timing from the subtitle inside the video: made-up episodes where the right answer is known."""
import random
import time

import pytest

from app.services.align import align, borrow

COMMON = "i you the a to it and that of me what is in we no don't this my on know do have be not are was for your all so".split()


def _episode(seed=1, n=600):
    """(start, end, words) of what is said, like a real episode: many short lines and a few hundred common words."""
    rnd = random.Random(seed)
    rare = ["".join(rnd.choice("bcdfglmnprst") + rnd.choice("aeiou") for _ in range(rnd.randint(2, 4))) for _ in range(900)]
    t, out = 2000, []
    for _ in range(n):
        size = rnd.choice([1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12])
        w = [rnd.choice(COMMON) if rnd.random() < 0.6 else rnd.choice(rare) for _ in range(size)]
        length = 700 + size * 260
        out.append((t, t + length, w))
        t += length + rnd.choice([60, 90, 250, 700, 1500, 5000, 12000])
    return out


def _track(ep):
    return [(s, e, " ".join(w).capitalize() + ".") for s, e, w in ep]


def _other(ep, move, seed=2, typos=0.04, jitter=60):
    """The same episode typed by somebody else: other times, some other words, names of speakers, sounds."""
    rnd, out = random.Random(seed), []
    for s, e, w in ep:
        w = [("um" if rnd.random() < 0.5 else x + "s") if rnd.random() < typos else x for x in w]
        text = " ".join(w) + rnd.choice([".", "!", "...", ""])
        text = rnd.choice(["", "", "", "HANNA: ", "- ", "[sighs] ", "<i>"]) + text
        at = round(move(s)) + rnd.randint(-jitter, jitter)
        out.append((at, at + e - s + rnd.randint(-jitter, jitter), text))
    return out


def _without(ep, name):
    """A file that misses a scene has no lines for it."""
    return [x for x in ep if name != "a scene more in the video" or not 900_000 <= x[0] < 945_000]


def _errors(fit, ep):
    return sorted(abs(new[0] - s) for new, (s, _, _) in zip(fit.lines, ep))


MOVES = {
    "a bit late": lambda t: t + 600,
    "early": lambda t: t - 1800,
    "another speed": lambda t: t * 23.976 / 25,
    "a scene more in the video": lambda t: t + 400 if t < 900_000 else t - 41_000,
    "ads cut out, three times": lambda t: t + 300 - 2500 * (t > 500_000) - 1700 * (t > 1_100_000) + 900 * (t > 1_700_000),
    "wandering": lambda t: t + 900 * ((t // 60_000) % 3 - 1),
}


@pytest.mark.parametrize("name", MOVES)
@pytest.mark.parametrize("seed", [1, 7, 23])
def test_every_line_goes_to_its_place(name, seed):
    ep = _episode(seed)
    began = time.perf_counter()
    fit = align(_other(mine := _without(ep, name), MOVES[name], seed + 1), _track(ep))
    assert time.perf_counter() - began < 6
    off = _errors(fit, mine)
    assert fit.state == "off" and fit.gone == 0
    assert off[int(len(off) * 0.97)] == 0, off[-30:]  # to the millisecond
    assert off[-1] <= 1000, off[-10:]
    starts = [s for s, _ in fit.lines]
    assert starts == sorted(starts) and all(e > s for s, e in fit.lines)
    assert all(a[1] <= b[0] for a, b in zip(fit.lines, fit.lines[1:]))  # no two on screen together


def test_one_that_is_right_is_left_alone():
    ep = _episode()
    fit = align(_other(ep, lambda t: t, jitter=40), _track(ep))
    assert fit.state == "ok" and "same moments" in fit.text()


def test_correcting_twice_changes_nothing():
    ep = _episode(4)
    ours = _other(ep, MOVES["ads cut out, three times"])
    first = align(ours, _track(ep))
    again = align([(s, e, t) for (s, e), (_, _, t) in zip(first.lines, ours)], _track(ep))
    assert again.state == "ok" and again.changed == 0


def test_a_line_with_broken_times():
    ep = _episode(9)
    ours = _other(ep, lambda t: t + 700)
    ours[50] = (ours[50][0], ours[50][0] - 400, ours[50][2])
    fit = align(ours, _track(ep))
    assert fit.lines[50][0] == ep[50][0] and fit.lines[50][1] > ep[50][0]


def test_a_stray_word_does_not_pull_a_line_away():
    """The line before is not in the track, and ours starts with a word that is in the one before that."""
    ep = _episode(10)
    ep[99] = (*ep[99][:2], ["my"])
    ep[101] = (*ep[101][:2], ["my", *ep[101][2], "house", "today"])
    track = _track(ep)
    track[101] = (*track[101][:2], " ".join(["mine", *ep[101][2][1:]]))
    del track[100]
    assert abs(align(_other(ep, lambda t: t + 700), track).lines[101][0] - ep[101][0]) <= 700


def test_lines_split_in_other_places():
    """The track has two of our lines in one, or one of ours in two."""
    ep = _episode(5)
    joined, i = [], 0
    while i < len(ep):
        if i + 1 < len(ep) and i % 3 == 0 and ep[i + 1][0] - ep[i][1] < 300:
            joined.append((ep[i][0], ep[i + 1][1], ep[i][2] + ep[i + 1][2]))
            i += 2
        else:
            joined.append(ep[i])
            i += 1
    fit = align(_other(ep, lambda t: t + 1200), _track(joined))
    off = _errors(fit, ep)
    assert off[int(len(off) * 0.9)] <= 130 and off[-1] <= 900
    fit = align(_other(joined, lambda t: t + 1200), _track(ep))
    off = _errors(fit, joined)
    assert off[int(len(off) * 0.97)] == 0


def test_a_scene_that_is_not_in_this_video():
    """Its lines are not shown, everything else is still right."""
    ep = _episode(6)
    a, b = 300, 330
    cut = ep[b][0] - ep[a][0]
    kept = [*ep[:a], *((s - cut, e - cut, w) for s, e, w in ep[b:])]
    fit = align(_other(ep, lambda t: t + 300), _track(kept))
    assert 27 <= fit.gone <= 30 and "isn't in this video" in fit.text()
    rest = [x for i, x in enumerate(fit.lines) if not a <= i < b]
    off = sorted(abs(x[0] - k[0]) for x, k in zip(rest, kept))
    assert off[int(len(off) * 0.97)] == 0 and off[-1] <= 1000


def test_another_text_says_nothing():
    assert align(_other(_episode(1), lambda t: t), _track(_episode(2))) is None
    assert align([(0, 1000, "Hi")], _track(_episode(1))) is None
    assert align(_other(_episode(1), lambda t: t), _track(_episode(1)[:100])) is None  # only the signs, say


def test_a_translation_takes_the_words_of_its_source():
    ep = _episode(8)
    source = _other(ep, lambda t: t + 800)
    hebrew = [(s, e, "שלום") for s, e, _ in source]
    lines = borrow([(0, 1500, "TransArr"), *hebrew], source)
    fit = align(lines, _track(ep))
    assert _errors(type(fit)("off", fit.lines[1:]), ep)[int(len(ep) * 0.97)] == 0
    assert borrow([(s + 5000, e, t) for s, e, t in hebrew], [(s + 77, e, t) for s, e, t in source]) is None
