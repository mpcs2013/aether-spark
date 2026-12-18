# Gate G4 (P4a, data plane on CPU)
How you check, by hand, that the data plane gives the right facts at the right time, and how the Spark's run for it goes. The gate is the roadmap's ([03-roadmap.md](../03-roadmap.md), P4a); the tests it names are D1, D2, D7 and D11 in [data-plane.md](../architecture/data-plane.md) (section "Tests"), and the hand check is that note's decision 11 and its 5c design, choice 5.

## Concepts
- **What the gate says:** the golden tests are green; the point-in-time test proves that no answer looks ahead; the CPU baseline is recorded. In the design's names:
  - **D7, the golden set:** 36 real filings, cut to small excerpts, each with the rows it must give, checked by hand against the filing's own tables. Every case must give exactly its rows, no more and no fewer.
  - **D1, point in time:** asked "what did we know at moment X?", the store returns only what had been filed by X, and for a restated figure the version in force at X.
  - **D2, run twice, same result:** loading the same filings again changes nothing.
  - **D11, the baseline:** how fast the Spark parses and loads, written down so a later change that makes it slower is noticed. It is not the NFR-PERF-05 target (50,000 facts a second into ClickHouse), which WP5b.2 measures.
- **Why by hand:** the quant-validator agent that would check this comes with WP2.6. Until then you tick each line below yourself, with its evidence (decision 11).
- **Where the result goes:** the gate's record pull request ticks the lines below, fills in the Record at the end and adds "Gate G4: met on …" to the roadmap, as for Gate G3. You sign by approving and merging it.
- **What is not part of the gate:** Polars parity (D12, moved to the first step that uses Polars), NFR-PERF-05 (WP5b.2), filing text chunks (WP4.5) and the backup's extension to the data stores. The other tests (D3–D6, D8–D10, D13, D14) run in CI on every pull request and are covered by the first line of the checklist.

## 1. The Spark session
The Spark runs only a signed release, so this session starts with the tag that brings the golden check (`v0.2.4` or later). It needs no console: the role has not changed since `v0.2.3`. The build is a heavy job for the home infrastructure: announce it in exchange A-012 first, run it at night with the equipment room's door open, and stop at 28 °C at the intake.

Over SSH, in the root shell of [spark-host.md](spark-host.md) ("Ops sessions"). Steps 5 to 7 need this shell's settings (`$dc` and the stack's account from `stack.env`); after a dropped connection, open it again with the same four lines before going on:

```bash
sudo -i
cd /opt/aetherspark
set -a; . /etc/aetherspark/stack.env; set +a
dc="docker compose -f deploy/compose/stack/compose.yaml -f deploy/compose/stack/spark.yaml"
```

0. **The ops proxy:** `$dc --profile egress-ops up -d --wait egress-ops`. **Stopping early** at any step before the build: `$dc --profile egress-ops rm -sf egress-ops`, then `exit`, so the host does not keep its way out.
1. **The release** (spark-host.md, "A new release tag over SSH"):
   ```bash
   git -c http.proxy=http://172.30.20.2:3128 fetch --tags
   git checkout v0.2.4
   git -c gpg.ssh.allowedSignersFile=/etc/aetherspark/allowed_signers verify-tag v0.2.4
   deploy/ansible/run.sh --check --diff
   ```
   `verify-tag` must print `Good "git" signature …`. Check mode must end with `failed=0` and show only the `AETHERSPARK_BACKUP_MARKER=…` line in `stack.env` (deferred since `v0.2.2`). Anything else: stop early, as in step 0. *From `v0.2.5` (2026-12-18) on, that line is applied (spark-host.md, "A new release tag over SSH"): check mode must then end with `changed=0 failed=0`.*
2. **The build, with its output kept:**
   ```bash
   bash deploy/compose/stack/build.sh 2>&1 | tee /root/build-v0.2.4.log; echo "build exit ${PIPESTATUS[0]}"
   ```
   It removes the ops proxy whatever the outcome. It must end with `build exit 0` (the build's own status; `tee`'s would always be 0). Anything else: stop, no restart; the stack keeps running its old images.
