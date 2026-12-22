# flagman

flagman monitors the AUR packages maintained by your AUR account plus any
additional packages listed in `packages.txt`, detects when an upstream version
is newer than the packaged version, and flags outdated AUR package bases.

It is consumed as a reusable GitHub Actions workflow. You do not need to fork
flagman or copy its source code.

## Quick start

The easiest way to create your own monitoring repository is to use
[flagman-template](https://github.com/stiermid/flagman-template).

The rest of this document explains the same setup step by step, which is useful
if you prefer to configure a repository manually or want to understand what the
template does.

## How it works

Your repository provides:

```text
my-aur-packages/
├── packages.txt          # optional additional packages to watch
├── exceptions.txt        # optional packages to skip
└── .github/
    └── workflows/
        └── flagman.yml
```

Owned packages are discovered from the AUR using the `AUR_USERNAME` secret.
When `packages.txt` is present, its entries are added to the owned packages,
preserving order and removing duplicates. Both sets are subject to
`exceptions.txt`.

The reusable workflow checks out your repository, checks out flagman itself at
the same version, installs dependencies with `uv`, and runs flagman. Scheduling
is defined in your workflow, not in flagman. GitHub API requests made by
nvchecker are authenticated with the workflow's built-in GitHub token; see
[Configure secrets](#3-configure-secrets) for using a higher-quota token.

## 1. Configure packages

### Owned packages

Packages maintained by the account named in `AUR_USERNAME` are included
automatically. New or adopted packages are picked up on the next run without
editing your repository.

### Additional packages

Optionally create `packages.txt` at the repository root to monitor packages
you do not maintain. Add one AUR package name per line. Empty lines and lines
beginning with `#` are ignored. Duplicate names are removed while preserving
order.

```text
# Additional packages to watch
package-one
package-two
package-three
```

If `packages.txt` is absent, flagman checks owned packages only. Package names
are validated before processing. Invalid names cause the run to fail with an
error identifying the file and line number.

### Exclusions

Optionally create `exceptions.txt` to skip specific packages from both owned
and additional packages. Entries use the same format and validation as
`packages.txt`:

```text
# Do not check these
owned-package-to-skip
package-two
```

## 2. Add a workflow

### Normal execution (flags outdated packages)

Create `.github/workflows/flagman.yml` in your repository:

```yaml
name: flagman

on:
  schedule:
    - cron: "0 */12 * * *"
  workflow_dispatch:

permissions:
  contents: read

jobs:
  flagman:
    uses: stiermid/flagman/.github/workflows/flagman.yml@master
    secrets:
      AUR_USERNAME: ${{ secrets.AUR_USERNAME }}
      AUR_PASSWORD: ${{ secrets.AUR_PASSWORD }}
```

### Dry-run execution (detects and reports only)

Only `AUR_USERNAME` is passed to dry-run mode; `AUR_PASSWORD` is not needed:

```yaml
name: flagman dry run

on:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  flagman:
    uses: stiermid/flagman/.github/workflows/flagman.yml@master
    with:
      dry-run: true
    secrets:
      AUR_USERNAME: ${{ secrets.AUR_USERNAME }}
```

`dry-run` is optional and defaults to `false`. When `true`, flagman retrieves
owned and additional package data, detects outdated packages, and reports which
packages would be flagged, but makes no AUR changes. When `false` or omitted, it
flags eligible outdated packages and skips packages that are already flagged.

## 3. Configure secrets

Add these repository secrets under **Settings → Secrets and variables →
Actions → New repository secret**:

- `AUR_USERNAME` — your AUR account username. Used to discover the packages you
  maintain and to authenticate for live flagging. Required for both dry-run and
  live runs.
- `AUR_PASSWORD` — your AUR account password. Used only for live flagging.
- `NVCHECKER_GITHUB_TOKEN` (optional) — a GitHub token used by nvchecker for
  GitHub API requests. When omitted, the reusable workflow uses its built-in
  `github.token`, which is sufficient for typical setups. Provide this secret
  and pass it to the reusable workflow when you need a higher API quota:

  ```yaml
  secrets:
    AUR_USERNAME: ${{ secrets.AUR_USERNAME }}
    AUR_PASSWORD: ${{ secrets.AUR_PASSWORD }}
    NVCHECKER_GITHUB_TOKEN: ${{ secrets.NVCHECKER_GITHUB_TOKEN }}
  ```

Never commit credentials to the repository. `AUR_USERNAME` is passed to both
execution steps, and `AUR_PASSWORD` is passed only to the live flagging step;
neither is ever printed in logs. If live mode runs without `AUR_PASSWORD`, or
any run is missing `AUR_USERNAME`, flagman fails with a clear error. Dry-run
mode does not require `AUR_PASSWORD`.

The GitHub token is exposed to flagman as `GITHUB_TOKEN` only during the flagman
execution steps. Flagman gives it to nvchecker through a private temporary
keyfile scoped to `github.com` and deletes the keyfile after each check.
Untrusted `.nvchecker.toml` files from AUR repositories cannot read the token or
redirect it to another host. If an upstream API still rate-limits a check,
flagman logs a warning, skips that package for the run, and continues without
failing the workflow.

## 4. Schedules and manual runs

GitHub Actions cron schedules are evaluated in **UTC**. Edit the `cron` line in
your own workflow to choose any valid schedule:

```yaml
on:
  schedule:
    - cron: "0 */12 * * *"   # every 12 hours, UTC
  workflow_dispatch:
```

`workflow_dispatch` adds a **Run workflow** button in the GitHub Actions UI for
manual execution. If you use a schedule and want to avoid overlapping runs,
GitHub Actions concurrency is handled per repository by the reusable workflow.

## Versioning

Reference `stiermid/flagman/.github/workflows/flagman.yml@master` while flagman
is under development. Once a release tag is published, versioned usage such as
`@v1` will be available.

## Troubleshooting

- **`Failed to read ...`** — a configuration file exists but cannot be read.
- **`invalid package name`** — the error includes the file and line number.
  Package names may contain letters, digits, `@`, `.`, `_`, `+`, and `-`.
  Comments must be on their own lines beginning with `#`.
- **`AUR username is required`** — set the `AUR_USERNAME` secret; it is needed
  to discover owned packages in both dry-run and live modes.
- **`AUR password is required`** — live runs require the `AUR_PASSWORD` secret;
  or run with `dry-run: true`.
- **`AUR login failed`** — verify the AUR secret values.
- **A package is skipped** — flagman skips packages already flagged in the AUR,
  packages missing from the AUR, packages without an nvchecker config, and
  packages listed in `exceptions.txt`.
- **Rate-limited package skipped** — GitHub API quota was exhausted for that
  check. The warning is non-fatal; set `NVCHECKER_GITHUB_TOKEN` or let the next
  scheduled run try again.
- **Workflow fails** — flagman exits non-zero on configuration, authentication,
  AUR request, or per-package check errors. Rate-limited checks are logged as
  warnings and skipped without failing the workflow. Check the workflow log for
  details.

## License

flagman is licensed under [GPL-3.0-or-later](LICENSE).
