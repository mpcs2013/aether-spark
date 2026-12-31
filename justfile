set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

# Members of the uv workspace are not dependencies of the root, so sync them all
uv := "uv run --all-packages"

# List the recipes
default:
    @just --list

# Recipes named in the docs whose work package has not landed yet fail loudly
[private]
pending wp what:
    {{ error("not implemented yet: " + what + " (" + wp + ")") }}

# Lint, type-check, build and test everything (Gate G2 also needs GitHub Actions, WP2.5)
ci: dotnet-ci local-feed-proof py-ci

# The local folder feed alone (WP3.5, ADR-0009 amendment 1): Ostium.* synced into a fresh feed from
# NuGet's folder, then a locked restore with it as the only source of Ostium.* (no private feed)
local-feed-proof:
    {{ uv }} python -I deploy/packages/local_feed.py prove-ci

# Python: lint, format check, strict type check, tests
py-ci:
    {{ uv }} python -I contracts/generate.py --check
    {{ uv }} ruff check
    {{ uv }} ruff format --check
    {{ uv }} mypy contracts src/python deploy/backup deploy/ca deploy/compose deploy/host deploy/images deploy/keycloak deploy/packages deploy/secret-store tests/python tests/stack tools/pin_check.py
    {{ uv }} pytest

# .NET: locked restore, build (warnings are errors), tests
dotnet-ci:
    dotnet restore AetherSpark.slnx --locked-mode
    dotnet build AetherSpark.slnx --no-restore
    dotnet test --solution AetherSpark.slnx --no-build

# Ostium's private feed on Windows (docs/runbooks/ostium-packages.md): save | restore [-Pin] | forget
# | local-sync | local-check | local-remove -Package ID -Version V (the local folder feed in WSL2)
[windows]
ostium-feed *args:
    powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File tools/ostium-feed.ps1 {{ args }}

# Python: apply formatting and safe lint fixes
py-fix:
    -{{ uv }} ruff check --fix
    {{ uv }} ruff format

# Every apk/apt version pin in the tracked Dockerfiles, checked against the package indexes for
# amd64 and arm64 (docs/runbooks/dev-setup.md, "Package pins"). Needs the network; run it before
# pushing a pin
pin-check *files:
    {{ uv }} python -I tools/pin_check.py {{ files }}

# Use the repo's git hooks (gitleaks pre-commit); once per clone
hooks:
    git config core.hooksPath .githooks

# Bring the stack up: secrets, CA, certificates, services (compose-base.md; WSL2 or the Spark)
[unix]
up:
    bash deploy/compose/stack/up.sh

# Stop the stack and empty the in-memory secrets folder; volumes stay
[unix]
down:
    bash deploy/compose/stack/down.sh

# The CA (docs/runbooks/certificates.md): status | root | renew-intermediate | init | configure
[unix]
ca *args:
    python3 -I deploy/ca/ca.py {{ args }}

# Keycloak's administrators (docs/runbooks/keycloak-admin.md): setup USERNAME (once per stack).
# These recipes do not echo their command line: it would print the administrator's name
[unix]
keycloak *args:
    @python3 -I deploy/keycloak/admin.py {{ args }}

# Keycloak break-glass: a new temporary administrator when none can sign in (keycloak-admin.md)
[unix]
keycloak-break-glass username:
    @bash deploy/keycloak/break-glass.sh {{ username }}

# The backup job (docs/architecture/backup-job.md): run | key-add | snapshots | prove-append-only.
# `just up` runs it once a day by itself
[unix]
backup *args="run":
    bash deploy/backup/backup.sh {{ args }}

# Fill the taxonomy store in an ops session (docs/runbooks/taxonomies.md; after `just up`)
[unix]
taxonomies:
    bash deploy/compose/stack/taxonomies.sh

# Every failed pipeline job back to the queue, after a pipeline change (data-plane.md; after `just up`)
[unix]
retry-failed:
    bash deploy/compose/stack/retry-failed.sh

