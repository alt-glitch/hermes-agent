//! Running an installer stage or `hermes update` as a child the window reads line by line and can stop.
//!
//! - The exit status comes from waiting on the process, never from its pipes closing: anything the child
//!   starts without its own redirection (a gateway, a build step) inherits the pipes and can hold them open
//!   for as long as it lives. Once the child has exited, its output is read for at most [`DRAIN_GRACE`],
//!   then left (`main` b94a1613e3: one resident gateway stranded a whole update, exit code included).
//! - Cancel stops the child and everything it started: on Unix the child leads its own process group, the
//!   group gets SIGTERM (git removes its lock files on it, so Try again finds a usable checkout) and, after
//!   [`STOP_GRACE`], SIGKILL for whatever is left; on Windows `taskkill /T /F` ends the tree. `main` killed
//!   only the child and relied on the bounded read to return; stopping the group also leaves nothing of a
//!   cancelled stage running beside the next attempt.
//! - A Cancel is sticky until the next attempt clears it: pressed between two stages, the next one does
//!   not start (`main`'s run_bootstrap checked before each stage).
//! - Output is read as bytes and decoded leniently: a line that is not UTF-8 is shown, not the end of the
//!   output (a reader that stopped there would leave the pipe full and the child blocked on it).

use std::io::{BufRead, BufReader, Read};
use std::process::{Command, ExitStatus, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// How long output is still read after the child exited (`main`'s DRAIN_GRACE).
pub const DRAIN_GRACE: Duration = Duration::from_secs(20);
/// How long a cancelled stage's processes have to end on SIGTERM before they are killed.
pub const STOP_GRACE: Duration = Duration::from_secs(5);
/// What the window says for a cancelled attempt (`main`'s "cancelled by user").
pub const CANCELLED: &str = "cancelled by user";

enum Event {
    Line(bool, String),
    Closed,
    Exited(std::io::Result<ExitStatus>),
    Stop,
}

/// How a child ended.
pub struct Outcome {
    pub status: ExitStatus,
    /// Cancel stopped it.
    pub stopped: bool,
}

/// The window's Cancel for the install attempt under way.
#[derive(Default)]
pub struct Cancel(Mutex<CancelState>);

#[derive(Default)]
struct CancelState {
    requested: bool,
    running: Option<Sender<Event>>,
}

impl Cancel {
    fn state(&self) -> std::sync::MutexGuard<'_, CancelState> {
        self.0.lock().unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    /// A new attempt (Install, Try again) starts uncancelled.
    pub fn clear(&self) {
        self.state().requested = false;
    }

    /// Stops the child running now, if any, and every later stage of this attempt.
    pub fn request(&self) {
        let mut state = self.state();
        state.requested = true;
        if let Some(running) = &state.running {
            let _ = running.send(Event::Stop);
        }
    }

    pub fn requested(&self) -> bool {
        self.state().requested
    }

    /// Registers the running child; false when the attempt was cancelled already.
    fn attach(&self, running: Sender<Event>) -> bool {
        let mut state = self.state();
        state.running = Some(running);
        !state.requested
    }

    fn detach(&self) {
        self.state().running = None;
    }
}

/// Runs `command` to its end, giving each output line to `line` (true for stderr) as it arrives.
pub fn run(command: Command, cancel: Option<&Cancel>, line: impl FnMut(bool, String)) -> Result<Outcome, String> {
    run_bounded(command, cancel, DRAIN_GRACE, line)
}

fn run_bounded(
    mut command: Command,
    cancel: Option<&Cancel>,
    grace: Duration,
    mut line: impl FnMut(bool, String),
) -> Result<Outcome, String> {
    command.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(unix)]
    std::os::unix::process::CommandExt::process_group(&mut command, 0);
    let mut child = command.spawn().map_err(|error| error.to_string())?;
    let pid = child.id();
    let (send, events) = mpsc::channel();
    let readers = [child.stdout.take().map(|out| (false, Box::new(out) as Box<dyn Read + Send>)),
                   child.stderr.take().map(|err| (true, Box::new(err) as Box<dyn Read + Send>))];
    let mut open = 0;
    for (stderr, stream) in readers.into_iter().flatten() {
        open += 1;
        let send = send.clone();
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stream);
            let mut bytes = Vec::new();
            while reader.read_until(b'\n', &mut bytes).is_ok_and(|read| read > 0) {
                let text = String::from_utf8_lossy(&bytes);
                let _ = send.send(Event::Line(stderr, text.trim_end_matches(['\n', '\r']).to_owned()));
                bytes.clear();
            }
            let _ = send.send(Event::Closed);
        });
    }
    let waiter = send.clone();
    std::thread::spawn(move || {
        let _ = waiter.send(Event::Exited(child.wait()));
    });
    let mut stopped = false;
    // When the processes of a stopped child that are still there get SIGKILL.
    let mut kill_at: Option<Instant> = None;
    if let Some(cancel) = cancel {
        if !cancel.attach(send.clone()) {
            signal(pid, Signal::Term);
            stopped = true;
            kill_at = Some(Instant::now() + STOP_GRACE);
        }
    }
    drop(send);
    let mut status = None;
    let mut deadline: Option<Instant> = None;
    let outcome = loop {
        let wake = match (deadline, kill_at) {
            (Some(a), Some(b)) => Some(a.min(b)),
            (a, b) => a.or(b),
        };
        let event = match wake {
            None => events.recv().map_err(|_| RecvTimeoutError::Disconnected),
            Some(end) => events.recv_timeout(end.saturating_duration_since(Instant::now())),
        };
        if kill_at.is_some_and(|end| Instant::now() >= end) {
            signal(pid, Signal::Kill);
            kill_at = None;
        }
        match event {
            Ok(Event::Line(stderr, text)) => line(stderr, text),
            Ok(Event::Closed) => {
                open -= 1;
            }
            Ok(Event::Exited(result)) => match result {
                Ok(exited) => {
                    status = Some(exited);
                    deadline = Some(Instant::now() + grace);
                }
                Err(error) => break Err(format!("could not wait for the child: {error}")),
            },
            Ok(Event::Stop) => {
                if status.is_none() && !stopped {
                    signal(pid, Signal::Term);
                    stopped = true;
                    kill_at = Some(Instant::now() + STOP_GRACE);
                }
            }
            Err(RecvTimeoutError::Timeout) => {
                if deadline.is_some_and(|end| Instant::now() >= end) {
                    line(true, format!("(output still open {grace:.0?} after the process exited; not read further)"));
                }
            }
            Err(RecvTimeoutError::Disconnected) => {}
        }
        if let Some(exited) = status {
            let timed_out = deadline.is_some_and(|end| Instant::now() >= end);
            if open == 0 || timed_out {
                break Ok(Outcome { status: exited, stopped });
            }
        }
    };
    if kill_at.is_some() {
        // Stopped, and every process holding its output is gone: nothing else of it may stay behind.
        signal(pid, Signal::Kill);
    }
    if let Some(cancel) = cancel {
        cancel.detach();
    }
    outcome
}

