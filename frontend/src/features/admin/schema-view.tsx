"use client";

import { useQuery } from "@tanstack/react-query";
import type { Route } from "next";
import Link from "next/link";

import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useTexts } from "@/lib/i18n/client";

import { Loaded } from "./loaded";

type Schemas = components["schemas"];

export const SCHEMA = ["admin", "schema"] as const;

/** The shop's tables that the bot may query; each leads to its descriptions. */
export function SchemaView({ initial }: { initial: Schemas["TableList"] | undefined }) {
  const texts = useTexts().admin.schema;
  const tables = useQuery({
    queryKey: SCHEMA,
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/admin/schema/tables", { signal })),
    initialData: initial,
  });
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold">{texts.title}</h1>
        <p className="text-sm text-muted-foreground">{texts.hint}</p>
      </div>
      <Loaded query={tables} empty={texts.none}>
        {(items: Schemas["TableSummary"][]) => (
          <ul className="divide-y rounded-xl border">
            {items.map((table) => (
              <li key={table.name} className="relative space-y-0.5 px-4 py-3 hover:bg-muted/40">
                {/* The link covers the whole row. */}
                <Link
                  href={`/admin/schema/${encodeURIComponent(table.name)}` as Route}
                  className="rounded-sm font-mono text-sm font-medium outline-none after:absolute after:inset-0 focus-visible:ring-3 focus-visible:ring-ring/50"
                >
                  {table.name}
                </Link>
                <p dir="auto" className="text-sm wrap-anywhere">
                  {table.description ?? (
                    <span className="text-muted-foreground">{texts.noDescription}</span>
                  )}
                </p>
                <p className="text-xs text-muted-foreground">
                  {texts.columns(table.columns)}
                  {table.annotated > 0 && <> · {texts.described(table.annotated)}</>}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Loaded>
    </div>
  );
}
