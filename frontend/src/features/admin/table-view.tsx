"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeftIcon } from "lucide-react";
import Link from "next/link";
import { useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import { ApiError } from "@/lib/api/problem";
import type { components } from "@/lib/api/schema";
import { useTexts } from "@/lib/i18n/client";

import { Badge } from "./badge";
import { Loaded } from "./loaded";
import { ProblemText } from "./problem-text";
import { SCHEMA } from "./schema-view";
import { useLeaveWarning } from "./use-leave-warning";

type Schemas = components["schemas"];
type Card = Schemas["TableCardOut"];
type Column = Schemas["ColumnCardOut"];

/** One shop table: what it and its columns mean, in the words the bot reads. */
export function TableView({ name, initial }: { name: string; initial: Card | undefined }) {
  const texts = useTexts().admin.schema;
  const queryClient = useQueryClient();
  const queryKey = [...SCHEMA, name];
  const card = useQuery({
    queryKey,
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/admin/schema/tables/{name}", { params: { path: { name } }, signal })),
    initialData: initial,
  });
  const heading = useRef<HTMLHeadingElement>(null);

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <Button asChild variant="link" size="xs" className="px-0">
          <Link href="/admin/schema">
            <ArrowLeftIcon aria-hidden />
            {texts.back}
          </Link>
        </Button>
        <h1
          ref={heading}
          tabIndex={-1}
          className="font-mono text-xl font-semibold wrap-anywhere outline-none"
        >
          {name}
        </h1>
      </div>
      <Loaded
        query={{
          data: card.data && { items: [card.data] },
          isError: card.isError,
          error: card.error,
          refetch: card.refetch,
        }}
        empty=""
      >
        {([data]: Card[]) => (
          <TableForm
            card={data!}
            reload={async () => (await card.refetch({ throwOnError: true })).data!}
            onSaved={(saved) => {
              queryClient.setQueryData(queryKey, saved);
              void queryClient.invalidateQueries({ queryKey: SCHEMA, exact: true });
              // The save button is off now and would lose the focus to nowhere.
              heading.current?.focus({ preventScroll: true });
            }}
          />
        )}
      </Loaded>
    </div>
  );
}

/** The table itself among the drafts; no column has an empty name. */
const TABLE = "";

interface Draft {
  text: string;
  /** The saved description when the admin began to write. */
  from: string;
}

/** A description is one line of the text the bot reads. */
const oneLine = (text: string) => text.split(/\s+/).join(" ").trim();

