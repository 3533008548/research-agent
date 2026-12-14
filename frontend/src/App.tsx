import { lazy, Suspense, useCallback, useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type DragEvent } from "react";
import { ReaderErrorBoundary } from "./components/ReaderErrorBoundary";
import { Icon } from "./components/Icon";
import { ContinueReading } from "./components/workspace/ContinueReading";
import { AppNavigation } from "./components/AppNavigation";
import { statusLabel } from "./lib/labels";
import { ChatSurface } from "./components/workspace/ChatSurface";
import { ChatPanel } from "./components/workspace/ChatPanel";
import { RunInspector } from "./components/RunInspector";
import { DailyPanel } from "./components/workspace/DailyPanel";
import { DailyRunPanel } from "./components/workspace/SimplePanels";
import { RunsPanel } from "./components/workspace/RunsPanel";
import { userFacingError } from "./lib/errors";
import type { AppPage, Notice, WorkbenchTab } from "./lib/workspace";
import { useConversation } from "./hooks/useConversation";
import { useDailyWorkspace } from "./hooks/useDailyWorkspace";
import { useRunCenter } from "./hooks/useRunCenter";
import { useWorkspaceLayout } from "./hooks/useWorkspaceLayout";
import { SidebarResizeHandle } from "./components/SidebarResizeHandle";
import { SessionSidebar } from "./components/workspace/SessionSidebar";

import { TranslationNotices } from "./components/workspace/TranslationNotices";
import { LibraryPanel } from "./components/workspace/LibraryPanel";
import { SettingsPanel } from "./components/workspace/SettingsPanel";
import { useLibrary } from "./hooks/useLibrary";
import { type LibraryDocument, type PaperReference, type PaperLocation, paperReferenceLink, fileSize } from "./lib/library";
const PaperReader = lazy(() => import("./components/workspace/PaperReader").then(module => ({default: module.PaperReader})));

const API_TOKEN_KEY = "research-agent.api-token";

function SidebarIcon({ side }: { side: "left" | "right" }) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
      <rect x="2.5" y="3.5" width="15" height="13" rx="2" />
      <path d={side === "left" ? "M7.5 4v12" : "M12.5 4v12"} />
    </svg>
  );
}