3. **The pipeline's image holds the release's code:** the check in spark-host.md ("Does the pipeline's image hold the release's code?"). It must print `the pipeline image holds the checked-out code`; if it still differs after the rebuild that section names, stop, no restart.
4. **The restart:**
   ```bash
   systemctl restart aetherspark-stack
   systemctl status aetherspark-stack --no-pager
   $dc ps -a --format '{{.Service}} {{.Status}}'
   ```
   `active (exited)`; every service that keeps running `healthy`, and any that runs once and ends `Exited (0)`. `ps -a` also lists a service that failed to start, which plain `docker ps` would leave out. The restart also adds the flagged rules' view to ClickHouse (migration 0004, from 5b): the Spark has not had it yet.
5. **The consistency check** (read-only):
   ```bash
   bash deploy/compose/stack/check-consistency.sh; echo "exit $?"
   ```
   Expected: `every fact matches its filing and its company`, `exit 0`.
6. **The flagged rules on the Spark,** at 2026-12-10 00:00 UTC (read-only, counts only). The desktop's table was counted after every filing it held, the latest accepted on 2026-12-08, and the Spark's walk at 04:00 UTC on 12-10 found nothing new; so at that moment both machines hold the same filings. (Midnight of 12-09 in UTC would be too early: a filing accepted on the evening of 12-08 in New York is already 12-09 in UTC.)
   ```bash
   docker exec "$($dc ps -q clickhouse)" clickhouse-client --config-file /tmp/clickhouse/owner-client.xml \
       --readonly 1 --max_execution_time 900 --max_memory_usage 8000000000 \
       --max_bytes_before_external_group_by 4000000000 --time \
       --query "SELECT rule, count() AS n, uniqExact(accession_no) AS filings, uniqExact(cik) AS companies FROM research.anomalies_as_of(as_of = '2026-12-10 00:00:00.000') GROUP BY rule ORDER BY rule FORMAT PrettyCompactMonoBlock"
   ```
   Expected: the desktop's table in data-plane.md (5b, "On the desktop's real data"): 3, 6, 1,230, 17, 25 and 35 rows. Both machines hold the same 7,367,034 facts since the full reload, so a difference is a finding. The query's time in seconds comes first (5b left the Spark's time open). The whole view needs more memory than the consistency check's 4 GB: with that limit it stopped at 3.73 GiB on 2026-12-15 (`MEMORY_LIMIT_EXCEEDED`, nothing changed). ClickHouse may use 12 GB on the Spark (`spark.yaml`) and stops itself at 80 % of that, so the query gets 8 GB and spills its grouping to disk past 4 GB.
7. **The golden check, three times, timed:**
   ```bash
   for run in 1 2 3; do time bash tools/golden_check.sh; done
   ```
   Each run must end with `golden check: 36 ok, 0 failed`; `real` is its time. It runs as the stack's account from `stack.env`, with no network, against `/srv/taxonomies`.
