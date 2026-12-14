//! `--update`: the window runs `hermes update` for a person and shows it as it goes, as `main`'s
//! `Hermes-Setup --update` did (apps/bootstrap-installer update.rs). `hermes update` does the work: it holds
//! the install, moves the code, rebuilds what changed, restarts gateways, and rolls back a failed install.
//! Setup chooses what it follows, streams its output, and says how it ended.
//!
//! The target is `main`'s: `--channel NAME` when given, else `--branch NAME`, else the branch this Setup was
//! pinned to, else `main`. `--yes` because no terminal is there to answer a prompt.
//!
//! Not carried from `main`'s update.rs (no caller here: the rewrite's desktop hands its updates to
//! `hermes update --desktop-handoff`, and `main`'s own desktop preferred its repo script to this mode): the
//! wait for Windows file locks the desktop holds, the pre-PM rebuild and retries, the macOS `.app` swap
//! (`--target-app`), and the relaunch of the desktop afterwards (the window's "Open Hermes" does it).

use std::collections::VecDeque;
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};

/// `hermes update`'s exit code when another update holds the install (`hermes.services.update.run.EXIT_HELD`,
/// `main`'s UPDATE_EXIT_CONCURRENT).
pub const EXIT_HELD: i32 = 2;
/// How many of the last output lines are kept to explain a failure.
const TAIL: usize = 40;

/// One update at a time: a window reload asks again, and two `hermes update` runs would race (`main`'s
/// UPDATE_RUNNING).
static RUNNING: AtomicBool = AtomicBool::new(false);

/// The `hermes update` arguments for Setup's command line; None when Setup was not started with `--update`.
pub fn arguments(args: &[String], pinned_branch: Option<&str>) -> Option<Vec<String>> {
    if !args.iter().any(|arg| arg == "--update") {
        return None;
    }
    let value = |name: &str| {
        let prefix = format!("{name}=");
        let mut found = None;
        for (index, arg) in args.iter().enumerate() {
            if arg == name {
                found = args.get(index + 1).cloned();
            } else if let Some(value) = arg.strip_prefix(&prefix) {
                found = Some(value.to_owned());
            }
            if found.is_some() {
                break;
            }
        }
        found.map(|value| value.trim().to_owned()).filter(|value| !value.is_empty())
    };
    let mut out = vec!["update".to_owned(), "--yes".to_owned()];
    match value("--channel") {
        Some(channel) => out.extend(["--channel".to_owned(), channel]),
        None => {
            let branch = value("--branch").or_else(|| pinned_branch.map(str::to_owned));
            out.extend(["--branch".to_owned(), branch.unwrap_or_else(|| "main".to_owned())]);
        }
    }
    Some(out)
}

/// What the window says when the update did not finish. Held: the update's own `✗` block, which names
/// what holds it (`main`'s concurrent_update_message, #78135).
pub fn failure(code: Option<i32>, tail: &[String]) -> String {
    match code {
        Some(EXIT_HELD) => match tail.iter().rposition(|line| line.trim_start().starts_with('✗')) {
            Some(start) => tail[start..].join("\n").trim().to_owned(),
            None => "Hermes is still running. Close all Hermes windows and try the update again.".to_owned(),
        },
        Some(code) => format!("hermes update failed (exit {code}). The output shows what went wrong."),
        None => "hermes update was stopped before it finished.".to_owned(),
    }
}

/// Runs `hermes <args>` to the end, giving each output line to `line` (true for stderr); Ok when it
/// succeeded, else what to tell the person.
pub fn run(hermes: &Path, args: &[String], line: impl Fn(bool, String) + Send + Clone + 'static) -> Result<(), String> {
    if RUNNING.compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst).is_err() {
        return Err("An update started from this window is still running.".to_owned());
    }
    let outcome = run_once(hermes, args, line);
    RUNNING.store(false, Ordering::SeqCst);
    outcome
}

fn run_once(hermes: &Path, args: &[String], line: impl Fn(bool, String) + Send + Clone + 'static) -> Result<(), String> {
    let mut child = Command::new(hermes)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| format!("could not start {}: {error}", hermes.display()))?;
    let stderr = child.stderr.take().map(BufReader::new);
    let errors = line.clone();
    let reader = std::thread::spawn(move || {
        for text in stderr.into_iter().flat_map(|stream| stream.lines().map_while(Result::ok)) {
            errors(true, text);
        }
    });
    let mut tail = VecDeque::with_capacity(TAIL);
    if let Some(stdout) = child.stdout.take() {
        for text in BufReader::new(stdout).lines().map_while(Result::ok) {
            if tail.len() == TAIL {
                tail.pop_front();
            }
            tail.push_back(text.clone());
            line(false, text);
        }
    }
    let status = child.wait().map_err(|error| error.to_string())?;
    let _ = reader.join();
    if status.success() {
        return Ok(());
    }
    Err(failure(status.code(), tail.make_contiguous()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(text: &str) -> Vec<String> {
        text.split_whitespace().map(str::to_owned).collect()
    }

    #[test]
    fn the_target_is_mains_channel_then_branch_then_pin_then_main() {
        assert_eq!(arguments(&args("--repair"), None), None);
        assert_eq!(arguments(&args("--update"), None), Some(args("update --yes --branch main")));
        assert_eq!(arguments(&args("--update"), Some("feature/x")), Some(args("update --yes --branch feature/x")));
        assert_eq!(arguments(&args("--update --branch dev"), Some("x")), Some(args("update --yes --branch dev")));
        assert_eq!(arguments(&args("--update --branch=dev"), None), Some(args("update --yes --branch dev")));
        assert_eq!(arguments(&args("--branch dev --update --channel stable"), None),
                   Some(args("update --yes --channel stable")));
        assert_eq!(arguments(&args("--update --branch"), None), Some(args("update --yes --branch main")));
    }

    #[test]
    fn a_held_update_says_what_holds_it() {
        assert_eq!(failure(Some(EXIT_HELD), &[]),
                   "Hermes is still running. Close all Hermes windows and try the update again.");
        let said = vec!["→ Fetching".to_owned(), "✗ Another `hermes update` is running.".to_owned(),
                        "  Wait for it.".to_owned()];
        assert_eq!(failure(Some(EXIT_HELD), &said), "✗ Another `hermes update` is running.\n  Wait for it.");
        assert_eq!(failure(Some(1), &said), "hermes update failed (exit 1). The output shows what went wrong.");
        assert_eq!(failure(None, &said), "hermes update was stopped before it finished.");
    }
}
