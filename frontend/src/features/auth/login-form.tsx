"use client";

import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiError } from "@/lib/api/problem";
import { goTo } from "@/lib/auth/navigation";
import { useTexts } from "@/lib/i18n/client";
import type { Dictionary } from "@/lib/i18n/dictionary";

type Failure =
  | { kind: "wrong" | "unavailable" | "offline" | "generic" }
  | { kind: "rateLimited"; seconds: number };

/**
 * E-mail and password. The server keeps the tokens in cookies that page scripts cannot read;
 * this form only learns whether it worked. Afterwards the whole page loads `next`.
 */
export function LoginForm({ next }: { next: string }) {
  const texts = useTexts();
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const errorId = useId();

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = new FormData(event.currentTarget);
    setPending(true);
    setFailure(null);
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json" },
        body: JSON.stringify({ email: form.get("email"), password: form.get("password") }),
      });
      if (response.ok) {
        goTo(next);
        return; // stays busy until the next page is there
      }
      setFailure(await failureOf(response));
    } catch {
      setFailure({ kind: "offline" });
    }
    setPending(false);
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <div className="flex flex-col gap-1.5">
        <label htmlFor="login-email" className="text-sm font-medium">
          {texts.auth.email}
        </label>
        <Input
          id="login-email"
          name="email"
          type="email"
          autoComplete="username"
          required
          maxLength={254}
          autoFocus
          aria-invalid={failure?.kind === "wrong" || undefined}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="login-password" className="text-sm font-medium">
          {texts.auth.password}
        </label>
        <Input
          id="login-password"
          name="password"
          type="password"
          autoComplete="current-password"
          required
          maxLength={128}
          aria-invalid={failure?.kind === "wrong" || undefined}
        />
      </div>
      <p id={errorId} role="alert" className="min-h-5 text-sm text-destructive">
        {failure ? describeFailure(texts, failure) : null}
      </p>
      <Button type="submit" disabled={pending} aria-busy={pending || undefined}>
        {pending ? texts.auth.submitting : texts.auth.submit}
      </Button>
    </form>
  );
}

async function failureOf(response: Response): Promise<Failure> {
  const error = await apiError(response);
  if (error.status === 401 || error.status === 422) return { kind: "wrong" };
  if (error.code === "rate-limited") {
    const seconds = Number(response.headers.get("retry-after"));
    return { kind: "rateLimited", seconds: Number.isFinite(seconds) && seconds > 0 ? seconds : 1 };
  }
  return { kind: error.status >= 500 ? "unavailable" : "generic" };
}

function describeFailure(texts: Dictionary, failure: Failure): string {
  if (failure.kind === "rateLimited") return texts.auth.errors.rateLimited(failure.seconds);
  return texts.auth.errors[failure.kind];
}
