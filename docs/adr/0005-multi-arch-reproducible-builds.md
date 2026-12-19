# ADR-0005: Multi-arch, reproducible builds
- **Status:** Accepted · **Date:** 2026-10-03 · **Amendment** 2026-10-16 (native arm64 runners) · **Amendment 2** Accepted 2026-10-20 (Aspire AppHost without lock file) · **Amendment 3** Accepted 2026-10-31 (image scan policy) · **Amendment 4** Accepted 2026-11-21 (the pull request gate scoped to the images it changes; a daily run on main) · **Amendment 5** Accepted 2026-12-19 (distribution packages as floors, not exact versions)
## Decision
- All custom images built with `docker buildx` for `linux/arm64` (primary) and `linux/amd64` (dev). Before Spark arrives, arm64 builds run under QEMU; on Spark they build natively.
- Base images pinned by digest; .NET central package management with lock files; Python `uv.lock`.
- Image CVE scan with **Grype**, run from a digest-pinned image (fail on High/Critical with a fix available); every CI action and hook dependency pinned by commit SHA or digest. Aligned with Decisya ADR-0014/0015 (amended 2026-10-03, was Trivy). Dependabot for updates (same as Decisya; replaces Renovate).
- `.gitattributes` enforces LF for all text files (repo lives on Windows).
## Consequences
Slower arm64 builds on the PC (QEMU); acceptable until cutover.

## Amendment (2026-10-16) — native arm64 runners
arm64 builds and tests run on GitHub-hosted native arm64 runners (ADR-0004, roadmap WP2.5); QEMU is not used. Production images build natively on the Spark from a release tag. Replaces "before Spark arrives, arm64 builds run under QEMU" above, and the consequence "slower arm64 builds on the PC".

## Amendment 2 (2026-10-20) — Aspire AppHost without lock file
The Aspire AppHost SDK adds its dashboard and orchestration (DCP) packages for the platform the build runs on (`Aspire.Dashboard.Sdk.<rid>`, `Aspire.Hosting.Orchestration.<rid>`). A lock file written on Windows therefore fails the locked restore on the Linux amd64 and arm64 runners, and no single lock file fits all three. The first CI run on `main` failed this way.

- `AetherSpark.AppHost` restores without a lock file. Its direct package versions stay pinned by central package management; only its transitive graph is not locked.
- Every other .NET project keeps its lock file and the locked-mode restore.
- The AppHost must never reference an `Ostium.*` package, as ADR-0009 checks those hashes against the lock file. Its build stops with an error if one is added.
- Accepted because the AppHost is a development and `aspire publish` tool; it is not part of any deployed image.
- Rejected: explicit references for every platform (`SkipAddAspireDefaultReferences`), which downloads three platforms' packages on every restore and lets their build properties compete over which binary runs.

Revisit when Aspire offers a lock-file-friendly way to restore these packages, or if the AppHost ever ships inside a deployed image.

## Amendment 3 (2026-10-31, accepted) — image scan policy (#31)
In plain words: every image the repository builds or runs is checked for known vulnerabilities, on both architectures. A High or Critical finding stops the merge whether or not a fix exists, unless the owner has approved a dated exception for it.

- **Scanner:** Grype from a digest-pinned image (`deploy/images/grype.Dockerfile`, so Dependabot proposes its updates). Its database is downloaded at each run, and the report names Grype's version and the database date. Built images reach Grype as a saved archive, so Grype gets no access to the Docker socket.
- **Targets**, found in the tracked files, so a new one cannot skip the scan:
  - every Dockerfile or Containerfile (any name variant) is a build target in `deploy/images/targets.json`, or is excluded there with a reason; anything else fails the scan;
  - every `image` in any Compose file (block or flow style) must be pinned by digest, or be the local tag of an image the repository builds, or the scan fails; each pinned image is a target, test-only images included;
  - base images used only as build stages are covered through the images built from them.
  - Each target is scanned for `linux/amd64` and `linux/arm64`, built natively on that architecture's runner.
  - A result must be for that architecture, a pulled image's result for its pinned digest, and Grype must have detected a distribution (a target may opt out, for example a scratch image); otherwise the scan fails rather than counting an empty result as clean.
