import { useEffect, useState } from "react";
import { memoryApi } from "../../lib/memoryApi";
import "./memory.css";

export function TopicIndicator({ apiKey, session, onOpen }: {
  apiKey: string;
  session: string;
  onOpen: () => void;
}) {
  const [title, setTitle] = useState("");
  useEffect(() => {
    let current = true;
    memoryApi(apiKey, session).topic()
      .then(value => { if (current) setTitle(value.title); })
      .catch(() => { if (current) setTitle(""); });
    return () => { current = false; };
  }, [apiKey, session]);

  return title ? <button type="button" className="text-button memory-topic" onClick={onOpen}
    title="本会话共享课题记忆，点击查看或切换">共享课题 · {title}</button> : null;
}
