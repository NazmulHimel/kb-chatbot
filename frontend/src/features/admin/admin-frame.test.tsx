import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { api } from "@/lib/api/client";

import { AdminFrame } from "./admin-frame";

const navigation = vi.hoisted(() => ({ goTo: vi.fn(), goToLogin: vi.fn() }));
vi.mock("@/lib/auth/navigation", () => navigation);
vi.mock("next/navigation", () => import("../../../tests/next-navigation"));
vi.mock("next/link", () => import("../../../tests/next-link"));

beforeEach(() => navigation.goToLogin.mockClear());

function show(address: string) {
  window.history.pushState(null, "", address);
  render(
    <Providers language="en">
      <AdminFrame email="ana@example.com">the page</AdminFrame>
    </Providers>,
  );
}

describe("AdminFrame", () => {
  it.each(["/admin/sources", "/admin/sources/x"])("marks the open page (%s)", (address) => {
    show(address);
    expect(screen.getByRole("link", { name: "Sources" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("main")).toHaveTextContent("the page");
    expect(screen.getByRole("link", { name: "Skip to the content" })).toHaveAttribute(
      "href",
      `#${screen.getByRole("main").id}`,
    );
  });

  it("marks nothing elsewhere", () => {
    show("/admin/sources-of-joy");
    expect(screen.getByRole("link", { name: "Sources" })).not.toHaveAttribute("aria-current");
  });

  it("goes to the login page once when the login is gone", async () => {
    vi.stubGlobal("fetch", async () => new Response(null, { status: 401 }));
    show("/admin/sources");
    await api.GET("/api/v1/sources");
    await api.GET("/api/v1/jobs");
    await waitFor(() => expect(navigation.goToLogin).toHaveBeenCalledTimes(1));
  });
});
