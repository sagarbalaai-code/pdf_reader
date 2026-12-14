import os
import re

import edge_tts

VOICES = [
    ("en-US-AvaMultilingualNeural", "Ava · US female"),
    ("en-US-AndrewMultilingualNeural", "Andrew · US male"),
    ("en-US-EmmaMultilingualNeural", "Emma · US female"),
    ("en-US-BrianMultilingualNeural", "Brian · US male"),
    ("en-US-JennyNeural", "Jenny · US female"),
    ("en-US-GuyNeural", "Guy · US male"),
    ("en-GB-SoniaNeural", "Sonia · UK female"),
    ("en-GB-RyanNeural", "Ryan · UK male"),
]
VOICE = os.environ.get("TTS_VOICE", "en-US-AvaMultilingualNeural")


def voices():
    out = list(VOICES)
    if VOICE not in {v[0] for v in out}:
        out.insert(0, (VOICE, f"{VOICE} · custom"))
    return out


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


async def synthesize(text, path, voice=VOICE):
    """Write mp3 to path; return word-boundary events as (start_ms, dur_ms, text)."""
    comm = edge_tts.Communicate(text, voice, boundary="WordBoundary")
    events = []
    with open(path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                events.append((round(chunk["offset"] / 10000), round(chunk["duration"] / 10000), chunk["text"]))
    return events


def align(words, events):
    """Return a start time (ms) per PDF word, matching boundary events onto a
    normalized character stream and interpolating any unmatched words."""
    n = len(words)
    if not n:
        return []
    stream, owner = "", []
    for i, w in enumerate(words):
        t = _norm(w)
        stream += t
        owner += [i] * len(t)

    starts = [None] * n
    pos = 0
    for start, _dur, txt in events:
        t = _norm(txt)
        if not t:
            continue
        j = stream.find(t, pos)
        if j < 0:
            continue
        for k in range(j, min(j + len(t), len(stream))):
            if starts[owner[k]] is None:
                starts[owner[k]] = start
        pos = j + len(t)

    anchors = [i for i, s in enumerate(starts) if s is not None]
    if not anchors:
        return [i * 250 for i in range(n)]

    weights = [len(w) + 1 for w in words]
    first, last = anchors[0], anchors[-1]
    if first > 0:
        total = sum(weights[: first + 1])
        acc = 0
        for i in range(first):
            acc += weights[i]
            starts[i] = starts[first] * acc / total
    for a, b in zip(anchors, anchors[1:]):
        if b - a <= 1:
            continue
        total = sum(weights[a + 1 : b])
        acc = 0
        for i in range(a + 1, b):
            acc += weights[i]
            starts[i] = starts[a] + (starts[b] - starts[a]) * acc / total
    for i in range(last + 1, n):
        starts[i] = starts[last] + (i - last) * 250
    return [round(s) for s in starts]
