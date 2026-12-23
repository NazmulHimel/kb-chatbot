"use client";

import { useId } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { useTexts } from "@/lib/i18n/client";

export interface Series {
  name: string;
  format: (value: number) => string;
}
export interface Row {
  key: string;
  name: string;
  /** One for each series. */
  values: number[];
  /** Shown beside the values in the table and the tooltip, but not as a bar. */
  extra: string;
}

const COLORS = ["var(--chart-1)", "var(--chart-2)"];
const NAMES_WIDTH = 132;
const AXIS_HEIGHT = 30;

/**
 * Horizontal bars, one per row and series, and the same numbers as a table.
 *
 * One series has its values at the bars; two have an axis and a legend instead.
 */
export function BarChartCard({
  title,
  hint,
  rowHeading,
  extraHeading,
  series,
  rows,
  empty,
}: {
  title: string;
  hint: string;
  rowHeading: string;
  extraHeading: string;
  series: [Series] | [Series, Series];
  rows: Row[];
  /** Shown instead of bars that are all zero. */
  empty: string;
}) {
  const texts = useTexts().admin.insights;
  const titleId = useId();
  const single = series.length === 1;
  const height = rows.length * (single ? 36 : 48) + (single ? 0 : AXIS_HEIGHT);
  return (
    <section aria-labelledby={titleId} className="min-w-0 space-y-3 rounded-xl border p-4">
      <div className="space-y-1">
        <h2 id={titleId} className="font-medium">
          {title}
        </h2>
        <p className="text-sm text-muted-foreground">{hint}</p>
      </div>
      {rows.every(({ values }) => values.every((value) => value === 0)) ? (
        <p className="text-sm text-muted-foreground">{empty}</p>
      ) : (
        <>
          {!single && (
            <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
              {series.map(({ name }, i) => (
                <li key={name} className="flex items-center gap-1.5">
                  <span
                    aria-hidden
                    className="size-2.5 rounded-xs"
                    style={{ background: COLORS[i] }}
                  />
                  {name}
                </li>
              ))}
            </ul>
          )}
          <div style={{ height }}>
            {/* The first size is for the server, which cannot measure. */}
            <ResponsiveContainer
              width="100%"
              height="100%"
              initialDimension={{ width: 460, height }}
            >
              <BarChart
                layout="vertical"
                data={rows}
                aria-label={texts.chartLabel(title)}
                margin={{ top: 0, right: single ? 56 : 16, bottom: 0, left: 0 }}
                barGap={2}
              >
                {!single && <CartesianGrid horizontal={false} stroke="var(--border)" />}
                <XAxis
                  type="number"
                  hide={single}
                  height={AXIS_HEIGHT}
                  tickFormatter={series[0].format}
                  tick={{ fill: "var(--muted-foreground)", fontSize: 12 }}
                  tickLine={false}
                  axisLine={false}
                />
                <YAxis
                  type="category"
                  dataKey="name"
                  width={NAMES_WIDTH}
                  interval={0}
                  tick={{ fill: "var(--foreground)", fontSize: 12, width: NAMES_WIDTH - 8 }}
                  tickLine={false}
                  axisLine={{ stroke: "var(--border)" }}
                />
                <Tooltip
                  isAnimationActive={false}
                  cursor={{ fill: "var(--muted)" }}
                  content={({ active, payload }) => {
                    const row = payload?.[0]?.payload as Row | undefined;
                    return active && row ? (
                      <RowTooltip row={row} series={series} extraHeading={extraHeading} />
                    ) : null;
                  }}
                />
                {series.map(({ name, format }, i) => (
                  <Bar
                    key={name}
                    name={name}
                    dataKey={(row: Row) => row.values[i]}
                    fill={COLORS[i]}
                    barSize={single ? 18 : 14}
                    radius={[0, 4, 4, 0]}
                    isAnimationActive={false}
                  >
                    {single && (
                      <LabelList
                        position="right"
                        fill="var(--foreground)"
                        fontSize={12}
                        formatter={(value) => format(Number(value))}
                      />
                    )}
                  </Bar>
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
          <details className="text-sm">
            <summary className="w-fit cursor-pointer rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50">
              {texts.asTable}
            </summary>
            <div className="mt-2 overflow-x-auto">
              <table aria-labelledby={titleId} className="w-full">
                <thead>
                  <tr className="border-b text-left text-muted-foreground">
                    <th scope="col" className="py-1.5 pr-3 font-medium">
                      {rowHeading}
                    </th>
                    {[...series.map(({ name }) => name), extraHeading].map((name) => (
                      <th key={name} scope="col" className="py-1.5 pl-3 text-right font-medium">
                        {name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.key} className="border-b last:border-b-0">
                      <th scope="row" className="py-1.5 pr-3 text-left font-normal">
                        {row.name}
                      </th>
                      {series.map(({ name, format }, i) => (
                        <td key={name} className="py-1.5 pl-3 text-right tabular-nums">
                          {format(row.values[i]!)}
                        </td>
                      ))}
                      <td className="py-1.5 pl-3 text-right tabular-nums">{row.extra}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </>
      )}
    </section>
  );
}

function RowTooltip({
  row,
  series,
  extraHeading,
}: {
  row: Row;
  series: Series[];
  extraHeading: string;
}) {
  return (
    <div className="space-y-1 rounded-lg border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
      <p className="text-muted-foreground">{row.name}</p>
      {series.map(({ name, format }, i) => (
        <p key={name} className="flex items-center gap-1.5">
          <span aria-hidden className="h-0.5 w-3" style={{ background: COLORS[i] }} />
          <span className="font-semibold">{format(row.values[i]!)}</span>
          <span className="text-muted-foreground">{name}</span>
        </p>
      ))}
      <p className="flex items-center gap-1.5">
        <span aria-hidden className="w-3" />
        <span className="font-semibold">{row.extra}</span>
        <span className="text-muted-foreground">{extraHeading}</span>
      </p>
    </div>
  );
}
