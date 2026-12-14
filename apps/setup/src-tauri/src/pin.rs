//! Which installer Setup runs, and which revision of Hermes it installs (`main`'s install_script.rs).
//!
//! The pin is a commit or a branch: baked in at build time (`HERMES_SETUP_PIN_COMMIT`,
//! `HERMES_SETUP_PIN_BRANCH`), or given at run time (`HERMES_SETUP_COMMIT`, `HERMES_SETUP_BRANCH`). Every
//! stage gets it as `-Commit` / `-Branch`, so the repository stage clones exactly the tree the installer
//! was written for.
//!
//! Where the installer comes from, first match wins:
//! 1. `HERMES_SETUP_INSTALLER`: a script on disk (a checkout, the tests);
//! 2. a pin: the installer at that revision, downloaded from the repository on every attempt (never a
//!    copy from before: a branch moves, and a stale installer would drive a tree it predates), to
//!    `<home>/bootstrap-cache/`; a download that fails stops the install so "Try again" fetches again;
//! 3. no pin: the installer bundled into the app when it was built (a build from a checkout).

use std::io::Read;
use std::path::{Path, PathBuf};
use std::time::Duration;

/// The repository the installer is fetched from: `<base>/<commit or branch>/packaging/<file>`.
pub const DEFAULT_SOURCE: &str = "https://raw.githubusercontent.com/NousResearch/hermes-agent";
/// PowerShell 5.1 reads a `.ps1` without a byte order mark in the ANSI code page (`main` #67193).
const UTF8_BOM: &[u8] = &[0xEF, 0xBB, 0xBF];
const MAX_SCRIPT_BYTES: u64 = 4 << 20;

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Pin {
    pub commit: Option<String>,
    pub branch: Option<String>,
}

impl Pin {
    /// The run-time values over the build-time ones; `env` reads a variable.
    pub fn resolve(env: impl Fn(&str) -> Option<String>) -> Self {
        let pick = |runtime: &str, built: Option<&'static str>| {
            env(runtime).or_else(|| built.map(str::to_owned)).map(|value| value.trim().to_owned()).filter(|v| !v.is_empty())
        };
        Self {
            commit: pick("HERMES_SETUP_COMMIT", option_env!("HERMES_SETUP_PIN_COMMIT")),
            branch: pick("HERMES_SETUP_BRANCH", option_env!("HERMES_SETUP_PIN_BRANCH")),
        }
    }

    /// The revision the installer is fetched at (the commit when there is one), None without a pin, or why
    /// the pin cannot name one.
    pub fn reference(&self) -> Result<Option<&str>, String> {
        if let Some(commit) = &self.commit {
            if !is_commit(commit) {
                return Err(format!("the pinned commit `{commit}` is not a git commit id"));
            }
        }
        if let Some(branch) = &self.branch {
            if !is_branch(branch) {
                return Err(format!("the pinned branch `{branch}` is not a branch name"));
            }
        }
        Ok(self.commit.as_deref().or(self.branch.as_deref()))
    }

    /// The installer's arguments for this pin (both installers take the PowerShell spellings).
    pub fn args(&self) -> Vec<String> {
        let mut out = Vec::new();
        if let Some(commit) = &self.commit {
            out.extend(["-Commit".to_owned(), commit.clone()]);
        }
        if let Some(branch) = &self.branch {
            out.extend(["-Branch".to_owned(), branch.clone()]);
        }
        out
    }
}

/// 7 to 40 hexadecimal digits (`main`'s is_valid_commit).
pub fn is_commit(text: &str) -> bool {
    (7..=40).contains(&text.len()) && text.chars().all(|c| c.is_ascii_hexdigit())
}

/// A name that can only be a branch in a URL path: no `..`, no leading `-` or `/`, plain characters.
fn is_branch(text: &str) -> bool {
    !text.is_empty()
        && !text.starts_with(['-', '/'])
        && !text.ends_with('/')
        && !text.contains("..")
        && !text.contains("//")
        && text.chars().all(|c| c.is_ascii_alphanumeric() || "._-/".contains(c))
}

/// A flat file name for a revision (`main`'s sanitize_ref).
fn flat(reference: &str) -> String {
    reference.chars().map(|c| if c.is_ascii_alphanumeric() || ".-_".contains(c) { c } else { '_' }).collect()
}

/// The installer for this platform's file name.
pub fn file_name() -> &'static str {
    if cfg!(windows) {
        "install.ps1"
    } else {
        "install.sh"
    }
}

