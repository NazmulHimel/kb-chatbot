"use client";

import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { SearchIcon, ThumbsDownIcon, ThumbsUpIcon } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useId, useState } from "react";

import { LocalTime } from "@/components/local-time";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useTexts } from "@/lib/i18n/client";

import { Badge } from "./badge";
import {
  type ConversationFilter,
  filterQuery,
  MAX_SEARCH_LENGTH,
  OUTCOMES,
  PERIODS,
  RATINGS,
  readFilter,
  ROUTES,
  writeFilter,
} from "./conversation-filter";
import { CONVERSATIONS_LIMIT } from "./limits";
import { Loaded } from "./loaded";
import { ProblemText } from "./problem-text";
import { useFormat } from "./use-format";
import { userLabel } from "./user-label";

type Schemas = components["schemas"];
type Page = Schemas["AdminConversationList"];
type Summary = Schemas["AdminConversationSummary"];

/** The conversations of all users: search, filter, and open one. */
export function ConversationsView({
  initial,
}: {
  /** The first page the server has loaded, and the filter it is for. */
  initial: { filter: ConversationFilter; page: Page | undefined };
}) {
  const texts = useTexts().admin.conversations;
  const format = useFormat();
  const filter = readFilter(useSearchParams());
  const search = writeFilter(filter);
  const { page } = initial;
  const list = useInfiniteQuery({
    queryKey: ["admin", "conversations", search],
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/api/v1/admin/conversations", {
          params: {
            query: {
              ...filterQuery(filter),
              limit: CONVERSATIONS_LIMIT,
              before: pageParam ?? undefined,
            },
          },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next,
    initialData:
      page && search === writeFilter(initial.filter)
        ? { pages: [page], pageParams: [null] }
        : undefined,
    placeholderData: keepPreviousData,
  });
  const items = list.data?.pages.flatMap((p) => p.items);

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold">{texts.title}</h1>
        <p className="text-sm text-muted-foreground">{texts.hint}</p>
      </div>
      <FilterForm filter={filter} />
      <div
        aria-busy={list.isPlaceholderData}
        className={list.isPlaceholderData ? "space-y-3 opacity-50" : "space-y-3"}
      >
        <p role="status" className="text-sm text-muted-foreground">
          {items && items.length > 0 && texts.shown(format.number(items.length), list.hasNextPage)}
        </p>
        <Loaded
          query={{
            data: items && { items },
            isError: list.isError,
            error: list.error,
            refetch: list.refetch,
          }}
          empty={search ? texts.noneFound : texts.none}
        >
          {(shown: Summary[]) => (
            <ul className="divide-y rounded-xl border">
              {shown.map((conversation) => (
                <Row key={conversation.id} conversation={conversation} search={search} />
              ))}
            </ul>
          )}
        </Loaded>
        {list.isFetchNextPageError && (
          <p role="alert" className="text-sm text-destructive">
            <ProblemText error={list.error} refused={texts.moreFailed} />
          </p>
        )}
        {list.hasNextPage && (
          <Button
            variant="outline"
            size="sm"
            disabled={list.isFetching}
            onClick={() => void list.fetchNextPage()}
          >
            {texts.more}
          </Button>
        )}
      </div>
    </div>
  );
}

/** Next.js follows this, but does not ask the server for the page again. */
function show(filter: ConversationFilter) {
  window.history.replaceState(null, "", `${window.location.pathname}${writeFilter(filter)}`);
}

