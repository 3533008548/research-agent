import { lazy, Suspense } from "react";

import type { DisplayMessage } from "../lib/labels";
import { BrandMark } from "./Icon";
import { RunTimer } from "./RunTimer";

const MarkdownContent = lazy(() => import("../MarkdownContent"));

// Keep paragraph spacing stable if the reader scrolls before Markdown loads.
function PendingMarkdown({ content }: { content: string }) {
  return content.trimEnd().split(/\r?\n\r?\n/).map((paragraph, index) =>
    <p className="markdown-loading" key={index}>{paragraph}</p>
  );
}

export function ChatMessage({ message }: { message: DisplayMessage }) {
  return (
    <article className={`message message-${message.role}`} aria-label={message.role === "user" ? "用户消息" : "助手回复"}>
      {message.role === "assistant" && <div className="assistant-byline"><BrandMark />Research Agent</div>}
      <div className="message-body">
        {message.role === "assistant" && message.timing && <RunTimer timing={message.timing} />}
        {message.content ? (
          <Suspense fallback={<PendingMarkdown content={message.content} />}>
            <MarkdownContent content={message.content} />
          </Suspense>
        ) : (
          <p className="streaming-placeholder">正在生成回答<span aria-hidden="true">…</span></p>
        )}
      </div>
    </article>
  );
}
