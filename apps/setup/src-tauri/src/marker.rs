//! What Setup reads before it changes anything: whether an update holds the install, and whether Hermes is
//! installed already. Both files have one writer elsewhere; Setup only reads them.
//!
//! - `<root>/.hermes-update-in-progress`, written by `hermes update` while it works
//!   (`hermes.services.update.run`, `main`'s format): line 1 the owner's pid, line 2 when it started,
//!   line 3 `ct:<seconds>`. Its owner is alive when that pid runs and was created no later than `ct` (a
//!   reused pid is younger); where the creation time cannot be read, a marker older than 20 minutes is
//!   stale. The same rule as the desktop's hold (`apps/desktop/main/updates/hold.ts`). While it holds,
//!   Setup runs no stage (`main` refused the same way, marker.rs `busy_update_message`).
//! - `<install>/.hermes-bootstrap-complete`, written by the installer's last stage: `pinnedCommit`,
//!   `pinnedBranch`, `completedAt`.

use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

pub const UPDATE_MARKER: &str = ".hermes-update-in-progress";
pub const INSTALLED_MARKER: &str = ".hermes-bootstrap-complete";
const STALE_WITHOUT_IDENTITY: Duration = Duration::from_secs(20 * 60);
/// How far a creation time read here may sit after the recorded one (clock rounding).
const TOLERANCE_S: f64 = 2.0;

/// The Hermes home (`HERMES_HOME`, else the platform default the installers use).
pub fn home(env: impl Fn(&str) -> Option<String>) -> PathBuf {
    if let Some(home) = env("HERMES_HOME").filter(|value| !value.trim().is_empty()) {
        return PathBuf::from(home);
    }
    if cfg!(windows) {
        if let Some(local) = env("LOCALAPPDATA") {
            return PathBuf::from(local).join("hermes");
        }
    }
    let account = env(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).unwrap_or_else(|| ".".to_owned());
    PathBuf::from(account).join(".hermes")
}

