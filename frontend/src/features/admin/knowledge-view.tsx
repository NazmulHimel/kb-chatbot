"use client";

import { useMutation } from "@tanstack/react-query";
import { CheckIcon, PencilIcon, XIcon } from "lucide-react";
import { Tabs } from "radix-ui";
import { type RefObject, useEffect, useId, useRef, useState } from "react";
import { toast } from "sonner";

import { LocalTime } from "@/components/local-time";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useTexts } from "@/lib/i18n/client";

import { Badge } from "./badge";
import { KNOWLEDGE_LIMIT } from "./limits";
import { Loaded } from "./loaded";
import { ProblemText } from "./problem-text";
import {
  CALLS,
  changeSeen,
  type Item,
  type ItemPage,
  type Kind,
  type Status,
  textOf,
  useKnowledge,
  useRefreshKnowledge,
} from "./use-knowledge";

const KINDS: Kind[] = ["answers", "examples"];
const STATUSES: Status[] = ["pending", "approved", "rejected"];

/** What the bot has learned from votes: approve, reject or correct it. */
export function KnowledgeView({
  initial,
}: {
  /** The first page of what is waiting for review. */
  initial: Record<Kind, ItemPage | undefined>;
}) {
  const texts = useTexts().admin.knowledge;
  const waiting = {
    answers: useKnowledge("answers", "pending", { initial: initial.answers }).data?.total,
    examples: useKnowledge("examples", "pending", { initial: initial.examples }).data?.total,
  };
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold">{texts.title}</h1>
        <p className="text-sm text-muted-foreground">{texts.hint}</p>
      </div>
      <Tabs.Root defaultValue="answers" className="space-y-4">
        <Tabs.List aria-label={texts.title} className="flex gap-1 border-b">
          {KINDS.map((kind) => (
            <Tabs.Trigger
              key={kind}
              value={kind}
              className="-mb-px flex items-center gap-2 rounded-t-md border-b-2 border-transparent px-3 py-2 text-sm outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 data-[state=active]:border-foreground data-[state=active]:font-medium"
            >
              {texts.kinds[kind]}{" "}
              {Boolean(waiting[kind]) && (
                <Badge tone="busy">
                  <span aria-hidden>{waiting[kind]}</span>
                  <span className="sr-only">{texts.waiting(waiting[kind]!)}</span>
                </Badge>
              )}
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        {KINDS.map((kind) => (
          <Tabs.Content key={kind} value={kind} className="outline-none">
            <KindPanel kind={kind} />
          </Tabs.Content>
        ))}
      </Tabs.Root>
    </div>
  );
}

function KindPanel({ kind }: { kind: Kind }) {
  const texts = useTexts().admin.knowledge;
  const [status, setStatus] = useState<Status>("pending");
  const statusId = useId();
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm">
        <label htmlFor={statusId}>{texts.status}</label>
        <select
          id={statusId}
          value={status}
          onChange={(event) => setStatus(event.target.value as Status)}
          className="h-8 rounded-lg border border-input bg-background px-2 outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          {STATUSES.map((value) => (
            <option key={value} value={value}>
              {texts.states[value]}
            </option>
          ))}
        </select>
      </div>
      {/* The key: another status starts on its first page, without the old list in between. */}
      <ItemList key={status} kind={kind} status={status} />
    </div>
  );
}

