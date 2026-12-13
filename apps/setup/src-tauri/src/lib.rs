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
//! `HERMES_SETUP_INSTALLER` names another installer script (tests, a local checkout).

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Command, Stdio};

use serde::{Deserialize, Serialize};
use tauri::ipc::Channel;
use tauri::{AppHandle, Manager};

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

struct Installer {
    script: PathBuf,
}

impl Installer {
    fn locate(app: &AppHandle) -> Result<Self, String> {
        let script = match std::env::var_os("HERMES_SETUP_INSTALLER") {
            Some(path) => PathBuf::from(path),
            None => app
                .path()
                .resource_dir()
                .map_err(|error| format!("cannot find the app's resources: {error}"))?
                .join("installer")
                .join(if cfg!(windows) { "install.ps1" } else { "install.sh" }),
        };
        if !script.is_file() {
            return Err(format!("the installer is missing from this app: {}", script.display()));
        }
        Ok(Self { script })
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = if cfg!(windows) {
            let mut powershell = Command::new("powershell.exe");
            powershell.args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]);
            powershell
        } else {
            Command::new("sh")
        };
        command.arg(&self.script).args(args).stdin(Stdio::null());
        command
    }
}

fn frame_of(line: &str) -> Option<Frame> {
    line.trim().starts_with('{').then(|| serde_json::from_str(line.trim()).ok()).flatten()
}

#[tauri::command]
async fn manifest(app: AppHandle) -> Result<Manifest, String> {
    let installer = Installer::locate(&app)?;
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
async fn run_stage(app: AppHandle, name: String, options: Options, on_line: Channel<Line>) -> Result<Frame, String> {
    let installer = Installer::locate(&app)?;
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
        .invoke_handler(tauri::generate_handler![manifest, run_stage, open_desktop])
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