/// The root of the profile tree holding `home`: the update marker is host-wide state kept there.
pub fn root(home: &Path) -> PathBuf {
    match (home.parent(), home.parent().and_then(Path::parent)) {
        (Some(parent), Some(grandparent)) if parent.file_name().is_some_and(|name| name == "profiles") => {
            grandparent.to_path_buf()
        }
        _ => home.to_path_buf(),
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct Marker {
    pub pid: u32,
    /// The owner's creation time in Unix seconds, when recorded.
    pub created_at: Option<f64>,
}

pub fn parse(text: &str) -> Option<Marker> {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let mut lines = text.split('\n').map(|line| line.strip_suffix('\r').unwrap_or(line));
    let pid = lines.next()?.parse::<u32>().ok().filter(|pid| *pid > 0)?;
    let created_at = lines.nth(1).and_then(|line| line.strip_prefix("ct:")).and_then(|value| {
        let plain = value.split_once('.').map_or(value, |(whole, _)| whole);
        (!plain.is_empty() && plain.bytes().all(|b| b.is_ascii_digit())).then(|| value.parse::<f64>().ok()).flatten()
    });
    Some(Marker { pid, created_at })
}

/// What the system says about a process.
pub trait Probe {
    fn running(&self, pid: u32) -> bool;
    fn creation_time(&self, pid: u32) -> Option<f64>;
}

pub struct System;

impl Probe for System {
    #[cfg(target_os = "linux")]
    fn running(&self, pid: u32) -> bool {
        Path::new(&format!("/proc/{pid}")).exists()
    }

    #[cfg(all(unix, not(target_os = "linux")))]
    fn running(&self, pid: u32) -> bool {
        // `kill -0` fails for a process of another user too ("Operation not permitted"): alive.
        std::process::Command::new("kill").args(["-0", &pid.to_string()]).output().is_ok_and(|done| {
            done.status.success() || String::from_utf8_lossy(&done.stderr).contains("not permitted")
        })
    }

    #[cfg(windows)]
    fn running(&self, _pid: u32) -> bool {
        true // no cheap probe here: the 20-minute rule decides (unverified: no Windows host)
    }

    #[cfg(target_os = "linux")]
    fn creation_time(&self, pid: u32) -> Option<f64> {
        let stat = std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
        let ticks: f64 = stat.get(stat.rfind(')')? + 2..)?.split(' ').nth(19)?.parse().ok()?;
        let boot = std::fs::read_to_string("/proc/stat").ok()?;
        let btime: f64 = boot.lines().find_map(|line| line.strip_prefix("btime "))?.trim().parse().ok()?;
        Some(btime + ticks / 100.0)
    }

    #[cfg(not(target_os = "linux"))]
    fn creation_time(&self, _pid: u32) -> Option<f64> {
        None
    }
}

/// Whether the marker's owner is still the update that wrote it; `age` is how long ago it was written.
pub fn owner_alive(marker: &Marker, age: Duration, probe: &impl Probe) -> bool {
    if !probe.running(marker.pid) {
        return false;
    }
    match (marker.created_at, marker.created_at.and_then(|_| probe.creation_time(marker.pid))) {
        (Some(recorded), Some(created)) => created <= recorded + TOLERANCE_S,
        _ => age < STALE_WITHOUT_IDENTITY,
    }
}

/// `main`'s words while an update runs, naming its process.
pub fn hold_message(pid: u32) -> String {
    format!(
        "An update is still finishing (process {pid}). Setup will not change Hermes while it runs: \
         try again when it completes."
    )
}

/// The live update holding the install under `root`, if any.
pub fn update_hold(root: &Path, probe: &impl Probe) -> Option<u32> {
    let path = root.join(UPDATE_MARKER);
    let marker = parse(&std::fs::read_to_string(&path).ok()?)?;
    let written = std::fs::metadata(&path).and_then(|meta| meta.modified()).ok()?;
    let age = SystemTime::now().duration_since(written).unwrap_or_default();
    owner_alive(&marker, age, probe).then_some(marker.pid)
}

#[derive(Clone, Debug, PartialEq, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Installed {
    pub commit: String,
    pub branch: Option<String>,
    pub completed_at: Option<String>,
}

/// The install the installer finished in `install`, as its last stage recorded it.
pub fn installed(install: &Path) -> Option<Installed> {
    let text = std::fs::read_to_string(install.join(INSTALLED_MARKER)).ok()?;
    let data: serde_json::Value = serde_json::from_str(&text).ok()?;
    let text_of = |key: &str| data.get(key).and_then(serde_json::Value::as_str).map(str::to_owned);
    Some(Installed { commit: text_of("pinnedCommit")?, branch: text_of("pinnedBranch"), completed_at: text_of("completedAt") })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::UNIX_EPOCH;

    /// Now, in Unix seconds (the clock `ct` is written with).
    fn now() -> f64 {
        SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |since| since.as_secs_f64())
    }

    struct Fake {
        running: bool,
        created: Option<f64>,
    }

    impl Probe for Fake {
        fn running(&self, _pid: u32) -> bool {
            self.running
        }
        fn creation_time(&self, _pid: u32) -> Option<f64> {
            self.created
        }
    }

    #[test]
    fn the_update_markers_format_parses_with_or_without_identity() {
        // As hermes.services.update.run writes it: pid, start time, ct:<time.time():.3f>.
        let marker = parse("4242\n2026-12-14T00:00:00+00:00\nct:1765670400.125\n").unwrap();
        assert_eq!(marker, Marker { pid: 4242, created_at: Some(1_765_670_400.125) });
        assert_eq!(parse("\u{feff}17\r\n2026-12-14\r\n").unwrap(), Marker { pid: 17, created_at: None });
        assert_eq!(parse("17\nx\nct:abc\n").unwrap().created_at, None);
        assert_eq!(parse("17\nx\nct:-5\n").unwrap().created_at, None);
        for broken in ["", "0\n", "-3\n", "abc\n", "\n17\n"] {
            assert_eq!(parse(broken), None, "{broken:?}");
        }
    }

    #[test]
    fn a_live_owner_holds_and_a_reused_pid_does_not() {
        let marker = Marker { pid: 9, created_at: Some(1000.0) };
        let young = Duration::from_secs(1);
        assert!(owner_alive(&marker, young, &Fake { running: true, created: Some(999.0) }));
        assert!(owner_alive(&marker, young, &Fake { running: true, created: Some(1001.5) }));
        assert!(!owner_alive(&marker, young, &Fake { running: true, created: Some(1003.0) }));
        assert!(!owner_alive(&marker, young, &Fake { running: false, created: Some(999.0) }));
    }

    #[test]
    fn without_identity_a_marker_is_stale_after_twenty_minutes() {
        let marker = Marker { pid: 9, created_at: None };
        let probe = Fake { running: true, created: None };
        assert!(owner_alive(&marker, Duration::from_secs(19 * 60), &probe));
        assert!(!owner_alive(&marker, Duration::from_secs(21 * 60), &probe));
    }

    #[test]
    fn a_profile_home_keeps_the_marker_at_its_root() {
        assert_eq!(root(Path::new("/h/.hermes/profiles/work")), PathBuf::from("/h/.hermes"));
        assert_eq!(root(Path::new("/h/.hermes")), PathBuf::from("/h/.hermes"));
    }

    #[test]
    fn this_process_holds_its_own_marker() {
        let dir = std::env::temp_dir().join(format!("hermes-setup-marker-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join(UPDATE_MARKER), format!("{}\nnow\nct:{:.3}\n", std::process::id(), now())).unwrap();
        let held = update_hold(&dir, &System);
        std::fs::remove_dir_all(&dir).unwrap();
        assert_eq!(held, Some(std::process::id()));
    }
}
