//! Finds, downloads and verifies new versions, then hands over to Setup.
//!
//! The desktop process checks and downloads. Files cannot be replaced while Core runs, so
//! "restart" only leaves a note. The outer launcher reads it after the service has stopped,
//! verifies the file again and starts Setup, which reopens Core.
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::Duration;

pub const CURRENT: &str = env!("CARGO_PKG_VERSION");
/// "Release" only for builds made by Build.ps1.
pub const KIND: &str = env!("CORE_BUILD_KIND");
/// Differs as soon as any source file of the app or its service differs.
pub const BUILD: &str = env!("CORE_BUILD_ID");
const COMMIT: &str = env!("CORE_BUILD_COMMIT");

/// Which build this is, in one line that can be copied into a report.
pub fn build() -> String {
    let time = env!("CORE_BUILD_TIME").parse().map(crate::day::stamp).unwrap_or_default();
    let from = if COMMIT.is_empty() { String::new() } else { format!(" · from {COMMIT}") };
    format!("{KIND} build {BUILD} · {time}{from}")
}
const LARGEST: u64 = 400 * 1024 * 1024;

/// Where releases come from. Fixed in shipped builds.
#[derive(Clone)]
struct Source {
    feed: String,
    files: String,
    secure: bool,
}

fn source() -> Source {
    #[cfg(feature = "update-test")]
    if let Ok(root) = std::env::var("CORE_UPDATE_URL") {
        return Source {
            feed: format!("{root}/releases"),
            files: format!("{root}/files/"),
            secure: false,
        };
    }
    Source {
        feed: "https://api.github.com/repos/LocalCoreAI/Core/releases?per_page=20".into(),
        files: "https://github.com/LocalCoreAI/Core/releases/download/".into(),
        secure: true,
    }
}

/// Ordered so that alpha < beta < rc < final.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version {
    number: [u32; 3],
    stage: u8,
    build: u32,
}

const STAGES: [&str; 3] = ["alpha", "beta", "rc"];

impl Version {
    pub fn parse(text: &str) -> Option<Self> {
        let digits = |s: &str| {
            (!s.is_empty() && s.len() < 7 && s.bytes().all(|b| b.is_ascii_digit()))
                .then(|| s.parse::<u32>().ok())
                .flatten()
        };
        let text = text.strip_prefix('v').unwrap_or(text);
        let (number, rest) = match text.split_once('-') {
            Some((number, rest)) => (number, Some(rest)),
            None => (text, None),
        };
        let mut parts = number.split('.');
        let number = [
            digits(parts.next()?)?,
            digits(parts.next()?)?,
            digits(parts.next()?)?,
        ];
        if parts.next().is_some() {
            return None;
        }
        let (stage, build) = match rest {
            None => (STAGES.len() as u8, 0),
            Some(rest) => {
                let (stage, build) = rest.split_once('.')?;
                let stage = STAGES.iter().position(|s| *s == stage)?;
                (stage as u8, digits(build)?)
            }
        };
        Some(Self {
            number,
            stage,
            build,
        })
    }

    fn current() -> Self {
        Self::parse(CURRENT).expect("package version")
    }

    fn preview(&self) -> bool {
        usize::from(self.stage) < STAGES.len()
    }

    fn setup(&self) -> String {
        format!("Core-Setup-{self}-x64.exe")
    }
}

impl std::fmt::Display for Version {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let [a, b, c] = self.number;
        write!(f, "{a}.{b}.{c}")?;
        match STAGES.get(usize::from(self.stage)) {
            Some(stage) => write!(f, "-{stage}.{}", self.build),
            None => Ok(()),
        }
    }
}

#[derive(Clone, Debug)]
pub struct Offer {
    pub version: Version,
    pub notes: String,
    url: String,
    sha256: String,
    size: u64,
}

