import type { DailyRunDetail } from "../types";

export type AppPage = "workspace" | "library" | "settings";

export type Notice = { kind: "error" | "info"; text: string } | null;

export type WorkbenchTab =
  | { id: "chat"; kind: "chat"; title: string }
  | { id: string; kind: "paper"; title: string; documentId: string }
  | { id: string; kind: "dailyRun"; title: string; detail: DailyRunDetail }
  | { id: "runs"; kind: "runs"; title: string };
