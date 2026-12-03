# Assetto Corsa to GTR 2 - Standalone Track Converter

Standalone Windows distribution for converting Assetto Corsa (AC), tracks into GTR 2 locations. No pre-installed Python, Blender, Assetto Corsa, GTR 2, or rFactor 2 is required. Drag and drop an AC, track folder (or `.zip` archive) onto `ac2gtr2.exe`.

Conversion examples: https://www.youtube.com/playlist?list=PLNnNkjFdk7jE

Converted tracks are automatically installed into the `out\` folder next to `ac2gtr2.exe`. To play a converted track in GTR 2, copy `out\<track>\` into `<GTR2>\GameData\Locations\`.

Additionally the tracks from rFactor 1 and Stock Car Extreme are also supported as an input - these tracks are only re-packaged with minimal changes (no Blender run) and conversion options are not supported for them.

## Changelog

### TBD

- **AIW path, corridor, start-grid & pitlane rewrite (`make_aiw.py`, `convert_track.py`)**: Fixes GTR2 waypoint orientation (`wp_perp` pointing to driver's right with road camber) and strict `road <= far <= coll` corridors; adds a C2-smooth minimum-curvature `wp_path` racing line with narrow-corner `wp_event` speed modulation and start-grid launch centering (50 m launch hold + 70 m blend) to prevent race-start pileups and off-track crashes on tight stages (e.g. `90sgdsp_imosenotaki`, `battenbergring`); excludes side-road/driveway/parking surfaces and suppresses transient `9–28 m` side-road widening spikes with a ~130 m rolling median; upgrades `WallProbe` to exact 3D Möller-Trumbore raycasting (avoiding false wall pinches beneath bridges), vectorizes surface/wall probing with KN5 header peeks and `ProbeGround`, preserves duplicate `[SURFACE_N]` sections in `surfaces.ini` (`PATCH`/`PITLANE`) with per-side valid-surface fallback for dusty/unpaved road sections, scales `FuelUse` with lap length (`12.0 × lap_length`) with `slowwhenpushed=1.00`, fixes pit-lane/pit-box `WP_PTRS`/`wp_score` links, and builds a smooth single-line pit lane clear of the main track for multi-row staggered pit areas.
- **Double-sided foliage/billboard mesh fix (half-cut trees)**: Clones shared vertices for opposite-winding duplicate faces (`(a, b, c)` / `(c, b, a)`) before Blender `from_pydata()`/`validate()`, preventing Blender from silently deleting half of all shared-vertex double-sided `ksTree` / grass billboard triangles and leaving quads with opposing half-normals that back-face cull diagonally (e.g. `90sgdsp_imosenotaki` trees).
- **Stacked road overlay blinking, alpha-0 grooves & flickering moss/puddle fixes**: Merges stacked flat alpha-blended road/ground overlays (grooves, cracks, skid marks, fallen leaves, moss; excluding water/river planes) per 250 m spatial tile into one multi-material GMT ordered bottom-to-top with staggered lifts (`+10 mm` base + `+3 mm`/layer) so GTR2 cannot reorder them or Z-cull lower decals as the car approaches; bakes AC `ksPerPixelAlpha` `0 < alpha < 1` scalars into BC3 texture copies (`_al*.dds`); hides `ksPerPixelAlpha` `alpha == 0` meshes unless active in `groove.ini`; alpha-blends flat ground `gradients` (`MOSS`/`MOSS02`) instead of leaving them opaque; maps AC `CURB` to `rmbl`; skips road smoothing on steep surfaces (`upward < 0.5`) and rendered physical road patches overlapping unsmoothed visual ground; and lowers default `road_smoothness` to `0.25` (`sigma = 2.0 m`).
- **Blinking white road lines fix (hard-edged decal alpha-test promotion & natural paint tone)**: Promotes hard-edged painted ground decals (`A > 0.9 >= 50%`, `A < 0.1 >= 5%`, mid-alpha `<= 15%`, e.g. `ks_nordschleife` `whiteline`) from alpha-blended to the opaque alpha-test pass (`ColorKey`, `alpha_ref = 191` with coverage-preserving mips) so they always render before overlapping blended rubber (`groove`) and receive shadows, and applies `albedo_caps()` (`GROUND_ALBEDO = 115/255`) to alpha-tested decals so road lines look like natural weathered paint instead of glowing snow-white.
- **Two-stage alpha-tested/blended detail alpha fix (solid metal guardrails)**: Strips non-opaque alpha from two-stage `txDetail` maps (`_opaque.dds`, BC1) on alpha-tested and alpha-blended materials so gMotor's `T0xT1` modulate (`base.a * detail.a`) cannot punch detail-shaped holes (e.g. `ks_nordschleife` `grail_new` guardrails with `grail_detail.dds` grunge alpha, or `sand_brd` sand borders), and applies `coverage_copy` alpha-reference remapping directly to `two_stage["base"]`.

### 30 Nov 2026

- **Timing gates & lap counter fix (`xfinish` / `xsector1` / `xsector2`)**: Fixed double-mirrored X placement of sector/finish gates and replaced single-sided flat strips with double-sided vertical collision walls (`Y - 3 m` to `Y + 15 m`) aligned directly to the AIW's sector 0/1/2 waypoints, widening `xfinish` across adjacent pit lanes so pit-through laps register and adding timing-gate alignment verification in `verify_install.py`.
- **AC pit & garage spawns for Practice/Qualifying (`make_aiw.py`)**: Spawns Practice and Qualifying sessions in AC's verified `AC_PIT_*` pit stalls instead of the race starting grid, deduplicates coincident `AC_START_*`/`AC_PIT_*` markers (e.g. `targa_tas_21_s1_high_plains`), auto-detects parallel vs. angled pit lanes (offsetting parallel fast lanes toward the track with lead-in/lead-out `xpitin`/`xpitout` gates while keeping narrow point-to-point stages on-road), interleaves `GarPos` stalls for 1-car and 2-car teams, and sets `LeftHandedPits` and perpendicular gate vectors from the pit lane tangent.
- **Oversized physical HAT triangle subdivision (invisible off-road hole fix)**: Subdivides physical non-barrier ground triangles with edges `> 40 m` (up to `500 m`, crack-free midpoint splitting preserving UVs and normals) before GMT export so coarse grass and gravel runoff quads stay solid in GTR2's HAT instead of being stripped by the `> 50 m` HAT guard (e.g. Turn 1 runoff on `melbourne_1998`), while keeping hairline sliver and distant-terrain crash guards intact.
- **CSP `[SHADER_REPLACEMENT_...]` multilayer resources & unified road surfaces**: Applies `RESOURCE_*` / `RESOURCE_TEXTURE_*` / `RESOURCE_FILE_*` texture bindings and specular/multilayer `PROP_*` overrides from `ext_config.ini` (reverting injected multilayer slots if a later rule switches away from multilayer), propagates `under_rubber` across sibling road materials sharing the same multilayer detail signature, and adds UV-scale/flatness fallbacks for short road strips (`<= 20 m`), fixing mismatched main-straight/start-finish road surfaces (e.g. `melbourne_1998`).

### 29 Nov 2026

- **Coincident same-normal face repair (flickering sign/billboard fix)**: Detects exact coincident same-normal triangles (`<= 2 mm` vertex match, `|dot| >= 0.99`) across non-physical rendered KN5 meshes — flipping unflipped back-face triangles (winding + vertex normals) on front/back sign clone pairs (e.g., the flickering 100 m brake boards on `melbourne_1998` where `obj6347.001` shared unflipped vertices with `obj6347`) and dropping exact same-material duplicate triangles.
- **CSP `[ANIMATED_...]` `MOVE_ALONG` staged actor hiding (`ext_config.ini`)**: Hides `NODE` / `NODES_FOLLOWING` meshes declared in active CSP `[ANIMATED_...]` blocks with `MOVE_ALONG` (such as trains, trams, and ships parked at a rest/origin pose in the `.kn5` that CSP moves along a spline at runtime, e.g., the train roofs poking through the road in front of the starting grid on `hw_hiroshima`), while leaving in-place animated props and path meshes untouched.
- **CSP `[SHADER_REPLACEMENT_...]` transparency & shader support (`ext_config.ini`)**: Honors unconditional CSP `[SHADER_REPLACEMENT_...]` rules (`SHADER = ksTree` / `ksPerPixelAT*` / `ksPerPixelAlpha`, `BLEND_MODE = ALPHA_TEST` / `ALPHA_BLEND` / `OPAQUE`, `IS_TRANSPARENT`, `CAST_SHADOWS`, and `PROP_... = ksAlphaRef`) plus `material:` tokens in `[MESH_ADJUSTMENT]` `MESHES =`, fixing opaque black-cardboard trees, signs, and decals on CSP tracks whose KN5 materials are left opaque (e.g., `hw_hiroshima`).
- **AIW single-cluster pit lane selection & `pitspots` cap**: Groups `AC_PIT_*` stalls into contiguous spatial clusters, selects the largest single pit area with smooth nearest-neighbour ordering, and caps `pitspots` to 60 — fixing GTR2 `SpecialFX::Init()` Runtime terminate crashes on free-roam AC tracks with 100+ pit dummies scattered across multiple parking lots (e.g., `hw_hiroshima`).
- **AIW `[GRID]`/`[TELEPORT]` fallback for tracks without `AC_START_*`**: Falls back to `AC_PIT_*`, `AC_HOTLAP_START_*`, or synthesized waypoint spots when an AC track defines no `AC_START_*` markers (e.g., point-to-point touge/drift stages), preventing GTR2 load crashes from empty `[GRID]`/`[TELEPORT]` sections.
- **GTR2 location folder name length cap**: Caps staged/installed `Locations/<dir>` folder names at 32 characters (using a deterministic hash suffix when longer) for both AC and rF1/SCE conversions so relative `.TRK`/`.AIW`/`Track.bmp` paths stay within GTR2's 80-byte path buffer.
- **KN5 `active=0` invisible mesh handling**: Honors each KN5 node's `active` flag (and inactive ancestor nodes) when deciding renderability, keeping invisible physics colliders (such as `1ROAD`/`1WALL` using `NULL.dds` or solid placeholder textures) collidable with `Render=False` instead of drawing visibly over the track.

### 28 Nov 2026

- **rFactor 1 shader, tangent, and JPG/PNG texture fixes (#1)**: Maps rF1 `*LERPT1*VERTEXALPHA` bump and diffuse shaders to valid stock GTR2 multiply shaders (`L2BUMPT0XT1`, `L*DIFFUSET0XT1*`) with exact stage counts and re-indexed bump UVs, fixes the rF1->GTR2 mesh tangent stream offset (`+0x1C`), and converts `.jpg`/`.jpeg`/`.png` textures packed inside rF1 `.mas` archives to DX9 `.dds` instead of replacing them with blank fallbacks.
- **CSP hidden mesh support (`ext_config.ini`)**: Honors unconditional CSP `[MESH_ADJUSTMENT]` rules with `IS_RENDERABLE = 0` / `IS_VISIBLE = 0` / `IS_ACTIVE = 0`, preventing invisible physics bump overlays and replaced 2D crowd placeholders (e.g., magenta surfaces/crowds on tracks like Sebring 60s) from rendering visibly in GTR2 while keeping physical collision intact.

### 27 Nov 2026

- **HAT crash fix for large AC tracks**: Strips zero-area degenerate faces, long needle slivers (`> 50 m` span, `< 10 m` wide), and oversized (`> 50 m`) or distant (`> 200 m` from AIW) off-road terrain HAT triangles, sets `HATTarget=False` on collision walls, and prevents AC meshes from overwriting `skyboxi.gmt` / pit gate GMTs.
- **Portable dist-local tool paths & rFactorTools bundling**: Removed all hardcoded local tool paths, made `dist` builds always resolve tools locally (with direct Python runs loading tools from `<script_path>/dist/`), and bundled `rFactorTools` (`masunpack.exe`, `rfactorcrypt.exe`, and runtime libraries) into `tools\rfactortools\` so rF1/SCE conversions work standalone.

### 26 Nov 2026

- **Stock Car Extreme (GSCE/SCE) track support**: Auto-detects SCE tracks, decrypts GMTs/textures, remaps Reiza shaders, recovers shared `ReizaCommon` textures, and fixes AIW/material compatibility.
- **rFactor 1 track support**: Auto-detects rF1 tracks and `.zip` archives, unpacks `.mas` archives, converts GMT v2.00 meshes to GTR2 GMT v2.10, and generates GTR2 scenes, AIW, and UI images.
- **Track brightness (`track_brightness`)**: brightening the track is toned down, applies twice less brightness than in the previous version, so default value `0.5` produces the same results as `0.25` in the previous version.

### Initial Release

- **AC-to-GTR2 pipeline**: Converts single-layout, multi-layout, and `.zip` Assetto Corsa tracks into GTR2 locations with menu/loading images.
- **Native GTR2 GMT v2.10 converter**: Converts rF2 GMT v2.52 exports directly into unencrypted GTR2 GMT v2.10 meshes and stock shaders.
- **Surface physics mapping**: Maps AC surfaces to GTR2 `specialfx.tec` prefixes and writes road/kerb grip values to `.gdb`.
- **Performance optimizations**: Added `track_shadows`, 250 m spatial mesh splitting, LOD culling, and tighter rearview clipping.
- **Config file (`ac2gtr2.ini`)**: Added `[track]` settings for texture scaling, road smoothing, mesh coarsening, unused GMT stripping, and shadows.
- **Upstream AC fixes**: Included MultiMap alpha/tint baking, DDS validation/re-encoding, skinned KN5 parsing, road smoothing, and 31-char instance name capping.
- **Track brightness (`track_brightness`)**: Added `[track] track_brightness` (`0.0`–`1.0`, default `0.5`) to brighten daytime AC track lighting, materials, and diffuse textures.

## Usage

### 1. Drag and Drop (Windows Explorer)

Drag and drop any of the following directly onto `ac2gtr2.exe`:

- **An AC track folder** (e.g. `targa_tas_21_s1_high_plains`)
  — if the track has multiple layouts (`models_*.ini`), the console will list
  them and prompt you to pick one.
- **Multiple AC track folders** at once — converts each track sequentially.
- **An AC track `.zip` archive** — extracts it into `work\_zips\` and converts it.
- **A batch `.txt` track list** — runs `convert_multiple_tracks` on the file.

When launched via drag-and-drop, the console window stays open after completion
so you can review the output.

### 2. Single Track CLI (`build_track`)

```bat
ac2gtr2.exe build_track "<path to AC track folder or zip>"
```

You can also pass the track path directly without `build_track`:

```bat
ac2gtr2.exe "<path to AC track folder or zip>" [--layout <name>]
```

Common options:

- `--layout <name>` — layout name for multi-layout tracks (the part after `models_` in `models_<name>.ini`).
- `--hour HH:MM` — session start time (default `12:00`).
- `--texture-scale <0..1>` — texture resolution scale per dimension (overrides `ac2gtr2.ini`; default `0.5`).
- `--texture-scale-min-size <px>` — minimum `max(width, height)` (inclusive) to scale textures (overrides `ac2gtr2.ini`; default `1024`, so `1024x1024`+ are scaled while `512x512` and smaller are kept unscaled). Also acts as a destination floor for scaled textures: `max(width, height)` is not reduced below the largest power-of-two size smaller than this threshold.
- `--road-smoothness <0..1>` — C2 triweight quadratic MLS Y-smoothing strength for physical road meshes (overrides `ac2gtr2.ini`; default `0.25`). Mapped uniformly to effective `road_smooth_sigma` in `[0m, 8m]` (`0.0` disables smoothing, `0.25 -> 2m` default, `1.0 -> 8m` max).
- `--mesh-coarsening <0..1>` — deterministic boundary-preserving Blender QEM mesh coarsening strength (overrides `ac2gtr2.ini`; default `0.0` disabled, `1.0` strongest safe reduction keeping major track geometry intact).
- `--strip-unused-gmt-data` / `--no-strip-unused-gmt-data` — strip unused collision `FaceData`/`NormalData` tables from `CollTarget=False` visual GMTs and drop dummy `UVTangents` on flat-normal/flat-spec cutouts (`L2BUMPSPECMAPT0` → `L2DIFFUSET0`) without altering geometry or road meshes (overrides `ac2gtr2.ini`; default enabled).
- `--track-shadows <compact|off|full>` — GTR2 track shadow casting mode (overrides `ac2gtr2.ini`; default `compact`: `ShadowReceiver=True` on road/ground only, `ShadowCaster=(Static, Solid, 32/64)` only on compact structures `<= 60 m` / `<= 8000` tris, `MaxShadowRange=(200.0)`; `off` disables track casters while keeping car shadows on the road; `full` enables opaque + foliage casters up to `150 m`). Applies to both AC and rF1 tracks.
- `--track-brightness <0..1>` — track brightness boost for AC tracks (overrides `ac2gtr2.ini`; `0.0` disabled, `0.5` default subtle daylight lift, `1.0` bright sunny look; night lighting stays dark).
- `--jobs <n>` — number of parallel Blender and texture conversion workers.
- `--skip-geometry` — reuse previously exported GMT meshes in `work\<track>\gmt\`.
- `--install "<dir>"` — override the automatic install destination (defaults to `out\` next to `ac2gtr2.exe`).

Run `ac2gtr2.exe build_track --help` for the full option list.

### 3. Batch Conversion CLI (`convert_multiple_tracks`)

Create a text file with one `<path to track>;<layout name>` entry per line
(`<layout name>` may be left empty; blank lines and `#` comments are ignored):