#[cfg(test)]
impl Offer {
    pub fn sample() -> Self {
        Self {
            version: Version::parse("0.1.0-alpha.9").unwrap(),
            notes: "# Core Alpha 9\n\nA calmer window.\n\n## What changed\n\n- **Sidebar:** only the chats scroll\n- **Menus:** File, Edit, View and Help\n\n## Fixed\n\n- `Maximize` lights up under the mouse. See the [notes](https://example.com)".into(),
            url: String::new(),
            sha256: String::new(),
            size: 1,
        }
    }
}

#[derive(Clone, Debug, Default)]
pub enum State {
    #[default]
    Idle,
    Checking,
    Current,
    Downloading(Offer),
    Ready(Offer),
    Failed(String),
}

#[derive(Deserialize)]
struct Release {
    tag_name: String,
    #[serde(default)]
    draft: bool,
    #[serde(default)]
    prerelease: bool,
    #[serde(default)]
    body: Option<String>,
    #[serde(default)]
    assets: Vec<Asset>,
}

#[derive(Deserialize)]
struct Asset {
    name: String,
    size: u64,
    #[serde(default)]
    digest: Option<String>,
    browser_download_url: String,
}

/// The newest complete release above `current`. Final versions never move to a preview.
fn newest(releases: Vec<Release>, current: Version, files: &str) -> Option<Offer> {
    releases
        .into_iter()
        .filter(|r| !r.draft)
        .filter_map(|r| {
            let version = Version::parse(&r.tag_name)?;
            if version <= current || (!current.preview() && (version.preview() || r.prerelease)) {
                return None;
            }
            let file = r.assets.into_iter().find(|a| a.name == version.setup())?;
            let sha256 = file.digest?.strip_prefix("sha256:")?.to_ascii_lowercase();
            let sound = sha256.len() == 64
                && sha256.bytes().all(|b| b.is_ascii_hexdigit())
                && (1..=LARGEST).contains(&file.size)
                && file.browser_download_url.starts_with(files);
            sound.then(|| Offer {
                version,
                notes: r.body.unwrap_or_default(),
                url: file.browser_download_url,
                sha256,
                size: file.size,
            })
        })
        .max_by_key(|offer| offer.version)
}

fn client(source: &Source) -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .user_agent(concat!("Core/", env!("CARGO_PKG_VERSION")))
        .https_only(source.secure)
        .connect_timeout(Duration::from_secs(15))
        .read_timeout(Duration::from_secs(30))
        .redirect(reqwest::redirect::Policy::limited(5))
        .build()
        .map_err(|_| "Could not prepare a secure connection.".into())
}

fn refused(status: reqwest::StatusCode) -> String {
    match status.as_u16() {
        404 => "The release page is not available to the public.".into(),
        403 | 429 => "GitHub is limiting requests. Try again later.".into(),
        code => format!("GitHub returned an error ({code}). Try again later."),
    }
}

const UNREACHABLE: &str = "Could not reach GitHub. Check your connection.";

async fn look(source: &Source, current: Version) -> Result<Option<Offer>, String> {
    let reply = client(source)?
        .get(&source.feed)
        .header("Accept", "application/vnd.github+json")
        .send()
        .await
        .map_err(|_| UNREACHABLE.to_string())?;
    if !reply.status().is_success() {
        return Err(refused(reply.status()));
    }
    let releases = reply
        .json()
        .await
        .map_err(|_| "GitHub sent an unexpected reply. Try again later.".to_string())?;
    Ok(newest(releases, current, &source.files))
}

pub async fn check() -> Result<Option<Offer>, String> {
    if !cfg!(windows) {
        return Err("Updates come with the source code on this system. Run git pull, then tools/run.sh.".into());
    }
    look(&source(), Version::current()).await
}

pub(crate) fn profile() -> Option<PathBuf> {
    match std::env::var_os("CORE_DATA") {
        // Always set by the service, on every system.
        Some(data) => Some(data.into()),
        None => Some(PathBuf::from(std::env::var_os("LOCALAPPDATA")?).join("Core")),
    }
}

fn folder() -> Result<PathBuf, String> {
    Ok(profile().ok_or("Missing profile folder.")?.join("updates"))
}

