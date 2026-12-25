"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CopyIcon, PencilIcon, PlusIcon } from "lucide-react";
import { useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import { ApiError } from "@/lib/api/problem";
import type { components } from "@/lib/api/schema";
import { useLanguage, useTexts } from "@/lib/i18n/client";

import { Badge } from "./badge";
import { ConfirmButton } from "./confirm-button";
import { Loaded } from "./loaded";
import { ProblemText } from "./problem-text";

type Schemas = components["schemas"];
type Key = Schemas["WidgetKeyOut"];
type Keys = Schemas["WidgetKeyList"];
type Patch = Schemas["WidgetKeyPatch"];
/** What an admin writes; the rest of a key is made by the backend. */
type Fields = Pick<Key, "name" | "allowed_origins" | "allow_shop_data">;

const KEYS = ["admin", "widget-keys"] as const;

const patchKey = (id: string, body: Patch) =>
  unwrap(
    api.PATCH("/api/v1/admin/widget-keys/{key_id}", { params: { path: { key_id: id } }, body }),
  );
const isConflict = (error: unknown) => error instanceof ApiError && error.status === 409;

function useKeys(initial?: Keys) {
  return useQuery({
    queryKey: KEYS,
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/admin/widget-keys", { signal })),
    initialData: initial,
  });
}

/** The keys with which other websites show the chat. */
export function WidgetKeysView({ initial }: { initial: Keys | undefined }) {
  const texts = useTexts().admin.widget;
  const queryClient = useQueryClient();
  const keys = useKeys(initial);
  const [creating, setCreating] = useState(false);
  const newButton = useRef<HTMLButtonElement>(null);
  const wasCreating = useRef(false);
  useEffect(() => {
    if (wasCreating.current && !creating) newButton.current?.focus();
    wasCreating.current = creating;
  }, [creating]);

  const create = useMutation({
    mutationFn: (body: Fields) => unwrap(api.POST("/api/v1/admin/widget-keys", { body })),
    onSuccess: async () => {
      toast.success(texts.created);
      setCreating(false);
      await queryClient.invalidateQueries({ queryKey: KEYS });
    },
  });

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold">{texts.title}</h1>
        <p className="text-sm text-muted-foreground">{texts.hint}</p>
      </div>
      {creating ? (
        <section className="rounded-xl border p-4">
          <h2 className="mb-3 font-medium">{texts.new}</h2>
          <KeyForm
            submit={texts.create}
            pending={create.isPending}
            error={create.error}
            onSubmit={(fields) => create.mutate(fields)}
            onCancel={() => {
              create.reset();
              setCreating(false);
            }}
          />
        </section>
      ) : (
        <Button ref={newButton} size="sm" onClick={() => setCreating(true)}>
          <PlusIcon aria-hidden />
          {texts.new}
        </Button>
      )}
      <Loaded query={keys} empty={texts.none}>
        {(items: Key[]) => (
          <ul className="divide-y rounded-xl border">
            {items.map((item) => (
              <KeyRow key={item.id} item={item} />
            ))}
          </ul>
        )}
      </Loaded>
    </div>
  );
}

