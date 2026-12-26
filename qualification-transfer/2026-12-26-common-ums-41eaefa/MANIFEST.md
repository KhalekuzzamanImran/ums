# Common UMS qualification transfer manifest (v3, frozen qualification candidate)

This package supersedes, but does not replace, `../2026-12-20-common-ums-dc963d3/`
(v2) and `../2026-12-20-common-ums-41785f0/` (v1). Both are kept unchanged.

v3 adds only the owner-approved backpressure attribution and
infrastructure-failure correction (`1030cce`, approved 2026-12-20) and its
documentation (`41eaefa`). Nothing else changed from `dc963d3`.

| Field | Value |
| --- | --- |
| Bundle file | `common-ums-feature-refactoring-41eaefa.bundle` |
| SHA-256 | `c219618a8f94eabc9c618ec1c3afa3c438fa428eab35908ae7485aebe810dee0` |
| Size | 1,178,161 bytes |
| Repository | `common-ums` (Django backend) |
| Branch (only ref in the bundle) | `refs/heads/feature/refactoring` |
| Revision | `41eaefaba1adb2b9308ca33508e03f1cbc4cb99c` (`41eaefa`, docs) on top of `1030cce` (attribution and infrastructure gate), `dc963d3` and `3fcfd4b` |
| History | Complete: 101 commits; `git bundle verify` reports "complete history", hash algorithm sha1 |
| Clean-clone check | Cloned from the bundle into a disposable directory: HEAD `41eaefa`, branch `feature/refactoring`, clean status, `git fsck --full` clean, carries the committed `test.py`; the 75 harness tests pass from the clone |
| Created | 2026-12-26 on the owner's workstation; nothing pushed to any remote |
| Python | 3.13 (`.python-version`; `uv` installs it on the host) |
| Other repositories at this checkpoint (not in this package, not needed on the host) | frontend `cffe9af`, vendor `55283ef`, collector `9fda14d` |

## What the bundle contains and excludes

The bundle contains only the committed history of `feature/refactoring`. It
does not contain:
- the owner's uncommitted `backend/config/settings/test.py` change;
- other branches, stashes or remotes;
- `.env` files, caches, virtual environments, coverage or build output.

The secret review was repeated on 2026-12-26 for this revision. It covered
every blob reachable from the branch: 1,209 blobs, 619 paths.
- One strict-pattern hit, a deliberate synthetic fixture:
  `backend/tests/test_perf01_attribution.py` holds a truncated
  `BEGIN/END PRIVATE KEY` block whose only body line is the generic PKCS#8
  prefix (`MIIEvQIBADANBgkqhkiG9w0BAQEFAASC`). It is not a usable key. It sits
  next to invented values (`hunter2-db-pass`, `r3dis`, a made-up
  `Edge`/`Bearer` token), and exists to prove the log sanitizer removes such
  material before evidence is written.
- The other additions since `dc963d3` are the synthetic fake-server token
  and documentation.
- The findings for earlier history are unchanged:
  - placeholders only in `*.env.example`;
  - signing keys come from environment variables;
  - reserved test domains only;
  - loopback and 192.0.2.0/24 addresses only;
  - the owner's author identity appears in commit metadata.

The package contains no customer databases, customer telemetry, production
signing keys, private certificates or browser credentials.

## Harness file identities at `41eaefa` (git blob IDs)

