"""Settings shared by the Lambdas that aren't per-environment (those come from Terraform env vars)."""

# The chart year when a request doesn't name one. A parameter everywhere else, ready for M4.
TARGET_YEAR = 2026

# The product name, undecided (AOTY-23): a plain description, not a brand. The page's copy is
# scripts/build_shell.py NAME (tests/test_build_shell.py keeps them equal); the chart builder's
# link preview titles use this one (AOTY-85).
NAME = "albums of the year"

# The default link preview image (AOTY-90): web/src/og-default.png (tools/make_og_default.mjs),
# published by scripts/build_shell.py as <base>assets/<OG_DEFAULT>. The name carries the file's
# content hash, as build_shell names every asset, because the chart builder's og.html can't see the
# build's hashes; tests/test_build_shell.py fails until it matches the committed file, so a changed
# image always gets a new URL (assets are cached immutable for a year).
OG_DEFAULT = "og-default.221c3a3d5300.png"
OG_DEFAULT_WIDTH, OG_DEFAULT_HEIGHT = 1200, 630
OG_DEFAULT_ALT = f"{NAME}: your {TARGET_YEAR}, pressed to wax · a kamp toy"
# Only kamp.fm serves <base>assets/: sandbox's PUBLIC_ORIGIN is its API Gateway endpoint.
OG_DEFAULT_ORIGIN = "https://kamp.fm"
