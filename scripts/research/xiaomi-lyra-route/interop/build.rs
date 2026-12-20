// SPDX-License-Identifier: GPL-3.0-only
// Compile local codec functions unchanged, without building either application.
use std::{env, fs, path::PathBuf};

fn between<'a>(source: &'a str, start: &str, end: &str) -> &'a str {
    let tail = &source[source.find(start).expect(start)..];
    &tail[..tail.find(end).expect(end)]
}

fn main() -> std::io::Result<()> {
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let hc = env::var("HC").unwrap();
    let neko = env::var("NEKO").unwrap();
    let proto = env::var("NEKO_PROTO").unwrap();
    let hc_proto = format!("{hc}/hyperclix-proto/proto");
    let schemas = ["lyra", "features", "auth", "mirror"].map(|n| format!("{hc_proto}/{n}.proto"));
    prost_build::compile_protos(&schemas, &[hc_proto])?;
    fs::create_dir(out.join("neko"))?;
    prost_build::Config::new().out_dir(out.join("neko")).compile_protos(
        &[format!("{proto}/features.proto")], &[proto])?;

    let kcp = format!("{hc}/hyperclix-core/vendor/kcp");
    cc::Build::new().file(format!("{kcp}/ikcp.c")).include(kcp)
        .warnings(false).compile("test_kcp");
    let src = format!("{hc}/hyperclix-proto/src");
    let mut modules = String::new();
    for (name, path) in [
        ("wire", format!("{src}/wire.rs")),
        ("physical", format!("{src}/messages/lyra/physical.rs")),
        ("logical", format!("{src}/messages/lyra/logical.rs")),
        ("mishare", format!("{src}/messages/mishare.rs")),
        ("hyper", format!("{hc}/hyperclix-core/src/transport/kcp.rs")),
    ] {
        modules.push_str(&format!("#[path={path:?}] mod {name};\n"));
    }
    fs::write(out.join("modules.rs"), modules)?;
    let ex = fs::read_to_string(format!("{src}/messages/express.rs"))?;
    fs::write(out.join("control.rs"), [
        between(&ex, "const HANDSHAKE:", "pub fn initial_link("),
        between(&ex, "pub fn bytes(", "pub fn stream_begin("),
        between(&ex, "pub enum Event", "pub struct FileChunk"),
        &ex[ex.find("fn frame(kind:").unwrap()..],
    ].concat())?;

    let read = |name| fs::read_to_string(format!("{neko}/{name}.rs"));
    let link = read("link")?;
    // Keep NekoDrop's output collector and KCP initialization. No UDP pump.
    fs::write(out.join("link.rs"), [
        between(&link, "use std::io", "pub struct Link"),
        "fn transport() -> (kcp::Kcp<Output>, Packets) {",
        between(&link, "let output = Arc::default();", "let start = Instant::now();"),
        "(k, output) }",
    ].concat())?;
    let ex = read("express")?;
    fs::write(out.join("neko.rs"), [
        between(&read("mod")?, "macro_rules! msg", "fn random_id()"),
        between(&read("transfer")?, "fn envelope(", "async fn describe("),
        between(&ex, "use std::collections::BTreeMap;", "pub struct Media"),
        between(&read("auth")?, "pub fn seal(", "pub struct Account"),
        between(&ex, "pub async fn chunk(", "#[cfg(test)]"),
    ].concat())?;
    Ok(())
}