function KeyRow({ item }: { item: Key }) {
  const texts = useTexts().admin.widget;
  const queryClient = useQueryClient();
  const keys = useKeys();
  const [editing, setEditing] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);

  function replace(saved: Key) {
    queryClient.setQueryData<Keys>(
      KEYS,
      (old) => old && { items: old.items.map((key) => (key.id === saved.id ? saved : key)) },
    );
    heading.current?.focus();
  }

  const turnOn = useMutation({
    // Only the version on the screen: somebody else may have changed its sites since.
    mutationFn: () => patchKey(item.id, { active: true, updated_at: item.updated_at }),
    onSuccess: (saved) => {
      toast.success(texts.turnedOn);
      replace(saved);
    },
    onError: (error) => (isConflict(error) ? keys.refetch() : undefined),
  });

  return (
    <li className="space-y-3 px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2
          ref={heading}
          tabIndex={-1}
          dir="auto"
          className="min-w-0 text-sm font-medium wrap-anywhere outline-none"
        >
          {item.name}
        </h2>
        <Badge tone={item.active ? "good" : "plain"}>{item.active ? texts.on : texts.off}</Badge>
        {item.allow_shop_data && <Badge tone="busy">{texts.shopData}</Badge>}
      </div>
      {editing ? (
        <KeyEditor
          item={item}
          onSaved={(saved) => {
            toast.success(texts.saved);
            setEditing(false);
            replace(saved);
          }}
          onCancel={() => {
            setEditing(false);
            heading.current?.focus();
          }}
        />
      ) : (
        <>
          <Sites sites={item.allowed_origins} />
          <Snippet publicKey={item.public_key} />
          {turnOn.isError && (
            <p role="alert" className="text-sm wrap-anywhere text-destructive">
              {isConflict(turnOn.error) ? (
                texts.changed
              ) : (
                <ProblemText error={turnOn.error} refused={texts.refused} />
              )}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              aria-label={texts.editLabel(item.name)}
              disabled={turnOn.isPending}
              onClick={() => {
                turnOn.reset();
                setEditing(true);
              }}
            >
              <PencilIcon aria-hidden />
              {texts.edit}
            </Button>
            {item.active ? (
              <ConfirmButton
                trigger={
                  <Button variant="outline" size="sm" aria-label={texts.turnOffLabel(item.name)}>
                    {texts.turnOff}
                  </Button>
                }
                question={texts.turnOffQuestion(item.name)}
                description={texts.turnOffHint}
                confirm={texts.turnOff}
                // Whatever the newest version is: turning it off must not fail over a new name.
                action={() => patchKey(item.id, { active: false })}
                onDone={replace}
                focusAfter={heading}
              />
            ) : (
              <Button
                variant="outline"
                size="sm"
                aria-label={texts.turnOnLabel(item.name)}
                disabled={turnOn.isPending}
                onClick={() => turnOn.mutate()}
              >
                {texts.turnOn}
              </Button>
            )}
          </div>
        </>
      )}
    </li>
  );
}

function Sites({ sites }: { sites: string[] }) {
  const texts = useTexts().admin.widget;
  return (
    <p className="text-xs wrap-anywhere text-muted-foreground">
      {texts.sites}: {sites.join(", ")}
    </p>
  );
}

function KeyEditor({
  item,
  onSaved,
  onCancel,
}: {
  item: Key;
  onSaved: (saved: Key) => void;
  onCancel: () => void;
}) {
  const texts = useTexts().admin.widget;
  const keys = useKeys();
  // The version the form is about. The backend refuses (409) to change any other.
  const [base, setBase] = useState(item);
  const save = useMutation({
    mutationFn: async (fields: Fields) => {
      const changed: Patch = { updated_at: base.updated_at };
      if (fields.name !== base.name) changed.name = fields.name;
      if (fields.allow_shop_data !== base.allow_shop_data) {
        changed.allow_shop_data = fields.allow_shop_data;
      }
      if (fields.allowed_origins.join() !== base.allowed_origins.join()) {
        changed.allowed_origins = fields.allowed_origins;
      }
      try {
        return await patchKey(base.id, changed);
      } catch (error) {
        if (!isConflict(error)) throw error;
        const { data } = await keys.refetch({ throwOnError: true });
        const newest = data?.items.find(({ id }) => id === base.id);
        if (!newest) throw error;
        setBase(newest);
        return null;
      }
    },
    onSuccess: (saved) => {
      if (saved) onSaved(saved);
    },
  });
  return (
    <div className="space-y-3">
      {save.data === null && (
        <div className="space-y-1 rounded-md border border-amber-300 p-3">
          <p role="alert" className="text-sm font-medium text-amber-900">
            {texts.changedWhileEditing}
          </p>
          <p dir="auto" className="text-sm wrap-anywhere">
            {base.name}
          </p>
          <Sites sites={base.allowed_origins} />
          <p className="text-xs text-muted-foreground">
            {base.allow_shop_data ? texts.shopData : texts.documentsOnly}
          </p>
        </div>
      )}
      <KeyForm
        initial={item}
        submit={texts.save}
        pending={save.isPending}
        error={save.error}
        onSubmit={(fields) => save.mutate(fields)}
        onCancel={onCancel}
      />
    </div>
  );
}

const sitesIn = (text: string) => text.split(/[\s,]+/).filter(Boolean);

function KeyForm({
  initial,
  submit,
  pending,
  error,
  onSubmit,
  onCancel,
}: {
  /** Read once: a newer version does not replace what is being written. */
  initial?: Fields;
  submit: string;
  pending: boolean;
  error: unknown;
  onSubmit: (fields: Fields) => void;
  onCancel: () => void;
}) {
  const texts = useTexts().admin.widget;
  const [name, setName] = useState(initial?.name ?? "");
  const [sites, setSites] = useState(initial?.allowed_origins.join("\n") ?? "");
  const [shopData, setShopData] = useState(initial?.allow_shop_data ?? false);
  const nameField = useRef<HTMLInputElement>(null);
  useEffect(() => nameField.current?.focus(), []);
  const id = useId();
  const fields = { name: name.trim(), allowed_origins: sitesIn(sites), allow_shop_data: shopData };
  const complete = fields.name !== "" && fields.allowed_origins.length > 0;

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (complete && !pending) onSubmit(fields);
      }}
    >
      <div className="space-y-1">
        <label htmlFor={`${id}-name`} className="text-sm font-medium">
          {texts.name}
        </label>
        <Input
          ref={nameField}
          id={`${id}-name`}
          dir="auto"
          maxLength={100}
          disabled={pending}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      <div className="space-y-1">
        <label htmlFor={`${id}-sites`} className="text-sm font-medium">
          {texts.sites}
        </label>
        <Textarea
          id={`${id}-sites`}
          dir="ltr"
          spellCheck={false}
          className="font-mono"
          placeholder="https://shop.example"
          aria-describedby={`${id}-sites-hint`}
          disabled={pending}
          value={sites}
          onChange={(event) => setSites(event.target.value)}
        />
        <p id={`${id}-sites-hint`} className="text-xs text-muted-foreground">
          {texts.sitesHint}
        </p>
      </div>
      <div className="space-y-1">
        <label className="flex items-center gap-2 text-sm font-medium">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            aria-describedby={`${id}-shop-hint`}
            disabled={pending}
            checked={shopData}
            onChange={(event) => setShopData(event.target.checked)}
          />
          {texts.allowShopData}
        </label>
        <p id={`${id}-shop-hint`} className="text-xs text-muted-foreground">
          {texts.allowShopDataHint}
        </p>
      </div>
      {Boolean(error) && (
        <p role="alert" className="text-sm wrap-anywhere text-destructive">
          <ProblemText error={error} refused={texts.refused} />
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={!complete || pending}>
          {submit}
        </Button>
        <Button type="button" variant="outline" size="sm" disabled={pending} onClick={onCancel}>
          {texts.cancel}
        </Button>
      </div>
    </form>
  );
}

const never = () => () => {};

/** The line for the other website. The server does not know the address people use for this one. */
function Snippet({ publicKey }: { publicKey: string }) {
  const texts = useTexts().admin.widget;
  const language = useLanguage();
  const site = useSyncExternalStore(
    never,
    () => window.location.origin,
    () => "",
  );
  const code = `<script src="${site}/embed.js" data-key="${publicKey}" data-lang="${language}" defer></script>`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(code); // missing on pages without https
      toast.success(texts.copied);
    } catch {
      toast.error(texts.copyFailed);
    }
  }

  return (
    <details className="rounded-lg border text-sm">
      <summary className="cursor-pointer rounded-lg px-3 py-2 text-xs font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
        {texts.code}
      </summary>
      <div className="space-y-2 border-t p-3">
        <p className="text-xs text-muted-foreground">{texts.codeHint}</p>
        <pre className="rounded-md bg-muted p-3 font-mono text-xs wrap-anywhere whitespace-pre-wrap">
          <code>{code}</code>
        </pre>
        <Button variant="outline" size="xs" onClick={() => void copy()}>
          <CopyIcon aria-hidden />
          {texts.copy}
        </Button>
      </div>
    </details>
  );
}
