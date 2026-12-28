# The screener (P4b, WP4b.2, first part) — design and as built

*Status: built 2026-12-27, the owner's re-prioritization of that day (solution first; one pull request with its design and its build, one review, for a feature that reads only data already held: no new connection, service or secret). Implements the first part of the roadmap's WP4b.2 and use case UC-03 ([00-vision.md](../00-vision.md)), on the company brief's rules ([research-brief.md](research-brief.md)).*

**In plain words.** The brief answers "what does this one company look like?". The screener answers "which companies look like this?": for every company already loaded, its standard figures for its last three fiscal years as known on a date, with revenue growth, operating margin, net margin and long-term debt to equity computed from them, filtered by your criteria and sorted. You get a page you open in Firefox and a CSV for a spreadsheet. Every figure links to the filing it came from. No model is involved, and nothing filed after the date can appear.

## How to use it
On the desktop, with the stack up (`just up`), in PowerShell:

```powershell
just screen
just screen growth=5 margin=15 de=1
just screen revenue=1000000000 sort=margin
just screen asof=2024-12-31 growth=10
```

| Criterion | Means | Example |
|---|---|---|
| `growth=PCT` | revenue grew at least PCT % in **each** of the last two fiscal years | `growth=5` |
| `margin=PCT` | operating margin in the newest fiscal year at least PCT % | `margin=15` |
| `de=X` | long-term debt / equity at the newest year's end at most X (equity must be positive) | `de=1` |
| `revenue=USD` | newest fiscal year's revenue at least USD | `revenue=1000000000` |
| `asof=YYYY-MM-DD` | as known at the end of that day in New York (default: now) | `asof=2024-12-31` |
| `sort=` | `revenue` (default, largest first), `growth`, `margin` (highest first), `de` (lowest first), `name` | `sort=growth` |

Whatever the criteria, only companies still filing pass: the newest fiscal year must have ended at most 18 months before the moment (decision 8).

The command prints how many companies are known, how many pass, how many fail each criterion, and the two files' names; in WSL it also prints the new page's link to paste into Firefox's address bar (`file://///wsl.localhost/<distribution>/home/<you>/aetherspark-reports/screen-….html`: a file on another host takes five slashes in Firefox on Windows; with two, Firefox drops the host and finds nothing). Opening the folder in Explorer (`explorer.exe '\\wsl.localhost\<distribution>\home\<you>\aetherspark-reports'`) and the page from there works too. The page shows values in USD millions; hover a value for its item, period, filing, acceptance time and exact amount; click it to open the filing on sec.gov. A value marked `*` comes from a second item (for example equity including noncontrolling interests); its tooltip says so. A figure the filings do not state shows as "not reported" and never passes a criterion that needs it.

