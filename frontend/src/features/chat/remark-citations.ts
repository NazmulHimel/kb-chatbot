import type { Nodes, Root, Text } from "mdast";

/** `[1]`, `[1, 2]`; `[1][2]` is two of them. Footnotes (`[^1]`) and links are not matched. */
const MARKER = /\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]/g;

/** Name of the attribute that carries the indexes, `"1 2"`, to the `sup` component. */
export const CITATION_ATTRIBUTE = "data-citations";

interface CitationNode {
  type: "citation";
  data: {
    hName: "sup";
    hProperties: { dataCitations: string };
    hChildren: [{ type: "text"; value: string }];
  };
}

declare module "mdast" {
  interface PhrasingContentMap {
    citation: CitationNode;
  }
  interface RootContentMap {
    citation: CitationNode;
  }
}

/**
 * Turns citation markers in the answer's text into `<sup data-citations="1 2">[1, 2]</sup>`,
 * which the Markdown component shows as chips. Code and the text of links stay as they are.
 */
export function remarkCitations() {
  return (tree: Root) => visit(tree);
}

function visit(node: Nodes): void {
  if (!("children" in node) || node.type === "link" || node.type === "linkReference") return;
  // Every parent accepts phrasing content where it has text, and citations are phrasing content.
  const parent = node as { children: Nodes[] };
  parent.children = parent.children.flatMap<Nodes>((child) =>
    child.type === "text" ? splitText(child) : (visit(child), [child]),
  );
}

function splitText(node: Text): (Text | CitationNode)[] {
  const parts: (Text | CitationNode)[] = [];
  let last = 0;
  for (const match of node.value.matchAll(MARKER)) {
    if (match.index > last)
      parts.push({ type: "text", value: node.value.slice(last, match.index) });
    const indexes = (match[1] ?? "").split(",").map((index) => Number(index.trim()));
    parts.push({
      type: "citation",
      data: {
        hName: "sup",
        hProperties: { dataCitations: indexes.join(" ") },
        hChildren: [{ type: "text", value: match[0] }],
      },
    });
    last = match.index + match[0].length;
  }
  if (last === 0) return [node];
  if (last < node.value.length) parts.push({ type: "text", value: node.value.slice(last) });
  return parts;
}