8. **What to send back** (only these, no other output): whether `verify-tag` was good; check mode's last line, and whether it showed any change besides the backup marker's line (yes or no, never the diff itself: it can hold the host's settings); the `build exit` line; the image check's line; whether every service was healthy (or exited 0); the consistency check's line and exit code; the flagged rules' table and its time; each golden run's last line and `real` time; the intake temperature at its lowest and highest. The Record below gets outcomes and counts only, never raw output.

## 2. The checklist
Tick each line in the record pull request, with its evidence filled in.

*Gate G4's record (2026-12-15/16):* the evidence below is filled in; the last line is the owner's own check.

- [x] **CI green:** every job that ran, on amd64 and arm64 (`ci-result`). *Evidence:* #202's run of 2026-12-15 (run 49636579177), on the code of the record's base: #216 and #202 merged, #218 changed documents only. Both stack tests (25 min 47 s, 26 min 13 s), both image scans, the egress tests, the host-role test, the dev container and `just ci` passed; the golden check, outside that change's filter, ran in #216's run of the same day.
- [x] **D7, the golden set:** all 36 cases give exactly their expected rows and kept-out records. *Evidence:* the `golden-check` job on both architectures (#216's run of 2026-12-15, run 49629064963); `just golden` on the desktop (5c1b, 2026-12-13); the Spark's three runs on 2026-12-15 (`36 ok, 0 failed` each, `v0.2.4`).
- [x] **D1, no look-ahead:** the stack test's point-in-time cases (made-up filings and a restatement) and its golden phase (34 filings, each asked at 70 moments) give exactly the expected answers. *Evidence:* `stack-test` on both architectures (#202's run); the desktop stack test of 2026-12-13 (415 passed, 0 failed).
- [x] **D2, run twice:** the stack test runs every job again and nothing changes (facts, kept-out records, D1's answers, the flagged rows). *Evidence:* `stack-test` on both architectures (#202's run); the full reload of 2026-12-12 gave the same 7,367,034 facts on the desktop and the Spark.
- [x] **Units, scale and sign:** the stored names of units (`xbrli:shares`, `iso4217:USD`, …), the scale and sign rules, and the flagged cases. *Evidence:* D9 in the stack test (#202's run); the five rows of `expected-flagged.csv` (c11, c19-scale, c20, c21), reviewed by the owner before #214's merge; the Spark's flagged table at 2026-12-10 equal to the desktop's in every rule and column (2026-12-15).
- [x] **The consistency check:** every fact matches its filing and its company. *Evidence:* the desktop on 2026-12-12 (4,098 rows, 7,367,034 facts, 0 mismatches); the Spark on 2026-12-15 (4,099 rows, 7,369,632 facts, exit 0).
- [x] **D11, the baseline, recorded:** in data-plane.md's D11 row: the Spark's full reload of 2026-12-12 (3,881 filings, 7,367,034 facts, 1 h 21 min of load, about 1,500 facts a second end to end) and the golden check's time on the Spark, 24.3 s (the median of 24.265, 24.292 and 24.414 s). *Evidence:* this record's change to the row.
- [x] **Your G5v sample:** at least one expected row from every case, checked by you against the filing (5c1b, data-plane.md decision 11). *Evidence:* the owner's check on 2026-12-16: one row from each of the 35 cases with rows (c32 has none), each found in the filing itself, **35 of 35 matched** in value, period, unit and sign; in c19-scale, c20 and c21 the row the flag is about.

**Signed:** the owner, 2026-12-16, by approving and merging this record. **Gate G4 is met.**

## Record
| Date | Item | Result |
|---|---|---|
| 2026-12-15 | The Spark session (section 1), `v0.2.4` over SSH, 20:10–20:24 CET, intake 25.1 → 25.2 °C | **Passed.** The tag's signature good; check mode `failed=0`, only the deferred backup marker line; `build exit 0` (the build reused its cached layers); the image check matched; 17 services healthy |
| 2026-12-15 | Consistency check on the Spark | `exit 0`: 4,099 filing and company rows, 7,369,632 facts, no job queued or running. 2,598 facts and one row more than on 2026-12-12: the Spark's daily walks since |
| 2026-12-15 | Flagged rules on the Spark at 2026-12-10 00:00 UTC | Equal to the desktop's 5b table in every rule and column (3, 25, 17, 6, 35 and 1,230 rows); **3.2 s** (the desktop: 65 s, shared). The first try with a 4 GB limit stopped (`MEMORY_LIMIT_EXCEEDED`, nothing changed); step 6 now gives 8 GB |
| 2026-12-15 | Golden check on the Spark, three times | `36 ok, 0 failed` each; 24.265, 24.292 and 24.414 s: **D11's golden time 24.3 s** (median) |
| 2026-12-16 | The owner's G5v sample | **35 of 35 matched**: one expected row per case, found in the filing itself (value, period, unit, sign) |
| 2026-12-16 | **Gate G4** | **Met:** every line of the checklist ticked with its evidence |
