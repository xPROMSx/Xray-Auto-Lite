# Contributing to XRAY AUTO LITE

**Development status:** the first stable release requires CI and clean-VPS acceptance.

## Development

Branch from main and open one Draft PR per agreed task. Keep scope focused. Read AGENTS.md and docs/ARCHITECTURE.md. Do not change README or support assets without the owner's separate permission. Preserve attribution and licensing; see docs/NOTICE.md and THIRD_PARTY_NOTICES.md.

Use repository-local Git identity xPROMSx <102687702+xPROMSx@users.noreply.github.com>; verify both author and committer. Keep PR and commit text free of generator attribution trailers. Mark Ready only after the final commit is pushed and necessary local checks pass. No merge, tags, releases, GitHub settings changes or VPS operations without explicit owner permission.

## Tests

LITE CI runs on Draft PRs to main, pushes to main and manual dispatch with read-only permissions. Foundation validates commit identity, shell and workflow syntax, test completeness, common cover content and nonroot tests. The six Covers jobs each render and verify 432 combinations. The three Fresh jobs perform one installation each using KVM guests, real systemd and UFW, and Pebble HTTP-01. The mapping is Ubuntu 24.04 / REALITY, Ubuntu 26.04 / both, and Debian 13 / XHTTP. The VM harness requires KVM and has no TCG fallback. Fresh verifies the pinned Pebble archive before starting the ACME and DNS fixtures. It uses the emitted client links via SSH stdin. CI reports the phase, component and exit status on failure where available. Raw guest logs, credentials and certificate keys stay in the temporary working directory and are not uploaded.

On a development machine, run these safe checks without executing the installer directly on the host:

```bash
mapfile -d '' -t scripts < <(git ls-files -z -- '*.sh')
for script in "${scripts[@]}"; do bash -n "$script"; done
shellcheck --severity=error "${scripts[@]}"
python3 tests/run_ci.py --check-completeness
python3 tests/run_ci.py --suite nonroot
python3 tests/run_ci.py --suite covers
git diff --check
```

Use the canonical runner, not unittest discover. Register each active TestCase in exactly one suite. Targeted tests: python3 tests/run_ci.py --suite nonroot --test test_foundation.Foundation. Use `--suite covers --test test_cover_sites.CoverVariants.test_a1` for one cover shard. Hosted CI invokes `bash tests/fresh/run.sh <image> <profile>`.

For local Fresh on DPHOME, use the prepared `xui-systemd-tools:latest` Docker image and a readable and writable `/dev/kvm`. The `--all` command runs Ubuntu 24.04 / REALITY, Ubuntu 26.04 / both and Debian 13 / XHTTP in isolated containers from one archive of exact committed HEAD. It caps concurrency from available CPU and RAM, reserving 4 GiB for WSL; each VM starts at 4 vCPU and 6144 MiB. If the sandbox hides KVM, request permission for this isolated test; do not change host security settings. The run requires a clean worktree, packages exactly HEAD with `git archive`, and mounts the source snapshot read-only. A guest-only curl shim supplies the archive for the matching GitHub source URL; the production installer and hosted CI retain their normal download path. The installer runs inside the disposable VM, not on WSL. Rootfs and kernel/initrd caches are keyed to their inputs; verified Pebble/Mihomo fixtures may be reused from `~/.cache/3x-ui-auto-nginx`. Temporary VM workdirs use that native ext4 cache, not `/mnt/c` or the Docker writable layer. The matrix waits for every scenario, reports each result and exits nonzero if any fails.

```bash
time bash tests/fresh/run-local.sh --all

# Optional: run one scenario with the same isolated harness.
time bash tests/fresh/run-local.sh ubuntu:26.04 both compatibility
```

For bugs: reproduce RED, minimal fix, same test GREEN, then applicable suite. Do not weaken assertions or skip tests to obtain green. CI at final HEAD and the agreed acceptance level are required before merge. Report PASS / FAIL / IN PROGRESS / NOT RUN / BLOCKED accurately.

## Release

After owner approval and acceptance on the exact current main SHA, run the manual Prepare Release workflow on main with a new stable `vMAJOR.MINOR.PATCH` version. It creates a tag and a draft release, builds the manager from that tagged commit, downloads both assets and verifies their bytes and checksum. Review the draft and publish it manually only with owner approval. The workflow refuses existing tags and releases. It does not publish the draft.

The source manager resolves `latest` through the latest published stable GitHub release and pins all project files to the tag's commit. A release asset defaults to its embedded commit; `XRAY_AUTO_REF` can explicitly select `main`, a stable tag or an exact SHA. Installed managers default back to `latest` and display the selected release tag, or `(dev)` for main and SHA overrides. A missing or invalid latest release stops the operation without falling back to main.

### Xray core updates

Check Xray release runs twice daily (or by manual dispatch on main). It reads the
published upstream releases (including pre-releases) and selects the highest
numeric vMAJOR.MINOR.PATCH tag, ignoring drafts and nightly builds. It uses the
official linux-amd64 archive digest to update only the existing Xray version
and SHA256, and opens a draft PR
on `auto/xray-vMAJOR.MINOR.PATCH`. Equal/older versions do not start CI. An
existing candidate is not overwritten or retested automatically after failure;
review the result and rerun only when justified. The workflow explicitly
dispatches LITE CI on the candidate branch, with its base SHA, so a PR created by
the built-in token does not need a separate approval to start that CI run.
The repository must allow GitHub Actions to create pull requests (one-time
owner setting under Actions > General); no personal access token is required.
GitHub can disable scheduled workflows after 60 days without repository activity;
re-enable Check Xray release in Actions if that happens.

All existing CI jobs run, including fresh installations with the candidate
on all three profiles. If the pin increased against the base commit, the Both
guest additionally installs and verifies the previous official core binary
against the base digest, checks saved connections, then performs the normal
manager Update and checks the new core version and saved connections after
Update and reboot. This tests a real binary transition in the existing guest,
not an installation of the previous LITE release or a real VPS acceptance.
A failed candidate remains unmerged. The owner reviews the full CI on the
candidate SHA, marks the draft ready, merges and prepares/publishes the next
LITE patch release manually. For a release whose only changes since the previous
LITE release are the Xray version and SHA256, full hosted CI on the candidate SHA
with a successful actual core-version transition, saved connections and reboot
replaces separate clean-VPS acceptance. All other releases follow the regular
acceptance process on main. Neither the scheduled workflow nor CI creates a
release or changes main.
