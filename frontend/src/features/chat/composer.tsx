"use client";

import { ArrowUpIcon, SquareIcon } from "lucide-react";
import { type Ref, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useTexts } from "@/lib/i18n/client";

/**
 * The question box. Enter sends, Shift+Enter starts a new line. While an input method is
 * still composing a letter (Bangla keyboards such as Avro do), Enter belongs to it.
 * During an answer the next question can be typed, but the button stops the answer.
 */
export function Composer({
  busy,
  disabled = false,
  onAsk,
  onStop,
  id: givenId,
  inputRef,
}: {
  busy: boolean;
  /** Nothing can be sent, for example while a conversation is being opened. */
  disabled?: boolean;
  onAsk: (question: string) => void;
  onStop: () => void;
  /** The id of the text box, for a link that jumps to it. */
  id?: string;
  inputRef?: Ref<HTMLTextAreaElement>;
}) {
  const texts = useTexts().chat;
  const ownId = useId();
  const id = givenId ?? ownId;
  const [text, setText] = useState("");
  const question = text.trim();

  function send() {
    if (!question || busy || disabled) return;
    onAsk(question);
    setText("");
  }

  return (
    <form
      className="flex items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      <label htmlFor={id} className="sr-only">
        {texts.inputLabel}
      </label>
      <Textarea
        ref={inputRef}
        id={id}
        value={text}
        rows={1}
        placeholder={texts.placeholder}
        aria-describedby={`${id}-hint`}
        className="max-h-48 min-h-10 resize-none"
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
          event.preventDefault();
          send();
        }}
      />
      <span id={`${id}-hint`} className="sr-only">
        {texts.inputHint}
      </span>
      {busy ? (
        <Button
          type="button"
          size="icon-lg"
          aria-label={texts.stop}
          title={texts.stop}
          onClick={onStop}
        >
          <SquareIcon className="fill-current" />
        </Button>
      ) : (
        <Button
          type="submit"
          size="icon-lg"
          aria-label={texts.send}
          title={texts.send}
          disabled={!question || disabled}
        >
          <ArrowUpIcon />
        </Button>
      )}
    </form>
  );
}
