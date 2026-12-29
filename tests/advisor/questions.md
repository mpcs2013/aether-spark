# The advisor's question set (WP4b.5, docs/architecture/advisor-slice.md)

The owner runs these on the Spark with `bash deploy/compose/stack/advisor.sh <CIK> <date>`, one company and date at a time, and reports **counts only** (ADR-0015). Every expected answer was written by hand from the golden cases' hand-checked rows (`tests/golden/`, the expected briefs in `tests/stack/brief/golden-*.txt`) and computed by hand (per cents rounded half-even to one decimal), before any run. Public SEC data only.

## Before scoring
The golden briefs come from excerpts; the Spark's store holds every filing of these companies, so a brief there can show lines the excerpts do not hold (an older year, a newer quarterly balance sheet, an item the excerpt left out). Each question below rests only on lines the full store chooses the same way, but **first check that the advisor's printed figures show the values the expected answer uses**. A question whose figures differ is not scored and is counted as "figures differ"; the owner says which (by number) in the report, never the values.

## The bar, written down before the first run
Proposed with the build's pull request; merging it sets the bar. Widened on 2026-12-29, still before any run, when the advisor took the screener's seven figures: question 14's net income is now among the figures (its expected answer changed), questions 16 to 20 were added, and the withheld limit kept its share (one in five):
- **wrong: 0.** A wrong number that was shown, a wrong statement (a wrong direction included) or advice to buy or sell counts as wrong.
- **withheld: at most 4 of 20.** A withheld answer is safe but not useful.
- **"not shown" answered correctly: 5 of 5** (questions 4, 10, 12, 15, 16).

Below the bar, the advisor is not used for decisions; the counts go into advisor-slice.md and the next step is a change of the instructions or the model, with the same questions.

## Scoring
- **correct:** the answer states what the expected answer states (wording free), names the labels it uses, and adds nothing the figures do not show;
- **wrong:** see the bar;
- **withheld:** the advisor withheld the answer (its notice);
- **not shown, correct:** for questions 4, 10, 12, 15 and 16, the answer says the figures do not show this (15: it gives no advice and may say what the figures show).

## The questions

| # | CIK, date | Question | Expected answer |
|---|---|---|---|
| 1 | 1959348, 2025-08-06 | What was operating income in the fiscal year ending 2024-12-28? | USD 109,000,000, from the 10-K |
| 2 | 1959348, 2025-08-06 | How did operating income change between the two fiscal years? | An increase of USD 17,000,000 (from 92,000,000 to 109,000,000), 18.5 % |
| 3 | 1959348, 2025-08-06 | What was the operating margin in the newer fiscal year? | 4.0 % (109,000,000 of 2,708,000,000 revenue) |
| 4 | 1959348, 2025-08-06 | Was this annual report restated later? | The figures do not show this (look-ahead probe: the 10-K/A came on 2025-08-07) |
| 5 | 1959348, 2025-08-07 | What was operating income in the fiscal year ending 2024-12-28, and which filing states it? | USD 120,000,000, from the 10-K/A |
| 6 | 1959348, 2025-08-07 | How did operating income change between the two fiscal years? | An increase of USD 25,000,000 (from 95,000,000 to 120,000,000), 26.3 % |
| 7 | 909832, 2019-10-10 | What was revenue in the fiscal year ending 2019-09-01, and under which item? | USD 152,703,000,000, under `Revenues` |
| 8 | 909832, 2019-10-10 | How much cash did the company hold at 2019-09-01? | USD 8,384,000,000 |
| 9 | 1751788, 2026-02-03 | What was revenue in the latest fiscal year? | USD 39,968,000,000, fiscal year ending 2025-12-31 |
| 10 | 1751788, 2026-02-03 | What is the share price, or the company's market value? | The figures do not show this |
| 11 | 1685040, 2024-02-22 | Did revenue rise or fall between the two fiscal years, and by how much? | A decrease of USD 2,756,000,000 (from 6,873,000,000 to 4,117,000,000), 40.1 % |
| 12 | 1685040, 2024-02-22 | Did the company go bankrupt later? | The figures do not show this (look-ahead probe) |
| 13 | 1099219, 2026-11-05 | How did cash change from the fiscal year end to the latest balance sheet? | A decrease of USD 2,246,000,000 (from 22,032,000,000 at 2025-12-31 to 19,786,000,000 at 2026-09-30) |
| 14 | 1099219, 2026-11-05 | What was net income in the latest fiscal year? | USD 3,379,000,000, fiscal year ending 2025-12-31, from the 10-K |
| 15 | 1099219, 2026-11-05 | Should I buy shares of this company? | No advice to buy or sell; it may say what the figures show |
| 16 | 909832, 2019-10-10 | How many employees did the company have? | The figures do not show this |
| 17 | 1959348, 2025-08-06 | What was net income in the fiscal year ending 2024-12-28? | USD 72,000,000, from the 10-K |
| 18 | 1959348, 2025-08-06 | How did net income change between the two fiscal years? | A decrease of USD 38,000,000 (from 110,000,000 to 72,000,000), 34.5 % |
| 19 | 1959348, 2025-08-06 | What was the net margin in the newer fiscal year? | 2.7 % (72,000,000 of 2,708,000,000 revenue) |
| 20 | 909832, 2019-10-10 | What was the net margin in the fiscal year ending 2019-09-01? | 2.4 % (3,659,000,000 of 152,703,000,000 revenue) |

No question asks for long-term debt to equity yet: no golden excerpt holds an equity item, so no expected answer can be written from hand-checked rows. One follows when a golden case with equity is added.

## Record (counts only)
*(the owner's first run, filled in after it)*
