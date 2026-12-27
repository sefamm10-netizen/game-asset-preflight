# Game Asset Preflight

A small, dependency-free, offline preflight checker for **glTF 2.0 (.gltf) and GLB (.glb)** assets before importing them into a game engine.

Game developers often receive a model that looks valid but fails to import correctly because a referenced texture or buffer is missing, the model's node hierarchy is invalid, or the skeleton root is not shared by every joint. This tool reports covered structural problems before an engine import. It is designed to work locally with assets destined for Godot, Unity or other glTF pipelines.

**Version 0.1.1 — validation fixes.** This is a limited preflight utility, not a complete glTF conformance validator or an engine compatibility certificate.

## Start

Requires **Python 3.10+** (tested with Python 3.12). The command-line tool uses only the standard library. The optional desktop interface uses Tkinter.

### Windows (Deutsch)

1. Download and extract this repository/ZIP.
2. Install Python 3.10 or later if it is not already installed (include Tkinter and Python Launcher).
3. Open `Start_Windows.bat`. Choose a model or a folder and check it.
4. Save an offline HTML or JSON report if needed. The source models will not be overwritten.

You can also drag a model or folder onto `Scan_Windows.bat` for the text output.

### Command line (Windows, macOS, Linux)

```bash
python asset_preflight.py examples/triangle.glb
python asset_preflight.py path/to/models --html report.html --json report.json
python asset_preflight.py path/to/models --strict
python asset_preflight.py --help
```

On systems where the command is `python3`, use that instead. To open the optional desktop interface: `python asset_preflight_gui.py`.

Reports are deliberately written only to **new** files so an existing report or original asset is not replaced. Reports may contain local asset names and paths: review them before sharing.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No covered errors; warnings allowed unless `--strict` |
| 1 | At least one covered error, or one warning under `--strict` |
| 2 | Invalid input, report-writing failure, or no assets found |

## Covered checks

- GLB magic, version, file length, chunk size/alignment, chunk layout, JSON decoding.
- External local resources and embedded data URIs; missing or too-short buffers.
- Buffer-view ranges, basic accessor layout, ranges and component alignment.
- Image sources and buffer-view MIME declarations; texture references.
- Mesh/primitive references, attribute counts, basic index-accessor type, core material texture references.
- Node hierarchy cycles and multiple parents; scene root references, basic node-transform shapes, explicit null references.
- Shared skin-joint ancestor and skeleton-root compatibility; basic inverse-bind matrix metadata.
- Animation sampler/channel/target references and time-accessor metadata.
- Batch folder scans; offline JSON and human-readable HTML reports; optional local desktop UI.

Example: `SKIN_SKELETON_INVALID` means the declared skeleton node is not an ancestor of every joint. Inspect the exported rig's hierarchy and re-export your model rather than blindly changing asset indices.

## Limits and safety

- This utility does **not** decode all vertex, texture, animation, sparse-accessor, compressed, or extension payloads. Shader/material appearance, visual quality, animation playback and game-engine import compatibility are not certified.
- Unknown or required extension semantics are not validated. Remote URLs are reported but never fetched.
- It does not repair or modify source assets.
- Resource paths are restricted to the selected scan root (the model's directory for a single-file scan), including resolved symlink targets. Selecting a project folder can allow legitimate shared resources elsewhere inside that folder.
- Directory scans skip hidden folders and common generated directories named `node_modules`, `Library` and `Temp`.
- By default it reads a maximum of 128 MiB per asset; `--max-mib` permits 1–1024 MiB. The checks also bound array sizes, large joint checks and displayed findings. Avoid running on untrusted giant datasets with inadequate RAM.
- Use the official [Khronos glTF Validator](https://github.com/KhronosGroup/glTF-Validator) and a real target-engine import for thorough verification.

Specification reference: [Khronos glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html). The implementation here is original, independent and is not affiliated with Khronos or a game-engine vendor.

## Examples

The `examples` directory contains a simple synthetic triangle GLB and an intentionally invalid synthetic skeleton example. Neither is from an existing game.
Run `python asset_preflight.py examples` to see the intentional skeleton finding. The expected process exit code is 1.

Recreate fixtures: `python examples/make_demo_assets.py`.

## Development / verification

```bash
python -m unittest discover -s tests -v
python -m py_compile asset_preflight.py asset_preflight_gui.py
```

The test suite covers valid and deliberately malformed input, buffer/container bounds, local/non-local URI handling, graph cycles, skin roots, reports and CLI exit behavior. GitHub Actions configuration runs the tests on Python 3.10 and 3.12 on Linux and Windows; see the Actions tab for the current result. The initial 0.1.0 workflow passed all four OS/Python combinations.

See `TEST_STATUS.md` for verification results and remaining checks. Please submit minimal synthetic examples rather than private or licensed game assets.

## Roadmap

- Collect actual user feedback from multiple game pipelines.
- Add more accessor payload and material consistency checks.
- Add optional integrations for existing glTF validation tools.
- Test the desktop UI on Windows/macOS/Linux.
- Add engine-specific checks only after real-engine integration tests.

## License

MIT (general tool code and original synthetic examples only). No private game design, character models, stories, levels, artwork, commercial assets or third-party game content are included.
