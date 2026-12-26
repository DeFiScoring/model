//! The list of commands and the texts of `dsi help`.
use std::fmt::Write as _;
use std::sync::OnceLock;

use dsi_contracts::error::fail;
use dsi_contracts::json::parse;
use dsi_contracts::{Kind, Result};
use regex::Regex;
use serde_json::Value;

/// One command.
#[derive(Clone, Debug)]
pub struct Command {
    /// Its name.
    pub name: String,
    /// One line for people.
    pub summary: String,
    /// The issue that ports it.
    pub issue: u64,
    /// The program that implements it. `dsi` is this one.
    pub program: String,
    pending: bool,
    /// The program is started with these arguments before the ones of the person. Without this, it answers a request.
    pub(crate) starts_with: Option<Vec<String>>,
}

impl Command {
    /// True while there is no native version.
    #[must_use]
    pub fn is_pending(&self) -> bool {
        self.pending
    }

    /// The same command as if its native version existed, to test the way to its program.
    #[must_use]
    pub fn as_native(&self) -> Self {
        Self { pending: false, ..self.clone() }
    }

    /// The summary with one form of use on each line.
    #[must_use]
    pub fn usage(&self) -> String {
        let body = self.summary.split_once(": ").map_or_else(
            || self.summary.clone(),
            |(what, forms)| {
                let lines: Vec<_> = forms.split(" | ").map(|l| format!("  {l}")).collect();
                format!("{what}\n\n{}", lines.join("\n"))
            },
        );
        format!("dsi {}\n\n{body}\n{}", self.name, self.waits().map(|w| format!("\n{w}\n")).unwrap_or_default())
    }

    fn waits(&self) -> Option<String> {
        self.pending.then(|| format!("not ported yet, see issue #{}", self.issue))
    }
}

/// All commands.
#[derive(Clone, Debug)]
pub struct Registry(Vec<Command>);

/// True for a name that an ordinary option or command has, so for a text that is safe to show.
pub(crate) fn is_ordinary(text: &str) -> bool {
    static ORDINARY: OnceLock<Option<Regex>> = OnceLock::new();
    let pattern = ORDINARY.get_or_init(|| Regex::new("^-{0,2}[a-z]{1,20}(?:-[a-z]{1,20}){0,4}$").ok());
    pattern.as_ref().is_some_and(|p| p.is_match(text))
}

fn distance(a: &[char], b: &[char]) -> usize {
    let mut row: Vec<usize> = (0..=b.len()).collect();
    for (i, x) in a.iter().enumerate() {
        let mut next = vec![i + 1];
        for (j, y) in b.iter().enumerate() {
            next.push((row[j + 1] + 1).min(next[j] + 1).min(row[j] + usize::from(x != y)));
        }
        row = next;
    }
    row[b.len()]
}

/// The names that a mistyped one may mean: the same start, or at most two letters changed.
#[must_use]
pub fn similar<'a>(name: &str, names: &[&'a str]) -> Vec<&'a str> {
    let typed: Vec<char> = name.chars().take(41).collect();
    if !(2..=40).contains(&typed.len()) {
        return Vec::new();
    }
    let near = |n: &str| {
        let letters: Vec<char> = n.chars().collect();
        n.starts_with(name) || letters.len().checked_sub(3).is_some_and(|most| distance(&typed, &letters) <= most.min(2))
    };
    names.iter().copied().filter(|n| near(n)).collect()
}

impl Registry {
    /// Reads the list that is part of the program.
    ///
    /// # Errors
    /// `internal` when the list is malformed.
    pub fn load() -> Result<Self> {
        Self::read(include_bytes!("../commands.v1.json"))
    }

    fn read(bytes: &[u8]) -> Result<Self> {
        let list = parse(bytes)?;
        let mut out: Vec<Command> = Vec::new();
        for c in list["commands"].as_array().into_iter().flatten() {
            let text = |k: &str| c[k].as_str().map(str::to_owned);
            let (Some(name), Some(summary), Some(program), Some(issue)) = (text("name"), text("summary"), text("program"), c["issue"].as_u64()) else {
                return fail(Kind::Internal, "bad_command_list");
            };
            let pending = match c["state"].as_str() {
                Some("native") => false,
                Some("pending") => true,
                _ => return fail(Kind::Internal, "bad_command_list"),
            };
            if !is_ordinary(&name) || name.starts_with('-') || out.iter().any(|o| o.name == name) || !list["programs"][&program].is_string() {
                return fail(Kind::Internal, "bad_command_list");
            }
            let starts_with = match &c["starts_with"] {
                Value::Null => None,
                Value::Array(a) if program != "dsi" && a.iter().all(Value::is_string) => Some(a.iter().filter_map(Value::as_str).map(str::to_owned).collect()),
                _ => return fail(Kind::Internal, "bad_command_list"),
            };
            out.push(Command { name, summary, issue, program, pending, starts_with });
        }
        if list["schema"] != "dsi.commands.v1" || out.is_empty() { fail(Kind::Internal, "bad_command_list") } else { Ok(Self(out)) }
    }

    /// The commands in the order of the list.
    pub fn commands(&self) -> impl Iterator<Item = &Command> {
        self.0.iter()
    }

    /// The command with this name.
    #[must_use]
    pub fn get(&self, name: &str) -> Option<&Command> {
        self.0.iter().find(|c| c.name == name)
    }

    /// The text of `dsi help`.
    pub(crate) fn list(&self) -> String {
        let mut out = "dsi <command>\n\n".to_owned();
        for c in &self.0 {
            let _ = writeln!(out, "  {:<14}{}{}", c.name, c.summary, c.waits().map(|w| format!(" ({w})")).unwrap_or_default());
        }
        out + "\ndsi help <command> shows one command\n"
    }

    /// The text for a name that is no command. The name is shown only when it is an ordinary one.
    pub(crate) fn unknown(&self, name: &str) -> String {
        let names: Vec<_> = self.0.iter().map(|c| c.name.as_str()).collect();
        let near = similar(name, &names);
        let hint = if near.is_empty() { String::new() } else { format!("did you mean: {}\n", near.join(", ")) };
        format!("unknown command: {}\n{hint}run \"dsi help\" for the list\n", if is_ordinary(name) { name } else { "(not shown)" })
    }
}
