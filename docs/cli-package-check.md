# Check CLI packages before release

Use the exact ZIP and tar.gz intended for distribution. Keep both files and their `SHA256SUMS` together. Run the verifier against that directory on each target platform.

## Build release candidates in GitHub Actions

1. Open **Actions → CLI release build → Run workflow**. Run it from the repository's default branch and enter the intended tag in `release_tag`, such as `v0.2.2`. The run builds and packages Linux x86_64 and Windows x64 from that commit.
2. Wait for the build, packaging, and package checks to pass. Record the full Git commit SHA of the successful run and download **cli-release-candidates** from its **Artifacts** section. The final artifact is retained for 30 days. Intermediate **cli-release-staging** is retained for two days.
3. Unpack the Actions artifact. Confirm that the root contains `aiarc-<tag>-linux-x86_64.tar.gz`, `aiarc-<tag>-windows-x86_64.zip`, and `SHA256SUMS`. Keep those three files as provided by the successful run. Verify both packages before attaching them to a release.

   ```sh
   sha256sum --check SHA256SUMS
   ```

   On macOS, run `shasum -a 256 --check SHA256SUMS`.

4. In **Releases**, open a draft and select the release tag pointing to the exact commit SHA recorded in step 2. If the default branch has advanced, create the tag on the recorded commit before selecting it. Upload the two packages and `SHA256SUMS` to the draft. Check the tag, filenames, and hashes before publishing the draft manually.

If a job fails, inspect its log and rerun the workflow for the same commit and tag. If the intermediate artifacts have expired, rerun all jobs. Use the final artifact from a successful run. The **CLI release build** workflow produces candidate files, and publishing uses the release draft.

## Build a Linux package locally

From the checkout you intend to package, run the helper with Docker available. The helper uses the pinned official Debian Bookworm Rust image on linux/amd64. It fetches the locked Cargo dependencies, then builds, checks paths, and packages with container networking disabled. To use an existing vendor directory containing the locked source packages, append `--vendor-dir DIRECTORY` and have the pinned image cached locally.

```sh
bash script/build_linux_release_cli.sh v0.2.2 ./dist
```

The helper writes the Linux tar.gz to the output directory. Use a fresh output directory for a successful rebuild of the same tag.

## Verify packages locally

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
