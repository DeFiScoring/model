//! `dsi ownership`: every staged file has an owner, and no file holds a private locator or a credential.
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;
use std::sync::OnceLock;

use dsi_contracts::error::{EXIT_OK, fail};
use dsi_contracts::json::parse;
use dsi_contracts::{DsiError, Kind, Result, Value, compare};
use dsi_git::Git;
use regex::bytes::Regex;

use crate::{Context, Io, args};

/// Prefix of a path to the issue that owns it.
pub type Owners = BTreeMap<String, u64>;

/// Reads the ownership map.
///
/// # Errors
/// `usage` for a map that is malformed or names a prefix twice.
pub fn ownership_map(map: &Value) -> Result<Owners> {
    let Some(rows) = map["paths"].as_array().filter(|_| map["schema"] == "dsi.ownership.v1") else { return fail(Kind::Usage, "bad_ownership") };
    let mut owners = Owners::new();
    for row in rows {
        let (Some(prefix), Some(issue)) = (row["prefix"].as_str(), row["issue"].as_u64()) else { return fail(Kind::Usage, "bad_ownership") };
        if prefix.is_empty() || prefix.starts_with('/') || prefix.contains("..") {
            return fail(Kind::Usage, "bad_prefix");
        }
        if owners.insert(prefix.to_owned(), issue).is_some() {
            return fail(Kind::Usage, "duplicate_prefix");
        }
    }
    Ok(owners)
}

/// The issue with the longest prefix of a path.
#[must_use]
pub fn owner_of(owners: &Owners, path: &str) -> Option<u64> {
    let owns = |p: &str| if p.ends_with('/') { path.starts_with(p) } else { path == p };
    owners.iter().filter(|(p, _)| owns(p)).max_by_key(|(p, _)| p.len()).map(|(_, issue)| *issue)
}

struct Patterns {
    forbidden: Vec<(&'static str, Regex)>,
    private_path: Regex,
    installed: Regex,
}

fn patterns() -> Result<&'static Patterns> {
    static PATTERNS: OnceLock<std::result::Result<Patterns, regex::Error>> = OnceLock::new();
    let build = || {
        let forbidden = [
            ("private_drive_locator", r"(?:drive|docs)\.google\.com/(?:[A-Za-z0-9_/.-]*/)?(?:folders|d)/[A-Za-z0-9_-]{10,}"),
            ("private_key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
            ("github_token", r"(?-u:\b)(?:gh[opsur]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60,})"),
            ("aws_access_key", r"(?-u:\b)(?:AKIA|ASIA)[A-Z0-9]{16}(?-u:\b)"),
            ("api_key", r"(?-u:\b)sk-[A-Za-z0-9_-]{32,}"),
        ];
        Ok(Patterns {
            forbidden: forbidden.into_iter().map(|(n, p)| Ok((n, Regex::new(p)?))).collect::<std::result::Result<_, regex::Error>>()?,
            private_path: Regex::new(r"(?:^|/)(?:\.dsi|private|holdout)/|\.private\.json$|(?:^|/)\.env")?,
            // Node takes a package from the nearest such directory. A file system can ignore the letter case.
            installed: Regex::new(r"(?:^|/)[Nn][Oo][Dd][Ee]_[Mm][Oo][Dd][Uu][Ll][Ee][Ss](?:/|$)")?,
        })
    };
    PATTERNS.get_or_init(build).as_ref().map_err(|_| DsiError::new(Kind::Internal, "bad_pattern"))
}

/// Problems of files, given as path, mode and content. Each problem is a path with a code.
///
/// # Errors
/// `internal` when a pattern is broken.
pub fn check_files<'a>(owners: &Owners, files: impl IntoIterator<Item = (&'a str, &'a str, &'a [u8])>) -> Result<Vec<(String, &'static str)>> {
    let p = patterns()?;
    let mut found = Vec::new();
    for (path, mode, content) in files {
        let mut add = |bad: bool, problem| {
            if bad {
                found.push((path.to_owned(), problem));
            }
        };
        add(owner_of(owners, path).is_none(), "no_owner");
        add(p.private_path.is_match(path.as_bytes()), "private_path");
        add(p.installed.is_match(path.as_bytes()), "installed_package");
        add(mode == "120000" || mode == "160000", "symlink_or_submodule");
        for (problem, pattern) in &p.forbidden {
            add(pattern.is_match(content), problem);
        }
    }
    found.sort_by(|a, b| compare(&format!("{}{}", a.0, a.1), &format!("{}{}", b.0, b.1)));
    Ok(found)
}

pub(crate) fn run(argv: &[String], context: &Context, io: &mut Io) -> Result<u8> {
    let options = args::parse(argv, &["base"])?;
    if !options.words.is_empty() {
        return fail(Kind::Usage, "no_word_expected");
    }
    let root = context.root()?;
    let map = std::fs::read(root.join("contracts/ownership.v1.json")).map_err(|_| DsiError::new(Kind::Unavailable, "ownership_unreadable"))?;
    let owners = ownership_map(&parse(&map)?)?;
    let git = Git::new(root);
    let index = git.staged()?;
    let blobs = git.read_blobs(index.iter().filter(|f| f.mode != "160000").map(|f| f.oid.as_str()))?;
    let content = |oid: &str| blobs.get(oid).map_or(&[][..], Vec::as_slice);
    let found = check_files(&owners, index.iter().map(|f| (f.path.as_str(), f.mode.as_str(), content(&f.oid))))?;
    let mut out = String::new();
    for (path, problem) in &found {
        let _ = writeln!(out, "{problem}\t{path}");
    }
    if let Some(rev) = options.get("base") {
        let head = git.resolve_commit("HEAD")?;
        let Some(base) = git.merge_base(&git.resolve_commit(rev)?, &head)? else { return fail(Kind::Drift, "unrelated_base") };
        let changed = git.changed_paths(&base, &head)?;
        let issues: Vec<_> = changed.iter().map(|c| owner_of(&owners, &c.path)).collect();
        for issue in issues.iter().collect::<BTreeSet<_>>() {
            let name = issue.map_or_else(|| "null".into(), |i| i.to_string());
            let _ = writeln!(out, "#{name}\t{} files", issues.iter().filter(|i| *i == issue).count());
        }
    }
    let _ = writeln!(out, "{} files, {} problems", index.len(), found.len());
    io.say(&out)?;
    Ok(if found.is_empty() { EXIT_OK } else { Kind::Failed.exit() })
}
