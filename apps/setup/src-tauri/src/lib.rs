//! Hermes Setup: installs Hermes Agent with a window instead of a terminal, by driving the platform's own
//! installer (`install.sh`, or `install.ps1` on Windows, bundled beside the app from this revision)
//! through its stage protocol:
//!
//! - `-Manifest` prints `{"protocol_version": 1, "stages": [...]}`: what runs, in order, and which
//!   stages would need a person at a terminal;
//! - `-Stage NAME -Json -NonInteractive` runs one stage, streams its output, and ends with one line
//!   `{"ok", "stage", "skipped", "reason"}`. A stage that needs input is skipped with a reason, unless
//!   the choice is already made (`-InstallGatewayService` / `-NoGatewayService`).
//!
//! Both installers accept the PowerShell spellings, so one argument list serves every platform. The
//! window shows each stage as it runs and its live output; the installer stays the only code that
//! changes the computer, so a terminal install and a Setup install are the same install.
//!
//! Which installer runs and which revision it installs: `pin.rs` (a pinned revision's installer is
//! downloaded, every stage gets `-Commit` / `-Branch`). Nothing runs while `hermes update` holds the
//! install, and a finished install is recognised: `marker.rs`.
//!
//! `--update` (`main`'s desktop handed its updates to Setup this way) is not a Setup mode in this version:
//! the app updates itself through `hermes update`; the window says so and installs nothing on its own.

mod marker;
mod pin;

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::ipc::Channel;
use tauri::{AppHandle, Manager, State};

use crate::pin::Pin;

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Stage {
    pub name: String,
    pub title: String,
    pub category: String,
    pub needs_user_input: bool,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct Manifest {
    pub protocol_version: u32,
    pub stages: Vec<Stage>,
}

/// The one result line a stage ends with.
#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Frame {
    pub ok: bool,
    pub stage: String,
    pub skipped: bool,
    #[serde(default)]
    pub reason: Option<String>,
}

/// One line of a stage's output, as it arrives.
#[derive(Clone, Serialize)]
#[serde(tag = "stream", content = "text", rename_all = "lowercase")]
pub enum Line {
    Stdout(String),
    Stderr(String),
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Options {
    /// Run the gateway at login (`-InstallGatewayService`) or record that it should not (`-NoGatewayService`).
    pub gateway_service: bool,
}

/// A variable that is set and not empty.
fn env(key: &str) -> Option<String> {
    std::env::var(key).ok().filter(|value| !value.trim().is_empty())
}

/// The installer this attempt runs, found (or downloaded) once per Install / Try again.
#[derive(Default)]
struct Attempt(Mutex<Option<Installer>>);

#[derive(Clone)]
struct Installer {
    script: PathBuf,
    pin: Pin,
}

impl Installer {
    fn locate(app: &AppHandle) -> Result<Self, String> {
        let pin = Pin::resolve(env);
        let script = match (env("HERMES_SETUP_INSTALLER"), pin.reference()?) {
            (Some(path), _) => PathBuf::from(path),
            (None, Some(reference)) => {
                let source = env("HERMES_SETUP_SOURCE").unwrap_or_else(|| pin::DEFAULT_SOURCE.to_owned());
                pin::download(&source, reference, &marker::home(env).join("bootstrap-cache"))?
            }
            (None, None) => app
                .path()
                .resource_dir()
                .map_err(|error| format!("cannot find the app's resources: {error}"))?
                .join("installer")
                .join(pin::file_name()),
        };
        if !script.is_file() {
            return Err(format!("the installer is missing from this app: {}", script.display()));
        }
        Ok(Self { script, pin })
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = if cfg!(windows) {
            let mut powershell = Command::new("powershell.exe");
            powershell.args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]);
            powershell
        } else {
            Command::new("sh")
        };
        command.arg(&self.script).args(args).args(self.pin.args()).stdin(Stdio::null());
        command
    }
}

