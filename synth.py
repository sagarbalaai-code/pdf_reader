import asyncio
import os
import re
import threading
import wave
from pathlib import Path

import edge_tts
import numpy as np

EDGE_VOICES = [
    ("en-US-AvaMultilingualNeural", "Ava · US female"),
    ("en-US-AndrewMultilingualNeural", "Andrew · US male"),
    ("en-US-EmmaMultilingualNeural", "Emma · US female"),
    ("en-US-BrianMultilingualNeural", "Brian · US male"),
    ("en-US-JennyNeural", "Jenny · US female"),
    ("en-US-GuyNeural", "Guy · US male"),
    ("en-GB-SoniaNeural", "Sonia · UK female"),
    ("en-GB-RyanNeural", "Ryan · UK male"),
]
KOKORO_VOICES = [
    ("af_heart", "Heart · US female"),
    ("af_bella", "Bella · US female"),
    ("af_nicole", "Nicole · US female"),
    ("af_sarah", "Sarah · US female"),
    ("af_sky", "Sky · US female"),
    ("af_aoede", "Aoede · US female"),
    ("af_kore", "Kore · US female"),
    ("am_michael", "Michael · US male"),
    ("am_adam", "Adam · US male"),
    ("am_fenrir", "Fenrir · US male"),
    ("am_onyx", "Onyx · US male"),
    ("am_puck", "Puck · US male"),
    ("bf_emma", "Emma · UK female"),
    ("bf_isabella", "Isabella · UK female"),
    ("bm_george", "George · UK male"),
    ("bm_fable", "Fable · UK male"),
]
AUDIO_EXT = {"edge": "mp3", "kokoro": "wav"}
EDGE_DEFAULT = os.environ.get("TTS_VOICE", "en-US-AvaMultilingualNeural")
KOKORO_DEFAULT = os.environ.get("KOKORO_VOICE", "af_heart")
DEFAULT_PROVIDER = os.environ.get("TTS_PROVIDER", "edge")
if DEFAULT_PROVIDER not in AUDIO_EXT:
    DEFAULT_PROVIDER = "edge"

_kokoro_pipelines = {}
_kokoro_lock = threading.Lock()


def providers():
    edge = list(EDGE_VOICES)
    if EDGE_DEFAULT not in {v[0] for v in edge}:
        edge.insert(0, (EDGE_DEFAULT, f"{EDGE_DEFAULT} · custom"))
    return [
        {
            "id": "edge",
            "label": "Edge · online",
            "default": EDGE_DEFAULT,
            "voices": [{"id": i, "label": l} for i, l in edge],
        },
        {
            "id": "kokoro",
            "label": "Kokoro · offline",
            "default": KOKORO_DEFAULT,
            "voices": [{"id": i, "label": l} for i, l in KOKORO_VOICES],
        },
    ]


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


async def _edge_sync(text, path, voice):
    comm = edge_tts.Communicate(text, voice, boundary="WordBoundary")
    events = []
    with open(path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                events.append((round(chunk["offset"] / 10000), round(chunk["duration"] / 10000), chunk["text"]))
    return events


def _kokoro_sync(text, path, voice):
    from kokoro import KPipeline

    lang = voice[0] if voice[:1] in ("a", "b") else "a"
    with _kokoro_lock:
        if lang not in _kokoro_pipelines:
            _kokoro_pipelines[lang] = KPipeline(lang_code=lang)
        pipe = _kokoro_pipelines[lang]

        chunks, events = [], []
        offset = 0.0
        for res in pipe(text, voice=voice):
            if res.audio is None:
                continue
            arr = res.audio.detach().cpu().numpy() if hasattr(res.audio, "detach") else np.asarray(res.audio)
            chunks.append(arr)
            for tok in res.tokens or []:
                if tok.start_ts is None or not tok.text.strip():
                    continue
                events.append((
                    round((offset + tok.start_ts) * 1000),
                    round(((tok.end_ts or tok.start_ts) - tok.start_ts) * 1000),
                    tok.text,
                ))
            offset += len(arr) / 24000

    if not chunks:
        raise RuntimeError("Kokoro produced no audio")
    audio = np.concatenate(chunks)
    pcm = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm.tobytes())
    return events


def warmup(provider, voice):
    if provider != "kokoro":
        return
    from kokoro import KPipeline

    lang = voice[0] if voice[:1] in ("a", "b") else "a"
    with _kokoro_lock:
        if lang not in _kokoro_pipelines:
            _kokoro_pipelines[lang] = KPipeline(lang_code=lang)


async def synthesize(provider, text, base_path, voice):
    """Write `<base_path>.<ext>`; return (path, word boundary events)."""
    path = Path(f"{base_path}.{AUDIO_EXT[provider]}")
    if provider == "kokoro":
        events = await asyncio.to_thread(_kokoro_sync, text, path, voice)
    else:
        events = await _edge_sync(text, path, voice)
    return path, events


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
