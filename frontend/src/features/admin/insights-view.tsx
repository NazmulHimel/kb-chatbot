"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";

import { LocalTime } from "@/components/local-time";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useTexts } from "@/lib/i18n/client";

import { BarChartCard } from "./bar-chart-card";
import { INSIGHTS_DAYS } from "./limits";
import { Loaded } from "./loaded";
import { useFormat } from "./use-format";

type Schemas = components["schemas"];
type Stats = Schemas["StatsOut"];

const PERIODS = [1, 7, 30, 90] as const;
type Period = (typeof PERIODS)[number];
const OUTCOMES = ["answered", "unknown", "refused", "stopped", "failed"] as const;

const TOPICS_LIMIT = 50;
const TOPICS_SHOWN = 10;
/** The report is slow to make and changes little: not again at each look at the tab. */
const GAPS_STALE_MS = 5 * 60_000;

/** How the chat did in the last days, and what the bot does not know yet. */
export function InsightsView({ initial }: { initial: Stats | undefined }) {
  const texts = useTexts().admin.insights;
  const [days, setDays] = useState<Period>(INSIGHTS_DAYS);
  const periodId = useId();
  const stats = useQuery({
    queryKey: ["admin", "stats", days],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/admin/stats", { params: { query: { days } }, signal })),
    initialData: days === INSIGHTS_DAYS ? initial : undefined,
    placeholderData: keepPreviousData,
  });
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold">{texts.title}</h1>
        <p className="text-sm text-muted-foreground">{texts.hint}</p>
      </div>
      <div className="flex items-center gap-2 text-sm">
        <label htmlFor={periodId}>{texts.period}</label>
        <select
          id={periodId}
          value={days}
          onChange={(event) => setDays(Number(event.target.value) as Period)}
          className="h-8 rounded-lg border border-input bg-background px-2 outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          {PERIODS.map((value) => (
            <option key={value} value={value}>
              {texts.periods[value]}
            </option>
          ))}
        </select>
      </div>
      <div
        aria-busy={stats.isPlaceholderData}
        className={stats.isPlaceholderData ? "opacity-50" : undefined}
      >
        <Loaded
          query={{
            data: stats.data && { items: [stats.data] },
            isError: stats.isError,
            error: stats.error,
            refetch: stats.refetch,
          }}
          empty=""
        >
          {([data]: Stats[]) => <StatsPanel stats={data!} />}
        </Loaded>
      </div>
      {/* The key: another period starts without the topics of the old one. */}
      <Gaps key={days} days={days} />
    </div>
  );
}

function StatsPanel({ stats }: { stats: Stats }) {
  const texts = useTexts().admin.insights;
  const format = useFormat();
  const answers = OUTCOMES.reduce((sum, outcome) => sum + stats.outcomes[outcome], 0);
  const routed = stats.routes.reduce((sum, { count }) => sum + count, 0);
  const votes = stats.thumbs_up + stats.thumbs_down;
  const count = { name: texts.answers, format: format.number };
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Tile
          label={texts.questions}
          value={format.number(stats.questions)}
          detail={texts.inConversations(format.number(stats.conversations))}
        />
        <Tile
          label={texts.unknown}
          value={format.share(stats.outcomes.unknown, answers)}
          detail={texts.ofAnswers(format.number(stats.outcomes.unknown), format.number(answers))}
        />
        <Tile
          label={texts.helpful}
          value={format.share(stats.thumbs_up, votes)}
          detail={texts.votes(format.number(stats.thumbs_up), format.number(stats.thumbs_down))}
        />
        <Tile
          label={texts.tokens}
          value={format.number(stats.prompt_tokens + stats.completion_tokens)}
          detail={texts.modelCalls(format.number(stats.llm_calls))}
        />
      </dl>
      <div className="grid gap-4 lg:grid-cols-2">
        <BarChartCard
          title={texts.outcomes.title}
          hint={texts.outcomes.hint}
          rowHeading={texts.outcomes.column}
          extraHeading={texts.share}
          series={[count]}
          empty={texts.none}
          rows={OUTCOMES.map((outcome) => ({
            key: outcome,
            name: texts.outcomes.names[outcome],
            values: [stats.outcomes[outcome]],
            extra: format.share(stats.outcomes[outcome], answers),
          }))}
        />
        <BarChartCard
          title={texts.routes.title}
          hint={texts.routes.hint}
          rowHeading={texts.routes.column}
          extraHeading={texts.share}
          series={[count]}
          empty={texts.none}
          rows={stats.routes.map(({ route, count }) => ({
            key: route,
            name: texts.routes.names[route],
            values: [count],
            extra: format.share(count, routed),
          }))}
        />
      </div>
      <BarChartCard
        title={texts.steps.title}
        hint={texts.steps.hint}
        rowHeading={texts.steps.column}
        extraHeading={texts.answers}
        series={[
          { name: texts.steps.average, format: format.seconds },
          { name: texts.steps.p95, format: format.seconds },
        ]}
        empty={texts.none}
        rows={stats.steps.map(({ step, average_ms, p95_ms, count }) => ({
          key: step,
          // A step added to the backend later has no name here yet.
          name: (texts.steps.names as Record<string, string>)[step] ?? step,
          values: [average_ms / 1000, p95_ms / 1000],
          extra: format.number(count),
        }))}
      />
    </div>
  );
}

