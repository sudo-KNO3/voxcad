# Roadmap

The goal: a full 3D CAD tool you operate by talking, built by combining open-source
projects wherever possible.

## ✅ Milestone 1: MCP server and live viewer (v0.1)
- build123d scripts as the model format, with named parameters
- Build, edit parameters, undo, measure, export STEP/STL/GLB
- Headless 4-view renders the agent can look at
- Live three.js viewer in the browser

## ✅ Early from Milestone 4: Voice input (v0.2)
- `voxcad-voice` (Rust, whisper-rs): push-to-talk for Claude Code or any terminal app
- Local transcription, works on Wayland, no audio library needed

## ✅ Dimensions (v0.3)
- Overall dimension lines, Ø/R labels and a parameters panel in the viewer
- Click-two-points measure tool, snapping to corners
- Hole, boss, fillet and sphere detection from the B-rep, reported to the agent

## Milestone 2: Stronger self-checking
- Wall-thickness and minimum-feature checks (for 3D printing and machining)
- Interference checks between parts
- Dimension lines drawn on the agent's renders too (today they get a feature list)
- Hole-to-hole and hole-to-edge distances
- A clicked face or edge in the viewer is passed to the agent ("put 4 holes *here*")

## Milestone 3: Benchmark
- 100+ natural-language part requests with reference geometry
- Automatic scoring (volume, bounding box, overlap with the reference) to track
  how well agents use voxcad, and catch regressions

## Milestone 4: Standalone app
- Chat panel plus 3D view in one window, with no separate agent needed
- Voice built in (reusing the `voxcad-voice` Rust code), plus hands-free voice activity detection
- Desktop shell in **Rust (Tauri)**, with voice in Rust via whisper-rs
- Swappable models: Claude, or local models through Ollama for offline use

## Milestone 5: Interoperability
- DXF/DWG import and export via LibreDWG
- 2D engineering drawings from 3D models (hidden-line views, dimensions, title block)
- IFC for building models via IfcOpenShell

## Later
- Assemblies and joints
- Standard parts library (fasteners, bearings, profiles)
- 3D solids inside DWG files (an ACIS ⇄ Open CASCADE converter)
- Performance-critical mesh work in Rust (for example, Manifold for fast booleans)