# Once after 4c1: every stored filing's filers from its SEC header, its contract to version 2
# (data-plane.md, 4c; after `just up`; about 16 minutes of SEC requests at the walk's pace)
[unix]
filers-backfill:
    bash deploy/compose/stack/filers-backfill.sh

# The listed filings loaded again under the current rules, once, by name (data-plane.md, 4c2; after
# `just up`): checks, raw files hashed, facts and anomaly records deleted, jobs queued (reload.sh);
# `just reload --all` for every filing whose job has ended (5a)
[unix]
reload list:
    bash deploy/compose/stack/reload.sh {{ quote(list) }}

# Every fact checked against its filing and its company, read-only (data-plane.md, 5b; after
# `just up`, and after a reload or retry once the queue is empty): exit 0 matches, 1 mismatches
[unix]
check-consistency:
    bash deploy/compose/stack/check-consistency.sh

# fetch: one run of the price job, the full history or an increment by what the price store holds
# (prices.md, section 1; after `just up` and `just secrets enter price-api-key`); counts in logs/.
# purge: every licensed price on this machine deleted, as the price licence asks at its end
# (prices.md, decision 3; after `just up`): the price store, the price folder, a store copy a restore
# set aside and the reports that show prices, each confirmed; a dated record in logs/
[unix]
prices command:
    bash deploy/compose/stack/prices.sh {{ if command == "fetch" { "fetch" } else if command == "purge" { "purge" } else { error("prices: the command is fetch or purge") } }}

# The arguments' characters are checked here too, before any shell sees them (brief.sh checks their
# exact form). A CIK or today's ticker, and YYYY-MM-DD (the end of that day in New York) or nothing
# (now); read-only, no log of its own; its output is the owner's only (ADR-0015).
# One company's figures as known on a date, each with its source (research-brief.md)
[unix]
brief who when="":
    bash deploy/compose/stack/brief.sh {{ if who =~ '^[A-Za-z0-9.-]{1,10}$' { quote(who) } else { error("brief: not a CIK or a ticker") } }} {{ if when == "" { "" } else if when =~ '^[0-9TZ:.-]{1,30}$' { quote(when) } else { error("brief: not a date or a moment") } }}

# Every company's standard figures as known on a date, growth, margins and debt-to-equity, filtered
# by criteria given as name=value (asof, revenue, growth, margin, de, members, sort), into a report
# in your own folder, never the repository (screener.md; the report is the owner's only,
# ADR-0015); `just screen gaps=only` counts instead what the house mapping misses, on the terminal.
# The criteria's characters are checked here too, before any shell sees them (screen.sh checks
# each)
[unix]
screen *criteria:
    bash deploy/compose/stack/screen.sh {{ if criteria == "" { "" } else if criteria =~ '^[a-z]{2,7}=[A-Za-z0-9.-]{1,20}( [a-z]{2,7}=[A-Za-z0-9.-]{1,20}){0,6}$' { criteria } else { error("screen: criteria are name=value, for example growth=5 margin=15") } }}

# The golden set's excerpt tool in the hardened pipeline image (data-plane.md, 5c): `survey`, or
# `excerpt <contracts file> [case ...]`; it parses untrusted filings, never outside that image
[unix]
golden-excerpt +args:
    bash tools/golden_excerpt.sh {{ args }}

# The golden set's taxonomy closure from the store, in the pipeline image; writes
# tests/golden/taxonomy/ with the SEC-hosted files (data-plane.md, 5c)
[unix]
golden-closure:
    bash tools/golden_closure.sh

# The golden check: every golden excerpt through the pipeline, compared with its expected rows, in
# the pipeline image (data-plane.md, 5c; test D7); one case, or all
[unix]
golden *case:
    bash tools/golden_check.sh {{ if case == "" { "" } else { quote(case) } }}

# The stack end to end: tests C3, C3b, C5, C9a, C9b, C10 so far, C11 (tests/stack/run.sh; ~20 minutes)
[unix]
stack-test:
    bash tests/stack/run.sh

