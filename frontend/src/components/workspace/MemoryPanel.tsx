import { useEffect, useMemo, useState } from "react";
import { userFacingError } from "../../lib/errors";
import { memoryApi, type MemoryNote, type Notebook } from "../../lib/memoryApi";
import "./memory.css";

const stateLabel = { active: "有效", candidate: "旧版待确认", archived: "已归档", superseded: "旧版本" };
const originLabel = { model: "模型自动维护", manual: "手动维护", user: "来自用户消息", research: "来自研究任务", suggestion: "整理建议 · 用户原话" };

function source(note: MemoryNote) {
  return [originLabel[note.source], new Date(note.created_at).toLocaleString(), note.source_id].filter(Boolean).join(" · ");
}

interface Props {
  session: string;
  title: string;
  apiKey: string;
  visible: boolean;
}

export function MemoryPanel({ session, title, apiKey, visible }: Props) {
  const api = useMemo(() => memoryApi(apiKey, session), [apiKey, session]);
  const [data, setData] = useState<Notebook>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [topicName, setTopicName] = useState("");
  const [kind, setKind] = useState("note");
  const [content, setContent] = useState("");
  const [filter, setFilter] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const [editing, setEditing] = useState<MemoryNote>();
  const [versions, setVersions] = useState<MemoryNote[]>([]);
  const [deleting, setDeleting] = useState("");

  useEffect(() => {
    if (!session || !visible) return;
    let current = true;
    api.read().then(value => {
      if (!current) return;
      setData(value);
      setError("");
    })
      .catch(e => { if (current) setError(userFacingError(e)); });
    return () => { current = false; };
  }, [api, session, visible]);

  async function apply(operation: () => Promise<Notebook>) {
    setBusy(true);
    setError("");
    try {
      const updated = await operation();
      setData(updated);
      setEditing(undefined);
      setVersions([]);
      setDeleting("");
      if (updated.topic !== data?.topic) {
        setTopicName("");
        setFilter("");
        setContent("");
        setShowArchived(false);
      }
      return true;
    } catch (e) {
      setError(userFacingError(e));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function inspect(id: string) {
    if (versions[0]?.id === id) return setVersions([]);
    setBusy(true);
    setError("");
    try {
      setVersions(await api.history(id));
    } catch (e) {
      setError(userFacingError(e));
    } finally {
      setBusy(false);
    }
  }

  if (!session) return <p>请先选择或新建一个会话。</p>;
  if (!data) return error ? <p role="alert">{error} <button className="text-button" onClick={() => void apply(api.read)}>重试</button></p> : <p>正在读取记忆…</p>;

  const { topic, topics, kinds, notes } = data;
  const filtered = notes.filter(note => (note.status === "archived") === showArchived &&
    note.content.toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()));
  const archivedCount = notes.filter(note => note.status === "archived").length;

  return <section className="memory-panel settings-content" aria-label="记忆中心">
    <div className="memory-heading">
      <h2>当前会话 · {title}</h2>
      <button className="text-button" disabled={busy} onClick={() => void apply(api.read)}>刷新</button>
    </div>
    <fieldset disabled={busy}>
      <form className="memory-row" onSubmit={async e => {
        e.preventDefault();
        if (topicName.trim()) await apply(() => api.bind(topic, "", topicName.trim()));
      }}>
        <select aria-label="会话所属课题" value={topic} onChange={e => void apply(() => api.bind(topic, e.target.value))}>
          <option value="">仅当前会话</option>
          {topics.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
        <input aria-label="新课题名称" placeholder="新课题名称" maxLength={80} value={topicName} onChange={e => setTopicName(e.target.value)} />
        <button className="button button-secondary" disabled={!topicName.trim()}>创建并加入</button>
      </form>
      <p className="memory-help">模型自动添加、修订和归档记忆，更改直接生效。同一课题的会话共享研究记忆。切换课题不会搬移笔记或清空当前对话。删除会话会清除私有记忆，已保存的课题笔记会保留。</p>
      <form className="memory-row" onSubmit={async e => {
        e.preventDefault();
        if (content.trim() && await apply(() => api.add(topic, kind, content.trim()))) {
          setContent("");
          setShowArchived(false);
          setFilter("");
        }
      }}>
        <select aria-label="记忆类别" value={kind} onChange={e => setKind(e.target.value)}>
          {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <input aria-label="记忆内容" placeholder="写下决定、约束或待解决的问题" maxLength={600} value={content} onChange={e => setContent(e.target.value)} />
        <button className="button button-primary" disabled={!content.trim()}>添加记忆</button>
      </form>
      {error && <p role="alert" className="notice">{error}</p>}
      <div className="memory-row memory-filter">
        <input type="search" aria-label="搜索记忆" placeholder="搜索记忆" value={filter} onChange={e => setFilter(e.target.value)} />
        <button className="text-button" onClick={() => setShowArchived(!showArchived)}>
          {showArchived ? "返回当前记忆" : "查看归档 (" + archivedCount + ")"}
        </button>
      </div>
      {!filtered.length && <p className="memory-help">{filter ? "没有匹配的记忆。" : showArchived ? "尚无归档。" : "尚无记录。模型会主动整理决定、假设和研究流程。"}</p>}
      {filtered.map(note => <article key={note.id} className="memory-note">
        <div className="memory-label">{note.pinned ? "已固定 · " : ""}{kinds[note.kind]} · {stateLabel[note.status]}</div>
        {editing?.id === note.id ? <form className="memory-row" onSubmit={e => {
          e.preventDefault();
          void apply(() => api.edit(topic, note.id, { content: editing.content }));
        }}>
          <input autoFocus aria-label="修改记忆" maxLength={600} value={editing.content} onChange={e => setEditing({ ...editing, content: e.target.value })} />
          <button className="button button-primary" disabled={!editing.content.trim()}>保存</button>
          <button type="button" className="text-button" onClick={() => setEditing(undefined)}>取消</button>
        </form> : <p>{note.content}</p>}
        <small>{source(note)}</small>
        <div className="memory-row">
          {note.status === "active" && <button className="text-button" onClick={() => void apply(() => api.edit(topic, note.id, { pinned: !note.pinned }))}>{note.pinned ? "取消固定" : "固定"}</button>}
          <button className="text-button" onClick={() => setEditing(note)}>编辑</button>
          <button className="text-button" onClick={() => void inspect(note.id)}>{versions[0]?.id === note.id ? "收起历史" : "历史版本"}</button>
          {note.status !== "active" && <button className="text-button" onClick={() => void apply(() => api.edit(topic, note.id, { status: "active" }))}>{showArchived ? "恢复" : "确认使用"}</button>}
          {!showArchived && <button className="text-button" onClick={() => void apply(() => api.edit(topic, note.id, { status: "archived" }))}>归档</button>}
          <button className="text-button danger" onClick={() => setDeleting(note.id)}>删除</button>
        </div>
        {deleting === note.id && <div className="memory-row memory-confirm">
          <span>永久删除这条记忆和所有版本？原始对话与研究报告仍保留。</span>
          <button className="text-button danger" onClick={() => void apply(() => api.forget(topic, note.id))}>确认删除</button>
          <button className="text-button" onClick={() => setDeleting("")}>取消</button>
        </div>}
        {versions[0]?.id === note.id && <ol>{versions.map(version => <li key={version.id}>
          {version.content}<br /><small>{stateLabel[version.status]} · {source(version)} · ID {version.id}</small>
        </li>)}</ol>}
      </article>)}
    </fieldset>
  </section>;
}
