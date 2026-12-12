import type { LibraryDocument } from "../../lib/library";
import { Icon } from "../Icon";

export function ContinueReading({ documents, onRead, onLibrary }: {
  documents: LibraryDocument[];
  onRead: (document: LibraryDocument) => void;
  onLibrary: () => void;
}) {
  const unfinished = documents.filter(doc => !doc.trashed && doc.progress.page && doc.progress.page < doc.pages).slice(0, 3);
  return (
    <section className="continue-reading">
      <header>
        <h2><Icon name="book" />{unfinished.length ? "继续阅读" : "阅读论文"}</h2>
        <button type="button" className="text-button" onClick={onLibrary}>打开论文库<Icon name="right" size={14} /></button>
      </header>
      {!unfinished.length && <p className="empty-panel">从论文库打开 PDF，选中文字或框选图表后即可提问。</p>}
      {unfinished.map(doc => (
        <button className="resume-paper" key={doc.id} onClick={() => onRead(doc)} title={doc.name} type="button">
          <span className="paper-symbol"><Icon name="page" size={23} />PDF</span>
          <span>
            <b>{doc.name}</b>
            <small><progress value={doc.progress.page} max={doc.pages} />第 {doc.progress.page} / {doc.pages} 页</small>
          </span>
        </button>
      ))}
    </section>
  );
}