#[derive(Clone, Copy)]
enum Signal {
    Term,
    Kill,
}

/// Signals the child and everything it started (its process group).
fn signal(pid: u32, which: Signal) {
    #[cfg(unix)]
    if let Ok(group) = libc::pid_t::try_from(pid) {
        let number = match which {
            Signal::Term => libc::SIGTERM,
            Signal::Kill => libc::SIGKILL,
        };
        // SAFETY: killpg takes plain integers; the group is the child's own (process_group(0) above).
        unsafe {
            libc::killpg(group, number);
        }
    }
    #[cfg(windows)]
    if matches!(which, Signal::Term) {
        let _ = Command::new("taskkill")
            .args(["/T", "/F", "/PID", &pid.to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;

    fn sh(script: &str) -> Command {
        let mut command = Command::new("sh");
        command.args(["-c", script]);
        command
    }

    fn alive(pid: &str) -> bool {
        Command::new("kill").args(["-0", pid]).stderr(Stdio::null()).status().is_ok_and(|status| status.success())
    }

    #[test]
    fn a_process_left_holding_the_output_does_not_hold_the_result() {
        // `main` b94a1613e3: a descendant inherits stdout and outlives the child.
        let started = Instant::now();
        let mut lines = Vec::new();
        let outcome = run_bounded(sh("echo first; sleep 600 & echo $!; exit 3"), None, Duration::from_millis(300),
                                  |_, text| lines.push(text))
            .expect("ran");
        assert_eq!((outcome.status.code(), outcome.stopped), (Some(3), false));
        assert_eq!(lines[0], "first");
        assert!(started.elapsed() < Duration::from_secs(10), "took {:?}", started.elapsed());
        let _ = Command::new("kill").arg(&lines[1]).status();
    }

    #[test]
    fn cancel_ends_the_child_and_what_it_started_and_holds_for_the_next_run() {
        let cancel = Cancel::default();
        let mut lines = Vec::new();
        let outcome = run(sh("sleep 600 & echo $!; wait"), Some(&cancel), |_, text| {
            lines.push(text);
            cancel.request();
        })
        .expect("ran");
        assert!(outcome.stopped && !outcome.status.success());
        assert!(!alive(&lines[0]), "the stage's own child {} still runs", lines[0]);
        assert!(cancel.requested());
        let next = run(sh("echo never"), Some(&cancel), |_, _| {}).expect("ran");
        assert!(next.stopped);
        cancel.clear();
        assert!(!run(sh("true"), Some(&cancel), |_, _| {}).expect("ran").stopped);
    }

    #[test]
    fn a_cancelled_stage_gets_to_clean_up_before_it_ends() {
        // git removes its lock files on SIGTERM; a SIGKILL first would leave them for Try again to trip on.
        let marker = std::env::temp_dir().join(format!("hermes-setup-cleaned-{}", std::process::id()));
        let _ = std::fs::remove_file(&marker);
        let cancel = Cancel::default();
        let script = format!("trap 'echo cleaned > {}; exit 1' TERM; echo up; sleep 600 & wait", marker.display());
        let outcome = run(sh(&script), Some(&cancel), |_, _| cancel.request()).expect("ran");
        assert!(outcome.stopped);
        assert_eq!(std::fs::read_to_string(&marker).ok().as_deref(), Some("cleaned\n"));
        let _ = std::fs::remove_file(&marker);
    }

    #[test]
    fn what_ignores_the_request_to_end_is_killed_after_the_grace() {
        let started = Instant::now();
        let cancel = Cancel::default();
        let mut lines = Vec::new();
        let outcome = run(sh("trap '' TERM; sleep 600 & echo $!; wait"), Some(&cancel), |_, text| {
            lines.push(text);
            cancel.request();
        })
        .expect("ran");
        assert!(outcome.stopped);
        assert!(!alive(&lines[0]), "{} survived the cancel", lines[0]);
        assert!(started.elapsed() < STOP_GRACE + Duration::from_secs(10), "took {:?}", started.elapsed());
    }

    #[test]
    fn a_line_that_is_not_utf8_is_shown_and_the_output_goes_on() {
        let mut lines = Vec::new();
        run(sh("printf 'caf\\351\\n'; echo after"), None, |_, text| lines.push(text)).expect("ran");
        assert_eq!(lines, ["caf\u{fffd}", "after"]);
    }
}
