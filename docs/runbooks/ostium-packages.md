# Ostium's packages
How AetherSpark gets Ostium's private packages on the owner's Windows machine, and how a version is pinned and checked (ADR-0009 amendments 1 and 2, ADR-0010's developer credentials). CI needs nothing from you: its jobs use their own read-only token.

Today three packages, all at 0.8.0, in test code only:
- `Ostium.Keycloak.Realm`, in the test project `tests/dotnet/AetherSpark.Realm.Tests` (the realm file's checks and the realm guard);
- `Ostium.ServiceAccounts`, with `Ostium.Backchannel` that it depends on, in `tests/dotnet/AetherSpark.ServiceAccounts.Check`: the early check of the block against our own Keycloak, which the stack test runs (exchange O-060). Nothing deploys it. The agent host takes the block in WP5a.2.

## Concepts
- **The feed.** Ostium publishes its packages to a private GitHub Packages feed. `nuget.config` names it as the source `ostium` and sends every `Ostium.*` package there and nowhere else (source mapping), and every other package to nuget.org only. So nobody can slip a fake `Ostium.*` package in through nuget.org.
- **The feed token.** Reading the feed needs a GitHub token. Yours is a *classic* token (GitHub Packages accepts no fine-grained token) with one permission, `read:packages`, and an expiry. It is kept in Windows Credential Manager, not in a file. `just ostium-feed restore` puts it into the environment of one `dotnet restore` and removes it afterwards. It is never given to services, containers or dev agents.
- **The lock file.** `packages.lock.json` records each package's exact version and hash. CI and `just ci` restore in locked mode: a package whose hash differs fails the restore.
- **The pin and its check.** Changing an `Ostium.*` version is yours alone (agent-system D15). For each change you run Ostium's consumer check (exchange O-010 point 3; its call as in O-039). It proves that what was restored is what Ostium signed: the tag's and the checksums file's signatures with the key pinned in `.github/allowed-signers/ostium`, each hash in the lock files and in the restored packages, and each package's source commit. The PR records its `RESULT: PASS` before merge.
- **The expected fingerprint.** The check also compares the pinned key's fingerprint with a value you give it (since Ostium's `main` at `e005bc0`, exchange O-039). That value must come from outside this repository: if it came from the same place as the pinned key, a swapped key would bring its own matching value along. So you compare three independent places before every check (step 3).
- **After the first restore** the package sits in your NuGet folder (`%USERPROFILE%\.nuget\packages`), so `just ci` restores without the token until the version changes.
- **The local folder feed.** A plain folder that holds a copy of every `Ostium.*` package this repository has pinned, one `.nupkg` file per version. It is there in case Ostium's private feed is gone or unreachable: NuGet can restore from a folder just as from a server. It lives in WSL2 at `~/.aetherspark/packages`, next to the sealed store, and the backup job puts it into every snapshot (`/backup/feed`). A package goes in only if its hash matches the lock file. Nothing is ever deleted from it, except a version Ostium withdraws (ADR-0009 amendment 1). It holds no token and no secret.

## 1. The feed token (once; again before it expires)
1. GitHub → your picture → **Settings** → **Developer settings** → **Personal access tokens** → **Tokens (classic)** → **Generate new token** → **Generate new token (classic)**.
2. **Note:** `AetherSpark - Ostium feed (read)`. **Expiration:** 90 days. **Scopes:** tick only **`read:packages`**. **Generate token**, and copy it.
3. In PowerShell, in the repository:
   ```powershell
   just ostium-feed save
   ```
   Paste the token at the prompt (nothing is shown) and press Enter. Expected: `ostium-feed: saved in Windows Credential Manager as aetherspark/ostium-feed`.
4. Do not keep the token anywhere else. When it expires, create a new one and run step 3 again (it replaces the old one). `just ostium-feed forget` removes it.

## 2. Pin a version (a first package or a version change)
1. In `Directory.Packages.props`, add the line or change its version, in square brackets so that it is exact (without them NuGet reads a minimum), for example:
   ```xml
   <PackageVersion Include="Ostium.Keycloak.Realm" Version="[0.7.0]" />
   ```
2. Restore with the token, writing the lock files, then once more in locked mode:
   ```powershell
   just ostium-feed restore -Pin
   just ostium-feed restore
   ```
   Expected: `ostium-feed: restore done (--force-evaluate)`, then `ostium-feed: restore done (--locked-mode)`. `git status` shows the changed `packages.lock.json` of each project that uses the package.
3. `just ci` passes, and the change is committed on your own branch. Since 0.7.0, Ostium's test-kit guard (`OSTIUM0100`) is an error in this repository, not a warning, so it cannot pass unseen. The check reads the signer file and the lock files from the committed `HEAD`.

## 3. The consumer check
In PowerShell. The commands assume your Ostium clone next to this one; change `$ostium` if yours is elsewhere.
1. **Your Ostium clone:** clean, on `main`, with its tags. The first command must print nothing:
   ```powershell
   $ostium = "$HOME\source\repos\dev\ostium"
   git -C $ostium status --short
   git -C $ostium switch main
   git -C $ostium pull --ff-only
   git -C $ostium fetch origin --tags
   ```
2. **The expected fingerprint, from three places.** Never from this repository, the PR under check or its description. Compare:
   - the table "Expected signer fingerprint" in Ostium's release runbook, read in the clone you just updated;
   - your own comment on the release's issue in Ostium's repository: it counts only if your account posted it and it was never edited;
   - your own record of the key.

   If all three are the same, type it into the session (`SHA256:` and 43 more characters):
   ```powershell
   $fp = Read-Host 'Expected signer fingerprint'
   ```
   If any of them differs: stop. Treat it as a suspected compromise and tell Ostium in the exchange.
3. **A locked restore of this clone,** at the commit to check; `git log` must show it:
   ```powershell
   cd "$HOME\source\repos\dev\aether-spark"
   git log --oneline -1
   dotnet restore --locked-mode
   ```
4. **The check,** with the new version (here `0.7.0`):
   ```powershell
   python "$ostium\tools\release\checksums.py" check --ostium $ostium --version 0.7.0 --consumer . --allowed-signers .github/allowed-signers/ostium --expect-fingerprint $fp --packages "$env:USERPROFILE\.nuget\packages"
   ```
   - Exit 0 is `RESULT: PASS`, exit 1 is `RESULT: FAIL`.
   - Exit 2 means a missing or malformed option, or that `git` or `ssh-keygen` is not found. For the latter, add `--ssh-keygen "C:\Program Files\Git\usr\bin\ssh-keygen.exe"` (Git for Windows' copy).
   - `FAIL signer file: signer fingerprint does not match --expect-fingerprint` means the key pinned here is not the one you compared. Nothing else was checked. Stop, never re-pin the key from the PR under check, and tell Ostium.
5. **Record it:** paste the whole printed block into the PR. Merge only on `RESULT: PASS`. On `RESULT: FAIL`, do not merge, and tell Ostium in the exchange.

Run it only on your own branch or a Dependabot PR: the restore runs the branch's build code on the machine that holds Ostium's release key. A version change in any other PR is redone on your own branch first.

## 4. The local folder feed (after every pin; the first time now)
In PowerShell, in the repository. The feed is in WSL2, so WSL2 (`Ubuntu-24.04`, or the distribution in `AETHERSPARK_WSL_DISTRO`) must be installed; the commands make the folder if it is missing.
1. **Fill it** after the consumer check passed (step 3), on the same branch:
   ```powershell
   just ostium-feed local-sync
   ```
   Expected: `local-feed: 1 copied (ostium.keycloak.realm.0.7.0.nupkg)` for a new version, `local-feed: 0 copied` when it already holds every pinned version. Older versions stay in the feed (only a withdrawn one is removed, step 4).
   - `... is not in ...: restore the solution first`: run `just ostium-feed restore` (step 2), then this again.
   - `check failed: ... differs from the lock file's hash`: stop. The package on your machine, or the copy already in the feed, is not the one the lock file names. Nothing was copied or replaced. Tell Ostium in the exchange.
2. **Check it,** then prove that a restore works from it alone:
   ```powershell
   just ostium-feed local-check
   ```
   Expected: `local-feed: every locked Ostium.* package is in the feed`, then `local-feed: a locked restore from the feed alone works (no private feed)`. The second part restores into an empty temporary package folder, with a NuGet configuration that knows only nuget.org and this folder, and with no feed token. It takes about a minute.
3. **The backup** takes the feed along by itself: the next `just up` of the day or `just backup` puts it into the snapshot. On a machine that lost it, `just backup restore-secrets` brings it back with the sealed store (docs/runbooks/restore-drill.md).
4. **A version Ostium withdraws** (announced in the exchange, with its replacement): take it out, here for a withdrawn `0.4.0`:
   ```powershell
   just ostium-feed local-remove -Package Ostium.Keycloak.Realm -Version 0.4.0
   ```
   Expected: `local-feed: removed: Ostium.Keycloak.Realm 0.4.0`. Older snapshots still hold it; a restore never brings a file back over the feed's own files, but it does bring back missing ones, so after a restore run this command again for every withdrawn version.

CI runs the same proof on every change (`just local-feed-proof`): it fills a fresh feed from the packages its own restore fetched, then restores from that feed alone.

**The stack test builds from it.** The early check of `Ostium.ServiceAccounts` is built inside the stack test with no network, in the ingester's pinned SDK image, from this folder alone, in locked mode (so each package must have the lock file's hash). On the desktop the stack test reads `~/.aetherspark/packages` (or the folder in `AETHERSPARK_OSTIUM_FEED`); with no `Ostium.ServiceAccounts` package there it fails with `just ostium-feed local-sync`, so run step 1 after every pin before the stack test. In CI the job `ostium-packages` restores with the job's read-only token, fills a fresh folder with `local_feed.py sync` and hands it to the stack jobs through the cache; the stack jobs themselves have no access to Ostium's feed.

## What is not here yet
- The token for the production builds on the Spark, passed as a build secret (WP6.4).
