//! Evidence vocabulary, and the two time axes of every record:
//!
//! - `effective_at`: when the fact was true in the world
//! - `known_at`: when the evidence became available to a reader
//!
//! An as-of query filters on `known_at` first. That stops a later correction
//! from leaking into an earlier answer.
use crate::{Error, Result, canonical::compare};
use std::collections::HashSet;

/// How a statement came about, with its name in the dossier vocabulary of #19.
pub const EVIDENCE_CLASSES: [(&str, &str); 5] = [
    ("observation", "observed"),
    ("deterministic_calculation", "derived"),
    ("statistical_estimate", "derived"),
    ("hypothesis", "hypothesis"),
    ("expert_judgment", "judgment"),
];

const DAY: i64 = 86_400_000;

/// Days since 1970-01-01 of a date in the proleptic Gregorian calendar.
fn days(year: i64, month: i64, day: i64) -> i64 {
    let y = if month <= 2 { year - 1 } else { year };
    let era = y.div_euclid(400);
    let of_era = y.rem_euclid(400);
    let of_year = (153 * ((month + 9) % 12) + 2) / 5 + day - 1;
    era * 146_097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719_468
}

fn date(days: i64) -> (i64, i64, i64) {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(month <= 2), month, doy - (153 * mp + 2) / 5 + 1)
}

fn parse(s: &str) -> Option<i64> {
    let b = s.as_bytes();
    if !(20..=24).contains(&b.len()) || b.len() == 21 || b[b.len() - 1] != b'Z' {
        return None;
    }
    let shape = |i: usize, c: u8| b[i] == c;
    if !(shape(4, b'-') && shape(7, b'-') && shape(10, b'T') && shape(13, b':') && shape(16, b':')) {
        return None;
    }
    let num = |from: usize, to: usize| b[from..to].iter().try_fold(0i64, |n, c| c.is_ascii_digit().then(|| n * 10 + i64::from(c - b'0')));
    let (year, month, day) = (num(0, 4)?, num(5, 7)?, num(8, 10)?);
    let (hour, minute, second) = (num(11, 13)?, num(14, 16)?, num(17, 19)?);
    let millis = if b.len() == 20 {
        0
    } else {
        if b[19] != b'.' {
            return None;
        }
        let digits = b.len() - 21;
        num(20, b.len() - 1)? * [0, 100, 10, 1][digits]
    };
    let d = days(year, month, day);
    // An impossible date comes back as another one.
    if month == 0 || month > 12 || day == 0 || date(d) != (year, month, day) || hour > 23 || minute > 59 || second > 59 {
        return None;
    }
    Some(d * DAY + ((hour * 60 + minute) * 60 + second) * 1000 + millis)
}

/// Milliseconds since 1970 of a strict UTC time such as `2026-01-01T00:00:00Z`.
///
/// # Errors
/// On anything else, impossible dates and offsets included.
pub fn instant(s: &str) -> Result<i64> {
    parse(s).ok_or(Error::usage("invalid_instant"))
}

/// The one spelling of a moment. Milliseconds appear only when they are not zero.
#[must_use]
pub fn to_text(ms: i64) -> String {
    let (y, m, d) = date(ms.div_euclid(DAY));
    let t = ms.rem_euclid(DAY);
    let head = format!("{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}", t / 3_600_000, t / 60_000 % 60, t / 1000 % 60);
    if t % 1000 == 0 { format!("{head}Z") } else { format!("{head}.{:03}Z", t % 1000) }
}

/// How many sources are independent of each other.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Independence {
    /// Number of distinct declared upstreams.
    pub independent_groups: usize,
    /// The declared upstreams.
    pub groups: Vec<String>,
    /// Sources that declare none. They never count as independent.
    pub unknown_upstream: Vec<String>,
}

/// Counts independent sources from pairs of source and declared upstream. Two
/// sources with one upstream are one.
pub fn independence<'a>(sources: impl IntoIterator<Item = (&'a str, Option<&'a str>)>) -> Independence {
    let (mut groups, mut unknown) = (HashSet::new(), HashSet::new());
    for (id, upstream) in sources {
        match upstream.filter(|u| !u.is_empty()) {
            Some(u) => groups.insert(u),
            None => unknown.insert(id),
        };
    }
    let sorted = |set: HashSet<&str>| {
        let mut v: Vec<String> = set.into_iter().map(Into::into).collect();
        v.sort_by(|a, b| compare(a, b));
        v
    };
    Independence { independent_groups: groups.len(), groups: sorted(groups), unknown_upstream: sorted(unknown) }
}
