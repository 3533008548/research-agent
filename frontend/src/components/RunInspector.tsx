import { Icon } from "./Icon";
import type { ReactNode } from "react";
import { durationLabel, runKindLabel, stageLabel, statusLabel, toolLabel } from "../lib/labels";
import { failedRunEvent, runEventDescription, runEventStatusLabel } from "../lib/runErrors";
import type { Run, RunEvent } from "../types";
import { RunErrorDetails } from "./RunErrorDetails";
import { RunActivity } from "./RunActivity";

/**
 * The run inspector: what the current run is doing, and the events it
 * produced.
 *
 * Extracted from `App.tsx` without behaviour change.  The event list is
 * deliberately free of the token stream — the transcript shows the answer,
 * this shows the machinery that produced it.
 */
export function RunInspector({
  hidden = false,
  embedded = false,
  children,
  run,
  events,
  onCancel,
  onRetry,
  onOpenRunCenter,
  idleContent,
  cancelling,
}: {
  hidden?: boolean;
  embedded?: boolean;
  children?: ReactNode;
  run: Run | null;
  events: RunEvent[];
  onCancel: () => void;
  onRetry: () => void;
  onOpenRunCenter?: () => void;
  idleContent?: ReactNode;
  cancelling: boolean;
}) {
  const Container = embedded ? "section" : "aside";
  return (
    <Container id={embedded ? undefined : "run-inspector"} className={embedded ? "inspector-embedded" : "run-inspector"} aria-label="运行检查器" hidden={hidden}>
      <div className="run-inspector-content">
      <div className="panel-heading">
        <h2><Icon name="activity" />本轮任务</h2>
        <div className="run-inspector-actions">
          {onOpenRunCenter && <button className="text-button" type="button" onClick={onOpenRunCenter}>历史运行</button>}
          {!run && <span className="idle-label">待命</span>}
          {run && <span className={`status status-${run.status}`}>{statusLabel(run.status)}</span>}
        </div>
      </div>

      {!run ? (
        <>
          <div className="idle-task">
            <div className="idle-signal"><Icon name="activity" size={30} /></div>
            <p>提问后，可在这里查看任务进度、耗时和工具调用记录。</p>
          </div>
          {idleContent}
        </>
      ) : (
        <>
          <dl className="run-summary">
            <div><dt>类型</dt><dd>{runKindLabel(run.kind)}</dd></div>
            <div><dt>耗时</dt><dd>{durationLabel(run.duration_ms) || (["queued", "running", "cancelling"].includes(run.status) ? "进行中" : "未记录")}</dd></div>
            {run.model && <div><dt>模型</dt><dd>{run.model}</dd></div>}
          </dl>
          {!run.research && !["completed", "cancelled", "failed", "partial_failed"].includes(run.status) && (
            <button
              className="button button-secondary button-full"
              type="button"
              onClick={onCancel}
              disabled={cancelling}
              title="协作式停止当前任务；不是可恢复的进程暂停"
            >
              {cancelling ? "正在暂停…" : "暂停任务"}
            </button>
          )}
          {run.kind === "chat" && ["failed", "cancelled"].includes(run.status) && (
            <button
              className="button button-secondary button-full"
              type="button"
              onClick={onRetry}
            >
              重新发送本轮问题
            </button>
          )}
          <RunActivity run={run} events={events} />
          <details className="run-stage-history"><summary>阶段记录</summary><ol className="run-events">
            {events.filter(event => event.type !== "tool" && event.type !== "token").map((event, index) => (
              <li key={`${event.type}-${index}`} className="run-event">
                <span className={`event-dot event-${failedRunEvent(event) ? "error" : event.type}`} aria-hidden="true" />
                <div>
                  <strong>
                    {event.stage === "verify" && event.verification_round ? `第 ${event.verification_round}/2 次核验 · ` : ""}
                    {event.type === "tool" ? toolLabel(event.tool) : runEventStatusLabel(event) || statusLabel(event.status || (failedRunEvent(event) ? "failed" : undefined))}
                  </strong>
                  <p>{runEventDescription(event, event.type === "tool"
                    ? `工具${event.status === "completed" ? "已完成" : "正在执行"}${durationLabel(event.duration_ms) ? ` · ${durationLabel(event.duration_ms)}` : ""}`
                    : stageLabel(event.stage, "任务状态更新"))}</p>
                  {failedRunEvent(event) && <details className="stage-error-details">
                    <summary>查看失败原因</summary>
                    <RunErrorDetails runId={run.run_id} errorType={event.error_type} details={event.error_details} />
                  </details>}
                </div>
              </li>
            ))}
          </ol></details>
          <RunErrorDetails runId={run.run_id} errorType={run.error_type} details={run.error_details} />
        </>
      )}
      </div>
      {children}
    </Container>
  );
}
