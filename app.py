import asyncio
import base64
import json
import os
import shutil
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from parser import build_text_pdf, parse_pdf, render_page
from synth import DEFAULT_PROVIDER, align, providers, synthesize, warmup

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
STATIC = BASE / "static"
DATA.mkdir(exist_ok=True)

VLM_BASE = os.environ.get("VLM_BASE_URL")
VLM_KEY = os.environ.get("VLM_API_KEY")
VLM_MODEL = os.environ.get("VLM_MODEL")
WORKERS = 3

app = FastAPI()
docs: dict[str, dict] = {}
subs: dict[str, list[asyncio.Queue]] = {}


def save(doc):
    (DATA / doc["id"] / "doc.json").write_text(json.dumps(doc))


def get_doc(doc_id):
    if doc_id not in docs:
        raise HTTPException(404, "Document not found")
    return docs[doc_id]


def broadcast(doc_id, event):
    for q in subs.get(doc_id, ()):
        q.put_nowait(event)


async def explain_image(path):
    if not (VLM_BASE and VLM_KEY and VLM_MODEL):
        return ""
    b64 = base64.b64encode(path.read_bytes()).decode()
    payload = {
        "model": VLM_MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Describe this figure from a document in 2-3 short spoken sentences. Plain text only."},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ],
        }],
    }
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(
            f"{VLM_BASE.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {VLM_KEY}"},
            json=payload,
        )
        r.raise_for_status()
        return (r.json()["choices"][0]["message"]["content"] or "").strip()


async def prepare(doc):
    """Synthesize items on demand, preferring the ones nearest the playback focus."""
    folder = DATA / doc["id"]
    items = doc["items"]
    pending = set(range(len(items)))
    sem = asyncio.Semaphore(1 if doc["provider"] == "kokoro" else WORKERS)

    def pick():
        if not pending:
            return None
        focus = doc["focus"]
        i = min(pending, key=lambda k: (k < focus, k if k >= focus else -k))
        pending.remove(i)
        return i

    async def process(i):
        item = items[i]
        try:
            if item["kind"] == "image":
                item["text"] = await explain_image(folder / item["crop"])
            if item["text"].strip():
                path, events = await synthesize(doc["provider"], item["text"], folder / item["id"], doc["voice"])
                item["audio"] = f"/api/doc/{doc['id']}/audio/{path.name}"
                item["timings"] = align([w["w"] for w in item["words"]], events)
        except Exception as e:
            print(f"prepare {item['id']} failed: {e}")
        item["ready"] = True
        broadcast(doc["id"], {
            "type": "item", "index": i, "ready": True,
            "audio": item["audio"], "timings": item["timings"], "text": item["text"],
        })

    async def worker():
        while True:
            async with sem:
                i = pick()
                if i is None:
                    return
                await process(i)

    await asyncio.gather(*(worker() for _ in range(WORKERS)))
    doc["complete"] = True
    save(doc)
    for q in subs.pop(doc["id"], []):
        q.put_nowait(None)


PREVIEW_TEXT = "This is how I will read your document. Clear, natural, and easy to follow."


@app.get("/api/voices")
async def list_voices():
    return {"default_provider": DEFAULT_PROVIDER, "providers": providers()}


@app.post("/api/warmup/{provider}/{voice}")
async def warmup_provider(provider: str, voice: str):
    valid = {p["id"]: {v["id"] for v in p["voices"]} for p in providers()}
    if provider in valid and voice in valid[provider]:
        asyncio.create_task(asyncio.to_thread(warmup, provider, voice))
    return {"ok": True}


@app.get("/api/preview/{provider}/{voice}")
async def preview(provider: str, voice: str):
    valid = {p["id"]: {v["id"] for v in p["voices"]} for p in providers()}
    if provider not in valid or voice not in valid[provider]:
        raise HTTPException(404, "Unknown voice")
    folder = DATA / "previews"
    folder.mkdir(exist_ok=True)
    path = folder / f"{provider}_{voice}.{'wav' if provider == 'kokoro' else 'mp3'}"
    if not path.exists():
        try:
            await synthesize(provider, PREVIEW_TEXT, folder / f"{provider}_{voice}", voice)
        except Exception as e:
            path.unlink(missing_ok=True)
            raise HTTPException(502, f"Voice preview failed: {e}")
    return FileResponse(path)