# Ops proxy for owner-started pull jobs: `just egress-ops up`, then `just egress-ops down` (egress.md)
egress-ops action:
    docker compose -f deploy/compose/egress/compose.yaml --profile egress-ops {{ if action == "up" { "up -d --wait egress-ops" } else if action == "down" { "rm -sf egress-ops" } else { error("egress-ops: up or down") } }}

# Egress tests, layers 1 and 2 (tests/egress/run.sh; needs Docker and internet access)
[unix]
egress-test:
    bash tests/egress/run.sh

# Egress layer 3: installs the host rules and tests all layers (Linux with Docker Engine: CI, the Spark)
[linux]
egress-test-layer3:
    sudo bash tests/egress/layer3.sh

# Spark host rules in a lab container (tests/egress/host-lab.sh; needs Docker; AS_LAB_KEEP=1 keeps it)
[unix]
host-lab:
    bash tests/egress/host-lab.sh

# Spark host role in a container with systemd (tests/host-role/run.sh; needs Docker; about 4 minutes)
[unix]
host-role-test:
    bash tests/host-role/run.sh

# Egress lints L1-L3 (tests/egress/lint.sh; needs Docker; root for the rule load, so sudo on Linux)
[linux]
egress-lint:
    sudo bash tests/egress/lint.sh

# On Windows through Git Bash, not the WSL `bash` shim, so the tests use Docker Desktop

# The stack's recipes run in WSL2 from PowerShell too: its in-memory secrets folder, age and the dev
# key live there. `--cd` starts in this repository (plain `wsl` would start in the current folder).
wsl := "wsl -d " + env_var_or_default("AETHERSPARK_WSL_DISTRO", "Ubuntu-24.04") + " --cd '" + justfile_directory() + "' -- just"

# Bring the stack up, in WSL2 (compose-base.md)
[windows]
up:
    {{ wsl }} up

# Stop the stack and empty the in-memory secrets folder, in WSL2; volumes stay
[windows]
down:
    {{ wsl }} down

# The CA, in WSL2 (docs/runbooks/certificates.md): status | root | renew-intermediate | init | configure
[windows]
ca *args:
    {{ wsl }} ca {{ args }}

# Keycloak's administrators, in WSL2 (docs/runbooks/keycloak-admin.md): setup USERNAME
[windows]
keycloak *args:
    @{{ wsl }} keycloak {{ args }}

# Keycloak break-glass, in WSL2 (keycloak-admin.md)
[windows]
keycloak-break-glass username:
    @{{ wsl }} keycloak-break-glass {{ username }}

# The backup job, in WSL2 (backup-job.md): run | key-add | snapshots | prove-append-only
[windows]
backup *args="run":
    {{ wsl }} backup {{ args }}

# Fill the taxonomy store in an ops session, in WSL2 (docs/runbooks/taxonomies.md; after `just up`)
[windows]
taxonomies:
    {{ wsl }} taxonomies

# Every failed pipeline job back to the queue, in WSL2 (data-plane.md; after `just up`)
[windows]
retry-failed:
    {{ wsl }} retry-failed

# Once after 4c1, in WSL2: every stored filing's filers (data-plane.md, 4c; after `just up`)
[windows]
filers-backfill:
    {{ wsl }} filers-backfill

# The listed filings loaded again, in WSL2 (data-plane.md, 4c2; after `just up`; a path relative to
# the repository, with forward slashes; or --all)
[windows]
reload list:
    {{ wsl }} reload {{ quote(list) }}

# Every fact checked against its filing and its company, in WSL2 (data-plane.md, 5b; after `just up`)
[windows]
check-consistency:
    {{ wsl }} check-consistency

# The price job's run (fetch) or every licensed price on the desktop deleted (purge), in WSL2
# (prices.md, section 1 and decision 3; after `just up`)
[windows]
prices command:
    {{ wsl }} prices {{ if command == "fetch" { "fetch" } else if command == "purge" { "purge" } else { error("prices: the command is fetch or purge") } }}

