# Roadmap

The goal: a full 3D CAD tool you operate by talking, built by combining open-source
projects wherever possible.

## ✅ Milestone 1: MCP server and live viewer (v0.1)
- build123d scripts as the model format, with named parameters
- Build, edit parameters, undo, measure, export STEP/STL/GLB
- Headless 4-view renders the agent can look at
- Live three.js viewer in the browser

## Milestone 2: Stronger self-checking
- Wall-thickness and minimum-feature checks (for 3D printing and machining)
- Interference checks between parts
- Dimension callouts drawn on the renders
- A clicked face or edge in the viewer is passed to the agent ("put 4 holes *here*")

## Milestone 3: Benchmark
- 100+ natural-language part requests with reference geometry
- Automatic scoring (volume, bounding box, overlap with the reference) to track
  how well agents use voxcad, and catch regressions

## Milestone 4: Standalone app
- Chat panel plus 3D view in one window, with no separate agent needed
- Voice input with whisper.cpp, running locally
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