fn hash(path: &Path) -> std::io::Result<String> {
    let mut file = std::fs::File::open(path)?;
    let mut sum = Sha256::new();
    let mut block = vec![0; 1 << 20];
    loop {
        match file.read(&mut block)? {
            0 => return Ok(format!("{:x}", sum.finalize())),
            n => sum.update(&block[..n]),
        }
    }
}

async fn fetch(source: &Source, folder: &Path, offer: &Offer) -> Result<(), String> {
    use futures_util::StreamExt;
    let disk = |_| "Could not save the update. Check free disk space.".to_string();
    let path = folder.join(offer.version.setup());
    if hash(&path).is_ok_and(|sum| sum == offer.sha256) {
        return Ok(());
    }
    std::fs::create_dir_all(folder).map_err(disk)?;
    let part = path.with_extension("part");
    let result = async {
        let reply = client(source)?
            .get(&offer.url)
            .send()
            .await
            .map_err(|_| UNREACHABLE.to_string())?;
        if !reply.status().is_success() {
            return Err(refused(reply.status()));
        }
        let mut file = std::fs::File::create(&part).map_err(disk)?;
        let mut stream = reply.bytes_stream();
        let (mut sum, mut size) = (Sha256::new(), 0);
        while let Some(block) = stream.next().await {
            let block = block.map_err(|_| "The download was interrupted.".to_string())?;
            size += block.len() as u64;
            if size > offer.size {
                break;
            }
            sum.update(&block);
            file.write_all(&block).map_err(disk)?;
        }
        file.sync_all().map_err(disk)?;
        drop(file);
        if size != offer.size || format!("{:x}", sum.finalize()) != offer.sha256 {
            return Err(
                "The download did not match its published checksum, so it was deleted.".into(),
            );
        }
        std::fs::rename(&part, &path).map_err(disk)
    }
    .await;
    if result.is_err() {
        let _ = std::fs::remove_file(&part);
    }
    result
}

pub async fn download(offer: Offer) -> Result<Offer, String> {
    fetch(&source(), &folder()?, &offer).await?;
    Ok(offer)
}

#[derive(Serialize, Deserialize)]
struct Note {
    version: String,
    sha256: String,
}

const REQUEST: &str = "install.json";
const ATTEMPT: &str = "attempt.json";

fn read(path: &Path) -> Option<(Version, String)> {
    let note: Note = serde_json::from_slice(&std::fs::read(path).ok()?).ok()?;
    Some((Version::parse(&note.version)?, note.sha256))
}

/// Ask the launcher to run Setup once Core has closed.
pub fn request(offer: &Offer) -> Result<(), String> {
    let note = Note {
        version: offer.version.to_string(),
        sha256: offer.sha256.clone(),
    };
    serde_json::to_vec(&note)
        .ok()
        .and_then(|bytes| std::fs::write(folder().ok()?.join(REQUEST), bytes).ok())
        .ok_or_else(|| "Could not start the update. Check free disk space.".into())
}

/// Only copies placed by Setup can be updated by Setup.
pub fn installed() -> bool {
    std::env::current_exe()
        .ok()
        .and_then(|exe| Some(exe.parent()?.join("unins000.exe").is_file()))
        .unwrap_or(false)
}

/// The verified Setup file for a pending request. The request is spent either way.
fn pending(folder: &Path, current: Version) -> Option<PathBuf> {
    let request = folder.join(REQUEST);
    let note = read(&request);
    if request.exists() {
        // A request that cannot be cleared would reinstall on every exit.
        std::fs::rename(&request, folder.join(ATTEMPT)).ok()?;
    }
    let (version, sha256) = note?;
    let setup = folder.join(version.setup());
    (version > current && hash(&setup).ok()? == sha256).then_some(setup)
}

