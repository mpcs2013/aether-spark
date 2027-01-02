# Secrets — runbook (WP3.3)

How AetherSpark's secrets are created, sealed, opened into memory and rotated on the desktop. The rules are [ADR-0010](../adr/0010-secrets-sops-age.md) and the design note's "Secrets" section ([compose-base.md](../architecture/compose-base.md)); the Spark's production store follows with WP6.4.

**In plain words.** Every password the stack needs is made by a machine, never typed. It is stored sealed (encrypted with `age`) and opened only into a folder that lives in memory, just before the stack starts; that folder disappears when the stack stops or WSL restarts. Git holds only the list of names.

## What lives where (desktop)
| What | Where | Notes |
|---|---|---|
| The list (manifest): names, consumers, rotation, generator rule | `deploy/secrets.manifest.json` in git | No values |
| Sealed values | WSL2: `~/.aetherspark/secrets/dev/<name>.age` | Encrypted to the dev key |
| The dev key | WSL2: `~/.aetherspark/keys/dev.key`, mode 0600 | Opens dev values only, never production ones |
| Opened values | WSL2: `$XDG_RUNTIME_DIR/aetherspark/secrets/<name>`, folder 0700, files 0400 | In memory (tmpfs); gone after `clear` or `wsl --shutdown` |

**The dev key has an off-line copy** (from WP3.4, [backup-job.md](../architecture/backup-job.md)), kept with the recovery sheet: with it, a lost desktop is restored from the backup with the same CA and data. Only if both the key and its copy are lost, run `generate` again and reset the dev stack's volumes (the CA and the databases were made with the old values). Nothing from the desktop is ever used on the Spark.

## One-time setup in WSL2 (Ubuntu 24.04)
Run in a WSL2 terminal (`wsl -d Ubuntu-24.04`):

```bash
sudo apt-get update && sudo apt-get install -y age just
```

`sudo` asks for your WSL password. `age` seals and opens the values; `just` runs the recipes. Docker comes from Docker Desktop's WSL integration (Settings → Resources → WSL integration).

**The keys are classic age keys** (`age1…`, 62 characters, X25519), which every age version opens; Ubuntu 24.04's age is 1.1.1. From age 1.3 on, `age-keygen` makes a post-quantum hybrid key by default (`age1pq1…`, about 1,950 characters) unless given `-pq=false`. The store asks for the classic key itself where its `age-keygen` offers the flag, and refuses to seal to a key that is not classic. So a key you make by hand with age 1.3 or later (`age --version`) needs `age-keygen -pq=false`.

**Prove the in-memory folder once** on this machine (and after Docker Desktop or WSL updates):

```bash
bash tests/secret-store/desktop-proof.sh
```

Every line must say `PASS`. Then, in PowerShell, `wsl --shutdown`, open WSL again, and:

```bash
bash tests/secret-store/desktop-proof.sh --after-restart
```

It must say `PASS  5b`. The proof never prints a secret.

## Everyday commands (WSL2, in the repository)
| Command | What it does |
|---|---|
| `just secrets generate` | Creates every secret in the manifest that the store lacks, sealed; creates the dev key on first use. Changes nothing that exists |
| `just secrets unseal` | Opens every secret into the in-memory folder (refuses if that folder is not memory-backed) |
| `just secrets clear` | Empties and removes the in-memory folder |
| `just secrets rotate <name>` | Replaces one generated secret's value; then `unseal` and restart the services that read it |
| `just secrets enter <name>` | Asks for an *entered* secret's value twice, without showing it, checks its form and seals it, replacing an earlier value. Terminal only: a pipe or a file is refused |
| `just secrets check <rendered.json>` | CI's check: the manifest and the rendered Compose agree |

From PowerShell, `just secrets …` forwards to WSL2 (the distribution in `AETHERSPARK_WSL_DISTRO`, default `Ubuntu-24.04`), as `just up` does. The tool itself refuses every command but `check` under Windows' Python: it would make a second store and dev key in the Windows home folder.

