# ADR-0020: Research universe — rule-based, survivorship-free, two tiers
- **Status:** Accepted · **Date:** 2026-10-03 (answers roadmap Q3)

## In plain words
The universe is defined by a rule applied at each point in time, not by today's company list. Companies that later went bankrupt, were acquired or shrank stay in, so backtests are not flattered by survivors only.

## Where it applies
| Environment | Universe |
|---|---|
| **PROD — DGX Spark** | The full universe defined below (numbers tier + text tier, FY2011 → present) |
| **DEV — desktop** | Only the dev sample (~100 hard companies × 10 years), a hand-picked subset of the same universe; same rules, schema and code |

## Decision
### Membership rule (point in time)
- A company is in the universe for fiscal year *Y* if its 10-K for *Y* reports **public float ≥ USD 700 M** (`dei:EntityPublicFloat`, i.e. large accelerated filer), using the value as known at that 10-K's acceptance time (`known_at`, ADR-0007). No licensed index-membership data needed.
- Membership is recomputed every year; leaving the universe never deletes history.

### Two tiers
| Tier | Members | Stored | Estimate (measured in P4a) |
|---|---|---|---|
| Numbers | All members (rule above) | All XBRL facts | ~2,000–2,500 companies per year; tens of GB in ClickHouse |
| Text | Top ~1,000 members by public float **per year**, incl. later dropouts | Facts + filing text chunks + embeddings | ~6–8 M chunks (fits ADR-0007 `halfvec(512)` budget) |

### Period
**Fiscal 2011 → present** (~15 years): from FY2011 all filers report XBRL. FY2009–2010 may be added later for the largest filers only.

### Scope v1
- Include: US operating companies filing 10-K/10-Q, incl. delisted, bankrupt and acquired; REITs; banks and insurers (numbers stored; financial-sector analytics templates in a later phase, statements differ).
- Exclude: foreign private issuers (20-F/40-F, IFRS), SPACs and shell companies (SIC 6770), funds/ETFs/BDCs.

### Identity
Companies are keyed by **CIK** everywhere; tickers are time-ranged attributes (ticker changes and reuse handled by validity dates), never keys.

*Note (2026-12-17, with the company brief's design, [research-brief.md](../architecture/research-brief.md)):* ticker validity dates start when the ingester first sees a ticker in the SEC's list, which names current tickers only; they are not the dates a company got or lost it. Until a dated ticker history exists, a ticker names today's company only, and history is read by CIK.

### Dev universe (desktop)
~100 companies × 10 years, chosen to be **hard**: restatements, spin-offs and mergers, bankruptcies/delistings, non-calendar fiscal years (e.g. Apple Sep, Microsoft Jun), banks and REITs, ticker changes. Also the source of the golden test set (WP4.4).

## Consequences
Good: free, survivorship-free, point-in-time universe; storage and vector budgets known. Bad: float is reported once a year (mid-year value), so intra-year size changes are not reflected; float is not market cap (excludes insider holdings) — acceptable for universe membership, not for valuation.

## Amendment 1 (2026-12-03, the owner's choices; [data-plane.md](../architecture/data-plane.md), 4c)
**The float for Y is read from the latest 10-K or 10-K/A for Y accepted by the moment asked about that states a float.** An amendment changes membership from its own acceptance onward, never before it. This replaces "the value as known at that 10-K's acceptance time" in the membership rule. In the dev universe, 5 of 37 amendments change the float, and 2 move a company across USD 700 M.

How the rule reads real 10-Ks:
- **Which value:** the float stated without dimensions, at the earliest date among that filing's float values (the mid-year value the rule means; 3M states two). When the filing gives none, or 0, but states it per share class, the classes' sum at that date (Fox, Under Armour).
- **A combined 10-K** gives each registrant its own float, in its own context, under its own CIK (Google Inc.'s USD 311 bn in Alphabet's 10-K for 2015). A wholly owned co-registrant states 0 (Dow Chemical, EIDP), so it is never a member.
- **A company in its first year after a spin-off or an IPO** usually reports a float of 0, since it had no public market at mid-year, and so joins with its second 10-K. That costs about 11 company-years in the dev universe. Every fallback would use a later filing, which a point-in-time universe must not.

## Amendment 2 (2026-12-06, the owner's choice A; [data-plane.md](../architecture/data-plane.md), 4c2b)
**Y is the fiscal year the filing states** (`dei:DocumentFiscalYearFocus`, as for every fact), not one derived from a date. Measured on the dev universe's 951 10-Ks with a float: one company states one fiscal year in two 10-Ks (Honeywell's 10-K for 2021 states 2020), while keying by the float's date would collide for four companies (each repeats last year's date once). So for Honeywell the later 10-K counts for 2020 and there is no row for 2021; membership is unchanged, since both floats are far above USD 700 M. A mis-stated fiscal year is caught for all facts by WP4.4's calendar rule, not in this rule.
- **The date** is the earliest among the filing's floats without dimensions or per share class; a float of another member (a joint venture) neither counts nor moves it.
- **A co-registrant outside the universe** gets rows of its own once its facts carry its CIK (4c2a). One states a float above 0: Vornado Realty LP (USD 0.9 bn in 2017, 0.71 bn in 2018). In the dev universe membership is computed and shown, not used to filter; whether such a subsidiary may join the full universe is for WP5b.2.
