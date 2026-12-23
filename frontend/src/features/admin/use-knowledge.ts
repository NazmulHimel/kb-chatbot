"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { api, unwrap } from "@/lib/api/client";
import { ApiError } from "@/lib/api/problem";
import type { components } from "@/lib/api/schema";

import { KNOWLEDGE_LIMIT } from "./limits";

type Schemas = components["schemas"];
export type Kind = "answers" | "examples";
export type Status = Schemas["ReviewStatus"];
export type Item = Schemas["VerifiedAnswerOut"] | Schemas["SQLExampleOut"];
export interface ItemPage {
  items: Item[];
  total: number;
}
/** What an edit changes; `text` is the answer or the query. */
export interface Edit {
  question?: string;
  text?: string;
}

export const KNOWLEDGE = ["admin", "knowledge"] as const;

export const textOf = (item: Item) => ("answer" in item ? item.answer : item.sql);

interface Calls {
  list: (
    query: { status: Status; limit: number; offset: number },
    signal: AbortSignal,
  ) => Promise<ItemPage>;
  approve: (item: Item) => Promise<unknown>;
  reject: (item: Item) => Promise<unknown>;
  edit: (item: Item, edit: Edit) => Promise<unknown>;
}

const path = ({ id }: Item) => ({ path: { item_id: id } });
/** The version on the screen: the backend refuses (409) if there is another one by now. */
const seen = ({ updated_at }: Item) => ({ updated_at });

export const CALLS: Record<Kind, Calls> = {
  answers: {
    list: (query, signal) =>
      unwrap(api.GET("/api/v1/admin/verified-answers", { params: { query }, signal })),
    approve: (item) =>
      unwrap(
        api.POST("/api/v1/admin/verified-answers/{item_id}/approve", {
          params: path(item),
          body: seen(item),
        }),
      ),
    reject: (item) =>
      unwrap(
        api.POST("/api/v1/admin/verified-answers/{item_id}/reject", {
          params: path(item),
          body: seen(item),
        }),
      ),
    edit: (item, { question, text }) =>
      unwrap(
        api.PATCH("/api/v1/admin/verified-answers/{item_id}", {
          params: path(item),
          body: { ...seen(item), question, answer: text },
        }),
      ),
  },
  examples: {
    list: (query, signal) =>
      unwrap(api.GET("/api/v1/admin/sql-examples", { params: { query }, signal })),
    approve: (item) =>
      unwrap(
        api.POST("/api/v1/admin/sql-examples/{item_id}/approve", {
          params: path(item),
          body: seen(item),
        }),
      ),
    reject: (item) =>
      unwrap(
        api.POST("/api/v1/admin/sql-examples/{item_id}/reject", {
          params: path(item),
          body: seen(item),
        }),
      ),
    edit: (item, { question, text }) =>
      unwrap(
        api.PATCH("/api/v1/admin/sql-examples/{item_id}", {
          params: path(item),
          body: { ...seen(item), question, sql: text },
        }),
      ),
  },
};

/** One page of the answers or examples with this status, most votes first. */
export function useKnowledge(
  kind: Kind,
  status: Status,
  { page = 0, initial }: { page?: number; initial?: ItemPage } = {},
) {
  return useQuery({
    queryKey: [...KNOWLEDGE, kind, status, page],
    queryFn: ({ signal }) =>
      CALLS[kind].list({ status, limit: KNOWLEDGE_LIMIT, offset: page * KNOWLEDGE_LIMIT }, signal),
    initialData: initial,
    placeholderData: keepPreviousData,
  });
}

/** Asks for all lists and counts again; resolves when they are here. */
export function useRefreshKnowledge(): () => Promise<void> {
  const queryClient = useQueryClient();
  return useCallback(() => queryClient.invalidateQueries({ queryKey: KNOWLEDGE }), [queryClient]);
}

/**
 * Makes a change to the version of `item` that is on the screen. If there is a newer one, nothing
 * is changed: the result is that newest version, or `gone` if it is no longer in this list.
 */
export async function changeSeen(
  item: Item,
  change: () => Promise<unknown>,
  reload: () => Promise<ItemPage>,
): Promise<"done" | "gone" | Item> {
  try {
    await change();
    return "done";
  } catch (error) {
    if (!(error instanceof ApiError && (error.status === 409 || error.status === 404))) throw error;
    const { items } = await reload();
    return items.find(({ id }) => id === item.id) ?? "gone";
  }
}
