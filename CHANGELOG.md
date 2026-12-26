# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow [SemVer](https://semver.org/).

## 0.1.0 - 2026-12-26

First public version.

### Added

- Window for Windows 11 in English and Russian, light and dark: harness tree, schematic, connection table, topology, properties, library, list of problems.
- Harness model with connectors, cables, wires, splices, shields, free ends, nodes and segments. Wire lengths follow the route.
- Checks of references, occupied contacts and cores, lengths, colours, terminals and electrical roles; simple problems can be repaired with one click.
- Drawings in PDF, SVG and DXF; sheets A4 to A0 with frame, title block, revision table and notes; printing in real size.
- Bill of materials, cut list, labels and continuity test in XLSX and CSV.
- Import of WireViz YAML files, and of Visio `.vssx` stencils with `ariwire import-library`.
- Libraries of connector and cable types with pictures in SVG, PNG and JPEG.
- Comparison of two project files.
- Recovery copy of the open project.
- Command line program `ariwire`: check, draw, export, import, compare.
- Plugin API 0.1 for importers, exporters, checks, sheet styles and library sources.
- Portable archive and installer that need no Python.