function Tile({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-xl border p-4">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="text-2xl font-semibold">{value}</dd>
      <dd className="text-xs text-muted-foreground">{detail}</dd>
    </div>
  );
}

function Gaps({ days }: { days: Period }) {
  const texts = useTexts().admin.insights.gaps;
  const format = useFormat();
  const [all, setAll] = useState(false);
  const headingId = useId();
  const report = useQuery({
    queryKey: ["admin", "gaps", days],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/admin/gap-report", {
          params: { query: { days, limit: TOPICS_LIMIT } },
          signal,
        }),
      ),
    staleTime: GAPS_STALE_MS,
  });
  const { data } = report;
  const shown = Math.min(data?.topics.length ?? 0, all ? TOPICS_LIMIT : TOPICS_SHOWN);
  return (
    <section aria-labelledby={headingId} className="space-y-3">
      <div className="space-y-1">
        <h2 id={headingId} className="font-medium">
          {texts.title}
        </h2>
        <p className="text-sm text-muted-foreground">{texts.hint}</p>
      </div>
      {report.isPending && <p className="text-sm text-muted-foreground">{texts.slow}</p>}
      <Loaded
        query={{
          data: data && { items: data.topics },
          isError: report.isError,
          error: report.error,
          refetch: report.refetch,
        }}
        empty={texts.none}
      >
        {(topics: Schemas["GapTopicOut"][]) => (
          <ol className="divide-y rounded-xl border">
            {topics.slice(0, shown).map((topic) => (
              <li key={topic.question} className="space-y-1 px-4 py-3">
                <p dir="auto" className="text-sm font-medium wrap-anywhere">
                  {topic.question}
                </p>
                <p className="text-xs text-muted-foreground">
                  {texts.asked(format.number(topic.count), format.number(topic.conversations))}
                  {topic.unanswered > 0 && (
                    <> · {texts.unanswered(format.number(topic.unanswered))}</>
                  )}
                  {topic.disliked > 0 && <> · {texts.disliked(format.number(topic.disliked))}</>} ·{" "}
                  {texts.last} <LocalTime value={topic.last_asked_at} />
                </p>
                {topic.examples.length > 0 && (
                  <details className="text-sm">
                    <summary className="w-fit cursor-pointer rounded-sm text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50">
                      {texts.examples}
                    </summary>
                    <ul className="mt-1 list-disc space-y-0.5 pl-5">
                      {topic.examples.map((example) => (
                        <li key={example} dir="auto" className="wrap-anywhere">
                          {example}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </li>
            ))}
          </ol>
        )}
      </Loaded>
      {data && data.topics.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
          <p role="status">
            {texts.shown(format.number(shown), format.number(data.total_topics))}
            {data.skipped > 0 && <> {texts.skipped(format.number(data.skipped))}</>}
          </p>
          {data.topics.length > TOPICS_SHOWN && (
            <Button variant="outline" size="sm" onClick={() => setAll(!all)}>
              {all ? texts.fewer : texts.more}
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