```text
C:\tracks\targa_tas_21_s1_high_plains;
C:\tracks\ks_nordschleife;nordschleife
C:\tracks\ks_nordschleife;endurance
```

Then run:

```bat
ac2gtr2.exe convert_multiple_tracks "<path to tracks.txt>"
```

Each entry is converted and installed automatically into `out\`. Any entry that
fails is logged and skipped so the remaining tracks still complete.

### 4. Diagnostic Commands

```bat
ac2gtr2.exe check_setup ["<path to AC track>"]
ac2gtr2.exe verify_install "out\<track>" "work\<track>"
```

## Directory Layout & Bundled Tools

All tool and data paths are resolved relative to `ac2gtr2.exe`:

| Path | Contents / Purpose |
| --- | --- |
| `ac2gtr2.exe` | Single executable bundling **Python 3.10**, **NumPy**, and the AC-to-GTR2 converter scripts (`build_track`, `convert_multiple_tracks`, `check_setup`, `verify_install`, and all conversion stages). |
| `ac2gtr2.ini` | Configuration file read from the same folder as `ac2gtr2.exe` (`[track]` `texture_scale`, `texture_scale_min_size`, `road_smoothness`, `mesh_coarsening`, `strip_unused_gmt_data`, `track_shadows`, `track_brightness`). |
| `tools\blender\` | Portable **Blender 3.6 LTS** (`blender.exe`) with the **rFactor 2 GMT Exporter add-on (`io_rf2_gmt_release`)** pre-installed under `3.6\scripts\addons\io_rf2_gmt_release\`. |
| `tools\blender_scripts\` | Plain Python scripts executed inside Blender's own interpreter (`blender_stage.py`, `kn5.py`, `backdrop.py`, `mesh_coarsen.py`). |
| `tools\texconv\texconv.exe` | **Microsoft DirectXTex `texconv.exe`** for DX9 power-of-two DDS conversion, mipmap generation, multilayer material baking, and menu/loading image composition. |
| `tools\rfactortools\` | **rFactorTools** (`masunpack.exe`, `rfactorcrypt.exe`, and runtime libraries) for unpacking rFactor 1 / Stock Car Extreme `.mas` archives and decrypting Stock Car Extreme assets. |
| `data\ac\system\data\surfaces.ini` | Default Assetto Corsa surface physics definitions. |
| `data\gtr2\GameData\Locations\specialfx.tec` | GTR2 terrain/surface feedback reference file. |
| `out\` | Ready-to-install GTR2 track folders produced by conversions. |
| `work\` | Intermediate working files (extracted textures, baked layers, raw GMTs, AIW/CAM, extracted zips). |

## Licenses & Third-Party Notices

This standalone bundle includes third-party tools and runtime libraries, each
governed by its own license:

| Component | Location | License & Source |
| --- | --- | --- |
| **Python 3.10** | `ac2gtr2.exe` | **PSF License Version 2** — Python Software Foundation (https://docs.python.org/3/license.html) |
| **NumPy** | `ac2gtr2.exe` | **BSD 3-Clause License** — NumPy Developers (https://numpy.org/doc/stable/license.html) |
| **PyInstaller Bootloader** | `ac2gtr2.exe` | **GNU GPL v2 or later with Bootloader Exception** (https://pyinstaller.org/en/stable/license.html) |
| **Blender 3.6 LTS** | `tools\blender\` | **GNU GPL v2 or later** (with GPL-3.0-compatible third-party libraries). Full license texts are included in `tools\blender\copyright.txt` and `tools\blender\license\`. Source: https://www.blender.org/ |
| **rFactor 2 GMT Exporter (`io_rf2_gmt_release` v24.3.9)** | `tools\blender\3.6\scripts\addons\io_rf2_gmt_release\` | Authored by **rFactor2 IO Group** (distributed via the Studio-397 community forum: https://forum.studio-397.com/index.php?threads/blender-rfactor2-export-scripts.74821/). Shipped without a separate license file; check the author's terms before redistributing. |
| **DirectXTex `texconv.exe`** | `tools\texconv\texconv.exe` | **MIT License** — Microsoft Corporation (https://github.com/microsoft/DirectXTex/blob/main/LICENSE). |
| **rFactorTools** (`masunpack`, `rfactorcrypt`) | `tools\rfactortools\` | **GNU GPL v3** — Ingo Ruhnke (https://github.com/Grumbel/rfactortools). Full license text included in `tools\rfactortools\COPYING.txt`. |

This converter is based on `ac-to-ams1` and https://github.com/Mewzapchu/ac-to-rf2.

## Included Game Files (Assetto Corsa & GTR2)

To allow standalone conversion on a Windows machine where Assetto Corsa and
GTR2 are not installed, the `data\` directory contains two small reference files
copied from local game installations:

- **Assetto Corsa** (© Kunos Simulazioni):
  - `data\ac\system\data\surfaces.ini` — default AC surface physics table.
- **GTR2** (© SimBin Studios):
  - `data\gtr2\GameData\Locations\specialfx.tec` — GTR2 terrain/surface feedback reference.

## Notes

- Converted tracks contain the original track's models and textures; do not
  redistribute converted content without permission from the original authors.