/// Refuses while a live `hermes update` holds the install.
fn not_held() -> Result<(), String> {
    match marker::update_hold(&marker::root(&marker::home(env)), &marker::System) {
        Some(pid) => Err(marker::hold_message(pid)),
        None => Ok(()),
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct InstallState {
    /// The install the installer last finished here, if any (the window then offers a repair).
    installed: Option<marker::Installed>,
    /// Why Setup will not change anything now (an update holds the install).
    held: Option<String>,
    /// Setup was started for something it does not do in this version, and what to do instead.
    notice: Option<String>,
}

#[tauri::command]
fn install_state() -> InstallState {
    let home = marker::home(env);
    let install = env("HERMES_INSTALL_DIR").map_or_else(|| home.join("hermes-agent"), PathBuf::from);
    InstallState {
        installed: marker::installed(&install),
        held: not_held().err(),
        notice: std::env::args().skip(1).any(|arg| arg == "--update").then(|| {
            "Hermes Setup does not run updates in this version: Hermes updates itself from the app, or run \
             `hermes update` in a terminal. Installing again here repairs the install."
                .to_owned()
        }),
    }
}

fn frame_of(line: &str) -> Option<Frame> {
    line.trim().starts_with('{').then(|| serde_json::from_str(line.trim()).ok()).flatten()
}

#[tauri::command]
async fn manifest(app: AppHandle, attempt: State<'_, Attempt>) -> Result<Manifest, String> {
    not_held()?;
    let locating = app.clone();
    let installer = tauri::async_runtime::spawn_blocking(move || Installer::locate(&locating))
        .await
        .map_err(|error| error.to_string())??;
    *attempt.0.lock().map_err(|error| error.to_string())? = Some(installer.clone());
    tauri::async_runtime::spawn_blocking(move || {
        let output = installer
            .command(&["-Manifest"])
            .output()
            .map_err(|error| format!("could not start the installer: {error}"))?;
        let stdout = String::from_utf8_lossy(&output.stdout);
        let last = stdout.lines().rev().find(|line| !line.trim().is_empty()).unwrap_or("");
        serde_json::from_str::<Manifest>(last).map_err(|error| {
            let said = String::from_utf8_lossy(&output.stderr);
            format!("the installer did not list its stages ({error}): {}", said.trim())
        })
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn run_stage(
    attempt: State<'_, Attempt>,
    name: String,
    options: Options,
    on_line: Channel<Line>,
) -> Result<Frame, String> {
    not_held()?;
    let installer = attempt
        .0
        .lock()
        .map_err(|error| error.to_string())?
        .clone()
        .ok_or_else(|| "the installer was not found for this attempt; press Install again".to_owned())?;
    tauri::async_runtime::spawn_blocking(move || {
        let service = if options.gateway_service { "-InstallGatewayService" } else { "-NoGatewayService" };
        let mut child = installer
            .command(&["-Stage", &name, "-Json", "-NonInteractive", service])
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| format!("could not start the installer: {error}"))?;
        let stderr = child.stderr.take().map(BufReader::new);
        let errors = on_line.clone();
        let reader = std::thread::spawn(move || {
            for line in stderr.into_iter().flat_map(|stream| stream.lines().map_while(Result::ok)) {
                let _ = errors.send(Line::Stderr(line));
            }
        });
        let mut frame = None;
        if let Some(stdout) = child.stdout.take() {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                match frame_of(&line) {
                    Some(result) if result.stage == name => frame = Some(result),
                    _ => {
                        let _ = on_line.send(Line::Stdout(line));
                    }
                }
            }
        }
        let status = child.wait().map_err(|error| error.to_string())?;
        let _ = reader.join();
        frame.ok_or_else(|| format!("the installer stopped without a result for {name} ({status})"))
    })
    .await
    .map_err(|error| error.to_string())?
}

/// Starts the installed desktop app (`hermes desktop`), detached from Setup.
#[tauri::command]
async fn open_desktop() -> Result<(), String> {
    let home = std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).map(PathBuf::from);
    let launcher = std::env::var_os("HERMES_SETUP_HERMES").map(PathBuf::from).or_else(|| {
        home.map(|home| home.join(".local").join("bin").join(if cfg!(windows) { "hermes.cmd" } else { "hermes" }))
    });
    let launcher = launcher.filter(|path| path.exists()).unwrap_or_else(|| PathBuf::from("hermes"));
    Command::new(launcher)
        .arg("desktop")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map(drop)
        .map_err(|error| format!("could not start Hermes: {error}. Open a new terminal and run `hermes desktop`."))
}

pub fn run() {
    tauri::Builder::default()
        .manage(Attempt::default())
        .invoke_handler(tauri::generate_handler![install_state, manifest, run_stage, open_desktop])
        .run(tauri::generate_context!())
        .expect("Hermes Setup could not start its window");
}

#[cfg(test)]
mod tests {
    use super::frame_of;

    #[test]
    fn only_a_result_line_is_a_frame() {
        let frame = frame_of(r#"{"ok": false, "stage": "repository", "skipped": false, "reason": "git failed"}"#)
            .expect("a frame");
        assert!(!frame.ok && frame.stage == "repository" && frame.reason.as_deref() == Some("git failed"));
        assert!(frame_of("→ Cloning https://example.invalid (main)").is_none());
        assert!(frame_of("{not json").is_none());
    }
}
