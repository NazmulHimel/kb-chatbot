"use client";

import { useMutation } from "@tanstack/react-query";
import { Trash2Icon } from "lucide-react";
import { type RefObject, useRef, useState } from "react";

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/problem";
import { useTexts } from "@/lib/i18n/client";

import { ProblemText } from "./problem-text";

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
  const texts = useTexts().admin;
  const [open, setOpen] = useState(false);
  const deleted = useRef(false);
  const remove = useMutation({
    mutationFn: async () => {
      try {
        await onDelete();
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 404)) throw error;
      }
    },
    onSuccess: () => {
      deleted.current = true;
      setOpen(false);
      onDeleted();
    },
  });

  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (remove.isPending) return;
        remove.reset();
        setOpen(next);
      }}
    >
      <AlertDialogTrigger asChild>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={texts.delete.label(name)}
          title={texts.delete.label(name)}
        >
          <Trash2Icon />
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent
        onCloseAutoFocus={(event) => {
          if (!deleted.current) return;
          event.preventDefault();
          focusAfter.current?.focus();
        }}
      >
        <AlertDialogTitle>{texts.delete.question(name)}</AlertDialogTitle>
        <AlertDialogDescription>{description}</AlertDialogDescription>
        {remove.isError && (
          <p role="alert" className="text-sm text-destructive">
            <ProblemText error={remove.error} refused={texts.errors.generic} />
          </p>
        )}
        <div className="flex justify-end gap-2">
          <AlertDialogCancel asChild>
            <Button variant="outline" size="sm" disabled={remove.isPending}>
              {texts.delete.cancel}
            </Button>
          </AlertDialogCancel>
          {/* Not AlertDialogAction: that closes before the backend has answered. */}
          <Button
            variant="destructive"
            size="sm"
            disabled={remove.isPending}
            onClick={() => remove.mutate()}
          >
            {texts.delete.confirm}
          </Button>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  );
}
