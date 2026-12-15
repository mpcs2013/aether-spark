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
   `verify-tag` must print `Good "git" signature …`. Check mode must end with `failed=0` and show only the `AETHERSPARK_BACKUP_MARKER=…` line in `stack.env` (deferred since `v0.2.2`). Anything else: stop early, as in step 0.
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
       --readonly 1 --max_execution_time 900 --max_memory_usage 4000000000 --time \
       --query "SELECT rule, count() AS n, uniqExact(accession_no) AS filings, uniqExact(cik) AS companies FROM research.anomalies_as_of(as_of = '2026-12-10 00:00:00.000') GROUP BY rule ORDER BY rule FORMAT PrettyCompactMonoBlock"
   ```
   Expected: the desktop's table in data-plane.md (5b, "On the desktop's real data"): 3, 6, 1,230, 17, 25 and 35 rows. Both machines hold the same 7,367,034 facts since the full reload, so a difference is a finding. The last line is the query's time in seconds (5b left the Spark's time open).
7. **The golden check, three times, timed:**
   ```bash
   for run in 1 2 3; do time bash tools/golden_check.sh; done
   ```
   Each run must end with `golden check: 36 ok, 0 failed`; `real` is its time. It runs as the stack's account from `stack.env`, with no network, against `/srv/taxonomies`.
8. **What to send back** (only these, no other output): whether `verify-tag` was good; check mode's last line, and whether it showed any change besides the backup marker's line (yes or no, never the diff itself: it can hold the host's settings); the `build exit` line; the image check's line; whether every service was healthy (or exited 0); the consistency check's line and exit code; the flagged rules' table and its time; each golden run's last line and `real` time; the intake temperature at its lowest and highest. The Record below gets outcomes and counts only, never raw output.

## 2. The checklist
Tick each line in the record pull request, with its evidence filled in.

- [ ] **CI green:** every job of the last pull request merged before the record, on amd64 and arm64 (`ci-result`). *Evidence:* the run's link and date.
- [ ] **D7, the golden set:** all 36 cases give exactly their expected rows and kept-out records. *Evidence:* the `golden-check` job on both architectures; `just golden` on the desktop (5c1b); the Spark's three runs (section 1, step 7).
- [ ] **D1, no look-ahead:** the stack test's point-in-time cases (made-up filings and a restatement) and its golden phase (34 filings, each asked at 70 moments) give exactly the expected answers. *Evidence:* `stack-test` on both architectures; the desktop stack test of 2026-12-13 (415 passed, 0 failed).
- [ ] **D2, run twice:** the stack test runs every job again and nothing changes (facts, kept-out records, D1's answers, the flagged rows). *Evidence:* `stack-test` on both architectures; the full reload of 2026-12-12 gave the same 7,367,034 facts on the desktop and the Spark.
- [ ] **Units, scale and sign:** the stored names of units (`xbrli:shares`, `iso4217:USD`, …), the scale and sign rules, and the flagged cases. *Evidence:* D9 in the stack test; the five rows of `expected-flagged.csv` (c11, c19-scale, c20, c21), reviewed by you before #214's merge; the Spark's flagged table equal to the desktop's (section 1, step 6).
- [ ] **The consistency check:** every fact matches its filing and its company. *Evidence:* the desktop on 2026-12-12 (0 mismatches, 5b); the Spark (section 1, step 5).
- [ ] **D11, the baseline, recorded:** in data-plane.md's D11 row: the Spark's full reload of 2026-12-12 (3,881 filings, 7,367,034 facts, 1 h 21 min of load, about 1,500 facts a second end to end) and the golden check's time on the Spark (the median of the three runs). *Evidence:* the record pull request's change to the row.
- [ ] **Your G5v sample:** at least one expected row from every case, checked by you against the filing (5c1b, data-plane.md decision 11). *Evidence:* the date and the number of cases you checked.

## Record
| Date | Item | Result |
|---|---|---|