# The arguments' characters are checked here, before PowerShell and WSL's shell see the line.
# One company's figures as known on a date, in WSL2 (research-brief.md; the owner's only, ADR-0015)
[windows]
brief who when="":
    {{ wsl }} brief {{ if who =~ '^[A-Za-z0-9.-]{1,10}$' { quote(who) } else { error("brief: not a CIK or a ticker") } }} {{ if when == "" { "" } else if when =~ '^[0-9TZ:.-]{1,30}$' { quote(when) } else { error("brief: not a date or a moment") } }}

# The screener, in WSL2 (screener.md; the owner's only, ADR-0015): the criteria's characters are
# checked here, before PowerShell and WSL's shell see the line. The report lands in your WSL home;
# the command prints the folder's address for Firefox
[windows]
screen *criteria:
    {{ wsl }} screen {{ if criteria == "" { "" } else if criteria =~ '^[a-z]{2,7}=[A-Za-z0-9.-]{1,20}( [a-z]{2,7}=[A-Za-z0-9.-]{1,20}){0,6}$' { criteria } else { error("screen: criteria are name=value, for example growth=5 margin=15") } }}

# The golden set's excerpt tool, in WSL2 (data-plane.md, 5c; a contracts file path relative to the
# repository, with forward slashes)
[windows]
golden-excerpt +args:
    {{ wsl }} golden-excerpt {{ args }}

# The golden set's taxonomy closure, in WSL2 (data-plane.md, 5c)
[windows]
golden-closure:
    {{ wsl }} golden-closure

# The golden check, in WSL2 (data-plane.md, 5c; test D7)
[windows]
golden *case:
    {{ wsl }} golden {{ if case == "" { "" } else { quote(case) } }}

# The stack end to end, in WSL2 (tests/stack/run.sh; ~20 minutes)
[windows]
stack-test:
    {{ wsl }} stack-test

# Egress tests, layers 1 and 2 (tests/egress/run.sh; needs Docker and internet access)
[windows]
egress-test:
    & "$env:ProgramFiles\Git\bin\bash.exe" tests/egress/run.sh

# Spark host rules in a lab container (tests/egress/host-lab.sh; needs Docker Desktop)
[windows]
host-lab:
    & "$env:ProgramFiles\Git\bin\bash.exe" tests/egress/host-lab.sh

# Spark host role in a container with systemd (tests/host-role/run.sh; needs Docker Desktop)
[windows]
host-role-test:
    & "$env:ProgramFiles\Git\bin\bash.exe" tests/host-role/run.sh

# Egress lints L1-L3 (tests/egress/lint.sh; needs Docker; the host-rule load runs in CI only)
[windows]
egress-lint:
    & "$env:ProgramFiles\Git\bin\bash.exe" tests/egress/lint.sh

# Generate (or with --check, check) the shared types from contracts/ (ADR-0002 rule 2): C# records
# and Pydantic models
contracts *args:
    {{ uv }} python -I contracts/generate.py {{ args }}

# Secrets (ADR-0010, docs/runbooks/secrets.md): generate | enter NAME | rotate NAME | unseal | clear
# | check RENDERED... The sealed store, the dev key and the in-memory folder live in WSL2 (or on the Spark)
[unix]
secrets *args:
    python3 -I deploy/secret-store/secret_store.py {{ args }}

# Secrets, in WSL2 (docs/runbooks/secrets.md): Windows' Python would make a second store and key
[windows]
secrets *args:
    {{ wsl }} secrets {{ args }}

# Stop all agent runs (ADR-0019)
agents-off: (pending "WP5a.5" "agents-off")

# Prune Docker build cache and dangling images (weekly, roadmap storage rules)
clean:
    docker builder prune -f
    docker image prune -f

# Build the dev container and run `just ci` inside it (CLI path; VS Code: Reopen in Container)
container-ci:
    docker build -t aetherspark-dev .devcontainer
    docker run --rm -v "{{ justfile_directory() }}:/workspace" -w /workspace aetherspark-dev sh -c "git config --global --add safe.directory /workspace && just ci"
