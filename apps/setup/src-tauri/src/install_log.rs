//! Every line the installer and `hermes update` print in the window, also kept in
//! `<home>/logs/bootstrap-installer.log` (`main`'s paths.rs `log_path`): the window's output is gone once it
//! closes, and the file is what a person sends when an install failed. The failure screen names it.
//! Lines are appended in `main`'s shape (`<time>  INFO bootstrap.log: stage=<name> <line>`, stderr as WARN).
//! A log that cannot be opened is skipped: the install never fails for it.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub fn path(home: &Path) -> PathBuf {
    home.join("logs").join("bootstrap-installer.log")
}

pub struct Log(Option<File>);

impl Log {
    pub fn open(home: &Path) -> Self {
        let file = path(home);
        let opened = file
            .parent()
            .map_or(Ok(()), std::fs::create_dir_all)
            .and_then(|()| OpenOptions::new().create(true).append(true).open(&file));
        Self(opened.ok())
    }

    pub fn line(&mut self, stage: &str, stderr: bool, text: &str) {
        if let Some(file) = &mut self.0 {
            let (level, stream) = if stderr { ("WARN", "stderr: ") } else { ("INFO", "") };
            let _ = writeln!(file, "{}  {level} bootstrap.log: stage={stage} {stream}{text}", timestamp(SystemTime::now()));
        }
    }
}

/// RFC 3339 in UTC, to the microsecond (`main`'s log lines).
fn timestamp(at: SystemTime) -> String {
    let since = at.duration_since(UNIX_EPOCH).unwrap_or_default();
    let seconds = since.as_secs();
    let days = i64::try_from(seconds / 86_400).unwrap_or(0);
    let of_day = seconds % 86_400;
    // Days to a civil date (H. Hinnant, "chrono-Compatible Low-Level Date Algorithms").
    let shifted = days + 719_468;
    let era = shifted.div_euclid(146_097);
    let day_of_era = shifted.rem_euclid(146_097);
    let year_of_era = (day_of_era - day_of_era / 1460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let shifted_month = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * shifted_month + 2) / 5 + 1;
    let month = if shifted_month < 10 { shifted_month + 3 } else { shifted_month - 9 };
    let year = year_of_era + era * 400 + i64::from(month <= 2);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{:06}Z",
        of_day / 3600,
        of_day / 60 % 60,
        of_day % 60,
        since.subsec_micros()
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[test]
    fn times_are_utc_dates() {
        let at = |seconds: u64, micros: u64| UNIX_EPOCH + Duration::from_secs(seconds) + Duration::from_micros(micros);
        assert_eq!(timestamp(at(0, 0)), "1970-01-01T00:00:00.000000Z");
        assert_eq!(timestamp(at(951_782_400, 5)), "2000-02-29T00:00:00.000005Z");
        assert_eq!(timestamp(at(1_765_670_400, 125_000)), "2025-12-14T00:00:00.125000Z");
        assert_eq!(timestamp(at(4_107_542_399, 0)), "2100-02-28T23:59:59.000000Z");
    }
}
