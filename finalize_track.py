"""Assemble a GTR2 track from the converted parts.

GTR2 uses unencrypted GMT v2.10 and DDS files inside a location folder:

  Locations/<venue>/
      <layout>.trk  .gdb  .AIW  .cam  .grd
      <layout[:4]>_LOD.jpg  <layout[:4]>_LOD_2.jpg
      <layout[:3]>Thmb.tga  <layout>Track.bmp
      gmt/*.gmt
      maps/*.dds

The scene (.trk) file is rebuilt from the GMT files that were actually exported
rather than from the pre-export plan.
"""
import os
import json
import shutil
import argparse
import hashlib
import re
import struct
import subprocess
import tempfile
import zlib

TRK_HEADER = """CUBEASF
// {venue}, converted from Assetto Corsa

SearchPath=GAMEDATA\\LOCATIONS\\{venue_dir}
SearchPath=GAMEDATA\\LOCATIONS\\{venue_dir}\\{gmt_subdir}
SearchPath=GAMEDATA\\LOCATIONS\\{venue_dir}\\maps
SearchPath=GAMEDATA\\LOCATIONS\\SHARED

{mas_files}
MASFile=Skies_central.gtr
MASFile=TeamMaps2.gtr
MASFile=Misc.gtr

View=mainview
{{
  Clear=True
  Color=(0, 0, 0)
  Size=(1.0, 1.0) Center=(0.5, 0.5)
  FOV=(77.75, 62.50)
  ClipPlanes=(0.50, 15000.00)
  View=rearview
  {{
    Clear=True
    Color=(149, 218, 254)
    Size=(512.0, 256.0) Center=(256.0, 128.0)
    FOV=(77.5, 62.5)
    ClipPlanes=(0.50, 400.00)
  }}
}}

GroupMethod=Dynamic
MaxShadowRange=({max_shadow_range:.1f}){direct_light}

{skybox}
"""

GDB = """{layout}
{{
  AI Vehicle Filter = {venue}

  TestDayDay = Wednesday
  TestDayStart = {hour}
  Practice1Day = Friday
  Practice1Start = {hour}
  Practice2Day = Friday
  Practice2Start = {hour}
  Qualify1Day = Saturday
  Qualify1Start = {hour}
  Qualify2Day = Saturday
  Qualify2Start = {hour}
  WarmupDay = Sunday
  WarmupStart = {hour}
  RaceDay = Sunday
  RaceStart = {hour}
  RaceLaps = {race_laps}
  RaceTime = {race_time}
  RaceTimeScaled = {race_time_scaled}

  Attrition = 30

  TrackName = {display_name}
  GrandPrixName = {display_name}
  EventName = {display_name}
  VenueName = {display_name}
  Location = converted from Assetto Corsa
  Length = {mi:.3f} mi/{km:.3f} km
  Track Record = N/A

  SettingsFolder = {venue_dir}
  SettingsCopy = {venue_dir}.svm
  SettingsAI = {venue_dir}.svm
  Qualify Laptime = {lap_sec:.3f}
  Race Laptime = {race_sec:.3f}

  RoadDryGrip = {road_dry:.3f}
  AIDryGrip = {ai_dry:.3f}
  RoadWetGrip = {road_wet:.3f}
  AIWetGrip = {ai_wet:.3f}
  RumbleDryGrip = {rumble_dry:.3f}
  RumbleWetGrip = {rumble_wet:.3f}{bump_amp_lines}
  PlayerTireWear = 1.0
  FrontTireHeatMult = 1.00
  RearTireHeatMult = 0.90

  // Locality
  Region = Central
  Average rain = 0.2
  RainLightScale = 0.85
  RainFogScale = 0.95
  RainFogColourScale = 0.15
  RainCloudScale = 1.0

  // Scene Lighting
  ShadowMinSunAngle = 15.0

  SkyBlendSunAngles = (-20.5, -1.0, 11.5, 25.5)

  SunriseAmbientColour = ({sunrise_amb[0]},{sunrise_amb[1]},{sunrise_amb[2]})
  SunriseDirectionalColour = (229,204,178)
  SunriseFogColour = (30,35,55)
  SunriseFogIn = 0.0
  SunriseFogOut = 2150.0
  RainSunriseAmbientColour = (85,85,85)
  RainSunriseDirectionalColour = (45,45,45)
  RainSunriseFogColour = (43,53,55)
  RainSunriseFogIn = -10.0
  RainSunriseFogOut = 650.0

  DayAmbientColour = ({day_amb[0]},{day_amb[1]},{day_amb[2]})
  DayDirectionalColour = ({day_sun[0]},{day_sun[1]},{day_sun[2]})
  DayFogColour = (185,211,243)
  DayFogIn = 250.0
  DayFogOut = 4500.0
  RainDayAmbientColour = ({rain_day_amb[0]},{rain_day_amb[1]},{rain_day_amb[2]})
  RainDayDirectionalColour = ({rain_day_sun[0]},{rain_day_sun[1]},{rain_day_sun[2]})
  RainDayFogColour = (77,80,81)
  RainDayFogIn = -25.0
  RainDayFogOut = 1050.0

  SunsetAmbientColour = ({sunset_amb[0]},{sunset_amb[1]},{sunset_amb[2]})
  SunsetDirectionalColour = (220,190,150)
  SunsetFogColour = (60,63,75)
  SunsetFogIn = 100.0
  SunsetFogOut = 1700.0
  RainSunsetAmbientColour = (72,70,70)
  RainSunsetDirectionalColour = (35,32,32)
  RainSunsetFogColour = (37,41,35)
  RainSunsetFogIn = -10.0
  RainSunsetFogOut = 650.0

  NightAmbientColour = (28,30,34)
  NightDirectionalColour = (15,16,17)
  NightFogColour = (4,7,10)
  NightFogIn = 220.0
  NightFogOut = 1900.0
  RainNightAmbientColour = (25,25,25)
  RainNightDirectionalColour = (15,15,15)
  RainNightFogColour = (23,25,24)
  RainNightFogIn = -10.0
  RainNightFogOut = 750.0

  // Sun position (Spa-Francorchamps latitude: 50.44 deg N)
  Latitude = {latitude:.2f}
  NorthDir = 270
  RaceDate = July 1

  HorizonRadius = 1500.0
  HorizonMaxHeight = 50.0
  HorizonMinHeight = 30.0

  Max Vehicles = 36
}}
"""

GRD_TEMPLATE = """PreRacePresentation  // Pre-race Presentation script
{
  CinematicEvent
  {
    Type              = GRIDWALK
    Probability       = 1.00
    Time              = +0.0
    Iterations        = 1
    Wait              = YES
  }

  CinematicEvent
  {
    Type              = SCRIPT_END
    Probability       = 1.00
    Time              = +1.5
    Iterations        = 1
  }

}   // End of PreRacePresentation
"""

MAX_LAYOUT_ID_LENGTH = 16
# GTR2 formats relative track paths ("GAMEDATA\LOCATIONS\<dir>\<layout>.TRK",
# "...\<layout>Track.bmp") into a fixed 80-byte buffer (79 chars + NUL).
# With a 19-char prefix, 1-char separator, <=16-char layout stem, and up to
# 9-char suffix ("Track.bmp"), capping the location folder at 32 chars keeps
# every relative path <= 77 chars.
MAX_VENUE_DIR_LENGTH = 32
# gMotor 2.0's TInstance struct holds a 32-byte name buffer right before a
# linked-list pointer. Instance= names > 31 chars overflow into that pointer
# and crash when exiting a track.
MAX_INSTANCE_NAME_LENGTH = 31


def _is_safe_ascii_gmt(name):
    """Return True when a GMT filename is pure ASCII and safe for GTR2."""
    return bool(name) and name.isascii() and all(
        c.isalnum() or c in "_.-" for c in name
    )


def venue_dir_name(venue):
    """Keep GTR2 Locations/<dir> folder names short enough for 80-byte paths."""
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", (venue or "").strip()) or "track"
    if len(clean) <= MAX_VENUE_DIR_LENGTH:
        return clean
    suffix = hashlib.sha1(clean.casefold().encode("utf-8")).hexdigest()[:8]
    prefix = clean[:MAX_VENUE_DIR_LENGTH - 9].rstrip("_-.") or "track"
    return "%s_%s" % (prefix, suffix)


def instance_identifier(name, used=None):
    """Keep TRK Instance= names within gMotor 2.0's 31-char limit (+ NUL = 32 bytes)."""
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", name) or "inst"
    if len(name) <= MAX_INSTANCE_NAME_LENGTH and (
        used is None or name.casefold() not in used
    ):
        if used is not None:
            used.add(name.casefold())
        return name
    digest = hashlib.sha1(name.casefold().encode("utf-8")).hexdigest()[:8]
    prefix = name[:MAX_INSTANCE_NAME_LENGTH - 9].rstrip("_") or "inst"
    cand = "%s_%s" % (prefix, digest)
    if used is not None:
        counter = 2
        while cand.casefold() in used:
            tag = "_%d_%s" % (counter, digest[:6])
            base = name[:MAX_INSTANCE_NAME_LENGTH - len(tag)].rstrip("_") or "inst"
            cand = base + tag
            counter += 1
        used.add(cand.casefold())
    return cand


def layout_identifier(venue):
    """Keep generated GTR2 filenames concise (<= 16-char stem, <= 20-char .trk)."""
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", (venue or "").strip()) or "track"
    if len(clean) <= MAX_LAYOUT_ID_LENGTH:
        return clean
    prefix = re.sub(r"[^A-Za-z0-9]", "", venue)[:7].lower() or "track"
    suffix = hashlib.sha1(venue.casefold().encode("utf-8")).hexdigest()[:8]
    return "%s_%s" % (prefix, suffix)


def install_location(stage, locations, venue):
    dest = os.path.join(locations, venue)
    os.makedirs(locations, exist_ok=True)
    if os.path.isdir(dest) and not os.listdir(dest):
        shutil.copytree(stage, dest, dirs_exist_ok=True)
        return dest

    swap_root = tempfile.mkdtemp(prefix=".ac2gtr2-install-", dir=locations)
    candidate = os.path.join(swap_root, venue)
    previous = os.path.join(swap_root, "previous")
    previous_saved = False
    try:
        shutil.copytree(stage, candidate)
        if os.path.exists(dest):
            os.replace(dest, previous)
            previous_saved = True
        try:
            os.replace(candidate, dest)
        except OSError as install_error:
            if previous_saved:
                try:
                    os.replace(previous, dest)
                    previous_saved = False
                except OSError as restore_error:
                    raise RuntimeError(
                        "installation failed and the previous location could "
                        "not be restored; its backup is at %s: %s"
                        % (previous, restore_error)) from install_error
            raise
        if previous_saved:
            try:
                shutil.rmtree(previous)
                previous_saved = False
            except OSError as exc:
                print("installed, but could not remove previous location "
                      "backup %s: %s" % (previous, exc))
        return dest
    finally:
        if not previous_saved:
            try:
                shutil.rmtree(swap_root)
            except OSError as exc:
                print("could not clean temporary install folder %s: %s"
                      % (swap_root, exc))


DRIVABLE_PREFIXES = ("road", "conc", "rmbl", "gras", "grvl", "dirt")
ROAD_RECEIVER_PREFIXES = ("road", "conc", "rmbl")
RF1_SOLID_SHADOW_MAX_RADIUS = 60.0
RF1_SOLID_SHADOW_MAX_TRIS = 8000
FULL_SHADOW_MAX_RADIUS = 150.0
BAKED_BRIDGE_SHADOW_MAX_CASTERS = 30
BAKED_DYNAMIC_SHADOW_MAX_CASTERS = 50
FULL_SHADOW_MAX_CASTERS = 100
MAX_SHADOW_RECEIVERS = 220
MAX_ROAD_SHADOW_RECEIVERS = 600
_ROAD_RECEIVER_TOKENS = (
    "road", "asph", "tarmac", "cobble", "kerb", "curb", "rmbl", "rumble",
    "cordol", "pitlane", "pit_lane", "pits", "pave", "conc", "cement",
    "street", "footpath", "sidewalk", "runway", "apron", "pista", "strada",
    "brick",
)
_KERB_RECEIVER_TOKENS = ("kerb", "curb", "rmbl", "rumble", "cordol")
_OFFROAD_RECEIVER_TOKENS = (
    "grass", "gras", "terrain", "gravel", "grvl", "sand", "dirt", "meadow",
    "field", "hill", "mountain", "earth", "soil", "mud", "lawn", "turf",
    "erba", "terreno", "verge", "edge", "bank", "slope", "forest", "cliff",
    "rock",
)
NEAR_TRACK_TREE_SHADOW_DIST = 50.0
OVERHEAD_BRIDGE_MIN_HEIGHT = 2.5
OVERHEAD_BRIDGE_MAX_HEIGHT = 25.0
OVERHEAD_BRIDGE_MIN_SPAN = 6.0
OVERHEAD_BRIDGE_MIN_AREA = 20.0
OVERHEAD_BRIDGE_MAX_RADIUS = 80.0
OVERHEAD_BRIDGE_MAX_TRIS = 20000
NEAR_TRACK_STRUCTURE_MIN_HEIGHT = 2.5
NEAR_TRACK_STRUCTURE_MIN_SPAN_Y = 2.0
NEAR_TRACK_STRUCTURE_MAX_DIST = 40.0
NEAR_TRACK_STRUCTURE_MAX_RADIUS = 80.0
NEAR_TRACK_STRUCTURE_MAX_TRIS = 20000


def _has_surface_token(meta, row, tokens):
    """Return True when material, diffuse texture, or mesh name contains any token."""
    ac = (meta.get("ac_material") or "").lower()
    rf2 = (meta.get("rf2_material") or "").lower()
    tx = ((meta.get("textures") or {}).get("txDiffuse") or "").lower()
    mesh = (meta.get("mesh") or (row.get("mesh") if row else "") or "").lower()
    for s in (rf2, ac, tx, mesh):
        if s and any(tok in s for tok in tokens):
            return True
    return False


def is_shadow_receiver(meta, row, mode="baked"):
    """Return True when this GTR2 instance should receive projected shadows.

    GTR2 projects every active ShadowCaster texture onto every overlapping
    ShadowReceiver mesh in a separate pass. Stock GTR2 tracks set
    ShadowReceiver=True only on road/ground surfaces (~65-228 instances)
    rather than on trees, poles, barriers, grandstands, and props, keeping
    car shadows intact while preventing N_casters * N_receivers pass
    exhaustion (even in ``full`` mode).

    Note that ``convert_track`` sets ``track_surface=True`` based purely on
    horizontal proximity to the racing line (including upright roadside walls,
    fences, poles, signs, and barns), so non-ground materials must be gated on
    upward/flatness orientation rather than trusting ``track_surface`` alone.

    In ``baked`` mode (static baked shadows only, no car shadows), returns
    False so GTR2 does not project live car shadows onto road/ground surfaces.
    """
    if mode == "baked":
        return False
    if not row.get("render", True) or row.get("timing"):
        return False
    if meta is None:
        return bool(row.get("physical"))
    if meta.get("decal") or meta.get("backdrop"):
        return False
    if meta.get("alpha_test") or meta.get("needs_blend"):
        return False
    if meta.get("shader") in ("ksTree", "ksGrass"):
        return False
    mat_prefix = str(meta.get("rf2_material", "")).split("_", 1)[0].lower()
    up = float(meta.get("upward", 0.0))
    flat = float(meta.get("flatness", 0.0))
    has_flat = "flatness" in meta
    if row.get("physical") and mat_prefix in DRIVABLE_PREFIXES:
        return True
    if meta.get("under_rubber") and max(up, flat) >= 0.5:
        return True
    if meta.get("ground_like"):
        return True
    if flat >= 0.9 and up >= 0.7:
        return True
    if meta.get("track_surface") and up >= 0.7 and (not has_flat or flat >= 0.7):
        return True
    if ((mat_prefix == "rmbl" or _has_surface_token(meta, row, _KERB_RECEIVER_TOKENS))
            and max(up, flat) >= 0.5):
        return True
    if mat_prefix in DRIVABLE_PREFIXES and up >= 0.7:
        return True
    return False


_TREE_GRASS_TOKENS = (
    "tree", "bush", "shrub", "foliage", "leaf", "leaves", "branch",
    "pine", "oak", "birch", "forest", "hedge", "alber", "cespugl",
    "fogl", "canopy", "spruce", "cypress", "palm",
    "grass", "weed", "fern", "plant", "veget", "ivy", "vine",
    "reed", "moss", "erba",
)


def is_tree_or_grass_object(meta, row=None):
    """Return True when ``meta``/``row`` is a tree, bush, or grass-like object."""
    if not meta or not meta.get("render", True):
        return False
    if meta.get("decal") or meta.get("backdrop"):
        return False
    if meta.get("ground_like") or meta.get("track_surface"):
        return False
    if row is not None and row.get("physical"):
        return False
    if float(meta.get("upward", 0.0)) >= 0.9:
        return False
    sh = meta.get("shader") or ""
    if sh in ("ksTree", "ksGrass"):
        return True
    ac = (meta.get("ac_material") or "").lower()
    rf2 = (meta.get("rf2_material") or "").lower()
    tx = ((meta.get("textures") or {}).get("txDiffuse") or "").lower()
    mesh = (meta.get("mesh") or (row.get("mesh") if row else "") or "").lower()
    if "shadow" in ac or "shadow" in tx:
        return False
    haystack = (ac, rf2, tx, mesh)
    return any(tok in s for tok in _TREE_GRASS_TOKENS for s in haystack if s)


