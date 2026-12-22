import { describe, expect, it, vi } from "vitest";

import type { Login } from "./backend";
import { SharedRefresh } from "./shared-refresh";

function login(n: number): Login {
  return {
    accessToken: `access-${n}`,
    accessExpiresAt: new Date(0),
    refreshToken: `refresh-${n}`,
    refreshExpiresAt: new Date(0),
    user: { id: "u1", email: "a@b.test", role: "user", tenant_id: "demo" },
  };
}

function controlled() {
  let resolve!: (value: Login | null) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<Login | null>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

describe("SharedRefresh", () => {
  it("asks the backend once for calls that arrive together", async () => {
    const pending = controlled();
    const backend = vi.fn(() => pending.promise);
    const shared = new SharedRefresh(backend);

    const calls = [shared.run("r-1"), shared.run("r-1"), shared.run("r-1")];
    pending.resolve(login(2));

    expect(await Promise.all(calls)).toEqual([login(2), login(2), login(2)]);
    expect(backend).toHaveBeenCalledOnce();
  });

  it("gives late calls with the old token the same pair for a minute", async () => {
    let now = 0;
    const backend = vi.fn(async (token: string) => (token === "r-1" ? login(2) : null));
    const shared = new SharedRefresh(backend, () => now);

    await shared.run("r-1");
    now = 59_999;
    expect(await shared.run("r-1")).toEqual(login(2));
    expect(backend).toHaveBeenCalledOnce();

    now = 60_000;
    await shared.run("r-1");
    expect(backend).toHaveBeenCalledTimes(2);
  });

  it("keeps a refusal too, so a used token is not sent again", async () => {
    const backend = vi.fn(async () => null);
    const shared = new SharedRefresh(backend);
    expect(await shared.run("used")).toBeNull();
    expect(await shared.run("used")).toBeNull();
    expect(backend).toHaveBeenCalledOnce();
  });

  it("forgets a failure to reach the backend, so the next call tries again", async () => {
    const backend = vi
      .fn<(token: string) => Promise<Login | null>>()
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValueOnce(login(2));
    const shared = new SharedRefresh(backend);

    await expect(shared.run("r-1")).rejects.toThrow("down");
    expect(await shared.run("r-1")).toEqual(login(2));
    expect(backend).toHaveBeenCalledTimes(2);
  });

  it("keeps different tokens apart", async () => {
    const backend = vi.fn(async (token: string) => login(token === "r-1" ? 2 : 3));
    const shared = new SharedRefresh(backend);
    expect(await shared.run("r-1")).toEqual(login(2));
    expect(await shared.run("r-9")).toEqual(login(3));
  });

  it("forgets old results as time goes on", async () => {
    let now = 0;
    const shared = new SharedRefresh(
      async () => login(2),
      () => now,
    );
    await shared.run("a");
    await shared.run("b");
    expect(shared.size).toBe(2);
    now = 61_000;
    await shared.run("c");
    expect(shared.size).toBe(1);
  });

  it("holds at most 10,000 tokens, but never drops one that is still running", async () => {
    const backend = vi.fn<(token: string) => Promise<Login | null>>(async () => login(3));
    const shared = new SharedRefresh(backend);
    const first = controlled();
    backend.mockImplementationOnce(() => first.promise);
    const firstCall = shared.run("first");

    for (let i = 0; i < 10_001; i++) await shared.run(`r-${i}`);
    expect(shared.size).toBe(10_000);

    // The running one is the oldest, but a call with its token still joins it.
    void shared.run("first");
    expect(backend).toHaveBeenCalledTimes(10_002);
    first.resolve(login(4));
    expect(await firstCall).toEqual(login(4));
  });
});
