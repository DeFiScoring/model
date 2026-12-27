//! The root file system of the jail: a minimal folder with named programs and the libraries that they load, identified
//! by one digest. Nothing else of the host is visible inside, such as `/usr`, `/etc`, a package manager or a setuid program.
use crate::{no, refusal};
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::{compare, digest};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::{self, DirBuilder, File, OpenOptions, Permissions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::Command;

/// Empty folders that the jail mounts something on.
pub const MOUNT_POINTS: [&str; 5] = ["base", "dev", "proc", "tmp", "work"];
/// Where the probe program is inside.
pub const PROBE: &str = "/usr/bin/dsi-probe";
/// Path inside and program on the host.
pub type Programs = BTreeMap<String, PathBuf>;

/// A shell and a few tools, together with the probe program.
#[must_use]
pub fn default_programs(probe: &Path) -> Programs {
    let tools = ["/bin/sh", "/usr/bin/cat", "/usr/bin/ls", "/usr/bin/mkdir", "/usr/bin/rm", "/usr/bin/cp", "/usr/bin/true", "/usr/bin/sleep"];
    tools.iter().map(|t| ((*t).to_owned(), PathBuf::from(t))).chain([(PROBE.to_owned(), probe.to_owned())]).collect()
}
/// The default programs and what the operator adds: `/usr/bin/NAME`, or `/usr/bin/NAME=FILE` if it is elsewhere on the host.
/// The digest of the image covers each one with its libraries, so a broker refuses a runner whose programs nobody registered.
///
/// # Errors
/// `image_program_invalid` for another place or a program that is already there, such as the shell or the probes, and
/// `image_program_unsafe` if somebody other than root could change the file.
pub fn programs_with(added: &[&str]) -> Result<Programs> {
    let invalid = || DsiError::new(Kind::Usage, "image_program_invalid");
    let mut out = default_programs(&probe_program()?);
    for a in added {
        let (to, from) = a.split_once('=').unwrap_or((a, a));
        let name = to.strip_prefix("/usr/bin/").ok_or_else(invalid)?;
        let plain = name.starts_with(|c: char| c.is_ascii_alphanumeric()) && name.bytes().all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b));
        if !plain || name.len() > 64 || !from.starts_with('/') || out.contains_key(to) {
            return Err(invalid());
        }
        out.insert(to.to_owned(), trusted(Path::new(from))?);
    }
    Ok(out)
}
/// `ldd` starts the loader of the program as root, before any isolation.
fn trusted(program: &Path) -> Result<PathBuf> {
    let real = fs::canonicalize(program).map_err(|_| refusal("image_program_missing", ""))?;
    for (i, p) in real.ancestors().enumerate() {
        let m = fs::symlink_metadata(p).map_err(|_| refusal("image_program_missing", ""))?;
        // In a folder with the sticky bit, nobody can replace a file of root.
        let closed = m.mode() & 0o022 == 0 || (m.is_dir() && m.mode() & 0o1000 != 0);
        if m.uid() != 0 || !closed || (i == 0 && !m.is_file()) {
            return no("image_program_unsafe");
        }
    }
    Ok(real)
}
/// The probe program is installed beside the program that runs now.
pub fn probe_program() -> Result<PathBuf> {
    let own = std::env::current_exe().and_then(fs::canonicalize).map_err(|_| refusal("probe_program_missing", ""))?;
    let found = own.ancestors().skip(1).take(2).map(|d| d.join("dsi-probe")).find(|p| p.is_file());
    found.ok_or_else(|| refusal("probe_program_missing", ""))
}

/// Digest of one file, read in parts.
pub fn file_digest(path: &Path) -> io::Result<String> {
    let mut f = File::open(path)?;
    let mut h = Sha256::new();
    let mut b = vec![0; 1 << 20];
    loop {
        let n = f.read(&mut b)?;
        if n == 0 {
            return Ok(h.finalize().iter().map(|x| format!("{x:02x}")).collect());
        }
        h.update(b.get(..n).unwrap_or_default());
    }
}