- **Fail rule:** any High or Critical finding fails, whatever its fix state (fixed, not fixed, won't fix, unknown), unless an exception covers it. The severity is Grype's (for OS packages, the distribution's rating). Medium and lower, including Unknown, are counted in the report, not failed; an unexpected severity value fails the scan. The rule is code with offline tests (`deploy/images/scan_policy.py`, standard library only), not Grype's ignore-file semantics.
- **Exceptions:**
  - **Where:** `deploy/images/exceptions.json`. The owner's merge of the pull request that adds or extends one is the approval; the pull request's description lists each added or extended exception. An agent may draft one; only the owner merges.
  - **Each names:** the advisory (CVE, GHSA or Go id; a finding's related ids match too), the target, the package, the reason, the issue, the approval date and an expiry at most 90 days later, and optionally the architectures.
  - **Lifecycle:**
    - an expired exception no longer covers its finding, so the finding fails again;
    - one that matches nothing on an architecture is reported, so that its `arches` are narrowed or it is removed;
    - one due within 14 days is reported.
  - **Fail closed:** a malformed file, or an exception for a target that is not scanned, fails the scan.
- **Runs:**
  - on every pull request that changes an image input (Dockerfiles, Compose files, the image folders, the scan itself or the workflows);
  - weekly on `main`;
  - by hand.
  - **Who sees a new advisory:** it fails the weekly run, not unrelated pull requests. GitHub notifies the user who last changed the schedule (the owner, who merges every change), and disables schedules in a public repository after 60 days without activity; the owner re-enables it then. The fix, a bump or an exception, is its own pull request.
- **Updates:** Dependabot proposes image updates weekly (the `docker` and `docker-compose` ecosystems, #46). Where upstream has no fixed release, AetherSpark may build the tool itself from its tagged source, as for gitleaks (#46).
- **Replaces:** in the decision above, "(fail on High/Critical with a fix available)". The alignment with Decisya now holds for its ADR-0015 item 3 as well.
- **Consequences:**
  - Good: an unfixed High or Critical no longer passes silently; every exception is visible, owned and dated.
  - Bad: exceptions need a review at least every 90 days; a vendor gap (a fixed library that no image release carries yet) needs an exception or an own build; each image-changing pull request adds a scan on both architectures.

## Amendment 4 (2026-11-21, accepted by the owner) — the pull request gate scoped to the images it changes; a daily run on main
In plain words: a pull request fails the image scan only for the images it changes. A new advisory against an image nobody touched shows up as a warning there, and fails the daily scan of `main` instead, where it is fixed once in its own pull request.

- **Why:** amendment 3 meant a new advisory to fail "the weekly run, not unrelated pull requests", but every pull request scanned and failed on every image. The scanner's database changes daily, so findings in images a pull request never touched blocked it: 5 of the 12 pull requests with a failed CI run among #100–#127 (#110, #113, #117, #118, #125), and #127's two image re-scans.
- **The gate:** on a pull request, the workflow lists the paths it changes (`git diff` against its base) and `deploy/images/scan_policy.py` (`--changed-files`) works out the targets it changes, on doubt counting a target as changed:
  - a change to the scan itself (`deploy/images/`, the scan's workflow) changes every target;
  - a build target: a change in its Dockerfile's folder or its context; for a context at the repository root, also any path the root `.dockerignore` admits, or that file (shared by all root-context images);
  - a pulled image: a change to a Compose file that names it.
  - High and Critical findings without a valid exception **fail** in those targets and are **warnings** (`WARN`, with the note that the daily run on main fails on them) in the others. Medium and lower, exceptions and their lifecycle reports are unchanged.
- **Runs** (replacing amendment 3's list):
  - on every pull request that changes an image input, gated as above;
  - **daily** on `main` (05:23 UTC), every target failing as before;
  - by hand, every target failing.
- **Who sees a new advisory:** the daily run fails; GitHub notifies the user who last changed its schedule (the owner, whose merge changes it). The fix, a bump or an exception, is its own pull request, as #126 was. Until it merges, pull requests that change the affected image fail on it, as they should.
- **Consequences:**
  - Good: an unrelated pull request is not blocked by a new advisory; new advisories surface within a day, not a week.
  - Bad: for up to a day a new advisory is only a warning on pull requests that do not change the image; seven scheduled runs a week instead of one (free while the repository is public; with the repository's move to private, part of that decision).

## Amendment 5 (2026-12-19, accepted by the owner) — distribution packages as floors, not exact versions
In plain words: an image asks for "at least this release" of a package from Alpine or Ubuntu, not for one exact release. A build then keeps working when the distribution replaces that release with a newer one, and the scan still checks what was actually installed.

- **Why:** Alpine and Ubuntu keep only the newest build of a package, and their amd64 and arm64 mirrors can differ for days. An exact pin breaks the build the day a newer build replaces it, on one architecture or both. From 2026-11-19 to 2026-12-19 this failed eight pull requests for reasons outside their change: #145 (libxml2), #149 (OpenSSL, Ubuntu ca-certificates and git), #168 (Ubuntu OpenSSL), #171 (nftables), #202 (krb5), #222 (sudo), #223 (busybox, on arm64 only) and #232 (krb5, the two mirrors differing). An exact pin never held back a release either: the old one was no longer offered.
- **The rule:**
  - A package installed from the distribution's own repositories, on top of a base image pinned by digest, is asked for as a **floor**: the lowest release that fixes the findings it was added for, or, for a package installed for its function, the release current when the line was written.
  - Alpine: `apk add "name>=FLOOR"`. Ubuntu: `apt-get install name`, then the build stops unless `dpkg --compare-versions` finds the installed release at or above the floor (`deploy/compose/egress/Dockerfile` shows the form).
  - A floor must be offered on both architectures. `just pin-check` checks floors as well as exact versions, and reports the release each architecture would install. It refuses an apt floor without the dpkg check, and `just ci` (`tests/python/test_pin_check.py`) fails if a tracked Dockerfile asks for a distribution package exactly.
  - Exact versions stay for everything else: base images (digest), tools downloaded from their project (version and SHA-256), NuGet and Python packages (lock files), and the Ostium packages (ADR-0009).
- **The cooldown** (7 days for a new version) applies to the versions we choose: a floor's value, a downloaded tool, a base image, a locked package. A newer distribution build that satisfies a floor is taken without a cooldown, because the distribution offers no older build to wait on.
- **Raising a floor** is a version choice, so the owner approves it, as before. The floors set on 2026-12-19 are the exact versions they replaced, so no version changed that day.
- **Replaces:** the exact package versions in the images' Dockerfiles. The decision's "reproducible builds" now means: the same inputs except the distribution's newest builds at or above each floor.
- **Rejected:** Ubuntu's dated snapshot archive, which gives exact reproducibility for Ubuntu only (Alpine has none, and `snapshot.ubuntu.com` does not serve the arm64 ports archive) and adds a host to the build's egress list.
- **Consequences:**
  - Good: the drift failures above no longer happen; a security update from the distribution reaches the next build without a pull request.
  - Bad: two builds of the same commit can carry different package builds. The image scan still checks every build, and the build log is the record of what was installed: apk prints each package it adds or upgrades with its release, and the Ubuntu images print each package against its floor. A distribution update that breaks something arrives without a cooldown; the stack test is the check.
