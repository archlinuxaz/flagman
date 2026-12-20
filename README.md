# flagman

flagman monitors AUR packages listed in `packages.txt`, detects when an upstream
version is newer than the packaged version, and flags outdated AUR package bases.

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
├── packages.txt
└── .github/
    └── workflows/
        └── flagman.yml
```

The reusable workflow checks out your repository to read `packages.txt`, checks
out flagman itself at the same version, installs dependencies with `uv`, and
runs flagman. Scheduling is defined in your workflow, not in flagman.

## 1. Create `packages.txt`

Add one AUR package name per line. Empty lines and lines beginning with `#` are
ignored. Duplicate names are removed while preserving order.

```text
# My AUR packages
package-one
package-two
package-three
```

Package names are validated before processing. Missing files or invalid names
fail the run with an error identifying the problem.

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

Omit the secrets when using dry-run mode:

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
```

`dry-run` is optional and defaults to `false`. When `true`, flagman retrieves
package data, detects outdated packages, and reports which packages would be
flagged, but makes no AUR changes. When `false` or omitted, it flags eligible
outdated packages and skips packages that are already flagged.

## 3. Configure secrets

For normal execution, add these repository secrets under **Settings → Secrets
and variables → Actions → New repository secret**:

- `AUR_USERNAME` — your AUR account username.
- `AUR_PASSWORD` — your AUR account password.

Never commit credentials to the repository. Secrets are passed only to the live
flagging step and are never printed in logs. If live mode runs without them,
flagman fails with a clear authentication error. Dry-run mode does not require
secrets.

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

- **`Failed to read ... packages.txt`** — ensure `packages.txt` exists at the
  repository root on the branch/commit being run.
- **`invalid package name`** — the error includes the file and line number.
  Package names may contain letters, digits, `@`, `.`, `_`, `+`, and `-`.
  Comments must be on their own lines beginning with `#`.
- **`AUR credentials are required`** — live runs require both `AUR_USERNAME` and
  `AUR_PASSWORD` secrets; or run with `dry-run: true`.
- **`AUR login failed`** — verify the AUR secret values.
- **A package is skipped** — flagman skips packages already flagged in the AUR,
  packages missing from the AUR, and packages without an nvchecker config.
- **Workflow fails** — flagman exits non-zero on configuration, authentication,
  AUR request, or per-package check errors. Check the workflow log for details.

## License

flagman is licensed under [GPL-3.0-or-later](LICENSE).
