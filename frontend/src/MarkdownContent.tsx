import ReactMarkdown, { type Components } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { prepareMathMarkdown, readableMathErrors } from "./lib/mathMarkdown";

const components: Components = {
  table: ({ node: _node, ...props }) => <div className="markdown-table"><table {...props} /></div>,
};

export default function MarkdownContent({ content }: { content: string }) {
  const math = prepareMathMarkdown(content);
  return (
    <ReactMarkdown components={components} remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[math.restoreMathPipes, rehypeKatex, readableMathErrors]}>
      {math.content}
    </ReactMarkdown>
  );
}
