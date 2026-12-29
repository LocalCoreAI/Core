fn main() {
    println!("cargo:rerun-if-changed=Core.rc");
    println!("cargo:rerun-if-changed=Core.ico");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        let out = std::path::PathBuf::from(std::env::var_os("OUT_DIR").unwrap()).join("Core.res");
        let status = std::process::Command::new("rc.exe")
            .args(["/nologo", "/fo"])
            .arg(&out)
            .arg("Core.rc")
            .status()
            .expect("Install the Windows SDK and use its developer shell");
        assert!(status.success(), "Windows resources failed");
        println!("cargo:rustc-link-arg-bin=core-desktop={}", out.display());
    }
}