function TableForm({
  card,
  reload,
  onSaved,
}: {
  card: Card;
  reload: () => Promise<Card>;
  onSaved: (card: Card) => void;
}) {
  const texts = useTexts().admin.schema;
  // Only what the admin has written. All other fields show what is saved, also after a reload.
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  // The version the drafts belong to. The backend refuses (409) to replace any other.
  const [seen, setSeen] = useState(card.version);

  const stored: Record<string, string> = Object.fromEntries([
    [TABLE, card.annotation ?? ""],
    ...card.columns.map((column) => [column.name, column.annotation ?? ""]),
  ]);
  const unsaved = Object.entries(drafts).some(
    ([key, { text }]) => key in stored && oneLine(text) !== stored[key],
  );
  useLeaveWarning(unsaved, texts.leave);

  const save = useMutation({
    mutationFn: async () => {
      const text = (key: string) => {
        const draft = drafts[key];
        return (draft ? oneLine(draft.text) : stored[key]) || null;
      };
      try {
        return await unwrap(
          api.PUT("/api/v1/admin/schema/tables/{name}", {
            params: { path: { name: card.name } },
            body: {
              version: seen,
              description: text(TABLE),
              columns: Object.fromEntries(
                card.columns.map((column) => [column.name, text(column.name)]),
              ),
            },
          }),
        );
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 409)) throw error;
        setSeen((await reload()).version);
        return null;
      }
    },
    onSuccess: (saved) => {
      if (!saved) return;
      setDrafts({});
      toast.success(texts.saved);
      onSaved(saved);
    },
  });

  function write(key: string, text: string) {
    if (Object.keys(drafts).length === 0) setSeen(card.version);
    setDrafts({ ...drafts, [key]: { text, from: drafts[key]?.from ?? stored[key]! } });
  }

  const field = (key: string) => {
    const draft = drafts[key];
    return {
      value: draft?.text ?? stored[key]!,
      newer: draft && draft.from !== stored[key] ? stored[key] : undefined,
      disabled: save.isPending,
      onChange: (text: string) => write(key, text),
    };
  };

  return (
    <form
      className="space-y-6"
      onSubmit={(event) => {
        event.preventDefault();
        if (unsaved && !save.isPending) save.mutate();
      }}
    >
      <Description label={texts.table} note={card.note} {...field(TABLE)} />
      <section className="space-y-3">
        <h2 className="font-medium">{texts.columnList}</h2>
        <ul className="divide-y rounded-xl border">
          {card.columns.map((column) => (
            <li key={column.name} className="space-y-2 px-4 py-3">
              <ColumnFacts column={column} />
              <Description
                label={texts.column(column.name)}
                hideLabel
                note={column.note}
                {...field(column.name)}
              />
            </li>
          ))}
        </ul>
      </section>

      <div className="sticky bottom-0 space-y-2 border-t bg-background py-3">
        {save.data === null && (
          <p role="alert" className="text-sm font-medium text-amber-900">
            {texts.changed}
          </p>
        )}
        {save.isError && (
          <p role="alert" className="text-sm wrap-anywhere text-destructive">
            <ProblemText error={save.error} refused={texts.refused} />
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" size="sm" disabled={!unsaved || save.isPending}>
            {texts.save}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!unsaved || save.isPending}
            onClick={() => {
              setDrafts({});
              save.reset();
            }}
          >
            {texts.discard}
          </Button>
          <p role="status" className="text-xs text-muted-foreground">
            {save.isPending ? texts.saving : unsaved ? texts.unsaved : ""}
          </p>
        </div>
      </div>

      <details className="rounded-lg border text-sm">
        <summary className="cursor-pointer rounded-lg px-3 py-2 font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
          {texts.seenByBot}
        </summary>
        <pre className="border-t p-3 font-mono text-xs wrap-anywhere whitespace-pre-wrap">
          {card.text}
        </pre>
      </details>
    </form>
  );
}

function ColumnFacts({ column }: { column: Column }) {
  const texts = useTexts().admin.schema;
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-mono text-sm font-medium wrap-anywhere">{column.name}</h3>
        <span className="font-mono text-xs text-muted-foreground">{column.type}</span>
        {column.primary_key && <Badge tone="plain">{texts.key}</Badge>}
        {column.references && <Badge tone="plain">{texts.refersTo(column.references)}</Badge>}
        {column.sensitive && <Badge tone="busy">{texts.personal}</Badge>}
      </div>
      {column.sensitive && <p className="text-xs text-muted-foreground">{texts.personalHint}</p>}
      {column.samples.length > 0 && (
        <p className="text-xs wrap-anywhere text-muted-foreground">
          {texts.examples} <span dir="auto">{column.samples.join(", ")}</span>
        </p>
      )}
    </div>
  );
}

function Description({
  label,
  hideLabel = false,
  note,
  value,
  newer,
  disabled,
  onChange,
}: {
  label: string;
  hideLabel?: boolean;
  /** The comment in the shop's own table definition. */
  note: string | null;
  value: string;
  /** Somebody else's text, saved while this one was being written. */
  newer: string | undefined;
  disabled: boolean;
  onChange: (text: string) => void;
}) {
  const texts = useTexts().admin.schema;
  const id = useId();
  const noteId = useId();
  const newerId = useId();
  const describedBy = [note && noteId, newer !== undefined && newerId].filter(Boolean).join(" ");
  return (
    <div className="space-y-1">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "text-sm font-medium"}>
        {label}
      </label>
      <Textarea
        id={id}
        dir="auto"
        rows={1}
        className="min-h-9"
        maxLength={1000}
        aria-describedby={describedBy || undefined}
        disabled={disabled}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
      {note && (
        <p id={noteId} className="text-xs wrap-anywhere text-muted-foreground">
          {texts.builtIn} <span dir="auto">{note}</span>
        </p>
      )}
      {newer !== undefined && (
        <p id={newerId} className="text-xs font-medium wrap-anywhere text-amber-900">
          {newer ? (
            <>
              {texts.newer} <span dir="auto">{newer}</span>
            </>
          ) : (
            texts.newerNone
          )}
        </p>
      )}
    </div>
  );
}
