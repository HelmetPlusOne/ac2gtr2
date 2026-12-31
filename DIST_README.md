# Assetto Corsa to GTR 2 - Standalone Track Converter

Standalone Windows distribution for converting Assetto Corsa (AC), tracks into GTR 2 locations. No pre-installed Python, Blender, Assetto Corsa, GTR 2, or rFactor 2 is required. Drag and drop an AC, track folder (or `.zip` archive) onto `ac2gtr2.exe`.

Conversion examples: https://www.youtube.com/playlist?list=PLNnNkjFdk7jE

Converted tracks are automatically installed into the `out\` folder next to `ac2gtr2.exe`. To play a converted track in GTR 2, copy `out\<track>\` into `<GTR2>\GameData\Locations\`.

Additionally the tracks from rFactor 1 and Stock Car Extreme are also supported as an input - these tracks are only re-packaged with minimal changes (no Blender run) and conversion options are not supported for them.

## Changelog

### 31 Dec 2026

- **Missing car shadows on visual-only road surfaces (`ShadowReceiver` prioritization fix)**: Fixed `is_shadow_receiver()` and `apply_shadow_receiver_budget()` in `finalize_track.py` so upright roadside objects with `track_surface=True` (walls, fences, adverts, poles, barns) are excluded from shadow receivers, small flat road/cobble patches and raised kerbs are included, and actual drivable road/pit/cobble/kerb visual chunks are prioritized via `under_rubber`, paved material tokens, and vertex-level proximity to main + pit AIW waypoints ahead of huge overlapping grass/terrain tiles (keeping up to `600` verified core on-road chunks on long unsplit circuits). Fixes tracks with separate invisible physics roads (`2road*`) and visual tarmac chunks (`Vroad*`, e.g. Feldberg in `full` / `baked_and_cars` modes) losing car shadows and road `FaceData` to off-track terrain and props.

### 25 Dec 2026

- **GTR2 hard caps for AIW pit/grid spots & `.trk` instance counts (fixes exit/reload crashes on heavy tracks like Sebring 66)**:
  - Lowered `MAX_PIT_SPOTS` from `60` to **`52`** (`TeamIndex` `0..51`) and added `MAX_GRID_SPOTS = 104` (`GridIndex` `0..103`) in `make_aiw.py`, `rf1_track.py` (`sanitize_rf1_aiw`), and `finalize_track.py` (enforced even with `--skip-geometry`), matching `GTR2.exe`'s exact AIW array bounds so tracks with `> 52` pit stalls no longer corrupt heap memory in `pitcrew.cpp` on exit or abort inside `SpecialFX::Init()`.
  - Added lossless 250 m spatial-material merging for static visual-only scenery meshes in `mesh_coarsen.py` / `blender_stage.py` on high-instance tracks (`>= 2,500` estimated chunks or `>= 1,800` active meshes), slashing both GMT file count and `.trk` instance count with zero geometry loss.
  - Added an unconditional `.trk` instance hard cap (`MAX_TRK_INSTANCES = 3800`, keeping headroom below GTR2's `4096` limit) via `apply_instance_budget()` in `finalize_track.py` (losslessly grouping excess static visual-only GMTs into shared multi-`MeshFile` instances while protecting physical, timing, and shadow instances), sorted physical (`HATTarget`/`CollTarget`) instances first in `.trk`, and added AIW/instance cap checks to `verify_install.py`.
- **Architectural Z-fighting fix (`D16` backing-wall clipping)**: Added exact 2D backing-face clipping (`clip_occluded_backing_faces` in `mesh_coarsen.py`, invoked in `blender_stage.py`) for opaque upright structures. Removes hidden backing-wall geometry behind shallow sealed 3D protrusions (`2`–`45 mm`, e.g. concrete pillars/pilasters/trim that fall below GTR2's 16-bit depth-buffer precision at ~30–40 m, such as the flickering columns on Fonteny's pit building) and resolves coplanar intra-mesh duplicate faces with exact barycentric UV/normal interpolation while leaving floating unsealed signs untouched.
- **Non-CSP `ksPerPixelAT` grass-card classification**: Classify upright alpha-tested grass cards without CSP `csp_ksDiffuse` overrides (e.g. `grass01` / `grass03.dds` on Fonteny) as grass cards in both `bake_layers.py` and `blender_stage.py`, so `[track] grass_albedo`, `grass_brightness`, and `GRASS_CARD_DIM` apply consistently instead of leaving them un-dimmed under generic `cutout_albedo`.

### 13 Dec 2026

- **Default grass-card albedo cap (`grass_albedo=64`)**: Changed `[track] grass_albedo` and `--grass-albedo` default from `0` (disabled) to `64` (set `0` to disable).

- **Raised default grass-card brightness**: Changed `[track] grass_brightness` and `--grass-brightness` default from `0.8` to `1.0`; customize with `grass_brightness` or use the independent `grass_albedo` cap.
- **Grass-card albedo cap (`grass_albedo`)**: Added `[track] grass_albedo` (default `0`, disabled; CLI `--grass-albedo`) to cap grass-card texture albedo before applying `grass_brightness`, independently of tree/bush albedo settings.
- **Configurable grass-card height (`grass_card_max_height`)**: Added `[track] grass_card_max_height` (default `1.0` m; CLI `--grass-card-max-height`) to control the height threshold for classifying alpha-tested/`ksGrass` foliage as grass cards, so taller low bushes can use `grass_brightness` without changing tree brightness settings.
- **Far/backdrop tree layers follow `tree_albedo` / `tree_brightness`**: `ksTree` foliage that the exporter flags as backdrop (e.g. LA Canyons' far pine layer `bo_tree_far` and `bo_palms`) is no longer excluded from tree detection, so `[track] tree_albedo` and `tree_brightness` now darken it like the other trees. Non-`ksTree` backdrops (painted horizons) stay untouched.
- **Select split output parts**: Added `[track] track_split_output_parts=all` (plus `--track-split-output-parts`) to produce only a part number or inclusive range such as `2` or `2-5`.

### 10 Dec 2026

- **GTR2 `.Vcr` replay → `.AIW` generation (drag-and-drop & CLI)**: Added `vcr_aiw.py` support for dragging and dropping GTR2 `.Vcr` replay files directly onto `ac2gtr2.exe` (or running `ac2gtr2.exe vcr_aiw <replay.Vcr>`). Parses gzipped/raw GTR2 `.Vcr` streams, auto-locates the referenced `.TRK` track folder and loads its `.GMT`/`.GTR` road and wall geometry (classified by GTR2 `specialfx.tec` material prefixes, independent of any existing `.AIW`), prints a VCR summary (track, duration, cars, detected laps), averages complete laps into a smooth trajectory, synthesizes up to `36` road/wall-checked starting grid spots (with a CLI warning if fewer fit), writes `<replay_name>.AIW` next to the `.Vcr`, and prints installation instructions.
- **Lowered default `grass_brightness` & `ground_albedo`**: Changed `[track] grass_brightness` (and `--grass-brightness`) default from `1.0` to `0.8`, and lowered `[track] ground_albedo` (and `--ground-albedo`) default from `140` to `130` for more natural flat ground, road lines, and green two-stage lawn brightness in GTR2.
- **Native-pace AIW racing lines, AC track borders & narrow-stage hairpin safety**: Reads Assetto Corsa `fast_lane.ai` extra `sideLeft`/`sideRight` track-boundary data (validated and clamped against 3D wall raycasts) to build smooth road centerlines without pit-entry widening swerves, preserve AC's racing line in `wp_dlat` across open kerbs (tolerant of racing kerbs during collision-edge probing) and start straights, and fix minimum-curvature solver regularization (`w_smooth`) for mesh-only fallbacks. Also generates corner-shifted wet lines, groove alpha (`wp_galpha`), scaled `GrooveWidth`/`GrooveWidthWet`, `AIDraftStickiness`, curvature-based `[Waypoint] times`, direct branch-1 pit-box links (`WP_PTRS[2]`), and zero-runoff hairpin braking (`wp_event`) in `aiw_narrow_mode` for tight rally stages.
- **Track slicing for open & closed tracks (`track_split_distance_km=auto`, `track_split_crop_distance_m=400`)**: Added `[track] track_split_distance_km` (default `auto`; `0` disables splitting; or a distance in km `>= 0.25`; CLI `--track-split-distance-km` / `--track-split-distance` / `--split-distance` / `--slice-length`, plus `--slices <N>` for an explicit part count) and `[track] track_split_crop_distance_m` (default `400` m, minimum `50` m; CLI `--track-split-crop-distance-m` / `--slice-radius`) in `ac2gtr2.ini` to slice long or heavy AC tracks — both open point-to-point stages and closed circuits — into consecutive point-to-point routes packaged as separate layouts inside a single GTR2 venue folder (`gmt_p1/`, `gmt_p2/`, …, shared `maps/`). In `auto` mode, inspects active mesh size on open point-to-point tracks and automatically splits oversized stages into the fewest parts sized to fit safely inside 32-bit GTR2 process memory while leaving normal-sized stages whole; on closed circuits, `auto` behaves like `0` (keeping the full circuit unsplit unless an explicit split distance in km or `--slices` is specified). When splitting closed circuits explicitly, wraps corridor/braking runoff cleanly across the start/finish seam and preserves the circuit's native grid and pit lane on Part 1 while snapping interior cut points to straight stretches and synthesizing on-road grids/pits for subsequent parts.
- **Open-stage 1-lap finish line, AI braking runoff & end barrier**: Places `xfinish` at the stage finish line (snapping to native `AC_AB_FINISH_L`/`R` markers on the final/full stage, and painting a road-only checkered finish strip on non-last slices), divides `[grid, finish]` into 3 equal timing sectors with stage-accurate AIW `times` and `.gdb` `RaceLaps = 1` / `RaceTime = 1` / `RaceTimeScaled = 1` (so a 100% distance, 1-lap race finishes cleanly with a recorded finish time upon crossing the line), ramps AI speed smoothly down to a stop over ~120 m of paved runoff after the finish line, and places a stock-GTR2 white-red tyre barrier + invisible undrivable wall across the road before the end of the mesh.

### 9 Dec 2026

- **Grass card brightness & green two-stage lawn albedo matching (`grass_brightness`)**: Only applies `GRASS_CARD_DIM` (`0.25x`) in `blender_stage.py` when the track actually has CSP `grass_fx` green ground dimmed by `GRASS_GROUND_DIM` (`0.30x`), preventing dark grass cards from sitting on undimmed lawns (e.g. `ks_silverstone1967`). Added `[track] grass_brightness` (`0.1`–`3.0`, default `1.0`, CLI `--grass-brightness`) to tune grass-card cutout textures independently, and extended `ground_albedo` in `bake_layers.py` to cap overly bright green two-stage lawns not already dimmed by `grass_fx`.

- **Removed `strip_unused_gmt_data` option**: Removed `[track] strip_unused_gmt_data` and `--strip-unused-gmt-data`; GMT `FaceData`/`NormalData` stripping is now inferred directly from `track_shadows`.
- **Split `track_shadows=baked` and `baked_and_cars`**: Renamed the previous `baked` mode (baked track shadows + live car shadows on the road + dynamic bridge shadows) to `baked_and_cars`. Updated default `track_shadows=baked` to disable car shadows on the road (`ShadowReceiver=False`, stripped road `FaceData`/`NormalData`) while keeping dynamic bridge/gantry shadows on cars (`ShadowCaster=(Dynamic, Solid, 64, 64)`) and baking static bridge/gantry shadows into the road surface.
- **Near-track building dynamic shadows on cars (`track_shadows=baked`)**: Expanded live `Dynamic, Solid` shadow casters in `track_shadows=baked` (capped at `<= 50`, safely below gMotor 2.0's limit) to include near-track opaque buildings and structures (pit buildings, grandstands, towers, tall walls) in addition to overhead bridges/gantries, while always prioritizing bridges/gantries first and keeping baked static tarmac shadows intact.
- **Full-resolution default `texture_scale`**: Changed `[track] texture_scale` (and `--texture-scale`) default from `0.5` to `1.0` so textures keep full resolution by default.
- **Selective, budgeted baked-shadow mesh subdivision**: Updated adaptive shadow-bake subdivision in `shadow_bake.py` to enforce per-mesh GTR2 safety caps (`<= 30,000` verts, `<= 20,000` tris) and a track-wide vertex budget (`<= 600,000` added verts), prioritizing upward-facing drivable road/kerb surfaces (`2.5 m`) ahead of near-track off-track ground within `40 m` of the AIW corridor (crack-free selective `5.0 m` triangle subdivision inside caster footprints) while skipping vertical structures, alpha-tested cutouts, backdrops, and unshadowed meshes so huge tracks stay within GTR2's 32-bit memory limits.

### 8 Dec 2026

- **`track_shadows=baked` as default & mode cleanup**: Set `[track] track_shadows=baked` as the default mode alongside `off` and `full`, removing `compact`, `compact_trees`, and `compact_baked`.
- **Overhead bridge live shadows on cars**: In `baked` mode, detects large overhead bridges/gantries overhanging the track surface (`<= 30`) and emits `ShadowCaster=(Dynamic, Solid, 64, 64)` so cars darken cleanly under bridges (skipping them from static baking to avoid double-darkening the tarmac).
- **Baked shadow sun alignment & guardrail/wall double-darkening fix**: Fixed GTR2 left-handed sun direction in `shadow_bake.py` so baked shadows align with GTR2's real-time directional lighting, and gated baked occlusion on back-facing solid surfaces so sun-away guardrails and walls are not double-darkened by tree shadows.
- **Preserved `FaceData`/`NormalData` for live shadows**: Keeps CPU `FaceData`/`NormalData` on `ShadowReceiver=True` road/ground GMTs (rebuilding them after adaptive visual road subdivision) and on live `ShadowCaster` GMTs when `strip_unused_gmt_data=true`, ensuring live car and bridge shadows project reliably.
- **Legacy `A8L8`/`L8`/`L16` DDS texture fix**: Added `-xlum` to `texconv.exe` in `fix_textures.py` so legacy D3D9 luminance-alpha DDS textures (e.g. `ks_monza`'s `bridge_shadow1.dds`) expand cleanly to RGBA instead of turning opaque green/red.
- **Updated default albedo settings**: Set `tree_albedo` default to `32`, and lowered `surface_albedo` (`180`), `cutout_albedo` (`165`), and `ground_albedo` (`140`).

### 7 Dec 2026

- **Baked static shadows (`baked`, `compact_baked`), `compact_trees`, `track_time`, Spa-Francorchamps latitude & tightened `ShadowReceiver`/`ShadowCaster` caps**:
  - Added `[track] track_shadows=baked`, `compact_baked`, and `compact_trees` (alongside default `compact`, `off`, `full`). `baked` bakes soft-penumbra static shadows (with exact alpha-tested foliage transparency and crack-free adaptive subdivision on coarse visual roads) from **all** shadow-casting track objects (trees, grass, grandstands, pit buildings, bridges, walls, props) directly into GTR2 GMT vertex colors (`TVertex.dcolor`), emitting `0` static `ShadowCaster`s so 100% of gMotor 2.0's shadow pool stays free for live car shadows at maximum FPS. `compact_baked` keeps live `compact` `Solid` casters (`<= 50`) on trackside structures and bakes detected `ksTree`/`ksGrass`/tree/bush/grass foliage shadows into vertex colors.
  - Added `[track] track_time` (`HH:MM`, default `08:00`, also `--track-time` / `--hour`) and updated `.gdb` `Latitude` to **`50.44` (the real latitude of Circuit de Spa-Francorchamps, 50.44° N)** on `July 1`. `track_time` sets all session start times in `.gdb` and drives the exact solar elevation/azimuth (`~36.5°` at `08:00`) for baked shadows so they align with live car shadows.
  - Tightened `ShadowReceiver=True` strictly to road/ground surfaces (removing the overly broad `upward >= 0.5` fallback that marked trackside poles/barriers/props) with an AIW-prioritized cap (`<= 220`, matching stock GTR2 limits), and enforced AIW-prioritized `ShadowCaster` caps (`<= 50` in `compact_baked`, `<= 80` in `compact`/`compact_trees`, `<= 100` in `full`) to prevent gMotor 2.0 shadow buffer overflows.
- **Grouped per-line CLI config printout, effective INI export & GTR2 albedo defaults**: Prints each applied setting on its own line grouped by source (`(from CLI)`, `(from INI)`, `(defaults)`) with `(default)` markers, copies the effective `ac2gtr2.ini` into each converted track folder (`out\<track>\ac2gtr2.ini`), and sets GTR2 mid-range albedo defaults (`surface_albedo=185`, `cutout_albedo=170`, `ground_albedo=145`).
- **Tree & bush foliage brightness (`tree_brightness`, `tree_albedo`)**: Added `[track] tree_brightness` (`0.1`–`3.0`, default `1.0` disabled) and `tree_albedo` (`0`–`255`, default `0` disabled) in `ac2gtr2.ini` and CLI to adjust detected `ksTree` and cutout/`ksGrass` tree/bush textures without affecting default output, grass cards, fences, or crowds.
- **Tarmac road surface brightening (`road_brightness`, `preserve_road_brightness`, `road_albedo`)**: Added `[track] road_brightness` (`0.1`–`10.0`, default `1.0` disabled), `preserve_road_brightness` (`true` default; bakes excess AC road `ksDiffuse`/`ksAmbient` lift above `1.0` into two-stage road `_base.dds` instead of clamping), and `road_albedo` (`0`–`255`, default `0` disabled) in `ac2gtr2.ini` and CLI.

### 6 Dec 2026

- **Configurable texture albedo caps (`surface_albedo`, `cutout_albedo`, `ground_albedo`)**: Added `[track]` `surface_albedo`, `cutout_albedo`, and `ground_albedo` (`1`–`255`, default `115`) in `ac2gtr2.ini` and CLI, passing values unmodified to baking and material capping while keeping default output unchanged.
- **Optional `.trk` static directional light (`trk_direct_light`)**: Added `[track] trk_direct_light` (`0`–`255`, default `0` disabled) in `ac2gtr2.ini` and CLI; values `1`–`255` emit `Light=FDirect01` with unmodified `Color=(n, n, n)` in the generated `.trk` file.
- **Full-range track brightness (`track_brightness`)**: Removed the `0.5x` internal cap on `track_brightness` so `1.0` reaches full brightness (`DayAmbientColour=255`, GMT material `Diffuse`/`Ambient=1.0`, full texture lift), and changed the default in `ac2gtr2.ini` from `0.5` to `0.25` so default output stays unchanged.
- **Tolerant INI & camera float parsing + unmatched road floor fallback**: Strips stray non-key divider lines (e.g. `-----` in `Cameras.ini`), parses C-style leading float prefixes and skips malformed camera entries in `make_cam.py` (e.g. `-10.5DZ104` on `primo_karting`), and falls back to unmatched physical non-wall meshes (e.g. `1FLOOR0`) as paved road in `make_aiw.py` when no mesh matches a paved `surfaces.ini` key (e.g. `lutech_karting`).
- **WebP & TIFF embedded texture support**: Maps embedded `.webp` and `.tif`/`.tiff` AC textures to `.dds` and detects their headers in `fix_textures.py` so `texconv.exe` converts them to mipmapped DX9 `.dds` instead of leaving raw `.webp` files in `maps\` (e.g. `dor.webp` on `Racehall Copenhagen`).
- **Wall-clamped indoor road AIW centering**: Clamps `probe_road_edge` to `wall_probe` during narrowness detection and centerline projection, and guards centerline shifts and Taubin smoothing against crossing barrier walls — fixing collapsed laps, bogus wide `LaneSpacing`, and AI crashing into barriers on indoor kart tracks whose floor spans underneath tire walls (e.g. `TeamsportKartingLiverpool`).
- **Uniform-alpha road specular map fix**: Preserves uniform non-zero `txDiffuse` alpha on specular and sibling `under_rubber` road strips as compact `4x4` `*_spec.dds` maps instead of falling back to black `_flat_spec.dds`, fixing dark matte tarmac stripes on finish and pit-exit road sections (e.g. `melbourne_1998`).
- **Wall-aware off-track pit bays & grid order**: Detects wall-accessible off-track pit bays when `AC_PIT_*` sit on the starting straight (never jumping pit lanes across barrier walls) and reverses backwards-numbered `AC_START_*` grids (e.g. `nowon_jump_indoor_kart`).
- **Non-ASCII mesh/GMT filename fix**: Restricted Blender GMT sanitization and staged GMT/venue/instance names to pure ASCII, preventing mangled or non-ASCII `.gmt` filenames from accented AC node names (e.g. `señal` in `grand_valley_speedway_LL`).
- **Narrow-track AIW mode & multi-level pit/gate fixes (`aiw_narrow_mode`)**: Added `[track] aiw_narrow_mode` (`auto`/`on`/`off`) for tight kart/rally tracks (finer spacing, center-biased line, scaled `LaneSpacing`/launch hold); uses AC `pit_lane.ai` with 3D height-aware pit matching and clamps `xpitin`/`xpitout`/`xsector` width and height against adjacent lanes and overhead decks.
- **CSP `[Material_PBR]` & `extension/` stub textures**: Parses `[Material_PBR]` (`TextureAlbedo`/`TextureNormal`/`TextureSpecular`) and shorthand `RESOURCE_n = txSlot, file` bindings in `ext_config.ini`, replacing tiny embedded KN5 placeholder stubs (e.g. 4×4 grey DDS on `rsr_scotkart_remaster`) in-place from `extension/`.

### 4 Dec 2026

- **Optional road/kerb procedural bump disable (`use_default_road_bump_amp`)**: Added `[track] use_default_road_bump_amp` (`true` default) in `ac2gtr2.ini` and CLI; setting it to `false` writes `RoadBumpAmp = 0.000` and `RumbleBumpAmp = 0.000` into `.gdb` for smoother roads.
- **AIW path, corridor, start-grid & pitlane rewrite**: Rewrote AIW generation with right-hand `wp_perp`/camber, strict corridors, C2 minimum-curvature racing lines, narrow-corner braking, launch centering, side-road spike filtering, 3D wall raycasting, duplicate `surfaces.ini` handling, scaled `FuelUse`, and clean staggered pit lanes.
- **Double-sided foliage/billboard mesh fix**: Clones shared vertices on opposite-winding duplicate faces before Blender import so double-sided `ksTree`/grass cards keep both sides instead of back-face culling diagonally (e.g. `90sgdsp_imosenotaki`).
- **Stacked road overlay & moss/puddle fixes**: Merges stacked flat alpha-blended road overlays per 250 m tile with staggered lifts to stop Z-fighting, bakes `ksPerPixelAlpha` scalars, hides alpha-0 grooves, blends flat moss gradients, maps `CURB` to `rmbl`, and sets default `road_smoothness` to `0.25`.
- **Blinking white road lines fix**: Promotes hard-edged painted ground decals (e.g. `ks_nordschleife` `whiteline`) to alpha-test (`ColorKey`) so they render cleanly beneath blended rubber and receive shadows, with natural weathered paint albedo capping.
- **Two-stage detail alpha fix (solid guardrails)**: Strips non-opaque alpha from two-stage `txDetail` maps on alpha-tested/blended materials so `T0xT1` modulation cannot punch detail-shaped holes (e.g. `ks_nordschleife` guardrails), and applies alpha-ref remapping to the base map.

### 30 Nov 2026

- **Timing gates & lap counter fix (`xfinish` / `xsector1` / `xsector2`)**: Fixed mirrored X placement and replaced flat strips with vertical double-sided walls aligned to AIW sector waypoints, widening `xfinish` across pit lanes so pit-through laps register.
- **AC pit & garage spawns for Practice/Qualifying**: Spawns Practice/Qualifying in AC's `AC_PIT_*` stalls, deduplicates coincident markers, auto-detects parallel vs. angled pit lanes with lead-in/out gates, interleaves 1/2-car team garages, and sets `LeftHandedPits` from lane direction.
- **Oversized physical HAT triangle subdivision**: Subdivides coarse physical non-barrier ground triangles (`40–500 m` edges) before export so large grass/gravel runoff quads stay solid in GTR2's HAT instead of turning into invisible holes (e.g. `melbourne_1998` Turn 1).
- **CSP multilayer resources & unified road surfaces**: Applies `RESOURCE_*` texture bindings and multilayer `PROP_*` overrides from `ext_config.ini`, propagates `under_rubber` across sibling road materials, and fixes mismatched short road strips (e.g. `melbourne_1998`).

### 29 Nov 2026

- **Coincident same-normal face repair**: Flips unflipped back-face triangles on coincident sign clone pairs (fixing flickering brake boards on `melbourne_1998`) and drops exact same-material duplicate triangles.
- **CSP `[ANIMATED_...]` `MOVE_ALONG` actor hiding**: Hides meshes moved along splines at runtime by CSP (such as resting trains, trams, and ships on `hw_hiroshima`) while keeping in-place animated props intact.
- **CSP `[SHADER_REPLACEMENT_...]` transparency support**: Honors unconditional CSP shader/blend/alpha-ref overrides and `material:` mesh-adjustment rules in `ext_config.ini`, fixing opaque black-cardboard trees and signs (e.g. `hw_hiroshima`).
- **AIW single-cluster pit lane & `pitspots` cap**: Groups `AC_PIT_*` stalls into contiguous clusters, picks the largest pit area, and caps `pitspots` at 60 — fixing `SpecialFX::Init()` crashes on free-roam tracks with 100+ scattered pits (e.g. `hw_hiroshima`).
- **AIW `[GRID]`/`[TELEPORT]` fallback**: Falls back to `AC_PIT_*`, `AC_HOTLAP_START_*`, or synthesized waypoint spots when an AC track omits `AC_START_*` markers, preventing load crashes on point-to-point stages.
- **GTR2 location folder name length cap**: Caps staged/installed `Locations/<dir>` folder names at 32 characters (with a hash suffix when longer) for AC and rF1/SCE tracks so relative paths stay within GTR2's 80-byte buffer.
- **KN5 `active=0` invisible mesh handling**: Honors KN5 node `active` flags so inactive physics colliders (`1ROAD`/`1WALL` with placeholder textures) remain collidable with `Render=False` instead of drawing visibly.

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
- `--track-time HH:MM` / `--hour HH:MM` — default session start time in 24-hour format (overrides `ac2gtr2.ini`; default `08:00`). Written to every session start in `.gdb` on `July 1` at the real latitude of Circuit de Spa-Francorchamps (`50.44° N`), and drives the effective solar angle for baked shadows in `track_shadows=baked` and `track_shadows=baked_and_cars`.
- `--texture-scale <0..1>` — texture resolution scale per dimension (overrides `ac2gtr2.ini`; default `1.0`).
- `--texture-scale-min-size <px>` — minimum `max(width, height)` (inclusive) to scale textures (overrides `ac2gtr2.ini`; default `1024`, so `1024x1024`+ are scaled while `512x512` and smaller are kept unscaled). Also acts as a destination floor for scaled textures: `max(width, height)` is not reduced below the largest power-of-two size smaller than this threshold.
- `--road-smoothness <0..1>` — C2 triweight quadratic MLS Y-smoothing strength for physical road meshes (overrides `ac2gtr2.ini`; default `0.25`). Mapped uniformly to effective `road_smooth_sigma` in `[0m, 8m]` (`0.0` disables smoothing, `0.25 -> 2m` default, `1.0 -> 8m` max).
- `--use-default-road-bump-amp` / `--no-use-default-road-bump-amp` — keep GTR2's default `RoadBumpAmp` and `RumbleBumpAmp` from `specialfx.tec` (`true`, default), or write `RoadBumpAmp = 0.000` and `RumbleBumpAmp = 0.000` into the converted track `.gdb` file (`false`) for a smoother surface (overrides `ac2gtr2.ini`).
- `--mesh-coarsening <0..1>` — deterministic boundary-preserving Blender QEM mesh coarsening strength (overrides `ac2gtr2.ini`; default `0.0` disabled, `1.0` strongest safe reduction keeping major track geometry intact).
- `--track-shadows <baked|baked_and_cars|off|full>` — GTR2 track shadow mode (overrides `ac2gtr2.ini`; default `baked`: bakes static shadows from all trackside objects including bridges into vertex colors using `track_time` on `July 1` at Spa-Francorchamps latitude `50.44° N`, adds live `Dynamic, Solid` 64×64 casters on large overhead bridges/gantries capped at `<= 30` so cars darken underneath, disables car shadows on the road (`ShadowReceiver=False`), and strips unused `FaceData`/`NormalData` from visual-only road/scenery GMTs; `baked_and_cars`: same baked shadows plus live car shadows on road/ground (`ShadowReceiver=True` capped at `<= 220` with road `FaceData`/`NormalData` preserved; bridges cast live dynamic shadows only to avoid double-darkening the tarmac); `off`: no track casters and strips non-collidable `FaceData`/`NormalData`; `full`: live opaque + foliage casters up to `150 m` capped at `<= 100` with shadow receiver/caster `FaceData`/`NormalData` preserved). Applies to both AC and rF1 tracks (rF1 keeps compact `Static, Solid` casters `<= 60 m` / `<= 8000` tris in `baked` / `baked_and_cars` modes).
- `--track-brightness <0..1>` — track brightness boost for AC tracks (overrides `ac2gtr2.ini`; `0.0` disabled, `0.25` default subtle daylight lift, `0.5` bright sunny look, `1.0` maximum brightness; night lighting stays dark).
- `--trk-direct-light <0..255>` — optional static `Light=FDirect01` directional light in `.trk` with unmodified `Color=(n, n, n)` (overrides `ac2gtr2.ini`; `0` default disabled).
- `--surface-albedo` / `--cutout-albedo` / `--ground-albedo <1..255>` — max sRGB albedo caps passed unmodified for upright opaque surfaces (default `180`), alpha-tested cutouts (default `165`), and flat track surfaces/lines/lawns (default `130`); overrides `ac2gtr2.ini`, `255` disables capping.
- `--track-split-distance-km <auto|0|km>` (aliases `--track-split-distance`, `--split-distance`, `--slice-length`) — target split distance in km, `auto` (default: checks mesh size on open point-to-point tracks and automatically splits oversized stages into memory-safe parts for 32-bit GTR2; closed circuits behave like `0` and require an explicit km value or `--slices` to split), or `0` (disabled = full track); overrides `ac2gtr2.ini` `[track] track_split_distance_km`.
- `--track-split-crop-distance-m <m>` (alias `--slice-radius`) — lateral scenery cropping distance in metres around each slice corridor when a track is split (default `400`, minimum `50`); overrides `ac2gtr2.ini` `[track] track_split_crop_distance_m`.
- `--track-split-output-parts <all|number|range>` — select split parts for stages 4-7: `all` produces every part, `2` produces only part 2, and `2-5` produces parts 2 through 5; overrides `ac2gtr2.ini` `[track] track_split_output_parts`.
- `--slices <n>` — explicitly slice an AC track (open stage or closed circuit) into `n` consecutive point-to-point stages inside one GTR2 venue folder.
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
| `ac2gtr2.ini` | Configuration file read from the same folder as `ac2gtr2.exe` (`[track]` `texture_scale`, `texture_scale_min_size`, `road_smoothness`, `use_default_road_bump_amp`, `mesh_coarsening`, `track_shadows`, `track_brightness`, `trk_direct_light`, `surface_albedo`, `cutout_albedo`, `ground_albedo`, `aiw_narrow_mode`, `track_split_distance_km`, `track_split_crop_distance_m`, `track_split_output_parts`). |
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

## Warning

**Converted tracks are derivative works containing copyrighted assets from the original track, and conversion grants no license or distribution rights. They are strictly for personal, non-commercial use; do not upload, share, or redistribute converted content without explicit permission from the original copyright holders (unless expressly permitted by the source track's license).**