function FilterForm({ filter }: { filter: ConversationFilter }) {
  const texts = useTexts().admin;
  const { conversations, insights } = texts;
  const id = useId();
  const applied = filter.q ?? "";
  const [text, setText] = useState(applied);
  // The address changed by itself, as with a click on "Conversations" in the navigation.
  const [last, setLast] = useState(applied);
  if (last !== applied) {
    setLast(applied);
    setText(applied);
  }
  /** With the text as it is in the field, so that the list always fits what the form shows. */
  const apply = (change: Partial<Record<keyof ConversationFilter, string>> = {}) => {
    const params = new URLSearchParams(writeFilter({ ...filter, q: text || undefined }));
    for (const [name, value] of Object.entries(change)) params.set(name, value);
    show(readFilter(params));
  };

  return (
    <form
      role="search"
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        apply();
      }}
    >
      <div className="flex gap-2">
        <label htmlFor={id} className="sr-only">
          {conversations.search}
        </label>
        <Input
          id={id}
          type="search"
          dir="auto"
          maxLength={MAX_SEARCH_LENGTH}
          placeholder={conversations.search}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <Button type="submit" size="lg">
          <SearchIcon aria-hidden />
          {conversations.submit}
        </Button>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <Choice
          label={insights.routes.column}
          value={filter.route}
          options={ROUTES.map((value) => [value, insights.routes.names[value]])}
          onChange={(route) => apply({ route })}
        />
        <Choice
          label={insights.outcomes.column}
          value={filter.outcome}
          options={OUTCOMES.map((value) => [value, insights.outcomes.names[value]])}
          onChange={(outcome) => apply({ outcome })}
        />
        <Choice
          label={conversations.rating}
          value={filter.rating}
          options={RATINGS.map((value) => [value, conversations.ratings[value]])}
          onChange={(rating) => apply({ rating })}
        />
        <Choice
          label={insights.period}
          value={filter.days}
          options={PERIODS.map((value) => [value, insights.periods[value]])}
          onChange={(days) => apply({ days })}
        />
        <Button
          type="button"
          variant="ghost"
          disabled={!text && !writeFilter(filter)}
          onClick={() => {
            setText("");
            show({});
          }}
        >
          {conversations.clear}
        </Button>
      </div>
    </form>
  );
}

function Choice({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string | number | undefined;
  options: [value: string | number, name: string][];
  onChange: (value: string) => void;
}) {
  const texts = useTexts().admin.conversations;
  const id = useId();
  return (
    <div className="space-y-1 text-sm">
      <label htmlFor={id} className="block text-xs text-muted-foreground">
        {label}
      </label>
      <select
        id={id}
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value)}
        className="h-8 rounded-lg border border-input bg-background px-2 outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <option value="">{texts.any}</option>
        {options.map(([option, name]) => (
          <option key={option} value={option}>
            {name}
          </option>
        ))}
      </select>
    </div>
  );
}

function Row({ conversation, search }: { conversation: Summary; search: string }) {
  const texts = useTexts();
  const { conversations, insights } = texts.admin;
  const format = useFormat();
  const { id, title, questions, unknown, thumbs_up: up, thumbs_down: down } = conversation;
  return (
    <li className="space-y-1 px-4 py-3">
      <div className="flex flex-wrap items-start gap-2">
        <Link
          // With the filter, for the way back.
          href={`/admin/conversations/${encodeURIComponent(id)}${search}` as Route}
          dir="auto"
          className="min-w-0 flex-1 rounded-sm text-sm font-medium wrap-anywhere outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          {title ?? texts.chat.history.untitled}
        </Link>
        {unknown > 0 && (
          <Badge tone="busy">
            {insights.outcomes.names.unknown}: {format.number(unknown)}
          </Badge>
        )}
        {up > 0 && (
          <Badge tone="good">
            <ThumbsUpIcon aria-hidden className="inline size-3" />{" "}
            <span className="sr-only">{conversations.ratings.up}: </span>
            {format.number(up)}
          </Badge>
        )}
        {down > 0 && (
          <Badge tone="bad">
            <ThumbsDownIcon aria-hidden className="inline size-3" />{" "}
            <span className="sr-only">{conversations.ratings.down}: </span>
            {format.number(down)}
          </Badge>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        <LocalTime value={conversation.updated_at} /> ·{" "}
        {conversations.questions(format.number(questions))} ·{" "}
        {userLabel(conversation.user_id, conversations)}
      </p>
    </li>
  );
}
