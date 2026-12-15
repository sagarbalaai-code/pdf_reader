# ReadAlong

Upload a PDF (or paste plain text / Markdown), hear it read aloud with word-by-word
highlighting. Markdown formatting is converted to a typeset page — syntax such as
`#`, `**`, backticks and `-` is never spoken. Images in PDFs are cropped, highlighted,
and (optionally) described by a vision model when the reader reaches them.

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app:app --port 8000
```

Open http://localhost:8000. Pick a narrator voice in the header (Preview auditions it);
the choice is saved in the browser and applies to the next upload.

## TTS providers

Pick the engine and voice in the header; both keep exact word highlighting.

- **Edge · online** — Microsoft's Edge neural voices, free, needs internet. Word
timings come from Edge's `WordBoundary` events.
- **Kokoro · offline** — Kokoro-82M running locally on CPU (no internet, private).
Word timings come from Kokoro's per-token duration predictions. The model and
voices are downloaded from Hugging Face on first use (~320 MB) and cached;
after that it runs fully offline. Local synthesis is roughly real-time on CPU,
so the first sentence can take a few extra seconds to load the model.

For a smaller CPU-only install: `pip install torch --index-url https://download.pytorch.org/whl/cpu`
before `pip install -r requirements.txt`.

## Environment

| Variable | Purpose |
|---|---|
| `TTS_PROVIDER` | Default provider: `edge` or `kokoro` |
| `TTS_VOICE` | Edge voice (default `en-US-AvaMultilingualNeural`) |
| `KOKORO_VOICE` | Kokoro voice (default `af_heart`) |
| `VLM_BASE_URL` | OpenAI-compatible base URL for image explanations, e.g. `https://openrouter.ai/api/v1` |
| `VLM_API_KEY` | API key for the above |
| `VLM_MODEL` | Vision model name, e.g. `google/gemini-2.0-flash-001` |

Without VLM settings, images are skipped during playback. Edge TTS requires
internet access (audio is synthesized once per sentence and cached in `data/`).
Synthesis runs in the background with 3 workers, prioritized around the current
playback position — pressing Play starts as soon as the current sentence is ready,
and jumping ahead re-prioritizes synthesis for that spot. Page images are rendered
lazily, so large PDFs upload instantly.

## Limits

- Text-layer PDFs only; scanned/image-only PDFs are not OCR'd.
- Reading order is PyMuPDF's default block order — fine for single-column
  documents, unreliable for multi-column layouts.