| File | Blob |
| --- | --- |
| `scripts/qualify_production.ps1` | `25a2facbdd98771e5f61befea436ef0a064053cf` |
| `scripts/benchmark_multicontroller_https.py` | `185e765e8edcf52ba52862f10dc3cbad95b76c43` |
| `scripts/perf01_infrastructure.py` | `2128a5383c88e130207bb6b10efb3e4ba73d2c14` |
| `scripts/perf01_sampler.py` | `49382a9518cf798a91476796dcd85f17ae7f0d5e` |
| `scripts/benchmark_collector_https.py` | `6d1982c78ef780e0a99d1b89bc98430e30eac93a` |
| `scripts/seed_https_benchmark.py` | `88918e1e7fb1a63f4749150035a50985016e4b8a` |
| `scripts/qualify_recovery.ps1` | `c2ab5b8fdc6d3ad8f2fe602946c5424cc59c56d4` |
| `scripts/recovery/driver.py` | `e6dd28ea1252fbcf84897914119afea4598199c7` |
| `backend/tests/test_perf01_harness.py` | `bdca703b35db9056cb50ecd7b54ce171adb4e411` |
| `backend/tests/test_perf01_attribution.py` | `e2b53a2b9171d652e2105027af8a1b66e438384f` |
| `infrastructure/qualification/image-lock.json` | `1c0a4aac3419c5d16da9429a0cca17800e01705a` |
| `infrastructure/docker/Dockerfile.production` | `d544fbb9d404c8975e2a7177bc64da38156c104a` |
| `infrastructure/production/compose.production.yml` | `fc1efa3d16e6b4724d5503781596c288ed70f0b4` |
| `uv.lock` | `bb7d649676fb8db576301ba48b8da01a8efbf667` |

## Images (`infrastructure/qualification/image-lock.json`)

These are the index digests of the images used by the 2026-12-17 workstation
runs, read with `docker image inspect` on 2026-12-20. Only linux/amd64 was
verified.

| Image tag used by Compose or tests | Locked digest |
| --- | --- |
| `timescale/timescaledb:2.32.1-pg17` | `sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c` |
| `redis:7-alpine` | `sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe` |
| `nginx:1.27-alpine` | `sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10` |
| `eclipse-mosquitto:2.0` (collector and protocol tests; not used by stages A–F) | `sha256:6a332cc7a8dbe011cbc076180cbb76b37c6f0f55809682ea08e7980ef0112ad9` |
| `ghcr.io/astral-sh/uv` (already pinned by digest in `Dockerfile.production`) | `sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca` |

The production Compose files still reference tags. `linux/pull-locked-images.sh`
pulls each image by digest, gives it the Compose tag and verifies it. The
launchers never pull, so Compose then runs exactly these images.

Requalification is needed if:
- a digest is no longer obtainable;
- the host is not x86-64;
- a newer image is substituted.

In each case, report the difference before running and do not substitute
silently. The identities of the images used on 2026-12-14 were not
recorded.

## Package files

| File | Purpose |
| --- | --- |
| `common-ums-feature-refactoring-41eaefa.bundle` | Source (complete history) |
| `RUNBOOK.md` | Host preparation and stages A–F with exact commands and pass criteria |
| `MANIFEST.md` | This file |
| `SHA256SUMS` | Checksums of every other file in the package |
| `linux/preflight.sh` | Host resource gate per stage; fails closed if MemAvailable is unreadable |
| `linux/watchdog.sh` | 3 GiB MemAvailable floor; stops only `common-ums-(production-qual\|recovery\|qualification)` containers; fails closed |
| `linux/pull-locked-images.sh` | Pulls images by locked digest, tags them for Compose, verifies; exit 4 on any mismatch, unavailable digest or non-amd64 host |
| `linux/collect-evidence.sh` | Packages evidence plus host and source facts; refuses (exit 3) when it detects secret patterns |

## Validation performed on the workstation (no stack started)

- 75 harness tests pass (16 existing and 59 new attribution and
  infrastructure cases), both in the repository and from the clean clone.
  - In 25 loop runs of the timing tests, 24 passed. The 25th ran during a
    Windows Modern Standby; its drain bound expired and it correctly
    reported pending observations.
  - An earlier intermittent failure was a test-schedule error, fixed and
    checked exhaustively over every alignment.
- ruff check and format are clean.
- The launcher parses with no errors; seven invalid parameter combinations
  are refused; `docker events` receives its format string as one argument.
- Synthetic infrastructure evidence written by PowerShell 5.1 (BOM): a
  healthy window gives exit 0, an injected OOM event gives exit 1, and the
  sanitized logs hold no secrets and do not trip `collect-evidence.sh`.
- The Linux helpers are unchanged from v2. They pass `bash -n` and use LF
  line endings, and v2 validated their fail-closed, breach, refusal and
  stub-docker paths.

None of this qualifies a runtime scenario.
