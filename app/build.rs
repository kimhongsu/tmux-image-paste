fn main() {
    println!("cargo::rerun-if-changed=assets/app.rc");
    println!("cargo::rerun-if-changed=assets/app.ico");
    // update.rs picks the release file by the package format.
    println!("cargo::rerun-if-env-changed=TMUX_IMAGE_PASTE_PACKAGE");
    // Does nothing unless the target is Windows.
    embed_resource::compile("assets/app.rc", embed_resource::NONE)
        .manifest_optional()
        .unwrap();
}
