"use client";

import { useMutation } from "@tanstack/react-query";
import { ThumbsDownIcon, ThumbsUpIcon } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import { useTexts } from "@/lib/i18n/client";

import type { Rating } from "./chat-state";

const MAX_COMMENT = 2000; // FeedbackRequest.comment in the backend

/**
 * Thumbs up or down, then an optional comment. The vote shows at once and goes back if it
 * cannot be saved. Voting again replaces the earlier vote (and its comment) in the backend.
 */
export function Feedback({
  messageId,
  rating,
  onRated,
}: {
  messageId: string;
  rating: Rating | null;
  onRated: (rating: Rating | null) => void;
}) {
  const texts = useTexts().chat.feedback;
  const commentId = useId();
  const [commenting, setCommenting] = useState(false);
  const [comment, setComment] = useState("");
  const [thanked, setThanked] = useState(false);

  const save = useMutation({
    mutationFn: (vote: { rating: Rating; comment?: string }) =>
      unwrap(
        api.POST("/api/v1/messages/{message_id}/feedback", {
          params: { path: { message_id: messageId } },
          body: vote,
        }),
      ),
    onMutate: (vote) => {
      onRated(vote.rating);
      return { previous: rating };
    },
    onError: (_error, _vote, context) => {
      onRated(context?.previous ?? null);
      toast.error(texts.failed);
    },
    onSuccess: (_saved, vote) => {
      if (vote.comment !== undefined) {
        setCommenting(false);
        setComment("");
      }
      setThanked(vote.comment !== undefined);
    },
  });

  function vote(choice: Rating) {
    if (choice === rating || save.isPending) return;
    setThanked(false);
    save.mutate({ rating: choice });
  }

  return (
    <div className="space-y-2">
      <div role="group" aria-label={texts.label} className="flex items-center gap-1">
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={texts.up}
          title={texts.up}
          aria-pressed={rating === "up"}
          className="text-muted-foreground aria-pressed:text-foreground"
          onClick={() => vote("up")}
        >
          <ThumbsUpIcon className={rating === "up" ? "fill-current" : undefined} />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={texts.down}
          title={texts.down}
          aria-pressed={rating === "down"}
          className="text-muted-foreground aria-pressed:text-foreground"
          onClick={() => vote("down")}
        >
          <ThumbsDownIcon className={rating === "down" ? "fill-current" : undefined} />
        </Button>
        {rating && !commenting && !thanked && (
          <Button variant="link" size="sm" onClick={() => setCommenting(true)}>
            {texts.addComment}
          </Button>
        )}
        {thanked && (
          <p role="status" className="ml-2 text-xs text-muted-foreground">
            {texts.thanks}
          </p>
        )}
      </div>
      {rating && commenting && (
        <form
          className="flex max-w-md flex-col gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (comment.trim()) save.mutate({ rating, comment: comment.trim() });
          }}
        >
          <label htmlFor={commentId} className="text-xs text-muted-foreground">
            {texts.commentLabel}
          </label>
          <Textarea
            id={commentId}
            value={comment}
            maxLength={MAX_COMMENT}
            onChange={(event) => setComment(event.target.value)}
            className="min-h-16"
            autoFocus
          />
          <Button
            type="submit"
            size="sm"
            className="self-start"
            disabled={!comment.trim() || save.isPending}
          >
            {texts.send}
          </Button>
        </form>
      )}
    </div>
  );
}
