# ADR 0004: The bot learns from votes, but only after approval

- Status: accepted
- Date: 2026-12-25 (records decisions made from 2026-12-21 on)

## Context

The knowledge base should improve with use: an answer customers found helpful should help the next
one. But a thumbs-up does not prove that an answer is true, one person can vote many times, and a
learned answer is a copy that stays behind when its source changes. A wrong answer that is served
again and again is worse than none.

## Decision

- **No model is trained.** Learning means adding records: *verified answers* (question and answer)
  and *SQL examples* (question and query). They can be read, edited and removed.
- **What can be learned:** an answer from documents, if it cites its sources; from an answer with
  shop data only the query, because the numbers are right for one moment only. Questions with
  personal data are never learned.
- **A thumbs-up only creates a pending record.** Only approved ones are used. Retrieval and SQL
  generation read the status from the app database, not from the search index, so a leftover index
  entry is never served.
- **Two ways to approval:**
  - An admin approves it in the panel. The panel sends the version that was read, and if the text
    has changed since, the approval is refused (409).
  - Enough *different* users agree: up-votes minus down-votes reach
    `KBBOT_LEARNING__AUTO_APPROVE_THRESHOLD` (3). `0` switches this off.
- **Counting:** each user counts once, with their latest vote. The id of a record comes from its
  content, so votes from different conversations add up.
- **An admin has the last word.** Votes no longer change a record that an admin approved, rejected
  or edited.
- **SQL is checked and run** before an admin's approval counts, because the model takes the example
  as a query that works.
- **A learned answer follows its source.** If a passage it cites is changed or deleted, the answer
  leaves the index at once and returns to review as *outdated*. Passages whose text stays the same
  keep their id, so an edit elsewhere on the page does not matter.
- **Thumbs-down and "I don't know"** teach nothing by themselves. They feed the gap report, which
  shows admins what the knowledge base lacks.

## Consequences

- Every learned answer can be traced to a question, a source and an approval.
- The bot improves only as fast as somebody reviews, or enough people agree.
- **Three users acting together can approve a wrong answer.** For a public site, consider
  `KBBOT_LEARNING__AUTO_APPROVE_THRESHOLD=0`. Shop staff who know the answers can keep 3.
- Outdated answers are found through their citations. A change that makes an answer wrong without
  touching a cited passage, such as a new rule on another page, is not noticed.
- Approving needs the embedding model. Without it, approval answers 503 and changes nothing.
