import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { linkCitations } from "./state";

/** Markdown with citation markers. No images, raw HTML or outside links: a model must not be able to put any on screen. */
export function Answer({ text, selected, onCite }: { text: string; selected: number | null; onCite: (n: number) => void }) {
  return (
    <div className="md">
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        components={{
          img: () => null,
          a: ({ href, children }) => {
            const m = /^#cite-(\d+)$/.exec(href ?? "");
            if (!m) return <span>{children}</span>;
            const n = Number(m[1]);
            return (
              <button type="button" className="cite" aria-label={`Source ${n}`} aria-pressed={selected === n} onClick={() => onCite(n)}>
                {n}
              </button>
            );
          },
        }}
      >
        {linkCitations(text)}
      </Markdown>
    </div>
  );
}
