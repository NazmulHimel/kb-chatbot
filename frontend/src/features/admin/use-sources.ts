"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, unwrap } from "@/lib/api/client";
import { ApiError } from "@/lib/api/problem";
import type { components } from "@/lib/api/schema";

import { JOBS_LIMIT } from "./limits";

type Schemas = components["schemas"];
export type Source = Schemas["SourceOut"];
export type Job = Schemas["JobOut"];

export const SOURCES = ["admin", "sources"] as const;
export const JOBS = ["admin", "jobs"] as const;
export const DOCUMENTS = ["admin", "documents"] as const;

/**
 * How often to look while a job runs. The backend counts every call of a user
 * (`KBBOT_SECURITY__RATE_LIMIT`, possibly only 60 a minute): this is 30 a minute, and
 * nothing once the jobs are done.
 */
export const JOBS_EVERY_MS = 3_000;
export const SOURCES_EVERY_MS = 6_000;

const running = (jobs: Job[] | undefined) => jobs?.some((job) => !job.finished) ?? false;

/** Sources and recent jobs, kept up to date while a job is waiting or running. */
export function useSources(
  initialSources: Schemas["SourceList"] | undefined,
  initialJobs: Schemas["JobList"] | undefined,
) {
  const queryClient = useQueryClient();
  const jobs = useQuery({
    queryKey: JOBS,
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/jobs", { params: { query: { limit: JOBS_LIMIT } }, signal })),
    initialData: initialJobs,
    refetchInterval: (query) => (running(query.state.data?.items) ? JOBS_EVERY_MS : false),
  });
  const busy = running(jobs.data?.items);
  const sources = useQuery({
    queryKey: SOURCES,
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/sources", { signal })),
    initialData: initialSources,
    refetchInterval: busy ? SOURCES_EVERY_MS : false,
  });

  // A job that ended has changed its source and documents.
  const ended = jobs.data?.items
    .filter((job) => job.finished)
    .map((job) => job.id)
    .join();
  const seen = useRef(ended);
  useEffect(() => {
    if (seen.current === ended) return;
    seen.current = ended;
    void queryClient.invalidateQueries({ queryKey: SOURCES });
    void queryClient.invalidateQueries({ queryKey: DOCUMENTS });
  }, [ended, queryClient]);

  return { sources, jobs, busy };
}

/** Asks for everything the page shows again, after a change. */
export function useRefresh(): () => void {
  const queryClient = useQueryClient();
  return useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["admin"] });
  }, [queryClient]);
}

export interface Upload {
  id: number;
  name: string;
  state: "waiting" | "sending" | "failed";
  error?: unknown;
}

const MAX_WAITS = 5;
const DEFAULT_WAIT_S = 5;

async function send(file: File): Promise<void> {
  for (let waits = 0; ; waits++) {
    const { error, response } = await api.POST("/api/v1/sources/upload", {
      // The schema calls a file a string; the form carries the real one.
      body: { file: file.name, force: false },
      bodySerializer: () => {
        const form = new FormData();
        form.append("file", file, file.name);
        return form;
      },
    });
    if (response.ok) return;
    // Many files at once can reach the limit on calls: wait as long as the backend says.
    if (response.status !== 429 || waits === MAX_WAITS) throw new ApiError(response.status, error);
    const seconds = Number(response.headers.get("retry-after")) || DEFAULT_WAIT_S;
    await new Promise((resolve) => setTimeout(resolve, seconds * 1000));
  }
}

/** Uploads files one after the other. A sent one leaves the list: its job shows the rest. */
export function useUploads(onSent: () => void) {
  const [uploads, setUploads] = useState<Upload[]>([]);
  const nextId = useRef(0);
  const queue = useRef(Promise.resolve());

  const change = (id: number, next: Partial<Upload> | null) =>
    setUploads((all) =>
      all.flatMap((u) => (u.id !== id ? [u] : next === null ? [] : [{ ...u, ...next }])),
    );

  function add(files: Iterable<File>) {
    for (const file of files) {
      const id = nextId.current++;
      setUploads((all) => [...all, { id, name: file.name, state: "waiting" }]);
      queue.current = queue.current.then(async () => {
        change(id, { state: "sending" });
        try {
          await send(file);
          change(id, null);
          onSent();
        } catch (error) {
          change(id, { state: "failed", error });
        }
      });
    }
  }

  return { uploads, add, dismiss: (id: number) => change(id, null) };
}
