"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeftIcon } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { LocalTime } from "@/components/local-time";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useTexts } from "@/lib/i18n/client";

import { Badge } from "./badge";
import { readFilter, writeFilter } from "./conversation-filter";
import { MESSAGES_LIMIT } from "./limits";
import { Loaded } from "./loaded";
import { useFormat } from "./use-format";
import { userLabel } from "./user-label";

type Schemas = components["schemas"];
type Conversation = Schemas["AdminConversationOut"];
type Message = Schemas["AdminMessageOut"];
type Passage = Schemas["UsedPassageOut"];

/** One conversation of any user, with what each answer was made from. */
export function ConversationView({
  id,
  initial,
}: {
  id: string;
  initial: Conversation | undefined;
}) {
  const texts = useTexts().admin.conversations;
  const search = writeFilter(readFilter(useSearchParams()));
  const conversation = useQuery({
    queryKey: ["admin", "conversation", id],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/admin/conversations/{conversation_id}", {
          params: { path: { conversation_id: id }, query: { limit: MESSAGES_LIMIT } },
          signal,
        }),
      ),
    initialData: initial,
  });
  return (
    <div className="space-y-4">
      <Button asChild variant="link" size="xs" className="px-0">
        <Link href={`/admin/conversations${search}` as Route}>
          <ArrowLeftIcon aria-hidden />
          {texts.back}
        </Link>
      </Button>
      <Loaded
        query={{
          data: conversation.data && { items: [conversation.data] },
          isError: conversation.isError,
          error: conversation.error,
          refetch: conversation.refetch,
        }}
        empty=""
      >
        {([data]: Conversation[]) => <Messages conversation={data!} />}
      </Loaded>
    </div>
  );
}

function Messages({ conversation }: { conversation: Conversation }) {
  const texts = useTexts();
  const { messages } = conversation;
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 dir="auto" className="text-xl font-semibold wrap-anywhere">
          {conversation.title ?? texts.chat.history.untitled}
        </h1>
        <p className="text-sm text-muted-foreground">
          <span title={conversation.user_id ?? undefined}>
            {userLabel(conversation.user_id, texts.admin.conversations)}
          </span>{" "}
          · <LocalTime value={conversation.created_at} />
        </p>
        <p className="text-xs text-muted-foreground">{texts.admin.conversations.masked}</p>
      </div>
      {conversation.has_more && (
        <p className="text-sm text-muted-foreground">{texts.chat.olderHidden}</p>
      )}
      <ol className="space-y-4">
        {messages.map((message, index) =>
          message.role === "user" ? (
            <Question key={message.id} message={message} />
          ) : (
            <Answer key={message.id} message={message} question={messages[index - 1]?.content} />
          ),
        )}
      </ol>
    </div>
  );
}

function Question({ message }: { message: Message }) {
  const texts = useTexts().admin.conversations;
  return (
    <li className="space-y-1 rounded-xl bg-muted/50 px-4 py-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <h2 className="font-medium">{texts.question}</h2>
        <LocalTime value={message.created_at} />
      </div>
      <StoredText text={message.content} />
    </li>
  );
}

const TONES = {
  answered: "good",
  unknown: "busy",
  refused: "bad",
  stopped: "plain",
  failed: "bad",
} as const;

