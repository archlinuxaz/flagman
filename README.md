# flagman

Monitors AUR packages you maintain and flags package bases that are out of date
against upstream. Consumed as a reusable GitHub Actions workflow — no fork
required.

## Quick start

Use [flagman-template](https://github.com/stiermid/flagman-template), or add
`.github/workflows/flagman.yml`:

```yaml
name: Flag Outdated Packages

on:
  schedule:
    - cron: "0 */12 * * *"
  workflow_dispatch:

permissions:
  contents: read

jobs:
  flagman:
    uses: stiermid/flagman/.github/workflows/flagman.yml@v1
    secrets:
      AUR_USERNAME: ${{ secrets.AUR_USERNAME }}
      AUR_PASSWORD: ${{ secrets.AUR_PASSWORD }}
```

## Configuration

Owned packages are discovered from `AUR_USERNAME`. Optional root-level files:

- `packages.txt` — additional packages to monitor, one name per line.
- `exceptions.txt` — packages to skip from both sources.

Packages with VCS suffixes (`-git`, `-svn`, `-hg`, `-bzr`, `-cvs`, `-darcs`,
`-fossil`) are skipped automatically without checking for `.nvchecker.toml`.

## Inputs and secrets

| Name | Required | Description |
| --- | --- | --- |
| `dry-run` input | No | Report outdated packages without changing the AUR. Defaults to `false`. |
| `AUR_USERNAME` | Yes | AUR account for owned package discovery and live flagging. |
| `AUR_PASSWORD` | Live runs | AUR password for live flagging. Not needed with `dry-run: true`. |
| `NVCHECKER_GITHUB_TOKEN` | No | Optional GitHub token for a higher nvchecker API quota; defaults to the workflow token. |

Live runs skip packages that are already flagged. Rate-limited checks log a
warning and are skipped without failing the workflow; other configuration,
authentication, or check errors exit non-zero.

## Versioning

`@v1` follows a stable contract: workflow inputs, secrets, and config file
formats remain backward compatible within v1. Breaking changes use a new major
version. Pin to a full commit SHA for immutable references.

## License

flagman is licensed under [GPL-3.0-or-later](LICENSE).
