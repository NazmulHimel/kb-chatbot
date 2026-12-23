"use client";

import { useMemo } from "react";

import { useLanguage } from "@/lib/i18n/client";

/** Numbers as the reader's language writes them. */
export function useFormat() {
  const language = useLanguage();
  return useMemo(() => {
    const whole = new Intl.NumberFormat(language);
    const percent = (digits: number) =>
      new Intl.NumberFormat(language, { style: "percent", maximumFractionDigits: digits });
    const [share, smallShare] = [percent(0), percent(1)];
    const seconds = (digits: number) =>
      new Intl.NumberFormat(language, {
        style: "unit",
        unit: "second",
        unitDisplay: "short",
        maximumFractionDigits: digits,
      });
    const [fine, coarse] = [seconds(2), seconds(1)];
    return {
      number: (value: number) => whole.format(value),
      share: (part: number, total: number) => {
        if (total === 0) return "–"; // nothing of nothing is not 0%
        const value = part / total;
        return (value < 0.01 ? smallShare : share).format(value); // 1 of 245 is not 0% either
      },
      seconds: (value: number) => (value < 1 ? fine : coarse).format(value),
    };
  }, [language]);
}
