import { TranslatedPage } from "./TranslatedPage";
import { Icon } from "../Icon";
import { usePaperTranslation } from "./usePaperTranslation";
import { lazy, Suspense, useEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import {
  getDocument,
  GlobalWorkerOptions,
  TextLayer,
  type PDFDocumentProxy,
  type RenderTask,
} from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import "pdfjs-dist/web/pdf_viewer.css";
import {
  libraryRequest,
  patchDocument,
  type LibraryDocument,
  type NoteAnchor,
  type PaperLocation,
  type PaperReference,
  type PaperNote,
} from "../../lib/library";
import { userFacingError } from "../../lib/errors";
GlobalWorkerOptions.workerSrc = workerUrl;
const MarkdownContent = lazy(() => import("../../MarkdownContent"));

type Draft = {
  id: string;
  content: string;
  anchor: NoteAnchor | null;
  revision: number;
};
type Props = {
  apiKey: string;
  document: LibraryDocument;
  active: boolean;
  openTranslationRequest: number;
  toolsHost: HTMLElement | null;
  actionsHost: HTMLElement | null;
  toolsVisible: boolean;
  onShowTools: (translation?: boolean) => void;
  onReference: (reference: PaperReference) => void;
  location: PaperLocation | null;
  onProgress: (id: string, progress: LibraryDocument["progress"]) => void;
};
export function PaperReader({
  apiKey,
  document: doc,
  active,
  toolsHost,
  actionsHost,
  openTranslationRequest,
  toolsVisible,
  onShowTools,
  onReference,
  location,
  onProgress,
}: Props) {
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null),
    [page, setPage] = useState(doc.progress.page || 1),
    [scale, setScale] = useState(doc.progress.scale || 1),
    [fit, setFit] = useState(doc.progress.fit || "width");
  const [size, setSize] = useState({ width: 600, height: 800 }),
    [available, setAvailable] = useState({ width: 600, height: 600 }),
    [error, setError] = useState(""),
    [rendering, setRendering] = useState(false),
    [scanned, setScanned] = useState(false);
  const [pan, setPan] = useState(false),
    [space, setSpace] = useState(false),
    [anchor, setAnchor] = useState<NoteAnchor | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const searchButton = useRef<HTMLButtonElement>(null);
  const [areaMode, setAreaMode] = useState(false);
  const [areaBox, setAreaBox] = useState<NoteAnchor["rects"][number] | null>(null);
  const areaStart = useRef<{ x: number; y: number; page: number; pointer: number } | null>(null);
  const pendingLocation = useRef<PaperLocation | null>(null);
  const renderedPage = useRef<number | null>(null);
  const [bilingual, setBilingual] = useState(false);
  const [textView, setTextView] = useState(false);
  useEffect(() => {
    if (openTranslationRequest) {
      setBilingual(true);
      setTextView(false);
    }
  }, [openTranslationRequest]);
  const showingTranslation = bilingual && toolsVisible;
  const [hoveredId, setHoveredId] = useState("");
  const translation = usePaperTranslation(apiKey, doc.id, page, active && showingTranslation);
  const progress = translation.data;
  const running = progress?.state === "running" || progress?.state === "queued";
  const hovered = translation.segments.find(s => s.id === hoveredId);
  const [notes, setNotes] = useState<PaperNote[]>([]),
    [draft, setDraft] = useState<Draft | null>(null),
    [saveStatus, setSaveStatus] = useState(""),
    [find, setFind] = useState(""),
    [finding, setFinding] = useState(false);
  const viewport = useRef<HTMLDivElement>(null),
    sheet = useRef<HTMLDivElement>(null),
    canvas = useRef<HTMLCanvasElement>(null),
    textLayer = useRef<HTMLDivElement>(null);
  const draftRef = useRef<Draft | null>(null),
    dirty = useRef(false),
    saving = useRef<Promise<boolean> | null>(null),
    drag = useRef<{ x: number; y: number; left: number; top: number } | null>(
      null,
    );
  const draftKey = `research-agent.note-draft:${doc.id}`;
  const renderedSize = useRef(size),
    zoomAnchor = useRef<{
      x: number;
      y: number;
      clientX: number;
      clientY: number;
    } | null>(null);
  const restoreScroll = useRef<number | null>(doc.progress.scroll_top || 0);
  const [scrollTop, setScrollTop] = useState(doc.progress.scroll_top || 0);
  useEffect(() => {
    if (!location || location.document_id !== doc.id) return;
    pendingLocation.current = location;
    restoreScroll.current = null;
    zoomAnchor.current = null;
    setPage(location.page);
    const [x, y, right, bottom] = location.bounds.map(n => n / 1e6);
    setAnchor({ page: location.page, quote: "", rects: [{ x, y, width: right - x, height: bottom - y }] });
  }, [location, doc.id]);
  const effectiveScale =
    fit === "width"
      ? Math.max(0.25, Math.min(4, (available.width - 40) / size.width))
      : fit === "page"
        ? Math.max(
            0.25,
            Math.min(
              4,
              Math.min(
                (available.width - 40) / size.width,
                (available.height - 40) / size.height,
              ),
            ),
          )
        : scale;

  function setEditor(value: Draft | null, isDirty = false) {
    draftRef.current = value;
    dirty.current = isDirty;
    setDraft(value);
    if (isDirty && value) {
      try {
        localStorage.setItem(draftKey, JSON.stringify(value));
      } catch {
        setSaveStatus("浏览器草稿空间不足，请立即保存");
      }
    }
  }
  async function flush(): Promise<boolean> {
    if (saving.current) return saving.current;
    const job = (async () => {
      while (dirty.current && draftRef.current) {
        const snapshot = { ...draftRef.current };
        setSaveStatus("保存中…");
        try {
          const saved = await libraryRequest<PaperNote>(
            apiKey,
            `/documents/${doc.id}/notes/${snapshot.id}`,
            { method: "PUT", body: JSON.stringify(snapshot) },
          );
          setNotes((current) => [
            saved,
            ...current.filter((n) => n.id !== saved.id),
          ]);
          const latest = draftRef.current;
          if (latest?.id === snapshot.id) {
            const unchanged =
              latest.content === snapshot.content &&
              JSON.stringify(latest.anchor) === JSON.stringify(snapshot.anchor);
            setEditor({ ...latest, revision: saved.revision }, !unchanged);
            if (unchanged) {
              localStorage.removeItem(draftKey);
              setSaveStatus("已保存");
            }
          }
        } catch (e) {
          setSaveStatus(
            `保存失败：${userFacingError(e)}。草稿已保留，可点击重试。`,
          );
          return false;
        }
      }
      return true;
    })();
    saving.current = job;
    try {
      return await job;
    } finally {
      saving.current = null;
    }
  }
  async function newNote(value: NoteAnchor | null = null, content = "") {
    setBilingual(false);
    onShowTools();
    if (!(await flush())) return;
    setEditor(
      { id: crypto.randomUUID(), content, anchor: value, revision: 0 },
      Boolean(value || content),
    );
    setSaveStatus(value || content ? "待保存" : "新笔记");
  }

  useEffect(() => {
    let alive = true;
    const task = getDocument({
      url: `/api/v1/library/documents/${doc.id}/file`,
      httpHeaders: apiKey ? { "X-API-Key": apiKey } : {},
      cMapUrl: "/pdfjs/cmaps/",
      cMapPacked: true,
      standardFontDataUrl: "/pdfjs/standard_fonts/",
      wasmUrl: "/pdfjs/wasm/",
    });
    task.promise
      .then((value) => {
        if (alive) setPdf(value);
      })
      .catch((e) => {
        if (alive) setError(userFacingError(e));
      });
    return () => {
      alive = false;
      void task.destroy();
    };
  }, [apiKey, doc.id]);
  useEffect(() => {
    let alive = true;
    void libraryRequest<PaperNote[]>(apiKey, `/documents/${doc.id}/notes`)
      .then((value) => {
        if (!alive) return;
        setNotes(value);
        try {
          const local = localStorage.getItem(draftKey);
          if (local) {
            const restored = JSON.parse(local) as Draft;
            if (
              typeof restored.content === "string" &&
              typeof restored.id === "string"
            ) {
              setEditor(restored, true);
              setSaveStatus("已恢复未保存草稿");
            }
          }
        } catch {
          setSaveStatus("无法恢复草稿，请检查本地存储");
        }
      })
      .catch((e) => setError(userFacingError(e)));
    return () => {
      alive = false;
      void flush();
    };
  }, [apiKey, doc.id]);
  useEffect(() => {
    if (!dirty.current) return;
    const timer = setTimeout(() => void flush(), 700);
    return () => clearTimeout(timer);
  }, [draft]);
  useEffect(() => {
    const guard = (event: BeforeUnloadEvent) => {
      if (dirty.current) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, []);
  useEffect(() => {
    if (!active) {
      void flush();
      return;
    }
    const el = viewport.current;
    if (!el) return;
    const observer = new ResizeObserver(() =>
      setAvailable({ width: el.clientWidth, height: el.clientHeight }),
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [active]);
  useEffect(() => {
    if (!pdf || !active) return;
    let cancelled = false;
    let task: RenderTask | undefined;
    let layer: TextLayer | undefined;
    setRendering(true);
    setError("");
    void (async () => {
      try {
        const p = await pdf.getPage(page);
        if (cancelled) return;
        const base = p.getViewport({ scale: 1 });
        if (
          Math.abs(base.width - size.width) > 1 ||
          Math.abs(base.height - size.height) > 1
        ) {
          setSize({ width: base.width, height: base.height });
          return;
        }
        const view = p.getViewport({ scale: effectiveScale }),
          pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
        const c = window.document.createElement("canvas");
        c.width = Math.floor(view.width * pixelRatio);
        c.height = Math.floor(view.height * pixelRatio);
        task = p.render({
          canvas: c,
          viewport: view,
          transform:
            pixelRatio === 1 ? undefined : [pixelRatio, 0, 0, pixelRatio, 0, 0],
        });
        await task.promise;
        if (cancelled) return;
        const target = canvas.current;
        if (!target || !textLayer.current) return;
        target.width = c.width;
        target.height = c.height;
        target.getContext("2d")!.drawImage(c, 0, 0);
        textLayer.current.replaceChildren();
        const content = await p.getTextContent();
        if (cancelled) return;
        setScanned(!content.items.length);
        layer = new TextLayer({
          textContentSource: content,
          container: textLayer.current,
          viewport: view,
        });
        await layer.render();
        if (cancelled) return;
        renderedSize.current = { width: view.width, height: view.height };
        renderedPage.current = page;
        const za = zoomAnchor.current;
        if (za && viewport.current) {
          const el = viewport.current;
          const bounds = el.getBoundingClientRect();
          const paperBounds = sheet.current!.getBoundingClientRect();
          el.scrollLeft += paperBounds.left - bounds.left + za.x * view.width - za.clientX;
          el.scrollTop += paperBounds.top - bounds.top + za.y * view.height - za.clientY;
          zoomAnchor.current = null;
        } else if (restoreScroll.current !== null && viewport.current) {
          viewport.current.scrollTop = restoreScroll.current;
          restoreScroll.current = null;
        }
        setRendering(false);
      } catch (e) {
        if (!cancelled) {
          setError(userFacingError(e));
          setRendering(false);
        }
      }
    })();
    return () => {
      cancelled = true;
      task?.cancel();
      layer?.cancel();
    };
  }, [pdf, page, effectiveScale, size.width, size.height, active]);
  useEffect(() => {
    const target = pendingLocation.current, el = viewport.current, paper = sheet.current;
    if (!active || rendering || renderedPage.current !== page || !el || !paper || target?.page !== page) return;
    const [x, y] = target.bounds;
    const box = paper.getBoundingClientRect(), frame = el.getBoundingClientRect();
    if (frame.bottom <= 0 || frame.top >= window.innerHeight) el.scrollIntoView({ block: "nearest" });
    el.scrollTop += box.top - frame.top + y / 1e6 * box.height - 32;
    el.scrollLeft += box.left - frame.left + x / 1e6 * box.width - 24;
    pendingLocation.current = null;
  }, [active, rendering, location, page]);
  useEffect(() => {
    if (!active || !pdf) return;
    const timer = setTimeout(() => {
      const progress = {
        page,
        scale: effectiveScale,
        fit,
        scroll_top: viewport.current?.scrollTop || 0,
      };
      void patchDocument(apiKey, doc.id, { progress })
        .then(() => onProgress(doc.id, progress))
        .catch((e) => setError("阅读位置未保存：" + userFacingError(e)));
    }, 500);
    return () => clearTimeout(timer);
  }, [page, effectiveScale, fit, active, pdf, scrollTop]);
  function zoom(value: number, cx?: number, cy?: number) {
    const el = viewport.current;
    if (el) {
      const bounds = el.getBoundingClientRect();
      const paperBounds = sheet.current!.getBoundingClientRect();
      const x = cx === undefined ? el.clientWidth / 2 : cx - bounds.left,
        y = cy === undefined ? el.clientHeight / 2 : cy - bounds.top;
      zoomAnchor.current = {
        x: (bounds.left + x - paperBounds.left) / renderedSize.current.width,
        y: (bounds.top + y - paperBounds.top) / renderedSize.current.height,
        clientX: x,
        clientY: y,
      };
    }
    setFit("custom");
    setScale(Math.min(4, Math.max(0.25, value)));
  }
  useEffect(() => {
    const el = viewport.current;
    if (!el || !active) return;
    const wheel = (e: WheelEvent) => {
      if (e.ctrlKey) {
        e.preventDefault();
        zoom(
          effectiveScale * Math.exp(-e.deltaY * 0.002),
          e.clientX,
          e.clientY,
        );
      }
    };
    el.addEventListener("wheel", wheel, { passive: false });
    const down = (e: KeyboardEvent) => {
      if (
        e.code === "Space" &&
        el.matches(":hover") &&
        !["INPUT", "TEXTAREA", "SELECT"].includes(
          (e.target as HTMLElement).tagName,
        )
      ) {
        e.preventDefault();
        setSpace(true);
      }
    };
    const up = () => {
      setSpace(false);
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", up);
    return () => {
      el.removeEventListener("wheel", wheel);
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", up);
    };
  }, [active, effectiveScale]);
  function reference(value: NoteAnchor) {
    if (!value.rects.length) return;
    const left = Math.min(...value.rects.map(r => r.x));
    const top = Math.min(...value.rects.map(r => r.y));
    const right = Math.min(1, Math.max(...value.rects.map(r => r.x + r.width)));
    const bottom = Math.min(1, Math.max(...value.rects.map(r => r.y + r.height)));
    const bounds: PaperReference["bounds"] = [
      Math.round(left * 1e6), Math.round(top * 1e6), Math.round(right * 1e6), Math.round(bottom * 1e6),
    ];
    if (bounds[0] >= bounds[2] || bounds[1] >= bounds[3]) return;
    let preview: string | undefined;
    if (!value.quote && canvas.current) {
      const source = canvas.current;
      const width = (right - left) * source.width, height = (bottom - top) * source.height;
      const ratio = Math.min(1, 360 / width, 120 / height);
      const thumbnail = window.document.createElement("canvas");
      thumbnail.width = Math.max(1, Math.round(width * ratio));
      thumbnail.height = Math.max(1, Math.round(height * ratio));
      thumbnail.getContext("2d")?.drawImage(source, left * source.width, top * source.height,
        width, height, 0, 0, thumbnail.width, thumbnail.height);
      preview = thumbnail.toDataURL();
    }
    onReference({ document_id: doc.id, name: doc.name, page: value.page,
      kind: value.quote ? "text" : "area", bounds, quote: value.quote, preview });
  }
  function selection() {
    if (pan || space || rendering || areaMode) return;
    const selected = window.getSelection();
    if (!selected || selected.isCollapsed || !sheet.current) return;
    const range = selected.getRangeAt(0);
    if (!textLayer.current?.contains(range.commonAncestorContainer)) return;
    const text = selected.toString().trim();
    if (!text) return;
    const box = sheet.current.getBoundingClientRect();
    const rects = Array.from(range.getClientRects())
      .filter((r) => r.width > 1 && r.height > 1)
      .map((r) => ({
        x: Math.max(0, (r.left - box.left) / box.width),
        y: Math.max(0, (r.top - box.top) / box.height),
        width: Math.min(1, r.width / box.width),
        height: Math.min(1, r.height / box.height),
      }));
    if (text.length > 12000 || rects.length > 300) {
      setError("选段过长，请缩小选择范围。");
      return;
    }
    const value = { page, quote: text, rects };
    setAnchor(value);
    reference(value);
  }
  function areaPoint(event: React.PointerEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)),
      y: Math.max(0, Math.min(1, (event.clientY - box.top) / box.height)),
    };
  }
  function areaRect(event: React.PointerEvent<HTMLDivElement>) {
    const start = areaStart.current;
    if (!start || start.page !== page || start.pointer !== event.pointerId) return null;
    const end = areaPoint(event);
    return {
      x: Math.min(start.x, end.x), y: Math.min(start.y, end.y),
      width: Math.abs(end.x - start.x), height: Math.abs(end.y - start.y),
    };
  }
  async function search() {
    if (!pdf || !find.trim()) return;
    setFinding(true);
    try {
      for (let i = 1; i <= pdf.numPages; i++) {
        const content = await (await pdf.getPage(i)).getTextContent();
        if (
          content.items
            .map((item) => ("str" in item ? item.str : ""))
            .join(" ")
            .toLowerCase()
            .includes(find.toLowerCase())
        ) {
          setPage(i);
          setError("");
          return;
        }
      }
      setError("没有找到匹配文字；扫描页面需先进行 OCR。");
    } catch (e) {
      setError(userFacingError(e));
    } finally {
      setFinding(false);
    }
  }
  return (
    <section
      className="paper-reader"
      hidden={!active}
      aria-label={`阅读 ${doc.name}`}
    >
      <div className="reader-toolbar">
        <button
          aria-label="上一页" title="上一页" disabled={page <= 1}
          onClick={() => {
            setPage((p) => p - 1);
            setAnchor(null);
          }}
        >
          <Icon name="left" size={16} />
        </button>
        <label>
          <input
            aria-label="页码"
            type="number"
            min={1}
            max={doc.pages}
            value={page}
            onChange={(e) => {
              setPage(
                Math.min(doc.pages, Math.max(1, Number(e.target.value) || 1)),
              );
              setAnchor(null);
            }}
          />{" "}
          / {doc.pages}
        </label>
        <button
          aria-label="下一页" title="下一页" disabled={page >= doc.pages}
          onClick={() => {
            setPage((p) => p + 1);
            setAnchor(null);
          }}
        >
          <Icon name="right" size={16} />
        </button>
        <span className="toolbar-divider" />
        <button aria-label="缩小" onClick={() => zoom(effectiveScale - 0.1)}>
          <Icon name="minus" size={16} />
        </button>
        <label>
          <input
            aria-label="缩放比例"
            type="number"
            min={25}
            max={400}
            value={Math.round(effectiveScale * 100)}
            onChange={(e) => zoom((Number(e.target.value) || 100) / 100)}
          />
          %
        </label>
        <button aria-label="放大" onClick={() => zoom(effectiveScale + 0.1)}>
          <Icon name="plus" size={16} />
        </button>
        <button aria-pressed={fit === "width"} onClick={() => setFit("width")}>
          <Icon name="width" size={16} />适应宽度
        </button>
        <button aria-pressed={fit === "page"} onClick={() => setFit("page")}>
          整页
        </button>
        <span className="toolbar-divider" />
        <button aria-pressed={pan} onClick={() => {setAreaMode(false);setPan(p => !areaMode && !p);}}>
          <Icon name="cursor" size={16} />{pan ? "手形拖动" : "选择文字"}
        </button>
        <button aria-pressed={areaMode} onClick={() => {setPan(false);setAreaMode(v=>!v);}}>
          <Icon name="crop" size={16} />框选引用
        </button>
        <button type="button" ref={searchButton} className="reader-find-toggle" title="在论文中查找"
          aria-label="展开或收起论文查找" aria-expanded={searchOpen} onClick={() => setSearchOpen(!searchOpen)}>
          <Icon name="search" />
        </button>
        <button type="button" onClick={() => void newNote()}><Icon name="note" size={16} />随手记</button>
      </div>
      {searchOpen && <form
        className="reader-search"
        onKeyDown={event => {
          if (event.key === "Escape") { setSearchOpen(false); searchButton.current?.focus(); }
        }}
        onSubmit={(e) => {
          e.preventDefault();
          void search();
        }}
      >
        <input
          autoFocus aria-label="在论文中查找"
          value={find}
          onChange={(e) => setFind(e.target.value)}
          placeholder="查找论文文字"
        />
        <button disabled={finding}>{finding ? "查找中…" : "查找"}</button>
        <button type="button" aria-label="关闭查找" onClick={() => { setSearchOpen(false); searchButton.current?.focus(); }}>
          <Icon name="close" size={15} />
        </button>
      </form>}
      {error && (
        <p role="alert" className="notice notice-error">
          {error}
        </p>
      )}
      {scanned && (
        <p className="notice">
          此页未检测到文本层，可框选区域引用或添加笔记。
        </p>
      )}
      <div className="bilingual-reader">
      <div
        ref={viewport}
        onScroll={e => setScrollTop(e.currentTarget.scrollTop)}
        className={`pdf-viewport ${pan || space ? "hand-mode" : ""}`}
        onPointerDown={(e) => {
          if (!(pan || space) || e.button !== 0) return;
          e.preventDefault();
          const el = e.currentTarget;
          drag.current = {
            x: e.clientX,
            y: e.clientY,
            left: el.scrollLeft,
            top: el.scrollTop,
          };
          el.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (drag.current) {
            e.currentTarget.scrollLeft =
              drag.current.left - (e.clientX - drag.current.x);
            e.currentTarget.scrollTop =
              drag.current.top - (e.clientY - drag.current.y);
          }
        }}
        onPointerUp={() => {
          drag.current = null;
          selection();
        }}
        onPointerCancel={() => {
          drag.current = null;
        }}
        onKeyUp={selection}
      >
        <div
          ref={sheet}
          className="pdf-sheet"
          onPointerLeave={() => setHoveredId("")}
          onPointerMove={e => {
            if (!showingTranslation || rendering || e.buttons) return;
            const frame = e.currentTarget.getBoundingClientRect();
            const x = (e.clientX - frame.left) / frame.width;
            const y = (e.clientY - frame.top) / frame.height;
            const match = translation.segments.find(({bounds: [l,t,r,b]}) => l <= x && x <= r && t <= y && y <= b);
            setHoveredId(match?.id || "");
            if (match && match.id !== hoveredId)
              document.getElementById(doc.id + match.id)?.scrollIntoView({block: "nearest"});
          }}
          style={
            {
              width: size.width * effectiveScale,
              height: size.height * effectiveScale,
              "--total-scale-factor": effectiveScale,
              "--scale-factor": effectiveScale,
            } as CSSProperties
          }
        >
          <canvas ref={canvas} style={{ width: "100%", height: "100%" }} />
          <div className="textLayer" ref={textLayer} />
          {areaMode && !space && <div className="paper-area-picker" aria-label="拖动框选引用区域"
            onPointerDown={e => {
              if (rendering || !e.isPrimary || e.button !== 0) return;
              e.preventDefault();
              e.currentTarget.setPointerCapture(e.pointerId);
              areaStart.current = { ...areaPoint(e), page, pointer: e.pointerId };
              setAreaBox(null);
            }}
            onPointerMove={e => { if (areaStart.current) setAreaBox(areaRect(e)); }}
            onPointerCancel={() => { areaStart.current = null; setAreaBox(null); }}
            onPointerUp={e => {
              const rect = areaRect(e), frame = e.currentTarget.getBoundingClientRect();
              areaStart.current = null;
              setAreaBox(null);
              if (!rect || rendering || rect.width * frame.width < 4 || rect.height * frame.height < 4) return;
              const value = { page, quote: "", rects: [rect] };
              setAnchor(value);
              reference(value);
            }} />}
          <div className="highlight-layer">
            {showingTranslation && hovered && <span className="translation-highlight" style={{
              left: hovered.bounds[0]*100+"%", top: hovered.bounds[1]*100+"%",
              width: (hovered.bounds[2]-hovered.bounds[0])*100+"%", height: (hovered.bounds[3]-hovered.bounds[1])*100+"%",
            }} />}
            {(areaBox ? [areaBox] : anchor?.page===page ? anchor.rects : []).map((r,i)=>
              <span key={"picked-"+i} className="paper-reference-highlight" style={{left:r.x*100+"%",top:r.y*100+"%",width:r.width*100+"%",height:r.height*100+"%"}} />)}
            {notes
              .filter((n) => n.anchor?.page === page)
              .flatMap((n) =>
                n.anchor!.rects.map((r, i) => (
                  <span
                    key={n.id + ":" + i}
                    style={{
                      left: r.x * 100 + "%",
                      top: r.y * 100 + "%",
                      width: r.width * 100 + "%",
                      height: r.height * 100 + "%",
                    }}
                  />
                )),
              )}
          </div>
        </div>
      </div>
      </div>
      {active && toolsHost && showingTranslation && createPortal(<aside className="paper-translation" aria-label="论文译文">
        <header><strong>第 {page} 页译文</strong></header>
        <p role="status">{progress?.state === "queued" ? "等待翻译" : running && !progress?.total ? "正在解析论文…" :
          progress?.total ? `已译 ${progress.done} / ${progress.total} 段` : ""}</p>
        {running && !!progress?.remaining_seconds && <small>预计剩余约 {Math.ceil(progress.remaining_seconds / 60)} 分钟</small>}
        {progress && progress.total > 0 && running && <progress aria-label="整篇翻译进度" max={progress.total} value={progress.done}/>}
        {!!progress?.incomplete_pages?.length && <p className="notice">第 {progress.incomplete_pages.join("、")} 页有未识别的内容，请对照原页。</p>}
        {(translation.error || progress?.error) && <p role="alert">{translation.error || progress?.error}</p>}
        {progress && progress.state !== "complete" && <button disabled={translation.busy} onClick={() => void translation.update(running ? "DELETE" : "POST")}>
          {running ? "暂停翻译" : progress.state === "idle" ? "翻译论文" : "继续翻译"}
        </button>}
        {progress && progress.page === page && (progress.total > 0 || progress.state === "complete") && !translation.segments.length && <p>此页保留原版。</p>}
        {progress && <button onClick={() => setTextView(v=>!v)}>{textView ? "版式 PDF" : "段落文本"}</button>}
        {!textView ? <TranslatedPage apiKey={apiKey} documentId={doc.id} page={page} complete={progress?.state === "complete"}
          segments={translation.segments} hovered={hoveredId} onHover={id => {
            setHoveredId(id);
            const segment = translation.segments.find(s => s.id === id);
            if (!segment || !viewport.current || !sheet.current) return;
            const v = viewport.current.getBoundingClientRect(), r = sheet.current.getBoundingClientRect();
            const y = r.top + r.height * segment.bounds[1], x = r.left + r.width * segment.bounds[0];
            if (y < v.top || y > v.bottom - 20) viewport.current.scrollTop += y-v.top-15;
            if (x < v.left || x > v.right - 20) viewport.current.scrollLeft += x-v.left-15;
          }}/> : translation.segments.map(segment => {
          const [x,y,r,b] = segment.bounds;
          function locate() {
            setHoveredId(segment.id);
            const container = viewport.current, frame = sheet.current;
            if (!container || !frame) return;
            const pageBox = frame.getBoundingClientRect(), view = container.getBoundingClientRect();
            const top = pageBox.top + y*pageBox.height, left = pageBox.left + x*pageBox.width;
            if (top < view.top || top > view.bottom - 24) container.scrollTop += top - view.top - 12;
            if (left < view.left || left > view.right - 24) container.scrollLeft += left - view.left - 12;
          }
          return <article id={doc.id + segment.id} key={segment.id} tabIndex={0}
            className={segment.id === hoveredId ? "paired" : ""}
            onPointerEnter={locate} onPointerLeave={() => setHoveredId("")}
            onFocus={locate} onBlur={() => setHoveredId("")}>
            <div className={"translation-text " + segment.kind}>
              {segment.translation ? <Suspense fallback={segment.translation}><MarkdownContent content={segment.translation}/></Suspense>
                : <small>待译 · {segment.source}</small>}
            </div>
            {segment.translation && <button className="text-button" onClick={() => void newNote({
              page, quote: segment.source.slice(0, 12000), rects: [{x,y,width:r-x,height:b-y}]
            }, segment.translation!)}>译文加入笔记</button>}
          </article>;
        })}
      </aside>, toolsHost)}
      <div className="reader-selection">
        <span>
          <Icon name="quote" size={16} />
          {rendering
            ? "正在渲染…"
            : anchor
              ? `第 ${anchor.page} 页 · ${anchor.quote ? "已选 "+anchor.quote.length+" 字" : "已选区域"}`
              : "选中文字或框选图表，可在会话中引用"}
        </span>
        {active && actionsHost && createPortal(<button className="translate-button" disabled={translation.busy} aria-pressed={showingTranslation} onClick={() => {
          if (!showingTranslation) {
            setTextView(false);
            onShowTools(true);
            void translation.update("POST", true);
          }
          setBilingual(!showingTranslation);
          setHoveredId("");
        }}><Icon name="translate" />{showingTranslation ? "收起译文" : "查看译文"}</button>, actionsHost)}
        <button disabled={!anchor} onClick={() => void newNote(anchor)}>
          <Icon name="annotate" size={16} />添加批注
        </button>
      </div>
      {active &&
        toolsHost && !bilingual &&
        createPortal(
          <div className="reader-tools">
            <div className="action-row">
              <h2>论文笔记</h2>
              <button onClick={() => void newNote()}>新建</button>
            </div>
            {draft && (
              <>
                <p className="panel-hint">
                  {draft.anchor
                    ? `第 ${draft.anchor.page} 页批注`
                    : "整篇笔记"}
                </p>
                {draft.anchor && (
                  <blockquote>{draft.anchor.quote}</blockquote>
                )}
                <textarea
                  aria-label="笔记正文"
                  value={draft.content}
                  onChange={(e) => {
                    setEditor({ ...draft, content: e.target.value }, true);
                    setSaveStatus("待保存");
                  }}
                  placeholder="记录你的理解和问题…"
                />
                <p className="note-save-status" role="status">
                  {saveStatus}
                </p>
                <button onClick={() => void flush()}>保存笔记</button>
                {saveStatus.startsWith("保存失败") && (
                  <button
                    onClick={() => {
                      if (draftRef.current) {
                        setEditor(
                          {
                            ...draftRef.current,
                            id: crypto.randomUUID(),
                            revision: 0,
                          },
                          true,
                        );
                        void flush();
                      }
                    }}
                  >
                    草稿另存为新笔记
                  </button>
                )}
              </>
            )}
            <div className="paper-notes">
              {notes.map((n) => (
                <article key={n.id}>
                  <button
                    className="note-open"
                    onClick={() =>
                      void (async () => {
                        if (!(await flush())) return;
                        setEditor(n);
                        setSaveStatus("已保存");
                        if (n.anchor) setPage(n.anchor.page);
                      })()
                    }
                  >
                    <strong>
                      {n.anchor ? `第 ${n.anchor.page} 页` : "整篇笔记"}
                    </strong>
                    <p>{n.content || n.anchor?.quote || "空笔记"}</p>
                  </button>
                  <button
                    className="text-button"
                    onClick={() =>
                      void (async () => {
                        if (!window.confirm("删除这条笔记？")) return;
                        if (!(await flush())) return;
                        try {
                          await libraryRequest(
                            apiKey,
                            `/documents/${doc.id}/notes/${n.id}`,
                            { method: "DELETE" },
                          );
                          setNotes((values) =>
                            values.filter((v) => v.id !== n.id),
                          );
                          if (draftRef.current?.id === n.id) {
                            setEditor(null);
                            localStorage.removeItem(draftKey);
                          }
                        } catch (e) {
                          setSaveStatus(userFacingError(e));
                        }
                      })()
                    }
                  >
                    删除
                  </button>
                </article>
              ))}
            </div>
            {!notes.length && !draft && (
              <p className="panel-hint">
                可以随手记录整篇笔记，也可以选择原文创建批注。
              </p>
            )}
          </div>,
          toolsHost,
        )}
    </section>
  );
}