function ItemList({ kind, status }: { kind: Kind; status: Status }) {
  const texts = useTexts().admin.knowledge;
  const [page, setPage] = useState(0);
  // One at a time. It stays in the list even if it was decided elsewhere, or the draft would go
  // with its row.
  const [editing, setEditing] = useState<Item | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const query = useKnowledge(kind, status, { page });
  const { data, isPlaceholderData } = query;

  // The last item of the last page was approved or rejected.
  const lastPage = data ? Math.max(0, Math.ceil(data.total / KNOWLEDGE_LIMIT) - 1) : page;
  if (!isPlaceholderData && page > lastPage) setPage(lastPage);

  async function reload(): Promise<ItemPage> {
    const { data } = await query.refetch({ throwOnError: true });
    return data!;
  }

  const first = page * KNOWLEDGE_LIMIT;
  const left = data && editing && !data.items.some(({ id }) => id === editing.id);
  const shown = {
    data: left ? { items: [editing, ...data.items] } : data,
    isError: query.isError,
    error: query.error,
    refetch: query.refetch,
  };
  return (
    <section className="space-y-3">
      <h2 ref={heading} tabIndex={-1} className="font-medium outline-none">
        {texts.kinds[kind]}: {texts.states[status]}
      </h2>
      <Loaded query={shown} empty={texts.none[status]}>
        {(items: Item[]) => (
          <ul className="divide-y rounded-xl border">
            {items.map((item) => (
              <ItemRow
                key={item.id}
                kind={kind}
                item={item}
                editing={editing?.id === item.id}
                locked={editing !== null}
                onEdit={(open) => setEditing(open ? item : null)}
                reload={reload}
                heading={heading}
              />
            ))}
          </ul>
        )}
      </Loaded>
      {data && data.total > KNOWLEDGE_LIMIT && (
        <div className="flex items-center justify-end gap-2 text-sm">
          <p role="status" className="text-muted-foreground">
            {texts.range(first + 1, Math.min(first + KNOWLEDGE_LIMIT, data.total), data.total)}
          </p>
          <Button
            variant="outline"
            size="sm"
            disabled={page === 0 || editing !== null}
            onClick={() => setPage(page - 1)}
          >
            {texts.previous}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={page >= lastPage || editing !== null}
            onClick={() => setPage(page + 1)}
          >
            {texts.next}
          </Button>
        </div>
      )}
    </section>
  );
}

/** The text as it is stored. Not as Markdown: that leaves out HTML and images, and nobody should
 * approve a text without seeing all of it. */
function ItemText({ kind, text }: { kind: Kind; text: string }) {
  return kind === "examples" ? (
    <pre className="overflow-x-auto rounded-md bg-muted p-3 font-mono text-xs whitespace-pre-wrap">
      <code>{text}</code>
    </pre>
  ) : (
    <p dir="auto" className="text-sm wrap-anywhere whitespace-pre-wrap">
      {text}
    </p>
  );
}

