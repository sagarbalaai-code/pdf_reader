import re
from pathlib import Path

import fitz
import markdown

SCALE = 2.0
MIN_IMAGE_PT = 48
MAX_CHUNK_CHARS = 900
BULLETS = {"•", "·", "▪", "◦", "‣", "∙", "●", "○"}
TEXT_CSS = """
body { font-family: sans-serif; font-size: 11pt; line-height: 1.5; }
h1 { font-size: 22pt; margin: 0 0 10pt 0; }
h2 { font-size: 17pt; margin: 14pt 0 8pt 0; }
h3 { font-size: 14pt; margin: 12pt 0 6pt 0; }
h4 { font-size: 12pt; margin: 10pt 0 6pt 0; }
p { margin: 0 0 8pt 0; }
p.li { margin: 0 0 4pt 14pt; }
code { font-family: monospace; }
pre { font-family: monospace; font-size: 9pt; background-color: #f2f2f2; padding: 6pt; margin: 0 0 8pt 0; }
blockquote { margin: 0 0 8pt 16pt; color: #444; }
"""
UL_RE = re.compile(r"<ul>(.*?)</ul>", re.S)
OL_RE = re.compile(r"<ol>(.*?)</ol>", re.S)
LI_RE = re.compile(r"<li>(.*?)</li>", re.S)
ABBREV = {
    "mr", "mrs", "ms", "dr", "prof", "st", "jr", "sr", "vs", "etc", "fig",
    "eq", "no", "vol", "pp", "al", "inc", "ltd", "co", "e.g", "i.e",
}
SENT_END = re.compile(r"""[.!?]['")\]]*$""")


def _sentences(words):
    """Group PyMuPDF words (sorted in reading order) into sentence chunks."""
    sents, cur, block = [], [], None
    for i, w in enumerate(words):
        if cur and w[5] != block:
            sents.append(cur)
            cur = []
        block = w[5]
        cur.append(w)
        t = w[4]
        if not SENT_END.search(t):
            continue
        stem = t.rstrip("'\")\\].!?").lower()
        nxt = words[i + 1][4] if i + 1 < len(words) else ""
        if stem in ABBREV or len(stem) <= 1 or (nxt and nxt[0].islower()):
            continue
        sents.append(cur)
        cur = []
    if cur:
        sents.append(cur)
    return sents


def _chunk(words):
    out, cur, size = [], [], 0
    for w in words:
        cur.append(w)
        size += len(w[4]) + 1
        if size >= MAX_CHUNK_CHARS:
            out.append(cur)
            cur, size = [], 0
    if cur:
        out.append(cur)
    return out


def _rect(ws):
    return [
        round(min(w[0] for w in ws), 2),
        round(min(w[1] for w in ws), 2),
        round(max(w[2] for w in ws), 2),
        round(max(w[3] for w in ws), 2),
    ]


def _lists_to_paragraphs(html):
    def ul(m):
        return "".join(f'<p class="li">• {item.strip()}</p>' for item in LI_RE.findall(m.group(1)))

    def ol(m):
        return "".join(
            f'<p class="li">{n}. {item.strip()}</p>' for n, item in enumerate(LI_RE.findall(m.group(1)), 1)
        )

    return UL_RE.sub(ul, OL_RE.sub(ol, html))


def build_text_pdf(text, out_path):
    html = markdown.markdown(text, extensions=["fenced_code", "sane_lists", "nl2br"])
    html = re.sub(r"<img[^>]*>", "", html)
    html = _lists_to_paragraphs(html)
    story = fitz.Story(html=html, user_css=TEXT_CSS)
    writer = fitz.DocumentWriter(str(out_path))
    mediabox = fitz.paper_rect("a4")
    where = mediabox + (54, 54, -54, -54)
    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()


def render_page(pdf_path, pno, out_path):
    doc = fitz.open(pdf_path)
    doc[pno].get_pixmap(matrix=fitz.Matrix(SCALE, SCALE)).save(str(out_path))
    doc.close()


def parse_pdf(pdf_path, out_dir):
    out_dir = Path(out_dir)
    (out_dir / "crops").mkdir(exist_ok=True)

    pages, items = [], []
    doc = fitz.open(pdf_path)
    for pno, page in enumerate(doc):
        pages.append({"n": pno, "w": round(page.rect.width, 2), "h": round(page.rect.height, 2)})

        texts = []
        words = sorted(page.get_text("words"), key=lambda w: (w[5], w[6], w[7]))
        for sent in _sentences(words):
            for chunk in _chunk(sent):
                words_ = [w for w in chunk if w[4] not in BULLETS]
                if not words_:
                    continue
                texts.append({
                    "kind": "text", "page": pno,
                    "text": " ".join(w[4] for w in words_),
                    "rect": _rect(words_),
                    "words": [{"w": w[4], "rect": _rect([w])} for w in words_],
                })

        images = []
        for j, info in enumerate(page.get_image_info(xrefs=True)):
            r = fitz.Rect(info["bbox"])
            if r.width < MIN_IMAGE_PT or r.height < MIN_IMAGE_PT:
                continue
            crop = f"crops/{pno}_{j}.png"
            page.get_pixmap(clip=r, matrix=fitz.Matrix(SCALE, SCALE)).save(str(out_dir / crop))
            images.append({
                "kind": "image", "page": pno, "crop": crop, "text": "", "words": [],
                "rect": [round(v, 2) for v in r], "y": r.y0, "x": r.x0,
            })
        images.sort(key=lambda it: (it["y"], it["x"]))

        def emit(it):
            it.pop("y", None), it.pop("x", None)
            items.append({"id": f"i{len(items)}", "audio": None, "timings": None, "ready": False, **it})

        # Keep text sentences in extracted reading order; slot images in by vertical position.
        pos = 0
        for img in images:
            while pos < len(texts) and texts[pos]["rect"][1] <= img["y"]:
                emit(texts[pos])
                pos += 1
            emit(img)
        for t in texts[pos:]:
            emit(t)

    doc.close()
    return {"pages": pages, "items": items}
