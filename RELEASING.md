# Releasing

Releases are published to PyPI by GitHub Actions
([`.github/workflows/release.yml`](.github/workflows/release.yml)) using
[Trusted Publishing](https://docs.pypi.org/trusted-publishers/). No API token
is stored in the repository.

## One-time setup

1. On PyPI, open *Your account → Publishing → Add a new pending publisher* and
   enter:
   - PyPI project name: `resilient-http-client`
   - Owner: `elvinyao`
   - Repository name: `httpclient-dev-tools`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
2. Do the same on [TestPyPI](https://test.pypi.org/) with environment name
   `testpypi`.
3. In the GitHub repository, open *Settings → Environments* and create the
   environments `pypi` and `testpypi`. Adding yourself as a required reviewer
   on `pypi` makes every PyPI upload wait for your approval.

A pending publisher turns into a normal one after the first successful upload.

## Each release

1. Update `version` in `pyproject.toml`, add a section to `CHANGELOG.md`, and
   run `uv lock` so the lockfile records the new version.
2. Merge to `main` and wait for CI to pass.
3. Optional dry run: *Actions → Release → Run workflow* on `main`. This runs
   lockfile, lint, format, type, and test checks, builds the sdist and wheel,
   and uploads only to TestPyPI (never PyPI or GitHub Releases). Check
   `pip install -i https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ resilient-http-client`.
   TestPyPI refuses a second upload of the same version, so only do this once
   per version.
4. Tag and push:

   ```bash
   git tag v0.5.0
   git push origin v0.5.0
   ```

   The workflow checks that the tag matches `pyproject.toml`, runs lockfile,
   lint, format, `mypy`, and test checks, builds the sdist and wheel, runs
   `twine check`, installs and verifies the wheel in a clean Python 3.9
   environment, uploads to PyPI, and creates a GitHub release with the built
   files.

A version on PyPI can be yanked but never replaced, so fix problems with a new
patch version.