function ItemRow({
  kind,
  item,
  editing,
  locked,
  onEdit,
  reload,
  heading,
}: {
  kind: Kind;
  item: Item;
  editing: boolean;
  /** An item is being edited, this or another one. */
  locked: boolean;
  onEdit: (open: boolean) => void;
  reload: () => Promise<ItemPage>;
  /** Gets the focus when this row leaves the list. */
  heading: RefObject<HTMLHeadingElement | null>;
}) {
  const texts = useTexts().admin.knowledge;
  const questionId = useId();
  const refresh = useRefreshKnowledge();
  const editButton = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(editing);
  useEffect(() => {
    if (wasEditing.current && !editing) editButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  function leave() {
    heading.current?.focus();
    return refresh();
  }

  const decide = useMutation({
    mutationFn: (action: "approve" | "reject") =>
      changeSeen(item, () => CALLS[kind][action](item), reload),
    // Its promise keeps the buttons off until the new list is here.
    onSuccess: (outcome, action) => {
      if (outcome === "done") {
        toast.success(action === "approve" ? texts.approved : texts.rejected);
        return leave();
      }
      if (outcome === "gone") {
        toast.info(texts.gone);
        return leave();
      }
      return undefined; // a newer text: the row shows it
    },
  });
  const changed = typeof decide.data === "object";

  return (
    <li className="space-y-2 px-4 py-3">
      <div className="flex flex-wrap items-start gap-2">
        <p id={questionId} dir="auto" className="min-w-0 flex-1 text-sm font-medium wrap-anywhere">
          {item.question}
        </p>
        {"outdated" in item && item.outdated && <Badge tone="bad">{texts.outdated}</Badge>}
        {item.edited && <Badge tone="plain">{texts.edited}</Badge>}
      </div>
      {editing ? (
        <Editor kind={kind} item={item} reload={reload} onClose={() => onEdit(false)} />
      ) : (
        <>
          {changed && (
            <p role="alert" className="text-sm font-medium text-amber-900">
              {texts.changed}
            </p>
          )}
          <ItemText kind={kind} text={textOf(item)} />
          <div className="space-y-1 text-xs text-muted-foreground">
            <p>
              {texts.likes(item.approvals)} · <LocalTime value={item.updated_at} />
            </p>
            {"outdated" in item && item.outdated && <p>{texts.outdatedHint}</p>}
            {item.edited && <p>{texts.editedHint}</p>}
          </div>
          {decide.isError && (
            <p role="alert" className="text-sm wrap-anywhere text-destructive">
              <ProblemText error={decide.error} refused={texts.refused[decide.variables]} />
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {item.status !== "approved" && (
              <Button
                size="sm"
                aria-describedby={questionId}
                disabled={decide.isPending}
                onClick={() => decide.mutate("approve")}
              >
                <CheckIcon aria-hidden />
                {texts.approve}
              </Button>
            )}
            {item.status !== "rejected" && (
              <Button
                variant="outline"
                size="sm"
                aria-describedby={questionId}
                disabled={decide.isPending}
                onClick={() => decide.mutate("reject")}
              >
                <XIcon aria-hidden />
                {texts.reject}
              </Button>
            )}
            <Button
              ref={editButton}
              variant="outline"
              size="sm"
              aria-describedby={questionId}
              disabled={locked || decide.isPending}
              onClick={() => {
                decide.reset();
                onEdit(true);
              }}
            >
              <PencilIcon aria-hidden />
              {texts.edit}
            </Button>
          </div>
        </>
      )}
    </li>
  );
}

function Editor({
  kind,
  item,
  reload,
  onClose,
}: {
  kind: Kind;
  item: Item;
  reload: () => Promise<ItemPage>;
  onClose: () => void;
}) {
  const texts = useTexts().admin.knowledge;
  const questionId = useId();
  const textId = useId();
  const refresh = useRefreshKnowledge();
  // The version the admin has read; the list may already know a newer one.
  const [base, setBase] = useState(item);
  const [question, setQuestion] = useState(item.question);
  const [text, setText] = useState(textOf(item));
  const [changed, setChanged] = useState(false);
  const textField = useRef<HTMLTextAreaElement>(null);
  useEffect(() => textField.current?.focus(), []);

  const edit = {
    question: question === base.question ? undefined : question,
    text: text === textOf(base) ? undefined : text,
  };
  const complete = question.trim() !== "" && text.trim() !== "";
  const dirty = edit.question !== undefined || edit.text !== undefined;

  const save = useMutation({
    mutationFn: () => changeSeen(base, () => CALLS[kind].edit(base, edit), reload),
    onSuccess: async (outcome) => {
      if (outcome === "gone") return; // the draft stays, with a message
      if (outcome === "done") {
        toast.success(texts.saved);
        await refresh();
        return onClose();
      }
      // A field the admin has not touched takes the new text, or saving would undo that change.
      if (edit.question === undefined) setQuestion(outcome.question);
      if (edit.text === undefined) setText(textOf(outcome));
      setBase(outcome);
      setChanged(true);
    },
  });

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (complete && dirty && !save.isPending) save.mutate();
      }}
    >
      {changed && (
        <div className="space-y-2 rounded-md border border-amber-300 p-3">
          <p role="alert" className="text-sm font-medium text-amber-900">
            {texts.changedWhileEditing}
          </p>
          <p dir="auto" className="text-sm font-medium wrap-anywhere">
            {base.question}
          </p>
          <ItemText kind={kind} text={textOf(base)} />
        </div>
      )}
      <div className="space-y-1">
        <label htmlFor={questionId} className="text-sm font-medium">
          {texts.question}
        </label>
        <Textarea
          id={questionId}
          dir="auto"
          maxLength={2000}
          disabled={save.isPending}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
        />
      </div>
      <div className="space-y-1">
        <label htmlFor={textId} className="text-sm font-medium">
          {kind === "examples" ? texts.sql : texts.answer}
        </label>
        <Textarea
          ref={textField}
          id={textId}
          dir={kind === "examples" ? "ltr" : "auto"}
          spellCheck={kind === "examples" ? false : undefined}
          className={kind === "examples" ? "font-mono" : undefined}
          maxLength={10_000}
          disabled={save.isPending}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </div>
      {item.status === "approved" && (
        <p className="text-xs text-muted-foreground">{texts.usedAtOnce}</p>
      )}
      {save.data === "gone" && (
        <p role="alert" className="text-sm font-medium text-amber-900">
          {texts.goneWhileEditing}
        </p>
      )}
      {save.isError && (
        <p role="alert" className="text-sm wrap-anywhere text-destructive">
          <ProblemText error={save.error} refused={texts.refused.save} />
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={!complete || !dirty || save.isPending}>
          {texts.save}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={save.isPending}
          onClick={onClose}
        >
          {texts.cancel}
        </Button>
      </div>
    </form>
  );
}
