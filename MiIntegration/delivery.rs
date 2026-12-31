// SPDX-License-Identifier: AGPL-3.0-only
//! anDrop host adapter. The SDK supplies the authenticated principal and the
//! final committed path. Neither a sender label nor a discovery ID is proof.
use crate::services::file_transfer::confirmation::SameAccountReceivePolicy as Decision;
use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use std::{fs, os::unix::fs::DirBuilderExt, path::{Path, PathBuf}, sync::OnceLock};
use uuid::Uuid;

#[derive(Deserialize)]
struct Preferences {
    name: String,
    automatic: bool,
    receive: bool,
}

struct Host {
    root: PathBuf,
    preferences: PathBuf,
}
static HOST: OnceLock<Host> = OnceLock::new();

fn private_dir(path: &Path) -> Result<()> {
    fs::DirBuilder::new().recursive(true).mode(0o700).create(path)?;
    ensure!(path.symlink_metadata()?.is_dir());
    Ok(())
}

pub fn initialize(profile: &Path) -> Result<PathBuf> {
    let root = profile.parent().context("profile")?.join("MiDelivery");
    let incoming = root.join("Incoming");
    for path in [&root, &incoming, &root.join("Ready")] {
        private_dir(path)?;
    }
    // Capture the owner once. An orphan may never use another app's policy.
    let preferences = root.join(format!("preferences-{}.json", unsafe { libc::getppid() }));
    ensure!(HOST.set(Host { root, preferences }).is_ok());
    Ok(incoming)
}

fn preferences() -> Option<Preferences> {
    let bytes = fs::read(&HOST.get()?.preferences).ok()?;
    serde_json::from_slice(&bytes).ok()
}

pub fn display_name() -> String {
    preferences().map(|p| p.name)
        .filter(|n| !n.trim().is_empty() && n.len() <= 63 && !n.chars().any(char::is_control))
        .unwrap_or_else(|| crate::NAME.into())
}

fn decide(current: &str, authenticated: &str, prefs: Option<Preferences>) -> Decision {
    match prefs {
        Some(p) if p.receive && !current.trim().is_empty() && current == authenticated => {
            if p.automatic { Decision::Accept } else { Decision::Prompt }
        }
        _ => Decision::Reject,
    }
}

pub fn policy(current: &str, authenticated: &str) -> Decision {
    decide(current, authenticated, preferences())
}

// Only the completion callback can publish a file. A separate UUID directory
// keeps duplicate names independent and lets Swift resume after restarting.
// Nothing in this queue is below Mi/, which the user may erase on sign-out.
fn publish(root: &Path, path: &Path) -> Result<()> {
    ensure!(path.parent() == Some(root.join("Incoming").as_path()));
    ensure!(path.symlink_metadata()?.is_file());
    let folder = root.join("Ready").join(Uuid::new_v4().to_string());
    fs::DirBuilder::new().mode(0o700).create(&folder)?;
    let name = path.file_name().context("missing filename")?;
    if let Err(e) = fs::rename(path, folder.join(name)) {
        let _ = fs::remove_dir(folder);
        return Err(e.into());
    }
    Ok(())
}

pub fn completed(path: &Path) {
    if let Some(host) = HOST.get() {
        if publish(&host.root, path).is_err() {
            // Leave the original untouched for recovery. Never sweep Incoming.
            let _ = fs::write(host.root.join("delivery-error"), b"1");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config(automatic: bool, receive: bool) -> Option<Preferences> {
        Some(Preferences { automatic, receive, name: "Mac".into() })
    }

    #[test]
    fn matching_current_account_and_host_permission_are_both_required() {
        assert_eq!(decide("a", "a", config(true, true)), Decision::Accept);
        assert_eq!(decide("a", "a", config(false, true)), Decision::Prompt);
        assert_eq!(decide("a", "b", config(true, true)), Decision::Reject);
        assert_eq!(decide("", "", config(true, true)), Decision::Reject);
        assert_eq!(decide("a", "a", config(true, false)), Decision::Reject);
        assert_eq!(decide("a", "a", None), Decision::Reject);
    }

    #[test]
    fn only_committed_paths_are_published_and_duplicate_names_survive() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let ready = root.join("Ready");
        fs::create_dir(&ready).unwrap();
        fs::create_dir(root.join("Incoming")).unwrap();
        let path = root.join("Incoming/test.jpeg");
        let part = root.join("Incoming/.partial");
        fs::write(&part, b"unfinished").unwrap();
        let unrelated = root.join("unrelated");
        fs::write(&unrelated, b"other").unwrap();
        assert!(publish(root, &unrelated).is_err());
        std::os::unix::fs::symlink(&unrelated, &path).unwrap();
        assert!(publish(root, &path).is_err());
        fs::remove_file(&path).unwrap();
        for bytes in [b"1", b"2"] {
            fs::write(&path, bytes).unwrap();
            publish(root, &path).unwrap();
        }
        assert!(part.exists() && unrelated.exists());
        let mut files: Vec<_> = fs::read_dir(ready).unwrap().map(|d| {
            fs::read(d.unwrap().path().join("test.jpeg")).unwrap()
        }).collect();
        files.sort();
        assert_eq!(files, [b"1", b"2"]);
    }
}
