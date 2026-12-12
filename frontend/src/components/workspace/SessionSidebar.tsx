import { Fragment, useCallback, useMemo, useRef, useState, type ReactNode } from "react";
import { AppNavigation, type NavigationProps } from "../AppNavigation";
import { Icon } from "../Icon";

import { statusLabel } from "../../lib/labels";
import type { Session } from "../../types";

function dateGroup(updated: string, today: Date) {
  const date = new Date(updated);
  if (Number.isNaN(date.valueOf())) return "其他会话";
  const days = (Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()) -
    Date.UTC(date.getFullYear(), date.getMonth(), date.getDate())) / 86400000;
  return days <= 0 ? "今天" : days === 1 ? "昨天" : days < 7 ? "过去 7 天" : "更早";
}

export function SessionSidebar({
  hidden = false,
  navigation,
  children,
  sessions,
  activeSessionId,
  sessionRunStatuses,
  isSending,
  onSelectSession,
  onStartSession,
  onRemoveActiveSession,
}: {
  hidden?: boolean;
  navigation?: NavigationProps;
  children?: ReactNode;
  sessions: Session[];
  activeSessionId: string | null;
  sessionRunStatuses: Record<string, string>;
  isSending: boolean;
  onSelectSession: (sessionId: string) => void;
  onStartSession: () => void;
  onRemoveActiveSession: () => void;
}) {
  const [query, setQuery] = useState<string | null>(null);
  const term = query?.trim().toLowerCase();
  const scroll = useRef(0);
  const restorePosition = useCallback((list: HTMLElement | null) => {
    if (list) list.scrollTop = scroll.current;
  }, []);
  const results = useMemo(() => {
    const today = new Date();
    return sessions
      .filter(session => !term || [session.title, session.preview].some(text => text?.toLowerCase().includes(term)))
      .map(session => ({ session, group: dateGroup(session.updated_at, today) }))
      .sort((a, b) => Date.parse(b.session.updated_at) - Date.parse(a.session.updated_at));
  }, [sessions, term]);

  const create = (
    <button type="button" className="create-session" aria-label="新建会话" aria-keyshortcuts="Alt+N"
      onClick={() => { setQuery(null); onStartSession(); }}>
      <Icon name="note" />新建会话<kbd>Alt N</kbd>
    </button>
  );
  const history = (
    <>
      <div className="sidebar-heading">
        {query === null ? <h2>{results[0]?.group || "对话"}</h2> : (
          <input type="search" autoFocus aria-label="搜索会话" placeholder="搜索标题或内容摘要"
            value={query} onChange={event => setQuery(event.target.value)}
            onKeyDown={event => { if (event.key === "Escape") setQuery(null); }} />
        )}
        <button className="icon-button" type="button" aria-label={query === null ? "搜索会话" : "关闭会话搜索"}
          onClick={() => setQuery(query === null ? "" : null)}>
          <Icon name={query === null ? "search" : "close"} size={16} />
        </button>
      </div>
      <nav className="session-list" aria-label="对话列表" ref={restorePosition}
        onScroll={event => { scroll.current = event.currentTarget.scrollTop; }}>
        {results.map(({ session, group }, index) => {
          const status = sessionRunStatuses[session.thread_id];
          const active = session.thread_id === activeSessionId;
          return (
            <Fragment key={session.thread_id}>
              {index > 0 && results[index - 1].group !== group && <div className="session-day">{group}</div>}
              <button className={`session-item ${active ? "active" : ""}`} aria-current={active || undefined}
                title={[session.title, session.preview || "尚未开始"].join("\n")}
                onClick={() => onSelectSession(session.thread_id)}>
                <Icon name="chat" size={16} />
                <strong>{session.title}</strong>
                {status && <span className={`status status-${status}`}>{statusLabel(status)}</span>}
                {session.preview && <span className="session-preview">{session.preview}</span>}
              </button>
            </Fragment>
          );
        })}
        {!results.length && <p className="panel-hint">{term ? "未找到匹配的会话" : "暂无会话"}</p>}
      </nav>
      {activeSessionId && (
        <button className="text-button danger delete-session" onClick={onRemoveActiveSession} disabled={isSending}>
          <Icon name="delete" size={15} />删除当前会话
        </button>
      )}
    </>
  );
  return (
    <aside id="session-sidebar" className="session-sidebar" aria-label="会话列表" hidden={hidden}>
      {navigation ? <AppNavigation {...navigation} create={create}>{history}</AppNavigation> : <>{create}{history}</>}
      {children}
    </aside>
  );
}
