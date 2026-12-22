import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";

import { Composer } from "./composer";

function setup({ busy = false } = {}) {
  const onAsk = vi.fn();
  const onStop = vi.fn();
  render(
    <Providers language="en">
      <Composer busy={busy} onAsk={onAsk} onStop={onStop} />
    </Providers>,
  );
  return { onAsk, onStop, box: screen.getByRole("textbox", { name: "Your question" }) };
}

describe("Composer", () => {
  it("sends with Enter and empties the box", async () => {
    const { onAsk, box } = setup();
    await userEvent.type(box, "  How can I return an item?  {Enter}");
    expect(onAsk).toHaveBeenCalledExactlyOnceWith("How can I return an item?");
    expect(box).toHaveValue("");
  });

  it("starts a new line with Shift+Enter", async () => {
    const { onAsk, box } = setup();
    await userEvent.type(box, "Line 1{Shift>}{Enter}{/Shift}Line 2");
    expect(box).toHaveValue("Line 1\nLine 2");
    expect(onAsk).not.toHaveBeenCalled();
  });

  it("leaves Enter to an input method that is composing a letter", () => {
    const { onAsk, box } = setup();
    fireEvent.change(box, { target: { value: "ফেরত" } });
    fireEvent.keyDown(box, { key: "Enter", isComposing: true });
    expect(onAsk).not.toHaveBeenCalled();
    expect(box).toHaveValue("ফেরত");
  });

  it("sends nothing empty", async () => {
    const { onAsk, box } = setup();
    await userEvent.type(box, "   {Enter}");
    expect(onAsk).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("stops the answer while one is coming, and keeps what is typed", async () => {
    const { onAsk, onStop, box } = setup({ busy: true });
    await userEvent.type(box, "Next question{Enter}");
    expect(onAsk).not.toHaveBeenCalled();
    expect(box).toHaveValue("Next question");

    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
  });
});