export function App() {
  const [apiKey, setApiKey] = useState(() => sessionStorage.getItem(API_TOKEN_KEY) || "");
  const [apiKeyDraft, setApiKeyDraft] = useState(() => sessionStorage.getItem(API_TOKEN_KEY) || "");

  const [appPage, setAppPage] = useState<AppPage>("workspace");
  const [settingsOpened, setSettingsOpened] = useState(false);
  const layout = useWorkspaceLayout(appPage === "workspace");
  const { chatDocked, setChatDocked } = layout;
  const chatDockedRef = useRef(chatDocked);
  useLayoutEffect(() => { chatDockedRef.current = chatDocked; }, [chatDocked]);
  const [rightPane, setRightPane] = useState<"chat" | "tools">("chat");
  const [referenceLocation, setReferenceLocation] = useState<PaperLocation | null>(null);
  const [comparisonSource, setComparisonSource] = useState<PaperReference | null>(null);
  const [draggingChat, setDraggingChat] = useState(false);
  const [dropHovered, setDropHovered] = useState(false);
  const [centerChatHost, setCenterChatHost] = useState<HTMLDivElement | null>(null);
  const [rightChatHost, setRightChatHost] = useState<HTMLDivElement | null>(null);
  const lastContentTab = useRef<string | null>(null);
  const chatScrollTop = useRef(0);
  const centerChatTab = useRef<HTMLButtonElement>(null);
  const rightChatTab = useRef<HTMLButtonElement>(null);
  const library = useLibrary(apiKey);
  const [selectedDocument, setSelectedDocument] = useState<LibraryDocument | null>(null);
  const [settingsSection, setSettingsSection] = useState<"general"|"daily"|"profile"|"memory">("general");
  const [translationRequest, setTranslationRequest] = useState({id:"", sequence:0});
  const [readerActions, setReaderActions] = useState<HTMLDivElement | null>(null);
  const [readerTools, setReaderTools] = useState<HTMLDivElement | null>(null);
  const [showRunTools, setShowRunTools] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [notice, setNotice] = useState<Notice>(null);
  const [workbenchTabs, setWorkbenchTabs] = useState<WorkbenchTab[]>([
    { id: "chat", kind: "chat", title: "对话" },
  ]);
  const [activeWorkbenchTabId, setActiveWorkbenchTabId] = useState("chat");
  const activateWorkbenchTab = useCallback((tabId: string) => {
    // Session loading can finish after a drag; use the current destination.
    if (tabId === "chat" && chatDockedRef.current) {
      setRightPane("chat");
      layout.showRight();
    } else setActiveWorkbenchTabId(tabId);
  }, [layout.showRight]);
  const openWorkbenchTab = useCallback((tabId: string) => {
    setAppPage("workspace");
    activateWorkbenchTab(tabId);
  }, [activateWorkbenchTab]);

  const conversation = useConversation({ apiKey, setNotice, setActiveWorkbenchTabId: activateWorkbenchTab, setIsLoading });
  const {
    sessions, activeSessionId, sessionUsage, sessionRunStatuses, setSessionUsage,
    currentRun, runEvents, isSending, isCancelling, stopCurrentRun, retryCurrentChat,
    draft, setDraft, setMode, paperReferences, setPaperReferences, messageListRef,
    loadWorkspace, selectSession, startSession, removeActiveSession,
  } = conversation;
  const workspace = { apiKey, setNotice, setWorkbenchTabs, setActiveWorkbenchTabId: openWorkbenchTab };
  const daily = useDailyWorkspace(workspace);
  const {
    dailyCurrentRun, dailyRunEvents, dailyCancelling, stopDailyRun, startDailyAction,
    keywords, keywordDraft, setKeywordDraft, addDailyKeyword, removeDailyKeyword, loadKeywords, loadDailyCenter,
  } = daily;
  const runCenter = useRunCenter({
    ...workspace, activeSessionId, setSessionUsage, replaceDailyRuns: daily.replaceDailyRuns,
  });
  const { openRunCenter } = runCenter;

  const centerTabs = workbenchTabs.filter(tab => !chatDocked || tab.kind !== "chat");
  const activeWorkbenchTab = centerTabs.find(tab => tab.id === activeWorkbenchTabId) || centerTabs[0];
  useEffect(() => {
    if (activeWorkbenchTab && activeWorkbenchTab.kind !== "chat") lastContentTab.current = activeWorkbenchTab.id;
  }, [activeWorkbenchTab?.id]);
  useEffect(() => {
    if (layout.layoutMode === "stacked") { setDraggingChat(false); setDropHovered(false); }
  }, [layout.layoutMode]);

  function moveChat(toRight: boolean) {
    // Capture before React hides the old host (hidden elements report zero).
    chatScrollTop.current = messageListRef.current?.scrollTop || 0;
    setDraggingChat(false);
    setDropHovered(false);
    if (toRight) {
      const fallback = workbenchTabs.find(tab => tab.id === lastContentTab.current)
        || workbenchTabs.find(tab => tab.kind === "paper") || workbenchTabs.find(tab => tab.kind !== "chat");
      if (activeWorkbenchTab?.kind === "chat") setActiveWorkbenchTabId(fallback?.id || "");
      setRightPane("chat");
    } else setActiveWorkbenchTabId("chat");
    setChatDocked(toRight);
    requestAnimationFrame(() => (toRight ? rightChatTab : centerChatTab).current?.focus({ preventScroll: true }));
  }
  function beginChatDrag(event: DragEvent) {
    if (layout.layoutMode === "stacked") { event.preventDefault(); return; }
    event.dataTransfer.setData("application/x-research-workbench-tab", "chat");
    event.dataTransfer.effectAllowed = "move";
    setDraggingChat(true);
  }
  function endChatDrag() { setDraggingChat(false); setDropHovered(false); }
  function showRunDetails() {
    setRightPane("tools");
    setShowRunTools(true);
    layout.showRight();
  }
  function showReaderTools(translation = false) {
    setRightPane("tools");
    setShowRunTools(false);
    layout.showRight(translation);
  }
  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  function navigate(page: AppPage) {
    setAppPage(page);
    endChatDrag();
    if (page === "settings") setSettingsOpened(true);
    if (page === "library") void library.load();
  }
  function loadDailySettings() {
    void loadKeywords().catch(error => setNotice({ kind: "error", text: userFacingError(error) }));
    void loadDailyCenter();
  }
  function openPaper(document: LibraryDocument) {
    const id = `paper:${document.id}`;
    setReferenceLocation(null);
    setWorkbenchTabs(tabs => tabs.some(t => t.id === id) ? tabs : [...tabs, {id, kind:"paper", title:document.name, documentId:document.id}]);
    openWorkbenchTab(id);
    setShowRunTools(false);
  }
  function showReadingChat() {
    setMode("chat");
    setRightPane("chat");
    if (chatDocked) {
      layout.showRight();
    } else {
      chatScrollTop.current = messageListRef.current?.scrollTop || 0;
      setChatDocked(true);
    }
  }
  function openPaperWithChat(document: LibraryDocument) {
    openPaper(document);
    showReadingChat();
  }
  const comparing = paperReferences.length === 1 && paperReferences[0] === comparisonSource;
  function addPaperReference(reference: PaperReference) {
    if (!activeSessionId) {
      setNotice({ kind: "info", text: "请先新建会话，再引用所选内容。" });
      return;
    }
    if (comparing && paperReferenceLink(paperReferences[0]) === paperReferenceLink(reference)) return;
    setPaperReferences(comparing ? [paperReferences[0], reference] : [reference]);
    setComparisonSource(null);
    showReadingChat();
    requestAnimationFrame(() => {
      const input = rightChatHost?.querySelector<HTMLTextAreaElement>(".composer textarea");
      input?.focus({ preventScroll: true });
      if (layout.layoutMode === "stacked") input?.scrollIntoView({ block: "nearest" });
    });
  }
  async function locateReference(location: PaperLocation) {
    let document = library.data.documents.find(d => d.id === location.document_id && !d.trashed);
    if (!document) document = (await library.load())?.documents.find(d => d.id === location.document_id && !d.trashed);
    if (!document || location.page > document.pages) {
      setNotice({ kind: "info", text: "原论文已移除，或引用页码已失效。" });
      return;
    }
    openPaperWithChat(document);
    setReferenceLocation({ ...location });
  }
  function readWithAssistant(document: LibraryDocument) {
    const prompt = `请阅读论文“${document.name}”，调用 read_pdf，url_or_path 使用 ${JSON.stringify(`library/${document.id}.pdf`)}，max_pages 使用 ${Math.min(document.pages, 100)}，并建立可检索的论文索引。`;
    setDraft(draft.trim() ? `${draft}\n\n${prompt}` : prompt);
    setMode("chat");
    openWorkbenchTab("chat");
  }
  useEffect(() => {
    setSelectedDocument(current => current ? library.data.documents.find(d => d.id === current.id) || null : null);
  }, [library.data.documents]);
  function closeWorkbenchTab(tabId: string) {
    if (tabId === "chat") {
      return;
    }
    const closingIndex = workbenchTabs.findIndex((tab) => tab.id === tabId);
    const fallbackTabId = [...workbenchTabs.slice(0, closingIndex)].reverse().find(tab => !chatDocked || tab.kind !== "chat")?.id
      || workbenchTabs.find(tab => tab.id !== tabId && (!chatDocked || tab.kind !== "chat"))?.id || "";
    setWorkbenchTabs((current) => current.filter((tab) => tab.id !== tabId));
    setActiveWorkbenchTabId((current) => current === tabId ? fallbackTabId : current);
  }

  function applyApiKey() {
    const nextKey = apiKeyDraft.trim();
    if (nextKey) {
      sessionStorage.setItem(API_TOKEN_KEY, nextKey);
    } else {
      sessionStorage.removeItem(API_TOKEN_KEY);
    }
    setApiKey(nextKey);
  }

  const inspectingDaily = activeWorkbenchTab?.kind === "dailyRun";
  const inspectedRun = inspectingDaily ? dailyCurrentRun : currentRun;
  const inspectedEvents = inspectingDaily ? dailyRunEvents : runEvents;
  const activeSessionTitle = sessions.find((session) => session.thread_id === activeSessionId)?.title || "对话";
  const runNeedsAttention = inspectedRun && ["failed", "partial_failed"].includes(inspectedRun.status);

  const newSession = useEffectEvent((event: KeyboardEvent) => {
    if (appPage !== "workspace" || isLoading || !event.altKey || event.ctrlKey || event.shiftKey ||
        event.metaKey || event.code !== "KeyN" || event.defaultPrevented || event.repeat || event.isComposing) return;
    event.preventDefault();
    void startSession();
  });
  useEffect(() => {
    window.addEventListener("keydown", newSession);
    return () => window.removeEventListener("keydown", newSession);
  }, []);

  const expanded = layout.leftVisible && layout.viewportWidth >= 876;
  const rail = appPage !== "workspace" || !expanded;
  const navigation = {
    page: appPage, onNavigate: navigate,
    paperCount: library.data.documents.filter(document => !document.trashed).length,
    onHistory: () => void openRunCenter(),
    onDaily: () => {
      setSettingsSection("daily");
      navigate("settings");
      loadDailySettings();
    },
  };
  const dockHeader = chatDocked && layout.rightVisible;
  const runStatus = inspectedRun && (
    <button type="button" className={`run-status-button status status-${inspectedRun.status}`}
      onClick={showRunDetails} aria-label={`查看运行详情：${statusLabel(inspectedRun.status)}`} title="查看运行详情">
      {statusLabel(inspectedRun.status)}
    </button>
  );
  const rightToggle = (
    <button type="button" className="icon-button" onClick={layout.toggleRight}
      aria-controls="run-inspector" aria-expanded={layout.rightVisible}
      aria-label={layout.rightVisible ? (chatDocked ? "隐藏右侧栏" : "隐藏运行检查器") : (chatDocked ? "显示右侧栏" : "显示运行检查器")}
      title={layout.rightVisible ? "隐藏右侧栏" : "显示右侧栏"}
    ><SidebarIcon side="right" /></button>
  );

  return (
    <main className={rail ? "app-shell" : "app-shell integrated-navigation"}>
      {rail && <AppNavigation {...navigation} />}
      <div className="app-pages">
      <div
        id="app-page-workspace"
        hidden={appPage !== "workspace"}
        ref={layout.workspaceRef}
        style={layout.workspaceStyle}
        className={["workspace", !layout.leftVisible && "workspace-left-hidden", !layout.rightVisible && "workspace-right-hidden"].filter(Boolean).join(" ")}
      >
        <SessionSidebar
          navigation={rail ? undefined : navigation}
          hidden={!layout.leftVisible}
          sessions={sessions}
          activeSessionId={activeSessionId}
          sessionRunStatuses={sessionRunStatuses}
          isSending={isSending}
          onSelectSession={(sessionId) => void selectSession(sessionId)}
          onStartSession={() => void startSession()}
          onRemoveActiveSession={() => void removeActiveSession()}
        >
          {layout.leftResizeProps && <SidebarResizeHandle {...layout.leftResizeProps} />}
        </SessionSidebar>

        <section className={`conversation ${activeWorkbenchTab?.kind === "chat" ? "conversation-chat" : activeWorkbenchTab?.kind === "paper" ? "conversation-paper" : ""}`} aria-label="研究工作台">
          <div className="workbench-header">
            <button
              type="button"
              className="icon-button"
              onClick={layout.toggleLeft}
              aria-controls="session-sidebar"
              aria-expanded={layout.leftVisible}
              aria-label={layout.leftVisible ? "隐藏会话侧栏" : "显示会话侧栏"}
              title={layout.leftVisible ? "隐藏会话侧栏" : "显示会话侧栏"}
            ><SidebarIcon side="left" /></button>
            {activeWorkbenchTab?.kind === "chat" && <span className="workbench-crumb">工作台<Icon name="right" size={14} /></span>}
          <div className="workbench-tabs" role="tablist" aria-label="工作台页面">
            {centerTabs.map((tab) => (
              <div className={`workbench-tab ${tab.id === activeWorkbenchTab?.id ? "active" : ""} ${tab.kind === "chat" ? "draggable-chat-tab" : ""}`} key={tab.id}
                draggable={tab.kind === "chat" && layout.layoutMode !== "stacked"}
                onDragStart={tab.kind === "chat" ? beginChatDrag : undefined}
                onDragEnd={endChatDrag}>
                <button
                  type="button"
                  role="tab"
                  ref={tab.kind === "chat" ? centerChatTab : undefined}
                  aria-controls={tab.kind === "chat" ? "center-chat-panel" : undefined}
                  aria-selected={tab.id === activeWorkbenchTab?.id}
                  onClick={() => activateWorkbenchTab(tab.id)}
                  aria-keyshortcuts={tab.kind === "chat" ? "Alt+Shift+ArrowRight" : undefined}
                  onKeyDown={event => {
                    if (tab.kind === "chat" && event.altKey && event.shiftKey && event.key === "ArrowRight" && layout.layoutMode !== "stacked") {
                      event.preventDefault(); moveChat(true);
                    }
                  }}
                  title={tab.kind === "chat" ? `${activeSessionTitle} · 拖到右侧栏打开（Alt+Shift+→）` : tab.kind === "paper" ? library.data.documents.find(d => d.id === tab.documentId)?.name || tab.title : tab.title}
                >
                  <Icon name={tab.kind === "dailyRun" ? "calendar" : tab.kind === "runs" ? "clock" : tab.kind === "paper" ? "page" : "chat"} size={17} />
                  <span>{tab.kind === "chat" ? activeSessionTitle : tab.kind === "paper" ? library.data.documents.find(d => d.id === tab.documentId)?.name || tab.title : tab.title}</span>
                </button>
                {tab.kind !== "chat" && (
                  <button
                    className="workbench-tab-close"
                    type="button"
                    onClick={() => closeWorkbenchTab(tab.id)}
                    aria-label={`关闭 ${tab.title}`}
                  >
                    <Icon name="close" size={14} />
                  </button>
                )}
              </div>
            ))}
          </div>
            <div className="reader-actions" ref={setReaderActions} />
            {!dockHeader && <>{runStatus}{rightToggle}</>}
          </div>

          {appPage === "workspace" && notice && <p className={`notice notice-${notice.kind}`}>{notice.text}</p>}
          {!layout.rightVisible && runNeedsAttention && (
            <p className="run-alert" role="status">
              <span>任务{statusLabel(inspectedRun.status)}{inspectedRun.error_type ? `：${inspectedRun.error_type}` : ""}</span>
              <button className="text-button" type="button" onClick={showRunDetails}>查看运行详情</button>
            </p>
          )}
          <Suspense fallback={<p>正在加载阅读器…</p>}>{workbenchTabs.filter(t => t.kind === "paper").map(tab => {
            if (tab.kind !== "paper") return null;
            const document = library.data.documents.find(d => d.id === tab.documentId);
            return document && <div key={tab.id} className="reader-boundary-host" hidden={activeWorkbenchTab?.id !== tab.id}><ReaderErrorBoundary><PaperReader apiKey={apiKey} document={document} active={appPage === "workspace" && activeWorkbenchTab?.id === tab.id} openTranslationRequest={translationRequest.id === document.id ? translationRequest.sequence : 0} toolsVisible={layout.rightVisible && !showRunTools && (!chatDocked || rightPane==="tools")} actionsHost={readerActions} toolsHost={readerTools} onShowTools={showReaderTools} onReference={addPaperReference} location={referenceLocation?.document_id===document.id ? referenceLocation : null} onProgress={(id,progress) => {library.rememberProgress(id,progress);if(selectedDocument?.id===id)setSelectedDocument(current => current && {...current,progress});}}/></ReaderErrorBoundary></div>;
          })}</Suspense>
          {activeWorkbenchTab?.kind === "paper" ? null : activeWorkbenchTab?.kind === "dailyRun" ? (
            <DailyRunPanel title={activeWorkbenchTab.title} detail={activeWorkbenchTab.detail} />
          ) : activeWorkbenchTab?.kind === "runs" ? (
            <RunsPanel apiKey={apiKey} center={runCenter} sessionUsage={sessionUsage} />
          ) : (
            !chatDocked ? null : <div className="empty-state dock-empty-workbench"><h2>在这里阅读，在右侧对话</h2><p>从左侧论文库打开一篇论文，即可边读边聊。</p></div>
          )}
          <div id="center-chat-panel" role="tabpanel" aria-label={activeSessionTitle} ref={setCenterChatHost} className="chat-host" hidden={chatDocked || activeWorkbenchTab?.kind !== "chat"} />
        </section>

        <aside id="run-inspector" className={`run-inspector right-workspace ${chatDocked ? "has-docked-chat" : ""}`} aria-label="右侧栏" hidden={!layout.rightVisible}>
          {layout.rightResizeProps && <SidebarResizeHandle {...layout.rightResizeProps} />}
          {chatDocked && <div className="dock-header">
          <div className="right-workspace-tabs" role="tablist" aria-label="右侧栏页面">
            <div className={`workbench-tab draggable-chat-tab ${rightPane === "chat" ? "active" : ""}`}
              draggable={layout.layoutMode !== "stacked"} onDragStart={beginChatDrag} onDragEnd={endChatDrag}>
              <button ref={rightChatTab} type="button" role="tab" aria-controls="right-chat-panel" aria-selected={rightPane === "chat"} onClick={() => setRightPane("chat")}
                title={`${activeSessionTitle} · 拖回工作台顶部（Alt+Shift+←）`} aria-keyshortcuts="Alt+Shift+ArrowLeft"
                onKeyDown={event => {
                  if (event.altKey && event.shiftKey && event.key === "ArrowLeft") { event.preventDefault(); moveChat(false); }
                }}><Icon name="chat" size={17} /><span>{activeSessionTitle}</span></button>
            </div>
            <div className={`workbench-tab ${rightPane === "tools" ? "active" : ""}`}>
              <button type="button" role="tab" aria-controls="right-tools-panel" aria-selected={rightPane === "tools"} onClick={() => setRightPane("tools")}><Icon name="activity" size={17} /><span>辅助 / 运行</span></button>
            </div>
          </div>
          {runStatus}{rightToggle}
          </div>}
          <div id="right-chat-panel" role="tabpanel" aria-label={activeSessionTitle} ref={setRightChatHost} className="chat-host" hidden={!chatDocked || rightPane !== "chat"} />
          <div id="right-tools-panel" className="right-tools-host" hidden={chatDocked && rightPane !== "tools"}>
          {activeWorkbenchTab?.kind === "paper" && !showRunTools ? <section className="context-panel">
            <div className="context-toolbar"><strong>阅读辅助</strong><button className="text-button" onClick={() => setShowRunTools(true)}>运行</button></div>
            <div className="run-inspector-content"><div ref={setReaderTools}/></div>
          </section> : <RunInspector
            embedded
            run={inspectedRun}
            events={inspectedEvents}
            onCancel={() => void (inspectingDaily ? stopDailyRun() : stopCurrentRun())}
            onRetry={() => void retryCurrentChat()}
            idleContent={<ContinueReading documents={library.data.documents} onRead={openPaperWithChat} onLibrary={() => navigate("library")} />}
            cancelling={inspectingDaily ? dailyCancelling : isCancelling}
          >
            {showRunTools && <button className="button button-secondary" onClick={() => setShowRunTools(false)}>返回阅读 / 文件详情</button>}
          </RunInspector>}
          </div>
        </aside>
        <ChatSurface target={chatDocked ? rightChatHost : centerChatHost} scrollTop={chatScrollTop.current}>
            <ChatPanel
              apiKey={apiKey}
              conversation={conversation}
              onOpenMemory={appPage === "workspace" ? () => {
                setSettingsSection("memory");
                navigate("settings");
              } : undefined}
              isLoading={isLoading}
              onLocateReference={locateReference}
              onRemoveReference={index => {
                setPaperReferences(current => current.filter((_, i) => i !== index));
                setComparisonSource(null);
              }}
              comparing={comparing}
              onToggleCompare={() => setComparisonSource(comparing ? null : paperReferences[0])}
            />
        </ChatSurface>
        {draggingChat && <div
          className={`chat-drop-zone ${chatDocked ? "chat-drop-center" : "chat-drop-right"} ${dropHovered ? "is-over" : ""}`}
          style={chatDocked ? { left: layout.leftVisible ? layout.leftWidth : 0, right: layout.rightVisible ? layout.rightWidth : 0 }
            : { width: layout.rightVisible ? layout.rightWidth : Math.min(480, window.innerWidth * 0.4) }}
          onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = "move"; setDropHovered(true); }}
          onDragLeave={() => setDropHovered(false)}
          onDrop={event => {
            event.preventDefault();
            if (event.dataTransfer.getData("application/x-research-workbench-tab") === "chat") moveChat(!chatDocked);
            else endChatDrag();
          }}>
          <div><span className="dock-preview-icon" aria-hidden="true">{chatDocked ? "↖" : "⇥"}</span><strong>{chatDocked ? "松开，移回工作台" : "松开，在右侧打开对话"}</strong><span>{chatDocked ? "对话回到顶部标签" : "中央继续阅读，右侧随时提问"}</span></div>
        </div>}
      </div>
      <section id="app-page-library" className="application-page" aria-label="论文库页面" hidden={appPage !== "library"}>
        {appPage === "library" && notice && <p className={`notice notice-${notice.kind}`}>{notice.text}</p>}
        <div className={`library-layout ${selectedDocument ? "with-details" : ""}`}>
          <LibraryPanel apiKey={apiKey} {...library} onOpen={openPaper} onSelect={setSelectedDocument}/>
          {selectedDocument && <aside className="library-details" aria-label="文件详情">
            <h2>文件详情</h2>
            <div className="file-details"><h3>{selectedDocument.name}</h3><dl><dt>文件大小</dt><dd>{fileSize(selectedDocument.size_bytes)}</dd><dt>页数</dt><dd>{selectedDocument.pages} 页</dd><dt>文件夹</dt><dd>{library.data.folders.find(f => f.id === selectedDocument.folder_id)?.name || "未分类"}</dd><dt>阅读进度</dt><dd>{selectedDocument.progress.page ? `第 ${selectedDocument.progress.page} 页` : "尚未阅读"}</dd></dl>
              <button className="button button-primary" disabled={selectedDocument.trashed} onClick={() => openPaperWithChat(selectedDocument)}>阅读并提问</button>
              <button className="button button-secondary" disabled={selectedDocument.trashed} onClick={() => openPaper(selectedDocument)}>继续阅读 →</button>
              <button className="button button-secondary" disabled={selectedDocument.trashed} onClick={() => readWithAssistant(selectedDocument)} title="准备整篇论文的阅读与索引请求">交给助手阅读</button>
            </div>
          </aside>}
        </div>
      </section>
      <section id="app-page-settings" className="application-page" aria-label="设置页面" hidden={appPage !== "settings"}>
        {appPage === "settings" && notice && <p className={`notice notice-${notice.kind}`}>{notice.text}</p>}
        {settingsOpened && <SettingsPanel visible={appPage === "settings"} sessionId={activeSessionId || ""} sessionTitle={activeSessionTitle} apiKey={apiKey} apiKeyDraft={apiKeyDraft} onApiKeyDraftChange={setApiKeyDraft} onApplyApiKey={applyApiKey} keywords={keywords} keywordDraft={keywordDraft} onKeywordDraftChange={setKeywordDraft} onAddKeyword={e => void addDailyKeyword(e)} onRemoveKeyword={word => void removeDailyKeyword(word)} section={settingsSection} onSectionChange={setSettingsSection} onLoadDaily={loadDailySettings}>
          <DailyPanel daily={daily} />
          {dailyCurrentRun && <div className="settings-run-inspector"><RunInspector embedded run={dailyCurrentRun} events={dailyRunEvents} onCancel={() => void stopDailyRun()} onRetry={() => void startDailyAction("retry")} onOpenRunCenter={() => void openRunCenter()} cancelling={dailyCancelling}/></div>}
        </SettingsPanel>}
      </section>
      </div>
      <TranslationNotices apiKey={apiKey} onOpen={async id => {
        const data = await library.load();
        const doc = data?.documents.find(item => item.id === id);
        if (doc) {
          openPaper(doc);
          showReaderTools(true);
          setTranslationRequest(old => ({id, sequence:old.sequence+1}));
        }
      }}/>
    </main>
  );
}
