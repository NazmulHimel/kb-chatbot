import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { Providers } from "@/app/providers";

import type { SqlResult } from "./chat-state";
import { SqlBlock } from "./sql-block";

function show(result: Partial<SqlResult>) {
  const full: SqlResult = {
    type: "sql",
    sql: "SELECT status, COUNT(*) AS n FROM orders GROUP BY status",
    columns: ["status", "n"],
    rows: [
      ["delivered", 1200],
      [null, 3],
    ],
    truncated: false,
    ...result,
  };
  return render(
    <Providers language="en">
      <SqlBlock result={full} />
    </Providers>,
  );
}

describe("SqlBlock", () => {
  it("is folded, and shows the query and its rows when opened", async () => {
    const { container } = show({});
    const details = container.querySelector("details");
    expect(details).not.toHaveAttribute("open");
    expect(screen.getByText("SQL used")).toBeInTheDocument();
    expect(screen.getByText(/2 rows/)).toBeInTheDocument();

    await userEvent.click(screen.getByText("SQL used"));
    expect(details).toHaveAttribute("open");
    expect(screen.getByText(/SELECT status/)).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((th) => th.textContent),
    ).toEqual(["status", "n"]);
    expect(within(table).getAllByRole("row")[2]).toHaveTextContent("—3");
  });

  it("says when rows were cut off", () => {
    show({ truncated: true });
    expect(
      screen.getByText("The query found more rows; the first 2 are shown."),
    ).toBeInTheDocument();
  });

  it("says when there are no rows", () => {
    show({ rows: [] });
    expect(screen.getByText("The query found no rows.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });
});
