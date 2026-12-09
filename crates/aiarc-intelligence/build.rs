fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        println!("cargo:rerun-if-changed=native/embedding.m");
        cc::Build::new()
            .file("native/embedding.m")
            .flag("-fobjc-arc")
            .compile("aiarc_natural_language");
        println!("cargo:rustc-link-lib=framework=NaturalLanguage");
        println!("cargo:rustc-link-lib=framework=Foundation");
        if std::env::var_os("CARGO_FEATURE_IMAGE_SEARCH_PROBE").is_some() {
            println!("cargo:rerun-if-changed=native/image_feature_print.m");
            cc::Build::new()
                .file("native/image_feature_print.m")
                .flag("-fobjc-arc")
                .flag("-fobjc-arc-exceptions")
                .compile("aiarc_image_feature_print");
            println!("cargo:rustc-link-lib=framework=Vision");
            println!("cargo:rustc-link-lib=framework=ImageIO");
            println!("cargo:rustc-link-lib=framework=CoreGraphics");
        }
        if std::env::var_os("CARGO_FEATURE_VIDEO_SEARCH_PROBE").is_some() {
            println!("cargo:rerun-if-changed=native/video_feature_print.m");
            cc::Build::new()
                .file("native/video_feature_print.m")
                .flag("-fobjc-arc")
                .flag("-fobjc-arc-exceptions")
                .compile("aiarc_video_feature_print");
            println!("cargo:rustc-link-lib=framework=AVFoundation");
            println!("cargo:rustc-link-lib=framework=CoreMedia");
        }
    }
}
