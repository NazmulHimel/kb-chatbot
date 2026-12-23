"use client";

import { useMutation } from "@tanstack/react-query";
import { UploadIcon, XIcon } from "lucide-react";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "@/lib/api/client";
import { useTexts } from "@/lib/i18n/client";

import { ProblemText } from "./problem-text";
import { useRefresh, useUploads } from "./use-sources";

// For the file dialog only; the backend decides (`KBBOT_INGESTION__ALLOWED_EXTENSIONS`).
const ACCEPT = ".pdf,.docx,.html,.htm,.md,.txt,.csv";

export function UploadFiles() {
  const texts = useTexts().admin.sources;
  const inputId = useId();
  const hintId = useId();
  const [over, setOver] = useState(false);
  const { uploads, add, dismiss } = useUploads(useRefresh());

  return (
    <div className="space-y-2">
      <div
        data-over={over || undefined}
        onDragOver={(event) => {
          event.preventDefault(); // otherwise the browser opens the file
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          add(event.dataTransfer.files);
        }}
        className="flex flex-col items-center gap-2 rounded-xl border border-dashed p-6 text-center data-over:border-ring data-over:bg-muted"
      >
        <UploadIcon aria-hidden className="size-5 text-muted-foreground" />
        <input
          id={inputId}
          type="file"
          multiple
          accept={ACCEPT}
          aria-describedby={hintId}
          className="peer sr-only"
          onChange={(event) => {
            add(event.target.files ?? []);
            event.target.value = ""; // so the same file can be chosen again
          }}
        />
        <label
          htmlFor={inputId}
          className="cursor-pointer rounded-md text-sm font-medium underline underline-offset-4 peer-focus-visible:ring-3 peer-focus-visible:ring-ring/50"
        >
          {texts.chooseFiles}
        </label>
        <p id={hintId} className="text-xs text-muted-foreground">
          {texts.uploadHint}
        </p>
      </div>
      {uploads.length > 0 && (
        <ul aria-label={texts.uploads} className="space-y-1 text-sm">
          {uploads.map((upload) => (
            <li key={upload.id} className="flex items-start gap-2 rounded-md border px-3 py-2">
              <span className="min-w-0 flex-1 wrap-anywhere">
                <span dir="auto">{upload.name}</span>{" "}
                {upload.state === "failed" ? (
                  <span role="alert" className="block text-destructive">
                    <ProblemText error={upload.error} refused={texts.fileRefused} />
                  </span>
                ) : (
                  <span className="text-muted-foreground">
                    {upload.state === "sending" ? texts.sending : texts.waiting}
                  </span>
                )}
              </span>
              {upload.state === "failed" && (
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label={texts.dismiss(upload.name)}
                  onClick={() => dismiss(upload.id)}
                >
                  <XIcon />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function AddWebPage() {
  const texts = useTexts().admin.sources;
  const urlId = useId();
  const nameId = useId();
  const errorId = useId();
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const refresh = useRefresh();
  const submit = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/sources/url", {
          body: { url: url.trim(), name: name.trim() || null, force: false },
        }),
      ),
    onSuccess: () => {
      setUrl("");
      setName("");
      refresh();
    },
  });

  return (
    <form
      className="space-y-3 rounded-xl border p-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (url.trim() && !submit.isPending) submit.mutate();
      }}
    >
      <div className="space-y-1">
        <label htmlFor={urlId} className="text-sm font-medium">
          {texts.url}
        </label>
        {/* Not type="url": the browser's own message would come in the browser's language. */}
        <Input
          id={urlId}
          inputMode="url"
          maxLength={2048}
          placeholder="https://"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          aria-invalid={submit.isError || undefined}
          aria-describedby={submit.isError ? errorId : undefined}
        />
      </div>
      <div className="space-y-1">
        <label htmlFor={nameId} className="text-sm font-medium">
          {texts.urlName}
        </label>
        <Input
          id={nameId}
          maxLength={255}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      {submit.isError && (
        <p id={errorId} role="alert" className="text-sm wrap-anywhere text-destructive">
          <ProblemText error={submit.error} refused={texts.urlRefused} />
        </p>
      )}
      <Button type="submit" size="sm" disabled={!url.trim() || submit.isPending}>
        {texts.addUrl}
      </Button>
    </form>
  );
}
