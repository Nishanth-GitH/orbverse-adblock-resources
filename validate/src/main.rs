//! Loads a resources.json bundle into adblock-rust (the same crate version the
//! Orbverse browser compiles in) and checks that it works:
//!
//! * the JSON deserialises as `Vec<Resource>` (the browser's exact path);
//! * every injectable scriptlet resolves with all its dependencies when used
//!   by a trusted list;
//! * `trusted-*` scriptlets are refused for an untrusted list;
//! * a few well-known scriptlets and redirects produce output.
//!
//! Usage: orbverse-resources-validate <resources.json>
//! Exit code 0 = valid, 1 = invalid.

use adblock::lists::{FilterSet, ParseOptions};
use adblock::request::Request;
use adblock::resources::{MimeType, PermissionMask, Resource, ResourceType};
use adblock::Engine;

/// Same value as `PERMISSION_TRUSTED` in the browser's Rust bridge.
const TRUSTED: u8 = 0xff;

fn engine_for(rules: &str, permission: u8, resources: &[Resource]) -> Engine {
    let mut set = FilterSet::new(false);
    set.add_filter_list(
        rules.to_string(),
        ParseOptions {
            permissions: PermissionMask::from_bits(permission),
            ..ParseOptions::default()
        },
    );
    let mut engine = Engine::new_with_filter_set(set);
    engine.use_resources(resources.iter().cloned());
    engine
}

fn script_for(rule: &str, permission: u8, resources: &[Resource]) -> String {
    engine_for(rule, permission, resources)
        .url_cosmetic_resources("https://example.com/")
        .injected_script
}

fn main() {
    let path = std::env::args().nth(1).expect("usage: orbverse-resources-validate <resources.json>");
    let json = std::fs::read_to_string(&path).expect("read resources.json");
    let resources: Vec<Resource> = match serde_json::from_str(&json) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("FAIL: not a valid adblock-rust resource list: {e}");
            std::process::exit(1);
        }
    };
    let mut failures = Vec::new();

    // Each scriptlet must resolve (with dependencies) for a trusted list.
    let mut scriptlets = 0;
    for r in &resources {
        let injectable = matches!(
            r.kind,
            ResourceType::Template | ResourceType::Mime(MimeType::ApplicationJavascript)
        );
        if !injectable || !r.name.ends_with(".js") {
            continue;
        }
        let script = script_for(&format!("example.com##+js({})", r.name), TRUSTED, &resources);
        if script.trim().is_empty() {
            failures.push(format!("scriptlet {} does not resolve", r.name));
        }
        scriptlets += 1;
    }

    // Untrusted lists must not get trusted-* scriptlets.
    let untrusted = script_for(
        "example.com##+js(trusted-set-constant, orbTest, 1)",
        0,
        &resources,
    );
    if !untrusted.trim().is_empty() {
        failures.push("trusted-set-constant injected for an untrusted list".into());
    }
    let trusted = script_for(
        "example.com##+js(trusted-set-constant, orbTest, 1)",
        TRUSTED,
        &resources,
    );
    if !trusted.contains("orbTest") {
        failures.push("trusted-set-constant not injected for a trusted list".into());
    }

    // Common scriptlets used by uBO's YouTube and anti-adblock rules.
    for rule in [
        "example.com##+js(set, adsBlocked, false)",
        "example.com##+js(json-prune, playerResponse.adPlacements)",
        "example.com##+js(aopr, adblockDetector)",
        "example.com##+js(nostif, adblock)",
    ] {
        if script_for(rule, 0, &resources).trim().is_empty() {
            failures.push(format!("no script for {rule}"));
        }
    }

    // Redirects.
    for (rule, url, kind) in [
        ("||ads.example.net^$script,redirect=noop.js", "https://ads.example.net/a.js", "script"),
        ("||ads.example.net^$image,redirect=1x1.gif", "https://ads.example.net/a.gif", "image"),
        (
            "||ads.example.net^$script,redirect=googlesyndication_adsbygoogle.js",
            "https://ads.example.net/b.js",
            "script",
        ),
    ] {
        let engine = engine_for(rule, 0, &resources);
        let request = Request::new(url, "https://example.com/", kind, "GET").expect("request");
        let result = engine.check_network_request(&request);
        match result.redirect {
            Some(r) if r.starts_with("data:") => {}
            _ => failures.push(format!("no redirect for {rule}")),
        }
    }

    println!(
        "{} resources, {} injectable scriptlets checked",
        resources.len(),
        scriptlets
    );
    if failures.is_empty() {
        println!("OK");
    } else {
        for f in &failures {
            eprintln!("FAIL: {f}");
        }
        std::process::exit(1);
    }
}
