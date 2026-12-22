import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { CitationMarker } from "./citations";
import { CITATION_ATTRIBUTE, remarkCitations } from "./remark-citations";

/** Links may only lead to web pages: no `javascript:`, no `data:`, no paths on this site. */
function webAddressOnly(url: string): string | null {
  return /^https?:\/\//i.test(url) ? url : null;
}

const components: Components = {
  a: ({ href, children }) =>
    href ? (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
  sup: ({ node, children, ...props }) => {
    const indexes: unknown = (props as Record<string, unknown>)[CITATION_ATTRIBUTE];
    if (typeof indexes !== "string") return <sup {...props}>{children}</sup>;
    return <CitationMarker indexes={indexes.split(" ").map(Number)} text={String(children)} />;
  },
  table: ({ node, ...props }) => (
    <div className="overflow-x-auto">
      <table {...props} />
    </div>
  ),
};

/**
 * Markdown from the model or from documents, which are both untrusted (design decision 5):
 * raw HTML is dropped, links only go to web pages and open in a new tab, and images are not
 * shown, so a manipulated document can neither run scripts nor send data away through an
 * image address. With `citations`, `[1]` markers become chips (inside a citation context).
 */
export function Markdown({ text, citations = false }: { text: string; citations?: boolean }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={citations ? [remarkGfm, remarkCitations] : [remarkGfm]}
        skipHtml
        disallowedElements={["img"]}
        urlTransform={webAddressOnly}
        components={components}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
