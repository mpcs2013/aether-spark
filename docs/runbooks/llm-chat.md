# The terminal chat with the Spark's model — runbook

How to chat with Qwen3-30B-A3B on the Spark. The design and its reasons: [llm-chat.md](../architecture/llm-chat.md). Everything runs over SSH from the admin desktop; nothing here changes SSH or the host firewall, so nothing needs the console.

**Heat (exchange A-012):** chatting is not a heavy job. The trial's server ran loaded for the owner's occasional chats from 2026-11-09, recorded in A-012 as no heavy job (entry of 2026-11-11; the home infrastructure let it run, and its readings of 2026-11-25 cover the loaded, idle server). The first session is announced there anyway, because the server comes back after the trial. A session that runs `build.sh`, or long full load such as a benchmark, is a heavy job: at night, door open, announced first, stopped at 28 °C.

**Before the first session:** the release tag with this runbook is signed and pushed, and the image scan's findings have the owner's exceptions (in the pull request).

## The root shell
As in [spark-host.md](spark-host.md) ("Ops sessions"), after the SSH login, with two more lines:

```bash
sudo -i
cd /opt/aetherspark
set -a; . /etc/aetherspark/stack.env; set +a
dc="docker compose -f deploy/compose/stack/compose.yaml -f deploy/compose/stack/spark.yaml"
llm="docker compose -f deploy/compose/llm/compose.yaml"
unset HISTFILE   # this shell's commands stay out of root's history on disk
```

## 1. The first session
Also the first session on a new engine image (26.12 since 2026-12-25): the same steps, at night and announced in A-012 first, since the pull and the first start under full load come back.

1. **The ops proxy:** `$dc --profile egress-ops up -d --wait egress-ops`. Stopping early at any step before 4: `$dc --profile egress-ops rm -sf egress-ops`, then `exit`.
2. **The release,** as in spark-host.md ("A new release tag over SSH"): `fetch`, `checkout`, `verify-tag`, check mode (it must end with `failed=0`, and its changes must be only those spark-host.md names as deferred to the stage 2 session; `changed=0` once that session has run). Then whether the stack changed since the tag it runs (`git describe --tags` before the checkout names it, say `v0.2.5`):
   ```bash
   git diff --quiet v0.2.5 <tag> -- deploy/compose/stack src && echo "the stack is unchanged"
   ```
   `the stack is unchanged`: no build and no restart; the stack keeps running and starts the same images at the next boot. Otherwise `build.sh`, the pipeline image's check and the restart follow, with their own checks, as in spark-host.md: that is a heavy job (see "Heat" above). Anything that does not pass: stop early.
3. **The engine image** (about 11 GB compressed, pulled by Docker through the ops proxy). After a build the proxy is gone (`build.sh` removes it), so it starts again first:
   ```bash
   $dc --profile egress-ops up -d --wait egress-ops   # only after a build; otherwise it still runs
   $llm pull
   ```
4. **The ops proxy goes:** `$dc --profile egress-ops rm -sf egress-ops`. From here nothing needs the internet.
5. **The model's files, checked again** (read-only, about two minutes for 32.5 GB):
   ```bash
   (cd /srv/models/Qwen/Qwen3-30B-A3B-FP8/d206ba732169f29bb77fbf80fc2c4b81d4d30782 \
     && sha256sum --check --quiet /opt/aetherspark/deploy/models/qwen3-30b-a3b-fp8.sha256) \
     && echo "17 model files match"
   ```
   It must print `17 model files match`. Anything else: stop, do not start the server.
6. **The GPU driver and the container toolkit,** for the record:
   ```bash
   nvidia-smi --query-gpu=driver_version --format=csv,noheader
   nvidia-ctk --version | head -1
   ```
   The toolkit must be 1.19.1 or later (the fix for CVE-2026-24260, a way out of a GPU container; the stack's own containers do not use the GPU, this server does). Below that: stop, do not start the server, and send back the version.
7. **Start the server:** section 2. Then section 3 (chat) with the first-time checks.

## 2. Start
1. **Room in memory.** Empty the file cache (it only drops copies of files on disk; the stack goes on), then look at what is free:
   ```bash
   sync; echo 3 > /proc/sys/vm/drop_caches
   free -g
   ```
   The `available` column of the `Mem:` line must show at least 70. Less: do not start; something else holds the memory (a reload you started, say). Send back the number.
2. **The server:**
   ```bash
   time $llm up -d --wait
   ```
   Loading 31 GB of weights and preparing the GPU takes a few minutes (182 s in the trial); `--wait` returns when the server answers its health check, at most 15 minutes. To watch: `$llm logs -f vllm` (`Ctrl+C` leaves the log, the server goes on). If it stops with `CUDA driver version is insufficient` or for lack of free memory: `$llm down`, and send back that one line. Never raise the memory share to make it start.

## 3. Chat
```bash
$llm exec vllm python3 /chat/ask.py
```

Type a question after `you>`; the answer streams in, with its speed below it. Inside the chat:
- `/new` starts a new conversation;
- `/think` switches the model's visible reasoning on or off (off at the start); the reasoning shows after `[reasoning]`, the answer after `[answer]`;
- `/exit` or `Ctrl+D` leaves;
- `Ctrl+C` stops an answer that runs too long (the question is not kept).

After a long conversation the server refuses the next question (`refused: 400 …`): the conversation has reached the 32,768 tokens the server takes; `/new` starts over. The conversation is kept only while the chat runs, never on disk. Ask your own questions here, in the chat, not as a command-line argument.

The speed check, always with this fixed question:

```bash
$llm exec vllm python3 /chat/ask.py "In three sentences: what does a mixture-of-experts model do?"
```

**The first time only:**
- **`/think`:** switch it on in the chat and ask something short. The reasoning must appear after `[reasoning]` and the answer after `[answer]`; if both come as one text with no labels, say so.
- **The log:** after the speed check, look for one of its words in the server's log; the count must be 0:
  ```bash
  $llm logs vllm | grep -ci "mixture-of-experts"
  ```
- **The caches:** what the engine wrote into its two tmpfs folders (sized 4 GB and 8 GB):
  ```bash
  $llm exec vllm df -h /tmp /root/.cache
  ```

## 4. Stop
```bash
$llm down
```

It removes the container and its log; the model and the image stay. Stop it before a reload or another heavy job, before a session at the console, and whenever you are done for the day. It never starts at boot.

## Later sessions
The root shell, then section 2 (start), section 3 (chat), section 4 (stop). No ops proxy, no internet, no announcement (see "Heat" above).

## Once, after the first session on a new image: the previous image
The previous image (`26.11-py3`, about 39 GB unpacked) stays on the Spark until it is removed; the trial's `26.10-py3` was already gone on 2026-12-19. Once the new one has answered, remove the previous one:

```bash
docker image ls nvcr.io/nvidia/vllm --digests
docker image rm nvcr.io/nvidia/vllm@sha256:d773319054eae41f5eea626da6fd72bbdb747b39deaabcae36f62cae9453a0ae
```

## What to send back after the first session
Only these: whether `verify-tag` was good; check mode's last line; `the stack is unchanged`, or the `build exit` line, the image check's line and whether every stack service was healthy; the model check's line; the driver and toolkit versions; the `available` number; the start's `real` time; the speed check's speed line; whether `/think` labelled the reasoning; the log check's count; the two cache folders' `Used`; the intake temperature at the start and the end. Not the server's log, and not your own questions or the answers.