/// `ldd` runs the loader, so it is used only on the operator's own programs.
fn libraries(program: &Path) -> Result<Vec<String>> {
    let out = Command::new("/usr/bin/ldd").arg(program).env_clear().env("PATH", "/usr/bin:/bin").env("LC_ALL", "C").output();
    let Ok(out) = out else { return no("image_library_missing") };
    let (text, err) = (String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr));
    if !out.status.success() && err.contains("not a dynamic executable") {
        return Ok(vec![]);
    }
    if !out.status.success() || text.contains("not found") {
        return no("image_library_missing");
    }
    let path = |l: &str| l.split_once(" (0x").map(|(l, _)| l.rsplit("=> ").next().unwrap_or(l).trim().to_owned());
    Ok(text.lines().filter_map(path).filter(|p| p.starts_with('/')).collect())
}

fn failed(_: io::Error) -> DsiError {
    refusal("image_build_failed", "")
}
/// Makes a folder that only its owner can change.
pub(crate) fn folder(path: &Path, mode: u32) -> io::Result<()> {
    DirBuilder::new().mode(mode).create(path)?;
    // Whatever the umask is.
    fs::set_permissions(path, Permissions::from_mode(mode))
}
fn folders(root: &Path, path: &Path) -> io::Result<()> {
    if path == root || path.is_dir() {
        return Ok(());
    }
    path.parent().map_or(Ok(()), |p| folders(root, p))?;
    folder(path, 0o755)
}
/// Builds the image in the new folder `out`.
pub fn build(out: &Path, programs: &Programs) -> Result<Value> {
    if out.exists() {
        return no("image_exists");
    }
    let real = |p: &Path| fs::canonicalize(p).map_err(|_| refusal("image_program_missing", ""));
    let mut files = BTreeMap::new();
    for (to, from) in programs {
        let from = real(from)?;
        for lib in libraries(&from)? {
            let source = real(Path::new(&lib))?;
            files.insert(lib, source);
        }
        files.insert(to.clone(), from);
    }
    folder(out, 0o755).map_err(failed)?;
    for m in MOUNT_POINTS {
        folder(&out.join(m), 0o755).map_err(failed)?;
    }
    for (to, from) in files {
        let to = out.join(to.trim_start_matches('/'));
        let write = || -> io::Result<()> {
            folders(out, to.parent().unwrap_or(out))?;
            // Written, not copied: a copy keeps the owner of the source, who could then change the image.
            let mut f = OpenOptions::new().write(true).create_new(true).mode(0o600).open(&to)?;
            f.write_all(&fs::read(from)?)?;
            f.set_permissions(Permissions::from_mode(0o555))
        };
        write().map_err(failed)?;
    }
    manifest(out)
}

/// Lists the image. Refuses links, special files, setuid bits and entries that others own or can write.
pub fn manifest(root: &Path) -> Result<Value> {
    fn walk(dir: &Path, rel: &str, files: &mut Vec<Value>) -> Result<()> {
        let unsafe_at = |r: &str| refusal("image_unsafe", r);
        let entries = fs::read_dir(dir).and_then(Iterator::collect::<io::Result<Vec<_>>>).map_err(|_| unsafe_at(rel))?;
        let mut names = entries.into_iter().map(|e| e.file_name().into_string()).collect::<std::result::Result<Vec<_>, _>>().map_err(|_| unsafe_at(rel))?;
        names.sort_by(|a, b| compare(a, b));
        for name in names {
            let (p, r) = (dir.join(&name), format!("{rel}/{name}"));
            let m = fs::symlink_metadata(&p).map_err(|_| unsafe_at(&r))?;
            if m.uid() != 0 || m.mode() & 0o7022 != 0 {
                return Err(unsafe_at(&r));
            }
            if m.is_dir() && rel.is_empty() && MOUNT_POINTS.contains(&name.as_str()) {
                if fs::read_dir(&p).map_err(|_| unsafe_at(&r))?.next().is_some() {
                    return Err(unsafe_at(&r));
                }
            } else if m.is_dir() {
                walk(&p, &r, files)?;
            } else if m.is_file() && m.nlink() == 1 {
                let hash = file_digest(&p).map_err(|_| unsafe_at(&r))?;
                files.push(json!({ "path": r, "mode": m.mode() & 0o777, "bytes": m.len(), "digest": hash }));
            } else {
                return Err(unsafe_at(&r));
            }
        }
        Ok(())
    }
    let mut files = vec![];
    walk(root, "", &mut files)?;
    if let Some(m) = MOUNT_POINTS.iter().find(|m| !root.join(m).is_dir()) {
        return Err(refusal("image_unsafe", *m));
    }
    let files = Value::Array(files);
    Ok(json!({ "schema": "dsi.runner-image.v1", "digest": digest(&files)?, "files": files }))
}
