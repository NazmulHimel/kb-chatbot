"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { RefreshCwIcon } from "lucide-react";
import { type RefObject, useId, useRef, useState } from "react";
import { toast } from "sonner";

import { LocalTime } from "@/components/local-time";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useTexts } from "@/lib/i18n/client";

import { AddWebPage, UploadFiles } from "./add-sources";
import { Badge } from "./badge";
import { DeleteButton } from "./delete-button";
import { Loaded } from "./loaded";
import { ProblemText } from "./problem-text";
import { DOCUMENTS, type Job, type Source, useRefresh, useSources } from "./use-sources";

type Schemas = components["schemas"];

/** What the bot knows: add files and web pages, follow the jobs, delete a source. */
export function SourcesView({
  initialSources,
  initialJobs,
}: {
  initialSources: Schemas["SourceList"] | undefined;
  initialJobs: Schemas["JobList"] | undefined;
}) {
  const texts = useTexts().admin.sources;
  const { sources, jobs, busy } = useSources(initialSources, initialJobs);
  const listHeading = useRef<HTMLHeadingElement>(null);
  const names = new Map(sources.data?.items.map((source) => [source.id, source.name]));

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">{texts.title}</h1>
        <ResyncButton />
      </div>

      <section aria-label={texts.add} className="grid gap-4 md:grid-cols-2">
        <UploadFiles />
        <AddWebPage />
      </section>

      <section className="space-y-3">
        <h2 ref={listHeading} tabIndex={-1} className="font-medium outline-none">
          {texts.list}
        </h2>
        <Loaded query={sources} empty={texts.none}>
          {(items: Source[]) => (
            <ul className="divide-y rounded-xl border">
              {items.map((source) => (
                <SourceRow
                  key={source.id}
                  source={source}
                  job={jobs.data?.items.find((job) => job.source_id === source.id)}
                  listHeading={listHeading}
                />
              ))}
            </ul>
          )}
        </Loaded>
      </section>

      <section className="space-y-3">
        <h2 className="font-medium">{texts.jobs}</h2>
        <p role="status" className="sr-only">
          {busy ? texts.jobsRunning : ""}
        </p>
        <Loaded query={jobs} empty={texts.noJobs}>
          {(items: Job[]) => (
            <ul className="divide-y rounded-xl border">
              {items.map((job) => (
                <JobRow
                  key={job.id}
                  job={job}
                  source={job.source_id ? names.get(job.source_id) : undefined}
                />
              ))}
            </ul>
          )}
        </Loaded>
      </section>
    </div>
  );
}

function ResyncButton() {
  const texts = useTexts().admin.sources;
  const refresh = useRefresh();
  const resync = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/admin/resync")),
    onSuccess: ({ items }) => {
      if (items.length > 0) toast.success(texts.resyncStarted);
      else toast.info(texts.resyncNothing);
      refresh();
    },
    onError: (error) => toast.error(<ProblemText error={error} refused={texts.resyncFailed} />),
  });
  return (
    <Button
      variant="outline"
      size="sm"
      title={texts.resyncHint}
      disabled={resync.isPending}
      onClick={() => resync.mutate()}
    >
      <RefreshCwIcon aria-hidden />
      {texts.resync}
    </Button>
  );
}