/// Runs in the outer launcher after the service and window have closed.
pub fn launch_pending() {
    let Some(setup) = folder()
        .ok()
        .and_then(|folder| pending(&folder, Version::current()))
    else {
        return;
    };
    let Some(home) = std::env::current_exe()
        .ok()
        .and_then(|exe| Some(exe.parent()?.to_path_buf()))
        .filter(|_| installed())
    else {
        return;
    };
    let mut target = std::ffi::OsString::from("/DIR=");
    target.push(home);
    let _ = std::process::Command::new(setup)
        // Plain /SILENT still shows a progress window.
        .args(["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RELAUNCH=1"])
        .arg(target)
        .current_dir(std::env::temp_dir())
        .spawn();
}

/// Reports the last attempt and clears installers that are no longer needed.
fn settle(folder: &Path, current: Version) -> Option<Result<(), String>> {
    let attempt = folder.join(ATTEMPT);
    let tried = read(&attempt);
    let _ = std::fs::remove_file(attempt);
    let _ = std::fs::remove_file(folder.join(REQUEST));
    for entry in std::fs::read_dir(folder).ok()?.flatten() {
        let name = entry.file_name();
        let version = name
            .to_str()
            .and_then(|n| Version::parse(n.strip_prefix("Core-Setup-")?.strip_suffix("-x64.exe")?));
        if version.is_some_and(|v| v <= current) {
            let _ = std::fs::remove_file(entry.path());
        }
    }
    tried.map(|(version, _)| {
        if version <= current {
            Ok(())
        } else {
            Err(format!(
                "Core {version} did not install, so you still have {current}. Try again."
            ))
        }
    })
}

