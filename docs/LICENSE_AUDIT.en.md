# License audit

[简体中文](LICENSE_AUDIT.md) · English

Audit date: 2027-01-01 (publication status updated 2027-01-02). Scope: anDrop 1.4.0, 1.4.1 Beta 14149–14154 and the download site [TakeruF/me](https://github.com/TakeruF/me)

This is a technical record, not legal advice. “Matters that need legal judgment” is written on the assumption that a professional will be consulted. For the release steps, see [RELEASE_COMPLIANCE](RELEASE_COMPLIANCE.en.md).

## 1. Summary

- The main program remains GPL-3.0-only and anDropMi remains AGPL-3.0-only.
- The published DMGs contained the full license texts, but **the corresponding source of the main program in the betas had not been published**. This was the most serious problem.
- The DMGs of 14153 and 14154 did contain the source of anDropMi. They lacked the source of its dependency crates, some upstream files and dated modification notices.
- The actual source of builds 14149–14154 was identified and compared with the binaries. Corresponding source was added to each GitHub release on 2027-01-02.
- From now on, the release check fails if the source digest recorded in the app does not match the archives to be published.

## 2. Components and licenses

| Component | License | Contents |
| --- | --- | --- |
| anDrop main program | GPL-3.0-only | Swift app, Share Extension and Python engine |
| anDropMi | AGPL-3.0-only | `NativeMi/` and modified XiaomiInterconnect. Runs as a child process and exchanges JSON over standard input and output |
| XiaomiInterconnect v0.1.0 | AGPL-3.0-only | Commit `652d13943ac0f30c24e37d1416797ce376a53195`, the same as the upstream tag v0.1.0 |
| Other dependencies | Their own licenses | Included in `ThirdPartyNotices/` |

The upstream files have no copyright lines. Based on the upstream repository and its history, this project names the authors as “YunZiA and contributors”. No copyright holder was guessed.

The texts of `LICENSE` and `Mi-AGPL.txt` match the full GPL-3.0 and AGPL-3.0 texts returned by GitHub's license API, apart from whitespace and http/https in URLs. gnu.org could not be reached during the audit.

## 3. Findings on the distributed files

13 DMGs were mounted read-only and examined. SHA-256, version, build number and architecture all matched the published information. The app signatures and notarization are valid. All 13 DMG containers have a valid Developer ID signature and timestamp, but the containers themselves are not notarized, as the existing documentation says.

| Version | anDropMi | Licenses in the app | Corresponding source at the time of the audit | Actual build source |
| --- | --- | --- | --- | --- |
| 1.4.0 (14048) arm64 | No | Full GPL, NOTICE, third-party notices | Published as tag `v1.4.0` | Engine matches the tag. Swift not compared |
| 14149–14152, both architectures | No | Full GPL, NOTICE, third-party notices | **Not published** | Identified |
| 14153 and 14154, both architectures | Yes | The above plus the full AGPL, Mi-Notice and a dependency list | Main program **not published**. anDropMi included as `Mi-source.zip` | Identified |

### Comparing the actual build source

The betas were built from working copies outside git. The following comparisons established that those copies are the corresponding source:

- **Swift** All four programs of all six builds were rebuilt for both architectures. Every byte except the signature matched, including the UUID
- **Python engine** The bytecode of every module and bundled script matched. `scripts/check-engine.py` reproduces this check
- **anDropMi** 14153 and 14154 were rebuilt at their original paths. They matched except for the signature and linker UUID

The compared copies were saved as commits without modification.

| Build | Commit |
| --- | --- |
| 14149 | `13f7017` |
| 14150 | `03c4ae0` |
| 14151 | `658a4d0` |
| 14152 | `891d7f8` |
| 14153 | `d75cf7f` |
| 14154 | `db0829d` |

The arm64 working copy of 14149 had been edited after the build, so the Intel copy, which matched the binaries, was used.

### Mi-source.zip

The file is present and intact in both architectures of 14153 and 14154. It contains `NativeMi/`, the generated source, the upstream SDK, `Cargo.lock` and build steps. The following was missing:

- The source of 240 dependency crates
- The upstream `src/` read by `NativeMi/prepare.py`
- The scripts and patches that add the host integration in 14154 (the patched source was included)
- The author and date of the modifications in each modified file

## 4. Problems and fixes

Section numbers apply to both GPLv3 and AGPLv3 unless noted.

| Severity | Problem | Basis | Fix |
| --- | --- | --- | --- |
| High | No corresponding source for the main program of the betas | Section 6 | Created archives for six builds. Now generated automatically |
| High | GitHub's automatic “Source code” is the download site's source and can be mistaken for the app's | Section 6(d) | Stated clearly in the release notes, NOTICE and site |
| Medium | Modified files lack dated modification notices | Section 5(a) | `prepare.py` adds notices. Added `NativeMi/CHANGES.md` |
| Medium | Dependency source and some inputs of anDropMi are missing | Sections 1 and 6 | Provided a complete archive with every crate and upstream file |
| Medium | NOTICE does not mention anDropMi or the AGPL | Sections 4 and 5 | Added to the Chinese and English NOTICE, README and documentation |
| Medium | `docs/xiaomi-account.md` says the feature is limited to Xiaomi Dev | Factual error | Replaced with a table of versions that include it |
| Medium | `--xiaomi-dev` cannot be built without an already signed app | Section 1 (scripts needed to build) | Added a way to build from published source only |
| Medium | The Rust notices do not match what is actually linked | Each license | Collected automatically per target. Added the full MIT text for the objc2 family and the standard library notices |
| Low | Notices are missing for 23 Rust crates statically linked by cryptography | Each license | Added `ThirdPartyNotices/cryptography-rust/` |
| Low | The list of runtimes covers arm64 only | Each license | Added `ThirdPartyNotices/RUNTIMES.txt` |
| Low | The published anDropMi contains paths of the build environment | Privacy | Paths are replaced during the build. None remain in new binaries |

The published DMGs were not changed.

## 5. Rust dependencies

`cargo metadata` was evaluated for each target to separate the entries in `Cargo.lock` from what is actually included.

- `Cargo.lock`: 243 packages (240 external, 3 local)
- Linked into anDropMi: 181, the same for arm64 and x86_64
- Macros and build scripts used only during the build are listed separately

There are no unknown licenses, and all of them can be combined with AGPL-3.0-only. `scripts/collect-rust-licenses.py` fails if it finds a license outside the allowlist or a missing text. The packages of four objc2 crates do not contain a full license text, so the standard MIT text in `NativeMi/licenses/` is used.

## 6. Scope of the corresponding source

Section 1 covers the source and scripts needed to generate, install, run and modify the object code. System Libraries and general-purpose tools used unmodified are excluded.

| Included | Location |
| --- | --- |
| All source of the main program, build scripts, settings, pinned dependency versions, steps and licenses | `anDrop-<version>-<build>-source.zip` |
| `NativeMi/`, the upstream SDK, modified source, every crate, steps and the full AGPL | `anDropMi-<version>-<build>-source.zip` |
| Source of 41 items, including Python, OpenSSL, Sparkle, PyInstaller and the Python packages | `anDrop-1.4.1-third-party-sources.zip` |

Tests, research scripts, verification logs, data from real devices and signing settings are not included. Manufacturer logos are outside the GPL grant. The build needs them, so they are included with the same notes as in the existing public repository.

## 7. Matters that need legal judgment

### Technical facts

- anDropMi is a separate executable. It shares no address space with the main program, which does not link it.
- The main program starts and stops it and communicates through its own JSON messages. It is not intended for use on its own.
- Both are distributed in the same DMG and app bundle, and anDropMi inherits the main program's sandbox.
- It communicates directly with the phone over the LAN. The phone runs Xiaomi's software and does not show any anDropMi interface.
- The app is signed with a Developer ID. Users can run a modified version with a local signature.

### What the license texts say

- Section 13 of GPLv3 and section 13 of AGPLv3 allow linking and combining with each other. The GPL part stays under the GPL, and the network clause in section 13 of the AGPL applies to the combination.
- Under section 5, a license does not extend to the other parts of an aggregate of independent works that do not form a larger program.
- Section 6(d) allows source to be offered through equivalent access to that of the object code. It may be on another server, but clear directions must be next to the object code. The distributor remains obliged to keep it available for as long as needed.
- Section 13 of the AGPL requires a modified version to offer source to “all users interacting with it remotely through a computer network”. It applies if the version supports such interaction.
- The Installation Information terms in section 6 apply when object code is conveyed as part of a transaction that transfers the right of possession and use of a User Product.
- Section 10 prohibits further restrictions on the rights of recipients.

### Matters that need legal judgment

| Question | Why opinions may differ | Current approach (recommended measures) |
| --- | --- | --- |
| Are the main program and anDropMi independent works? | They are separate processes, but designed for each other and distributed as a whole | Provide complete source and notices for both, so that either conclusion holds |
| Does a dedicated JSON IPC create a combined work? | The FSF FAQ says programs that communicate through pipes are normally separate, but leaves room for a combination if they exchange complex internal data | As above. Separate processes alone are not used to rule out the effect of the AGPL |
| How far does section 13 apply? | Whether this is a combined work affects the reach of section 13 of the AGPL | Provide the source of the main program in the same place as that of anDropMi |
| Is LAN communication within one account “remote interaction”? | It takes place between devices, and the other user may not be operating anDropMi | Link to the source from the settings on the Mac |
| Must users of the phone be informed? | As above. A notice cannot be shown on the phone | Anyone can download the source free of charge from a public page |
| Does `Mi-source.zip` alone satisfy section 6? | It does not contain every crate and relies on crates.io | Provide the complete archive on a public page |
| How much dependency source must be provided? | Permissive licenses normally do not require source, but opinions may differ on whether it belongs to the corresponding source of a combined work | Store and provide the source of the included versions |
| Developer ID signing and Installation Information | Downloading an app is unlikely to count as a transfer of a User Product, but this could depend on how it is sold | Provide steps to build and run without a signing key |
| Distribution through the Mac App Store | The store terms may be a further restriction under section 10. This project alone cannot grant permission for third parties such as upstream and mtapy | Do not distribute versions with anDropMi in the store. Consult a professional before submitting the main program too |
| Past distribution | Binaries were distributed for a time without corresponding source. How termination and reinstatement under section 8 apply depends on the facts | Publish past source early and record what happened |

### Required and recommended measures

| Category | Measures |
| --- | --- |
| Required, as we read the terms | Full license texts, copyright notices, warranty disclaimers, the fact and date of modifications, corresponding source of the distributed version, third-party notices |
| Recommended to reduce risk | Storing all dependency source, a public page that users of the other device can open, links in the app, comparison by rebuilding, continued inclusion of `Mi-source.zip` |

## 8. Remaining notes

- Corresponding source for 14149–14154 was published on 2027-01-02. How to treat the earlier period of distribution without source still needs the legal judgment described in section 7.
- 14155 was released after the audit with its corresponding source. The two published DMGs were checked on 2027-01-02. Signatures and notarization are valid, all 61 checks in `check-license-compliance.py` passed, and the Python engine matches the published source archive. The Swift programs and anDropMi were not rebuilt for a byte-by-byte comparison.
- On the beta branch, `build.py --app-store` includes anDropMi. There is currently no plan to submit to the Mac App Store. Remove the component first if that changes.
- The Swift binaries of 1.4.0 were not compared by rebuilding.
- During the audit, the Intel versions were rebuilt and compared on a Mac with Apple silicon. `main` has since been built successfully on an Intel runner in CI.
- Manufacturer logos are subject to their owners' terms. This audit did not determine whether they may be redistributed.
