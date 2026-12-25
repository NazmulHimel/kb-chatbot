"use client";

import { Trash2Icon } from "lucide-react";
import type { RefObject } from "react";

import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/problem";
import { useTexts } from "@/lib/i18n/client";

import { ConfirmButton } from "./confirm-button";

/** Deletes after a question. What is gone already (404) counts as deleted. */
export function DeleteButton({
  name,
  description,
  onDelete,
  onDeleted,
  focusAfter,
}: {
  name: string;
  description: string;
  onDelete: () => Promise<unknown>;
  onDeleted: () => void;
  /** Gets the focus afterwards, because this button disappears with its row. */
  focusAfter: RefObject<HTMLElement | null>;
}) {
  const texts = useTexts().admin.delete;
  return (
    <ConfirmButton
      trigger={
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={texts.label(name)}
          title={texts.label(name)}
        >
          <Trash2Icon />
        </Button>
      }
      question={texts.question(name)}
      description={description}
      confirm={texts.confirm}
      action={async () => {
        try {
          await onDelete();
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 404)) throw error;
        }
      }}
      onDone={onDeleted}
      focusAfter={focusAfter}
    />
  );
}
