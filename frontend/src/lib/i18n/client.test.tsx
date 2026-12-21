import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";

import { useLanguage, useTexts } from "./client";
import { dictionaries } from "./language";

function Name() {
  return <p lang={useLanguage()}>{useTexts().app.name}</p>;
}

it("gives client components the texts in the visitor's language", () => {
  render(
    <Providers language="bn">
      <Name />
    </Providers>,
  );
  expect(screen.getByText(dictionaries.bn.app.name)).toHaveAttribute("lang", "bn");
});

it("fails loudly without a provider", () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  expect(() => render(<Name />)).toThrow("LanguageProvider");
});
