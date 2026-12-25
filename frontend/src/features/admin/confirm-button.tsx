"use client";

import { useMutation } from "@tanstack/react-query";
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
import { useTexts } from "@/lib/i18n/client";

import { ProblemText } from "./problem-text";

/** A button that asks before it acts. The question stays open until the backend has answered. */
export function ConfirmButton<T>({
  trigger,
  question,
  description,
  confirm,
  action,
  onDone,
  focusAfter,
}: {
  /** The button that asks. */
  trigger: React.ReactElement;
  question: string;
  description: string;
  confirm: string;
  action: () => Promise<T>;
  onDone: (result: T) => void;
  /** Gets the focus afterwards, because the button disappears. */
  focusAfter: RefObject<HTMLElement | null>;
}) {
  const texts = useTexts().admin;
  const [open, setOpen] = useState(false);
  const done = useRef(false);
  const act = useMutation({
    mutationFn: action,
    onSuccess: (result) => {
      done.current = true;
      setOpen(false);
      onDone(result);
    },
  });

  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (act.isPending) return;
        act.reset();
        setOpen(next);
      }}
    >
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent
        onCloseAutoFocus={(event) => {
          if (!done.current) return;
          event.preventDefault();
          focusAfter.current?.focus();
        }}
      >
        <AlertDialogTitle>{question}</AlertDialogTitle>
        <AlertDialogDescription>{description}</AlertDialogDescription>
        {act.isError && (
          <p role="alert" className="text-sm text-destructive">
            <ProblemText error={act.error} refused={texts.errors.generic} />
          </p>
        )}
        <div className="flex justify-end gap-2">
          <AlertDialogCancel asChild>
            <Button variant="outline" size="sm" disabled={act.isPending}>
              {texts.delete.cancel}
            </Button>
          </AlertDialogCancel>
          {/* Not AlertDialogAction: that closes before the backend has answered. */}
          <Button
            variant="destructive"
            size="sm"
            disabled={act.isPending}
            onClick={() => act.mutate()}
          >
            {confirm}
          </Button>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  );
}
