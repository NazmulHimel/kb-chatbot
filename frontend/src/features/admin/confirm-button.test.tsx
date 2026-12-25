import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef } from "react";
import { expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";

import { ConfirmButton } from "./confirm-button";

function Page({ action }: { action: () => Promise<string> }) {
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <Providers language="en">
      <h1 ref={heading} tabIndex={-1}>
        Things
      </h1>
      <ConfirmButton
        trigger={<button type="button">Remove</button>}
        question="Really?"
        description="It is gone then."
        confirm="Yes"
        action={action}
        onDone={() => {}}
        focusAfter={heading}
      />
    </Providers>
  );
}

it("moves the focus on when it is done, even if the button is still there", async () => {
  const action = vi.fn(async () => "done");
  render(<Page action={action} />);
  const trigger = screen.getByRole("button", { name: "Remove" });
  await userEvent.click(trigger);
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(trigger).toHaveFocus());
  expect(action).not.toHaveBeenCalled();

  await userEvent.click(trigger);
  await userEvent.click(screen.getByRole("button", { name: "Yes" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  await waitFor(() => expect(screen.getByRole("heading", { name: "Things" })).toHaveFocus());
  expect(trigger).not.toHaveFocus();
});