function Answer({ message, question }: { message: Message; question: string | undefined }) {
  const texts = useTexts().admin;
  const { conversations, insights } = texts;
  const format = useFormat();
  const { outcome, route, usage, standalone_question: standalone } = message;
  // Codes the backend may get later have no name here yet.
  const name = (names: Record<string, string>, code: string) => names[code] ?? code;
  const steps = Object.entries(message.timings_ms);

  return (
    <li className="space-y-3 rounded-xl border px-4 py-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <h2 className="font-medium">{conversations.answer}</h2>
        <LocalTime value={message.created_at} />
        {outcome && <Badge tone={TONES[outcome]}>{insights.outcomes.names[outcome]}</Badge>}
        {route && <Badge tone="plain">{insights.routes.names[route]}</Badge>}
        {message.from_verified && <Badge tone="plain">{conversations.reviewed}</Badge>}
      </div>
      {message.content && <StoredText text={message.content} />}

      {message.votes.map((vote, index) => (
        <div key={index} className="flex flex-wrap items-center gap-2 text-sm">
          <Badge tone={vote.rating === "up" ? "good" : "bad"}>
            {conversations.ratings[vote.rating]}
          </Badge>
          {vote.comment && (
            <span dir="auto" className="min-w-0 wrap-anywhere">
              “{vote.comment}”
            </span>
          )}
          <span className="text-xs text-muted-foreground">
            <LocalTime value={vote.created_at} />
          </span>
        </div>
      ))}

      <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-[10rem_1fr] [&_dd]:min-w-0 [&_dd]:wrap-anywhere [&_dt]:text-muted-foreground">
        {message.blocked && (
          <Fact name={conversations.blocked}>
            {name(conversations.blockedReasons, message.blocked)}
          </Fact>
        )}
        {outcome === "failed" && message.error && (
          <Fact name={conversations.error}>
            <code>{message.error}</code>
          </Fact>
        )}
        {standalone && standalone !== question && (
          <Fact name={conversations.standalone}>
            <span dir="auto">{standalone}</span>
          </Fact>
        )}
        {message.route_reason && (
          <Fact name={conversations.routeReason}>
            <span dir="auto">{message.route_reason}</span>
          </Fact>
        )}
        {message.route_wanted && (
          <Fact name={conversations.routeWanted}>
            {insights.routes.names[message.route_wanted]} ({conversations.noShopData})
          </Fact>
        )}
        {message.sql_error && (
          <Fact name={conversations.sqlError}>
            <code>{message.sql_error}</code>
          </Fact>
        )}
        {steps.length > 0 && (
          <Fact name={conversations.times}>
            <ul className="flex flex-wrap gap-x-4 gap-y-1">
              {steps.map(([step, ms]) => (
                <li key={step}>
                  {name(insights.steps.names, step)}: {format.seconds(ms / 1000)}
                </li>
              ))}
            </ul>
          </Fact>
        )}
        {usage && (
          <Fact name={insights.tokens}>
            {conversations.usage(
              format.number(usage.prompt_tokens ?? 0),
              format.number(usage.completion_tokens ?? 0),
            )}{" "}
            {insights.modelCalls(format.number(usage.llm_calls ?? 0))}
          </Fact>
        )}
        {message.model && (
          <Fact name={conversations.model}>
            <code>{message.model}</code>
          </Fact>
        )}
      </dl>

      {message.sql && (
        <section className="space-y-1">
          <h3 className="text-xs font-medium">
            {conversations.sql}
            {typeof message.row_count === "number" && (
              <> · {conversations.rows(format.number(message.row_count))}</>
            )}
          </h3>
          <pre className="overflow-x-auto rounded-md bg-muted p-3 font-mono text-xs whitespace-pre-wrap">
            <code>{message.sql}</code>
          </pre>
        </section>
      )}

      {message.passages.length > 0 && (
        <section className="space-y-1">
          <h3 className="text-xs font-medium">{conversations.passages}</h3>
          <ul className="divide-y rounded-lg border">
            {message.passages.map((passage) => (
              <li key={passage.index}>
                <PassageDetails
                  passage={passage}
                  snippet={message.citations.find(({ index }) => index === passage.index)?.snippet}
                />
              </li>
            ))}
          </ul>
        </section>
      )}
    </li>
  );
}

function Fact({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <>
      <dt>{name}</dt>
      <dd>{children}</dd>
    </>
  );
}

/** As it is stored, not as Markdown: that leaves out HTML and images, which may be the problem. */
function StoredText({ text }: { text: string }) {
  return (
    <p dir="auto" className="text-sm wrap-anywhere whitespace-pre-wrap">
      {text}
    </p>
  );
}

function PassageDetails({
  passage,
  snippet,
}: {
  passage: Passage;
  /** The start of what the model saw; only cited passages have one. */
  snippet: string | null | undefined;
}) {
  const texts = useTexts().admin.conversations;
  const { index, title, uri, text, kind, cited } = passage;
  return (
    <details>
      <summary className="cursor-pointer px-3 py-2 text-xs outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
        <span className="inline-flex max-w-[calc(100%-1.5rem)] flex-wrap items-center gap-2 align-middle">
          <span className="font-mono">[{index}]</span>
          <span dir="auto" className="min-w-0 wrap-anywhere">
            {title ?? texts.unknownPassage}
          </span>
          {cited && <Badge tone="good">{texts.cited}</Badge>}
          {kind === "verified_answer" && <Badge tone="plain">{texts.reviewed}</Badge>}
          {text === null && <Badge tone="busy">{texts.gone}</Badge>}
        </span>
      </summary>
      <div className="space-y-2 border-t px-3 py-2">
        {/* An address from a document is untrusted: only web pages become links. */}
        {uri && /^https?:\/\//i.test(uri) && (
          <a
            href={uri}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="text-xs wrap-anywhere underline"
          >
            {uri}
          </a>
        )}
        {text === null ? (
          <>
            <p className="text-xs text-muted-foreground">
              {snippet ? texts.goneWithStart : texts.goneHint}
            </p>
            {snippet && <StoredText text={snippet} />}
          </>
        ) : (
          <StoredText text={text} />
        )}
      </div>
    </details>
  );
}