def _pick(provider, voice):
    options = {p["id"]: p for p in providers()}
    provider = provider if provider in options else DEFAULT_PROVIDER
    voices = {v["id"] for v in options[provider]["voices"]}
    return provider, voice if voice in voices else options[provider]["default"]


def _register(parsed, provider, voice, doc_id):
    provider, voice = _pick(provider, voice)
    doc = {"id": doc_id, "complete": False, "focus": 0, "provider": provider, "voice": voice, **parsed}
    docs[doc_id] = doc
    asyncio.create_task(prepare(doc))
    return doc


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), provider: str = Form(""), voice: str = Form("")):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are supported")
    doc_id = uuid.uuid4().hex[:12]
    folder = DATA / doc_id
    (folder / "pages").mkdir(parents=True)
    pdf = folder / "source.pdf"
    pdf.write_bytes(await file.read())
    try:
        parsed = await run_in_threadpool(parse_pdf, pdf, folder)
    except Exception as e:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(400, f"Could not parse PDF: {e}")
    return _register(parsed, provider, voice, doc_id)


@app.post("/api/text")
async def from_text(text: str = Form(...), provider: str = Form(""), voice: str = Form("")):
    if not text.strip():
        raise HTTPException(400, "Pasted text is empty")
    doc_id = uuid.uuid4().hex[:12]
    folder = DATA / doc_id
    (folder / "pages").mkdir(parents=True)
    pdf = folder / "source.pdf"
    try:
        await run_in_threadpool(build_text_pdf, text, pdf)
        parsed = await run_in_threadpool(parse_pdf, pdf, folder)
    except Exception as e:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(400, f"Could not process text: {e}")
    return _register(parsed, provider, voice, doc_id)


@app.post("/api/doc/{doc_id}/focus/{index}")
async def focus(doc_id: str, index: int):
    get_doc(doc_id)["focus"] = max(0, index)
    return {"ok": True}


@app.get("/api/doc/{doc_id}/events")
async def events(doc_id: str):
    doc = get_doc(doc_id)
    snapshot = {
        "type": "snapshot",
        "complete": doc["complete"],
        "items": [
            {"ready": it["ready"], "audio": it["audio"], "timings": it["timings"], "text": it["text"]}
            for it in doc["items"]
        ],
    }
    q: asyncio.Queue = asyncio.Queue()
    if not doc["complete"]:
        subs.setdefault(doc_id, []).append(q)

    async def stream():
        try:
            yield f"data: {json.dumps(snapshot)}\n\n"
            if doc["complete"]:
                yield "data: {\"type\": \"complete\"}\n\n"
                return
            while True:
                ev = await q.get()
                if ev is None:
                    yield "data: {\"type\": \"complete\"}\n\n"
                    break
                yield f"data: {json.dumps(ev)}\n\n"
        finally:
            if q in subs.get(doc_id, ()):
                subs[doc_id].remove(q)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/api/doc/{doc_id}")
async def read_doc(doc_id: str):
    return get_doc(doc_id)


@app.get("/api/doc/{doc_id}/audio/{name}")
async def audio(doc_id: str, name: str):
    get_doc(doc_id)
    path = DATA / doc_id / Path(name).name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


def _page_file(folder, n):
    out = folder / "pages" / f"{n}.png"
    if not out.exists():
        render_page(folder / "source.pdf", n, out)
    return out


@app.get("/api/doc/{doc_id}/pages/{name}")
async def page_image(doc_id: str, name: str):
    get_doc(doc_id)
    stem = Path(name).stem
    if not stem.isdigit():
        raise HTTPException(404)
    path = await run_in_threadpool(_page_file, DATA / doc_id, int(stem))
    return FileResponse(path, media_type="image/png")


@app.get("/api/doc/{doc_id}/crops/{name}")
async def crop_image(doc_id: str, name: str):
    get_doc(doc_id)
    path = DATA / doc_id / "crops" / Path(name).name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png")


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