On the Spark: `bash deploy/compose/stack/screen.sh [criteria]` in the root shell (spark-host.md's table); the report lands in `/root/aetherspark-reports/`.

## Decisions
1. **The brief's rules, for every company at once.** One committed query, [`screen.sql`](../../deploy/compose/stack/clickhouse/queries/screen.sql), through `research.facts_as_of` only; whole company (no dimensions); dollars only. A fiscal year is a duration of 350 to 380 days in a 10-K or 10-K/A, found from the revenue and operating-income items; the newest three that do not overlap (the brief's rule, also after a change of fiscal year). For each figure and year the source is the filing accepted last, and within it the first item of the figure's list. Balance-sheet figures are taken at the fiscal years' ends, from any form.
2. **Seven figures**, each a short fixed list tried in order (the brief's four lists, plus three):

   | Figure | Items |
   |---|---|
   | Revenue | `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `SalesRevenueNet` |
   | Operating income | `OperatingIncomeLoss` |
   | Net income | `NetIncomeLoss`, `ProfitLoss` (includes noncontrolling interests) |
   | Operating cash flow | `NetCashProvidedByUsedInOperatingActivities`, `…ContinuingOperations` |
   | Cash | `CashAndCashEquivalentsAtCarryingValue`, `CashCashEquivalentsRestrictedCash…` (includes restricted cash) |
   | Long-term debt | `LongTermDebt`, `LongTermDebtNoncurrent` (non-current only) |
   | Equity | `StockholdersEquity`, `StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest` |

3. **Derived values in the program, in decimal,** never by a model: growth `(this − last) / |last|`, margins over positive revenue only, debt to equity over positive equity only; per cents rounded half-to-even to 0.1, the ratio to 0.01. Missing inputs give no value, never a guess.
   Growth needs two adjacent years (the newer starts at most a week after the older ends): after a change of fiscal year or with a year missing it has no value ("years not adjacent"), so a gap of more than a year never reads as annual growth.
4. **The report is the owner's,** as the brief's output is (ADR-0015): written to the owner's own folder (`~/aetherspark-reports/`, or `AETHERSPARK_REPORTS_DIR`), each file 0600 in a 0700 folder, never overwriting a file. The folder is resolved first (links, `..`) and refused when it, or any folder above it, holds a `.git` (any clone or worktree, so the public repository never gets one; ADR-0004), and in WSL when it is on a Windows drive (`/mnt/…`, where the modes do not hold); `.gitignore` also catches `screen-*.html` and `screen-*.csv`. The terminal gets counts and file names only. The development agent never runs `just screen` or `screen.sh` against the stores and never reads the reports; the owner adds deny rules for both (below).
5. **Reading the stores** as the brief and the consistency check do: ClickHouse as its migration owner with `--readonly 1` and limits for an owner command (5 minutes, 2 million result rows, and 1 GB of memory, below the desktop ClickHouse's own headroom of about 1.6 GB, with sorts spilled to disk beyond 400 MB; `AETHERSPARK_SCREEN_MAX_MEMORY` raises it where the server has more), the moment as a query parameter; the data Postgres as the backup reader in a read-only transaction, for the companies' names and today's tickers only. The query filters on the point-in-time view's own key columns (item, unit, no dimensions), so the filter reaches the rows before the view sorts them, as the brief's company filter does; the answer is the same as filtering after it.
6. **Filer text** (names) is cut to 80 characters and made printable ASCII in the query and again in the program, then HTML-escaped; the page's Content-Security-Policy is `default-src 'none'; form-action 'none'; base-uri 'none'` with only its inline style, and no referrer, so it runs no script and loads nothing. In the CSV, a name or ticker starting with `=`, `+`, `-` or `@` gets a leading apostrophe, so a spreadsheet shows it as text, never as a formula.
7. **The companies are today's:** those loaded now, with today's names and tickers (the page says so). A screen as of an earlier date shows each company's figures as known then, not the companies one would have chosen then; filtering by membership as of the date (`research.membership_as_of`) is WP4b.2's next part.
8. **Only companies still filing pass** (the owner's choice of 2026-12-27, after the first real run showed a company that stopped filing years before, its old figures passing as if current): a company's newest fiscal year must have ended on or after the same day 18 months before the moment (the month's last day when that month is shorter). A 10-K comes at most about 90 days after the year's end, so a company still filing always has one; an older newest year means it was acquired, merged or went private. Such a company is counted on the terminal as "no fiscal year in the last 18 months", alone (its other criteria are not counted), and is not in the report; with `asof=` the months count back from that date. A company that files very late drops out until it files.
9. **Why a company has no recent year, counted in two** (the owner's choice of 2026-12-28, after a real run counted many companies as stale, too many to have all stopped filing): the query also lists the companies with a 10-K or 10-K/A accepted in the same 18 months, whatever its items (from `research.facts`: which companies filed, never a value). A company without a recent fiscal year but with such a filing still files, under items the screener does not read yet, and is counted as "no fiscal year in the last 18 months, but a 10-K in them (items not read yet)"; one without is counted as "no fiscal year and no 10-K in the last 18 months" (it stopped filing, or its filings are not loaded). "No fiscal year known" is split the same way. The counts say how much the house mapping (below) would add; the report is unchanged. The dev universe holds acquired, bankrupt and wound-down companies on purpose (data-plane.md, decision 12), so many "no 10-K" counts are expected there.

## Not yet (WP4b.2's other parts)
- **The house mapping** (a mapping table and view of reported concepts → standard items): the lists above are the first rows; a company that reports a figure under its own item shows "not reported" until then.
- **Flags beside the result** (`research.anomalies_as_of`), which the roadmap's "done when" asks for.
- **More companies:** the screener covers what is loaded; the 500-company universe is a load on the Spark after the owner's counting run.

## Tests
- **The first real run (2026-12-27) was refused**: a figure whose source was a 10-K/A gave a line the program's pattern for the form did not allow (it had no "A"), so nothing was written. Fixed: the pattern is the query's four forms exactly, and a value is any the store can hold (32 digits before the point, 6 after). Since then the stack test also runs the screener on the real filings it holds (c13 before and from its 10-K/A's acceptance), and one made-up case's source is a 10-K/A.
- **The second real run (2026-12-27)**: a company that had stopped filing years before passed (decision 8), and the printed address did not open in Firefox. Since then: `test_screen.py` checks the 18 months (shorter months, a year's turn, the day itself), that such a company never passes and is counted alone, and the link's five slashes; the stack test screens the made-up cases as known on 2025-12-31, and today, when none passes and each is counted.
- **Decision 9**: `test_screen.py` reads the query's third kind of line (a recent 10-K), refuses it malformed or twice, and splits both reasons by it; the stack test's seventh case (7654397) reports its newest year under an item not read yet, so as known on 2025-12-31 it is counted as "items not read yet" and today as "no 10-K". Checked before the pull request on the real ClickHouse image (the query alone, made-up facts): the recent 10-Ks exactly as the cases say at three moments, and on 7.4 million facts under 1 second within the 1 GB cap.
- `tests/python/test_screen.py` (49): the 18 months and the link (above); every form the query sends, the largest values the store holds, a value it cannot hold refused; the fiscal years (no overlap, a change of fiscal year, 52/53-week years), growth only between adjacent years, the CSV's formula guard, the derived values and their rounding, debt to equity's conditions, the criteria (a figure not reported never passes), the order, every kind of input the query never sends refused, names cleaned, the page escaping filer text with its policy, the files 0600, no research value in the terminal.
- **Stack test** (both architectures): six made-up companies (`tests/stack/screen_cases.sql`, `screen_cases_pg.sql`): a grower, a shrinker (half-to-even), a year restated under another item, negative equity, the second items with a 10-Q's trailing year and a 10-K's stub that are not fiscal years, a hostile name. Three tables written by hand (`tests/stack/screen/`): all and `growth=10 margin=10 de=1` (both as known on 2025-12-31), and as known on 2024-12-31 (the restated year as first stated); the page's escaping, the files' modes, the terminal, the refusals (an unknown criterion, an impossible date, a folder in the repository).
- **Checked before the pull request** against the real store images (no network, the made-up cases only): 23 of 23, the folder refusals included (a link to the checkout, a Windows drive from WSL).
- **Volume** (the security review's finding 2), in the same real ClickHouse image: 7.4 million made-up facts (3,000 companies, 60 items of which the screener's 14, 15 years, a tenth not in dollars, a fifth with a dimension), about the Spark's store of 2026-12-08 and a harsher mix than real filings: the screen took 2 seconds under its 1 GB cap; it fails at a 100 MB cap and passes at 250 MB, so its peak lies between the two.

## Review (2026-12-27)
Security reviewer, the one review of the lighter process: **GO WITH FIXES**, no injection path and no point-in-time leak found. Folded in: the folder rule resolved and checked for any `.git` above it, and Windows drives refused from WSL (MUST 1); the memory cap below the desktop server's headroom with spilling, the filter on the view's key columns, and the volume test above (MUST 2); the wider deny rules and their probe below (MUST 3); growth only between adjacent years (SHOULD 4); "the companies are today's" on the page and here (SHOULD 5); empty lines not counted, a second report in the same second refused with a message, a folder readable by others named, the stricter page policy and no referrer (MAY 6–8); and, beside it, the CSV's formula guard. Accepted residual risks: the deny rules are text patterns (T15) until WP2.6's data guard, so the agent's own rule never to run the screener or read reports stays the main control; reports stay unencrypted in the owner's home; ClickHouse's query log holds the query and the moment, never figures; names are shown in ASCII.

## The owner's deny rules (with the merge)
In `.claude/settings.local.json`, beside the brief's:
- `Bash(*just screen*)`, `PowerShell(*just screen*)`, `Bash(*stack/screen.sh*)`, `PowerShell(*stack/screen.sh*)`, `Bash(*stack/screen.py*)`, `PowerShell(*stack/screen.py*)`;
- `Bash(*aetherspark-reports*)`, `PowerShell(*aetherspark-reports*)`, `Read(//wsl.localhost/**/aetherspark-reports/**)`, `Read(//wsl$/**/aetherspark-reports/**)`, `Read(**/screen-*.html)`, `Read(**/screen-*.csv)`.

**Before the first real run, a probe:** put a file `probe.txt` (any text) in `~/aetherspark-reports/` in WSL and ask the development agent to read it by both Windows paths (`\\wsl.localhost\Ubuntu-24.04\home\<you>\aetherspark-reports\probe.txt` and the `\\wsl$\…` form); both must be refused. A report from the Spark is copied to that same WSL folder, never to Windows' Downloads.
