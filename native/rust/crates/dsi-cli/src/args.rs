//! A small parser for options with a value. An unknown option is an error, and text that can hold a key is never shown.
use dsi_contracts::{DsiError, Kind, Result};

use crate::registry::is_ordinary;

/// Options and other words of one command line.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Parsed {
    options: Vec<(&'static str, String)>,
    /// The words that are not options.
    pub words: Vec<String>,
}

impl Parsed {
    /// The last value of an option.
    #[must_use]
    pub fn get(&self, name: &str) -> Option<&str> {
        self.options.iter().rev().find(|(n, _)| *n == name).map(|(_, v)| v.as_str())
    }
    /// How often an option was given.
    #[must_use]
    pub fn count(&self, name: &str) -> usize {
        self.options.iter().filter(|(n, _)| *n == name).count()
    }
}

/// Splits `argv` into the known options, given as `--name VALUE` or `--name=VALUE`, and words. After `--` all are words.
///
/// # Errors
/// `usage` for an unknown option or a missing value.
pub fn parse(argv: &[String], known: &[&'static str]) -> Result<Parsed> {
    let no = |code: &str, option: &str| {
        let shown = if is_ordinary(option) { option } else { "the option is not shown, because it can hold a key" };
        Err(DsiError::with(Kind::Usage, code, shown))
    };
    let mut out = Parsed::default();
    let mut rest = argv.iter();
    while let Some(arg) = rest.next() {
        if arg == "--" {
            out.words.extend(rest.cloned());
            break;
        }
        if arg == "-" || !arg.starts_with('-') {
            out.words.push(arg.clone());
            continue;
        }
        let (option, value) = arg.split_once('=').map_or((arg.as_str(), None), |(o, v)| (o, Some(v)));
        let Some(name) = known.iter().find(|k| option.strip_prefix("--") == Some(**k)) else { return no("unknown_option", option) };
        // A value that looks like an option is more often a forgotten value.
        let value = match value {
            Some(v) => v.to_owned(),
            None => match rest.next() {
                Some(v) if v == "-" || !v.starts_with('-') => v.clone(),
                _ => return no("option_needs_value", option),
            },
        };
        out.options.push((name, value));
    }
    Ok(out)
}
