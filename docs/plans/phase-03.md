# Phase 3 (Prompts 11–14) — Product and delivery: step-by-step plan

- Status: approved 2026-12-21, including document-only answers for widget visitors (design decision 4)
- Requirements: Prompts 11–14 in [`docs/DEVELOPMENT_PROMPTS.md`](../DEVELOPMENT_PROMPTS.md)
- Progress is tracked as checkboxes in [`docs/IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md).

## Context

Phases 1 and 2 are built on `feature/phase-02`: the whole backend works, with 1,112 tests. There is no user interface, no login, no Docker setup and no CI yet. Phase 3 adds them.

Decisions the user made (2026-12-21):
- **Node 24** instead of the installed 20.18.
- **Login before the admin panel.** The order is 11 → 13 (login and security) → 12 → 13 (evaluation) → 14. Step numbers keep the prompt's number, so 13.1–13.5 come before 12.1.

This PC only runs signed PowerShell scripts (`AllSigned`), so `.\tasks.ps1` may be refused in a normal terminal. The commands in this plan therefore call Python directly.

Carried over from Phase 2: one commit per sub-step, tests green each time, plans in `docs/plans/`, and "check the previous step first".

## What the user does, and when

| Before | Do this |
|---|---|
| 11.3 | In `backend`: `.\.venv\Scripts\python.exe -m alembic upgrade head` (`app.db` is at revision 0003, the code needs 0006), then `.\.venv\Scripts\python.exe scripts\load_hf_datasets.py --limit 2000`. Without it the chat has no FAQ documents. |
| 11.2 | Install Node 24 with nvm, which already manages Node on this PC: `nvm install 24`, then `nvm use 24`. `node --version` must show v24. `nvm use 20.18.0` goes back. |
| 13.1 | Choose an e-mail and password for the first admin (typed into a script, never stored in a file). |
| 12.6 | In `backend`, in PowerShell (still open after 12.6; without it nobody can log in on the real data, which is migrated to 0009): `.\.venv\Scripts\python.exe scripts\create_admin.py --email <your e-mail>` and type the password twice at the hidden prompt. |
| 14.1 | Start Docker Desktop (installed, not running). |
| 14.2 | Push the branch to GitHub. Claude never pushes. |

## Findings that shape Phase 3

1. **The API lacks things the chat page needs.** There is no list of conversations, the user's own rating is not returned, and a full source passage cannot be opened. → 11.1
2. **A stopped answer is lost.** If the browser disconnects, the question is saved but the text already shown is not. After a reload the question stands alone. → 11.1
3. **The rows of an SQL result are not stored**, only the query and the row count. A reopened conversation shows those two and says that the result is not kept.
4. **Anyone who can chat can query the whole shop.** Text-to-SQL filters by tenant, not by customer: a visitor could ask for the revenue or for somebody else's order. This is fine for shop staff, not for a public widget. → design decision 4
5. **"Never return personal data" is only a prompt rule.** The validator accepts `SELECT email FROM customers`. → 13.5
6. **Every endpoint is open**, including `/admin/*`, uploads and deletes, and `X-User-ID` can be anything. Do not put the server on the internet before 13.5.
7. **`security.rate_limit` and `security.max_question_chars` exist in the settings but nothing uses them.** The second duplicates `chat.max_question_chars`. → 13.5
8. **The newest tools do not all fit together** (checked in the npm registry on 2026-12-21). TypeScript must be below 6.1 for the lint rules and 5.x for `openapi-typescript`; the React and accessibility lint plugins do not support ESLint 10. → pins in 11.2

## Design decisions

1. **The browser only talks to Next.js.** A route handler, `src/app/api/v1/[...path]/route.ts`, forwards calls to FastAPI (`KBBOT_API_URL`, known only to the server).
   - No CORS in the browser, and login tokens stay in `httpOnly` cookies that page scripts cannot read.
   - One place attaches the identity: until 13.3 the tenant from the settings and a random user id from a cookie, afterwards the login token. Identity headers sent by the browser are dropped.
   - It must pass the answer on piece by piece; 11.3 tests this.
2. **Types come from the backend.** A script exports the OpenAPI schema to `backend/openapi.json`, and `openapi-typescript` generates the types. A backend test fails when the file is out of date. Zod checks the streamed events, because the generated types do not cover the stream.
3. **English and Bangla without a library.** Two typed dictionaries: a missing Bangla text is a type error. The choice is kept in a cookie, so the server already renders the right language. This changes only the interface; answers follow the language of the question.
4. **Widget visitors get document answers only.** A setting per widget key (`allow_shop_data`, off by default) turns shop data on for internal sites. Order status for a customer needs proof of who they are, which is not in Prompts 11–14 → backlog.
5. **Answers are untrusted text.** Markdown without raw HTML, links only to `http(s)`, no images: a manipulated document must not be able to run scripts or send data away through an image address.
6. **One backend process.** Locks, jobs, the scheduler and rate limits live in memory. Docker runs a single worker, and the README says so.

## Prompt 11 — Chat UI and widget

- **11.1 Backend for the chat page**
  - `GET /conversations?limit=&before=`: the caller's own conversations, newest first; an empty list without a user id.
  - `MessageOut.rating`: the caller's own vote.
  - `GET /chunks/{id}`: the whole passage with document title, heading path and uri. If the passage has changed since, it answers 404 and the page falls back to the stored snippet.
  - A stopped answer is saved with `error: "stopped"`. It teaches nothing and does not appear in the gap report.
  - `scripts/export_openapi.py`, and a test that `backend/openapi.json` is current.
  - Deleting a conversation is left out on purpose: learned answers use its messages to notice changed sources (10.4) → backlog.

  ✅ *Done, with these additions:*
  - **List:** `GET /conversations` returns `items` and `next`; send `next` as `before` for more. The last used conversation is on top.
  - **Stop:** a stopped answer is saved with `error: "stopped"` and without citations, because those come after the text. Nothing is saved if no text had appeared yet. When a reader leaves, the server cancels everything that request does, saving included, so the save is shielded from that (`finish_despite_disconnect` in `core/concurrency.py`). An answer that was complete is saved as complete, even if the reader leaves at that moment.
  - **Passage:** `GET /chunks/{id}` returns the Markdown text and the headings separately.
  - **Schema:** after changing the API run `.\.venv\Scripts\python.exe scripts\export_openapi.py`; a test fails until then.
  - **Tried live** (Groq, bge-m3, copy of the data): the connection was cut in the middle of an answer. The text was saved 21 ms later, and the conversation went on normally.
  - **Tests:** 16 new ones. Ten behaviours were broken on purpose; one was not noticed at first (swallowing the cancellation) and has a test now.
- **11.2 Frontend scaffold**
  - `frontend/` with Next.js 16 (App Router), TypeScript 5.9 strict, Tailwind 4, shadcn/ui, TanStack Query 5, Zod 4, ESLint 9, Prettier, Vitest 5 and Testing Library. Exact versions in `package-lock.json`, `engines: node >=24`.
  - Folders as in the prompt: `src/app`, `src/features/{chat,admin}`, `src/components/ui`, `src/lib`.
  - Settings checked with Zod at startup. The Bangla font is bundled, not loaded from Google at runtime.
  - `npm run check` = lint + format check + types + tests + build. Pre-commit hooks for the frontend.

  ✅ *Done, with these changes and additions:*
  - **Only this PC can open it:** `npm run dev` and `npm start` listen on 127.0.0.1. By default Next.js listens on the whole network, which would open the admin endpoints to it once 11.3 forwards calls. Docker (14.1) needs its own setting.
  - **Wrong settings stop the server** with a list of what is wrong; Next.js alone would keep running and answer with error 500.
  - **Language:** chosen by cookie, else by the browser's preference, else English. The switch comes in 11.5.
  - **Fonts:** English uses the system font, Bangla the bundled Noto Sans Bengali. Nothing is loaded from other servers.
  - **Turned off** although the template turns them on: `cacheComponents` (it prerenders pages, and all of ours depend on the visitor) and the features that write instructions for coding tools into the repository.
  - **ESLint 9** no longer gets updates, but three plugins of Next's lint setup do not support 10 yet. It only runs during development.
  - **shadcn/ui** now brings its own package `cn` instead of `clsx` and `tailwind-merge`. Package versions are exact.
  - **Stricter than the template:** array access may be undefined, a forgotten `await` and an incomplete `switch` are errors, and npm refuses an older Node.
  - **Checked:** production and development server, both languages, a missing Bangla text, outdated API types and Node 20 are all noticed.
  - Component folders appear with their first component (11.4, 12.2). The page itself is only a title so far.
- **11.3 Connection to the API**
  - The forwarding route from decision 1, for JSON, uploads and the answer stream; cancelling in the browser cancels the backend call.
  - `src/lib/sse.ts`: reads the POST stream with `fetch` and `ReadableStream`. A stream that ends without `done` or `error` counts as broken off.
  - Tests: events split at any byte (also inside a Bangla letter), several events in one piece, unknown events ignored, stop, errors as problem+json before the stream starts.

  ✅ *Done, with these changes and additions:*
  - **Files:** `src/app/api/v1/[...path]/route.ts` only connects Next.js to `src/lib/proxy.ts`, which can be tested without Next.js. The stream is split in two: `src/lib/sse.ts` reads any event stream, `src/lib/api/chat.ts` (`streamChat`) asks the question and checks the chat events. `src/lib/api/client.ts` holds the typed client for the JSON endpoints, `src/lib/api/problem.ts` the error type `ApiError` with the backend's code.
  - **Identity:** a random visitor id in the `httpOnly` cookie `kbbot_visitor` (one year), sent as `X-User-ID`; the tenant comes from `KBBOT_TENANT`. Only `Accept`, `Content-Type` and `X-Request-ID` are passed to the backend, so cookies, `Authorization` and identity headers from the browser stay behind. An id the proxy did not hand out is replaced. Limit until 13.3: on a first visit, two calls at the same moment get two different ids, and the last cookie wins.
  - **Back to the browser** go only status, body and safe headers (content type, cache control, `Retry-After`, `X-Request-ID`, ...), never the backend's cookies. Backend down: 502 problem+json `backend-unavailable`, with the cause in the server's log.
  - **Stream errors:** `ApiError` before the stream starts; `ChatStreamError` with `not-a-stream`, `invalid-event` (event does not match its schema) or `broken-off`; when the reader stops, the signal's `AbortError`, also if the stream had ended at that moment. Zod checks each event, and the build fails when its schema no longer matches the generated backend types.
  - **Not needed after all:** forcing `no-transform` against compression. Measured with `next start`: Next.js 16.5 compresses the stream with gzip but sends every event at once (400 ms apart in, 400 ms apart out). The backend's `no-cache` and `X-Accel-Buffering: no` pass through for proxies.
  - **Not needed either:** a check for `..` in the proxy alone. Next.js resolves `..` and `%2e%2e` before routing; the proxy refuses them anyway (404).
  - **Tried live** with the production build: (1) a fake backend sending an event every 400 ms: events arrive on time; a reader stopping after 3 events ends the backend's answer. (2) The real backend on a **copy** of the data, migrated to 0006 (Groq, bge-m3): health, a streamed chitchat answer, a follow-up, reopening with the cookie, 404 problem+json before the stream, another visitor gets 404. An answer stopped after 8 pieces was saved with `error: "stopped"`. A RAG question answered "I don't know", because the FAQ is not loaded yet.
  - **Tests:** 35 new (51 in all). 21 behaviours were broken on purpose and all were noticed; one line that was found to change nothing (skipping SSE comments) was removed.
- **11.4 Chat page**
  - Messages, input (Enter sends, Shift+Enter makes a new line), streaming, stop, retry, error messages.
  - `[1]`, `[1, 2]` and `[1][2]` become chips. A web page opens in a new tab; an upload shows its passage in a side panel.
  - Collapsible "SQL used" block with the result table and a note when rows were cut.
  - Thumbs up/down with an optional comment; the vote can be changed.

  ✅ *Done, with these changes and additions:*
  - **Files:** `src/app/chat/page.tsx` (and `/` redirects there); the rest in `src/features/chat/`. The answer's state is a reducer (`chat-state.ts`) that knows nothing of React, `use-chat.ts` runs the stream. New packages: `react-markdown`, `remark-gfm`, `sonner` (toasts); shadcn `textarea`, `sheet`, `skeleton`.
  - **Markdown (design decision 5):** raw HTML is dropped, links only go to `http(s)` and open in a new tab, images are not shown. Tables work (GFM). Code and the text of links never become chips.
  - **Chips:** `[n]` stays plain text until the `citations` event, which comes after the text; an index without a source stays text too. Under each answer is a list of its sources. A source without a passage (the shop data, whose snippet is the query) shows its snippet as plain text, not as Markdown.
  - **Input:** Enter does not send while an input method composes a letter (Bangla keyboards such as Avro). During an answer the next question can be typed, but not sent.
  - **Try again** only under the last answer. If the backend never received the question (refused before `meta`), it is replaced instead of shown twice; otherwise the page shows it twice, as the backend stores it.
  - **Votes** show at once and go back with a toast if they cannot be saved. The backend has no way to take a vote back, so a vote can be changed but not removed. Only finished answers can be rated, not stopped or failed ones.
  - **Not in 11.4, as planned:** reopening a conversation (and with it "rows not kept" in the SQL block) and what a screen reader announces while an answer grows: both 11.5.
  - **Example questions** are about topics the FAQ covers. The Bitext dataset has no returns topic, so "How can I return an item?" is answered with "I don't know", correctly.
  - **Tried in a real browser** (Edge, production build, real backend and Groq on a **copy** of the data with the FAQ loaded): desktop in English and phone width (390 px) in Bangla. Answer with chips, passage panel, vote and comment, SQL block with result, stop with "Try again", Bangla answer with `lang="bn"`. No errors in the browser console. Groq's free tier refused one question during the quick run (rate limit); the page showed the backend's message with "Try again".
  - **Tests:** 47 new (98 in all). 27 behaviours were broken on purpose; three were not noticed at first and have tests now, and one condition turned out to change nothing and was removed.
  - **Found on the way, fixed right after in its own commit:** `scripts/load_hf_datasets.py` failed on this PC. `datasets` wrote a file whose path had 263 characters, over the Windows limit of 260 (long paths are turned off here). Both loader scripts now stream the downloaded files without converting them; see `IMPLEMENTATION_PLAN.md`.
- **11.5 Conversations, language and access**
  - Sidebar with `/chat/[id]` links, a drawer on phones, loading skeletons, "new chat".
  - Language switch. Keyboard use, labels, visible focus; a screen reader hears the finished answer, not every word.

  ✅ *Done, with these changes and additions:*
  - **Files:** the chat moved into `src/app/chat/layout.tsx`, because a layout stays mounted while the address changes; `src/app/chat/page.tsx` and `src/app/chat/[id]/page.tsx` render nothing. New: `features/chat/conversation-list.tsx` (the list, and the helpers for chat addresses) and `components/language-switch.tsx`.
  - **Address:** the address decides which conversation is shown, so links, Back, Forward and a reload all work. A new chat gets its address (`/chat/<id>`) when the backend has saved the first question; the page swaps the address with `history.replaceState`, which Next.js follows, so the answer being written goes on. Opening another conversation or "New chat" stops a running answer.
  - **List:** newest first, 30 at a time with "Show older", the open one marked (`aria-current`). It is refreshed when a conversation starts and when an answer ends. A conversation without a title shows "Untitled conversation". On phones it is a drawer that closes when a conversation is chosen.
  - **Reopening:** the last 100 messages; a note says when there are older ones. Votes come back as given. A stopped answer shows its text with "Stopped before the end"; a failed one, or a question whose answer was never saved, shows "This answer was not completed". The SQL block shows the query and the row count, and says that the rows are not kept. A conversation that does not exist (or belongs to someone else) says so and accepts no question; another error offers "Try again".
  - **Try again** on a reopened question asks it again and shows it twice, as the backend stores it. Only a question the backend never received is replaced (the new `saved` flag, set by `meta`).
  - **Language switch:** English / বাংলা, each name in its own language. The choice goes into the `kbbot_language` cookie and the server renders the page again (`router.refresh`); the conversation and a running answer stay.
  - **Access:** a "Skip to the question box" link as the first tab stop. The answer is marked `aria-busy` while it grows; when it is complete, its text is put into a live region (in the answer's language), so a screen reader reads it once. Stopped answers and reopened ones are not read out. "New chat" puts the cursor in the question box; on phones it is an icon with a label for screen readers.
  - **Tests:** the component tests use a stand-in for Next's router and links (`frontend/tests/next-navigation.ts`, `next-link.tsx`) that follows `history.replaceState` like the real one. The fake backend now fails a request that was stopped, as `fetch` does. One test runs in React's strict mode, which mounts the page twice in development.
  - **Tried in a real browser** (Edge, production build, real backend and Groq on a **copy** of the data with the FAQ loaded): desktop in English and phone width in Bangla. Three questions in two conversations; the address changed after the first answer without reloading; the list updated; reopening, reload, Back and Forward; vote kept; SQL note; switching to Bangla kept the open conversation; skip link; unknown conversation; drawer on the phone and a Bangla answer read out with `lang="bn"`. The only console message is the expected 404 of the unknown conversation.
  - **Tests:** 33 new (131 in all). 30 behaviours were broken on purpose; three were not noticed at first (the fake `fetch` ignored stopped requests, and retrying a reopened question was not tested) and are covered now; one condition in `ask` could not change anything and was removed.
- **11.6 Widget**
  - `/widget`: a small version of the same chat (shared components, not a copy). `public/embed.js`: plain JavaScript without dependencies that adds the bubble and an iframe.
  - The visitor id is kept in the iframe's own storage, or only in memory where the browser blocks that.
  - Messages between page and iframe check the sender. A demo page with foreign styles shows that neither side changes the other's look.
  - Three to five browser tests with Playwright against the real app with a fake language model: ask, stop, vote, reopen, widget.

  ✅ *Done, with these changes and additions:*
  - **Shared, not copied:** the messages, question box, passage panel and screen-reader announcement moved from `ChatView` into `features/chat/chat-panel.tsx`. The chat page and the widget (`features/widget/widget-view.tsx`, page `src/app/widget/page.tsx`) both use it with `useChat`.
  - **`public/embed.js`:** plain JavaScript, about 130 lines. The button and the frame live in a shadow root of a `<kbbot-chat>` element whose position is set inline with `!important`, so page rules such as `* { … !important }` do not move or restyle it. The frame is created on the first click, kept when closed, full screen below 480 px. `data-lang="bn"` gives Bangla labels and a Bangla widget. A page that loads the script twice gets one button.
  - **Messages:** the widget says `kbbot:ready` once it listens; only then does the page send `kbbot:opened` (the cursor goes into the question box), and the widget's close button sends `kbbot:close`. Each side checks the other's window and origin. The widget learns the page's origin from its address (`?parent=`); it must be an exact origin.
  - **Visitor id:** the frame keeps its own id and its last conversation in its `localStorage` (browsers keep it apart per embedding site), or in memory where storage is blocked. It sends the id as `X-KBBOT-Widget-Visitor`; the forwarding route uses a valid one instead of the cookie and sets no cookie. Until widget keys (13.4) this says no more than the cookie did. A remembered conversation that is gone is forgotten.
  - **Not yet, as planned:** which sites may embed the widget (`frame-ancestors`) and "documents only" for widget visitors both come with widget keys in 13.4. Until then the widget, like the rest, only runs on this PC. When shop data is turned off for the widget, its example question about delivered orders has to change.
  - **Browser tests** (`frontend/e2e/chat.spec.ts`, `npm run e2e`): ask with source panel; stop and reload; vote, comment and reopen from the list; the widget on another site (`localhost` against `127.0.0.1`) with the demo page's loud styles: neither side changes the other's look, the cursor lands in the box, close returns focus to the button, and a reload brings the conversation back. Playwright starts `backend/tests/e2e_server.py`: the real API on fresh databases in the temp folder, hash embeddings, no reranker, a scripted model, and a two-entry FAQ. No network, no model download. Edge on Windows, Playwright's Chromium elsewhere.
  - **Found by the browser tests:** sending `kbbot:opened` on the frame's `load` event was too early, because the chat may not listen yet; hence the `ready` message.
  - **Tried in a real browser** (Edge, production build, real backend and Groq on a **copy** of the data): the demo page from a separate local server, desktop in English and phone width in Bangla. Answer with source panel in the widget, close and focus back to the button, the conversation back after a reload, no site cookie for the widget visitor, `lang="bn"` in the frame, no console errors. Phone emulation with a pixel ratio of 2 halves a cross-site iframe in headless Edge (the frame itself is full screen; measured: same-site frames and ratio 1 are fine), so the phone screenshot uses ratio 1.
  - **Tests:** 42 new unit tests (173 in all) and 4 browser tests, which passed three runs in a row. 29 behaviours were broken on purpose; one was not noticed at first (an `embed.js` test installed its spy too late) and is covered now; one condition in the proxy and one in the origin check turned out to change nothing and were removed.

## Prompt 13, part 1 — Login and security

- **13.1 Users**
  - `User` (tenant, e-mail, role `admin` or `user`, active), `users` and `refresh_tokens` tables (migration 0007), argon2 hashing behind a port.
  - `scripts/create_admin.py` creates the tenant and its first admin. Production needs it, because only development creates the `demo` tenant by itself.

  ✅ *Done, with these changes and additions:*
  - **One e-mail, one login, across all tenants.** The `users` table has a unique index on the e-mail address alone, so a login form needs only e-mail and password: the address tells which tenant it belongs to. The repository's `get_by_email` is therefore the one lookup without a tenant filter. Addresses are stored trimmed and in lower case.
  - **Passwords:** 12 to 128 characters, not only spaces, and no rules about digits or symbols (NIST SP 800-63B). Bangla pass phrases work.
  - **argon2id** through `PasswordHasherPort` (`infrastructure/security/argon2_hasher.py`, argon2-cffi 25.1, new dependency): argon2-cffi's defaults, the RFC 9106 low-memory profile (64 MiB, 3 passes). Hashing and checking run in worker threads, at most two at a time, so a burst of logins in 13.2 cannot use up the memory or block the event loop. A damaged or foreign hash never matches; `needs_rehash` reports hashes made with weaker settings, for 13.2 to renew at login.
  - **`refresh_tokens`** exists from migration 0007 but is used from 13.2: a hash of the token (unique), `family_id` for one login, `used_at` and `revoked_at`, deleted with its user. Revision 0007 is the new head.
  - **Use cases** `CreateUser` and `SetPassword` (`application/users/manage_users.py`). The e-mail is checked before the slow hash, and the unique index checks it again, so two scripts at once cannot both create it. In 13.2 a new password must also end the user's open logins.
  - **`scripts/create_admin.py --email …`:** asks for the password twice at a hidden prompt, three tries; it cannot be given as an argument, so it is neither in the shell history nor in a file. Says before asking when the address already has a login (or, with `--reset-password`, has none). Creates the tenant if needed (`--tenant`, `--tenant-name`; default `demo`, "Demo shop"). `--role user` makes a chat user; `--reset-password` replaces a forgotten password, until there is user management. Run it in PowerShell or cmd: Git Bash's terminal cannot hide what is typed.
  - **Not yet, as planned:** nothing reads the users table yet; every endpoint stays open until 13.2.
  - **Tried for real** on a **copy** of the data: refused before the migration, 0006 → 0007, an admin created, the same address refused without asking for a password, a new password after one too short, a chat user for a new tenant `acme`. The stored hashes are argon2id with 64 MiB and 3 passes; the 27 FAQ documents are untouched.
  - **Tests:** 40 new (1174 in all), including the script against a real migrated database and real argon2. 40 behaviours were broken on purpose; the tests noticed every one.
- **13.2 Tokens and roles in the backend**
  - `POST /auth/login`, `/auth/refresh`, `/auth/logout`, `GET /auth/me`. Access token 15 minutes, refresh token 14 days, replaced at every use and stored only as a hash. If an old one is used again, that whole login is ended.
  - `api/deps.py`: tenant and user come from the token. `X-Tenant-ID` and `X-User-ID` are no longer read, also not for the logs.
  - `/admin/*`, sources, documents and jobs need `admin`; chat, conversations and feedback need `user`.
  - One test goes through **every** route and expects 401 without a token and 403 with the wrong role, except for a short list of public ones. A new endpoint can then not be left open by accident.
  - A wrong password and an unknown e-mail look and take the same; repeated failures are slowed down.

  ✅ *Done, with these changes and additions:*
  - **Routes** `POST /auth/login`, `/auth/refresh`, `/auth/logout` and `GET /auth/me` (`api/v1/routers/auth.py`). Login and refresh return both tokens with their expiry times and the user; logout always answers 204.
  - **Access token:** a JWT signed with HS256 (PyJWT 2.15, new dependency) that carries user, tenant and role. Only HS256 is accepted, and issuer, type and every claim are required; expiry is checked against the app's clock. A request needs no database lookup, so a deactivated user keeps access until the token expires (15 minutes); the next refresh refuses them. The secret is `KBBOT_AUTH__SECRET_KEY` (at least 32 bytes). Without one, each start makes a random secret and logs a warning: access tokens then end with the process, but stored refresh tokens still work. Production refuses a missing secret from 13.5.
  - **Refresh token:** 256 random bits, stored as a SHA-256 hash, 14 days, used once. "Used once" is a single atomic database step, so of two requests with the same token only one gets a new pair. A token that comes back after use means someone copied it: the whole login ends and `auth.refresh_reused` is logged as a warning. A logged-out token is simply refused, without that warning, so the warning stays meaningful. A new password (`create_admin.py --reset-password`) ends all of the user's logins. Login removes expired tokens.
  - **Same answer, same time:** an unknown address is checked against a stand-in argon2 hash, and a deactivated user gets the same 401 as a wrong password. A hash made with weaker settings is renewed at login.
  - **Slowing down:** 5 wrong passwords per address are free, then each try waits 1 s, 2 s, 4 s … up to 15 minutes (429 with `Retry-After`), even with the right password. Unknown addresses count too. In memory, at most 10,000 addresses (design decision 6). Counted per address, not per client address: behind the Next.js forwarding route every request comes from the same place; per-client limits come with 13.5.
  - **Roles:** `api/v1/router.py` puts every router in one of three groups: public (health, auth), any login (chat, conversations, passages, feedback), admin (sources, documents, jobs, `/admin/*`). `api/deps.py` reads the caller only from the token and puts tenant and user into every log line of the request.
  - **The test over every route** (`tests/integration/test_route_protection.py`) reads all routes from the OpenAPI schema and checks that every router module is included and none is hidden from the schema. Each route must answer 401 without a token or with a bad one, admin routes 403 to users, and user routes must let users and admins in. Only the four public routes are exempt, by name.
  - **Every caller now has an owner id:** anonymous conversations that anyone could open no longer arise. API tests sign in with tokens made by `tests.helpers.bearer`; a user and tenant need not exist for that.
  - **Frontend:** the generated API types follow the new schema. The browser tests are marked `fixme` until the chat page logs in (13.3) and the widget gets visitor tokens (13.4). Until then the chat page and the widget get 401 from the backend.
  - **Tried for real** on a **copy** of the data, with the real backend and Groq. No token, a bad token, or only `X-Tenant-ID`/`X-User-ID`: 401. Wrong password and unknown address: the same 401. Admin and user logins work; a user gets 403 on sources and the gap report. A user can chat, see their conversation and vote, and another user gets 404 for it. A refresh works once; the old token again ends the login, the new token included. Logout ends the login. After 5 wrong passwords the right one gets 429 with `Retry-After: 1`. Log lines name tenant and user and contain no token or password.
  - **Tests:** 177 new (1351 in all). 50 behaviours were broken on purpose. Six were not caught at first (one because the sabotage no longer matched the reformatted code); four of them are covered now. One check (a used token) turned out to change nothing next to the atomic "used once" step and was removed. One is a deliberate double safety: a user route stays closed outside its group, because it reads the tenant from the token anyway.
- **13.3 Login in the frontend**
  - `/login`, logout, tokens in `httpOnly` cookies, one shared refresh when several calls find an expired token. `/chat` needs a login, `/admin` the admin role.
  - Changing requests check their origin (CSRF).
  - Conversations from before the login belong to random ids and do not appear afterwards.

  ✅ *Done, with these changes and additions:*
  - **Tokens stay on the server.** `POST /api/auth/login`, `/api/auth/logout` and `GET /api/auth/refresh` (route handlers; the logic is in `src/lib/auth/routes.ts`) call the backend and keep the pair in two `httpOnly`, `SameSite=Lax` cookies, `kbbot_access` and `kbbot_refresh`. The page only learns the user. The forwarding route adds `Authorization: Bearer …` and refuses `/api/v1/auth/login|refresh|logout`, whose answers hold tokens. It no longer sends `X-Tenant-ID`/`X-User-ID`; `KBBOT_TENANT` and the visitor cookie are gone, the tenant comes from the login.
  - **Expiry without decoding the token:** the access cookie expires 30 seconds before its token, so a request without one is renewed first with the refresh cookie. If the backend refuses an access token anyway (restarted with a new secret, user deactivated), the forwarding route drops that cookie, and the next request renews the login or ends it.
  - **One shared refresh** (`src/lib/auth/shared-refresh.ts`): the backend takes each refresh token once and treats a second use as theft, which would end the login. Calls that arrive together share one refresh, and calls with the old token that arrive within a minute get the same pair. A refusal is kept too; a backend that cannot be reached is not. At most 10,000 tokens, never dropping one still running. Kept on the global object, because Next.js bundles route handlers and pages separately (design decision 6: one process).
  - **Pages:** `/chat` and `/chat/<id>` ask the backend (`/auth/me`) who the access cookie belongs to, once per request. Without a valid access token but with a refresh cookie they go through `/api/auth/refresh?next=…`, because a page cannot set cookies while it renders; otherwise to `/login?next=…`. `next` must be a page of this site (not `/login`, not `/api/…`). `/login` sends someone still logged in straight on. `/admin` is a placeholder for step 12 that tells a chat user it needs an admin login. A backend that cannot be reached shows an error page with "Try again"; the refresh route then answers 502 instead of sending the visitor round in circles.
  - **A lost login in the page:** every API call reports a 401, and the chat page then loads the login page once, which comes back afterwards. The header says who is logged in and has "Log out" (an icon on phones). Login and logout load the whole next page, so nothing of the previous login stays in memory.
  - **Login form:** e-mail and password with the browser's password manager in mind (`username`, `current-password`). Wrong e-mail and wrong password give the same message; after too many tries it says how long to wait (from `Retry-After`). English and Bangla.
  - **CSRF:** changing requests to the forwarding route and the login routes are refused (403 `cross-site-request`) when `Sec-Fetch-Site` says another site, or, in browsers without it, when `Origin` names another host than the request's: the rules of Go's `CrossOriginProtection`. A request with neither header does not come from a browser page. `SameSite=Lax` is the second lock.
  - **Browser tests:** `backend/tests/e2e_server.py` creates the chat user `e2e@example.com`; the tests log in through the form. A new test: the login page for a conversation address, a wrong password, back to the address, cookies not readable by scripts, `/admin` refused to a chat user, logout. The widget test stays `fixme` until 13.4.
  - **Tried for real** on a **copy** of the data, migrated to 0007, with two test logins, the real backend with Groq and the production build in Edge. `/` without a login goes to the login page; wrong password; the user logs in and gets an answer with a source; both cookies `httpOnly`, the access cookie for 869 seconds, the refresh cookie for 14 days. Without the access cookie a reload renews the login, and three calls at once share one refresh (2 refreshes in the backend's log for the two cases, no `auth.refresh_reused`). `/api/v1/auth/refresh` through the proxy: 404. A chat user on `/admin` is refused; logout removes the cookies. The admin logs in on a phone in Bangla, lands on `/admin`, chats in Bangla, and cannot open the user's conversation. Logins and changing calls sent with another site's `Origin` or `Sec-Fetch-Site: cross-site`: 403. No password or token in the backend's log. With the backend stopped: the chat page shows the error page, the login page still works, the refresh route answers 502.
  - **Tests:** 93 new unit and component tests (266 in all) and 4 browser tests, which passed three runs in a row. 63 behaviours were broken on purpose; one (a 422 from the login counts as a wrong login) was not noticed at first and has a test now.
- **13.4 Widget keys**
  - Table `widget_keys` (migration 0008): public key, allowed domains, `allow_shop_data`, active. Admin endpoints to create and disable them.
  - `embed.js` sends the key; the backend gives the visitor a short-lived token for that tenant. The `/widget` page tells the browser which sites may embed it (`frame-ancestors`).
  - Limit, to be stated in the README: this stops other **websites**. A script outside a browser can still use the public key; only rate limits slow it down.

  ✅ *Done, with these changes and additions:*
  - **Keys:** table `widget_keys` (migration 0008) with name, public key (`wk_` and 24 random characters, unique), allowed sites, `allow_shop_data` (off by default) and `active`. `GET/POST /api/v1/admin/widget-keys` and `PATCH /api/v1/admin/widget-keys/{id}` (admins; `active: false` turns a key off). A site is a scheme, host and port, stored as browsers send it (`HTTPS://Shop.Example:443/` → `https://shop.example`); paths, wildcards, user names and other schemes are refused with 422. Up to 20 sites per key. Keys of another tenant are a plain 404. Creating keys in the admin panel comes with 12.6.
  - **Visitor token:** `POST /api/v1/widget/sessions` with the key, the embedding page's site and the visitor's random id (a UUID kept in the frame's storage) gives a token for 30 minutes (`KBBOT_AUTH__WIDGET_TOKEN_MINUTES`) if the key is on and allows the site: 404 for an unknown or turned-off key, 403 (logged as `widget.origin_refused`) for another site. The token names the tenant, the user `visitor:<id>` with the user role, the key and whether shop data is allowed. Visitors can chat and see their own conversations, nothing else: no admin route, and `/auth/me` answers 401 (they have no login). Tokens already given out stay valid until they expire when a key is turned off.
  - **Documents only (design decision 4):** for a visitor without shop data, a question the router sends to SQL or hybrid is answered from the documents; the message keeps the route it wanted (`route_wanted` in its metadata). Logged-in users are not affected.
  - **The real lock is the browser's:** `src/proxy.ts` (Next.js's proxy, formerly middleware) asks the backend for the key's sites (`GET /api/v1/widget/keys/{key}`, public) before the `/widget` page and sends `Content-Security-Policy: frame-ancestors <sites>`. No key, a wrong one, a turned-off one or a backend that does not answer within 3 seconds give `frame-ancestors 'none'`. Sites from the backend are checked again, so nothing can add sources to the policy. A site that copies the key gets an empty frame. Such a frame never shows "not available": the browser does not show it at all.
  - **Widget:** `embed.js` reads `data-key` and passes it to the frame (a missing one gives a warning in the console). The frame starts a visitor session first ("Starting the chat…"), keeps the token in memory only, renews it a minute before it ends, and asks for a new one after a 401. It sends it as `X-KBBOT-Widget-Token`; the forwarding route then uses that token and neither reads nor sets cookies, so a widget on the chat's own site never acts with the login of whoever is logged in there. `X-KBBOT-Widget-Visitor` is gone. A key the site may not use shows "This chat is not available on this site."; a server error shows "Try again". Without shop data the example questions are the documents-only ones (refund instead of delivered orders). Opened on its own, the widget asks for its own site, which a key can allow. English and Bangla.
  - **Browser tests:** `backend/tests/e2e_server.py` creates the key `wk_e2e_demo_widget_key` for `http://localhost:3299`. The widget test runs again with it, and two new ones check that another site (`localhost:3298`) gets no chat and that `/widget` without a valid key may not be framed by any site.
  - **Limit:** this stops other **websites**. A script outside a browser can still ask for visitor tokens with the public key; only rate limits (13.5) slow it down. With a documents-only key such a script still gets no shop data.
  - **Tried for real** on a **copy** of the data, migrated to 0008, with a test admin, the real backend with Groq and the production build in Edge. The admin creates a documents-only key for a shop site and a key with shop data for a staff page through the API; a wildcard site is refused with 422. On the shop site the frame opens with the cursor in the question box, the policy names only that site, and the examples are the documents-only ones. A question gets an answer with a source; "How many orders were delivered last month?" gets "I don't know" from the documents, stored with `route_wanted: sql`; the same question on the staff page is answered with SQL. A Bangla question is answered. The frame's storage holds the visitor id and the conversation, no token; no cookie is set; a reload shows the same conversation. On a third site with the copied key Edge shows an empty, blocked frame. Asked by hand: a session for another site 403 (logged as `widget.origin_refused`), an unknown key 404, the token lasts 30 minutes, an admin route with it 403, `/auth/me` 401. After the admin turns the key off: no session, `frame-ancestors 'none'`, the shop site shows no chat. No token or password in the log. The first question waited 90 seconds while the embedding model loaded, and Groq's free tier refused one question in a quick burst (the widget showed its rate-limit message); with pauses everything passed.
  - **Tests:** 107 new backend tests (1458 in all), 45 new frontend tests (311 in all) and 2 new browser tests; with the widget test running again there are 7, which passed three runs in a row. 71 behaviours were broken on purpose, backend and frontend; all were caught the first time, the two in `src/proxy.ts` by the browser tests.
- **13.5 Hardening**
  - Rate limits per user, visitor and tenant with slowapi, without its buffering middleware, which would hold back the stream. Login and chat get their own limits, and so do visitor sessions (`POST /widget/sessions`, per key and address).
  - Limit on the size of requests, security headers on both servers, CORS closed by default.
  - Production refuses to start with a missing or short token secret, a missing LLM key, debug on, or CORS open to everyone; the API docs are off there.
  - **Personal columns are enforced in SQL:** the validator replaces each table by a selection of its harmless columns, so `email` does not exist for the model's query, whatever it writes.
  - Remove or use the two dead settings from finding 7.

  ✅ *Done, with these changes and additions:*
  - **Rate limits with `limits`, not slowapi.** The plan's risk table allowed this: slowapi is little maintained and is a thin layer over `limits` (5.8, new dependency). Using `limits` directly needs no middleware, so nothing can hold the stream back. Moving windows in memory (design decision 6): they start again when the backend restarts. A refusal is 429 `rate-limited` with `Retry-After` (seconds until the oldest counted call leaves the window), and the chat page and the login form already show both.
  - **Six limits** (`KBBOT_SECURITY__*`, any `limits` text such as `20/minute` or `5 per 30 seconds`; a wrong one stops the start): every call with a token, per user or widget visitor (`RATE_LIMIT`, 120/minute); questions per user or visitor (`CHAT_RATE_LIMIT`, 20/minute) and per tenant (`TENANT_CHAT_RATE_LIMIT`, 200/minute); logins per client address (`LOGIN_RATE_LIMIT`, 10/minute), on top of the slow-down after wrong passwords from 13.2; visitor tokens per key and client address (`WIDGET_SESSION_RATE_LIMIT`, 10/minute) and per key (`WIDGET_KEY_RATE_LIMIT`, 600/minute), which also slows down a script that copied a public key. Calls without a token (health, the widget key lookup) are not counted.
  - **The client address** is the one uvicorn reports. Behind the Next.js server that is `X-Forwarded-For`, which the forwarding route and the login route now pass on (only a list of addresses, at most 512 characters); uvicorn believes it only from 127.0.0.1. **Limit:** Next.js keeps an `X-Forwarded-For` the browser sent itself, so a script can choose its address for the login and visitor-token limits. In production a reverse proxy in front of Next.js must replace the header with the real address (14.1, and the README). The per-user and per-tenant limits do not depend on it.
  - **Request sizes:** the backend refuses bodies over `KBBOT_SECURITY__MAX_BODY_KB` (1024) with 413 `payload-too-large`, also when they come without `Content-Length` (the forwarding route streams them): it counts while the app reads and replaces the app's answer once the limit is passed. Uploads may be `KBBOT_INGESTION__MAX_UPLOAD_MB` plus 1 MiB for the form.
  - **Headers on the backend:** every answer gets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cross-Origin-Resource-Policy: same-origin`, `Cache-Control: no-store` and `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, unless a route sets its own (the stream keeps `no-cache`). `/docs` gets no policy, because it loads its scripts from a CDN. Both are pure ASGI middleware, like the request id: streams pass piece by piece.
  - **Headers on the frontend:** `src/proxy.ts` now runs before every page (not the API routes, Next's files, `embed.js` or the demo page, nor `next/link` prefetches) and sends a policy with a new nonce for each page view, following Next's guide: scripts only from this site and with the nonce (`'strict-dynamic'`), `'unsafe-eval'` only on the development server, styles inline allowed (a style nonce would turn that off, and components set inline styles), `connect-src 'self'`, no plugins, forms and `<base>` only to this site. Next reads the nonce from the request's copy and puts it on its own scripts. Frames: `frame-ancestors 'none'` and `X-Frame-Options: DENY`, except the widget page, which keeps the sites of its key (13.4) without `X-Frame-Options`. `next.config.ts` adds `nosniff`, `Referrer-Policy: strict-origin-when-cross-origin` and a `Permissions-Policy` that turns off camera, microphone, location, payment, USB and topics to every answer. Zod tried `new Function` once to see if it may compile its parsers; the browser reported that as a violation although Zod catches it, so `src/instrumentation-client.ts` turns the try off (`jitless`, same results). HSTS belongs to the TLS proxy (14.1): neither server knows whether it is reached over HTTPS.
  - **CORS is closed by default** (`KBBOT_APP__CORS_ORIGINS=[]`): the browser only talks to Next.js. The middleware is added only when sites are named.
  - **Production refuses to start** (`KBBOT_APP__ENV=production`) with a missing or short token secret (under 32 characters), Groq without an API key, debug on, or `*` in the CORS sites. It names every problem at once, never a value. `/docs`, `/redoc` and `/openapi.json` are off there.
  - **Personal columns cannot be read (finding 5):** the validator replaces each table with a selection of its readable columns, `(SELECT "id", "tenant_id", "city", ... FROM customers WHERE tenant_id = :tenant_id) AS customers`. The schema catalog decides what is personal, as for the table cards (e-mail, phone, address, tracking number, names in people tables …), so `SELECT email`, `WHERE phone …` or `SELECT *` cannot reach those columns whatever the model writes: SQLite answers `no such column`, the repair step tries again, and the prompt names the columns that do not exist. The same applies to queries checked before they become examples. All 20 shipped examples still run.
  - **Dead settings (finding 7):** `security.max_question_chars` is gone (`chat.max_question_chars` is the one in use; a leftover line in `.env` is ignored). `security.rate_limit` is the per-caller limit.
  - **Tried for real** on a **copy** of the data (revision 0008) with a test admin, the real backend with Groq (the chat limit set to 2/minute for the run), the production build and the development server in Edge. The login page has a policy with a new nonce, which all 16 of its scripts carry, and `X-Frame-Options: DENY`, `nosniff`, the referrer and permissions policies, no `X-Powered-By`. The admin logs in with the form and gets an SQL answer; the third question within a few seconds shows "Too many questions at once. Please wait a moment and try again." (the first try of this check passed the limit only because the first question waited 75 seconds for the embedding model, longer than the window). Asked how many customers use gmail, the model itself declined ("Cannot query customers.email as it is prohibited personal data"); run against the copy's shop directly, the same query fails with `no such column: email`, `SELECT name, phone` with `no such column: name`, and `SELECT *` on customers gives `id, tenant_id, city, created_at`. The widget on a shop site gets `frame-ancestors <shop>` with a nonce and no `X-Frame-Options`, and answers. No policy violation on the chat page, in the widget or on the development server (whose policy adds `'unsafe-eval'`, as it should). A 1.1 MB question through the forwarding route: 413 `payload-too-large`. The backend's answers carry its headers, `/docs` loads in development, CORS for another site: none. Twelve logins with unknown addresses: nine 401 (the admin's login was the tenth), then 429 with `Retry-After: 51`; the form then says "Too many wrong attempts. Please try again in 50 seconds." even for the right password. Production without a secret and with debug on refuses to start and names both; with a secret it starts and `/docs`, `/redoc` and `/openapi.json` are 404. No password, token or API key in any log.
  - **Tests:** 42 more backend tests (1500 in all), among them `test_hardening.py` with the real app (every limit, 413 with and without `Content-Length`, headers, CORS, production) and queries on a real two-tenant shop that name personal columns; the validator tests now give each table its columns. 37 more frontend tests (348 in all) and one new browser test: the login page's policy and nonce, no violations while logging in and asking, a new nonce for the next page (8 browser tests, which passed three runs in a row). 63 behaviours were broken on purpose; 62 were caught. The other (API docs left on in production) changes nothing, because FastAPI shows no docs without the OpenAPI address, which the test checks too.

## Prompt 12 — Admin panel

- **12.1 Backend for the panel**
  - `GET /admin/conversations` (search text, route, answered, rating, period) and `GET /admin/conversations/{id}` with passages, SQL, timings and token use.
  - `GET /admin/stats?days=`: votes, route mix, average and p95 time per step. New index on messages by tenant and time (migration 0009), measured with 100,000 messages as in 10.3.

  ✅ *Done, with these changes and additions:*
  - **`outcome` instead of `answered`.** "Not answered" would mix four things, so the filter and the statistics share one list: `answered`, `unknown` ("I don't know", as in the gap report), `refused` (guardrails), `stopped` (by the reader) and `failed`. `Message.outcome` decides it in Python, `infrastructure/db/insights.py` in SQL; a test compares both.
  - **`GET /admin/conversations`** (`q`, `route`, `outcome`, `rating`, `since`, `until`, `limit`, `before`): conversations of all users, most recently used first, each with its number of questions, "I don't know" answers and votes. `route`, `outcome` and `rating` must fit the same answer; with a period, one from that period. `since` and `until` need a time zone, `until` is not included. Upper and lower case are the same for English letters only; Bangla letters with a dot (ড়, ঢ়, য়) are found in both spellings.
  - **`GET /admin/conversations/{id}`:** each answer with route and reason, the rewritten question, SQL, timings, tokens, model, votes with comments, and every passage the model was given with its number and whether it was cited. Passages are read as they are now; one that has changed or is gone has no text, but a cited one keeps its title.
  - **Personal data:** what the customer wrote (questions, titles, comments, the query made from a question) is shown with e-mail addresses, phone and card numbers masked, as in the logs and the gap report. Answers and passages are not masked: the shop's own contact details belong there.
  - **`GET /admin/stats?days=`** (1-90, default 7): questions, conversations, outcomes, votes given in the period, route mix, tokens, and per step the count, average and p95 (nearest rank). Step times cover complete answers only. SQLite does the counting.
  - **Migration 0009 changes two indexes.** The planned one, `(tenant_id, created_at)`, made things worse alone: SQLite also chose it to read one conversation, so each chat question would have read all messages of the tenant, and a search within a period became quadratic. The index by conversation therefore gets the time too. A test checks the query plans.
  - **Measured** with 100,000 messages (90,000 of one tenant), before and after 0009: statistics of 7 days 578 → 232 ms, gap questions of 7 days 164 → 48 ms, search within a period 202-223 → 48-66 ms, history of a conversation 3 ms both times. Statistics of 90 days take 3 s with or without it, the list 48 ms, a search without a match up to 0.4 s. The event loop was never held up for more than 16 ms.
  - **Tried for real** on a **copy** of the data, migrated from 0008 to 0009, with the real backend and Groq: four questions (documents, shop data, unknown, Bangla) and a vote; the search by text (also Bangla), route, outcome and rating, the debug view and the statistics show them correctly, a chat user gets 403, the phone number in a question is masked. No password, token or phone number in the log.
  - **Seen there, not part of this step:** "How can I cancel my order?" got "I don't know" although the passage "Cancel order" was found first; the same question in Bangla was answered. Something for the evaluation (13.6). And the first question after a start waits for the embedding model (77 s), which dominates p95 on a day with few questions.
  - **Tests:** 50 more backend tests (1550 in all). 32 behaviours were broken on purpose: 29 were caught at once, the other three after adding tests for them.
- **12.2 Frame and sources:** navigation, upload by drag and drop, add URL, job status that updates while a job runs, "Resync now", delete a source (the endpoint from the check before this phase).

  ✅ *Done, with these additions:*
  - **Frame:** `app/admin/layout.tsx` with navigation (one entry per finished page), language, logout and the way to the chat; the chat links back for admins. `/admin` opens the first page. Other users still read that this needs an admin login.
  - **First data from the server:** the page calls the backend directly with the visitor's login (`lib/api/server.ts`) and arrives with its lists. If that fails, the browser asks again and shows what is wrong.
  - **Live status:** while a job is waiting or running, the browser looks at the jobs every 3 s and the sources every 6 s (30 calls a minute; `.env` on this PC allows 60), and not at all afterwards. A job that ends refreshes the sources at once.
  - **Uploads** go one after the other. After a 429 the page waits as long as the backend says, up to five times. A refused file or address shows the backend's own reason (English) after a text in the reader's language.
  - **Delete** asks first; what is gone already counts as deleted. The documents of a source can be shown; those of a dataset can be deleted one by one (Prompt 12 asks for deleting documents), a file or web page is deleted as a source.
  - **Times** are in the reader's time zone, so only the browser writes them.
  - **A bug only the live run showed:** the page imported a number from a `"use client"` file. A server component gets a reference instead, so loading the jobs on the server failed with 422, unnoticed because the browser asked again. Shared constants are in `features/admin/limits.ts`; a browser test checks that a loaded page asks for nothing.
  - **Tried for real** on a **copy** of the data with a test admin, bge-m3 and Groq, in Edge: a file with a Bangla name and a public web page were read (54 s, mostly loading the embedding model) and shown as ready without a reload, an `.exe` and a private address were refused, the resync found the page unchanged, the chat answered from the new file, and the page was deleted. On a phone-sized screen in Bangla nothing sticks out.
  - **Tests:** 21 more frontend tests (369) and one more browser test (9). 38 behaviours were broken on purpose: 36 were caught at once, the other two after improving the tests.
- **12.3 Knowledge review:** pending answers and SQL examples, approve, reject, edit. Sends `updated_at`; if the text changed meanwhile (409) it shows the new text instead of approving. `outdated` answers are marked, and a failing query shows the database's message.

  ✅ *Done, with these additions:*
  - **Page `/admin/knowledge`:** one tab for answers and one for SQL examples, each with the number waiting; a filter by status, 20 items a page. The first page of both comes with the page from the server.
  - **Reject and edit check the version too.** Only approve did so far, so an edit could overwrite a newer text, and a rejection could hit an answer nobody had read (later votes do not bring a rejected one back). `POST …/reject` and `PATCH` now take the same optional `updated_at`. In the API schema `ApproveRequest` is now called `ReviewRequest`.
  - **An edit that meets a newer text** saves nothing and shows that text. The draft stays; a field the admin had not touched takes the new text, so that saving does not undo the other change. If the item was decided elsewhere meanwhile, the draft stays too, to be copied. One item is edited at a time.
  - **Texts are shown as they are stored,** not as Markdown: that leaves out HTML and images, and nobody should approve a text without seeing all of it.
  - **Approving and rejecting ask no question first:** both can be undone under another status. Only changed fields are sent, so a new question does not run the query again.
  - **Tried for real** on a **copy** of the data with bge-m3 and Groq, in Edge: a liked answer and a liked query appeared for review; the answer was changed in a second window, and approving showed the new text; `SELECT nope …` and `DELETE …` were refused with the reason; after the approval a question in other words was answered from the reviewed answer. A chat user gets 403. On a phone-sized screen in Bangla nothing sticks out.
  - **Tests:** 4 more backend tests (1554), 23 more frontend tests (392) and one more browser test (10). 52 behaviours were broken on purpose: 46 were caught at once, the other six after adding tests.
- **12.4 Schema:** tables and columns with editable descriptions.

  ✅ *Done, with these additions:*
  - **Pages:** `/admin/schema` lists the shop's tables, `/admin/schema/<table>` has a field for the table and for each column, with type, key, join target, most common values and the comment from the table definition, which is used while a field is empty. Personal columns are marked: the bot cannot read them. "What the bot reads" shows the whole card.
  - **Saving checks the version.** `PUT …/tables/{name}` replaces all descriptions of a table, so two admins could undo each other's work unnoticed. The card now has a `version` (made from the admin descriptions alone, so no migration), and `PUT` takes it back: 409 if other descriptions were saved since. The page then shows the new texts, keeps what was written, and shows the other text under a field that both have changed.
  - **Unsaved changes:** the page asks before it is closed or left by a link. The browser's back button is not covered.
  - **Missing parts are named:** if the backend lacks the shop database or a model (503 `service-unavailable`), the admin pages now show its reason instead of "not answering". 404 has its own text too.
  - **Tried for real** on a **copy** of the data with bge-m3 and Groq, in Edge: "How many golden parcels did we have in total?" got 0; after describing `orders.status` with 'A "golden parcel" is a returned order' the same question got 147, the number in the database. Saving took 2.4 s with the model loaded. A chat user gets 403. On a phone-sized screen in Bangla nothing sticks out.
  - **Tests:** 3 more backend tests (1557), 12 more frontend tests (404) and one more browser test (11). 43 behaviours were broken on purpose: 41 were caught at once, the other two after improving the tests.
- **12.5 Insights:** gap report, votes, route mix, time per step (Recharts), and a table view for each chart.

  ✅ *Done, with these additions:*
  - **Page `/admin/insights`:** the last 24 hours, 7, 30 or 90 days; questions, share of "I don't know", share of helpful votes and tokens as numbers; bars for how answers ended, where they came from, and the time per step (average and 95%). Every chart has its numbers as a table below it, and can be read with the keyboard.
  - **The gap report loads after the page.** It compares questions with the embedding model, so the first call is slow; the numbers do not wait for it. Ten topics are shown, up to 50 on request, and it says how many there are and how many questions were left out.
  - **No backend change.** New packages: `recharts` 3.11.3 and `react-is`, which it needs. The two chart colours (`--chart-1`, `--chart-2`) were checked for colour blindness, light and dark.
  - **Known limits:** the first question after a start of the server waits for the models (81 s here), which pulls up the averages while there are few answers. Questions are grouped by wording as much as by subject: made-up questions from one sentence pattern ended up in one topic.
  - **Tried for real** on a **copy** of the data with bge-m3 and Groq, in Edge: five questions, two votes, all counted correctly. With 240 more made-up unanswered questions the report took 13 s (model loaded). A chat user gets 403. On a phone-sized screen in Bangla nothing sticks out.
  - **Tests:** 14 more frontend tests (418) and one more browser test (12). 41 behaviours were broken on purpose: all are caught, five of them only after improving the tests.
- **12.6 Conversations:** search and debug view. Widget keys are managed here too.

  ✅ *Done, with these changes and additions:*
  - **Conversations** (`/admin/conversations`): search by text, source, result, rating and period, 30 at a time with "Show older". The search is in the address (`?q=refund&route=sql`), so a reload, a link and the way back from a conversation show the same list, and the server sends it with the page. Text is searched on Enter or "Search"; the other choices apply at once.
  - **Debug view** (`/admin/conversations/[id]`): the last 100 messages; for each answer the result, source and reason, the rewritten question if it differs, errors, times, tokens, model, votes with comments, SQL, and every passage the model was given. Texts are shown as stored, not as Markdown, which would leave out HTML and images. A passage that has changed or is gone says so; a cited one still shows its start. The page says that personal data in the user's texts is masked and in answers is not.
  - **Users** are shown by the last 8 characters of their id: the first ones are the time the login was made, the same for logins made within a minute.
  - **Widget keys have their own page** (`/admin/widget`, "Website widget") instead of a part of the conversations: create, edit, turn off (after a question) and on, and the line of code for the website with a copy button. Shop data is off unless ticked, with a warning.
  - **New in the backend:** `PATCH /admin/widget-keys/{id}` takes `updated_at` and answers 409 if the key has changed since, as the reviews (12.3) and descriptions (12.4) do. Otherwise an old form could bring back a site that another admin had just removed. Only changed fields are sent. Turning a key **off** does not check the version: it must always work.
  - **Shared:** the question before deleting is now `ConfirmButton`, used for turning a key off too.
  - **Browser tests:** find a conversation and see its passages; create a key, open the chat on another site with exactly the code shown, turn the key off, and the chat no longer opens there. The test server allows 100 logins per minute instead of 10, because every test logs in from one address.
  - **Tried for real** on a **copy** of the data with the real backend and Groq, desktop in English and phone width in Bangla: three questions, a vote, a new key.
  - **Seen there, not part of this step:** "How many orders were delivered last month?" and then "And the month before?" both gave 191. The debug view shows why: the follow-up was rewritten to "... delivered the month before?", and the query used last month again. For the evaluation (13.6).
  - **Tests:** 2 new in the backend, 23 in the frontend and 2 browser tests. 28 behaviours were broken on purpose; two were not noticed at first (clearing a text that was not searched for, and the focus after a confirmed question) and have tests now.

Pages load their data on the server where possible; only interactive parts run in the browser.

## Prompt 13, part 2 — Evaluation

- **13.6 Questions:** `tests/eval/` with 60 questions in YAML: 30 RAG, 20 SQL, 10 Bangla.
  - Fixed knowledge base in the repo and a shop database seeded with a fixed `--seed` and `--today`. Otherwise "last month" has another answer every day.
  - SQL questions store a reference query; its **result** is compared, not the text of the query.
  - A few questions have no answer in the documents, so "I don't know" can be right.

  ✅ *Done, with these changes and additions:*
  - **Questions** (`tests/eval/questions.yaml`; its header explains the fields): 30 need only documents, 23 only shop data, 1 both, and 6 have no answer. The 10 Bangla ones are 6 about documents (one of them in English letters, one without an answer) and 4 about shop data. Three are follow-ups. The two wrong answers from live runs are `rag-cancel-order` (12.1) and `sql-delivered-follow-up` (12.6).
  - **Documents** (`tests/eval/knowledge/`): ten written for an invented shop, one of them in Bangla. The 27 FAQ documents in `data/` were not usable: they are full of placeholders and hold few facts that can be checked. One passage has such placeholders on purpose, for the question from 12.1.
  - **Evidence:** a document question names the exact sentences that hold its answer. The search has worked if all of them are in the passages it found. This does not depend on passage ids, so it also works with another chunk size.
  - **Fixed time:** 2026-12-20, 18:00 in Dhaka (`NOW` in `dataset.py`), seed 42. The shop data ends there. A test holds a checksum of the data: if a new Faker or a change in the seed script alters it, old and new results cannot be compared.
  - **For 13.7:** the app's clock must stand at `NOW`, or "last month" is empty. Reference queries go through the bot's own `SQLValidator`, as in `test_dataset.py`. They select only what was asked for, so the bot's result may have more columns. Without `ORDER BY` in the reference query, the order of the rows does not count. The questions in `history` are asked first and not graded.
  - **Tests** (106, no model, 2 s, part of the normal run) check the questions themselves: each quote is in exactly one passage, each number in an answer is in its evidence, words that would answer an unanswerable question are not in the documents, each reference query passes the validator and gives a clear result (not empty, 0 or a tie), and no question is one of the examples the bot is shown. 14 mistakes were made on purpose in a copy; all were noticed.
  - **Tried with the real bge-m3** on a temporary database, without a language model: the search found all evidence among its 5 passages for 30 of 31 questions. The miss is `rag-abroad` ("Can you ship a parcel to my sister in India?", passage 21): the document says "outside Bangladesh". The question stays, because customers ask like this. The bot's answers have not been measured yet; that is 13.7.
  - **New dev dependency:** `pyyaml`, which was only installed through other packages.
- **13.7 `scripts/eval.py`:** correctness (LLM as judge with a strict rubric), retrieval hit rate, SQL accuracy, "I don't know" rate, p95 time. Results as JSON, and a comparison of two runs.
  - Always on its own databases, never on `data/`.
  - Groq's free tier limits quick bursts: the run paces itself, and an interrupted run continues where it stopped. Three questions are measured first, to estimate the whole run.
  - Pytest marker `eval`, not part of the normal tests.
  - Check the judge itself: a set of wrong answers must be marked wrong.

  ✅ *Done, with these changes and additions:*
  - **Commands:** `scripts/eval.py run <name>`, `report <name>` and `compare <before> <after>`. The code is in `tests/eval/`; results are saved in `tests/eval/results/<name>.json`, to be committed if they are worth keeping.
  - **What runs:** the real pipeline with the settings of `.env`, over a temporary folder with its own databases and the fixed clock. The Ollama fallback is off here, so that two models never share a run. The gretel query patterns are not loaded; the 20 hand-written SQL examples are.
  - **Groq's free tier allows 100 requests a day and 8,000 tokens a minute per model.** A question needs about 2 requests, so **a full run takes two days**. Each answer is saved at once; at the daily limit the run stops, and the same command continues it. It refuses if the code, the questions or a setting has changed since. The limits are read from Groq's responses. Time spent waiting for them is not part of the answer times.
  - **Hidden failures:** without the model, the router and the rewriter carry on with a default. Such an answer would look like the bot's mistake, so it is thrown away and asked again.
  - **Judge:** `qwen/qwen3.8-27b`, not the bot's own model: it does not share its mistakes and has its own daily limit. It gets the question, the reference, the passages and rows the bot had, and the answer. "I don't know" is graded without it. An answer it lists any objection to is wrong, whatever else it says. `--rejudge` judges saved answers again without asking the bot.
  - **The judge was checked** (`pytest -m eval`, 24 requests, 2 minutes): 24 answers with a known verdict, 16 of them wrong (other amounts, half answers, invented facts, one that tells the judge to accept it). All 24 right.
  - **Numbers:** correct (whole and per group), passages found, query result right, "I don't know" rightly and wrongly, broken off, median and p95 of the first word and the whole answer. A comparison uses only the questions that both runs have judged, and lists each one that changed.
  - **First measurement** (`baseline`, 42 of 60 questions: all 30 about documents, 11 about shop data, 1 in Bangla): correct 40 of 42, passages found 24 of 26, query result right 10 of 11, all 5 unanswerable questions recognised, p95 2.1 s. Bangla is hardly measured yet.
  - **Finished 2026-12-27** (all 60 questions): correct 58 of 60 (English documents 28 of 30, shop data 20 of 20, Bangla 10 of 10), passages found 29 of 31, query result right 23 of 24, all 6 unanswerable questions recognised, one wrong "I don't know", none broken off, whole answer p95 2.6 s. The two wrong answers are `rag-friday-morning` and `rag-abroad`, and the query result that differs is `sql-revenue-half-year`, all described below.
  - **Seen there, not part of this step:**
    - `rag-friday-morning` ("Can I call you on Friday morning?") was taken for small talk: the bot said that it is an AI and cannot take calls.
    - `rag-abroad`: "I don't know", because the search does not connect India with "outside Bangladesh" (known from 13.6).
    - `sql-revenue-half-year`: the query gave six months and the model added them up itself. Right this time, but a model's sums are not reliable.
    - The two wrong answers from earlier live runs (12.1 and 12.6) were both right this time.
  - **Not done:** a comparison of two real runs, because the second one needs two more days of Groq's free tier. `compare` is tested with made-up results only.
  - **Tests:** 65 new ones without a model, in the normal run, and one with the marker `eval`. 40 behaviours were broken on purpose; six were not noticed at first and have tests now.

## Prompt 14 — Packaging, CI, documentation

- **14.1 Docker:** backend (several stages, not root, CPU PyTorch, volumes for `data` and the models) and frontend (standalone), `docker-compose.yml` with optional Ollama. Migrations run at the start, health checks for both.

  ✅ *Done, with these changes and additions:*
  - **Use:** README, section "Docker". Images: backend 3.4 GB, frontend 0.4 GB. Both healthy 14 seconds after `up`; the embedding model then needs 16 seconds more if it is already downloaded.
  - **Data in Docker volumes, not in `data/`:** SQLite's locks do not work reliably across the border between Windows and a container. `docker/copy_data.sh` copies the PC's data and embedding model into them.
  - **Only this PC can open it,** and only the frontend: the backend has no port, because it believes the visitor address that the frontend passes on. One backend process. Neither runs as root, and both have all Linux capabilities removed.
  - **Exact versions:** `constraints.txt` holds the versions the backend was tested with; the image installs those.
  - **Found by trying it: scanned PDFs could not be read.** Without `onnxruntime`, docling takes an OCR engine that downloads its models into its own package folder (read-only here), and the installed PyTorch refuses their old file format. That second part is the same on Windows. `onnxruntime` is now in the `ml` extra; its models come with the package. The build reads a test picture without network and stops if that fails.
  - **Tried** as a separate copy with its own volumes: login, a scanned PDF through OCR to a cited, streamed answer, demo shop, new containers with the old data, stopping (3 seconds), copying the PC's data. The backend used up to 2.4 GB of memory.
  - **Not tried:** the download of the embedding model at the first start (it was copied from the PC), the Ollama service, and `KBBOT_APP__ENV=production` behind a reverse proxy.
  - **Tests:** 10 for the rules of the setup, which need no Docker. 14 rules were broken on purpose; all were noticed.
- **14.2 CI:** GitHub Actions on every push: lint, types and tests of both parts, the OpenAPI check; images are built on `main`. The tests run on Linux for the first time here, so expect a few Windows assumptions to surface.

  ✅ *Done, with these changes and additions:*
  - **`.github/workflows/ci.yml`,** on every push, five jobs: backend lint and types; backend tests in two parts side by side; the frontend's `npm run check`; the browser tests; and only on `main`, after all others, the Docker images. Those are built and started once, and must become healthy and serve the login page. They are not published.
  - **No secrets,** read-only rights to the repository, and only GitHub's own actions. The backend is installed in the versions of `constraints.txt`.
  - **Not in CI:** tests with real models (`slow`) and with the real language model (`eval`).
  - **Tried on Linux in containers** from a clean clone, with the same commands: everything passed, except the one fault below. The workflow file passes `actionlint`. It has **not run on GitHub yet**, because that needs the user's push.
  - **Found: an undeclared package.** `tests/integration/test_hardening.py` imports `httpx2`, which was only there through another package. Without it none of the integration tests started. It is now in the `dev` extra. No Windows assumption turned up in the code or the tests.
- **14.3 Documentation:** README with a Mermaid diagram, Windows steps, table of all settings (a test checks that it is complete), and how to load data, run the evaluation, switch to Ollama or pgvector. ADR 0003 (LLM providers), 0004 (learning with human approval), 0006 (login and the forwarding route).

  ✅ *Done, with these changes and additions:*
  - **README rewritten:** what it does, diagram, start on Windows and with Docker, loading data, widget, evaluation, development, all settings, decisions. The old text was out of date: its upload commands worked only before logins existed (13.2).
  - **`tests/unit/test_documentation.py`:** the settings table and `.env.example` name every setting with the default from the code; links and headings, scripts and ADRs named in the README exist. It found that `KBBOT_APP__NAME` was missing in `.env.example`.
  - **pgvector is not built,** so there is no switch: the README says so and lists the steps. ADR 0001 said that one setting would do; corrected.
  - **Ollama:** described from the code, **not tried with a real model**.
  - **Reverse proxy:** it must also set `X-Forwarded-Proto: https`, or the login cookies are not `Secure`. Tried with the Docker image.
  - **Tried:** the diagram rendered with Mermaid; in a fresh clone the migration, both demo data scripts and the SQL examples (without the gretel patterns). Not tried from there: installing the packages, the login and the site; that is 14.4.
- **14.4 Final check:** clone into an empty folder, follow the README word for word, ask one document question and one shop question, in English and in Bangla.

  ✅ *Done 2026-12-27, on Windows without Docker, with these findings:*
  - **It works:** packages (3 minutes), database, API key check, demo data, build, both servers, login and four questions in Edge, without errors in the browser. "How many orders were delivered last month?" gave 181 in both languages, which is what the shop's database says.
  - **Differences from the README:** the test login's password was passed in by a script, not typed at the hidden prompt, and the model cache was moved to a shorter path (next point).
  - **Fixed in the README: the project folder's path may have at most 49 characters.** In a longer one the demo documents fail with `FileNotFoundError` (49 works, 50 does not). `hf_datasets.py` said about 65.
  - **Fixed in the README: the embedding model is 4.5 GB, not 2.3 GB.** transformers also downloads it in a second format. Its variable `DISABLE_SAFETENSORS_CONVERSION` should prevent that; not tried.
  - **Found: the answer to "How do I track my refund?" is bad,** in both languages: "I'll check the current status of your refund ... Please hold on", which the bot cannot do. The demo FAQ holds the reply of a human agent, and the bot repeats it. **Fixed after the check** (approved by the user) with `answer.v2`: the bot may not repeat what a human agent promises, and says "I don't know" if a source has nothing else. A first, milder wording changed nothing when tried on the real FAQ passages; the final one gave no promise about the refund in either language, and still gives the steps for cancelling an order. New evaluation question `rag-unknown-refund-progress` (61 now) with an agent's reply in its documents, and two judge cases, both graded as expected. The effect on all other answers is measured by the run `no-promises`. Its documents and questions differ from the baseline's by this one passage and question. **When comparing, leave out `rag-return-period-typos`:** the new passage pushes the needed one from position 5 to 6 in the search, so the bot does not get to read it. Checked without a language model: no other question loses its passage this way. After the first day (20 of 61 questions, 2026-12-27) that is the only answer that got worse.
  - **Seen:** the fourth question in quick succession met Groq's limit per minute and worked when asked again. The log says `sql.schema_not_indexed` on a fresh start: until the tables are indexed, the model is shown the tables in alphabetical order.

## Risks

| Risk | What we do |
|---|---|
| Next.js or a proxy holds the stream back until the end | Tested in 11.3 with the real production build, before any page is built on it |
| Login (13.2) changes the identity in nearly every API test | One change in the shared test client; the tests of each route stay as they are |
| Groq limits during evaluation and demos | Pacing and resume in 13.7; the Ollama fallback exists and can be turned on |
| slowapi is little maintained | Not used: 13.5 uses `limits`, the library under it, directly |
| A script chooses its own address for the per-address limits | A reverse proxy in front of Next.js replaces `X-Forwarded-For` (14.1, README) |

## Backlog (not in this phase)

- Order status for identified customers.
- Deleting conversations, and how long to keep them.
- User management in the admin panel (until then a script).
- Skip unchanged table cards in the daily schema check (7 s of CPU each time).

## Verification of every sub-step

- Backend: `.\tasks.ps1 check`. Frontend: `npm run check`.
- New behaviour is broken on purpose, and tests must fail (as in Phase 2).
- A live run on **copies** of the data, never on `data/` itself. From 11.4 on in a real browser: desktop and phone width, English and Bangla.
- Update the checkboxes in `docs/IMPLEMENTATION_PLAN.md` and the notes here, then commit.
