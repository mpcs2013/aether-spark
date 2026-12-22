# Certificates — runbook (WP3.1)

How AetherSpark's own certificate authority (CA) is made, watched, renewed and trusted on the desktop. The design is the "Certificates" section of [compose-base.md](../architecture/compose-base.md); the secrets it uses are in [secrets.md](secrets.md). The Spark gets its own CA, for `*.aether.home.arpa`, with WP6.4.

**In plain words.** Every connection inside the stack is encrypted, and every program checks who it is talking to. For that, each service holds a certificate: a signed note saying "I am `postgres-auth.svc.aether.localhost`". AetherSpark signs these notes itself with step-ca, so nothing internal is ever announced to a public CA. The CA's certificates may vouch only for names under `aether.localhost`, so even a stolen CA key cannot fake `github.com` to a client that checks this limit. Certificates last 24 hours and are renewed automatically. A short life means a stolen certificate is soon useless; the price is that renewal must keep working, which the tests prove.

## What lives where (desktop)
| What | Where | Notes |
|---|---|---|
| Root certificate (10 years) | Docker volume `aetherspark_step-ca`, `certs/root_ca.crt` | Public; the one certificate browsers and clients trust |
| **Root key** | WSL2: `~/.aetherspark/secrets/dev/step-ca-root-key.age` | Sealed with the dev key, never in the volume. Needed only to sign a new intermediate |
| Intermediate certificate (1 year) | volume, `certs/intermediate_ca.crt` | Signs the 24-hour certificates every day |
| Intermediate key | volume, `secrets/intermediate_ca_key` | Encrypted with the secret `step-ca-password` |
| step-ca's configuration | volume, `config/ca.json` | Written by `deploy/ca/ca.py`: name rules, provisioners. No password in it |
| postgres-auth's certificate and key | volume `aetherspark_postgres-auth-tls` | Written by the bootstrap step, then by its renewer; postgres-auth reads them read-only and re-reads them every hour |
| postgres-data's certificate and key | volume `aetherspark_postgres-data-tls` | The same for the data Postgres (P4a, [data-plane.md](../architecture/data-plane.md)) |
| ClickHouse's certificate and key | volume `aetherspark_clickhouse-tls` | The same, with `clickhouse-renewer`; ClickHouse re-reads them on its hourly configuration reload |
| Keycloak's certificate and key | volume `aetherspark_keycloak-tls` | The same, with `keycloak-renewer`; Keycloak re-reads them every hour itself |
| Traefik's certificates | Traefik's memory (tmpfs) | Ordered from step-ca at every start, renewed by Traefik |
| `nas-backup`'s password | WSL2: `~/.aetherspark/secrets/dev/step-ca-nas-backup.age` | Made by `ca configure` and sealed beside the root key, outside the secrets manifest, so `unseal` (the boot service's too) never opens it. Only `ca sign-request` does (the NAS's certificate, below) |

The root key exists unencrypted only for a moment: in a throw-away container's in-memory folder and in the tool's memory, on its way into `age`. It never touches a disk unencrypted.

## Everyday (in the repository)
In PowerShell or in WSL2: from PowerShell, these `just` commands run in WSL2 by themselves (in the distribution `Ubuntu-24.04`; another one through the variable `AETHERSPARK_WSL_DISTRO`).

| Command | What it does |
|---|---|
| `just up` | Opens the secrets into memory, creates the CA on first use, gives each service a certificate if it has none, an expired one or one past its renewal point, starts everything and waits until healthy |
| `just down` | Stops the stack and empties the in-memory secrets folder. Volumes, so the CA, stay |
| `just ca status` | The intermediate's remaining days and the root's fingerprint; exit 1 below 60 days |
| `just ca root` | Prints the root certificate (for the trust steps below) |
| `just ca sign-request nas-backup FILE` | Signs the NAS's certificate request (below); on the Spark `python3 -I deploy/ca/ca.py sign-request nas-backup FILE` |
| `just stack-test` | Tests C3, C3b, C5 (postgres-auth, postgres-data, ClickHouse, Keycloak), C9a, C9b, C10 (what exists so far) and C11 in a throw-away copy of the stack (about 20 minutes; needs port 443, so `just down` first) |

`just up` prints `ca status` at the end. Below 60 days it says so: renew the intermediate (below).

## Trust the root in your browsers (desktop, once per CA)
Only needed when you open a stack page in a browser (Gate G3's sign-in, PR 6); the stack itself does not need it. Do it on Windows, where the browsers run.

1. In PowerShell, in the repository, save the root certificate and show its fingerprint:

   ```powershell
   just ca root > "$env:USERPROFILE\Downloads\aetherspark-dev-root.crt"
   just ca status
   (Get-PfxCertificate "$env:USERPROFILE\Downloads\aetherspark-dev-root.crt").GetCertHashString('SHA256').ToLower()
   ```

   The last line must equal the `root fingerprint` that `ca status` prints. If not, stop: the file is not your CA's root.
2. **Edge and Chrome** use Windows' store. Import for your user only:

   ```powershell
   Import-Certificate -FilePath "$env:USERPROFILE\Downloads\aetherspark-dev-root.crt" -CertStoreLocation Cert:\CurrentUser\Root
   ```

   Windows asks "Do you want to install this certificate?" and shows the same fingerprint (as SHA-1 there). Answer **Yes**.
3. **Firefox** keeps its own store: Settings → Privacy & Security → Certificates → **View Certificates…** → **Authorities** → **Import…** → choose the file → tick **"Trust this CA to identify websites"** only → OK.
4. Delete the downloaded file; `just ca root` gives it again whenever needed.

**To remove the trust again** (after a re-init, or when the CA is retired):

```powershell
Get-ChildItem Cert:\CurrentUser\Root | Where-Object Subject -like '*AetherSpark Root CA (localhost)*' | Remove-Item
```

In Firefox: View Certificates → Authorities → "AetherSpark Root CA (localhost)" → **Delete or Distrust…**.

## Renew the intermediate (yearly, or when `ca status` warns)
In WSL2, with the stack up or down:

```bash
just ca renew-intermediate
just ca status
```

It opens the sealed root key in memory, signs a new intermediate for one more year and restarts step-ca if it runs. The root, and so the browsers' trust, stay the same. Certificates already issued stay valid until they expire (within a day) and are renewed under the new intermediate.

## Sign the NAS's certificate request (the Spark, about every 60 days)
From cutover stage 2 the backup reaches the NAS over TLS, so the NAS needs a certificate that the backup trusts. The NAS makes its own key, keeps it, and sends only a certificate request, through the owner. The Spark's CA signs it with `nas-backup`, its provisioner for this one certificate ([cutover.md](../architecture/cutover.md), stage 2, decision 7):
- the name is `backup.aether.home.arpa`, whatever the request asks;
- server use only, 90 days, no renewal through the CA;
- only P-256 keys, or RSA keys of at least 2048 bits.

The stack must be up: step-ca signs it. Copy the request into the admin account's home folder on the Spark, then in the Spark's root shell ([spark-host.md](spark-host.md)):

```bash
python3 -I deploy/ca/ca.py sign-request nas-backup /home/spark-admin/backup.aether.home.arpa-YYYYMMDD.csr
```

Do not `chown` the files it writes: they are public and readable as written, and a `chown` as root in a folder the admin account controls would follow a link planted there.

It prints, and the A-012 entry for the home infrastructure states:

| Line | What it is for |
|---|---|
| `file SHA-256` | The request file, unchanged on its way: compare it with the value in the home infrastructure's entry before going on |
| `its public key's SHA-256` | The home infrastructure compares it with the NAS's key before it installs the certificate (a request swapped on the way would show here) |
| `until …` | The end date: renew about 30 days before it, when the NAS's own alert fires |
| `root fingerprint` | The root the backup trusts; the same as `ca status` prints |

It writes two files next to the request: `….crt` (the certificate and the intermediate, which the NAS serves) and `….root.crt` (the CA's root). Both are public; the owner hands them to the home infrastructure. It refuses, and writes nothing, when either file is already there, when the key is of another kind, or when ca.json or the store lacks `nas-backup`: then restart the stack (`just up`; on the Spark `systemctl restart aetherspark-stack`), whose start writes ca.json and restarts step-ca.

**Renewal** is the same command with a new request and a new key from the NAS; nothing is renewed through the CA.

## When something is wrong
| Situation | What you see | What to do |
|---|---|---|
| The desktop was off overnight | Nothing: `just up` renews before it reports healthy | Nothing |
| The stack was down for more than a day | `just up` prints `cert-bootstrap: postgres-auth issued` | Nothing: expired certificates are replaced at `just up`; Traefik orders new ones at start |
| The intermediate has expired | `just up` stops at `cert-bootstrap` ("does not verify"); `just ca status` shows negative days | `just ca renew-intermediate`, then `just up` |
| A renewer is unhealthy | `docker compose ps` shows it unhealthy: its certificate has less than 25 % of its life left | `docker compose logs postgres-auth-renewer` (or `keycloak-renewer`); usually step-ca is down. `just up` again |
| postgres-auth serves an old certificate | Keycloak's connection fails with an expired certificate although the renewer is healthy | postgres-auth re-reads its files every hour; `docker compose logs postgres-auth` shows `configuration reloaded`, and any error loading the files. `just up` restarts it |
| The CA volume is damaged or the intermediate key or `step-ca-password` is lost | step-ca does not start | Desktop: re-init (below). Spark: restore the volume from the backup (WP3.4) |
| The root key is lost or stolen, or the dev key is lost | — | Re-init (below), and remove the old root from every browser |
| `sign-request` says the sealed password does not open `nas-backup`'s key | The store and ca.json no longer belong together (for example a store restored over a newer one) | Move `step-ca-nas-backup.age` out of the store, restart the stack (it makes a new key and password), sign again. Certificates already issued stay valid |

## Re-init the desktop CA (throws the old CA away)
Development values are throw-away (secrets.md), so a new CA is cheap. In WSL2:

```bash
just down
docker volume rm aetherspark_step-ca aetherspark_postgres-auth-tls aetherspark_keycloak-tls aetherspark_forward-auth-tls aetherspark_whoami-tls aetherspark_postgres-data-tls aetherspark_clickhouse-tls aetherspark_ntfy-tls aetherspark_ntfy-auth-tls
mv ~/.aetherspark/secrets/dev/step-ca-root-key.age ~/.aetherspark/secrets/dev/step-ca-root-key.age.old
just up
```

`just up` refuses to make a new CA while the old root key is still in the store, so that no root key is overwritten by accident. After the new CA is up: remove the old root from the browsers, trust the new one (above), then delete the `.old` file. The new CA gets a new `nas-backup` key and password by itself (the old sealed password is replaced); a certificate the old CA signed for the NAS no longer chains to the new root, so the NAS needs a new one.

## Concepts
- **Root and intermediate:** the root is the top signer that clients trust. It signs one intermediate and then goes off-line (sealed in the store). The intermediate does the daily signing; if it is lost, the root makes a new one, and nobody has to change what they trust.
- **Name constraint:** a limit inside the CA's own certificates: "only names under `aether.localhost`". Clients that check it (all the stack's clients and the browsers, which test C11 verifies) refuse anything else from this CA.
- **Provisioner:** step-ca's word for "who may ask for which certificate". Traefik asks over ACME and proves the name by answering on it; its provisioner refuses any name that is not one label under the suffix, and the NAS's name. Each internal service has a JWK provisioner whose certificate always carries that service's own name, whatever the request says. `nas-backup` is the same kind for the NAS, but its password is opened only to sign, by hand.
- **Certificate request (CSR):** the public half of a key and the name wanted, signed with the key. The CA signs the public half into a certificate; the private key never leaves the machine that made it.
- **Bootstrap and renewal:** the first certificate needs a password (the provisioner's), used once by `just up`'s bootstrap step. Afterwards the renewer proves itself with the current certificate and needs no password. An expired certificate cannot be renewed, which is why `just up` bootstraps again after a long stop. Before that step, `just up` stops the renewers that are still running, then starts them again with the new certificates. A renewer remembers its old certificate and key, and it could otherwise write a certificate for the old key over the new one (#147).
- **Fingerprint:** a short hash of a certificate. Two files with the same fingerprint are the same certificate, which is how you check that you trust the right root.
