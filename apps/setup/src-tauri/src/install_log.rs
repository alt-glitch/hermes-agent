//! Every line the installer and `hermes update` print in the window, also kept in
//! `<home>/logs/bootstrap-installer.log` (`main`'s paths.rs `log_path` and `init_logging`, the same crates):
//! the window's output is gone once it closes, and the file is what a person sends when an install failed.
//! The failure screen names it. `HERMES_BOOTSTRAP_LOG` sets the level filter, as in `main`.
//!
//! Written as each line arrives (not through `main`'s background writer): the file holds every line the
//! window has shown, including the last ones before the window closes.
//! A log that cannot be opened is skipped: the install never fails for it.

use std::path::{Path, PathBuf};

const FILE: &str = "bootstrap-installer.log";

pub fn path(home: &Path) -> PathBuf {
    home.join("logs").join(FILE)
}

/// Sends `tracing` events to the log under `home`; once per process.
pub fn init(home: &Path) {
    let file = path(home);
    let Some(folder) = file.parent() else { return };
    if let Err(error) = std::fs::create_dir_all(folder) {
        eprintln!("[hermes-setup] could not create the log folder {}: {error}", folder.display());
        return;
    }
    let filter = tracing_subscriber::EnvFilter::try_from_env("HERMES_BOOTSTRAP_LOG")
        .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info"));
    let _ = tracing_subscriber::fmt()
        .with_env_filter(filter)
        .with_writer(tracing_appender::rolling::never(folder, FILE))
        .with_ansi(false)
        .with_target(true)
        .try_init();
}

/// One line a child printed, under the stage it belongs to (`update` for `--update`).
pub fn line(stage: &str, stderr: bool, text: &str) {
    if stderr {
        tracing::warn!(target: "bootstrap.log", stage = %stage, "stderr: {text}");
    } else {
        tracing::info!(target: "bootstrap.log", stage = %stage, "{text}");
    }
}
