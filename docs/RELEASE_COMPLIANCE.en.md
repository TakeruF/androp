# Release compliance steps

[简体中文](RELEASE_COMPLIANCE.md) · English

These steps apply to beta and stable releases. [LICENSE_AUDIT](LICENSE_AUDIT.en.md) holds the findings and the notes on the license terms.

## How it works

1. `build.py` computes a digest of the build inputs on the allowlist in `scripts/source_manifest.py`. It records the digest and the commit in `Contents/Resources/Source.json` and adds the license files before signing.
2. A build signed with a Developer ID stops if an input has uncommitted changes, or if a file changes during the build.
3. `package-corresponding-source.py` uses the same allowlist and creates the archives from the commit, not from the working folder.
4. `check-license-compliance.py` confirms that the app, archives, commit and download page agree.

When you add a file that the build needs, also add it to the allowlist in `scripts/source_manifest.py`.

| Script | Purpose |
| --- | --- |
| `scripts/check-engine.py` | Compares a reused Python engine with the source. `build.py --ui-only` runs it automatically |
| `scripts/build-mi.py` | Builds anDropMi and creates `Mi-source.zip` and the notices |
| `scripts/collect-rust-licenses.py` | Collects the notices of linked Rust crates and checks license compatibility |
| `scripts/fetch-dependency-sources.py` | Downloads, verifies and stores third-party source |
| `scripts/package-corresponding-source.py` | Creates the corresponding source, its metadata and the source section of the release notes |
| `scripts/check-license-compliance.py` | Checks a release before and after publication |
| `scripts/test-source-build.py` | Extracts the source into an empty folder and confirms that it builds |

The examples below use these values:

```sh
V=1.4.1 B=14155
ARM=/path/to/arm64/anDrop.app
INTEL=/path/to/x86_64/anDrop.app
```

## 1. When dependencies change

- **Rust** Update `NativeMi/Cargo.lock` and build. The build stops on an unknown license or a missing license text. Review it before updating `ACCEPTED` or `NativeMi/licenses/`.
- **Upstream SDK** Update the commit in `NativeMi/prepare.py`, `NativeMi/upstream-files.txt` and `NativeMi/CHANGES.md` together. Record the date and content of each modification.
- **Python and runtimes** Run `collect-licenses.py` in the actual build environment and update `ThirdPartyNotices/RUNTIMES.txt` and `scripts/dependency-sources.json`. Then create the archive under a new name and update `third_party_source` in `release.json`.

```sh
python3 scripts/fetch-dependency-sources.py --output build/source/anDrop-$V-third-party-sources.zip
```

## 2. Build

Commit your changes first. Licenses and source are added before signing. **Do not modify the app after signing.**

```sh
# Build anDropMi for both architectures at once
python3 scripts/build-mi.py --arch arm64 --arch x86_64 --version $V --build $B --output build/mi-$B

# Signing and notarization are unchanged. Both apps use the same anDropMi output
ANDROP_VERSION=$V ANDROP_BUILD=$B ANDROP_MI_DIR=build/mi-$B .venv/bin/python build.py
```

`build.py` builds for the architecture of the Mac it runs on, so create each app in its own environment. Only `--xiaomi-dev` includes anDropMi. When `--ui-only` reuses an engine, a Developer ID build stops if the bytecode does not match the current source.

## 3. Create and check the corresponding source

`scripts/release.py package` performs these steps for stable releases. For a beta, run:

```sh
python3 scripts/build-mi.py --vendor-only build/mi-vendor
python3 scripts/package-corresponding-source.py --version $V --build $B --app "$ARM" --app "$INTEL" \
    --mi-source "$ARM/Contents/Resources/Mi-source.zip" --vendor build/mi-vendor --output build/source/$B
python3 scripts/check-license-compliance.py --version $V --build $B --app "$ARM" --app "$INTEL" \
    --source build/source/$B --release
python3 scripts/test-source-build.py build/source/$B/anDrop-$V-$B-source.zip \
    --mi-source build/source/$B/anDropMi-$V-$B-source.zip --python .venv/bin/python
```

Omit `--mi-source` and `--vendor` for a build without anDropMi.

| Output | Use |
| --- | --- |
| `anDrop-$V-$B-source.zip` | Publish |
| `anDropMi-$V-$B-source.zip` | Publish |
| `source-$B.json` | Updates the download site |
| `source-$B.md` | Append to the release notes |

## 4. Publish

Follow this order. Otherwise, links on the download page break until the files arrive.

1. Add the DMGs and corresponding source to the release. If the third-party source changed, add that archive too.
2. Append `source-$B.md` to the release notes.
3. In `TakeruF/me`, run the following, review the changes and deploy. Older links are kept.

   ```sh
   node scripts/update-androp-beta.mjs source-$B.json <folder with both DMGs>
   npm run lint && npm run build:edgeone && npm run verify:export
   ```

4. Check the published downloads.

   ```sh
   python3 scripts/check-license-compliance.py --version $V --build $B --source build/source/$B \
       --site /path/to/me/src/lib/androp-beta.json --online
   ```

Do not delete published source while you still distribute the binaries of that version. Use section 6 to decide how long to keep it after distribution ends.

## 5. Checklist before publishing

Checked automatically:

- [ ] The binaries, `Source.json` and archives have the same version and build number
- [ ] The build commit is recorded and there were no uncommitted changes
- [ ] The archive contents match the commit and the digest in the app
- [ ] Every upstream SDK file matches the pinned commit
- [ ] The app and archive have the same `Cargo.lock`, and the source of every crate is included
- [ ] The full GPL and AGPL texts, NOTICE and third-party notices are present
- [ ] The ZIP files are intact and contain only allowed files
- [ ] There are no private keys, tokens, signer names, MAC addresses or home folder paths
- [ ] Both arm64 and x86_64 are present
- [ ] SHA-256 values and sizes match the metadata and download page

Checked by a person:

- [ ] The list and contents of the files to publish were reviewed. Automated checks only find known formats
- [ ] `NativeMi/CHANGES.md` describes and dates the latest modifications
- [ ] The source was added to the release before the download page was published
- [ ] `dist/<version>/private/`, signing and notarization records are not included
- [ ] A professional was consulted, if needed, about new kinds of dependencies or distribution

## 6. Older builds

Apps up to build 14154 have no `Source.json`, so use `--legacy`. This check alone does not prove that source and binaries correspond. The audit record describes how builds 14149–14154 were compared and the results.

```sh
python3 scripts/check-license-compliance.py --legacy --version 1.4.1 --build 14154 \
    --source build/source/14154 --app "$ARM" --app "$INTEL"
```

If the exact source of a version cannot be established, do not publish the source of a similar version as its corresponding source.
