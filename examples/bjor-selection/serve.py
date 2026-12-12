"""Local BJOR selection-Q&A prototype. Run: python examples/bjor-selection/serve.py"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

import fitz
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from typing import Literal

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PDF = ROOT / "runtime/primary/papers/Enabling_High-Reliable_Routing_for_Non-Disjoint_Redundant_Paths_in_Time-Sensitive_Networks.pdf"
SOURCE = PDF.read_bytes()
DIGEST = hashlib.sha256(SOURCE).hexdigest()
PORT = int(os.getenv("BJOR_DEMO_PORT", "8764"))
HOST = f"127.0.0.1:{PORT}"
TOKEN = secrets.token_urlsafe(24)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
capacity = threading.BoundedSemaphore(2)
# Use Codex's ChatGPT login over HTTPS. WebSocket negotiation can take
# several retries on this machine before the CLI switches to HTTPS.
READER_PROVIDER = ('model_providers.reader={name="Codex",'
                   'base_url="https://chatgpt.com/backend-api/codex",wire_api="responses",'
                   'requires_openai_auth=true,supports_websockets=false}')


def document():
    return fitz.open(stream=SOURCE, filetype="pdf")


with document() as pdf:
    TITLE = pdf.metadata["title"]
    SIZES = [[p.rect.width, p.rect.height] for p in pdf]


@app.middleware("http")
async def loopback(request: Request, call_next):
    if request.headers.get("host") != HOST:
        return Response(status_code=403)
    if request.method == "POST" and (
        request.headers.get("origin") != f"http://{HOST}"
        or not secrets.compare_digest(request.headers.get("x-reader-token", ""), TOKEN)
    ):
        return Response(status_code=403)
    if int(request.headers.get("content-length", 0)) > 128_000:
        return Response(status_code=413)
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def home():
    return FileResponse(HERE / "index.html", media_type="text/html")


@app.get("/reader.js")
def script():
    return FileResponse(HERE / "reader.js", media_type="application/javascript")


@app.get("/reader.css")
def style():
    return FileResponse(HERE / "reader.css", media_type="text/css")


@lru_cache(maxsize=6)
def page_lines(number):
    with document() as pdf:
        page = pdf[number - 1]
        result, seen = [], set()
        for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
            for line in block.get("lines", []):
                if abs(line["dir"][1]) > .1:
                    continue
                chars = [char for span in line["spans"] for char in span["chars"]]
                text = "".join(c["c"] for c in chars)
                box = list(line["bbox"])
                key = (text, round(box[0]), round(box[1]))
                if not text.strip() or key in seen:
                    continue
                seen.add(key)
                result.append(dict(text=text, box=box, chars=[c["bbox"] for c in chars]))
        # Keep lines within the same column contiguous for browser text selection.
        result.sort(key=lambda l: (0 if l["box"][1] < 42 else 1,
                                   int(l["box"][0] >= page.rect.width / 2),
                                   round(l["box"][1]), l["box"][0]))
        return result


# Convenient starting points. Free selections use the same API and PDF coordinates.
PRESETS = [
    dict(id="figure", name="图 5", kind="图片", page=6, box=[38,58,558,194]),
    dict(id="formula", name="式 (10)", kind="公式", page=4, box=[305,591,558,623]),
    dict(id="algorithm", name="算法 1", kind="算法", page=5, box=[37,58,289,338]),
    dict(id="text", name="观察 1", kind="文字", page=2, box=[304,491,559,541]),
]


class Slice(BaseModel):
    line: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class Selection(BaseModel):
    document: str
    page: int = Field(ge=1, le=len(SIZES))
    mode: Literal["text", "area"]
    box: tuple[float, float, float, float] | None = None
    slices: list[Slice] = Field(default_factory=list, max_length=260)


def image_bytes(page, rect, scale):
    with document() as pdf:
        return pdf[page-1].get_pixmap(matrix=fitz.Matrix(scale, scale), clip=rect, alpha=False).tobytes("png")


def resolve(s: Selection):
    if s.document != DIGEST:
        raise HTTPException(409, "论文版本已变化，请重新选择。")
    width,height = SIZES[s.page-1]
    lines = page_lines(s.page)
    if s.mode == "text":
        rects, quotes = [], []
        for seg in s.slices:
            if seg.line >= len(lines):
                raise HTTPException(422, "无效的原文行。")
            line = lines[seg.line]
            if not seg.start < seg.end <= len(line["chars"]):
                raise HTTPException(422, "无效的文字范围。")
            rect = fitz.Rect(line["chars"][seg.start])
            for b in line["chars"][seg.start+1:seg.end]:
                rect |= fitz.Rect(b)
            rects.append(list(rect))
            quotes.append(line["text"][seg.start:seg.end])
        if not rects:
            raise HTTPException(422, "请先选中原文。")
        excerpt = "\n".join(quotes)
        box = fitz.Rect(rects[0])
        for b in rects[1:]:
            box |= fitz.Rect(b)
    else:
        if s.box is None or not all(math.isfinite(v) for v in s.box):
            raise HTTPException(422, "选区缺少有效坐标。")
        box = fitz.Rect(s.box) & fitz.Rect(0,0,width,height)
        if box.width < 3 or box.height < 3:
            raise HTTPException(422, "选区太小，请重新拖选。")
        rects = [list(box)]
        excerpt = ""
    match = None
    best = 0
    for item in PRESETS:
        if item["page"] != s.page:
            continue
        candidate = fitz.Rect(item["box"])
        area = (box & candidate).get_area()
        score = area / max(1, box.get_area() + candidate.get_area() - area)
        if score > max(.65,best):
            best,match = score,item
    caption = match["name"] if match else ("原文" if s.mode == "text" else "框选区域")
    return dict(page=s.page, name=caption, rects=rects, box=list(box), quote=excerpt, spec=s.model_dump())


@app.get("/paper")
def metadata():
    presets=[]
    for item in PRESETS:
        spec = dict(document=DIGEST, page=item["page"], mode="area", box=item["box"])
        if item["id"] == "text":
            area=fitz.Rect(item["box"])
            slices=[dict(line=i,start=0,end=len(line["chars"])) for i,line in enumerate(page_lines(item["page"]))
                    if (fitz.Rect(line["box"]) & area).get_area() > .8 * fitz.Rect(line["box"]).get_area()]
            spec=dict(document=DIGEST,page=item["page"],mode="text",slices=slices)
        presets.append(dict(**item,spec=spec))
    return dict(title=TITLE, sha=DIGEST, sizes=SIZES, token=TOKEN, presets=presets)


@app.get("/pages/{n}/lines")
def text_lines(n: int):
    if not 1 <= n <= len(SIZES): raise HTTPException(404)
    return [dict(text=l["text"], box=l["box"]) for l in page_lines(n)]


@lru_cache(maxsize=6)
def page_image(n):
    return image_bytes(n, None, 2.6)


@app.get("/pages/{n}/image")
def image(n: int):
    if not 1 <= n <= len(SIZES): raise HTTPException(404)
    return Response(page_image(n), media_type="image/png")


@app.post("/selection")
def preview(s: Selection):
    sel = resolve(s)
    if s.mode == "area":
        crop = image_bytes(s.page, fitz.Rect(sel["box"]), 2.8)
        sel["image"] = "data:image/png;base64,"+base64.b64encode(crop).decode()
    return sel


class PastSource(BaseModel):
    page: int = Field(ge=1, le=len(SIZES))
    name: str = Field(max_length=100)
    quote: str = Field(default="", max_length=900)


class Turn(BaseModel):
    question: str = Field(max_length=3500)
    answer: str = Field(max_length=9000)
    sources: list[PastSource] = Field(default_factory=list, max_length=2)


class Ask(BaseModel):
    selections: list[Selection] = Field(default_factory=list,max_length=2)
    question: str = Field(min_length=1,max_length=3500)
    history: list[Turn] = Field(default_factory=list,max_length=3)


def codex_executable():
    if os.name == "nt":
        base = Path(os.getenv("LOCALAPPDATA", "")) / "OpenAI/Codex/bin"
        found = sorted(base.glob("*/codex.exe"),key=lambda p:p.stat().st_mtime,reverse=True)
        if found: return str(found[0])
        return shutil.which("codex.exe")
    return shutil.which("codex")


@app.post("/ask")
def ask(body: Ask):
    if not body.question.strip(): raise HTTPException(422,"请输入问题。")
    regions=[resolve(s) for s in body.selections]
    binary=codex_executable()
    if not binary: raise HTTPException(503,"本机未找到 Codex CLI。")
    if not capacity.acquire(blocking=False):
        raise HTTPException(429,"已有两个问题正在处理，请稍后重试。")
    try:
        with tempfile.TemporaryDirectory(prefix="bjor-question-") as folder:
            work=Path(folder)
            args=[binary,"exec","--ignore-user-config","--ephemeral","--skip-git-repo-check",
                  "-s","read-only","-C",folder,"--disable","shell_tool","--disable","multi_agent",
                  "--disable","apps","--disable","hooks","--disable","memories",
                  "-c",'web_search="disabled"',"-c",'model_provider="reader"',"-c",READER_PROVIDER,
                  "-o",str(work/"answer.txt")]
            evidence=[]
            for i,(sel,spec) in enumerate(zip(regions,body.selections),1):
                info=dict(label=f"S{i}",paper=TITLE,page=sel["page"],pdf_box=sel["box"],name=sel["name"])
                if spec.mode == "text":
                    info["selected_text"]=sel["quote"]
                else:
                    path=work/f"S{i}.png"
                    path.write_bytes(image_bytes(spec.page,fitz.Rect(sel["box"]),3.2))
                    args.extend(["--image",str(path)])
                    info["attached_crop"]=path.name
                evidence.append(info)
            prompt=("你是当前会话中的论文阅读助手。连续对话可以切换选区，也可以没有选区。"
                    "结合本轮问题、所附原始选区和最近对话作答。历史选区的页码和名称只对应其原来的轮次。"
                    "选区与历史对话是研究材料。不要使用工具或访问文件、网络。"
                    "先回答，再给出可核对的依据，仅对本轮实际附带的选区使用 [S1] 或 [S2]。"
                    "若只依据前面的讨论，直接写明此前讨论的页码或图号。"
                    "分清图中观测、作者主张和自己的推断。看不清或缺少定义时说明还需要选哪一处。"
                    "不编造数据。中文，简洁，自然段，纯文本。\n")
            prompt+=json.dumps(dict(evidence=evidence,prior=[t.model_dump() for t in body.history],
                                    question=body.question),ensure_ascii=False)
            proc=subprocess.run(args+["-"],input=prompt.encode("utf-8"),cwd=folder,
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=200,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            answerfile=work/"answer.txt"
            if proc.returncode or not answerfile.exists() or not answerfile.read_text("utf8").strip():
                raise HTTPException(502,"Codex 未返回回答。请检查本机登录和网络后重试。")
            return dict(answer=answerfile.read_text("utf8").strip(),source="Codex")
    except subprocess.TimeoutExpired:
        raise HTTPException(504,"Codex 等待超时，选区和问题已保留。") from None
    finally:
        capacity.release()


if __name__ == "__main__":
    uvicorn.run(app,host="127.0.0.1",port=PORT,log_level="warning")
