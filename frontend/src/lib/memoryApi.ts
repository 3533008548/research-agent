import { request } from "../api";

export interface MemoryNote {
  id: string;
  kind: string;
  content: string;
  status: "candidate" | "active" | "archived" | "superseded";
  pinned: number;
  created_at: string;
  source: "user" | "manual" | "research" | "suggestion" | "model";
  source_id: string;
}

export interface Notebook {
  topic: string;
  topics: { id: string; title: string }[];
  kinds: Record<string, string>;
  notes: MemoryNote[];
}

export function memoryApi(apiKey: string, session: string) {
  const path = "/sessions/" + encodeURIComponent(session) + "/memory";
  const write = (suffix: string, method: string, data: object) =>
    request<Notebook>(path + suffix, apiKey, { method, body: JSON.stringify(data) });
  return {
    read: () => request<Notebook>(path, apiKey),
    topic: () => request<{ title: string }>(path + "/topic", apiKey),
    bind: (topic: string, target: string, title = "") => write("/topic", "PUT", { topic, target, title }),
    add: (topic: string, kind: string, content: string) => write("/notes", "POST", { topic, kind, content }),
    edit: (topic: string, id: string, changes: { pinned?: boolean; content?: string; status?: string }) =>
      write("/notes/" + id, "PUT", { topic, ...changes }),
    history: (id: string) => request<MemoryNote[]>(path + "/notes/" + id, apiKey),
    forget: (topic: string, id: string) =>
      request<Notebook>(path + "/notes/" + id + "?topic=" + encodeURIComponent(topic), apiKey, { method: "DELETE" }),
  };
}
