# The owner's web interface (P4d) — outline for the design

*Status: **outline, proposed** 2026-12-30, not reviewed. It names the owner's choices to make first; the design itself (WP4d.0, with architect and security reviews) follows them. Nothing is built.*

**In plain words.** Today every result reaches the owner in a terminal or as a page saved to a folder: the company brief, the screener's report, the advisor's answers, and soon the prices and the portfolio. That works for one question at a time, not for looking across companies, years and holdings, or for entering what the owner holds. This note outlines one web interface for all of them: pages in Firefox on the home network, signed in with the owner's passkey, showing the same checked figures with their sources as the terminal does. It reads the research; the only things it writes are what the owner enters (the holdings and targets of P4c).

## Why now
- **The results exist:** the brief (WP4b.1), the screener (WP4b.2) and the advisor's first slice (WP4b.5) are built, and prices with valuation ratios (WP4b.3) are being built. Each shows its figures in a terminal or a page file, one company or one screen at a time.
- **P4c needs it:** holdings, targets and decision memos are entered and read again and again; a hand-edited file is the stop-gap P4c starts with, not the way the owner should work.
- **The goal** ([00-vision.md](../00-vision.md), Goal) is a personal advisor. People and programs sign in apart today: the owner as a person with a passkey, programs with service accounts (ADR-0009). An interface is the owner's side; service accounts stay for the agents (P5a).
- **ADR-0009 rules out an interface of AetherSpark's own today** ("no browser SPA of its own; UIs are Grafana/LiteLLM"), and its amendment 1 foresees this step: "if AetherSpark builds its own .NET web interface, it uses `Ostium.Bff` and amends this ADR".

## Scope
- **In:** pages for the brief, the screener and the valuation ratios, with history charts; the portfolio, its allocation against targets and the decision memos (P4c); the owner's sign-in; on the desktop and on the Spark.
- **Not in:** operations dashboards (Grafana, ADR-0011: no research content there); any page reachable from the internet; a phone app; orders or trading (P4c's rule); a second person (one user, the owner: another would be its own decision); the development agent seeing a page with real data (ADR-0015).

## The owner's choices (before the design)
1. **Build our own, or use a dashboard tool.** *Recommended:* our own .NET web application. A ready tool (Grafana with a ClickHouse source, Superset, Metabase) draws charts quickly but is weak at entering holdings and at an advisor conversation, and either puts research data into an operations tool or adds a large system to secure and update.
2. **How the pages are made.** *Recommended:* on the server (ASP.NET Core Razor Pages), with charts drawn as SVG on the server, filters and sorting as plain forms, and no script at first, so the page policy can forbid all script, as the screener's page does. *Alternatives:* Blazor Server (live updates, but a permanent connection and a script); a browser application (a JavaScript build chain and a back end for it, which ADR-0009 rules out today).
3. **Sign-in.** *Recommended:* `Ostium.Bff`, as ADR-0009 amendment 1 says; to be confirmed with Ostium that it serves server-made pages, through a question in the exchange (the owner approves it first). *Fallback:* the sign-in gate already built (forward-auth, as for the test page), with the application trusting only the gate's identity on an internal network. Either way the realm requires the passkey (MFA), and sessions are short.
4. **Where it runs, and who reaches it.** The desktop: `127.0.0.1` only (`*.aether.localhost`), as today. The Spark: the home network (`*.aether.home.arpa`); which devices may reach it is the home infrastructure's, so it becomes a request to Lares with the requirement and its acceptance criteria. Its name to be chosen (for example `research.aether.<place>`).
5. **The advisor in a page.** It would reverse the decision of 2026-11-08 ("no chat page in AetherSpark"). *Recommended:* later (WP4d.4), on the Spark only, under WP4b.5's rules (no tools, every number checked before it is shown, the owner present: the signed-in session), as a decision of its own then.
6. **The first slice.** *Recommended:* read-only pages for the brief and the screener, on made-up data, desktop first; then valuation; the portfolio pages only after WP4c.0 is accepted.

## How it would work (first sketch, for the design to settle)
- **A service `web`** (.NET 10, ASP.NET Core) in the stack, behind Traefik on the `edge` network, with internal TLS (step-ca), its own image built and scanned on amd64 and arm64 like the others, and no route out (NFR-SEC-01).
- **One source for each number.** The brief's and the screener's figures are computed today by `brief.sh` with its committed query and by `screen.py`; the pages must show exactly what those show for the same company and date. The design chooses between (a) the pages calling a small read-only results service built from the existing Python code, or (b) one .NET query catalogue that both the pages and WP5a.1's `fundamentals` server use, with today's tests kept as its cases. This is the design's main question, for the architect review.
- **Read-only rights:** its own ClickHouse user (SELECT on the research views, later the price views, read-only, with the interactive limits the brief uses) and a read-only Postgres role. Writes only to P4c's store, under WP4c.0's decisions (encryption, backup, deletion).
- **The browser:** a server-side session cookie (HttpOnly, Secure, SameSite=Strict), an anti-forgery token on every form, `Cache-Control: no-store` (licensed prices and holdings never kept in the browser's cache), no referrer, a page policy without script.
- **Logs:** request path, status and time only, never a figure. A ticker in an address reaches Traefik's access log, as a CIK reaches Docker's events for the brief today; the design decides between forms that post and an accepted residual risk.
- **Who sees what (ADR-0015):** the development agent never opens a page with real data. Deny rules for the interface's names in shell commands, and a probe, go in before the first real use, as for the screener. Development and tests use made-up companies, prices and portfolios only.

## Tests (sketch)
- Every page refuses a request without a session, and a session without the second factor (NFR-SEC-02); headers and page policy asserted.
- A form without its anti-forgery token is refused; nothing is written by a read page.
- For each made-up company and date, the page's figures equal the terminal result's (one source for each number), with the same filings and flags; point in time as in D1.
- The planted values of B-P1 never in a log; the image scan; both architectures in the stack test.

## Threats (to add with the design)
- A new way into private data on the home network: a stolen session, a cross-site request, another device on the network, a page kept in a browser's cache or history.
- T22 for licensed prices shown on a page (cache, saved pages, screenshots synced to a cloud).

## Work packages (proposed for the roadmap)
- **WP4d.0** design, the owner's decisions above, ADR-0009 amendment 4, threat model, reviews.
- **WP4d.1** the first pages: brief and screener, read-only, made-up data in the stack test, desktop first.
- **WP4d.2** valuation and history charts (after WP4b.3's valuation pull request).
- **WP4d.3** the portfolio: holdings and targets entered and checked in pages, allocation and memos (after WP4c.0 is accepted).
- **WP4d.4** the advisor in a page (a decision of its own, on the Spark).

## Effort and dates
The design in January 2027, after WP4b.3 and beside WP4c.0; the first pages about two to three weeks of building after it. Dates are set when the phase starts, as for P4b and P4c.

## Document changes (with the design's pull request)
- ADR-0009: amendment 4 (AetherSpark's own web interface; the sign-in it uses).
- ADR-0015: a note on pages with research values (the owner's only, as the brief's output).
- [02-threat-model.md](../02-threat-model.md): the interface's threat, and T22's page rows.
- [compose-base.md](compose-base.md): the interface's names on the desktop and the Spark.
- [egress.md](egress.md): no new outbound host (the interface has no route out).
