/**
 * Stands in for `next/link` in component tests: a plain link that navigates through the
 * stand-in router of `next-navigation.ts`, as a click on Next's own link would.
 */
import type { ComponentProps } from "react";

import { navigate } from "./next-navigation";

type Props = Omit<ComponentProps<"a">, "href"> & { href: string; scroll?: boolean };

export default function Link({ href, onClick, scroll: _scroll, ...props }: Props) {
  return (
    <a
      href={href}
      {...props}
      onClick={(event) => {
        onClick?.(event);
        if (event.defaultPrevented) return;
        event.preventDefault();
        navigate(href);
      }}
    />
  );
}
