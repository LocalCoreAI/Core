use std::path::{Path, PathBuf};
use std::process::Command;

/// Every file that decides how Core behaves: the app, the service and the versions they are built with.
fn sources(root: &Path) -> Vec<PathBuf> {
    fn walk(folder: &Path, kinds: &[&str], into: &mut Vec<PathBuf>) {
        for entry in std::fs::read_dir(folder).into_iter().flatten().flatten() {
            let path = entry.path();
            if path.is_dir() {
                walk(&path, kinds, into);
            } else if path.extension().and_then(|e| e.to_str()).is_some_and(|e| kinds.contains(&e)) {
                into.push(path);
            }
        }
    }
    let mut files = Vec::new();
    walk(&root.join("desktop").join("src"), &["rs"], &mut files);
    walk(&root.join("backend"), &["py", "txt"], &mut files);
    files.extend(["runtime.py", "Cargo.lock", "desktop/Cargo.toml", "desktop/build.rs", "desktop/Core.rc"].map(|name| root.join(name)));
    files.sort();
    files
}

/// FNV-1a over names and contents. It tells builds apart. It is not a signature.
fn fingerprint(root: &Path, files: &[PathBuf]) -> String {
    let mut hash = 0xcbf2_9ce4_8422_2325_u64;
    let mut add = |bytes: &[u8]| {
        for byte in bytes.iter().filter(|b| **b != b'\r') {
            hash = (hash ^ u64::from(*byte)).wrapping_mul(0x0100_0000_01b3);
        }
        hash = (hash ^ 0xff).wrapping_mul(0x0100_0000_01b3);
    };
    for path in files {
        add(path.strip_prefix(root).unwrap_or(path).to_string_lossy().replace('\\', "/").as_bytes());
        add(&std::fs::read(path).unwrap_or_default());
    }
    format!("{:010x}", hash >> 24)
}

fn git(root: &Path, args: &[&str]) -> Option<String> {
    let done = Command::new("git").arg("-C").arg(root).args(args).output().ok()?;
    done.status.success().then(|| String::from_utf8_lossy(&done.stdout).trim().to_owned())
}

fn main() {
    println!("cargo:rerun-if-changed=Core.rc");
    println!("cargo:rerun-if-changed=Core.ico");
    let root = PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").unwrap()).parent().unwrap().to_owned();
    let files = sources(&root);
    for path in files.iter().map(PathBuf::as_path).chain([root.join("backend").as_path(), root.join(".git/HEAD").as_path(), root.join(".git/index").as_path()]) {
        println!("cargo:rerun-if-changed={}", path.display());
    }
    println!("cargo:rerun-if-env-changed=CORE_RELEASE");
    // Only the release script says that a build is a release. Everything else is a preview, however close it is.
    let release = std::env::var("CORE_RELEASE").as_deref() == Ok("1");
    let commit = git(&root, &["rev-parse", "--short=7", "HEAD"]).unwrap_or_default();
    let changed = git(&root, &["status", "--porcelain", "--", "desktop", "backend", "runtime.py", "Cargo.lock"]).is_some_and(|text| !text.is_empty());
    let time = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |t| t.as_secs());
    println!("cargo:rustc-env=CORE_BUILD_KIND={}", if release { "Release" } else { "Preview" });
    println!("cargo:rustc-env=CORE_BUILD_ID={}", fingerprint(&root, &files));
    println!("cargo:rustc-env=CORE_BUILD_COMMIT={commit}{}", if changed && !commit.is_empty() { " with local changes" } else { "" });
    println!("cargo:rustc-env=CORE_BUILD_TIME={time}");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        let out = PathBuf::from(std::env::var_os("OUT_DIR").unwrap()).join("Core.res");
        let status = Command::new("rc.exe")
            .args(["/nologo", "/fo"])
            .arg(&out)
            .arg("Core.rc")
            .status()
            .expect("Install the Windows SDK and use its developer shell");
        assert!(status.success(), "Windows resources failed");
        println!("cargo:rustc-link-arg-bin=core-desktop={}", out.display());
    }
}
