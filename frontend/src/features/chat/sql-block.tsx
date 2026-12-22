"use client";

import { ChevronDownIcon, DatabaseIcon } from "lucide-react";

import { useTexts } from "@/lib/i18n/client";

import type { SqlResult, StoredSql } from "./chat-state";

/**
 * The shop data behind an answer: the query and its result, folded away by default. A
 * reopened answer has only the query and the row count; the backend does not keep rows.
 */
export function SqlBlock({ result }: { result: SqlResult | StoredSql }) {
  const texts = useTexts().chat.sql;
  const rowCount = result.type === "sql" ? result.rows.length : result.rowCount;
  return (
    <details className="group rounded-lg border text-sm">
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-lg px-3 py-2 font-medium outline-none select-none focus-visible:ring-3 focus-visible:ring-ring/50 [&::-webkit-details-marker]:hidden">
        <DatabaseIcon className="size-4 text-muted-foreground" aria-hidden />
        {texts.summary}
        {rowCount !== null && (
          <span className="font-normal text-muted-foreground">· {texts.rows(rowCount)}</span>
        )}
        <ChevronDownIcon
          className="ml-auto size-4 text-muted-foreground transition-transform group-open:rotate-180"
          aria-hidden
        />
      </summary>
      <div className="space-y-3 border-t p-3">
        <pre className="overflow-x-auto rounded-md bg-muted p-3 font-mono text-xs">
          <code>{result.sql}</code>
        </pre>
        {result.type === "stored" ? (
          <p className="text-xs text-muted-foreground">{texts.notKept}</p>
        ) : (
          <ResultTable result={result} />
        )}
      </div>
    </details>
  );
}

function ResultTable({ result }: { result: SqlResult }) {
  const texts = useTexts().chat.sql;
  const { columns, rows, truncated } = result;
  return (
    <>
      {rows.length === 0 ? (
        <p className="text-muted-foreground">{texts.noRows}</p>
      ) : (
        <div className="max-h-80 overflow-auto rounded-md border">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-muted">
              <tr>
                {columns.map((column) => (
                  <th key={column} scope="col" className="px-2 py-1.5 text-left font-medium">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, r) => (
                <tr key={r} className="border-t">
                  {row.map((cell, c) => (
                    <td key={c} className="px-2 py-1.5 align-top whitespace-nowrap">
                      {cell === null ? (
                        <span className="text-muted-foreground">—</span>
                      ) : (
                        String(cell)
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {truncated && <p className="text-xs text-muted-foreground">{texts.truncated(rows.length)}</p>}
    </>
  );
}
