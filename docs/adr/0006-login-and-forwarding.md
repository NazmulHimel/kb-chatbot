# ADR 0006: Login tokens stay on the web server, which forwards all calls

- Status: accepted
- Date: 2026-12-25 (records decisions made from 2026-12-21 on)

## Context

The site (Next.js) and the API (FastAPI) are two servers. Users belong to a tenant and have a role.
The chat also runs as a widget on other people's websites, for visitors without a login. Login
tokens must not fall into the hands of page scripts, and nobody may choose their own tenant.

## Decision

- **The browser only talks to Next.js.** A route handler (`/api/v1/[...path]`) forwards calls to
  FastAPI, streams included. The API's address stays on the server, and no CORS is needed.
- **Identity comes only from the token.** The forwarding route takes it from the login cookie and
  drops every identity header the browser sends. FastAPI reads user, tenant and role from the
  signed token and from nowhere else.
- **Two tokens:**
  - *Access token:* a JWT (HS256), 15 minutes, checked without a database lookup.
  - *Refresh token:* 256 random bits, 14 days, stored only as a hash and valid once. If it comes
    back after use, somebody copied it, and that whole login ends.
- **Cookies** are `httpOnly` and `SameSite=Lax`, and `Secure` over HTTPS. Changing requests from
  other sites are refused as well (`Sec-Fetch-Site`, else `Origin`).
- **One shared refresh.** Several calls with the same expired login share one refresh inside
  Next.js. Otherwise the second would look like a stolen token.
- **Own login, not a service:** e-mail and password, hashed with argon2id. Wrong passwords make each
  further try wait longer. Version 1 needs no outside account and no monthly cost for this.
- **Widget visitors** get a token of their own for 30 minutes, through a public widget key that names
  the websites allowed to embed it. It travels in a header, never in a cookie, so a widget never
  acts with the login of a member of staff. By default visitors get answers from documents only:
  shop queries are limited to the tenant, not to one customer.

## Consequences

- A script injected into a page cannot read the tokens. It could still act while the page is open;
  the content security policy and Markdown without HTML are there against that.
- A deactivated user keeps access until the access token ends, at most 15 minutes.
- **The client address is only as good as the proxy in front.** Limits per address need a reverse
  proxy that replaces `X-Forwarded-For`; the backend must not be reachable from outside.
- Refresh sharing and rate limits live in memory: one Next.js process and one backend process.
  More of them need a shared store such as Redis first.
- Every call takes one more step, on the same machine a few milliseconds.
- There is no password reset by e-mail and no single sign-on. An admin resets passwords with
  `scripts/create_admin.py --reset-password`.
