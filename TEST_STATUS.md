# Verification — 2026-12-27

## Version 0.1.1
- Python 3.12: 45 automated unit/CLI tests passed, including 120 original and 2,000 additional deterministic malformed-structure variants.
- Regression checks cover invalid scene roots, explicit null references, node transform shapes, non-finite numeric overflow and core material texture references, including valid controls.
- Both Python modules compile successfully.
- Original source assets remain unchanged during scans; reports refuse to overwrite existing files.
- For the current remote CI outcome, see the repository Actions tab.

## Version 0.1.0
- GitHub Actions passed all four combinations of Windows/Linux and Python 3.10/3.12 on 2026-12-27.
- Synthetic triangle: zero covered errors and warnings; intentionally invalid skeleton: exactly one covered error.

## Still open
- No interactive desktop GUI test or actual Unity/Godot engine import has been performed.
- The utility is limited preflight, not full Khronos glTF conformance verification. Extension-specific checks and many payload checks are intentionally outside scope.
- No real-world adoption, independent user review or funding-program approval has been established.
