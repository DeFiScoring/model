//! `dsi compat`: the lock of the website.
use std::path::{Path, PathBuf};

use dsi_compat::{CAPABILITY_COUNT, Map, build_lock, drift, import_gate, render_matrix};
use dsi_contracts::error::{EXIT_OK, fail};
use dsi_contracts::json::parse;
use dsi_contracts::time::utc_text;
use dsi_contracts::{DsiError, Kind, Result, Value, digest, pretty};
use dsi_git::Git;

use crate::{Context, Io, args};

/// The files of the lock.
pub struct Files {
    /// The reviewed map.
    pub map: PathBuf,
    /// The lock.
    pub lock: PathBuf,
    /// The approvals.
    pub reviews: PathBuf,
    /// The matrix for people.
    pub matrix: PathBuf,
    /// The number of capabilities in the map.
    pub count: usize,
}

impl Files {
    /// The files in a checkout.
    #[must_use]
    pub fn of(root: &Path) -> Self {
        let at = |p| root.join(p);
        Self {
            map: at("compat/int-map.v1.json"),
            lock: at("compat/website.lock.json"),
            reviews: at("compat/reviews.v1.json"),
            matrix: at("docs/architecture/compatibility-matrix.md"),
            count: CAPABILITY_COUNT,
        }
    }
}

fn json(path: &Path) -> Result<Value> {
    let bytes = std::fs::read(path).map_err(|_| DsiError::new(Kind::Unavailable, "compat_file_missing"))?;
    parse(&bytes)
}

/// Runs `dsi compat`. `files` is for tests. Without it the files are those of the checkout.
///
/// # Errors
/// See the kinds of [`DsiError`].
pub fn compat(argv: &[String], context: &Context, io: &mut Io, files: Option<&Files>) -> Result<u8> {
    let options = args::parse(argv, &["website", "rev"])?;
    // Of two revisions the last one would win without a word.
    if options.count("rev") > 1 {
        return fail(Kind::Usage, "one_revision_only");
    }
    let rev = options.get("rev");
    let Some((action, paths)) = options.words.split_first() else { return Err(unknown_action()) };
    if rev.is_some() && matches!(action.as_str(), "lock" | "verify") {
        return fail(Kind::Usage, "revision_not_supported");
    }
    let of_checkout;
    let files = match files {
        Some(f) => f,
        None => {
            of_checkout = Files::of(context.root()?);
            &of_checkout
        }
    };
    let website = || match options.get("website").map(|w| context.dir.join(w)).or_else(|| context.website.as_ref().map(|w| context.dir.join(w))) {
        Some(dir) => Ok(Git::new(&dir)),
        None => Err(DsiError::with(Kind::Usage, "website_clone_required", "pass --website DIR or set DSI_WEBSITE_REPO")),
    };
    let build = || build_lock(&website()?, &Map::new(&json(&files.map)?, files.count)?);
    match action.as_str() {
        "lock" => {
            let lock = build()?;
            for (path, text) in [(&files.lock, pretty(&lock)?), (&files.matrix, render_matrix(&lock))] {
                std::fs::write(path, text).map_err(|_| DsiError::new(Kind::Unavailable, "compat_file_not_written"))?;
            }
            io.say(&format!("lock {}\n", digest(&lock)?))?;
            Ok(EXIT_OK)
        }
        "verify" => {
            let lock = build()?;
            let holds = |path: &Path, text: String| std::fs::read(path).is_ok_and(|b| b == text.as_bytes());
            let same = holds(&files.lock, pretty(&lock)?) && holds(&files.matrix, render_matrix(&lock));
            io.say(&format!("{} {}\n", if same { "reproduced" } else { "differs" }, digest(&lock)?))?;
            Ok(if same { EXIT_OK } else { Kind::Drift.exit() })
        }
        "drift" => {
            let Some(rev) = rev else { return fail(Kind::Usage, "rev_required") };
            let found = drift(&website()?, &json(&files.lock)?, rev)?;
            io.say(&pretty(&found)?)?;
            Ok(if changes(&found).is_empty() { EXIT_OK } else { Kind::Drift.exit() })
        }
        "gate" => {
            if paths.is_empty() {
                return fail(Kind::Usage, "path_required");
            }
            let (lock, reviews) = (json(&files.lock)?, json(&files.reviews)?);
            let compared = rev.map(|rev| drift(&website()?, &lock, rev)).transpose()?;
            let drifted = compared.as_ref().map(changes);
            let at = utc_text(context.now).ok_or_else(|| DsiError::new(Kind::Unavailable, "clock_unreadable"))?;
            let mut results = Vec::new();
            for path in paths {
                let mut row = import_gate(&lock, &reviews, path, &at, drifted.as_deref())?;
                row["locked_commit"] = lock["product"]["commit"].clone();
                row["compared_commit"] = compared.as_ref().map_or(Value::Null, |c| c["to"].clone());
                results.push(row);
            }
            let allowed = results.iter().all(|r| r["allowed"] == true);
            io.say(&pretty(&Value::Array(results))?)?;
            Ok(if allowed { EXIT_OK } else { Kind::Refused.exit() })
        }
        _ => Err(unknown_action()),
    }
}

fn unknown_action() -> DsiError {
    DsiError::with(Kind::Usage, "unknown_action", "lock, verify, drift or gate")
}

fn changes(drift: &Value) -> Vec<&str> {
    drift["changes"].as_array().into_iter().flatten().filter_map(|c| c["path"].as_str()).collect()
}
