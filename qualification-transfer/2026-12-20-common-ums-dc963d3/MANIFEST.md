# Common UMS qualification transfer manifest (v2)

This package supersedes, but does not replace, `../2026-12-20-common-ums-41785f0/`. That package is kept unchanged.

| Field | Value |
| --- | --- |
| Bundle file | `common-ums-feature-refactoring-dc963d3.bundle` |
| SHA-256 | `04ce2de6cc12db4f285116f994b8e4b725ca47c63517d49e21c70b864f3c3ece` |
| Size | 1,168,298 bytes |
| Repository | `common-ums` (Django backend) |
| Branch (only ref in the bundle) | `refs/heads/feature/refactoring` |
| Revision | `dc963d39421ed7abd9d03c158116a5435f9f083d` (`dc963d3`, docs) on top of `3fcfd4b` (PERF-01 sustained, overload and recovery harness) |
| History | Complete: 99 commits; `git bundle verify` reports "complete history", hash algorithm sha1 |
| Clean-clone check | Cloned from the bundle into a disposable directory: HEAD `dc963d3`, branch `feature/refactoring`, clean status, `git fsck --full` clean |
| Created | 2026-12-20 on the owner's workstation; nothing pushed to any remote |
| Python | 3.13 (`.python-version`; `uv` installs it on the host) |
| Other repositories at this checkpoint (not in this package, not needed on the host) | frontend `cffe9af`, vendor `55283ef`, collector `9fda14d` |

## What the bundle contains and excludes

The bundle contains only the committed history of `feature/refactoring`. It
does not contain:
- the owner's uncommitted `backend/config/settings/test.py` change;
- other branches, stashes or remotes;
- `.env` files, caches, virtual environments, coverage or build output.

The secret review was repeated on 2026-12-20 for this revision. It covered
every blob reachable from the branch: 1,197 blobs, 617 paths.
- The strict patterns found nothing: private-key and certificate blocks,
  AWS, GitHub, Slack and API tokens, and literal passwords.
- The commits since `41785f0` add only:
  - the synthetic fake-server token `"good"` in unit tests;
  - a wrong-token check that derives its token by hashing the real
    synthetic one at run time;
  - documentation.
- The findings for earlier history are unchanged:
  - placeholders only in `*.env.example`;
  - signing keys come from environment variables;
  - reserved test domains only;
  - loopback and 192.0.2.0/24 addresses only;
  - the owner's author identity appears in commit metadata.

The package contains no customer databases, customer telemetry, production
signing keys, private certificates or browser credentials.

## Harness file identities at `dc963d3` (git blob IDs)

| File | Blob |
| --- | --- |
| `scripts/qualify_production.ps1` | `4078d2d7fd07a6699311c70545d48dad96f47234` |
| `scripts/benchmark_multicontroller_https.py` | `4f8176dbac55468ba3f4968b3a4eb3fae54d6711` |
| `scripts/perf01_sampler.py` | `49382a9518cf798a91476796dcd85f17ae7f0d5e` |
| `scripts/benchmark_collector_https.py` | `6d1982c78ef780e0a99d1b89bc98430e30eac93a` |
| `scripts/seed_https_benchmark.py` | `88918e1e7fb1a63f4749150035a50985016e4b8a` |
| `scripts/qualify_recovery.ps1` | `c2ab5b8fdc6d3ad8f2fe602946c5424cc59c56d4` |
| `scripts/recovery/driver.py` | `e6dd28ea1252fbcf84897914119afea4598199c7` |
| `backend/tests/test_perf01_harness.py` | `6c4d3be5449f34c6958c31f0e3268d39126eac32` |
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
| `common-ums-feature-refactoring-dc963d3.bundle` | Source (complete history) |
| `RUNBOOK.md` | Host preparation and stages A–F with exact commands and pass criteria |
| `MANIFEST.md` | This file |
| `SHA256SUMS` | Checksums of every other file in the package |
| `linux/preflight.sh` | Host resource gate per stage; fails closed if MemAvailable is unreadable |
| `linux/watchdog.sh` | 3 GiB MemAvailable floor; stops only `common-ums-(production-qual\|recovery\|qualification)` containers; fails closed |
| `linux/pull-locked-images.sh` | Pulls images by locked digest, tags them for Compose, verifies; exit 4 on any mismatch, unavailable digest or non-amd64 host |
| `linux/collect-evidence.sh` | Packages evidence plus host and source facts; refuses (exit 3) when it detects secret patterns |

## Validation performed on the workstation (no stack started)

- 16 unit tests in `backend/tests/test_perf01_harness.py` pass. They cover:
  - schedule, phases and workload arithmetic;
  - the backward-compatible command line;
  - reconciliation and retry accounting;
  - criteria;
  - simulated runs against a fake server: quota or overload with retries,
    a response lost after commit, the `backlog_limit` abort, replay, and
    the wrong-token check;
  - sampler phase summaries.
- ruff check and format are clean.
- The PowerShell launcher parses with no errors, and seven invalid
  parameter combinations are refused before any action.
- Linux helpers:
  - all pass `bash -n` and use LF line endings;
  - `watchdog.sh`: fail-closed, healthy and breach paths;
  - `collect-evidence.sh`: refuses a planted secret, packages clean
    evidence, and its checksum verifies;
  - `pull-locked-images.sh`: healthy, non-amd64, unavailable-digest and
    wrong-digest paths, run against a stub `docker`.

None of this qualifies a runtime scenario.
