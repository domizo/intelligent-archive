# Check CLI packages before release

Use the exact ZIP and tar.gz intended for distribution. Keep both files and their `SHA256SUMS` together. Run the verifier against that directory on each target platform.

From a checkout of the project, run this on Windows x64 in PowerShell.

```powershell
python tests/cli_package.py --platform windows-x86_64 --version v0.2.1 --directory .\dist
```

Run this on Linux x86_64.

```sh
python3 tests/cli_package.py --platform linux-x86_64 --version v0.2.1 --directory ./dist
```

Use Python 3.11 or later and replace the tag and directory with those of your release candidate. Each invocation uses the package for the host platform and `SHA256SUMS`. The verifier checks the package checksum, then unpacks the expected files into a temporary directory and checks the notices and executable digest. It runs `--version`, lists and fully verifies the checked-in Basic archive, then extracts it and compares the restored bytes. On Linux it checks that the highest glibc symbol version is at most 2.34 when `readelf` is available.

## Run on GitHub Actions

The **CLI package check** workflow runs on Windows x64 and Linux x86_64. Its repository and Actions permissions are read-only.

- To recheck a published release, enter the tag as `release_tag` and leave `candidate_run_id` empty. The workflow fetches the two package files and `SHA256SUMS` from that release.
- To check candidates already staged in Actions, select a successful push or manual run from this repository's default branch that contains the artifact `cli-release-candidates`. The artifact must contain both packages and their `SHA256SUMS` at its root. Enter that run ID and the version used in the package filenames. Use packages from a producer you trust.

```sh
gh workflow run cli-package-check.yml --repo domizo/intelligent-archive -f release_tag=v0.2.1
```

Check that both matrix jobs pass and compare the reported package SHA-256 values with the files selected for distribution.