def shadow_caster(meta, cutouts, mode="baked", radius=0.0, tris=0, row=None):
    """Return ``(kind, map_size)`` for GTR2 ShadowCaster, or None.

    Modes:
      - ``baked`` (default): static track shadows (trees, grass, grandstands,
        pit buildings, bridges, walls, props) are baked into vertex colors,
        road/ground has ``ShadowReceiver=False`` with stripped ``FaceData`` (no
        car shadows on the road), and overhead bridges/gantries (prioritized
        first, up to 30) plus near-track opaque buildings/structures (filling
        the remaining slots up to 50 total) receive live ``Dynamic, Solid``
        casters via ``apply_overhead_bridge_casters`` and
        ``apply_near_track_structure_casters`` so cars darken dynamically when
        passing underneath or alongside them while keeping baked tarmac shadows.
      - ``baked_and_cars``: static track shadows are baked into vertex colors
        and large overhead bridges/gantries hanging over the track surface
        receive live ``(Dynamic, Solid, 64, 64)`` casters via
        ``apply_overhead_bridge_casters`` so cars darken underneath while
        keeping live car shadows on road/ground (bridges are skipped from
        static baking to avoid double-darkening the tarmac).
      - ``off``: no track ShadowCaster entries.
      - ``full``: live opaque and alpha-tested cutouts up to 150 m radius at
        64x64.
    """
    if mode in ("off", "baked", "baked_and_cars") or meta is None:
        return None
    if not meta.get("render", True) or not meta.get("cast_shadows"):
        return None
    if meta.get("decal") or meta.get("backdrop"):
        return None
    if meta.get("needs_blend") and not meta.get("alpha_test"):
        return None
    if float(meta.get("upward", 0.0)) >= 0.9:
        return None

    r = float(radius or meta.get("radius", 0.0) or 0.0)

    # mode == "full"
    if r > FULL_SHADOW_MAX_RADIUS:
        return None
    if meta.get("alpha_test"):
        return ("Texture", 64) if meta.get("rf2_material") in cutouts else None
    return ("Solid", 64)


def _shadow_caster_cap(mode):
    if mode == "off":
        return 0
    if mode == "baked":
        return BAKED_DYNAMIC_SHADOW_MAX_CASTERS
    if mode == "baked_and_cars":
        return BAKED_BRIDGE_SHADOW_MAX_CASTERS
    return FULL_SHADOW_MAX_CASTERS


def _load_aiw_main_waypoints_xyz_width(aiw_path):
    """Return ``(xyz_Nx3, half_width_N)`` numpy arrays for main AIW waypoints."""
    if not aiw_path or not os.path.isfile(aiw_path):
        return None, None
    import numpy as np

    with open(aiw_path, encoding="utf-8", errors="replace") as f:
        txt = f.read()

    main_pts = []
    main_hw = []
    all_pts = []
    all_hw = []
    for blk in txt.split("wp_pos=")[1:]:
        pm = re.match(r"\(([-\d.]+),([-\d.]+),([-\d.]+)\)", blk)
        if not pm:
            continue
        pt = (float(pm.group(1)), float(pm.group(2)), float(pm.group(3)))
        wm = re.search(r"wp_width=\(([-\d.]+),([-\d.]+),", blk)
        hw = max(float(wm.group(1)), float(wm.group(2))) if wm else 6.0
        hw = max(4.0, min(14.0, hw))
        all_pts.append(pt)
        all_hw.append(hw)
        if "wp_branchID=(0)" in blk:
            main_pts.append(pt)
            main_hw.append(hw)

    pts = main_pts if main_pts else all_pts
    hws = main_hw if main_hw else all_hw
    if not pts:
        return None, None
    return np.asarray(pts, dtype=np.float64), np.asarray(hws, dtype=np.float64)


def apply_overhead_bridge_casters(exported, gmt_dir=None, aiw_path=None,
                                  src_name_map=None,
                                  max_casters=BAKED_BRIDGE_SHADOW_MAX_CASTERS):
    """Assign live ``(Dynamic, Solid, 64, 64)`` ShadowCasters to overhead bridges.

    Used in ``track_shadows=baked`` and ``track_shadows=baked_and_cars`` modes
    so bridges, overpasses, tunnel roofs,
    and large sponsor/start gantries hanging over the track surface cast
    real-time shadows onto moving cars driving underneath (in gMotor 2.0,
    ``Static`` casters do not project onto cars; stock GTR2 bridges use
    ``Dynamic``) without spending GTR2's shadow pool on roadside props.
    """
    cap = max(0, int(max_casters))
    if not gmt_dir or not aiw_path or cap <= 0:
        return {"bridges": 0, "dropped": 0}
    wps, hws = _load_aiw_main_waypoints_xyz_width(aiw_path)
    if wps is None or len(wps) == 0:
        return {"bridges": 0, "dropped": 0}

    import gmt_gtr2
    import numpy as np

    src_map = src_name_map or {}
    wpx = wps[:, 0]
    wpy = wps[:, 1]
    wpz = wps[:, 2]
    max_hw = float(np.max(hws))

    detected = []
    for idx, row in enumerate(exported):
        if not row.get("render", True) or row.get("timing"):
            continue
        meta = row.get("_meta")
        if meta is None or not meta.get("render", True) or not meta.get("cast_shadows"):
            continue
        if meta.get("decal") or meta.get("backdrop"):
            continue
        if meta.get("alpha_test") or meta.get("needs_blend"):
            continue
        if is_tree_or_grass_object(meta, row=row):
            continue

        r = float(row.get("radius") or meta.get("radius") or 0.0)
        t = int(row.get("tris") or meta.get("tris") or 0)
        if r > OVERHEAD_BRIDGE_MAX_RADIUS or t > OVERHEAD_BRIDGE_MAX_TRIS:
            continue

        gmt_name = row.get("gmt") or ""
        src_file = src_map.get(gmt_name.lower(), gmt_name)
        if not src_file:
            continue
        src_path = os.path.join(gmt_dir, src_file)
        bbox = gmt_gtr2.gmt_bbox_xyz(src_path)
        if bbox is None:
            continue
        xmin, xmax, ymin, ymax, zmin, zmax = bbox
        if r <= 0.0:
            est_r = 0.5 * ((xmax - xmin) ** 2 + (ymax - ymin) ** 2 + (zmax - zmin) ** 2) ** 0.5
            if est_r > OVERHEAD_BRIDGE_MAX_RADIUS:
                continue

        # Fast 3D header bbox filter against AIW track waypoints.
        near_mask = (
            (wpx >= xmin - max_hw) & (wpx <= xmax + max_hw)
            & (wpz >= zmin - max_hw) & (wpz <= zmax + max_hw)
            & (ymax >= wpy + OVERHEAD_BRIDGE_MIN_HEIGHT)
            & (ymin <= wpy + OVERHEAD_BRIDGE_MAX_HEIGHT)
        )
        if not np.any(near_mask):
            continue

        geom = gmt_gtr2.gmt_triangles_xyz(src_path)
        if geom is None:
            continue
        pos, tris = geom
        if len(tris) == 0 or len(tris) > OVERHEAD_BRIDGE_MAX_TRIS:
            continue

        nw = wps[near_mask]
        nhw = hws[near_mask]
        p0 = pos[tris[:, 0]].astype(np.float64)
        p1 = pos[tris[:, 1]].astype(np.float64)
        p2 = pos[tris[:, 2]].astype(np.float64)
        tc = (p0 + p1 + p2) / 3.0
        areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)

        ov_mask = np.zeros(len(tc), dtype=bool)
        for s0 in range(0, len(tc), 4096):
            c = tc[s0:s0 + 4096]
            d2 = (c[:, None, 0] - nw[None, :, 0]) ** 2 + (c[:, None, 2] - nw[None, :, 2]) ** 2
            j = np.argmin(d2, axis=1)
            dist = np.sqrt(d2[np.arange(len(c)), j])
            dy = c[:, 1] - nw[j, 1]
            ov_mask[s0:s0 + 4096] = (
                (dist <= nhw[j])
                & (dy >= OVERHEAD_BRIDGE_MIN_HEIGHT)
                & (dy <= OVERHEAD_BRIDGE_MAX_HEIGHT)
            )
        if not np.any(ov_mask):
            continue

        ov_area = float(areas[ov_mask].sum())
        if ov_area < OVERHEAD_BRIDGE_MIN_AREA:
            continue
        ov_verts = pos[tris[ov_mask]].reshape(-1, 3)
        span_xz = float(np.hypot(
            float(ov_verts[:, 0].max() - ov_verts[:, 0].min()),
            float(ov_verts[:, 2].max() - ov_verts[:, 2].min()),
        ))
        if span_xz < OVERHEAD_BRIDGE_MIN_SPAN:
            continue

        detected.append((-ov_area, -span_xz, idx, row))

    detected.sort(key=lambda item: (item[0], item[1], item[2]))
    kept = detected[:cap]
    for _neg_area, _neg_span, _idx, row in kept:
        row["shadow"] = ("Solid", 64, "Dynamic")
        row["_bridge_caster"] = True
    return {"bridges": len(kept), "dropped": max(0, len(detected) - len(kept))}


def apply_near_track_structure_casters(exported, gmt_dir=None, aiw_path=None,
                                       src_name_map=None,
                                       max_casters=BAKED_DYNAMIC_SHADOW_MAX_CASTERS):
    """Assign live ``(Dynamic, Solid, ...)`` ShadowCasters to near-track buildings/structures.

    Used in ``track_shadows=baked`` mode after ``apply_overhead_bridge_casters``
    so pit buildings, grandstands, marshal towers, and tall trackside walls
    close to the road cast dynamic shadows onto cars without touching the baked
    tarmac (road/ground has ``ShadowReceiver=False`` in ``baked`` mode).

    Overhead bridges/gantries already assigned keep their slots first; this
    function only fills the remaining budget up to ``max_casters`` (default 50,
    safely below gMotor 2.0's dynamic caster limit). Trees, grass, alpha-tested
    cutouts, decals, backdrops, and road/ground meshes are excluded.
    """
    cap = max(0, int(max_casters))
    existing = sum(
        1 for row in exported
        if row.get("shadow") is not None
        and row.get("render", True)
        and not row.get("timing")
    )
    remaining = max(0, cap - existing)
    if not gmt_dir or not aiw_path or remaining <= 0:
        return {"structures": 0, "dropped": 0, "existing": existing, "cap": cap}

    wps, hws = _load_aiw_main_waypoints_xyz_width(aiw_path)
    if wps is None or len(wps) == 0:
        return {"structures": 0, "dropped": 0, "existing": existing, "cap": cap}

    import gmt_gtr2
    import numpy as np

    src_map = src_name_map or {}
    wpx = wps[:, 0]
    wpy = wps[:, 1]
    wpz = wps[:, 2]

    detected = []
    for idx, row in enumerate(exported):
        if row.get("shadow") is not None:
            continue
        if not row.get("render", True) or row.get("timing"):
            continue
        meta = row.get("_meta")
        if meta is None or not meta.get("render", True) or not meta.get("cast_shadows"):
            continue
        if meta.get("decal") or meta.get("backdrop"):
            continue
        if meta.get("alpha_test") or meta.get("needs_blend"):
            continue
        if is_tree_or_grass_object(meta, row=row):
            continue
        if meta.get("ground_like") or meta.get("track_surface"):
            continue
        if float(meta.get("upward", 0.0)) >= 0.7:
            continue
        mat_prefix = str(meta.get("rf2_material", "")).split("_", 1)[0].lower()
        if mat_prefix in DRIVABLE_PREFIXES:
            continue

        r = float(row.get("radius") or meta.get("radius") or 0.0)
        t = int(row.get("tris") or meta.get("tris") or 0)
        if r > NEAR_TRACK_STRUCTURE_MAX_RADIUS or t > NEAR_TRACK_STRUCTURE_MAX_TRIS:
            continue

        gmt_name = row.get("gmt") or ""
        src_file = src_map.get(gmt_name.lower(), gmt_name)
        if not src_file:
            continue
        src_path = os.path.join(gmt_dir, src_file)
        bbox = gmt_gtr2.gmt_bbox_xyz(src_path)
        if bbox is None:
            continue
        xmin, xmax, ymin, ymax, zmin, zmax = bbox
        est_r = 0.5 * ((xmax - xmin) ** 2 + (ymax - ymin) ** 2 + (zmax - zmin) ** 2) ** 0.5
        eff_r = r if r > 0.0 else est_r
        if eff_r > NEAR_TRACK_STRUCTURE_MAX_RADIUS:
            continue

        span_y = ymax - ymin
        if span_y < NEAR_TRACK_STRUCTURE_MIN_SPAN_Y:
            continue

        dx = np.maximum(0.0, np.maximum(xmin - wpx, wpx - xmax))
        dz = np.maximum(0.0, np.maximum(zmin - wpz, wpz - zmax))
        center_dists = np.sqrt(dx * dx + dz * dz)
        edge_dists = np.maximum(0.0, center_dists - hws)
        best_j = int(np.argmin(edge_dists))
        edge_dist = float(edge_dists[best_j])
        if edge_dist > NEAR_TRACK_STRUCTURE_MAX_DIST:
            continue

        road_y = float(wpy[best_j])
        height_above_road = ymax - road_y
        if height_above_road < NEAR_TRACK_STRUCTURE_MIN_HEIGHT:
            continue
        if ymin > road_y + OVERHEAD_BRIDGE_MAX_HEIGHT:
            continue

        # Require the structure to be tall enough relative to its distance from
        # the road edge so its shadow can realistically reach cars on track.
        max_reach = min(NEAR_TRACK_STRUCTURE_MAX_DIST, max(10.0, height_above_road * 2.5))
        if edge_dist > max_reach:
            continue

        horiz_extent = float(np.hypot(xmax - xmin, zmax - zmin))
        score = (
            min(height_above_road, 25.0) * (min(max(horiz_extent, 2.0), 60.0) ** 0.5)
        ) / (edge_dist + 6.0)
        map_size = 64 if eff_r >= 20.0 else 32
        detected.append((-score, edge_dist, idx, row, map_size))

    detected.sort(key=lambda item: (item[0], item[1], item[2]))
    kept = detected[:remaining]
    for _neg_score, _edge_dist, _idx, row, map_size in kept:
        row["shadow"] = ("Solid", map_size, "Dynamic")
    return {
        "structures": len(kept),
        "dropped": max(0, len(detected) - len(kept)),
        "existing": existing,
        "cap": cap,
    }


def format_shadow_caster(sc):
    """Format a ``row["shadow"]`` tuple into a GTR2 ``ShadowCaster=(...)`` tag."""
    if not sc:
        return ""
    if len(sc) >= 3:
        kind, size, cast_mode = sc[0], sc[1], sc[2]
    else:
        kind, size = sc[0], sc[1]
        cast_mode = "Static"
    return "ShadowCaster=(%s, %s, %d, %d)" % (cast_mode, kind, size, size)


def _load_aiw_all_waypoints_xyz_width(aiw_path):
    """Return ``(xyz_Nx3, half_width_N)`` numpy arrays for all AIW waypoints (main + pit)."""
    if not aiw_path or not os.path.isfile(aiw_path):
        return None, None
    import numpy as np

    with open(aiw_path, encoding="utf-8", errors="replace") as f:
        txt = f.read()

    pts = []
    hws = []
    for blk in txt.split("wp_pos=")[1:]:
        pm = re.match(r"\(([-\d.]+),([-\d.]+),([-\d.]+)\)", blk)
        if not pm:
            continue
        pts.append((float(pm.group(1)), float(pm.group(2)), float(pm.group(3))))
        wm = re.search(r"wp_width=\(([-\d.]+),([-\d.]+),", blk)
        hw = max(float(wm.group(1)), float(wm.group(2))) if wm else 6.0
        hws.append(max(4.0, min(14.0, hw)))
    if not pts:
        return None, None
    return np.asarray(pts, dtype=np.float64), np.asarray(hws, dtype=np.float64)