`just up` and `just down` call `generate`, `unseal` and `clear` themselves (from WP3.1's first services). Until an entered secret has a value, `unseal` leaves it out, with every file built from it, and names it; the stack starts without it.

**Entered secrets** (ADR-0010 notes of 2026-11-11 and 2026-11-19) are values another party issues, today the backup login from the home infrastructure (exchange A-015), or the owner's own values that must stay out of the repository, today the SEC contact. Type them from the password manager's entry; each kind has a fixed form, and anything else is refused without the value being shown:

| Kind | Allowed |
|---|---|
| `name` | 1–64 letters, digits, `.`, `_`, `-` |
| `password` | 12–256 printable characters without spaces (percent-encoded wherever it goes into an address) |
| `address` | `host:port`: a name or IPv4 address, then the port |
| `path` | segments of letters, digits, `.`, `_`, `-`, separated by `/`; no leading `/`, no `..` |
| `contact` | one email address: letters, digits and `.`, `_`, `%`, `+`, `-` before the `@`, a domain with at least one dot after it; no space, quote or line break (it goes into a request header) |
| `api-key` | 8–128 letters, digits, `_` and `-` (it goes into an address's query, so nothing that needs escaping or could add a parameter) |

**The SEC contact** (`sec-user-agent-contact`, kind `contact`; data-plane.md, decision 8): the email address the ingester declares to the SEC in its User-Agent (`AetherSpark <address>`), as the SEC's fair-access rules require. It is personal data: never in the repository, a log or a trace; CI uses a dummy. Until it is entered, `just up` starts everything but the ingester and says so (a missing secret file would become a root-owned folder in the container). Enter it once, in WSL2 or from PowerShell, then `just up`:

```
just secrets enter sec-user-agent-contact
```

**The price provider's key** (`price-api-key`, kind `api-key`; prices.md, section 1): read by the price job only, sent in the address's query (the one way the provider documents), never printed. For the proof of concept it is the provider's published sample key; later the owner's own key from the paid plan, entered the same way over the earlier value. Until it is entered, `just prices fetch` fetches nothing and names this command. A suspected leak: rotate the key at the provider, enter the new one, and tell the provider in writing, as its terms ask.

```
just secrets enter price-api-key
```

## Adding a secret
1. Add an entry to `deploy/secrets.manifest.json`:
   - `name`: lower-case, the file name the service sees under `/run/secrets/`;
   - `consumers`: the Compose services allowed to read it; a tool on the host that reads it from the in-memory folder is named `host:<tool>` (for example `host:keycloak-admin`), and a secret read only by host tools needs no Compose file;
   - `rotation_days`: optional;
   - exactly one of `generator` (`{"type": "random", "bytes": 32}`, at least 16 bytes); `entered` (`{"kind": "name"}`, or `password`, `address`, `path`, `contact`, `api-key`); or `derived`, a file built from generated or entered secrets, such as `"db-password={keycloak-db-password}\n"`. In a derived file, `{name|url}` percent-encodes the value, for a login inside an address.
2. In the Compose file: a top-level secret with the same name and `file:` in the in-memory folder; only its consumers list it.
3. The lint refuses any other source, and CI's check refuses a secret outside the manifest or an entry nobody uses.

## Rules that never bend
- **No value on screen, in a file on disk, in an argument or in an environment variable.** Images that cannot read a file get a configuration file from the in-memory folder instead (Keycloak: `--config-file`).
- **Every service that reads a secret runs as the stack's user** (on the desktop, your WSL user, uid 1000), because the files are 0400 and belong to that user; each file is mounted only into its own service.
- **Hand-made secrets are only these:** the age keys, the Keycloak break-glass password and entered secrets (ADR-0010 change 3 and its note of 2026-11-11).

## When something is wrong
| Situation | What you see | What to do |
|---|---|---|
| Docker, the desktop or WSL restarted while the stack was up (no `just down` before; applying Docker Desktop's settings restarts Docker too) | `just up` (before its lock, since 2027-01-02; at unseal before), the backup job, `just prices purge`, or `just down` (at clear) stops: `… holds folders Docker created where the secret files belong …`, then the command to run. If the folder Docker made holds no secrets folder, the message reads `… cannot be made or written by <you> …`, with the same command | The folders are empty and hold no secret. Run the command the message gives, which removes the folder it names as root: on the desktop from PowerShell (`wsl -d <your distribution> -u root -- rm -r '<the folder>'`), on the Spark with `sudo`. Then `just up` again, or nothing more after `just down`. Habit: `just down` before you shut down or restart the desktop, leave it for the night, or change Docker Desktop's settings |

Why it happens: the in-memory folder is empty after a restart of WSL or Docker. Docker then created an empty root-owned folder at each missing secret file's path, and often the folder above them too. Since 2026-11-09 the services that read secrets no longer restart by themselves (`restart: "no"`), yet on 2026-11-10 Docker still made the folders for exactly those services' secrets at its restart, while they stayed stopped; the cause is not known. So the message names the topmost such folder, and removing it is enough. On 2027-01-02, after a restart of the desktop, Docker made them again, 5 seconds after WSL started and before any container did; `just up` then stopped at the stack's lock, which lives beside the secrets folder, with a bare `Permission denied` (the lock came with cutover stage 2, after the message). The lock's folder is now checked first (`images.sh`, `stack_lock_ready`; `secret_store.py ready`).

## Concepts
- **age:** a small encryption tool. A key pair: the public half seals, the private half (the dev key) opens.
- **tmpfs:** a folder in memory. Nothing written there reaches a disk; a restart empties it.
- **Manifest:** the list of secrets by name and purpose; safe to publish because it holds no values.
