# Common UMS qualification transfer manifest

| Field | Value |
| --- | --- |
| Bundle file | `common-ums-feature-refactoring-41785f0.bundle` |
| SHA-256 | `7be659308ad62802639b9c8f56aff037ed06851f9de5435ff6ee46edb6b056a3` |
| Size | 1,107,618 bytes |
| Repository | `common-ums` (Django backend) |
| Branch (only ref in the bundle) | `refs/heads/feature/refactoring` |
| Revision | `41785f080748f3ca42d10ad0822be98109d88c0d` (`41785f0`, docs) on top of `204e663` (PERF-01 launcher corrections) |
| History | Complete: 97 commits; `git bundle verify` reports "complete history", hash algorithm sha1 |
| Created | 2026-12-20, from the owner's workstation; nothing pushed to any remote |
| Python | 3.13 (`.python-version`; installed by `uv` on the host) |

## What the bundle contains and excludes

- It contains only committed history of `feature/refactoring`. It does not
  contain:
  - the owner's uncommitted `backend/config/settings/test.py` modification
    (a test clone carries the committed version);
  - other branches, stashes or remotes;
  - `.env` files, caches, virtual environments, coverage or build output.
- Secret review of every blob reachable from the branch (1,185 blobs, 615
  paths):
  - no private keys, cloud or API tokens, or real credentials;
  - `.env.example` and `infrastructure/production/ums.env.example` contain
    only placeholders (`replace-with-generated-secret`, `change-me-in-production`);
  - scripts read signing keys from environment variables at run time;
  - e-mail addresses use reserved test domains only (`example.test`,
    `example.com`, `*.test`);
  - IP addresses are loopback, the 192.0.2.0/24 documentation range or SNMP
    OID fragments;
  - commit metadata carries the owner's own author name and work e-mail.
- No customer databases, customer telemetry, production signing keys,
  private certificates or browser credentials are present.

## Images

| Image | Pinning | Used by |
| --- | --- | --- |
| `ghcr.io/astral-sh/uv@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca` | Digest | `Dockerfile.production` (builder and runtime), recovery runner |
| `timescale/timescaledb:2.32.1-pg17` | Tag only | Production `db`, schema/migration jobs, recovery primary and restored |
| `redis:7-alpine` | Tag only (floating minor) | Production `redis` |
| `nginx:1.27-alpine` | Tag only (floating patch) | Production TLS proxy |
| `common-ums:qual-<commit>` | Built by `qualify_production.ps1` from `Dockerfile.production` | Application services |

Three images are pinned by tag only. Their digests on the qualification host
are recorded at run time by `linux/collect-evidence.sh`
(`host/pinned-image-digests.txt`). They may differ from the images used on
the workstation.

## Qualification scripts at `41785f0`

| Path | Last changed | Git blob |
| --- | --- | --- |
| `scripts/qualify_production.ps1` | `204e663` | `d1c0673873fc387be87f20635ea8d5c7f34c0f35` |
| `scripts/perf01_sampler.py` | `204e663` | `ec91b992d7a7f7244f8d5671d3bde6003a443231` |
| `scripts/benchmark_multicontroller_https.py` | `204e663` | `7894f1df037902c4d4feec619a7bcf5a4f956419` |
| `scripts/benchmark_collector_https.py` | `f2babaf` | `6d1982c78ef780e0a99d1b89bc98430e30eac93a` |
| `scripts/seed_https_benchmark.py` | `f2babaf` | `88918e1e7fb1a63f4749150035a50985016e4b8a` |
| `scripts/qualify_edge_admission.py` | `ecb5ee8` | `5245d1af29e84fec1dfd2aac57995dc8b6706f14` |
| `scripts/qualify_recovery.ps1` | `7be1c6c` | `c2ab5b8fdc6d3ad8f2fe602946c5424cc59c56d4` |
| `scripts/recovery/driver.py` | `204e663` | `e6dd28ea1252fbcf84897914119afea4598199c7` |
| `infrastructure/production/compose.production.yml` | `3401256` | `fc1efa3d16e6b4724d5503781596c288ed70f0b4` |
| `infrastructure/production/ums.env.example` | `3401256` | `28e86d9b30bc744abe576cf85d896dc250a06284` |
| `infrastructure/docker/Dockerfile.production` | `3401256` | `d544fbb9d404c8975e2a7177bc64da38156c104a` |
| `infrastructure/docker/compose.recovery.yml` | `f365e8a` | `fc5ade06473edf062ac9c567491c85ee3080db1a` |
| `backend/config/gunicorn.py` | `83fc80c` | `db42be7050f1d0166234341039bd766d3ecdd473` |
| `uv.lock` | `83fc80c` | `bb7d649676fb8db576301ba48b8da01a8efbf667` |

Verify on the host with `git rev-parse HEAD:<path>`.

## Other files in this transfer directory (not in the repository)

- `RUNBOOK.md`: the Linux execution procedure.
- `linux/preflight.sh`: read-only host checks.
- `linux/watchdog.sh`: Linux 3 GiB memory-floor watchdog.
- `linux/collect-evidence.sh`: host facts, secret refusal and checksummed
  archive.
- `SHA256SUMS`: checksums of every file in this directory.

## Not yet qualified

The Linux code paths of both launchers, the live sampler and the recovery
constraint, index and sequence comparison have never executed. Static
validation of this package is not runtime qualification.