/// The installer at `reference`, downloaded from `source` into `cache` (written whole, then renamed into
/// place, so a cut download is never run).
pub fn download(source: &str, reference: &str, cache: &Path) -> Result<PathBuf, String> {
    let name = file_name();
    let url = format!("{}/{reference}/packaging/{name}", source.trim_end_matches('/'));
    let short = if is_commit(reference) && reference.len() > 12 { &reference[..12] } else { reference };
    let failed = |why: String| format!("could not download the installer for {short} ({why}): {url}");
    let client = reqwest::blocking::Client::builder()
        .connect_timeout(Duration::from_secs(10))
        .timeout(Duration::from_secs(60))
        .user_agent("hermes-setup")
        .build()
        .map_err(|error| failed(error.to_string()))?;
    let response = client.get(&url).send().map_err(|error| failed(error.to_string()))?;
    if !response.status().is_success() {
        return Err(failed(format!("HTTP {}", response.status().as_u16())));
    }
    let mut body = Vec::new();
    response.take(MAX_SCRIPT_BYTES).read_to_end(&mut body).map_err(|error| failed(error.to_string()))?;
    let body = prepared(name, body).map_err(failed)?;
    std::fs::create_dir_all(cache).map_err(|error| format!("cannot create {}: {error}", cache.display()))?;
    let target = cache.join(format!("{}-{}", flat(reference), name));
    let partial = target.with_extension("part");
    std::fs::write(&partial, &body)
        .and_then(|()| std::fs::rename(&partial, &target))
        .map_err(|error| format!("cannot save the installer to {}: {error}", target.display()))?;
    Ok(target)
}

/// The bytes to save: a shell script must be one (a captive portal's page is not); a `.ps1` gets the byte
/// order mark PowerShell 5.1 needs, once.
fn prepared(name: &str, body: Vec<u8>) -> Result<Vec<u8>, String> {
    if name.ends_with(".sh") {
        return if body.starts_with(b"#!") { Ok(body) } else { Err("the answer is not a shell script".to_owned()) };
    }
    if body.starts_with(UTF8_BOM) {
        return Ok(body);
    }
    Ok([UTF8_BOM, &body].concat())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env<'a>(pairs: &'a [(&'a str, &'a str)]) -> impl Fn(&str) -> Option<String> + 'a {
        move |key| pairs.iter().find(|(k, _)| *k == key).map(|(_, v)| (*v).to_owned())
    }

    #[test]
    fn a_commit_pin_names_the_commit_and_both_reach_the_installer() {
        let pin = Pin::resolve(env(&[("HERMES_SETUP_COMMIT", " 02d26981d3d4ad50e142399b8476f59ad5953ff0 "),
                                     ("HERMES_SETUP_BRANCH", "release/1.2")]));
        assert_eq!(pin.reference(), Ok(Some("02d26981d3d4ad50e142399b8476f59ad5953ff0")));
        assert_eq!(pin.args(), ["-Commit", "02d26981d3d4ad50e142399b8476f59ad5953ff0", "-Branch", "release/1.2"]);
    }

    #[test]
    fn a_branch_pin_alone_names_the_branch() {
        let pin = Pin { commit: None, branch: Some("main".into()) };
        assert_eq!(pin.reference(), Ok(Some("main")));
        assert_eq!(pin.args(), ["-Branch", "main"]);
    }

    #[test]
    fn no_pin_means_the_bundled_installer() {
        let pin = Pin::resolve(env(&[("HERMES_SETUP_COMMIT", "  ")]));
        if option_env!("HERMES_SETUP_PIN_COMMIT").is_none() && option_env!("HERMES_SETUP_PIN_BRANCH").is_none() {
            assert_eq!(pin.reference(), Ok(None));
            assert!(pin.args().is_empty());
        }
    }

    #[test]
    fn a_pin_that_cannot_be_a_revision_is_refused() {
        for commit in ["02d269", "not-a-sha", "02d26981d3d4ad50e142399b8476f59ad5953ff0aa"] {
            let pin = Pin { commit: Some(commit.into()), branch: None };
            assert!(pin.reference().is_err(), "{commit}");
        }
        for branch in ["../main", "-x", "a//b", "main/", "a b", "x?y"] {
            let pin = Pin { commit: None, branch: Some(branch.into()) };
            assert!(pin.reference().is_err(), "{branch}");
        }
        assert!(Pin { commit: Some("02d2698".into()), branch: None }.reference().is_ok());
    }

    #[test]
    fn revisions_become_flat_file_names() {
        assert_eq!(flat("bb/gui"), "bb_gui");
        assert_eq!(flat("release/1.2.3"), "release_1.2.3");
    }

    #[test]
    fn a_ps1_gets_one_byte_order_mark_and_a_shell_script_none() {
        let once = prepared("install.ps1", b"Write-Host hi\n".to_vec()).unwrap();
        assert!(once.starts_with(UTF8_BOM) && once[UTF8_BOM.len()..] == *b"Write-Host hi\n");
        assert_eq!(prepared("install.ps1", once.clone()).unwrap(), once);
        assert_eq!(prepared("install.sh", b"#!/bin/sh\n".to_vec()).unwrap(), b"#!/bin/sh\n");
        assert!(prepared("install.sh", b"<html>sign in</html>".to_vec()).is_err());
    }
}