function SourceRow({
  source,
  job,
  listHeading,
}: {
  source: Source;
  /** The newest job of this source, if it is a recent one. */
  job: Job | undefined;
  listHeading: RefObject<HTMLHeadingElement | null>;
}) {
  const texts = useTexts().admin.sources;
  const documentsId = useId();
  const [open, setOpen] = useState(false);
  const refresh = useRefresh();
  const tone = source.status === "ready" ? "good" : source.status === "failed" ? "bad" : "busy";

  return (
    <li className="px-4 py-3">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p dir="auto" className="text-sm font-medium wrap-anywhere">
            {source.name}
          </p>
          <p className="text-xs wrap-anywhere text-muted-foreground">
            {texts.types[source.type]} · <LocalTime value={source.updated_at} />
            {source.type === "url" && source.uri !== source.name && <> · {source.uri}</>}
          </p>
          {source.status === "failed" && job?.error && (
            <p lang="en" className="mt-1 text-xs wrap-anywhere text-destructive">
              {job.error}
            </p>
          )}
          <Button
            variant="link"
            size="xs"
            className="px-0"
            aria-expanded={open}
            aria-controls={open ? documentsId : undefined}
            aria-label={texts.documentsOf(source.name)}
            onClick={() => setOpen(!open)}
          >
            {open ? texts.hideDocuments : texts.showDocuments}
          </Button>
        </div>
        <Badge tone={tone}>{texts.states[source.status]}</Badge>
        <DeleteButton
          name={source.name}
          description={texts.deleteSource}
          onDelete={() =>
            unwrap(
              api.DELETE("/api/v1/sources/{source_id}", {
                params: { path: { source_id: source.id } },
              }),
            )
          }
          onDeleted={refresh}
          focusAfter={listHeading}
        />
      </div>
      {open && (
        <div id={documentsId} className="mt-2">
          <Documents source={source} listHeading={listHeading} />
        </div>
      )}
    </li>
  );
}

function Documents({
  source,
  listHeading,
}: {
  source: Source;
  listHeading: RefObject<HTMLHeadingElement | null>;
}) {
  const texts = useTexts().admin.sources;
  const refresh = useRefresh();
  const documents = useQuery({
    queryKey: [...DOCUMENTS, source.id],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents", { params: { query: { source_id: source.id } }, signal })),
  });
  return (
    <Loaded query={documents} empty={texts.noDocuments}>
      {(items: Schemas["DocumentOut"][]) => (
        <ul className="max-h-80 divide-y overflow-y-auto rounded-md bg-muted/40 text-sm">
          {items.map((document) => (
            <li key={document.id} className="flex items-center gap-2 px-3 py-1.5">
              <span dir="auto" className="min-w-0 flex-1 wrap-anywhere">
                {document.title}
              </span>
              <span className="shrink-0 text-xs text-muted-foreground">
                {texts.passages(document.chunks)}
              </span>
              {/* A file or a page is one document: there the source itself is deleted. */}
              {source.type === "hf_dataset" && (
                <DeleteButton
                  name={document.title}
                  description={texts.deleteDocument}
                  onDelete={() =>
                    unwrap(
                      api.DELETE("/api/v1/documents/{document_id}", {
                        params: { path: { document_id: document.id } },
                      }),
                    )
                  }
                  onDeleted={refresh}
                  focusAfter={listHeading}
                />
              )}
            </li>
          ))}
        </ul>
      )}
    </Loaded>
  );
}

function JobRow({ job, source }: { job: Job; source: string | undefined }) {
  const texts = useTexts().admin.sources;
  const kinds: Record<string, string> = texts.kinds;
  const tone = job.status === "succeeded" ? "good" : job.status === "failed" ? "bad" : "busy";
  return (
    <li className="flex items-start gap-3 px-4 py-2 text-sm">
      <div className="min-w-0 flex-1">
        <p className="wrap-anywhere">
          {kinds[job.kind] ?? job.kind}
          {source && (
            <>
              : <span dir="auto">{source}</span>
            </>
          )}
        </p>
        <p className="text-xs text-muted-foreground">
          <LocalTime value={job.updated_at} />
          {/* The shop's tables are not documents. */}
          {job.status === "succeeded" && job.kind !== "index_schema" && (
            <> · {texts.counts(job.counts.documents_ingested, job.counts.documents_skipped)}</>
          )}
          {job.counts.documents_failed > 0 && <> · {texts.failed(job.counts.documents_failed)}</>}
        </p>
        {job.error && (
          <p lang="en" className="text-xs wrap-anywhere text-destructive">
            {job.error}
          </p>
        )}
      </div>
      <Badge tone={tone}>{texts.jobStates[job.status]}</Badge>
    </li>
  );
}
