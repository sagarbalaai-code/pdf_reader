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

## Environment

| Variable | Purpose |
|---|---|
| `TTS_VOICE` | Edge TTS voice (default `en-US-AvaMultilingualNeural`) |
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