def apply_shadow_receiver_budget(exported, gmt_dir=None, aiw_path=None,
                                 src_name_map=None,
                                 max_receivers=MAX_SHADOW_RECEIVERS):
    """Cap ``ShadowReceiver=True`` instances to stock GTR2 limits (~220 max).

    Prioritizes actual drivable road/pit/cobble/kerb surfaces ahead of
    roadside shoulders and off-track grass/terrain tiles so large terrain
    chunks whose bounding boxes overlap the track centerline cannot evict
    visual road chunks from the receiver budget. When a long unsplit circuit
    has more verified on-road chunks than ``MAX_SHADOW_RECEIVERS``, keeps all
    verified on-road chunks (up to ``MAX_ROAD_SHADOW_RECEIVERS``) rather than
    leaving stretches of tarmac without car shadows.
    """
    cap = max(0, int(max_receivers))
    candidates = [
        row for row in exported
        if row.get("shadow_receiver")
        and row.get("render", True)
        and not row.get("timing")
    ]
    total = len(candidates)
    if total <= cap:
        return {"candidates": total, "kept": total, "dropped": 0, "cap": cap}

    if cap <= 0:
        for row in candidates:
            row["shadow_receiver"] = False
        return {"candidates": total, "kept": 0, "dropped": total, "cap": 0}

    wpx = wpy = wpz = hws = None
    max_hw = 6.0
    if aiw_path:
        wps_all, hws_all = _load_aiw_all_waypoints_xyz_width(aiw_path)
        if wps_all is not None and len(wps_all):
            step = max(1, len(wps_all) // 800)
            wps_s = wps_all[::step]
            hws = hws_all[::step]
            wpx = wps_s[:, 0]
            wpy = wps_s[:, 1]
            wpz = wps_s[:, 2]
            max_hw = float(hws.max())

    src_map = src_name_map or {}
    gmt_gtr2_mod = None
    np_mod = None
    if wpx is not None and gmt_dir:
        import gmt_gtr2 as gmt_gtr2_mod
        import numpy as np_mod

    scored = []
    core_road_count = 0
    for idx, row in enumerate(candidates):
        meta = row.get("_meta") or {}
        mat_prefix = str(meta.get("rf2_material", "")).split("_", 1)[0].lower()
        is_phys_road = bool(row.get("physical")) and mat_prefix in ROAD_RECEIVER_PREFIXES
        is_under = bool(meta.get("under_rubber"))
        has_road_tok = (
            mat_prefix in ROAD_RECEIVER_PREFIXES
            or _has_surface_token(meta, row, _ROAD_RECEIVER_TOKENS)
        )
        has_offroad_tok = (
            mat_prefix in ("gras", "grvl", "dirt", "sand")
            or _has_surface_token(meta, row, _OFFROAD_RECEIVER_TOKENS)
        )
        is_offroad = (
            not is_under
            and not is_phys_road
            and has_offroad_tok
            and not has_road_tok
        )
        is_paved = is_under or is_phys_road or (has_road_tok and not is_offroad)

        dist = row.get("aiw_dist")
        on_road_frac = 0.0
        med_dist = None
        has_geom = False
        if dist is None and wpx is not None and gmt_gtr2_mod is not None:
            gmt_name = row.get("gmt") or ""
            src_file = src_map.get(gmt_name.lower(), gmt_name)
            if src_file:
                src_path = os.path.join(gmt_dir, src_file)
                bbox = gmt_gtr2_mod.gmt_bbox_xyz(src_path)
                if bbox is not None:
                    dist = _bbox_aiw_dist_xz((bbox[0], bbox[1], bbox[4], bbox[5]), wpx, wpz)
                    if dist <= max_hw + 8.0:
                        geom = gmt_gtr2_mod.gmt_triangles_xyz(src_path)
                        if geom is not None and len(geom[0]):
                            pos = geom[0]
                            s = max(1, len(pos) // 128)
                            pts = pos[::s].astype(np_mod.float64)
                            d2 = (
                                (pts[:, None, 0] - wpx[None, :]) ** 2
                                + (pts[:, None, 2] - wpz[None, :]) ** 2
                            )
                            j = np_mod.argmin(d2, axis=1)
                            vdist = np_mod.sqrt(d2[np_mod.arange(len(pts)), j])
                            dy = np_mod.abs(pts[:, 1] - wpy[j])
                            on_road = (vdist <= hws[j] + 1.5) & (dy <= 1.2)
                            on_road_frac = float(on_road.mean())
                            med_dist = float(np_mod.median(vdist))
                            has_geom = True

        if is_paved or (not is_offroad and on_road_frac >= 0.5):
            tier = 0
        elif (row.get("physical")
              or (meta.get("track_surface") and not is_offroad)
              or (meta.get("track_surface") and on_road_frac >= 0.2)):
            tier = 1
        else:
            tier = 2

        if tier == 0 and (is_under or is_phys_road or on_road_frac >= 0.5):
            core_road_count += 1

        if has_geom:
            key = (tier, 0 if on_road_frac >= 0.5 else 1, round(med_dist, 2), round(float(dist), 2), idx)
        elif dist is not None:
            key = (tier, 0, float(dist), idx)
        else:
            key = (tier, 1, -float(row.get("radius") or 0.0), idx)
        scored.append((key, row))

    eff_cap = cap
    if cap >= MAX_SHADOW_RECEIVERS and core_road_count > cap:
        eff_cap = min(core_road_count, MAX_ROAD_SHADOW_RECEIVERS)

    scored.sort(key=lambda item: item[0])
    kept = min(total, eff_cap)
    for _key, row in scored[kept:]:
        row["shadow_receiver"] = False
    return {"candidates": total, "kept": kept, "dropped": total - kept, "cap": eff_cap}


def _bbox_aiw_dist_xz(bbox, wpx, wpz):
    """Minimum 2D XZ distance in meters from an axis-aligned bbox to AIW waypoints."""
    import numpy as np

    x0, x1, z0, z1 = bbox
    dx = np.maximum(0.0, np.maximum(x0 - wpx, wpx - x1))
    dz = np.maximum(0.0, np.maximum(z0 - wpz, wpz - z1))
    return float(np.sqrt(np.min(dx * dx + dz * dz)))


def apply_shadow_caster_budget(exported, mode="baked", gmt_dir=None,
                               aiw_path=None, src_name_map=None,
                               max_casters=None):
    """Prioritize and cap ``row["shadow"]`` entries to fit gMotor 2.0's shadow pool.

    gMotor 2.0 (GTR2) overflows its fixed shadow buffer when a track defines
    hundreds of static ShadowCaster instances (stock GTR2 tracks peak at 108),
    causing all projected shadows—including cars—to disappear.

    Candidates are ranked by proximity to the AIW centerline and object size so
    trackside bridges, gantries, pit buildings, grandstands, and near-track
    trees (within ``NEAR_TRACK_TREE_SHADOW_DIST`` m) claim the limited caster
    slots ahead of distant background props.
    """
    cap = _shadow_caster_cap(mode) if max_casters is None else max(0, int(max_casters))
    candidates = [
        row for row in exported
        if row.get("shadow") is not None
        and row.get("render", True)
        and not row.get("timing")
    ]
    total_candidates = len(candidates)
    if total_candidates == 0:
        return {"candidates": 0, "kept": 0, "dropped": 0, "dropped_far_trees": 0, "cap": cap}

    if cap <= 0:
        for row in candidates:
            row["shadow"] = None
        return {
            "candidates": total_candidates,
            "kept": 0,
            "dropped": total_candidates,
            "dropped_far_trees": 0,
            "cap": 0,
        }

    wpx = wpz = None
    wps = load_aiw_waypoints_xz(aiw_path) if aiw_path else []
    if wps:
        import numpy as np

        step = max(1, len(wps) // 600)
        wp_arr = np.asarray(wps[::step], dtype=np.float64)
        wpx = wp_arr[:, 0]
        wpz = wp_arr[:, 1]

    src_map = src_name_map or {}
    gmt_gtr2_mod = None
    if wpx is not None and gmt_dir:
        import gmt_gtr2 as gmt_gtr2_mod

    scored = []
    dropped_far_trees = 0
    for idx, row in enumerate(candidates):
        sc = row["shadow"]
        meta = row.get("_meta") or {}
        is_tree = (
            sc[0] == "Texture"
            or is_tree_or_grass_object(meta, row=row)
            or bool(meta.get("alpha_test"))
        )
        dist = row.get("aiw_dist")
        if dist is None and wpx is not None and gmt_gtr2_mod is not None:
            gmt_name = row.get("gmt") or ""
            src_file = src_map.get(gmt_name.lower(), gmt_name)
            if src_file:
                bbox = gmt_gtr2_mod.gmt_bbox_xz(os.path.join(gmt_dir, src_file))
                if bbox is not None:
                    dist = _bbox_aiw_dist_xz(bbox, wpx, wpz)

        # In full mode, drop distant forest/foliage Texture casters (>50m from AIW)
        # whose shadows cannot reach the track.
        if is_tree and dist is not None and float(dist) > NEAR_TRACK_TREE_SHADOW_DIST:
            row["shadow"] = None
            dropped_far_trees += 1
            continue

        r = max(1.0, float(row.get("radius") or meta.get("radius") or 0.0))
        bridge_tier = 0 if row.get("_bridge_caster") else 1
        if dist is not None:
            eff_r = min(r, 25.0) if is_tree else min(r, 80.0)
            kind_weight = 0.70 if is_tree else 1.0
            score = kind_weight * (eff_r ** 0.7) / (float(dist) + 15.0)
            key = (bridge_tier, 0, -score, float(dist), -r, idx)
        else:
            key = (bridge_tier, 1, 1 if is_tree else 0, -min(r, 80.0), 0.0, idx)
        scored.append((key, row))

    scored.sort(key=lambda item: item[0])
    kept = len(scored)
    if kept > cap:
        for _key, row in scored[cap:]:
            row["shadow"] = None
        kept = cap

    return {
        "candidates": total_candidates,
        "kept": kept,
        "dropped": total_candidates - kept,
        "dropped_far_trees": dropped_far_trees,
        "cap": cap,
    }


def gtr2_lod_range(meta, row):
    """Return ``(lod_in, lod_out)`` for a .trk instance to aid GTR2 distance culling.

    Preserves AC's explicit LODIn/LODOut when set; otherwise applies stock-like
    distance culling to grass, foliage cutouts, and small non-ground props
    while keeping roads, terrain, and backdrops visible to the horizon.
    """
    lin = float(row.get("lod_in") or 0.0)
    lout = float(row.get("lod_out") or 0.0)
    if lout > 0.0:
        return lin, lout
    if meta is None or row.get("physical") or meta.get("backdrop"):
        return 0.0, 0.0
    if meta.get("ground_like") or meta.get("track_surface"):
        return 0.0, 0.0
    shader = meta.get("shader") or ""
    r = float(row.get("radius") or meta.get("radius") or 0.0)
    if shader == "ksGrass":
        return 0.0, 250.0
    if (shader == "ksTree" or meta.get("alpha_test")) and 0.0 < r <= 300.0:
        return 0.0, 800.0
    if 0.0 < r <= 30.0:
        return 0.0, 600.0
    return 0.0, 0.0


def _lerp_rgb(base, target, t):
    return tuple(
        max(0, min(255, int(round(a + (b - a) * t))))
        for a, b in zip(base, target)
    )


def gdb_lighting_colors(ambient=165, sun=255, brightness=0.0):
    """Compute GTR2 .gdb scene lighting RGB tuples for ``brightness`` in [0, 1].

    At ``brightness == 0.0`` returns exact baseline colors. Higher values lift
    daytime, sunrise/sunset, and rainy-day ambient light up to full brightness
    at ``1.0`` (``DayAmbientColour=255``) while keeping night lighting dark.
    """
    t = max(0.0, min(1.0, float(brightness or 0.0)))
    amb = max(0, min(255, int(ambient)))
    sn = max(0, min(255, int(sun)))
    return {
        "day_amb": _lerp_rgb((amb, amb, amb), (255, 255, 255), t),
        "day_sun": _lerp_rgb((sn, sn, sn), (255, 255, 255), t),
        "sunrise_amb": _lerp_rgb((146, 138, 125), (225, 215, 198), t),
        "sunset_amb": _lerp_rgb((136, 121, 105), (220, 200, 172), t),
        "rain_day_amb": _lerp_rgb((105, 105, 105), (190, 190, 190), t),
        "rain_day_sun": _lerp_rgb((45, 45, 45), (135, 135, 135), t),
    }


def _rgb565_brightness_luts(brightness):
    """Build monotonic RGB565 channel lookup tables (5-bit R/B, 6-bit G)."""
    import numpy as np

    t = max(0.0, min(1.0, float(brightness)))
    gain = 1.0 + 0.80 * t
    gamma = 1.0 - 0.35 * t

    def _curve(max_val):
        x = np.arange(max_val + 1, dtype=np.float64) / float(max_val)
        y = np.power(np.clip(x * gain, 0.0, 1.0), gamma)
        return np.clip(np.rint(y * max_val), 0, max_val).astype(np.uint16)

    return _curve(31), _curve(63)


def brighten_dds_rgb565(path, brightness, luts=None):
    """Brighten a DX9 DXT1/DXT3/DXT5 DDS file in-place via its RGB565 endpoints.

    Preserves the 128-byte DDS header, mipmap chain, DXT3/DXT5 alpha blocks,
    and DXT1 opaque vs 1-bit punch-through alpha semantics bit-for-bit.
    Returns True when the file was modified.
    """
    b = float(brightness or 0.0)
    if b <= 0.0:
        return False
    import numpy as np

    with open(path, "rb") as f:
        raw = bytearray(f.read())
    if len(raw) < 128 or raw[:4] != b"DDS ":
        return False
    fourcc = bytes(raw[84:88])
    if fourcc == b"DXT1":
        block_size, color_off = 8, 0
    elif fourcc in (b"DXT3", b"DXT5"):
        block_size, color_off = 16, 8
    else:
        return False

    payload_len = len(raw) - 128
    nblocks = payload_len // block_size
    if nblocks <= 0:
        return False

    lut5, lut6 = luts if luts is not None else _rgb565_brightness_luts(b)
    buf = np.frombuffer(raw, dtype=np.uint8, offset=128, count=nblocks * block_size)
    blocks = buf.reshape(nblocks, block_size)
    cbytes = blocks[:, color_off:color_off + 4].view("<u2").reshape(nblocks, 2)
    c0 = cbytes[:, 0].copy()
    c1 = cbytes[:, 1].copy()

    def _map_rgb565(c):
        r = lut5[(c >> 11) & 0x1F]
        g = lut6[(c >> 5) & 0x3F]
        bl = lut5[c & 0x1F]
        return ((r << 11) | (g << 5) | bl).astype(np.uint16)

    nc0 = _map_rgb565(c0)
    nc1 = _map_rgb565(c1)

    if fourcc == b"DXT1":
        idx = blocks[:, 4:8].view("<u4").reshape(nblocks)
        was_opaque = c0 > c1

        # Opaque block whose endpoints crossed (nc0 < nc1): swap + flip 2-bit indices.
        swap_op = was_opaque & (nc0 < nc1)
        if np.any(swap_op):
            tmp = nc0[swap_op].copy()
            nc0[swap_op] = nc1[swap_op]
            nc1[swap_op] = tmp
            idx[swap_op] ^= np.uint32(0x55555555)

        # Opaque block whose endpoints collapsed (nc0 == nc1): keep nc0 > nc1
        # so index 3 never flips to 1-bit transparent black.
        eq_op = was_opaque & (nc0 == nc1)
        if np.any(eq_op):
            gt0 = eq_op & (nc0 > 0)
            nc1[gt0] = nc0[gt0] - np.uint16(1)
            eq0 = eq_op & (nc0 == 0)
            nc0[eq0] = np.uint16(1)

        # 1-bit transparent block (c0 <= c1) whose endpoints crossed (nc0 > nc1):
        # swap endpoints and swap index codes 00 <-> 01 while preserving 10 & 11.
        swap_tr = (~was_opaque) & (nc0 > nc1)
        if np.any(swap_tr):
            tmp = nc0[swap_tr].copy()
            nc0[swap_tr] = nc1[swap_tr]
            nc1[swap_tr] = tmp
            t_idx = idx[swap_tr]
            low_mask = ((~t_idx) >> np.uint32(1)) & np.uint32(0x55555555)
            idx[swap_tr] = t_idx ^ low_mask

    cbytes[:, 0] = nc0
    cbytes[:, 1] = nc1

    with open(path, "wb") as f:
        f.write(raw)
    return True


def brighten_staged_diffuse_textures(stage, brightness, gmt_dirs=None):
    """Brighten all diffuse stage-0 DDS files in ``stage/maps`` for GTR2."""
    b = float(brightness or 0.0)
    if b <= 0.0:
        return 0
    import gmt_gtr2

    map_dir = os.path.join(stage, "maps")
    if not os.path.isdir(map_dir):
        return 0
    if gmt_dirs is None:
        dirs = []
        if os.path.isdir(stage):
            for entry in sorted(os.listdir(stage)):
                low = entry.lower()
                full = os.path.join(stage, entry)
                if os.path.isdir(full) and (low == "gmt" or low.startswith("gmt_")):
                    dirs.append(full)
    else:
        dirs = [d for d in gmt_dirs if d and os.path.isdir(d)]
    diffuse = set()
    for gd in dirs:
        diffuse.update(gmt_gtr2.collect_diffuse_textures(gd))
    if not diffuse:
        return 0
    luts = _rgb565_brightness_luts(b)
    changed = 0
    for fname in sorted(os.listdir(map_dir)):
        low = fname.lower()
        if low in (END_BARRIER_TEXTURE.lower(), END_FINISH_TEXTURE.lower()):
            continue
        if low in diffuse and low.endswith(".dds"):
            if brighten_dds_rgb565(os.path.join(map_dir, fname), b, luts=luts):
                changed += 1
    return changed


# GTR2 track UI image dimensions (measured from stock Monza, Barcelona, Magione):
#   <layout[:4]>_LOD.jpg    : 1024x768 JPEG loading screen
#   <layout[:4]>_LOD_2.jpg  : 1024x45  JPEG loading footer/banner bar
#   <layout[:3]>Thmb.tga    : 666x400  32-bit bottom-up uncompressed RGBA TGA
#   <layout>Track.bmp       : 145x83   32-bit bottom-up uncompressed RGBA TGA named .bmp
LOD_SIZE = (1024, 768)
LOD_FIT = (840, 600)
LOD2_SIZE = (1024, 45)
THMB_SIZE = (666, 400)
THMB_FIT = (580, 340)
TRACK_BMP_SIZE = (145, 83)
TRACK_BMP_FIT = (129, 69)
MAX_DECODE_DIM = 2048


def _png_dimensions(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
        return struct.unpack_from(">II", head, 16)
    return None


def _run_texconv(command, description):
    result = subprocess.run(
        command, capture_output=True, text=True, errors="replace"
    )
    if result.returncode:
        details = (result.stdout or "") + (result.stderr or "")
        raise RuntimeError("texconv failed %s:\n%s" % (description, details[-2000:]))


def _read_tga_bgra(path):
    import numpy as np

    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 18:
        raise RuntimeError("truncated TGA image: %s" % path)
    id_len = data[0]
    img_type = data[2]
    width, height = struct.unpack_from("<HH", data, 12)
    bpp = data[16]
    descriptor = data[17]
    if img_type != 2 or bpp not in (24, 32) or not width or not height:
        raise RuntimeError(
            "unsupported TGA format in %s (type=%d, bpp=%d, %dx%d)"
            % (path, img_type, bpp, width, height)
        )
    channels = bpp // 8
    start = 18 + id_len
    need = width * height * channels
    if len(data) < start + need:
        raise RuntimeError("truncated TGA pixel data: %s" % path)
    pixels = np.frombuffer(
        data, dtype=np.uint8, count=need, offset=start
    ).reshape(height, width, channels)
    if (descriptor & 0x20) == 0:
        pixels = pixels[::-1]
    if channels == 3:
        bgra = np.empty((height, width, 4), dtype=np.uint8)
        bgra[:, :, :3] = pixels
        bgra[:, :, 3] = 255
        return bgra
    return pixels.copy()


def _write_tga_bgra(path, bgra, bottom_up=True):
    import numpy as np

    height, width, channels = bgra.shape
    if channels != 4:
        raise ValueError("expected 4-channel BGRA image, got %d" % channels)
    descriptor = 8 if bottom_up else 40
    header = struct.pack(
        "<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, width, height, 32, descriptor
    )
    body = bgra[::-1] if bottom_up else bgra
    with open(path, "wb") as f:
        f.write(header)
        f.write(np.ascontiguousarray(body, dtype=np.uint8).tobytes())


def _dilate_track(bgra, radius):
    """Slightly thicken thin transparent track maps so they survive downscaling."""
    import numpy as np

    if radius <= 0:
        return bgra
    out = bgra.copy()
    height, width, _ = bgra.shape
    for _ in range(radius):
        padded = np.pad(out, ((1, 1), (1, 1), (0, 0)), mode="edge")
        best = out.copy()
        best_score = (
            best[:, :, 3].astype(np.int32) * 768
            + best[:, :, 0].astype(np.int32)
            + best[:, :, 1].astype(np.int32)
            + best[:, :, 2].astype(np.int32)
        )
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                nb = padded[1 + dy:1 + dy + height, 1 + dx:1 + dx + width]
                nb_score = (
                    nb[:, :, 3].astype(np.int32) * 768
                    + nb[:, :, 0].astype(np.int32)
                    + nb[:, :, 1].astype(np.int32)
                    + nb[:, :, 2].astype(np.int32)
                )
                mask = nb_score > best_score
                best[mask] = nb[mask]
                best_score[mask] = nb_score[mask]
        out = best
    return out


def _resize_tga_bgra(bgra, width, height, texconv, temp_dir, tag):
    src_path = os.path.join(temp_dir, tag + "_src.tga")
    out_dir = os.path.join(temp_dir, tag + "_out")
    os.makedirs(out_dir, exist_ok=True)
    _write_tga_bgra(src_path, bgra, bottom_up=False)
    _run_texconv(
        [texconv, "-y", "-ft", "tga", "-f", "B8G8R8A8_UNORM",
         "-w", str(width), "-h", str(height), "-o", out_dir, src_path],
        "resizing %s" % tag,
    )
    resized_path = os.path.join(out_dir, tag + "_src.TGA")
    if not os.path.isfile(resized_path):
        raise RuntimeError("texconv did not produce %s" % resized_path)
    return _read_tga_bgra(resized_path)


def _loading_background(width=LOD_SIZE[0], height=LOD_SIZE[1]):
    """Dark charcoal radial-gradient canvas for GTR2 loading screens."""
    import numpy as np

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    dist = np.sqrt(
        ((xx - width * 0.5) / (width * 0.55)) ** 2
        + ((yy - height * 0.5) / (height * 0.65)) ** 2
    )
    val = np.clip(32.0 - 22.0 * np.clip(dist, 0.0, 1.0), 10.0, 32.0).astype(np.uint8)
    canvas = np.empty((height, width, 4), dtype=np.uint8)
    canvas[:, :, 0] = val
    canvas[:, :, 1] = val
    canvas[:, :, 2] = val
    canvas[:, :, 3] = 255
    return canvas


def _compose_on_canvas(bgra, has_alpha, canvas_size, fit_size, texconv, temp_dir,
                       tag, transparent_bg=False):
    import numpy as np

    src_h, src_w = bgra.shape[:2]
    out_w, out_h = canvas_size
    fit_w, fit_h = fit_size
    scale = min(fit_w / float(src_w), fit_h / float(src_h))
    dst_w = max(1, int(round(src_w * scale)))
    dst_h = max(1, int(round(src_h * scale)))
    src = bgra
    if has_alpha and scale < 0.6:
        radius = min(4, max(1, int(round(0.8 / max(scale, 0.05))) // 2))
        src = _dilate_track(bgra, radius)
    resized = _resize_tga_bgra(src, dst_w, dst_h, texconv, temp_dir, tag)
    x0 = (out_w - dst_w) // 2
    y0 = (out_h - dst_h) // 2
    if transparent_bg:
        canvas = np.zeros((out_h, out_w, 4), dtype=np.uint8)
        canvas[y0:y0 + dst_h, x0:x0 + dst_w] = resized
        return canvas
    canvas = _loading_background(out_w, out_h)
    if has_alpha:
        a = resized[:, :, 3:4].astype(np.float32) / 255.0
        bg = canvas[y0:y0 + dst_h, x0:x0 + dst_w, :3].astype(np.float32)
        fg = resized[:, :, :3].astype(np.float32)
        canvas[y0:y0 + dst_h, x0:x0 + dst_w, :3] = np.clip(
            fg * a + bg * (1.0 - a), 0.0, 255.0
        ).astype(np.uint8)
    else:
        canvas[y0:y0 + dst_h, x0:x0 + dst_w, :3] = resized[:, :, :3]
    return canvas


def _write_jpeg_via_texconv(canvas, out_path, texconv, temp_dir, tag):
    src_tga = os.path.join(temp_dir, tag + "_canvas.tga")
    _write_tga_bgra(src_tga, canvas, bottom_up=False)
    _run_texconv(
        [texconv, "-y", "-ft", "jpg", "-wicq", "0.92", "-o", temp_dir, src_tga],
        "creating %s" % os.path.basename(out_path),
    )
    produced = os.path.join(temp_dir, tag + "_canvas.JPG")
    if not os.path.isfile(produced):
        raise RuntimeError("texconv did not produce %s" % produced)
    shutil.copy2(produced, out_path)


def stage_menu_images(preview, track_dir, layout, texconv):
    """Create GTR2's loading screens, thumbnail, and Track.bmp minimap.

    GTR2 naming convention (verified across all stock locations):
      - ``<layout[:4]>_LOD.jpg``   (1024x768 JPEG loading screen)
      - ``<layout[:4]>_LOD_2.jpg`` (1024x45  JPEG loading bar background)
      - ``<layout[:3]>Thmb.tga``   (666x400  32-bit bottom-up RGBA TGA)
      - ``<layout>Track.bmp``      (145x83   32-bit bottom-up RGBA TGA named .bmp)
    """
    import numpy as np

    if not preview:
        return 0
    if not os.path.isfile(preview):
        raise FileNotFoundError("track preview image not found: %s" % preview)

    with tempfile.TemporaryDirectory() as temp_dir:
        decode_cmd = [texconv, "-y", "-ft", "tga", "-f", "B8G8R8A8_UNORM"]
        dims = _png_dimensions(preview)
        if dims and max(dims) > MAX_DECODE_DIM:
            scale = MAX_DECODE_DIM / float(max(dims))
            decode_cmd += [
                "-w", str(max(1, int(round(dims[0] * scale)))),
                "-h", str(max(1, int(round(dims[1] * scale)))),
            ]
        decode_cmd += ["-o", temp_dir, preview]
        _run_texconv(decode_cmd, "decoding %s" % os.path.basename(preview))

        decoded = os.path.join(
            temp_dir, os.path.splitext(os.path.basename(preview))[0] + ".TGA"
        )
        if not os.path.isfile(decoded):
            raise RuntimeError("texconv did not produce %s" % decoded)

        bgra = _read_tga_bgra(decoded)
        alpha = bgra[:, :, 3]
        has_alpha = bool((alpha < 250).any() and (alpha > 16).any())
        if has_alpha:
            ys, xs = np.where(alpha > 8)
            if len(xs):
                bgra = bgra[ys.min():ys.max() + 1, xs.min():xs.max() + 1].copy()
            visible = bgra[bgra[:, :, 3] > 32]
            if len(visible):
                luma = (
                    0.114 * visible[:, 0]
                    + 0.587 * visible[:, 1]
                    + 0.299 * visible[:, 2]
                )
                if np.percentile(luma, 90) < 40.0:
                    bgra[:, :, :3] = 255 - bgra[:, :, :3]

        lod_prefix = layout[:4]
        thmb_prefix = layout[:3]

        # 1. Primary loading screen: 1024x768 JPEG
        lod_canvas = _compose_on_canvas(
            bgra, has_alpha, LOD_SIZE, LOD_FIT, texconv, temp_dir, "lod",
            transparent_bg=False,
        )
        _write_jpeg_via_texconv(
            lod_canvas,
            os.path.join(track_dir, lod_prefix + "_LOD.jpg"),
            texconv, temp_dir, "lod",
        )

        # 2. Loading bar footer: 1024x45 JPEG
        lod2_canvas = _loading_background(LOD2_SIZE[0], LOD2_SIZE[1])
        _write_jpeg_via_texconv(
            lod2_canvas,
            os.path.join(track_dir, lod_prefix + "_LOD_2.jpg"),
            texconv, temp_dir, "lod2",
        )

        # 3. Track thumbnail: 666x400 32-bit bottom-up RGBA TGA
        thmb_canvas = _compose_on_canvas(
            bgra, has_alpha, THMB_SIZE, THMB_FIT, texconv, temp_dir, "thmb",
            transparent_bg=False,
        )
        _write_tga_bgra(
            os.path.join(track_dir, thmb_prefix + "Thmb.tga"),
            thmb_canvas,
            bottom_up=True,
        )

        # 4. Track map outline: 145x83 32-bit bottom-up RGBA TGA saved as *Track.bmp
        # (Stock GTR2 *Track.bmp files are 32-bit uncompressed TGA images.)
        map_canvas = _compose_on_canvas(
            bgra, has_alpha, TRACK_BMP_SIZE, TRACK_BMP_FIT, texconv, temp_dir, "trackbmp",
            transparent_bg=True,
        )
        _write_tga_bgra(
            os.path.join(track_dir, layout + "Track.bmp"),
            map_canvas,
            bottom_up=True,
        )
    return 4


def stage_gtr_archives(source_dir, stage_dir, venue):
    """Optionally stage pre-packed <venue>.gtr and <venue>MAP.gtr archives."""
    names = (venue + ".gtr", venue + "MAP.gtr")
    sources = [os.path.join(source_dir, name) for name in names]
    present = [os.path.isfile(path) for path in sources]
    if any(present) and not all(present):
        raise RuntimeError("both %s and %s are required for GTR packaging" % names)
    if not all(present):
        return ""
    for source, name in zip(sources, names):
        shutil.copy2(source, os.path.join(stage_dir, name))
    return "\n".join("MASFile=" + name for name in names)


RESERVED_HELPER_GMTS = frozenset({
    "skyboxi.gmt", "xpitin.gmt", "xpitout.gmt",
    "end_barrier_vis.gmt", "end_barrier_wall.gmt",
    "end_finish_vis.gmt",
})
END_BARRIER_TEXTURE = "_end_barrier_rw.dds"
END_FINISH_TEXTURE = "_end_finish_chk.dds"
BARRIER_MAT_PREFIXES = ("cwal_", "twall_", "grdr_", "cmwl_", "cema_")
BARRIER_SURFACE_KEYS = ("WALL", "TYREWALL", "GUARDRAIL", "SAFER")
OFFROAD_MAT_PREFIXES = ("gras_", "grvl_", "dirt_", "sand_")
OFFROAD_SURFACE_KEYS = ("GRASS", "TERRAIN", "GRAVEL", "SAND", "DIRT")
# Oversized outer-terrain triangles (>50m) in AC 1GRASS_* / 1TERRAIN_* meshes
# and unreachable background terrain (>200m from the AIW racing line) cause
# GTR2's 2D XZ HTree quadtree to explode in memory inside SpecialFX::Init().
MAX_TERRAIN_HAT_SPAN = 50.0
FAR_OFFROAD_AIW_DIST = 200.0


def load_aiw_waypoints_xz(aiw_path):
    """Read ``(x, z)`` coordinates of all ``wp_pos`` waypoints from an AIW file."""
    if not aiw_path or not os.path.isfile(aiw_path):
        return []
    with open(aiw_path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return [
        (float(m.group(1)), float(m.group(2)))
        for m in re.finditer(r"wp_pos=\(([-\d.]+),[-\d.]+,([-\d.]+)\)", text)
    ]


def far_offroad_gmts(gmt_dir, exported, aiw_path, max_dist=FAR_OFFROAD_AIW_DIST,
                     src_name_map=None):
    """Return lowercased staged GMT names of off-road terrain >``max_dist`` from AIW."""
    wps = load_aiw_waypoints_xz(aiw_path)
    if not wps or max_dist is None or max_dist <= 0.0:
        return set()
    import gmt_gtr2
    import numpy as np

    step = max(1, len(wps) // 600)
    wp_arr = np.asarray(wps[::step], dtype=np.float64)
    wpx = wp_arr[:, 0]
    wpz = wp_arr[:, 1]
    thresh2 = float(max_dist) * float(max_dist)
    src_map = src_name_map or {}
    far = set()
    for row in exported:
        if not is_offroad_terrain_row(row):
            continue
        staged_low = row["gmt"].lower()
        src_file = src_map.get(staged_low, row["gmt"])
        bbox = gmt_gtr2.gmt_bbox_xz(os.path.join(gmt_dir, src_file))
        if bbox is None:
            continue
        x0, x1, z0, z1 = bbox
        dx = np.maximum(0.0, np.maximum(x0 - wpx, wpx - x1))
        dz = np.maximum(0.0, np.maximum(z0 - wpz, wpz - z1))
        if float(np.min(dx * dx + dz * dz)) > thresh2:
            far.add(staged_low)
    return far


def _surface_stem(row):
    meta = row.get("_meta") or {}
    surf = (meta.get("surface") or "").strip().upper()
    if surf:
        return re.sub(r"[^A-Z].*$", "", surf)
    raw = os.path.splitext(row.get("mesh") or row.get("gmt") or "")[0]
    stripped = raw.lstrip("0123456789").upper()
    return stripped


def is_barrier_row(row):
    """Return True for vertical collision barriers (walls/guardrails/tyrewalls).

    Barriers stay CollTarget=True for vehicle impacts, but must be HATTarget=False
    so they never bloat GTR2's 2D XZ HTree or sit above pit stalls as fake ground.
    """
    if not row.get("physical") or row.get("timing"):
        return False
    meta = row.get("_meta") or {}
    rf2_mat = (meta.get("rf2_material") or "").lower()
    if rf2_mat.startswith(BARRIER_MAT_PREFIXES):
        return True
    stem = _surface_stem(row)
    return any(stem.startswith(k) for k in BARRIER_SURFACE_KEYS)


def is_offroad_terrain_row(row):
    """Return True for physical off-road terrain (grass/gravel/sand/dirt)."""
    if not row.get("physical") or row.get("timing") or is_barrier_row(row):
        return False
    meta = row.get("_meta") or {}
    rf2_mat = (meta.get("rf2_material") or "").lower()
    if rf2_mat.startswith(OFFROAD_MAT_PREFIXES):
        return True
    stem = _surface_stem(row)
    return any(stem.startswith(k) for k in OFFROAD_SURFACE_KEYS)


def disable_empty_hat_instances(trk_path, empty_gmts):
    """Clear CollTarget/HATTarget on instances whose GMT has 0 collision faces."""
    if not empty_gmts:
        return 0
    empty_low = {name.lower() for name in empty_gmts}
    with open(trk_path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    changed = 0

    def _patch(match):
        nonlocal changed
        head, body = match.group(1), match.group(2)
        if "Response=VEHICLE," in body:
            return match.group(0)
        mf = re.search(r"MeshFile=([^\s]+)", body)
        if mf and mf.group(1).lower() in empty_low and (
            "CollTarget=True" in body or "HATTarget=True" in body
        ):
            body = body.replace("CollTarget=True", "CollTarget=False")
            body = body.replace("HATTarget=True", "HATTarget=False")
            changed += 1
        return head + body + "}"

    updated = re.sub(r"(Instance=[^\r\n]+\r?\n\{)([^}]*)\}", _patch, text)
    if changed:
        write(trk_path, updated)
    return changed


def stage_skybox(gmt_dir):
    """Stage GTR2's required skyboxi hierarchy using stock SHARED sky domes.

    Every stock GTR2 track defines Instance=skyboxi with day/night/sunrise/
    sunset/sun/moon/dayR/nightR/sunriseR/sunsetR sub-instances whose GMTs live
    in GameData\\Locations\\SHARED and Skies_central.gtr.
    """
    import gmt_gtr2

    with open(os.path.join(gmt_dir, "skyboxi.gmt"), "wb") as f:
        f.write(gmt_gtr2.make_minimal_gtr2_gmt("skyboxi", "_invisible.dds"))

    return (
        "Instance=skyboxi\n"
        "{\n"
        "  Moveable=True\n"
        "  MeshFile=skyboxi.gmt CollTarget=False HATTarget=False Render=False\n"
        "  Instance=day\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=day.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=night\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=night.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=sunrise\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=sunrise.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=sunset\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=sunset.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=sun\n"
        "  {\n"
        "    Moveable=True VisGroups=(32)\n"
        "    MeshFile=sun.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=moon\n"
        "  {\n"
        "    Moveable=True VisGroups=(32)\n"
        "    MeshFile=moon.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=dayR\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=dayR.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=nightR\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=nightR.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=sunriseR\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=sunriseR.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "  Instance=sunsetR\n"
        "  {\n"
        "    Moveable=True\n"
        "    MeshFile=sunsetR.gmt CollTarget=False HATTarget=False\n"
        "  }\n"
        "}\n"
    )


def _pit_gate_corners(pos, perp, half_width=8.0, height=8.0,
                      left_width=None, right_width=None, below=1.0):
    x, y, z = pos
    px, _py, pz = perp
    plen = (px * px + pz * pz) ** 0.5 or 1.0
    px, pz = px / plen, pz / plen
    lw = half_width if left_width is None else left_width
    rw = half_width if right_width is None else right_width
    y0 = y - below
    y1 = y + height
    return (
        (x - px * lw, y0, z - pz * lw),
        (x + px * rw, y0, z + pz * rw),
        (x + px * rw, y1, z + pz * rw),
        (x - px * lw, y1, z - pz * lw),
    )


def _safe_gate_dims(pos, perp, main_wps, base_lw, base_rw, base_height, base_below,
                    min_w=1.8, exclude_idx=None, exclude_span=6):
    """Clamp gate left/right width and vertical span against nearby main-track lanes/decks."""
    x, y, z = pos
    px, _py, pz = perp
    plen = (px * px + pz * pz) ** 0.5 or 1.0
    px, pz = px / plen, pz / plen
    fx, fz = -pz, px
    lw, rw = float(base_lw), float(base_rw)
    n = len(main_wps)
    for i, (mpos, mhalf) in enumerate(main_wps):
        if exclude_idx is not None and n > 0:
            diff = abs(i - exclude_idx)
            if min(diff, n - diff) <= exclude_span:
                continue
        mx, my, mz = mpos
        dx, dz = mx - x, mz - z
        if abs(my - y) <= 2.0:
            along = abs(dx * fx + dz * fz)
            if along <= 10.0:
                lat = dx * px + dz * pz
                avail = abs(lat) - (float(mhalf) + 0.8)
                if lat < 0.0:
                    lw = min(lw, max(min_w, avail))
                else:
                    rw = min(rw, max(min_w, avail))
    reach_xz = max(lw, rw) + 3.0
    height = float(base_height)
    below = float(base_below)
    for i, (mpos, _mhalf) in enumerate(main_wps):
        if exclude_idx is not None and n > 0:
            diff = abs(i - exclude_idx)
            if min(diff, n - diff) <= exclude_span:
                continue
        mx, my, mz = mpos
        if ((mx - x) ** 2 + (mz - z) ** 2) ** 0.5 > reach_xz:
            continue
        dy = my - y
        if dy > 1.2:
            height = min(height, max(1.8, dy - 0.5))
        elif dy < -1.2:
            below = min(below, max(0.3, -dy - 0.5))
    return lw, rw, height, below


def stage_timing_gates(gmts_dir, aiw_path, end_barrier_path=None):
    """Generate vertical double-sided xfinish/xsector1/xsector2 GTR2 GMTs from the AIW.

    On open point-to-point stages (when ``end_barrier_path`` carries
    ``finish_wp_idx`` / ``finish_pos``), ``xfinish.gmt`` is placed at the
    stage's finish line instead of ``wp[0]`` so a standing-start 1-lap race
    (100% distance, 1 lap) completes Lap 1 and records the stage finish time
    upon crossing the finish line.
    """
    if not aiw_path or not os.path.isfile(aiw_path):
        return 0
    import gmt_gtr2

    with open(aiw_path, encoding="utf-8", errors="replace") as f:
        txt = f.read()
    main_wps = []   # (pos, perp, half_w, sector)
    pit_pts = []    # (x, y, z)
    for blk in txt.split("wp_pos=")[1:]:
        pm = re.match(r"\(([-\d.]+),([-\d.]+),([-\d.]+)\)", blk)
        if not pm:
            continue
        pos = tuple(float(v) for v in pm.groups())
        if "wp_branchID=(1)" in blk:
            pit_pts.append(pos)
            continue
        if "wp_branchID=(0)" not in blk:
            continue
        rm = re.search(r"wp_perp=\(([-\d.]+),([-\d.]+),([-\d.]+)\)", blk)
        wm = re.search(r"wp_width=\(([-\d.]+),([-\d.]+),", blk)
        sm = re.search(r"wp_score=\((\d+),", blk)
        perp = tuple(float(v) for v in rm.groups()) if rm else (1.0, 0.0, 0.0)
        half = max(float(wm.group(1)), float(wm.group(2))) if wm else 6.0
        sec = int(sm.group(1)) if sm else -1
        main_wps.append((pos, perp, half, sec))

    n = len(main_wps)
    if n < 3:
        return 0

    sec_idx = {}
    for i, (_pos, _perp, _half, sec) in enumerate(main_wps):
        if sec in (0, 1, 2) and sec not in sec_idx:
            sec_idx[sec] = i

    xfinish_idx = sec_idx.get(0, 0)
    is_open_finish = False
    if end_barrier_path and os.path.isfile(end_barrier_path):
        try:
            eb = json.load(open(end_barrier_path, "r", encoding="utf-8"))
        except Exception:
            eb = {}
        f_idx = eb.get("finish_wp_idx")
        if f_idx is not None and 0 <= int(f_idx) < n:
            xfinish_idx = int(f_idx)
            is_open_finish = True
        elif eb.get("finish_pos"):
            fp = eb["finish_pos"]
            xfinish_idx = min(
                range(n),
                key=lambda k: (main_wps[k][0][0] - fp[0]) ** 2
                + (main_wps[k][0][2] - fp[2]) ** 2,
            )
            is_open_finish = True

    targets = (
        ("xfinish", xfinish_idx),
        ("xsector1", sec_idx.get(1, n // 3)),
        ("xsector2", sec_idx.get(2, (2 * n) // 3)),
    )
    main_pos_half = [(pos, half) for pos, _perp, half, _sec in main_wps]

    def _write_gate_at(name, pos, perp, half, exclude_idx, widen_pits=False):
        x, y, z = pos
        px, _py, pz = perp
        plen = (px * px + pz * pz) ** 0.5 or 1.0
        px, pz = px / plen, pz / plen
        fx, fz = -pz, px
        left_w = max(20.0, half + 10.0)
        right_w = max(20.0, half + 10.0)
        if widen_pits and pit_pts:
            for lx, ly, lz in pit_pts:
                if abs(ly - y) > 2.0:
                    continue
                dx, dz = lx - x, lz - z
                if abs(dx * fx + dz * fz) <= 30.0:
                    lat = dx * px + dz * pz
                    if lat < 0.0:
                        left_w = max(left_w, min(60.0, abs(lat) + 12.0))
                    else:
                        right_w = max(right_w, min(60.0, abs(lat) + 12.0))
        left_w, right_w, height, below = _safe_gate_dims(
            pos, (px, 0.0, pz), main_pos_half, left_w, right_w, 15.0, 3.0,
            min_w=max(2.5, half + 1.0), exclude_idx=exclude_idx, exclude_span=max(6, n // 30),
        )
        corners = _pit_gate_corners(
            pos, (px, 0.0, pz),
            left_width=left_w, right_width=right_w, below=below, height=height,
        )
        with open(os.path.join(gmts_dir, name + ".gmt"), "wb") as f:
            f.write(gmt_gtr2.make_quad_gtr2_gmt(name, corners, "_invisible.dds"))

    written = 0
    for name, idx in targets:
        pos, perp, half, _sec = main_wps[idx]
        _write_gate_at(
            name, pos, perp, half, exclude_idx=idx,
            widen_pits=(name == "xfinish" and not is_open_finish),
        )
        written += 1
    return written


def stage_pit_gates(gmt_dir, aiw_path):
    """Stage GTR2's required xpitin.gmt and xpitout.gmt trigger gates."""
    import gmt_gtr2

    main_wps = []   # (pos, half_w)
    pit_wps = []    # (pos, perp)
    pit_boxes = []  # (x, y, z)
    if aiw_path and os.path.isfile(aiw_path):
        with open(aiw_path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
        for pm in re.finditer(r"PitPos=\(([-\d.]+),([-\d.]+),([-\d.]+)\)", txt):
            pit_boxes.append(tuple(float(v) for v in pm.groups()))
        blocks = txt.split("wp_pos=")[1:]
        for blk in blocks:
            pm = re.match(r"\(([-\d.]+),([-\d.]+),([-\d.]+)\)", blk)
            if not pm:
                continue
            pos = tuple(float(v) for v in pm.groups())
            if "wp_branchID=(1)" in blk:
                rm = re.search(r"wp_perp=\(([-\d.]+),([-\d.]+),([-\d.]+)\)", blk)
                if rm:
                    perp = tuple(float(v) for v in rm.groups())
                    pit_wps.append((pos, perp))
            elif "wp_branchID=(0)" in blk:
                wm = re.search(r"wp_width=\(([-\d.]+),([-\d.]+),", blk)
                half = max(float(wm.group(1)), float(wm.group(2))) if wm else 4.0
                main_wps.append((pos, half))

    def _same_level_main_dist(pos):
        if not main_wps:
            return 999.0
        px, py, pz = pos
        best = 999.0
        for (mx, my, mz), mhalf in main_wps:
            if abs(my - py) <= 2.0:
                d = ((mx - px) ** 2 + (mz - pz) ** 2) ** 0.5 - mhalf
                if d < best:
                    best = d
        return best

    if len(pit_wps) >= 2:
        in_idx, out_idx = 0, len(pit_wps) - 1
        if pit_boxes and len(pit_wps) >= 4:
            box_idxs = [
                min(
                    range(len(pit_wps)),
                    key=lambda j: (pit_wps[j][0][0] - bx) ** 2
                    + (pit_wps[j][0][2] - bz) ** 2
                    + 9.0 * (pit_wps[j][0][1] - by) ** 2,
                )
                for bx, by, bz in pit_boxes
            ]
            b_lo, b_hi = min(box_idxs), max(box_idxs)
            in_cands = list(range(0, b_lo + 1))
            clear_in = [j for j in in_cands if _same_level_main_dist(pit_wps[j][0]) >= 2.0]
            if clear_in:
                pref_in = max(0, b_lo - 2)
                in_idx = min(clear_in, key=lambda j: abs(j - pref_in))
            elif in_cands:
                in_idx = max(in_cands, key=lambda j: _same_level_main_dist(pit_wps[j][0]))
            out_cands = list(range(b_hi, len(pit_wps)))
            clear_out = [j for j in out_cands if _same_level_main_dist(pit_wps[j][0]) >= 2.0]
            if clear_out:
                pref_out = min(len(pit_wps) - 1, b_hi + 2)
                out_idx = min(clear_out, key=lambda j: abs(j - pref_out))
            elif out_cands:
                out_idx = max(out_cands, key=lambda j: _same_level_main_dist(pit_wps[j][0]))
            if out_idx <= in_idx and len(pit_wps) >= 2:
                in_idx, out_idx = 0, len(pit_wps) - 1
        in_pos, in_perp = pit_wps[in_idx]
        out_pos, out_perp = pit_wps[out_idx]
    elif pit_wps:
        in_pos, in_perp = pit_wps[0]
        out_pos, out_perp = pit_wps[0]
    else:
        in_pos, in_perp = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)
        out_pos, out_perp = (0.0, 0.0, 10.0), (1.0, 0.0, 0.0)

    blocks = []
    for name, pos, perp in (("xpitin", in_pos, in_perp),
                            ("xpitout", out_pos, out_perp)):
        lw, rw, height, below = _safe_gate_dims(
            pos, perp, main_wps, 8.0, 8.0, 8.0, 1.0, min_w=1.8,
        )
        corners = _pit_gate_corners(
            pos, perp, left_width=lw, right_width=rw, height=height, below=below,
        )
        with open(os.path.join(gmt_dir, name + ".gmt"), "wb") as f:
            f.write(gmt_gtr2.make_quad_gtr2_gmt(name, corners, "_invisible.dds"))
        blocks.append(
            "Instance=%s\n"
            "{\n"
            "  Render=False Change=False\n"
            "  MeshFile=%s.gmt CollTarget=True HATTarget=False\n"
            "  Response=VEHICLE,PITSTOP\n"
            "}\n" % (name, name)
        )
    return blocks


def _extract_gtr2_mas_entry(gtr_path, member_name):
    """Extract a single zlib-compressed member from an unencrypted GTR2 .gtr archive."""
    if not gtr_path or not os.path.isfile(gtr_path):
        return None
    try:
        with open(gtr_path, "rb") as f:
            d = f.read()
        if len(d) < 24 or d[:10] != b"GMOTORMAS1":
            return None
        count = struct.unpack_from("<I", d, 16)[0]
        data_start = 24 + count * 256
        want = member_name.upper()
        for i in range(count):
            off = 24 + i * 256
            if off + 256 > len(d):
                break
            e = d[off:off + 256]
            pos, usz, zsz = struct.unpack_from("<III", e, 4)
            nm = e[16:128].split(b"\x00", 1)[0].decode("ascii", errors="ignore").upper()
            if nm == want:
                blob = zlib.decompress(d[data_start + pos:data_start + pos + zsz])
                if len(blob) == usz:
                    return blob
    except Exception:
        return None
    return None


def _write_fallback_rw_barrier_dds(path):
    """Write a valid 64x64 DX9 DXT1 mipmapped white/red barrier fallback DDS.

    Top half (v in [0, 0.5]) is white, bottom half (v in [0.5, 1.0]) is red,
    matching the exact UV layout of GTR2's stock Monza TYREWALL2.DDS.
    """
    def _rgb565(r, g, b):
        return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)

    w_col = _rgb565(232, 232, 232)
    r_col = _rgb565(198, 28, 28)
    m_col = _rgb565(215, 130, 130)
    white_blk = struct.pack("<HHI", w_col, w_col, 0)
    red_blk = struct.pack("<HHI", r_col, r_col, 0)
    mix_blk = struct.pack("<HHI", m_col, m_col, 0)

    size = 64
    mips = 7  # 64, 32, 16, 8, 4, 2, 1
    h = bytearray(128)
    h[0:4] = b"DDS "
    struct.pack_into("<I", h, 4, 124)
    struct.pack_into("<I", h, 8, 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000 | 0x80000)
    struct.pack_into("<I", h, 12, size)
    struct.pack_into("<I", h, 16, size)
    struct.pack_into("<I", h, 20, (size // 4) * (size // 4) * 8)
    struct.pack_into("<I", h, 28, mips)
    struct.pack_into("<I", h, 76, 32)
    struct.pack_into("<I", h, 80, 0x4)
    h[84:88] = b"DXT1"
    struct.pack_into("<I", h, 108, 0x8 | 0x1000 | 0x400000)

    body = bytearray()
    cur = size
    for _ in range(mips):
        bw = max(1, (cur + 3) // 4)
        bh = max(1, (cur + 3) // 4)
        for by in range(bh):
            blk = (white_blk if by < bh // 2 else red_blk) if bh >= 2 else mix_blk
            body.extend(blk * bw)
        cur = max(1, cur // 2)
    with open(path, "wb") as f:
        f.write(bytes(h))
        f.write(bytes(body))


def stage_end_barrier_texture(maps_dir, gtr2_locations=()):
    """Stage stock GTR2 white-red tyre barrier texture (Monza TYREWALL2.DDS)."""
    dst = os.path.join(maps_dir, END_BARRIER_TEXTURE)
    if os.path.isfile(dst):
        return END_BARRIER_TEXTURE, "cached"

    candidates = []
    for root in gtr2_locations:
        if not root:
            continue
        r = os.path.abspath(root)
        candidates.extend((
            os.path.join(r, "Monza", "Monzamap.gtr"),
            os.path.join(r, "GameData", "Locations", "Monza", "Monzamap.gtr"),
        ))
    for gtr_path in candidates:
        blob = _extract_gtr2_mas_entry(gtr_path, "TYREWALL2.DDS")
        if blob and blob[:4] == b"DDS ":
            with open(dst, "wb") as f:
                f.write(blob)
            return END_BARRIER_TEXTURE, "GTR2 Monza/Monzamap.gtr (TYREWALL2.DDS)"

    _write_fallback_rw_barrier_dds(dst)
    return END_BARRIER_TEXTURE, "procedural fallback"


def stage_end_barrier(gmt_dir, maps_dir, barrier_json_path, gtr2_locations=()):
    """Stage a visual GTR2 white-red tyre barrier + invisible undrivable wall.

    Placed ~50 m past the finish line on open point-to-point stages so players
    see a clear racing barrier across the road and cannot drive off the end of
    the track geometry into the void.
    """
    if not barrier_json_path or not os.path.isfile(barrier_json_path):
        return [], None
    import gmt_gtr2

    with open(barrier_json_path, "r", encoding="utf-8") as f:
        spec = json.load(f)
    pos = spec.get("pos")
    fwd = spec.get("fwd")
    right = spec.get("right")
    if not (pos and fwd and right):
        return [], None

    cx, cy, cz = float(pos[0]), float(pos[1]), float(pos[2])
    fx, fz = float(fwd[0]), float(fwd[1])
    flen = (fx * fx + fz * fz) ** 0.5 or 1.0
    fx, fz = fx / flen, fz / flen
    rx, rz = float(right[0]), float(right[1])
    rlen = (rx * rx + rz * rz) ** 0.5 or 1.0
    rx, rz = rx / rlen, rz / rlen

    road_l = max(2.5, float(spec.get("road_l", 3.5)))
    road_r = max(2.5, float(spec.get("road_r", 3.5)))

    tex_name, tex_src = stage_end_barrier_texture(maps_dir, gtr2_locations=gtr2_locations)

    # Visual 3D segmented white-and-red tyre barrier spanning road + shoulders
    left_span = max(road_l + 3.5, 6.5)
    right_span = max(road_r + 3.5, 6.5)
    total_w = left_span + right_span
    seg_count = max(6, int(round(total_w / 1.5)))
    seg_w = total_w / float(seg_count)
    half_depth = 0.55   # 1.10 m deep tyre stack
    y_bot = cy - 0.20   # sunk 20 cm so no floating gap on cambered roads
    y_top = cy + 1.05   # 1.05 m visible barrier height

    verts = []
    vnorms = []
    uvs = []
    tris = []

    def _add_quad(p0, p1, p2, p3, want_n, uv0, uv1, uv2, uv3):
        base = len(verts)
        verts.extend((p0, p1, p2, p3))
        vnorms.extend((want_n, want_n, want_n, want_n))
        uvs.extend((uv0, uv1, uv2, uv3))
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = -(uy * vz - uz * vy)
        ny = -(uz * vx - ux * vz)
        nz = -(ux * vy - uy * vx)
        if nx * want_n[0] + ny * want_n[1] + nz * want_n[2] >= 0.0:
            tris.extend(((base, base + 1, base + 2), (base, base + 2, base + 3)))
        else:
            tris.extend(((base, base + 2, base + 1), (base, base + 3, base + 2)))

    def _pt(lat, along, y):
        return (cx + rx * lat + fx * along, y, cz + rz * lat + fz * along)

    n_front = (-fx, 0.0, -fz)
    n_back = (fx, 0.0, fz)
    n_up = (0.0, 1.0, 0.0)
    n_left = (-rx, 0.0, -rz)
    n_right = (rx, 0.0, rz)

    for si in range(seg_count):
        lat0 = -left_span + si * seg_w
        lat1 = lat0 + seg_w
        is_white = (si % 2 == 0)
        # GTR2 Monza TYREWALL2.DDS UV regions:
        #   left half (u=0.01..0.44): 5 stacked tyre treads (v=0.02..0.47 white, 0.52..0.97 red)
        #   right half (u=0.47..0.98): tyre ring tops (v=0.02..0.47 white, 0.52..0.97 red)
        v0, v1 = (0.02, 0.47) if is_white else (0.52, 0.97)
        u_t0, u_t1 = 0.01, 0.44
        u_r0, u_r1 = 0.47, 0.98

        flb = _pt(lat0, -half_depth, y_bot)
        frb = _pt(lat1, -half_depth, y_bot)
        frt = _pt(lat1, -half_depth, y_top)
        flt = _pt(lat0, -half_depth, y_top)

        blb = _pt(lat0, +half_depth, y_bot)
        brb = _pt(lat1, +half_depth, y_bot)
        brt = _pt(lat1, +half_depth, y_top)
        blt = _pt(lat0, +half_depth, y_top)

        # Front face (facing approaching cars): u along height (5 stacked tyres), v along width
        _add_quad(flb, frb, frt, flt, n_front,
                  (u_t0, v0), (u_t0, v1), (u_t1, v1), (u_t1, v0))
        # Back face
        _add_quad(brb, blb, blt, brt, n_back,
                  (u_t0, v0), (u_t0, v1), (u_t1, v1), (u_t1, v0))
        # Top face (tyre rings)
        _add_quad(flt, frt, brt, blt, n_up,
                  (u_r0, v0), (u_r0, v1), (u_r1, v1), (u_r1, v0))
        if si == 0:
            _add_quad(blb, flb, flt, blt, n_left,
                      (u_t0, v0), (u_t0, v1), (u_t1, v1), (u_t1, v0))
        if si == seg_count - 1:
            _add_quad(frb, brb, brt, frt, n_right,
                      (u_t0, v0), (u_t0, v1), (u_t1, v1), (u_t1, v0))

    vis_bytes = gmt_gtr2.make_mesh_gtr2_gmt(
        "end_barrier_vis", verts, vnorms, uvs, tris,
        texture=tex_name, mat_name="twall_end_barrier",
        include_faces=False,
        diffuse=(0.88, 0.88, 0.88, 1.0),
        ambient=(0.65, 0.65, 0.65, 1.0),
        lod_out=800.0,
    )
    with open(os.path.join(gmt_dir, "end_barrier_vis.gmt"), "wb") as f:
        f.write(vis_bytes)

    # Invisible undrivable collision wall at the front face of the visual barrier,
    # spanning +/-28 m laterally and -3..+6 m vertically so no car can pass or jump it.
    wall_half_w = max(28.0, left_span + 15.0, right_span + 15.0)
    wall_corners = (
        _pt(-wall_half_w, -half_depth, cy - 3.0),
        _pt(+wall_half_w, -half_depth, cy - 3.0),
        _pt(+wall_half_w, -half_depth, cy + 6.0),
        _pt(-wall_half_w, -half_depth, cy + 6.0),
    )
    wall_bytes = gmt_gtr2.make_quad_gtr2_gmt(
        "end_barrier_wall", wall_corners,
        texture="_invisible.dds", mat_name="cwal_end_barrier",
    )
    with open(os.path.join(gmt_dir, "end_barrier_wall.gmt"), "wb") as f:
        f.write(wall_bytes)

    blocks = [
        "Instance=end_barrier_vis\n"
        "{\n"
        "  MeshFile=end_barrier_vis.gmt CollTarget=False HATTarget=False"
        " LODIn=(0.0) LODOut=(800.0) ShadowReceiver=False\n"
        "}\n",
        "Instance=end_barrier_wall\n"
        "{\n"
        "  Render=False Change=False\n"
        "  MeshFile=end_barrier_wall.gmt CollTarget=True HATTarget=False\n"
        "}\n",
    ]
    info = {
        "width_m": round(total_w, 1),
        "segments": seg_count,
        "offset_m": round(float(spec.get("s_barrier", 0.0)) - float(spec.get("s_finish", 0.0)), 1),
        "texture_source": tex_src,
    }
    return blocks, info


def _encode_dxt1_mip_blocks(rgb):
    """Encode an (H, W, 3) uint8 RGB image to opaque DX9 DXT1 4x4 blocks."""
    import numpy as np

    h, w = rgb.shape[:2]
    pad_h = ((h + 3) // 4) * 4
    pad_w = ((w + 3) // 4) * 4
    if pad_h != h or pad_w != w:
        padded = np.empty((pad_h, pad_w, 3), dtype=np.uint8)
        padded[:h, :w] = rgb
        padded[h:, :w] = rgb[h - 1:h, :w]
        padded[:, w:] = padded[:, w - 1:w]
        rgb = padded

    bh, bw = pad_h // 4, pad_w // 4
    blocks = rgb.reshape(bh, 4, bw, 4, 3).transpose(0, 2, 1, 3, 4).reshape(bh * bw, 16, 3)
    bf = blocks.astype(np.float32)

    lum = bf[:, :, 0] * 0.299 + bf[:, :, 1] * 0.587 + bf[:, :, 2] * 0.114
    i_max = np.argmax(lum, axis=1)
    i_min = np.argmin(lum, axis=1)
    n_blk = bh * bw
    row = np.arange(n_blk)
    p_hi = blocks[row, i_max]
    p_lo = blocks[row, i_min]

    def _to565(c):
        return (
            ((c[:, 0].astype(np.uint16) >> 3) << 11)
            | ((c[:, 1].astype(np.uint16) >> 2) << 5)
            | (c[:, 2].astype(np.uint16) >> 3)
        )

    def _from565(c):
        r = ((c >> 11) & 0x1F).astype(np.float32)
        g = ((c >> 5) & 0x3F).astype(np.float32)
        b = (c & 0x1F).astype(np.float32)
        r = r * (255.0 / 31.0)
        g = g * (255.0 / 63.0)
        b = b * (255.0 / 31.0)
        return np.stack((r, g, b), axis=-1)

    c0 = _to565(p_hi)
    c1 = _to565(p_lo)
    # Guarantee opaque 4-color mode (c0 > c1) wherever two distinct endpoints exist.
    swap = c0 < c1
    if np.any(swap):
        tmp = c0[swap].copy()
        c0[swap] = c1[swap]
        c1[swap] = tmp

    pal0 = _from565(c0)
    pal1 = _from565(c1)
    pal2 = (2.0 * pal0 + pal1) * (1.0 / 3.0)
    pal3 = (pal0 + 2.0 * pal1) * (1.0 / 3.0)
    pal = np.stack((pal0, pal1, pal2, pal3), axis=1)  # (N, 4, 3)

    diff = bf[:, :, None, :] - pal[:, None, :, :]
    dist2 = np.sum(diff * diff, axis=3)  # (N, 16, 4)
    best = np.argmin(dist2, axis=2).astype(np.uint32)
    same = (c0 == c1)
    if np.any(same):
        best[same] = 0

    shifts = (np.arange(16, dtype=np.uint32) * 2)[None, :]
    bits = np.bitwise_or.reduce(best << shifts, axis=1)

    out = np.empty((n_blk, 8), dtype=np.uint8)
    out[:, 0:2] = c0.view(np.uint8).reshape(n_blk, 2)
    out[:, 2:4] = c1.view(np.uint8).reshape(n_blk, 2)
    out[:, 4:8] = bits.view(np.uint8).reshape(n_blk, 4)
    return out.tobytes()


def _write_finish_line_dds(path):
    """Write a 256x256 mipmapped DX9 DXT1 checkered road finish line DDS.

    High-contrast 4-row x 16-column black/white checkerboard framed by crisp
    white leading and trailing edge lines so the painted road finish line reads
    clearly from a distance on tarmac.
    """
    import numpy as np

    size = 256
    img = np.zeros((size, size, 3), dtype=np.uint8)
    white = np.array([242, 242, 242], dtype=np.uint8)
    black = np.array([22, 22, 22], dtype=np.uint8)

    # 4 rows (y=12..243, 58px per row) x 16 columns (16px per col) checkerboard
    yy, xx = np.mgrid[0:size, 0:size]
    row_idx = np.clip((yy - 12) // 58, 0, 3)
    col_idx = xx // 16
    chk = ((row_idx + col_idx) & 1) == 0
    img[chk] = white
    img[~chk] = black

    # Crisp solid white leading and trailing edge borders
    img[:12, :] = white
    img[244:, :] = white

    mips = 9  # 256, 128, 64, 32, 16, 8, 4, 2, 1
    h = bytearray(128)
    h[0:4] = b"DDS "
    struct.pack_into("<I", h, 4, 124)
    struct.pack_into("<I", h, 8, 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000 | 0x80000)
    struct.pack_into("<I", h, 12, size)
    struct.pack_into("<I", h, 16, size)
    struct.pack_into("<I", h, 20, (size // 4) * (size // 4) * 8)
    struct.pack_into("<I", h, 28, mips)
    struct.pack_into("<I", h, 76, 32)
    struct.pack_into("<I", h, 80, 0x4)
    h[84:88] = b"DXT1"
    struct.pack_into("<I", h, 108, 0x8 | 0x1000 | 0x400000)

    body = bytearray()
    cur = img
    for _ in range(mips):
        body.extend(_encode_dxt1_mip_blocks(cur))
        if cur.shape[0] > 1 and cur.shape[1] > 1:
            nh, nw = cur.shape[0] // 2, cur.shape[1] // 2
            cur = cur.reshape(nh, 2, nw, 2, 3).mean(axis=(1, 3)).astype(np.uint8)
        else:
            break

    with open(path, "wb") as f:
        f.write(bytes(h))
        f.write(bytes(body))


def stage_end_finish(gmt_dir, maps_dir, barrier_json_path):
    """Stage a clearly visible checkered finish line painted on the road surface.

    Emitted on non-last sliced stages (``show_finish_line=True``) right at the
    ``xfinish`` timing trigger plane (no gantry), following road camber with
    plenty of paved runoff before the end barrier.
    """
    if not barrier_json_path or not os.path.isfile(barrier_json_path):
        return [], None
    with open(barrier_json_path, "r", encoding="utf-8") as f:
        spec = json.load(f)
    if not spec.get("show_finish_line"):
        return [], None
    fpos = spec.get("finish_pos")
    ffwd = spec.get("finish_fwd")
    fright = spec.get("finish_right")
    if not (fpos and ffwd and fright):
        return [], None
    import gmt_gtr2

    cx, cy, cz = float(fpos[0]), float(fpos[1]), float(fpos[2])
    fx, fz = float(ffwd[0]), float(ffwd[1])
    flen = (fx * fx + fz * fz) ** 0.5 or 1.0
    fx, fz = fx / flen, fz / flen
    rx, rz = float(fright[0]), float(fright[1])
    rlen = (rx * rx + rz * rz) ** 0.5 or 1.0
    rx, rz = rx / rlen, rz / rlen

    road_l = max(2.5, float(spec.get("finish_road_l", 3.5)))
    road_r = max(2.5, float(spec.get("finish_road_r", 3.5)))
    y_left = float(spec.get("finish_y_left", cy))
    y_right = float(spec.get("finish_y_right", cy))

    tex_path = os.path.join(maps_dir, END_FINISH_TEXTURE)
    if not os.path.isfile(tex_path):
        _write_finish_line_dds(tex_path)

    verts, vnorms, uvs, tris = [], [], [], []

    def _add_quad(p0, p1, p2, p3, want_n, uv0, uv1, uv2, uv3):
        base = len(verts)
        verts.extend((p0, p1, p2, p3))
        vnorms.extend((want_n, want_n, want_n, want_n))
        uvs.extend((uv0, uv1, uv2, uv3))
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = -(uy * vz - uz * vy)
        ny = -(uz * vx - ux * vz)
        nz = -(ux * vy - uy * vx)
        if nx * want_n[0] + ny * want_n[1] + nz * want_n[2] >= 0.0:
            tris.extend(((base, base + 1, base + 2), (base, base + 2, base + 3)))
        else:
            tris.extend(((base, base + 2, base + 1), (base, base + 3, base + 2)))

    def _pt(lat, along, y):
        return (cx + rx * lat + fx * along, y, cz + rz * lat + fz * along)

    n_up = (0.0, 1.0, 0.0)

    # Checkered finish line painted across the tarmac (2 cambered halves, +4.5 cm above road)
    strip_l = -(road_l + 0.35)
    strip_r = +(road_r + 0.35)
    half_d = 1.50
    lift = 0.045
    yl = y_left + lift
    yc = cy + lift
    yr = y_right + lift
    _add_quad(
        _pt(strip_l, -half_d, yl), _pt(0.0, -half_d, yc),
        _pt(0.0, +half_d, yc), _pt(strip_l, +half_d, yl),
        n_up, (0.0, 1.0), (0.5, 1.0), (0.5, 0.0), (0.0, 0.0),
    )
    _add_quad(
        _pt(0.0, -half_d, yc), _pt(strip_r, -half_d, yr),
        _pt(strip_r, +half_d, yr), _pt(0.0, +half_d, yc),
        n_up, (0.5, 1.0), (1.0, 1.0), (1.0, 0.0), (0.5, 0.0),
    )

    vis_bytes = gmt_gtr2.make_mesh_gtr2_gmt(
        "end_finish_vis", verts, vnorms, uvs, tris,
        texture=END_FINISH_TEXTURE, mat_name="fgan_end_finish",
        include_faces=False,
        diffuse=(0.92, 0.92, 0.92, 1.0),
        ambient=(0.72, 0.72, 0.72, 1.0),
        lod_out=1000.0,
    )
    with open(os.path.join(gmt_dir, "end_finish_vis.gmt"), "wb") as f:
        f.write(vis_bytes)

    blocks = [
        "Instance=end_finish_vis\n"
        "{\n"
        "  MeshFile=end_finish_vis.gmt CollTarget=False HATTarget=False"
        " LODIn=(0.0) LODOut=(1000.0) ShadowReceiver=False\n"
        "}\n",
    ]
    info = {
        "width_m": round(strip_r - strip_l, 1),
        "s_finish": round(float(spec.get("s_finish", 0.0)), 1),
    }
    return blocks, info


def gdb_bump_amp_lines(use_default_road_bump_amp):
    """Return optional .gdb RoadBumpAmp/RumbleBumpAmp override lines."""
    if use_default_road_bump_amp:
        return ""
    return "\n  RoadBumpAmp = 0.000\n  RumbleBumpAmp = 0.000"


def trk_direct_light_block(level):
    """Return optional .trk Light=FDirect01 block when level > 0 (0 disables)."""
    n = int(level or 0)
    if n <= 0:
        return ""
    return (
        "\n\nLight=FDirect01\n"
        "{\n"
        "  Type=Directional Color=(%d, %d, %d) Dir=(0.5, -0.9, 0.5)\n"
        "}" % (n, n, n)
    )


# Hard cap on total Instance= blocks emitted into a GTR2 .trk scene file.
# Leaves headroom below GTR2's ~4096 instance threshold for skyboxi + sky
# sub-instances, pit/timing gates, end barriers, vehicles, and pit crews.
MAX_TRK_INSTANCES = 3800
RESERVED_TRK_INSTANCES = 20


def apply_instance_budget(exported, max_instances=MAX_TRK_INSTANCES,
                          reserved=RESERVED_TRK_INSTANCES,
                          max_group_size=8):
    """Keep total .trk Instance= count within ``max_instances - reserved``.

    When ``len(exported)`` is already within budget, every row stays a normal
    1-MeshFile Instance= block unchanged.

    When a heavy track exceeds the budget:
      1. Protected instances (physical/collidable, timing gates, hidden,
         shadow casters, and shadow receivers) always remain standalone.
      2. Static visual-only rows (``render=True``, ``physical=False``,
         ``timing=False``, no shadow caster/receiver) are grouped losslessly
         into multi-MeshFile ``Instance=`` blocks sharing ``(blend, material,
         lod_range)`` (smallest radius first, up to ``max_group_size`` GMTs per
         instance; relaxing the material match if still over budget).
      3. Only if even grouped instances still exceed the budget (extreme
         >30,000-GMT scenes), the smallest non-physical visual-only props are
         dropped as a last resort.

    Returns ``(entries, kept_rows, stats)`` where each entry is
    ``{"rows": [row, ...], "grouped": bool}`` and ``kept_rows`` is the flat
    list of every row retained in the scene.
    """
    budget = max(1, int(max_instances) - int(reserved))
    total = len(exported)
    if total <= budget:
        entries = [{"rows": [r], "grouped": False} for r in exported]
        return entries, list(exported), {
            "total_gmts": total,
            "instances": total,
            "grouped_gmts": 0,
            "grouped_instances": 0,
            "dropped_gmts": 0,
            "budget": budget,
        }

    def _is_groupable(r):
        return (
            bool(r.get("render", True))
            and not bool(r.get("physical"))
            and not bool(r.get("timing"))
            and not r.get("shadow")
            and not bool(r.get("shadow_receiver"))
        )

    def _pack(rows_in, key_fn, grp_limit):
        excess = len(rows_in) - budget
        if excess <= 0:
            return [{"rows": [r], "grouped": False} for r in rows_in], 0, 0
        # Collect indices of groupable rows in buckets; group smallest first.
        buckets = {}
        for idx, r in enumerate(rows_in):
            if _is_groupable(r):
                buckets.setdefault(key_fn(r), []).append(idx)
        # Build candidate groups of 2..grp_limit from smallest-radius buckets first.
        groups_by_anchor = {}
        consumed = set()
        # Sort buckets so largest savings (most tiny items) are grouped first.
        for bkey in sorted(
            buckets,
            key=lambda k: (
                -len(buckets[k]),
                sum(float(rows_in[i].get("radius", 0.0) or 0.0) for i in buckets[k]),
            ),
        ):
            if excess <= 0:
                break
            idxs = sorted(
                buckets[bkey],
                key=lambda i: (
                    float(rows_in[i].get("radius", 0.0) or 0.0),
                    int(rows_in[i].get("tris", 0) or 0),
                    i,
                ),
            )
            pos = 0
            while pos + 1 < len(idxs) and excess > 0:
                take = min(grp_limit, len(idxs) - pos, excess + 1)
                chunk = idxs[pos:pos + take]
                pos += take
                anchor = chunk[0]
                groups_by_anchor[anchor] = [rows_in[i] for i in chunk]
                consumed.update(chunk)
                excess -= (len(chunk) - 1)

        out_entries = []
        grouped_gmts = 0
        grouped_insts = 0
        for idx, r in enumerate(rows_in):
            if idx in groups_by_anchor:
                grp = groups_by_anchor[idx]
                out_entries.append({"rows": grp, "grouped": True})
                grouped_gmts += len(grp)
                grouped_insts += 1
            elif idx not in consumed:
                out_entries.append({"rows": [r], "grouped": False})
        return out_entries, grouped_gmts, grouped_insts

    # Pass 1: group same-material, same-LOD static visual scenery (up to 8/inst).
    entries, g_gmts, g_insts = _pack(
        exported,
        lambda r: (
            bool(r.get("blend")),
            str(r.get("material") or ""),
            gtr2_lod_range(r.get("_meta"), r),
        ),
        max(2, int(max_group_size)),
    )

    # Pass 2: if still over budget, relax material key and allow up to 16/inst.
    if len(entries) > budget:
        entries, g_gmts, g_insts = _pack(
            exported,
            lambda r: (
                bool(r.get("blend")),
                gtr2_lod_range(r.get("_meta"), r),
            ),
            max(16, int(max_group_size) * 2),
        )

    # Pass 3 (last resort): drop smallest non-physical visual entries if still over.
    dropped = 0
    if len(entries) > budget:
        excess = len(entries) - budget
        droppable = [
            i for i, e in enumerate(entries)
            if all(_is_groupable(r) for r in e["rows"])
        ]
        droppable.sort(
            key=lambda i: (
                max(float(r.get("radius", 0.0) or 0.0) for r in entries[i]["rows"]),
                sum(int(r.get("tris", 0) or 0) for r in entries[i]["rows"]),
                i,
            )
        )
        drop_set = set(droppable[:excess])
        kept_entries = []
        for i, e in enumerate(entries):
            if i in drop_set:
                dropped += len(e["rows"])
            else:
                kept_entries.append(e)
        entries = kept_entries

    kept_rows = [r for e in entries for r in e["rows"]]
    return entries, kept_rows, {
        "total_gmts": total,
        "instances": len(entries),
        "grouped_gmts": g_gmts,
        "grouped_instances": g_insts,
        "dropped_gmts": dropped,
        "budget": budget,
    }


def gmt_face_keep_set(exported, far_offroad=(), mode="baked_and_cars"):
    """Return lowercased GMT basenames that must keep CPU FaceData/NormalData.

    GTR2 uses per-GMT FaceData/NormalData for:
      - physics/HAT collision (``CollTarget=True`` / ``HATTarget=True``),
      - timing gate crossings (``timing=True``),
      - live ``ShadowCaster`` geometry in ``baked`` / ``baked_and_cars`` /
        ``full`` modes (e.g. overhead bridges casting dynamic shadows onto
        cars, or full track casters), and
      - projected shadow clipping onto ``ShadowReceiver=True`` road/ground
        surfaces in ``baked_and_cars`` / ``full`` modes (for live car shadows
        on visual-only AC road/kerb meshes).

    In ``baked`` mode, visual-only road/ground surfaces are stripped while
    live overhead bridge casters keep FaceData so cars darken under bridges.
    In ``off`` mode, FaceData/NormalData is kept only on collidable/physical
    and timing GMTs.
    """
    keep_receivers = mode in ("baked_and_cars", "full")
    keep_casters = mode in ("baked", "baked_and_cars", "full")
    far = {name.lower() for name in far_offroad}
    keep = {
        row["gmt"].lower()
        for row in exported
        if (
            (row.get("physical") or (keep_receivers and row.get("shadow_receiver")))
            and row["gmt"].lower() not in far
        )
        or row.get("timing")
        or (keep_casters and row.get("shadow") is not None)
    }
    keep.update({"xfinish.gmt", "xsector1.gmt", "xsector2.gmt",
                 "xpitin.gmt", "xpitout.gmt", "skyboxi.gmt",
                 "end_barrier_wall.gmt"})
    return keep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir", help="out/<track> from convert_track.py")
    ap.add_argument("--minimal", action="store_true",
                    help="diagnostic: only collidable meshes, no scenery")
    ap.add_argument("--ambient", type=int, default=165,
                    help="daytime ambient colour level, 0-255")
    ap.add_argument("--sun", type=int, default=255,
                    help="daytime directional light level, 0-255")
    ap.add_argument("--hour", default=None,
                    help="alias for --track-time (time of day for every session, e.g. 08:00)")
    ap.add_argument("--track-time", default=None,
                    help="default session start time in HH:MM (default 08:00 from ac2gtr2.ini; sets .gdb session start on July 1 at Spa-Francorchamps latitude 50.44 N and drives baked shadow sun angle)")
    ap.add_argument("--install", default=None,
                    help="GTR2 GameData\\Locations folder to copy into")
    ap.add_argument("--preview",
                    help="AC track map or UI preview image for GTR2 menu/loading screens")
    ap.add_argument("--texconv", default=None,
                    help="path to texconv.exe for converting menu images (defaults to bundled dist texconv.exe)")
    ap.add_argument("--road-smoothness", type=float, default=None,
                    help="road surface smoothing in [0.0, 1.0] mapped uniformly to sigma in [0m, 8m] (0 disables, 0.25 -> 2m default, 1.0 -> 8m max; default from ac2gtr2.ini / 0.25)")
    ap.add_argument("--use-default-road-bump-amp",
                    action=argparse.BooleanOptionalAction, default=None,
                    help="keep GTR2 default RoadBumpAmp/RumbleBumpAmp from specialfx.tec (default from ac2gtr2.ini / true; false writes RoadBumpAmp = 0.000 and RumbleBumpAmp = 0.000 in .gdb)")
    ap.add_argument("--mesh-coarsening", type=float, default=None,
                    help="mesh coarsening strength in [0.0, 1.0] (controls GTR2 vertex normal dedup tolerance; default from ac2gtr2.ini / 0.0)")
    ap.add_argument("--track-shadows", choices=("baked", "baked_and_cars", "off", "full"), default=None,
                    help="GTR2 track shadow mode: baked (default), baked_and_cars, off, or full (overrides ac2gtr2.ini [track] track_shadows)")
    ap.add_argument("--track-brightness", type=float, default=None,
                    help="track brightness boost in [0.0, 1.0] (0.0 disabled, 1.0 very bright; overrides ac2gtr2.ini [track] track_brightness)")
    ap.add_argument("--trk-direct-light", type=int, default=None,
                    help="optional static Light=FDirect01 Color=(n,n,n) level in [0, 255] written into .trk (0 default disabled; overrides ac2gtr2.ini [track] trk_direct_light)")
    ap.add_argument("--layout-id", default=None,
                    help="override GTR2 layout stem (<=16 chars; used for multi-slice layouts)")
    ap.add_argument("--venue-name", default=None,
                    help="override TrackName/VenueName in .gdb (used for multi-slice layouts)")
    ap.add_argument("--venue-dir", default=None,
                    help="override Locations/<venue_dir> folder name")
    ap.add_argument("--gmt-subdir", default="gmt",
                    help="GMT subdirectory inside staged venue (default: gmt; e.g. gmt_p1)")
    ap.add_argument("--gmt-dir", default=None,
                    help="override source GMT folder containing exported.json")
    ap.add_argument("--aiw-path", default=None,
                    help="override source .AIW file path")
    ap.add_argument("--cam-path", default=None,
                    help="override source .cam file path")
    ap.add_argument("--stage-dir", default=None,
                    help="override staging venue directory")
    ap.add_argument("--length-km", type=float, default=None,
                    help="override stage length (km) written to .gdb")
    ap.add_argument("--no-clean-stage", action="store_true",
                    help="preserve existing staged files when adding another layout to the same venue")
    ap.add_argument("--skip-maps", action="store_true",
                    help="skip copying textures into stage/maps (already staged by an earlier layout)")
    ap.add_argument("--defer-brighten", action="store_true",
                    help="defer brightening shared stage/maps until the final layout is staged")
    ap.add_argument("--end-barrier-path", default=None,
                    help="optional end_barrier.json for open-stage red-white barrier + invisible wall")
    ap.add_argument("--gtr2-locations", default=None,
                    help="optional GTR2 Locations folder to extract stock barrier textures (e.g. Monza/Monzamap.gtr)")
    args = ap.parse_args()

    import steam_paths
    try:
        _cfg = steam_paths.load_config()
    except ValueError as exc:
        raise SystemExit("config error: %s" % exc)
    if not args.texconv:
        args.texconv = steam_paths.TEXCONV
    if args.road_smoothness is None:
        args.road_smoothness = _cfg["road_smoothness"]
    try:
        eff_road_smooth_sigma = steam_paths.road_smoothness_to_sigma(args.road_smoothness)
    except ValueError as exc:
        raise SystemExit("--road-smoothness: %s" % exc)
    if args.use_default_road_bump_amp is None:
        args.use_default_road_bump_amp = _cfg["use_default_road_bump_amp"]
    if args.mesh_coarsening is None:
        args.mesh_coarsening = _cfg["mesh_coarsening"]
    try:
        args.mesh_coarsening = steam_paths.validate_mesh_coarsening(args.mesh_coarsening)
    except ValueError as exc:
        raise SystemExit("--mesh-coarsening: %s" % exc)
    if args.track_shadows is None:
        args.track_shadows = _cfg["track_shadows"]
    else:
        args.track_shadows = steam_paths.validate_track_shadows(args.track_shadows)
    raw_time = args.track_time if args.track_time is not None else args.hour
    if raw_time is None:
        args.track_time = _cfg["track_time"]
    else:
        try:
            args.track_time = steam_paths.validate_track_time(raw_time)
        except ValueError as exc:
            raise SystemExit("--track-time: %s" % exc)
    args.hour = args.track_time
    if args.track_brightness is None:
        args.track_brightness = _cfg["track_brightness"]
    else:
        try:
            args.track_brightness = steam_paths.validate_track_brightness(args.track_brightness)
        except ValueError as exc:
            raise SystemExit("--track-brightness: %s" % exc)
    if args.trk_direct_light is None:
        args.trk_direct_light = _cfg["trk_direct_light"]
    else:
        try:
            args.trk_direct_light = steam_paths.validate_trk_direct_light(args.trk_direct_light)
        except ValueError as exc:
            raise SystemExit("--trk-direct-light: %s" % exc)

    out_dir = os.path.abspath(args.out_dir)
    venue = os.path.basename(out_dir)
    venue_dir = args.venue_dir or venue_dir_name(venue)
    layout = args.layout_id or layout_identifier(venue)
    display_name = args.venue_name or venue
    gmt_subdir = args.gmt_subdir or "gmt"
    gmt_dir = os.path.abspath(args.gmt_dir) if args.gmt_dir else os.path.join(out_dir, "gmt")
    with open(os.path.join(gmt_dir, "exported.json")) as f:
        exported = json.load(f)

    mapping = os.path.join(out_dir, "material_map.json")
    mdata = None
    cutouts = {}
    surface_grips = {}
    if os.path.exists(mapping):
        with open(mapping) as f:
            mdata = json.load(f)
        cutouts = mdata.get("alpha_ref", {})
        surface_grips = mdata.get("surface_grips", {})
        flags = {m["mesh"]: m for m in mdata["meshes"]}
        by_id = {m["id"]: m for m in mdata["meshes"] if "id" in m}
        for row in exported:
            cur = (by_id.get(row["id"]) if row.get("id")
                   else flags.get(row.get("mesh")))
            if cur is not None:
                row["render"] = cur.get("render", True)
                row["lod_in"] = cur.get("lod_in", 0.0)
                row["lod_out"] = cur.get("lod_out", 0.0)
                row["shadow"] = shadow_caster(
                    cur, cutouts, mode=args.track_shadows,
                    radius=row.get("radius", 0.0), tris=row.get("tris", 0),
                    row=row,
                )
                row["shadow_receiver"] = is_shadow_receiver(cur, row, mode=args.track_shadows)
                row["_meta"] = cur
            else:
                row["shadow"] = None
                row["shadow_receiver"] = is_shadow_receiver(None, row, mode=args.track_shadows)
                row["_meta"] = None
    else:
        for row in exported:
            row["shadow"] = None
            row["shadow_receiver"] = is_shadow_receiver(None, row, mode=args.track_shadows)
            row["_meta"] = None

    stage = os.path.abspath(args.stage_dir) if args.stage_dir else os.path.join(out_dir, "gtr2", venue_dir)
    if os.path.isdir(stage) and not args.no_clean_stage:
        shutil.rmtree(stage)
    gmts = os.path.join(stage, gmt_subdir)
    if os.path.isdir(gmts) and args.no_clean_stage:
        shutil.rmtree(gmts)
    maps = os.path.join(stage, "maps")
    for d in (stage, gmts, maps):
        os.makedirs(d, exist_ok=True)
    mas_files = stage_gtr_archives(out_dir, stage, venue)

    aiw_src = os.path.abspath(args.aiw_path) if args.aiw_path else os.path.join(out_dir, venue + ".AIW")
    lap_km = float(args.length_km) if args.length_km is not None else 0.0
    if lap_km <= 0.0 and os.path.exists(aiw_src):
        with open(aiw_src, encoding="utf-8", errors="replace") as f:
            m = re.search(r"lap_length=([\d.]+)", f.read())
        if m:
            lap_km = float(m.group(1)) / 1000.0

    if args.minimal:
        keep = [r for r in exported if r["physical"]]
        print("MINIMAL build: %d of %d instances" % (len(keep), len(exported)))
        exported = keep

    # Opaque physical (HAT/collision) geometry first so drivable/collidable
    # instances always sit at the lowest .trk indices, then opaque visual, then
    # transparent, biggest first within each group.
    exported.sort(key=lambda r: (
        bool(r.get("blend")),
        not bool(r.get("physical")),
        -float(r.get("radius", 0.0)),
    ))

    # Prevent AC meshes named skyboxi/xpitin/xpitout from overwriting GTR2's
    # required helper GMTs staged by stage_skybox() / stage_pit_gates(), and
    # sanitize any non-ASCII GMT filenames (e.g. accented AC node names).
    existing_gmts = {r["gmt"].lower() for r in exported}
    gmt_rename_map = {}
    staged_to_src = {}
    for row in exported:
        src_name = row["gmt"]
        src_low = src_name.lower()
        is_reserved = src_low in RESERVED_HELPER_GMTS
        if is_reserved or not _is_safe_ascii_gmt(src_name):
            dst = gmt_rename_map.get(src_low)
            if dst is None:
                base, ext = os.path.splitext(src_name)
                clean_base = re.sub(r"[^A-Za-z0-9_.-]", "_", base) or "mesh"
                clean_ext = ext if _is_safe_ascii_gmt(ext) else ".gmt"
                prefix = "track_" if is_reserved else ""
                cand = prefix + clean_base + clean_ext
                idx = 2
                while (cand.lower() in existing_gmts
                       or cand.lower() in RESERVED_HELPER_GMTS):
                    cand = "%s%s_%d%s" % (prefix, clean_base, idx, clean_ext)
                    idx += 1
                dst = cand
                gmt_rename_map[src_low] = dst
                existing_gmts.add(dst.lower())
            row["gmt"] = dst
            staged_to_src[dst.lower()] = src_name

    # Disable collision/HAT on unreachable outer-countryside off-road GMTs
    # (>200m from the AIW racing line) so background mountains don't expand
    # GTR2's HTree root bounding box across tens of kilometers.
    far_offroad = far_offroad_gmts(
        gmt_dir, exported, aiw_src, max_dist=FAR_OFFROAD_AIW_DIST,
        src_name_map=staged_to_src,
    )

    # In baked and baked_and_cars modes, add live Dynamic Solid ShadowCasters
    # for large overhead bridges / gantries hanging over the track surface so
    # cars darken when driving under them. In baked mode (where road/ground has
    # ShadowReceiver=False), also fill the remaining safe caster budget (up to
    # 50 total) with near-track opaque buildings/structures so they cast
    # dynamic shadows onto cars without touching the baked tarmac.
    if args.track_shadows in ("baked", "baked_and_cars"):
        apply_overhead_bridge_casters(
            exported,
            gmt_dir=gmt_dir,
            aiw_path=aiw_src,
            src_name_map=staged_to_src,
        )
    if args.track_shadows == "baked":
        apply_near_track_structure_casters(
            exported,
            gmt_dir=gmt_dir,
            aiw_path=aiw_src,
            src_name_map=staged_to_src,
        )

    # Prioritize and cap static ShadowCaster and ShadowReceiver instances so
    # gMotor 2.0's fixed shadow pool cannot overflow and wipe out car shadows.
    shadow_budget = apply_shadow_caster_budget(
        exported,
        mode=args.track_shadows,
        gmt_dir=gmt_dir,
        aiw_path=aiw_src,
        src_name_map=staged_to_src,
    )
    receiver_budget = apply_shadow_receiver_budget(
        exported,
        gmt_dir=gmt_dir,
        aiw_path=aiw_src,
        src_name_map=staged_to_src,
    )

    # Enforce hard GTR2 .trk instance cap (grouping excess static visual-only
    # GMTs into shared Instance= blocks losslessly so no geometry is lost).
    trk_entries, exported, inst_budget = apply_instance_budget(exported)

    skybox = stage_skybox(gmts)
    max_shadow_range = 250.0 if args.track_shadows == "full" else 200.0
    lines = [TRK_HEADER.format(
        venue=display_name, venue_dir=venue_dir, gmt_subdir=gmt_subdir,
        mas_files=mas_files, skybox=skybox,
        max_shadow_range=max_shadow_range,
        direct_light=trk_direct_light_block(args.trk_direct_light),
    )]
    end_barrier_info = None
    end_finish_info = None
    barrier_json = (
        os.path.abspath(args.end_barrier_path)
        if args.end_barrier_path
        else os.path.join(os.path.dirname(aiw_src), "end_barrier.json")
    )
    is_open_stage = (not args.minimal) and os.path.isfile(barrier_json)

    used_instances = {
        "skyboxi", "day", "night", "sunrise", "sunset", "sun", "moon",
        "dayr", "nightr", "sunriser", "sunsetr", "xpitin", "xpitout",
        "end_barrier_vis", "end_barrier_wall", "end_finish_vis",
    }
    phys = 0
    casters = 0
    receivers = 0
    grp_seq = 0
    for entry in trk_entries:
        rows = entry["rows"]
        if len(rows) > 1:
            grp_seq += 1
            name = instance_identifier("scn_grp_%04d" % grp_seq, used_instances)
            mesh_lines = []
            for row in rows:
                lin, lout = gtr2_lod_range(row.get("_meta"), row)
                extra = (" LODIn=(%.1f) LODOut=(%.1f)" % (lin, lout)) if lout > 0.0 else ""
                extra += " ShadowReceiver=False"
                mesh_lines.append("  MeshFile=%s CollTarget=False HATTarget=False%s"
                                  % (row["gmt"], extra))
            lines.append("Instance=%s\n{\n%s\n}\n" % (name, "\n".join(mesh_lines)))
            continue

        row = rows[0]
        name = instance_identifier(os.path.splitext(row["gmt"])[0], used_instances)
        is_phys = bool(row["physical"]) and (row["gmt"].lower() not in far_offroad)
        coll = "True" if is_phys else "False"
        if is_phys:
            phys += 1
        hat = "False" if (row.get("timing") or is_barrier_row(row)) else coll
        if row.get("timing"):
            lines.append(
                "Instance=%s\n{\n"
                "  Render=False Change=False\n"
                "  MeshFile=%s CollTarget=True HATTarget=False\n"
                "  Response=VEHICLE,TIMING\n"
                "  Response=VEHICLE,SECTOR\n}\n" % (name, row["gmt"])
            )
            continue
        if not row.get("render", True):
            lines.append(
                "Instance=%s\n{\n"
                "  Render=False Change=False\n"
                "  MeshFile=%s CollTarget=%s HATTarget=%s\n}\n"
                % (name, row["gmt"], coll, hat)
            )
            continue

        lin, lout = gtr2_lod_range(row.get("_meta"), row)
        extra = (" LODIn=(%.1f) LODOut=(%.1f)" % (lin, lout)) if lout > 0.0 else ""
        if row.get("shadow_receiver"):
            extra += " ShadowReceiver=True"
            receivers += 1
        else:
            extra += " ShadowReceiver=False"
        sc = row.get("shadow")
        if sc:
            extra += " " + format_shadow_caster(sc)
            casters += 1
        lines.append("Instance=%s\n{\n  MeshFile=%s CollTarget=%s HATTarget=%s%s\n}\n"
                     % (name, row["gmt"], coll, hat, extra))
    if not args.minimal:
        lines.extend(stage_pit_gates(gmts, aiw_src))
    if is_open_stage:
        try:
            eb_meta = json.load(open(barrier_json, "r", encoding="utf-8"))
            if float(eb_meta.get("s_finish", 0.0)) > 50.0:
                lap_km = float(eb_meta["s_finish"]) / 1000.0
        except Exception:
            pass
        gtr2_locs = [args.gtr2_locations, args.install, steam_paths.LOCATIONS]
        eb_blocks, end_barrier_info = stage_end_barrier(
            gmts, maps, barrier_json, gtr2_locations=gtr2_locs,
        )
        lines.extend(eb_blocks)
        ef_blocks, end_finish_info = stage_end_finish(gmts, maps, barrier_json)
        lines.extend(ef_blocks)

    road_dry = float(surface_grips.get("road", 1.00))
    rumble_dry = float(surface_grips.get("rmbl", 0.96))
    lap_sec = max(30.0, (lap_km * 1000.0) / 42.0) if lap_km > 0 else 100.0

    lighting = gdb_lighting_colors(
        ambient=args.ambient, sun=args.sun, brightness=args.track_brightness
    )
    write(os.path.join(stage, layout + ".trk"), "\n".join(lines))
    write(os.path.join(stage, layout + ".gdb"),
          GDB.format(
              venue=venue,
              display_name=display_name,
              venue_dir=venue_dir,
              layout=layout,
              km=lap_km,
              mi=lap_km * 0.621371,
              hour=args.track_time,
              race_laps=1 if is_open_stage else 10,
              race_time=1 if is_open_stage else 60,
              race_time_scaled=1 if is_open_stage else 60,
              latitude=steam_paths.DEFAULT_TRACK_LATITUDE,
              day_amb=lighting["day_amb"],
              day_sun=lighting["day_sun"],
              sunrise_amb=lighting["sunrise_amb"],
              sunset_amb=lighting["sunset_amb"],
              rain_day_amb=lighting["rain_day_amb"],
              rain_day_sun=lighting["rain_day_sun"],
              lap_sec=lap_sec,
              race_sec=lap_sec * 1.02,
              road_dry=road_dry,
              ai_dry=min(1.15, road_dry * 1.02),
              road_wet=road_dry * 0.85,
              ai_wet=road_dry * 0.86,
              rumble_dry=rumble_dry,
              rumble_wet=rumble_dry * 0.85,
              bump_amp_lines=gdb_bump_amp_lines(args.use_default_road_bump_amp),
          ))
    write(os.path.join(stage, layout + ".grd"), GRD_TEMPLATE)

    menu_images = stage_menu_images(args.preview, stage, layout, args.texconv)
    if menu_images:
        print("  menu images %d (_LOD.jpg, _LOD_2.jpg, Thmb.tga, Track.bmp)" % menu_images)

    aiw = aiw_src
    has_aiw = os.path.exists(aiw)
    aiw_clamp_info = None
    if has_aiw:
        import rf1_track
        aiw_clamp_info = rf1_track.sanitize_rf1_aiw(
            aiw, os.path.join(stage, layout + ".AIW")
        )

    wanted = {r["gmt"].lower() for r in exported}
    n_gmt = 0
    for f in os.listdir(gmt_dir):
        if not f.lower().endswith(".gmt"):
            continue
        dst_name = gmt_rename_map.get(f.lower(), f)
        if dst_name.lower() in RESERVED_HELPER_GMTS:
            continue
        if not _is_safe_ascii_gmt(dst_name) and dst_name.lower() not in wanted:
            continue
        if (args.minimal or inst_budget["dropped_gmts"]) and dst_name.lower() not in wanted:
            continue
        shutil.copy2(os.path.join(gmt_dir, f), os.path.join(gmts, dst_name))
        n_gmt += 1

    n_tex = 0
    tex_dir = os.path.join(out_dir, "textures")
    if not args.skip_maps and os.path.isdir(tex_dir):
        for f in os.listdir(tex_dir):
            src = os.path.join(tex_dir, f)
            if not os.path.isfile(src):
                continue
            shutil.copy2(src, maps)
            n_tex += 1

    names = {os.path.splitext(r["gmt"])[0].lower() for r in exported}
    need = {"xfinish", "xsector1", "xsector2"}
    missing = sorted(need - names)
    if missing and not args.minimal:
        raise SystemExit("refusing to install: timing strips missing (%s). "
                         "Re-run the geometry stage." % ", ".join(missing))

    trim_note = (
        " (capped from %d)" % shadow_budget["candidates"]
        if shadow_budget["dropped"]
        else ""
    )
    rec_note = (
        " (capped from %d)" % receiver_budget["candidates"]
        if receiver_budget["dropped"]
        else ""
    )
    print("staged %s" % stage)
    inst_note = ""
    if inst_budget["grouped_gmts"]:
        inst_note += " (grouped %d static visual GMTs into %d instances; cap %d)" % (
            inst_budget["grouped_gmts"], inst_budget["grouped_instances"], MAX_TRK_INSTANCES
        )
    if inst_budget["dropped_gmts"]:
        inst_note += " [dropped %d tiny visual GMTs to stay within cap %d]" % (
            inst_budget["dropped_gmts"], MAX_TRK_INSTANCES
        )
    print("  instances   %d  (%d collidable)%s" % (inst_budget["instances"], phys, inst_note))
    if aiw_clamp_info and (
        aiw_clamp_info.get("clamped_pitspots")
        or aiw_clamp_info.get("clamped_startinggrid")
        or aiw_clamp_info.get("clamped_garagespots")
    ):
        print("  aiw clamp   startinggrid=%d, pitspots=%d, garagespots=%d (GTR2 engine caps)"
              % (aiw_clamp_info["grid_spots"], aiw_clamp_info["team_spots"],
                 aiw_clamp_info["garage_spots"]))
    print("  shadows     mode=%s, %d casters%s, %d receivers%s (MaxShadowRange=%.0fm, time=%s @ lat=%.2fN)"
          % (args.track_shadows, casters, trim_note, receivers, rec_note,
             max_shadow_range, args.track_time, steam_paths.DEFAULT_TRACK_LATITUDE))
    print("  gmt files   %d" % n_gmt)
    print("  textures    %d" % n_tex)
    print("  waypoints   %s" % ("yes" if has_aiw else "MISSING"))
    if end_finish_info:
        print("  finish line at %.0fm (checkered road strip, %.1fm wide)"
              % (end_finish_info["s_finish"], end_finish_info["width_m"]))
    if end_barrier_info:
        print("  end barrier +%.0fm past finish, %.1fm wide (%d blocks, %s) + invisible wall"
              % (end_barrier_info["offset_m"], end_barrier_info["width_m"],
                 end_barrier_info["segments"], end_barrier_info["texture_source"]))

    cam = os.path.abspath(args.cam_path) if args.cam_path else os.path.join(out_dir, venue + ".cam")
    if os.path.exists(cam):
        shutil.copy2(cam, os.path.join(stage, layout + ".cam"))
        print("  cameras     converted from AC")

    if eff_road_smooth_sigma > 0.0:
        import road_smooth
        rs = road_smooth.smooth_staged_road_gmts(
            gmts, exported, mdata=mdata, sigma=eff_road_smooth_sigma)
        if rs["meshes"]:
            print("  road smooth %d meshes, %d/%d verts (road_smoothness=%s, effective road_smooth_sigma=%sm, dY rms=%.2fmm, max=%.1fmm)"
                  % (rs["meshes"], rs["smoothed"], rs["verts"],
                     args.road_smoothness, eff_road_smooth_sigma,
                     rs["dy_rms_mm"], rs["dy_max_mm"]))
    else:
        print("  road smooth disabled (road_smoothness=%s, effective road_smooth_sigma=0.0m)"
              % (args.road_smoothness,))

    if has_aiw and not args.minimal:
        stage_timing_gates(gmts, aiw, end_barrier_path=barrier_json if is_open_stage else None)

    collidable_gmts = gmt_face_keep_set(
        exported, far_offroad=far_offroad, mode=args.track_shadows,
    )

    offroad_gmts = {
        row["gmt"].lower()
        for row in exported
        if is_offroad_terrain_row(row) and row["gmt"].lower() not in far_offroad
    }
    if far_offroad:
        print("  far terrain disabled %d unreachable off-road HAT instances (>%.0fm from AIW)"
              % (len(far_offroad), FAR_OFFROAD_AIW_DIST))

    import gmt_gtr2
    converted = gmt_gtr2.convert_assets(
        gmts,
        mesh_coarsening=args.mesh_coarsening,
        collidable_gmts=collidable_gmts,
        drop_flat_tangents=True,
        track_brightness=args.track_brightness,
        max_face_span_gmts=offroad_gmts,
        max_face_span=MAX_TERRAIN_HAT_SPAN,
    )
    if offroad_gmts:
        empty_offroad = {
            name for name in offroad_gmts
            if gmt_gtr2.gtr2_gmt_face_count(os.path.join(gmts, name)) == 0
        }
        if empty_offroad:
            disabled = disable_empty_hat_instances(
                os.path.join(stage, layout + ".trk"), empty_offroad
            )
            if disabled:
                print("  hat trim    disabled %d empty far-terrain HAT instances (>%.0fm tris)"
                      % (disabled, MAX_TERRAIN_HAT_SPAN))
    visual_stripped = max(0, n_gmt - len(collidable_gmts - {"xpitin.gmt", "xpitout.gmt", "skyboxi.gmt"}))
    print("  converted   %d GMT files to GTR2 v2.10 (stripped unused faces on %d visual GMTs + flat-normal tangents)"
          % (converted, visual_stripped))
    if args.track_shadows in ("baked", "baked_and_cars"):
        import shadow_bake
        bs = shadow_bake.bake_staged_shadows(
            stage,
            exported,
            mode=args.track_shadows,
            track_time=args.track_time,
            latitude=steam_paths.DEFAULT_TRACK_LATITUDE,
            cutouts=cutouts,
            is_tree_fn=is_tree_or_grass_object,
            gmt_subdir=gmt_subdir,
        )
        print("  baked shad  mode=%s, time=%s @ lat=%.2fN (sun elev=%.1fdeg, azim=%.1fdeg): "
              "%d casters -> %d/%d shadowed verts across %d receivers (%d subdivided, %d alpha maps)"
              % (bs["mode"], bs["track_time"], bs["latitude"], bs["sun_elev_deg"],
                 bs["sun_azim_deg"], bs["casters"], bs["verts_shadowed"],
                 bs["verts_total"], bs["receivers"], bs["subdivided_gmts"],
                 bs["alpha_textures"]))

    if args.track_brightness > 0.0 and not args.defer_brighten:
        bright_tex = brighten_staged_diffuse_textures(stage, args.track_brightness)
        print("  brightness  track_brightness=%.2f (DayAmbient=%s, lifted %d diffuse DDS textures + GMT materials)"
              % (args.track_brightness, lighting["day_amb"][0], bright_tex))

    eff_ini = os.path.join(out_dir, steam_paths.INI_NAME)
    if os.path.isfile(eff_ini):
        shutil.copy2(eff_ini, os.path.join(stage, steam_paths.INI_NAME))

    if args.install:
        try:
            dest = install_location(stage, args.install, venue_dir)
            print("installed -> %s" % dest)
        except (OSError, RuntimeError) as exc:
            print("could not install: %s" % exc)
            print("staged copy: %s" % stage)
            raise SystemExit(1)


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


if __name__ == "__main__":
    main()
