import { useLayoutEffect, useMemo, useRef } from "react";

import { Icon } from "../Icon";
import { ChatMessage } from "../ChatMessage";
import { TopicIndicator } from "./TopicIndicator";
import { CitationPreview } from "./CitationPreview";
import { ResearchWorkbench } from "../ResearchWorkbench";
import { modeLabel, type ResearchMode } from "../../lib/labels";
import type { ResearchScope } from "../../types";
import { useChatScroll } from "../../hooks/useChatScroll";
import { parsePaperLocation, paperCitationDefinitions, paperReferenceLink, type PaperLocation } from "../../lib/library";
import type { useConversation } from "../../hooks/useConversation";

const starters = [
  { icon: "search", label: "检索文献", prompt: "请检索与「研究主题」相关的代表性论文，按研究方法分类并附上出处。" },
  { icon: "book", label: "精读论文", prompt: "请精读「论文标题或附件」，解释研究问题、关键假设、方法和实验局限。" },
  { icon: "compare", label: "对比方法", prompt: "请对比「方法 A 和方法 B」的前提条件、性能、局限和适用场景。" },
  { icon: "flask", label: "验证假设", prompt: "请针对「研究假设」寻找支持证据和反例，并设计一项可验证的实验。" },
] as const;

export function ChatPanel({
  apiKey, conversation, onOpenMemory, isLoading, onLocateReference, onRemoveReference, comparing, onToggleCompare,
}: {
  apiKey: string;
  conversation: ReturnType<typeof useConversation>;
  onOpenMemory?: () => void;
  isLoading: boolean;
  onLocateReference: (location: PaperLocation) => void;
  onRemoveReference: (index: number) => void;
  comparing: boolean;
  onToggleCompare: () => void;
}) {
  const {
    messages, draft, mode, researchScope, currentRun, syncResearchProject, isSending, isCancelling,
    isUploading, canSteerCurrentRun, activeSessionId, attachment, paperReferences, messageListRef,
    uploadInputRef, setDraft, setMode, setResearchScope, setAttachment, sendMessage, stopCurrentRun, selectAttachment,
  } = conversation;
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const sendButtonRef = useRef<HTMLButtonElement>(null);
  const researchRef = useRef<HTMLDivElement>(null);
  const threadRef = useRef<HTMLDivElement>(null);
  const newestUserId = [...messages].reverse().find(message => message.role === "user")?.id;
  useChatScroll(messageListRef, threadRef, activeSessionId, newestUserId, mode);
  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea || CSS.supports("field-sizing", "content")) return;
    const resize = () => {
      textarea.style.height = "0px";
      const limit = Math.max(36, Math.min(180, window.innerHeight * 0.22));
      textarea.style.height = `${Math.min(Math.max(textarea.scrollHeight, 36), limit)}px`;
    };
    resize();
    let width = textarea.clientWidth;
    const observer = new ResizeObserver(() => {
      if (textarea.clientWidth !== width) { width = textarea.clientWidth; resize(); }
    });
    observer.observe(textarea);
    window.addEventListener("resize", resize);
    return () => { observer.disconnect(); window.removeEventListener("resize", resize); };
  }, [draft, activeSessionId, mode]);
  useLayoutEffect(() => {
    if (mode === "research") researchRef.current?.scrollIntoView({ block: "start" });
  }, [mode, activeSessionId]);

  const welcome = !isLoading && !messages.length && mode === "chat";
  const sendLabel = canSteerCurrentRun ? "发送补充" : isSending ? "任务进行中…" : mode === "research" ? "开始研究" : "发送";

  function insertStarter(prompt: string) {
    const prefix = draft ? draft + "\n" : "";
    setDraft(prefix + prompt);
    const input = textareaRef.current;
    input?.focus();
    requestAnimationFrame(() => {
      if (input?.value === prefix + prompt) {
        input.setSelectionRange(prefix.length + prompt.indexOf("「") + 1, prefix.length + prompt.indexOf("」"));
      }
    });
  }

  const hasReferences = paperReferences.length > 0;
  const hasInput = Boolean(draft.trim()) || (Boolean(attachment) && !hasReferences);
  const blockedMode = (canSteerCurrentRun && (Boolean(attachment) || hasReferences))
    || (mode === "research" && hasReferences);
  const transcript = useMemo(() => {
    let citationDefinitions = "";
    return messages.map(message => {
      if (message.role === "user") citationDefinitions = paperCitationDefinitions(message.content);
      const displayed = message.role === "assistant" && message.content && citationDefinitions
        ? { ...message, content: message.content + "\n\n" + citationDefinitions }
        : message;
      return <ChatMessage key={message.id} message={displayed} />;
    });
  }, [messages]);
  return (
      <>
        <div className={welcome ? "message-list chat-welcome" : "message-list"} ref={messageListRef} aria-live="polite" onClick={event => {
          const href = (event.target as Element).closest("a")?.getAttribute("href");
          const location = href && parsePaperLocation(href);
          if (location) {
            event.preventDefault();
            onLocateReference(location);
          }
        }}>
          <div className="message-thread" ref={threadRef}>
          {isLoading ? (
            <p className="empty-state">正在加载会话…</p>
          ) : messages.length ? (
            transcript
          ) : mode === "chat" ? (
            <div className="empty-state">
              <h2>今天想研究什么？</h2>
              {!activeSessionId && <button type="button" className="button button-primary" onClick={() => void conversation.startSession()}>
                开始新对话
              </button>}
            </div>
          ) : null}
          {mode === "research" && <div ref={researchRef} className="chat-research">
            <ResearchWorkbench apiKey={apiKey}
              currentId={currentRun?.kind === "research" ? currentRun.project_id || undefined : undefined}
              onChange={syncResearchProject} />
          </div>}
          </div>
        </div>

        <CitationPreview list={messageListRef} apiKey={apiKey} sessionId={activeSessionId} />
        <form className="composer" aria-label="消息输入区" onSubmit={(event) => void sendMessage(event)}>
          {activeSessionId && onOpenMemory && <TopicIndicator key={activeSessionId}
            apiKey={apiKey} session={activeSessionId} onOpen={onOpenMemory} />}
          <input
            ref={uploadInputRef}
            className="file-input"
            type="file"
            accept=".pdf,.png,.jpg,.jpeg"
            onChange={selectAttachment}
            disabled={isSending || isUploading}
          />
          {attachment && (
            <div className="composer-attachments">
              <span className="attachment-chip">
                <span title={attachment.filename}>📎 {attachment.filename}</span>
                <button type="button" aria-label="移除附件" onClick={() => setAttachment(null)} disabled={isSending}>×</button>
              </span>
            </div>
          )}
          {hasReferences && <div className="paper-citations" aria-label="待发送的论文引用">
            {paperReferences.map((ref, index) => <div className="paper-citation" key={paperReferenceLink(ref)}>
              <button type="button" className="paper-citation-source" title="在原页定位" onClick={() => onLocateReference(ref)}>
                {ref.preview && <img src={ref.preview} alt="原页裁图" />}
                <span><b>S{index + 1} · 第 {ref.page} 页 · {ref.name}</b>
                  <small>{ref.quote || "框选区域"}</small></span>
              </button>
              <button type="button" className="text-button" aria-label={`移除引用 S${index + 1}`} onClick={() => onRemoveReference(index)}>×</button>
            </div>)}
            {paperReferences.length === 1 && <button type="button" className="text-button" aria-pressed={comparing}
              onClick={onToggleCompare}>{comparing ? "选择对照中 · 取消" : "＋ 加一处对照"}</button>}
          </div>}
          <textarea
            ref={textareaRef}
            aria-label="消息"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={event => {
              if (event.key !== "Enter" || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
              // Some IMEs report keyCode 229 when Enter confirms a candidate.
              if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
              event.preventDefault();
              if (!event.repeat) sendButtonRef.current?.click();
            }}
            placeholder={canSteerCurrentRun
              ? "补充当前任务的约束、线索或更正…"
              : mode === "research" ? "输入研究问题，开始多 Agent 研究…" : hasReferences ? "针对所选内容提问…" : "提出研究问题，或添加论文、图片…"}
            rows={1}
            disabled={(!canSteerCurrentRun && isSending) || !activeSessionId}
          />
          <div className="composer-toolbar">
            <div className="composer-tools">
              <button
                className="button button-secondary"
                type="button"
                title="添加 PDF / 图片"
                aria-label={isUploading ? "上传中…" : "添加 PDF / 图片"}
                onClick={() => uploadInputRef.current?.click()}
                disabled={isSending || isUploading}
              >
                <Icon name="clip" /><span>{isUploading ? "上传中…" : "添加附件"}</span>
              </button>
              <label className="task-mode">
                <Icon name={mode === "research" ? "flask" : "chat"} size={16} />
                <select
                  aria-label="任务类型"
                  value={mode}
                  onChange={(event) => setMode(event.target.value as ResearchMode)}
                  disabled={isSending}
                >
                  {(["chat", "research"] as const).map((item) => (
                    <option key={item} value={item}>{modeLabel(item)}</option>
                  ))}
                </select>
                <Icon name="chevron" size={13} />
              </label>
            </div>
            <div className="composer-actions">
              {isSending && currentRun && !["completed", "cancelled", "failed"].includes(currentRun.status) && (
                <button
                  className="button button-secondary"
                  type="button"
                  onClick={() => void stopCurrentRun()}
                  disabled={isCancelling}
                  title="协作式停止当前任务；深度研究已收集的证据会被保留"
                >
                  {isCancelling ? "正在暂停…" : "暂停任务"}
                </button>
              )}
              <button
                ref={sendButtonRef}
                className={mode === "chat" && !isSending ? "button button-primary send-icon" : "button button-primary"}
                aria-label={sendLabel}
                title={sendLabel}
                type="submit"
                disabled={!hasInput || !activeSessionId || isUploading || (isSending && !canSteerCurrentRun) || blockedMode}
              >
                {mode === "chat" && !isSending ? <Icon name="up" size={21} /> : sendLabel}
              </button>
            </div>
          </div>
          {mode === "research" && (
            <div className="composer-research-options" aria-label="深度研究选项">
              <label>
                来源范围
                <select
                  aria-label="来源范围"
                  value={researchScope}
                  onChange={(event) => setResearchScope(event.target.value as ResearchScope)}
                  disabled={isSending}
                >
                  <option value="both">本地论文 + 公开文献</option>
                  <option value="local">仅本地论文库</option>
                  <option value="public">仅公开文献</option>
                </select>
              </label>
              <button
                className="text-button"
                type="button"
                onClick={() => void sendMessage(undefined, true)}
                disabled={isSending || !activeSessionId}
              >
                继续上次研究
              </button>
            </div>
          )}
          {mode === "research" && <p className="composer-hint">多 Agent 协作取证与核验，可在对话区查看进度、暂停或继续研究。</p>}
          {(canSteerCurrentRun || attachment) && (
            <p className="composer-hint">
              {canSteerCurrentRun
                ? "补充会在后续处理时使用，当前请求会继续。"
                : "附件将在发送后处理，可在运行详情查看进度。"}
            </p>
          )}
        </form>
        {welcome && activeSessionId && !hasReferences && (
          <div className="quick-tasks">
            {starters.map(({ icon, label, prompt }) => (
              <button type="button" key={label} title={prompt} disabled={isSending} onClick={() => insertStarter(prompt)}>
                <Icon name={icon} size={16} />{label}
              </button>
            ))}
          </div>
        )}
      </>
  );
}