pub fn finish() -> Option<Result<(), String>> {
    settle(&folder().ok()?, Version::current())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn version(text: &str) -> Version {
        Version::parse(text).unwrap()
    }

    fn scratch(name: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!("core-update-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&path).unwrap();
        path
    }

    fn sum(bytes: &[u8]) -> String {
        format!("{:x}", Sha256::digest(bytes))
    }

    fn release(tag: &str, extra: serde_json::Value) -> serde_json::Value {
        let v = tag.trim_start_matches('v');
        let mut value = serde_json::json!({
            "tag_name": tag, "prerelease": v.contains('-'), "body": "Notes",
            "assets": [{
                "name": format!("Core-Setup-{v}-x64.exe"), "size": 4,
                "digest": format!("sha256:{}", sum(b"good")),
                "browser_download_url": format!("https://files/{tag}/Core-Setup-{v}-x64.exe"),
            }],
        });
        for (key, item) in extra.as_object().unwrap() {
            if key == "asset" {
                for (k, x) in item.as_object().unwrap() {
                    value["assets"][0][k] = x.clone();
                }
            } else {
                value[key] = item.clone();
            }
        }
        value
    }

    fn pick(releases: serde_json::Value, current: &str) -> Option<String> {
        newest(
            serde_json::from_value(releases).unwrap(),
            version(current),
            "https://files/",
        )
        .map(|o| o.version.to_string())
    }

    #[test]
    fn versions_order_and_reject_paths() {
        let order = [
            "0.1.0-alpha.2",
            "0.1.0-alpha.10",
            "0.1.0-beta.1",
            "0.1.0-rc.1",
            "0.1.0",
            "0.1.1-alpha.1",
            "0.2.0",
            "1.0.0",
        ];
        assert!(order.windows(2).all(|w| version(w[0]) < version(w[1])));
        for text in order {
            assert_eq!(version(text).to_string(), text);
            assert_eq!(version(&format!("v{text}")), version(text));
        }
        for bad in [
            "",
            "1",
            "1.2",
            "1.2.3.4",
            "1.2.x",
            "+1.2.3",
            "1.2.3-",
            "1.2.3-alpha",
            "1.2.3-nightly.1",
            "1.2.3-alpha.../x",
            "../1.2.3",
            "99999999.0.0",
        ] {
            assert!(Version::parse(bad).is_none(), "{bad}");
        }
    }

    /// Asks the real release page. Run it after publishing, or after moving the repository.
    #[tokio::test]
    #[ignore = "uses the internet"]
    async fn the_published_release_can_be_found_and_downloaded() {
        let source = source();
        let offer = look(&source, version("0.1.0-alpha.1")).await.unwrap().expect("an update");
        println!("found {} at {}", offer.version, offer.url);
        let folder = std::env::temp_dir().join(format!("core-live-update-{}", std::process::id()));
        let result = fetch(&source, &folder, &offer).await;
        let _ = std::fs::remove_dir_all(&folder);
        result.unwrap();
    }

    /// A release whose files disagree on the version would offer itself forever.
    #[test]
    fn one_version_everywhere() {
        let current = Version::current();
        assert_eq!(current.to_string(), CURRENT);
        let [a, b, c] = current.number;
        for (text, needle) in [
            (include_str!("../Core.rc"), format!("\"{CURRENT}\\0\"")),
            (
                include_str!("../Core.rc"),
                format!("FILEVERSION {a},{b},{c},{}", current.build),
            ),
            (
                include_str!("../../backend/__init__.py"),
                format!("__version__ = \"{CURRENT}\""),
            ),
            (include_str!("../../CHANGELOG.md"), format!("## {CURRENT} ")),
        ] {
            assert!(text.contains(&needle), "{needle}");
        }
    }

    #[test]
    fn picks_only_complete_newer_releases() {
        use serde_json::json;
        let good = |tag| release(tag, json!({}));
        let all = json!([
            good("v0.1.0-alpha.4"),
            good("v0.1.0-alpha.12"),
            good("v0.1.0-alpha.3")
        ]);
        assert_eq!(
            pick(all, "0.1.0-alpha.3").as_deref(),
            Some("0.1.0-alpha.12")
        );
        assert_eq!(pick(json!([good("v0.1.0-alpha.3")]), "0.1.0-alpha.3"), None);
        assert_eq!(pick(json!([good("v0.0.9")]), "0.1.0-alpha.3"), None);
        assert_eq!(pick(json!([good("v0.2.0-alpha.1")]), "0.1.0"), None);
        assert_eq!(
            pick(json!([good("v0.1.0")]), "0.1.0-rc.1").as_deref(),
            Some("0.1.0")
        );
        for extra in [
            json!({"draft": true}),
            json!({"assets": []}),
            json!({"asset": {"digest": null}}),
            json!({"asset": {"digest": "sha256:abc"}}),
            json!({"asset": {"digest": format!("md5:{}", sum(b"good"))}}),
            json!({"asset": {"size": 0}}),
            json!({"asset": {"size": LARGEST + 1}}),
            json!({"asset": {"name": "Other.exe"}}),
            json!({"asset": {"browser_download_url": "https://elsewhere/x.exe"}}),
        ] {
            let bad = release("v0.1.0-alpha.9", extra.clone());
            assert_eq!(pick(json!([bad]), "0.1.0-alpha.3"), None, "{extra}");
        }
    }

    /// Serves one canned reply per connection.
    fn serve(status: &'static str, claimed: usize, body: Vec<u8>) -> String {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let root = format!("http://{}", listener.local_addr().unwrap());
        std::thread::spawn(move || {
            for stream in listener.incoming() {
                let mut stream = stream.unwrap();
                let _ = stream.read(&mut [0; 4096]);
                let head = format!(
                    "HTTP/1.1 {status}\r\nContent-Length: {claimed}\r\nConnection: close\r\n\r\n"
                );
                let _ = stream.write_all(head.as_bytes());
                let _ = stream.write_all(&body);
            }
        });
        root
    }

    fn local(root: &str) -> Source {
        Source {
            feed: root.into(),
            files: root.into(),
            secure: false,
        }
    }

    fn offer(root: &str, body: &[u8]) -> Offer {
        Offer {
            version: version("0.1.0-alpha.9"),
            notes: String::new(),
            url: format!("{root}/setup.exe"),
            sha256: sum(body),
            size: body.len() as u64,
        }
    }

    #[tokio::test]
    async fn feed_failures_are_explained() {
        let current = version("0.1.0-alpha.3");
        for (status, body, expected) in [
            ("404 Not Found", "{}", "not available"),
            ("403 Forbidden", "{}", "limiting"),
            ("500 Error", "", "(500)"),
            ("200 OK", "<html>", "unexpected"),
        ] {
            let root = serve(status, body.len(), body.into());
            let error = look(&local(&root), current).await.unwrap_err();
            assert!(error.contains(expected), "{error}");
        }
        let error = look(&local("http://127.0.0.1:1"), current)
            .await
            .unwrap_err();
        assert_eq!(error, UNREACHABLE);
        assert!(
            look(&local(&serve("200 OK", 2, "[]".into())), current)
                .await
                .unwrap()
                .is_none()
        );
        let mut plain = local(&serve("200 OK", 2, "[]".into()));
        plain.secure = true;
        assert!(
            look(&plain, current).await.is_err(),
            "plain HTTP must be refused"
        );
    }

    #[tokio::test]
    async fn downloads_are_verified_and_reused() {
        let folder = scratch("fetch");
        let body = vec![7; 300_000];
        let root = serve("200 OK", body.len(), body.clone());
        let good = offer(&root, &body);
        let path = folder.join(good.version.setup());
        fetch(&local(&root), &folder, &good).await.unwrap();
        assert_eq!(std::fs::read(&path).unwrap(), body);
        // Already verified, so no server is needed.
        let mut again = good.clone();
        again.url = "http://127.0.0.1:1/x".into();
        fetch(&local(&root), &folder, &again).await.unwrap();
        // A damaged file is fetched again.
        std::fs::write(&path, b"damaged").unwrap();
        fetch(&local(&root), &folder, &good).await.unwrap();
        assert_eq!(hash(&path).unwrap(), good.sha256);
        std::fs::remove_file(&path).unwrap();

        let tampered = serve("200 OK", body.len(), vec![8; body.len()]);
        let longer = serve("200 OK", body.len() + 9, vec![7; body.len() + 9]);
        let cut = serve("200 OK", body.len(), body[..1000].to_vec());
        for root in [tampered, longer, cut] {
            let mut bad = good.clone();
            bad.url = format!("{root}/setup.exe");
            assert!(fetch(&local(&root), &folder, &bad).await.is_err());
            assert_eq!(std::fs::read_dir(&folder).unwrap().count(), 0);
        }
        std::fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn setup_runs_once_and_only_when_verified() {
        let folder = scratch("pending");
        let (old, new) = (version("0.1.0-alpha.3"), version("0.1.0-alpha.4"));
        let ask = |v: &str, sha256: &str| {
            let note = serde_json::json!({"version": v, "sha256": sha256}).to_string();
            std::fs::write(folder.join(REQUEST), note).unwrap();
        };
        let setup = folder.join(new.setup());
        std::fs::write(&setup, b"good").unwrap();
        assert!(pending(&folder, old).is_none(), "nothing was asked for");

        ask("0.1.0-alpha.4", &sum(b"good"));
        assert_eq!(pending(&folder, old), Some(setup.clone()));
        assert!(pending(&folder, old).is_none(), "the request is spent");
        assert!(
            settle(&folder, old)
                .unwrap()
                .unwrap_err()
                .contains("did not install")
        );
        assert!(setup.exists(), "kept for another try");
        assert!(settle(&folder, old).is_none());

        for (v, digest) in [
            ("0.1.0-alpha.4", sum(b"evil")),
            ("0.1.0-alpha.3", sum(b"good")),
            ("../../evil", sum(b"good")),
        ] {
            ask(v, &digest);
            assert!(pending(&folder, old).is_none(), "{v}");
        }
        std::fs::write(folder.join(REQUEST), b"{").unwrap();
        assert!(pending(&folder, old).is_none());

        ask("0.1.0-alpha.4", &sum(b"good"));
        pending(&folder, old).unwrap();
        assert_eq!(settle(&folder, new), Some(Ok(())));
        assert!(!setup.exists(), "the used installer is removed");
        std::fs::remove_dir_all(folder).unwrap();
    }
}
