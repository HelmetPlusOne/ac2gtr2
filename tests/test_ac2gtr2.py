import json
import os
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

import ac2gtr2
import build_track
import convert_multiple_tracks
import finalize_track
import fix_textures
import gmt_gtr2
import rf1_track
import steam_paths
import track_zip
import verify_install


def _make_rf2_gmt(name="mesh", shader="L2DIFFUSET0", textures=None,
                  mat_flags=0x68902003, blend=(2, 1)):
    """Build a minimal valid rF2 GMT v2.52 binary with 1 triangle (3 verts)."""
    if textures is None:
        textures = [("base.dds", 0x18, 1, 3, 0, 0)]

    nmesh = 1
    nface = 1
    nnorm = 1
    vcount = 3
    tcount = 3

    out = bytearray(gmt_gtr2.RF2_HEADER_SIZE)
    struct.pack_into("<I", out, 4, 0x04000020)
    struct.pack_into("<3f", out, 0x0C8, -1.0, 0.0, -2.0)
    struct.pack_into("<3f", out, 0x0D4, 1.0, 3.0, 2.0)
    struct.pack_into("<f", out, 0x0E0, 5.0)
    struct.pack_into("<3f", out, 0x0E4, 0.0, 1.5, 0.0)
    struct.pack_into("<3f", out, 0x0F0, 0.0, 1.5, 0.0)
    struct.pack_into("<2f", out, 0x100, 0.0, 13000.0)
    out[0x17C:0x1BC] = gmt_gtr2._pad_ascii(name, 64)
    out[0x1BC:0x1CC] = gmt_gtr2.RF2_GMT_MAGIC

    moff = len(out)
    mesh = bytearray(gmt_gtr2.RF2_MESH_SIZE)
    struct.pack_into("<10I", mesh, 0, 0x20004011, vcount, 0, tcount, 0, 0, 0, 0, 0, 0)
    out.extend(mesh)

    foff = len(out)
    out.extend(struct.pack("<4H2I4f", 0, 1, 2, 4, 0, 0, 0.0, 0.0, 0.0, 1.0))

    noff = len(out)
    out.extend(struct.pack("<3fI", 0.0, 1.0, 0.0, 1))

    voff = len(out)
    for vi in range(vcount):
        v = bytearray(gmt_gtr2.RF2_VERTEX_SIZE)
        struct.pack_into("<6fI", v, 0, float(vi), 1.0, 2.0, 0.0, 1.0, 0.0, 0xFFFFFFFF)
        struct.pack_into("<6f", v, 40, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
        struct.pack_into("<8f", v, 64,
                         0.1 + vi, 0.2,   # UV0
                         1.1 + vi, 1.2,   # UV1
                         2.1 + vi, 2.2,   # UV2
                         3.1 + vi, 3.2)   # UV3
        out.extend(v)

    toff = len(out)
    out.extend(struct.pack("<3H", 0, 1, 2))

    mat_off = len(out)
    out.extend(struct.pack("<I", 1))
    mat = bytearray(gmt_gtr2.RF2_MAT_HEADER_SIZE)
    mat[0:64] = gmt_gtr2._pad_ascii("mat0", 64)
    struct.pack_into("<I", mat, 64, mat_flags)
    struct.pack_into("<16f", mat, 68, *([0.5, 0.5, 0.5, 1.0] * 4))
    struct.pack_into("<2If", mat, 132, blend[0], blend[1], 10.0)
    mat[148:212] = gmt_gtr2._pad_ascii(shader, 64)
    struct.pack_into("<I", mat, 256, len(textures))
    out.extend(mat)
    for tname, tflags, actor, action, stage, aref in textures:
        tex = bytearray(gmt_gtr2.RF2_TEXTURE_SIZE)
        tex[0:64] = gmt_gtr2._pad_ascii(tname, 64)
        struct.pack_into("<IiIIIfI", tex, 64, tflags, -1, 1, actor, action, 1.0, stage)
        struct.pack_into("<I", tex, 100, aref)
        out.extend(tex)

    struct.pack_into("<I", out, 0, mat_off - 4)
    struct.pack_into("<12I", out, 0x13C,
                     vcount, voff - 4, tcount, toff - 4,
                     nmesh, moff - 4, nface, foff - 4, nnorm, noff - 4, 0, voff - 4)
    return bytes(out)


class Gtr2GmtTests(unittest.TestCase):
    def test_converts_rf2_gmt_to_gtr2_v210_and_maps_two_stage_shader(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "mesh.gmt")
            with open(path, "wb") as f:
                f.write(_make_rf2_gmt(
                    "1GRASS0",
                    shader="L2BUMPSPECMAPT0XT1",
                    textures=[
                        ("base.dds", 0x18, 1, 3, 0, 0),
                        ("detail.dds", 0x18, 1, 3, 1, 0),
                        ("spec.dds", 0x18, 2, 4, 2, 0),
                        ("bump.dds", 0x18, 5, 4, 3, 0),
                    ],
                ))

            gmt_gtr2.convert_file(path)
            with open(path, "rb") as f:
                prepared = f.read()
            self.assertTrue(gmt_gtr2.is_gtr2_gmt(prepared))
            self.assertEqual(prepared[0x194:0x19B], b"1GRASS0")

            # GTR2 mesh descriptor (108 bytes at 0x214): flags +0x00, mat +0x04, vcnt +0x08,
            # voff +0x0C, uvoff +0x14, tanoff +0x1C, tcnt +0x24, trioff +0x28.
            mvals = struct.unpack_from("<11I", prepared, gmt_gtr2.GTR2_HEADER_SIZE)
            self.assertEqual(mvals[0], 0x20004015)  # tangent bit 0x04 set
            self.assertEqual(mvals[1], 0)           # mat_index
            uv_off = mvals[5] + 4
            tan_off = mvals[7] + 4
            self.assertGreater(tan_off, uv_off)

            # UVs permuted for L2BUMPT0XT1: (base=0, detail=1, bump=3, unused=3)
            uv0 = struct.unpack_from("<8f", prepared, uv_off)
            self.assertAlmostEqual(uv0[0], 0.1, places=5)
            self.assertAlmostEqual(uv0[2], 1.1, places=5)
            self.assertAlmostEqual(uv0[4], 3.1, places=5)

            # L2 shader mapped to stock GTR2 L2BUMPT0XT1 and rF2 carbody bit stripped.
            mat_off = struct.unpack_from("<I", prepared, 0)[0] + 4
            mflags_mat = struct.unpack_from("<I", prepared, mat_off + 4 + 64)[0]
            self.assertEqual(mflags_mat, 0x68900003)
            l2_shader = prepared[mat_off + 4 + 144 + 2 * 264 + 8:
                                 mat_off + 4 + 144 + 2 * 264 + 72].split(b"\x00", 1)[0]
            self.assertEqual(l2_shader, b"L2BUMPT0XT1")

            # Verify verify_install's GTR2 parser parses cleanly with 0 trailing bytes.
            info = verify_install._gtr2_gmt_info(prepared)
            self.assertIsNotNone(info)
            self.assertEqual(info["trailing"], 0)
            self.assertEqual(info["shaders"], ["L2BUMPT0XT1"])
            self.assertEqual(info["textures"], {b"base.dds", b"detail.dds", b"bump.dds"})

            # Idempotent on already-converted GTR2 GMT v2.10.
            self.assertFalse(gmt_gtr2.convert_file(path))
            with open(path, "rb") as f:
                self.assertEqual(f.read(), prepared)

            # Reject unknown GMT version.
            with open(path, "wb") as f:
                f.write(b"\x00" * 512)
            with self.assertRaisesRegex(RuntimeError, "unsupported GMT version"):
                gmt_gtr2.convert_file(path)

    def test_bumpspecmap_adds_gtr2_math_stages_and_preserves_alpha_ref(self):
        rf2 = _make_rf2_gmt(
            "fence",
            shader="L2BUMPSPECMAPT0",
            textures=[
                ("fence.dds", 0x98, 1, 3, 0, 191),
                ("fence_s.dds", 0x18, 2, 4, 1, 0),
                ("fence_b.dds", 0x18, 5, 4, 2, 0),
            ],
        )
        fast = gmt_gtr2.convert_rf2_to_gtr2(rf2)
        with mock.patch.object(gmt_gtr2, "_np", None):
            pure = gmt_gtr2.convert_rf2_to_gtr2(rf2)
        self.assertEqual(fast, pure)

        info = verify_install._gtr2_gmt_info(fast)
        self.assertEqual(info["trailing"], 0)
        self.assertEqual(info["shaders"], ["L2BUMPSPECMAPT0"])
        self.assertEqual(info["alpha_refs"]["fence.dds"], 191)
        self.assertEqual(info["tex_flags"]["fence.dds"] & 0x80, 0x80)
        # MATH pseudo-textures are excluded from disk texture lookup set.
        self.assertNotIn(b"MATH", info["textures"])
        self.assertIn(b"MATH\x00", fast)

    def test_drop_flat_tangents_downgrades_flat_cutout_to_l2diffuset0(self):
        rf2 = _make_rf2_gmt(
            "tree",
            shader="L2BUMPSPECMAPT0",
            textures=[
                ("tree.dds", 0x98, 1, 3, 0, 191),
                ("_flat_spec.dds", 0x18, 2, 4, 1, 0),
                ("_flat_nm.dds", 0x18, 5, 4, 2, 0),
            ],
        )
        out = gmt_gtr2.convert_rf2_to_gtr2(rf2, include_faces=False, drop_flat_tangents=True)
        mvals = struct.unpack_from("<11I", out, gmt_gtr2.GTR2_HEADER_SIZE)
        self.assertEqual(mvals[0] & gmt_gtr2.MESH_FLAG_TANGENTS, 0)
        self.assertEqual(mvals[7], 0)  # no tangents
        _nm, _mo, nface, _fo, nnorm, _no = struct.unpack_from("<6I", out, 0x16C)
        self.assertEqual((nface, nnorm), (0, 0))
        info = verify_install._gtr2_gmt_info(out)
        self.assertEqual(info["shaders"], ["L2DIFFUSET0"])
        self.assertEqual(info["alpha_refs"]["tree.dds"], 191)
        self.assertEqual(info["textures"], {b"tree.dds"})

    def test_rebuilds_face_normals_plane_d_and_bounding_radius(self):
        rf2 = bytearray(_make_rf2_gmt("road"))
        (vcount, voff_rel, _tc, _to, _nm, _mo,
         _nf, foff_rel, _nn, noff_rel, _bc, _bo) = struct.unpack_from("<12I", rf2, 0x13C)
        voff, foff, noff = voff_rel + 4, foff_rel + 4, noff_rel + 4
        pts = ((0.0, 5.0, 0.0), (1.0, 5.0, 0.0), (0.0, 5.0, 1.0))
        for vi, (x, y, z) in enumerate(pts):
            struct.pack_into("<3f", rf2, voff + vi * gmt_gtr2.RF2_VERTEX_SIZE, x, y, z)
        struct.pack_into("<H", rf2, foff + 6, 4)
        struct.pack_into("<3fI", rf2, noff, 0.0, 0.0, 1.0, 7)

        fast = gmt_gtr2.convert_rf2_to_gtr2(bytes(rf2))
        with mock.patch.object(gmt_gtr2, "_np", None):
            pure = gmt_gtr2.convert_rf2_to_gtr2(bytes(rf2))
        self.assertEqual(fast, pure)

        _nm, _mo, nface, foff_r, nnorm, noff_r = struct.unpack_from("<6I", fast, 0x16C)
        self.assertEqual((nface, nnorm), (1, 1))
        v0, v1, v2, flg, mesh_i, ni, plane_d, cx, cy, cz, rad = struct.unpack_from(
            "<4H2I5f", fast, foff_r + 4)
        nx, ny, nz, sg = struct.unpack_from("<3fI", fast, noff_r + 4)
        self.assertEqual((v0, v1, v2, flg, mesh_i, ni, sg), (0, 1, 2, 2, 0, 0, 7))
        self.assertAlmostEqual(nx, 0.0, places=5)
        self.assertAlmostEqual(ny, 1.0, places=5)
        self.assertAlmostEqual(nz, 0.0, places=5)
        # plane_d = dot((0,1,0), (0,5,0)) = 5.0
        self.assertAlmostEqual(plane_d, 5.0, places=5)
        self.assertAlmostEqual(cx, 1.0 / 3.0, places=5)
        self.assertAlmostEqual(cy, 5.0, places=5)
        self.assertAlmostEqual(cz, 1.0 / 3.0, places=5)
        expected_rad = ((2.0 / 3.0) ** 2 + (1.0 / 3.0) ** 2) ** 0.5
        self.assertAlmostEqual(rad, expected_rad, places=5)

    def test_convert_assets_converts_all_gmts_and_verifies(self):
        with tempfile.TemporaryDirectory() as root:
            gmt = os.path.join(root, "mesh.gmt")
            dds = os.path.join(root, "map.dds")
            with open(gmt, "wb") as f:
                f.write(_make_rf2_gmt("mesh"))
            with open(dds, "wb") as f:
                f.write(b"DDS_DATA")

            count = gmt_gtr2.convert_assets(root)
            self.assertEqual(count, 1)
            with open(gmt, "rb") as f:
                self.assertTrue(gmt_gtr2.is_gtr2_gmt(f.read()))
            with open(dds, "rb") as f:
                self.assertEqual(f.read(), b"DDS_DATA")

    def test_drops_degenerate_and_oversized_collision_faces(self):
        # Build a 3-face rF2 GMT: face 0 valid small, face 1 zero-area degenerate,
        # face 2 oversized (>50m in X). Both numpy and pure-Python paths must match.
        base = bytearray(_make_rf2_gmt("1GRASS_Terrain"))
        # Easier: build 3 single-face GMTs or patch a 3-vertex GMT directly for each case.
        # Case A: degenerate zero-area face (collinear / collapsed vertices) is dropped.
        degen = bytearray(_make_rf2_gmt("1ROAD_degen"))
        (_vc, voff_r, _tc, _to, _nm, _mo, _nf, foff_r, _nn, noff_r, _bc, _bo) = struct.unpack_from("<12I", degen, 0x13C)
        voff, noff = voff_r + 4, noff_r + 4
        for vi, (x, y, z) in enumerate(((1.0, 2.0, 3.0), (5.0, 2.0, 3.0), (1.0, 2.0, 3.0))):
            struct.pack_into("<3f", degen, voff + vi * gmt_gtr2.RF2_VERTEX_SIZE, x, y, z)
        struct.pack_into("<3fI", degen, noff, 0.0, 0.0, 0.0, 0)

        fast_d = gmt_gtr2.convert_rf2_to_gtr2(bytes(degen))
        with mock.patch.object(gmt_gtr2, "_np", None):
            pure_d = gmt_gtr2.convert_rf2_to_gtr2(bytes(degen))
        self.assertEqual(fast_d, pure_d)
        _nm, _mo, nface_d, _fo, nnorm_d, _no = struct.unpack_from("<6I", fast_d, 0x16C)
        self.assertEqual((nface_d, nnorm_d), (0, 0))

        # Case B: oversized triangle (80m x 40m) kept when max_face_span=None, dropped when max_face_span=50.0.
        big = bytearray(_make_rf2_gmt("1GRASS_big"))
        for vi, (x, y, z) in enumerate(((0.0, 0.0, 0.0), (80.0, 0.0, 0.0), (0.0, 0.0, 40.0))):
            struct.pack_into("<3f", big, voff + vi * gmt_gtr2.RF2_VERTEX_SIZE, x, y, z)

        kept = gmt_gtr2.convert_rf2_to_gtr2(bytes(big), max_face_span=None)
        self.assertEqual(struct.unpack_from("<I", kept, 0x174)[0], 1)

        fast_b = gmt_gtr2.convert_rf2_to_gtr2(bytes(big), max_face_span=50.0)
        with mock.patch.object(gmt_gtr2, "_np", None):
            pure_b = gmt_gtr2.convert_rf2_to_gtr2(bytes(big), max_face_span=50.0)
        self.assertEqual(fast_b, pure_b)
        _nm, _mo, nface_b, _fo, nnorm_b, _no = struct.unpack_from("<6I", fast_b, 0x16C)
        self.assertEqual((nface_b, nnorm_b), (0, 0))
        self.assertEqual(verify_install._gtr2_gmt_info(fast_b)["trailing"], 0)

        # Case C: corrupted long needle sliver (>50m span, <10m altitude) is dropped
        # even when max_face_span=None (e.g. on 1ROAD_* / 1KERB_* meshes).
        sliver = bytearray(_make_rf2_gmt("1ROAD_sliver"))
        for vi, (x, y, z) in enumerate(((0.0, 1.0, 0.0), (200.0, 1.0, 200.0), (200.1, 1.0, 200.0))):
            struct.pack_into("<3f", sliver, voff + vi * gmt_gtr2.RF2_VERTEX_SIZE, x, y, z)
        fast_s = gmt_gtr2.convert_rf2_to_gtr2(bytes(sliver), max_face_span=None)
        with mock.patch.object(gmt_gtr2, "_np", None):
            pure_s = gmt_gtr2.convert_rf2_to_gtr2(bytes(sliver), max_face_span=None)
        self.assertEqual(fast_s, pure_s)
        self.assertEqual(struct.unpack_from("<I", fast_s, 0x174)[0], 0)


class Gtr2FinalizeTests(unittest.TestCase):
    def test_long_layout_identifier_and_instance_identifier_limits(self):
        venue = "targa_tas_21_s1_high_plains"
        layout = finalize_track.layout_identifier(venue)
        self.assertEqual(len(layout), finalize_track.MAX_LAYOUT_ID_LENGTH)
        self.assertLessEqual(len(layout + ".trk"), 20)
        self.assertEqual(layout, finalize_track.layout_identifier(venue))

        long_venue = "90sgdsp_kazekaeshi_touge_kazekaeshi_uphill"
        vdir = finalize_track.venue_dir_name(long_venue)
        vlayout = finalize_track.layout_identifier(long_venue)
        self.assertLessEqual(len(vdir), finalize_track.MAX_VENUE_DIR_LENGTH)
        self.assertEqual(vdir, finalize_track.venue_dir_name(long_venue))
        self.assertLessEqual(len("GAMEDATA\\LOCATIONS\\%s\\%s.TRK" % (vdir, vlayout)), 79)
        self.assertLessEqual(len("GAMEDATA\\LOCATIONS\\%s\\%sTrack.bmp" % (vdir, vlayout)), 79)
        self.assertEqual(finalize_track.venue_dir_name("90sgdsp_imosenotaki"), "90sgdsp_imosenotaki")

        used = set()
        long_name = "pitstop__metal_fence_extruded_001_SUB0"
        short = finalize_track.instance_identifier(long_name, used)
        self.assertLessEqual(len(short), finalize_track.MAX_INSTANCE_NAME_LENGTH)

    def test_stages_gtr2_menu_images_from_ac_track_map(self):
        import numpy as np

        seen_jpgs = {}

        def fake_texconv(command, **_kwargs):
            output_dir = command[command.index("-o") + 1]
            image_format = command[command.index("-ft") + 1].upper()
            src = command[-1]
            stem = os.path.splitext(os.path.basename(src))[0]
            out_path = os.path.join(output_dir, stem + "." + image_format)

            if image_format == "TGA":
                if "-w" in command and "-h" in command:
                    tw = int(command[command.index("-w") + 1])
                    th = int(command[command.index("-h") + 1])
                    src_img = finalize_track._read_tga_bgra(src)
                    ys = np.linspace(0, src_img.shape[0] - 1, th).astype(np.intp)
                    xs = np.linspace(0, src_img.shape[1] - 1, tw).astype(np.intp)
                    resized = src_img[np.ix_(ys, xs)]
                    finalize_track._write_tga_bgra(out_path, resized, bottom_up=False)
                else:
                    arr = np.zeros((400, 200, 4), dtype=np.uint8)
                    arr[40:360, 80:120, :3] = 255
                    arr[40:360, 80:120, 3] = 255
                    finalize_track._write_tga_bgra(out_path, arr, bottom_up=False)
            elif image_format == "JPG":
                seen_jpgs[stem] = finalize_track._read_tga_bgra(src).shape
                with open(out_path, "wb") as f:
                    f.write(b"\xff\xd8\xffJPG")
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as root:
            preview = os.path.join(root, "map.png")
            track_dir = os.path.join(root, "track")
            os.makedirs(track_dir)
            with open(preview, "wb") as f:
                f.write(b"png")

            with mock.patch.object(finalize_track.subprocess, "run", side_effect=fake_texconv):
                count = finalize_track.stage_menu_images(
                    preview, track_dir, "targata_3ecef12f", "texconv.exe")

            self.assertEqual(count, 4)
            self.assertEqual(seen_jpgs["lod_canvas"], (768, 1024, 4))
            self.assertEqual(seen_jpgs["lod2_canvas"], (45, 1024, 4))
            self.assertTrue(os.path.isfile(os.path.join(track_dir, "targ_LOD.jpg")))
            self.assertTrue(os.path.isfile(os.path.join(track_dir, "targ_LOD_2.jpg")))
            thmb = os.path.join(track_dir, "tarThmb.tga")
            tbmp = os.path.join(track_dir, "targata_3ecef12fTrack.bmp")
            self.assertEqual(finalize_track._read_tga_bgra(thmb).shape, (400, 666, 4))
            self.assertEqual(finalize_track._read_tga_bgra(tbmp).shape, (83, 145, 4))

    def test_stages_gtr2_location_layout_and_references(self):
        with tempfile.TemporaryDirectory() as root:
            venue = "sample_track_name_that_exceeds_the_scene_filename_limit"
            venue_dir = finalize_track.venue_dir_name(venue)
            layout_id = finalize_track.layout_identifier(venue)
            out_dir = os.path.join(root, venue)
            gmt_dir = os.path.join(out_dir, "gmt")
            tex_dir = os.path.join(out_dir, "textures")
            os.makedirs(gmt_dir)
            os.makedirs(tex_dir)
            rows = []
            for name in ("xfinish", "xsector1", "xsector2"):
                filename = name + ".gmt"
                with open(os.path.join(gmt_dir, filename), "wb") as f:
                    f.write(_make_rf2_gmt(name))
                rows.append({
                    "gmt": filename,
                    "mesh": name,
                    "physical": True,
                    "timing": True,
                    "blend": False,
                    "radius": 1.0,
                })
            with open(os.path.join(gmt_dir, "exported.json"), "w") as f:
                json.dump(rows, f)
            with open(os.path.join(tex_dir, "road.dds"), "wb") as f:
                f.write(b"DDS ")

            with mock.patch.object(sys, "argv", ["finalize_track.py", out_dir]):
                finalize_track.main()

            stage = os.path.join(out_dir, "gtr2", venue_dir)
            self.assertLessEqual(len(venue_dir), finalize_track.MAX_VENUE_DIR_LENGTH)
            self.assertLessEqual(len("GAMEDATA\\LOCATIONS\\%s\\%s.TRK" % (venue_dir, layout_id)), 79)
            self.assertTrue(os.path.isfile(os.path.join(stage, layout_id + ".trk")))
            self.assertTrue(os.path.isfile(os.path.join(stage, layout_id + ".gdb")))
            self.assertTrue(os.path.isfile(os.path.join(stage, layout_id + ".grd")))
            self.assertTrue(os.path.isfile(os.path.join(stage, "gmt", "skyboxi.gmt")))
            self.assertTrue(os.path.isfile(os.path.join(stage, "gmt", "xpitin.gmt")))
            self.assertTrue(os.path.isfile(os.path.join(stage, "gmt", "xpitout.gmt")))
            self.assertTrue(os.path.isfile(os.path.join(stage, "gmt", "xfinish.gmt")))
            self.assertTrue(os.path.isfile(os.path.join(stage, "maps", "road.dds")))
            with open(os.path.join(stage, "gmt", "xfinish.gmt"), "rb") as f:
                self.assertTrue(gmt_gtr2.is_gtr2_gmt(f.read()))
            with open(os.path.join(stage, layout_id + ".trk"), encoding="utf-8") as f:
                trk = f.read()
            self.assertIn("SearchPath=GAMEDATA\\LOCATIONS\\%s\\gmt" % venue_dir, trk)
            self.assertIn("MASFile=Skies_central.gtr", trk)
            self.assertIn("Instance=skyboxi", trk)
            self.assertIn("Response=VEHICLE,TIMING", trk)
            self.assertIn("Response=VEHICLE,SECTOR", trk)
            with open(os.path.join(stage, layout_id + ".gdb"), encoding="utf-8") as f:
                gdb = f.read()
            self.assertTrue(gdb.startswith(layout_id + "\n"))
            self.assertIn("TrackName = %s" % venue, gdb)
            self.assertIn("SettingsFolder = %s" % venue_dir, gdb)
            self.assertIn("RoadDryGrip =", gdb)
            self.assertIn("DayAmbientColour =", gdb)

    def test_texture_scale_min_size_and_floor(self):
        self.assertEqual(fix_textures.DEFAULT_SCALE, 1.0)
        self.assertEqual(fix_textures.target_dimensions(4096, 2048), (4096, 2048))
        self.assertEqual(fix_textures.target_dimensions(4096, 2048, 0.5, 1024), (2048, 1024))
        self.assertEqual(fix_textures.target_dimensions(1024, 1024, 0.5, 1024), (512, 512))
        self.assertEqual(fix_textures.target_dimensions(512, 512, 0.5, 1024), (512, 512))
        self.assertEqual(fix_textures.target_dimensions(1024, 1024, 0.25, 1024), (512, 512))

    def test_barrier_hat_target_offroad_trim_and_skyboxi_collision(self):
        # Surface classification helpers.
        wall_row = {"gmt": "1WALL_01.gmt", "mesh": "1WALL_01", "physical": True,
                    "_meta": {"surface": "WALL", "rf2_material": "cwal_collision"}}
        grass_row = {"gmt": "1GRASS_01.gmt", "mesh": "1GRASS_01", "physical": True,
                     "_meta": {"surface": "GRASS", "rf2_material": "gras_terrain"}}
        road_row = {"gmt": "1ROAD_01.gmt", "mesh": "1ROAD_01", "physical": True,
                    "_meta": {"surface": "ROAD", "rf2_material": "road_asphalt"}}
        self.assertTrue(finalize_track.is_barrier_row(wall_row))
        self.assertFalse(finalize_track.is_offroad_terrain_row(wall_row))
        self.assertFalse(finalize_track.is_barrier_row(grass_row))
        self.assertTrue(finalize_track.is_offroad_terrain_row(grass_row))
        self.assertFalse(finalize_track.is_barrier_row(road_row))
        self.assertFalse(finalize_track.is_offroad_terrain_row(road_row))

        def _rf2_with_tri(name, pts):
            buf = bytearray(_make_rf2_gmt(name))
            voff = struct.unpack_from("<I", buf, 0x140)[0] + 4
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            zs = [p[2] for p in pts]
            struct.pack_into("<3f", buf, 0x0C8, min(xs), min(ys), min(zs))
            struct.pack_into("<3f", buf, 0x0D4, max(xs), max(ys), max(zs))
            for vi, (x, y, z) in enumerate(pts):
                struct.pack_into("<3f", buf, voff + vi * gmt_gtr2.RF2_VERTEX_SIZE, x, y, z)
            return bytes(buf)

        with tempfile.TemporaryDirectory() as root:
            venue = "hat_guard_test"
            layout_id = finalize_track.layout_identifier(venue)
            out_dir = os.path.join(root, venue)
            gmt_dir = os.path.join(out_dir, "gmt")
            tex_dir = os.path.join(out_dir, "textures")
            os.makedirs(gmt_dir)
            os.makedirs(tex_dir)
            with open(os.path.join(out_dir, venue + ".AIW"), "w", encoding="utf-8") as f:
                f.write("[Waypoint]\nwp_pos=(0.0,0.0,0.0)\nwp_pos=(20.0,0.0,0.0)\n")

            small_tri = ((0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, 0.0, 4.0))
            huge_tri = ((0.0, 0.0, 0.0), (120.0, 0.0, 0.0), (0.0, 0.0, 80.0))
            remote_tri = ((500.0, 0.0, 500.0), (504.0, 0.0, 500.0), (500.0, 0.0, 504.0))
            files_spec = [
                ("xfinish.gmt", "xfinish", True, True, small_tri),
                ("xsector1.gmt", "xsector1", True, True, small_tri),
                ("xsector2.gmt", "xsector2", True, True, small_tri),
                ("1ROAD_main.gmt", "1ROAD_main", True, False, huge_tri),
                ("1WALL_01.gmt", "1WALL_01", True, False, small_tri),
                ("1GRASS_near.gmt", "1GRASS_near", True, False, small_tri),
                ("1GRASS_far.gmt", "1GRASS_far", True, False, huge_tri),
                ("1TERRAIN_remote.gmt", "1TERRAIN_remote", True, False, remote_tri),
                ("skyboxi.gmt", "skyboxi", False, False, small_tri),
            ]
            rows = []
            for fname, mname, phys, timing, pts in files_spec:
                with open(os.path.join(gmt_dir, fname), "wb") as f:
                    f.write(_rf2_with_tri(mname, pts))
                rows.append({
                    "gmt": fname, "mesh": mname, "physical": phys,
                    "timing": timing, "blend": False, "radius": 10.0,
                })
            with open(os.path.join(gmt_dir, "exported.json"), "w") as f:
                json.dump(rows, f)

            with mock.patch.object(sys, "argv", ["finalize_track.py", out_dir]):
                finalize_track.main()

            stage = os.path.join(out_dir, "gtr2", venue)
            with open(os.path.join(stage, layout_id + ".trk"), encoding="utf-8") as f:
                trk = f.read()

            # 1WALL keeps CollTarget=True but gets HATTarget=False.
            self.assertIn("MeshFile=1WALL_01.gmt CollTarget=True HATTarget=False", trk)
            # 1ROAD keeps oversized wide faces untouched and remains HATTarget=True.
            self.assertIn("MeshFile=1ROAD_main.gmt CollTarget=True HATTarget=True", trk)
            self.assertEqual(gmt_gtr2.gtr2_gmt_face_count(os.path.join(stage, "gmt", "1ROAD_main.gmt")), 1)
            # Trackside 1GRASS_near stays HATTarget=True; far 1GRASS_far (>50m) gets emptied & disabled.
            self.assertIn("MeshFile=1GRASS_near.gmt CollTarget=True HATTarget=True", trk)
            self.assertEqual(gmt_gtr2.gtr2_gmt_face_count(os.path.join(stage, "gmt", "1GRASS_far.gmt")), 0)
            self.assertIn("MeshFile=1GRASS_far.gmt CollTarget=False HATTarget=False", trk)
            # Remote 1TERRAIN_remote (>200m from AIW) gets CollTarget/HATTarget disabled and faces stripped.
            self.assertIn("MeshFile=1TERRAIN_remote.gmt CollTarget=False HATTarget=False", trk)
            self.assertEqual(gmt_gtr2.gtr2_gmt_face_count(os.path.join(stage, "gmt", "1TERRAIN_remote.gmt")), 0)
            # AC skyboxi.gmt is renamed to track_skyboxi.gmt without overwriting GTR2's skyboxi.gmt.
            self.assertTrue(os.path.isfile(os.path.join(stage, "gmt", "track_skyboxi.gmt")))
            self.assertIn("MeshFile=track_skyboxi.gmt", trk)
            with open(os.path.join(stage, "gmt", "skyboxi.gmt"), "rb") as f:
                self.assertEqual(f.read(), gmt_gtr2.make_minimal_gtr2_gmt("skyboxi", "_invisible.dds"))


class StandaloneCliAndConfigTests(unittest.TestCase):
    def test_cli_dispatches_build_track_and_batch(self):
        seen = []

        def fake_build():
            seen.append(("build", list(sys.argv)))
            return 0

        def fake_batch():
            seen.append(("batch", list(sys.argv)))
            return 0

        with mock.patch.object(build_track, "main", side_effect=fake_build), \
                mock.patch.object(convert_multiple_tracks, "main", side_effect=fake_batch):
            self.assertEqual(ac2gtr2.main(["build_track", "C:\\track", "--hour", "10:00"]), 0)
            self.assertEqual(ac2gtr2.main(["convert_multiple_tracks", "tracks.txt"]), 0)
            self.assertEqual(ac2gtr2.main(["--stage", "build_track", "C:\\track2"]), 0)

        self.assertEqual(seen[0], ("build", ["ac2gtr2.exe build_track", "C:\\track", "--hour", "10:00"])
                         if seen[0][1][0].startswith("ac2gtr2.exe")
                         else ("build", seen[0][1]))
        self.assertEqual(seen[0][1][1:], ["C:\\track", "--hour", "10:00"])
        self.assertEqual(seen[1][1][1:], ["tracks.txt"])
        self.assertEqual(seen[2][1][1:], ["C:\\track2"])

    def test_load_config_reads_ac2gtr2_ini(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = steam_paths.load_config(root)
            self.assertFalse(cfg["exists"])
            self.assertEqual(cfg["texture_scale"], 1.0)
            self.assertEqual(cfg["texture_scale_min_size"], 1024)
            self.assertEqual(cfg["road_smoothness"], 0.25)
            self.assertEqual(cfg["mesh_coarsening"], 0.0)
            self.assertNotIn("strip_unused_gmt_data", cfg)
            self.assertNotIn("strip_unused_gmt_data", steam_paths.TRACK_CONFIG_DEFAULTS)
            self.assertEqual(cfg["track_shadows"], "baked")
            self.assertEqual(cfg["track_shadows_source"], "default")
            self.assertEqual(cfg["track_time"], "08:00")
            self.assertEqual(cfg["track_time_source"], "default")
            for valid_mode in ("baked", "baked_and_cars", "off", "full"):
                self.assertEqual(steam_paths.validate_track_shadows(valid_mode), valid_mode)
            for removed_mode in ("compact", "compact_trees", "compact_baked"):
                with self.assertRaises(ValueError):
                    steam_paths.validate_track_shadows(removed_mode)

            ini = os.path.join(root, "ac2gtr2.ini")
            with open(ini, "w", encoding="utf-8") as f:
                f.write(
                    "[track]\n"
                    "texture_scale=0.25\n"
                    "road_smoothness=0\n"
                    "mesh_coarsening=0.5\n"
                    "track_shadows=baked_and_cars\n"
                    "track_time=15:30\n"
                )
            cfg = steam_paths.load_config(root)
            self.assertTrue(cfg["exists"])
            self.assertEqual(cfg["texture_scale"], 0.25)
            self.assertEqual(cfg["road_smoothness"], 0.0)
            self.assertEqual(cfg["road_smooth_sigma"], 0.0)
            self.assertEqual(cfg["mesh_coarsening"], 0.5)
            self.assertEqual(cfg["track_shadows"], "baked_and_cars")
            self.assertEqual(cfg["track_shadows_source"], "ini")
            self.assertEqual(cfg["track_time"], "15:30")
            self.assertEqual(cfg["track_time_source"], "ini")
            self.assertEqual(steam_paths.validate_track_time("8:00"), "08:00")
            with self.assertRaises(ValueError):
                steam_paths.validate_track_time("25:00")
            with self.assertRaises(ValueError):
                steam_paths.validate_track_time("morning")

    def test_gtr2_shadow_modes_and_receivers(self):
        road_meta = {
            "render": True, "cast_shadows": False, "decal": False, "backdrop": False,
            "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
            "rf2_material": "road_asphalt", "ground_like": True, "upward": 1.0,
        }
        tree_meta = {
            "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
            "alpha_test": True, "needs_blend": False, "shader": "ksTree",
            "rf2_material": "tree_01", "ground_like": False, "upward": 0.0,
        }
        hut_meta = {
            "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
            "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
            "rf2_material": "hut", "ground_like": False, "upward": 0.2,
        }
        cutouts = {"tree_01": 191}

        # Road receives shadows in baked_and_cars/off/full, NOT in baked (no car shadows);
        # trees/huts do not receive in any mode (including full).
        self.assertFalse(finalize_track.is_shadow_receiver(road_meta, {"render": True, "physical": True}, "baked"))
        self.assertTrue(finalize_track.is_shadow_receiver(road_meta, {"render": True, "physical": True}, "baked_and_cars"))
        self.assertTrue(finalize_track.is_shadow_receiver(road_meta, {"render": True, "physical": True}, "off"))
        self.assertTrue(finalize_track.is_shadow_receiver(road_meta, {"render": True, "physical": True}, "full"))
        self.assertFalse(finalize_track.is_shadow_receiver(tree_meta, {"render": True, "physical": False}, "baked_and_cars"))
        self.assertFalse(finalize_track.is_shadow_receiver(tree_meta, {"render": True, "physical": False}, "full"))
        self.assertFalse(finalize_track.is_shadow_receiver(hut_meta, {"render": True, "physical": False}, "baked_and_cars"))
        self.assertFalse(finalize_track.is_shadow_receiver(hut_meta, {"render": True, "physical": False}, "full"))

        # Off, baked, and baked_and_cars return None from shadow_caster (baked_and_cars assigns overhead bridge casters separately).
        self.assertIsNone(finalize_track.shadow_caster(hut_meta, cutouts, mode="off", radius=15.0, tris=200))
        self.assertIsNone(finalize_track.shadow_caster(hut_meta, cutouts, mode="baked", radius=15.0, tris=200))
        self.assertIsNone(finalize_track.shadow_caster(hut_meta, cutouts, mode="baked_and_cars", radius=15.0, tris=200))
        self.assertIsNone(finalize_track.shadow_caster(tree_meta, cutouts, mode="baked_and_cars", radius=15.0, tris=200))

        # Tightened ShadowReceiver: non-ground prop with upward=0.6 (e.g. pole/barrel/roof) must NOT receive.
        pole_cap_meta = {
            "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
            "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
            "rf2_material": "pole_metal", "ground_like": False, "track_surface": False, "upward": 0.65,
        }
        self.assertFalse(finalize_track.is_shadow_receiver(pole_cap_meta, {"render": True, "physical": False}, "baked"))
        self.assertFalse(finalize_track.is_shadow_receiver(pole_cap_meta, {"render": True, "physical": False}, "full"))

        # Full enables Texture foliage casters and opaque Solid casters up to 150 m at 64x64.
        self.assertEqual(finalize_track.shadow_caster(tree_meta, cutouts, mode="full", radius=40.0, tris=500), ("Texture", 64))
        self.assertIsNone(finalize_track.shadow_caster(tree_meta, cutouts, mode="full", radius=200.0, tris=500))
        self.assertEqual(finalize_track.shadow_caster(hut_meta, cutouts, mode="full", radius=40.0, tris=500), ("Solid", 64))

        # Distance LOD culling: grass=250m, tree=800m, small prop=600m, road=0 (full range).
        self.assertEqual(finalize_track.gtr2_lod_range(road_meta, {"physical": True, "radius": 20.0}), (0.0, 0.0))
        self.assertEqual(finalize_track.gtr2_lod_range(tree_meta, {"physical": False, "radius": 100.0}), (0.0, 800.0))
        self.assertEqual(finalize_track.gtr2_lod_range(hut_meta, {"physical": False, "radius": 15.0}), (0.0, 600.0))
        grass_meta = dict(tree_meta, shader="ksGrass")
        self.assertEqual(finalize_track.gtr2_lod_range(grass_meta, {"physical": False, "radius": 120.0}), (0.0, 250.0))

    def test_shadow_caster_budget_and_prioritization(self):
        # 1. Hard caps in baked (<=50: bridges prioritized + near-track structures),
        #    baked_and_cars (<=30 overhead bridges), and full (<=100), regardless of input order.
        for bmode, expected_cap in (
            ("baked", finalize_track.BAKED_DYNAMIC_SHADOW_MAX_CASTERS),
            ("baked_and_cars", finalize_track.BAKED_BRIDGE_SHADOW_MAX_CASTERS),
        ):
            n_far = expected_cap + 15
            rows_baked = [
                {
                    "gmt": f"far_struct_{i}.gmt", "render": True, "timing": False,
                    "radius": 25.0, "aiw_dist": 10.0, "shadow": ("Solid", 64, "Dynamic"), "_meta": {},
                }
                for i in range(n_far)
            ]
            # Put an overhead bridge (_bridge_caster=True, even with larger aiw_dist) and a
            # trackside gantry at the very end of the list; bridges must always win slots.
            rows_baked.append({
                "gmt": "bridge.gmt", "render": True, "timing": False,
                "radius": 12.0, "aiw_dist": 40.0, "shadow": ("Solid", 64, "Dynamic"),
                "_bridge_caster": True, "_meta": {},
            })
            rows_baked.append({
                "gmt": "gantry.gmt", "render": True, "timing": False,
                "radius": 18.0, "aiw_dist": 2.0, "shadow": ("Solid", 64, "Dynamic"),
                "_bridge_caster": True, "_meta": {},
            })
            stats = finalize_track.apply_shadow_caster_budget(rows_baked, mode=bmode)
            kept_baked = [r["gmt"] for r in rows_baked if r["shadow"] is not None]
            self.assertEqual(len(kept_baked), expected_cap)
            self.assertEqual(stats["kept"], expected_cap)
            self.assertEqual(stats["dropped"], n_far + 2 - expected_cap)
            self.assertIn("bridge.gmt", kept_baked)
            self.assertIn("gantry.gmt", kept_baked)

        # 2. Full mode caps at 100, prioritizes near-track structures & near-track trees,
        #    and drops distant forest trees (>50m from AIW).
        rows_full = [
            {
                "gmt": f"bg_prop_{i}.gmt", "render": True, "timing": False,
                "radius": 6.0, "aiw_dist": 110.0, "shadow": ("Solid", 64), "_meta": {},
            }
            for i in range(110)
        ]
        rows_full.extend([
            {
                "gmt": "pit_bldg.gmt", "render": True, "timing": False,
                "radius": 35.0, "aiw_dist": 10.0, "shadow": ("Solid", 64), "_meta": {},
            },
            {
                "gmt": "near_tree.gmt", "render": True, "timing": False,
                "radius": 18.0, "aiw_dist": 15.0, "shadow": ("Texture", 64),
                "_meta": {"shader": "ksTree", "alpha_test": True},
            },
            {
                "gmt": "far_tree.gmt", "render": True, "timing": False,
                "radius": 30.0, "aiw_dist": 85.0, "shadow": ("Texture", 64),
                "_meta": {"shader": "ksTree", "alpha_test": True},
            },
            {
                "gmt": "hidden_obj.gmt", "render": False, "timing": False,
                "radius": 50.0, "aiw_dist": 0.0, "shadow": ("Solid", 64), "_meta": {},
            },
        ])
        stats_full = finalize_track.apply_shadow_caster_budget(rows_full, mode="full")
        kept_full = {
            r["gmt"] for r in rows_full
            if r["shadow"] is not None and r.get("render", True)
        }
        self.assertEqual(len(kept_full), finalize_track.FULL_SHADOW_MAX_CASTERS)
        self.assertEqual(stats_full["kept"], 100)
        self.assertEqual(stats_full["dropped_far_trees"], 1)
        self.assertIn("pit_bldg.gmt", kept_full)
        self.assertIn("near_tree.gmt", kept_full)
        self.assertNotIn("far_tree.gmt", kept_full)

        # 3. End-to-end distance computation from real GMT bounding boxes + AIW waypoints.
        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)
            aiw_path = os.path.join(tmp, "test.AIW")
            with open(aiw_path, "w", encoding="utf-8") as f:
                f.write(
                    "[Waypoint]\n"
                    "wp_pos=(0.0,0.0,0.0)\n"
                    "wp_pos=(0.0,0.0,50.0)\n"
                    "wp_pos=(0.0,0.0,100.0)\n"
                )
            # Far prop at x=120..124, near gantry spanning x=-10..10 over the track.
            far_corners = ((120.0, 0.0, 20.0), (124.0, 0.0, 20.0), (124.0, 4.0, 24.0), (120.0, 4.0, 24.0))
            gantry_corners = ((-10.0, 6.0, 48.0), (10.0, 6.0, 48.0), (10.0, 10.0, 52.0), (-10.0, 10.0, 52.0))
            far_tree_corners = ((80.0, 0.0, 40.0), (95.0, 0.0, 40.0), (95.0, 15.0, 55.0), (80.0, 15.0, 55.0))
            with open(os.path.join(gmt_dir, "far_prop.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("far_prop", far_corners, "_invisible.dds"))
            with open(os.path.join(gmt_dir, "gantry.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("gantry", gantry_corners, "_invisible.dds"))
            with open(os.path.join(gmt_dir, "far_tree.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("far_tree", far_tree_corners, "_invisible.dds"))

            rows = [
                {"gmt": "far_prop.gmt", "render": True, "timing": False, "radius": 4.0, "shadow": ("Solid", 32), "_meta": {}},
                {"gmt": "far_tree.gmt", "render": True, "timing": False, "radius": 15.0, "shadow": ("Texture", 64), "_meta": {"shader": "ksTree", "alpha_test": True}},
                {"gmt": "gantry.gmt", "render": True, "timing": False, "radius": 12.0, "shadow": ("Solid", 64), "_meta": {}},
            ]
            res = finalize_track.apply_shadow_caster_budget(
                rows, mode="full", gmt_dir=gmt_dir, aiw_path=aiw_path, max_casters=1,
            )
            self.assertEqual(res["kept"], 1)
            self.assertEqual(res["dropped_far_trees"], 1)
            self.assertIsNone(rows[0]["shadow"])
            self.assertIsNone(rows[1]["shadow"])
            self.assertEqual(rows[2]["shadow"], ("Solid", 64))

        # 4. ShadowReceiver cap (<= 220) prioritizes road/track surfaces ahead of distant off-road ground.
        rec_rows = [
            {
                "gmt": f"far_ground_{i}.gmt", "render": True, "timing": False,
                "physical": False, "shadow_receiver": True, "aiw_dist": 180.0,
                "_meta": {"rf2_material": "gras_far", "ground_like": True, "track_surface": False},
            }
            for i in range(250)
        ]
        rec_rows.append({
            "gmt": "main_road.gmt", "render": True, "timing": False,
            "physical": True, "shadow_receiver": True, "aiw_dist": 0.0,
            "_meta": {"rf2_material": "road_asph", "ground_like": True, "track_surface": True},
        })
        rec_stats = finalize_track.apply_shadow_receiver_budget(rec_rows)
        kept_recs = {r["gmt"] for r in rec_rows if r["shadow_receiver"]}
        self.assertEqual(len(kept_recs), finalize_track.MAX_SHADOW_RECEIVERS)
        self.assertEqual(rec_stats["dropped"], 31)
        self.assertIn("main_road.gmt", kept_recs)

    def test_shadow_receiver_excludes_upright_track_surface_and_prioritizes_visual_road(self):
        # 1. Upright roadside props/walls marked track_surface=True (within 25m of racing line)
        #    must NOT become shadow receivers, while flat patches and kerbs DO receive shadows.
        wall_meta = {
            "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
            "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
            "ac_material": "walls1", "rf2_material": "walls1",
            "ground_like": False, "track_surface": True, "flatness": 0.375, "upward": 0.35,
        }
        wall_cap_meta = dict(wall_meta, upward=0.99)
        advert_meta = {
            "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
            "alpha_test": False, "needs_blend": False, "shader": "ksPerPixelMultiMap",
            "ac_material": "adverts", "rf2_material": "adverts",
            "ground_like": False, "track_surface": True, "flatness": 0.0, "upward": 0.04,
        }
        cobble_patch_meta = {
            "render": True, "cast_shadows": False, "decal": False, "backdrop": False,
            "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
            "ac_material": "cobblesJ", "rf2_material": "cobblesJ",
            "ground_like": False, "track_surface": False, "flatness": 1.0, "upward": 1.0,
        }
        kerb_meta = {
            "render": True, "cast_shadows": False, "decal": False, "backdrop": False,
            "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
            "ac_material": "kerbs", "rf2_material": "kerbs",
            "ground_like": False, "track_surface": True, "flatness": 0.667, "upward": 0.25,
        }
        for mode in ("baked_and_cars", "full"):
            self.assertFalse(finalize_track.is_shadow_receiver(wall_meta, {"render": True, "physical": False}, mode))
            self.assertFalse(finalize_track.is_shadow_receiver(wall_cap_meta, {"render": True, "physical": False}, mode))
            self.assertFalse(finalize_track.is_shadow_receiver(advert_meta, {"render": True, "physical": False}, mode))
            self.assertTrue(finalize_track.is_shadow_receiver(cobble_patch_meta, {"render": True, "physical": False}, mode))
            self.assertTrue(finalize_track.is_shadow_receiver(kerb_meta, {"render": True, "physical": False}, mode))

        # 2. Visual-only road chunks (smaller radius, physical=False) must beat huge overlapping
        #    grass/terrain tiles (larger radius, track_surface=True, bbox_dist==0.0), including
        #    opaque-named visual roads verified purely by vertex proximity to the AIW corridor.
        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)
            aiw_path = os.path.join(tmp, "test.AIW")
            with open(aiw_path, "w", encoding="utf-8") as f:
                f.write(
                    "[Waypoint]\n"
                    "wp_pos=(0.0,0.0,0.0)\nwp_width=(5.0,5.0,5.0,5.0)\nwp_branchID=(0)\n"
                    "wp_pos=(0.0,0.0,40.0)\nwp_width=(5.0,5.0,5.0,5.0)\nwp_branchID=(0)\n"
                    "wp_pos=(0.0,0.0,80.0)\nwp_width=(5.0,5.0,5.0,5.0)\nwp_branchID=(0)\n"
                    "wp_pos=(15.0,0.0,40.0)\nwp_width=(4.0,4.0,4.0,4.0)\nwp_branchID=(1)\n"
                )
            # Huge terrain tile straddling the road centerline (bbox_dist == 0.0, radius ~ 280 m),
            # whose vertices are all at +-200 m off the road.
            grass_corners = ((-200.0, 0.0, -100.0), (200.0, 0.0, -100.0), (200.0, 0.0, 200.0), (-200.0, 0.0, 200.0))
            road_corners = ((-4.0, 0.0, 10.0), (4.0, 0.0, 10.0), (4.0, 0.0, 70.0), (-4.0, 0.0, 70.0))
            pit_corners = ((12.0, 0.0, 30.0), (18.0, 0.0, 30.0), (18.0, 0.0, 50.0), (12.0, 0.0, 50.0))
            with open(os.path.join(gmt_dir, "Vgrass_HUGE.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("Vgrass_HUGE", grass_corners, "_invisible.dds"))
            with open(os.path.join(gmt_dir, "Vroad_01.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("Vroad_01", road_corners, "_invisible.dds"))
            with open(os.path.join(gmt_dir, "Object001.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("Object001", road_corners, "_invisible.dds"))
            with open(os.path.join(gmt_dir, "V_pits.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("V_pits", pit_corners, "_invisible.dds"))

            rows = [
                {
                    "gmt": "Vgrass_HUGE.gmt", "mesh": f"Vgrass_HUGE_p{i}", "render": True,
                    "timing": False, "physical": False, "radius": 280.0 - i * 0.1,
                    "shadow_receiver": True,
                    "_meta": {
                        "ac_material": "terrain-2", "rf2_material": "terrain_2",
                        "ground_like": True, "track_surface": True, "under_rubber": False,
                        "textures": {"txDiffuse": "terrain4096-2.dds"},
                    },
                }
                for i in range(10)
            ]
            rows.extend([
                {
                    "gmt": "Vroad_01.gmt", "mesh": "Vroad_01", "render": True,
                    "timing": False, "physical": False, "radius": 30.0,
                    "shadow_receiver": True,
                    "_meta": {
                        "ac_material": "road2", "rf2_material": "road2",
                        "ground_like": True, "track_surface": True, "under_rubber": True,
                        "textures": {"txDiffuse": "asph2.dds"},
                    },
                },
                {
                    "gmt": "Object001.gmt", "mesh": "Object001", "render": True,
                    "timing": False, "physical": False, "radius": 30.0,
                    "shadow_receiver": True,
                    "_meta": {
                        "ac_material": "mat_01", "rf2_material": "mat_01",
                        "ground_like": True, "track_surface": True, "under_rubber": False,
                        "textures": {"txDiffuse": "tex01.dds"},
                    },
                },
                {
                    "gmt": "V_pits.gmt", "mesh": "V_pits", "render": True,
                    "timing": False, "physical": False, "radius": 12.0,
                    "shadow_receiver": True,
                    "_meta": {
                        "ac_material": "mat_pit", "rf2_material": "mat_pit",
                        "ground_like": True, "track_surface": True, "under_rubber": False,
                        "textures": {"txDiffuse": "tex02.dds"},
                    },
                },
            ])
            stats = finalize_track.apply_shadow_receiver_budget(
                rows, gmt_dir=gmt_dir, aiw_path=aiw_path, max_receivers=3,
            )
            kept = [r["mesh"] for r in rows if r["shadow_receiver"]]
            self.assertEqual(stats["kept"], 3)
            self.assertEqual(set(kept), {"Vroad_01", "Object001", "V_pits"})

        # 3. Long unsplit circuit with > MAX_SHADOW_RECEIVERS verified core road chunks keeps
        #    every core road chunk (up to MAX_ROAD_SHADOW_RECEIVERS) instead of dropping tarmac.
        mega_rows = [
            {
                "gmt": f"Vgrass_far_{i}.gmt", "mesh": f"Vgrass_far_{i}", "render": True,
                "timing": False, "physical": False, "shadow_receiver": True, "aiw_dist": 50.0,
                "_meta": {"rf2_material": "terrain_2", "ground_like": True, "track_surface": True},
            }
            for i in range(40)
        ] + [
            {
                "gmt": f"Vroad_{i:03d}.gmt", "mesh": f"Vroad_{i:03d}", "render": True,
                "timing": False, "physical": False, "shadow_receiver": True, "aiw_dist": 0.0,
                "_meta": {
                    "ac_material": "road", "rf2_material": "road",
                    "ground_like": True, "track_surface": True, "under_rubber": True,
                },
            }
            for i in range(240)
        ]
        mega_stats = finalize_track.apply_shadow_receiver_budget(mega_rows)
        kept_mega = {r["gmt"] for r in mega_rows if r["shadow_receiver"]}
        self.assertEqual(mega_stats["kept"], 240)
        self.assertEqual(mega_stats["dropped"], 40)
        self.assertTrue(all(f"Vroad_{i:03d}.gmt" in kept_mega for i in range(240)))
        self.assertFalse(any(g.startswith("Vgrass_far_") for g in kept_mega))

    def test_shadow_bake_sun_subdivide_and_alpha_raycast(self):
        import numpy as np
        import shadow_bake

        # 1. Solar elevation & left-handed GTR2 direction at Spa-Francorchamps latitude (50.44 N) on July 1.
        # At NorthDir=270, North=-X and East=+Z, so 08:00 (East-Southeast, azim ~97.5 deg) has sz > 0 and sx > 0.
        svec, elev, azim, raw_elev = shadow_bake.sun_direction("08:00")
        self.assertAlmostEqual(elev, 36.54, delta=0.5)
        self.assertAlmostEqual(raw_elev, elev, delta=0.01)
        self.assertGreater(svec[1], 0.5)
        self.assertGreater(svec[2], 0.7)
        self.assertGreater(svec[0], 0.0)
        self.assertAlmostEqual(sum(c * c for c in svec), 1.0, places=5)
        s_noon, noon_elev, _, _ = shadow_bake.sun_direction("12:00")
        self.assertAlmostEqual(noon_elev, 62.66, delta=0.5)
        # Solar noon (due South = +X at NorthDir=270): sx > 0, |sz| ~ 0.
        self.assertGreater(s_noon[0], 0.4)
        self.assertAlmostEqual(s_noon[2], 0.0, delta=0.05)

        # 2. DDS alpha decoding (uncompressed 32-bit BGRA and DXT5).
        def _make_dxt5_half_alpha(path):
            # 8x4 DXT5: left 4x4 block alpha=255, right 4x4 block alpha=0.
            hdr = bytearray(128)
            hdr[0:4] = b"DDS "
            struct.pack_into("<I", hdr, 4, 124)
            struct.pack_into("<3I", hdr, 8, 0x1007, 4, 8)  # flags, height=4, width=8
            struct.pack_into("<I", hdr, 76, 32)
            struct.pack_into("<I", hdr, 80, 0x04)  # DDPF_FOURCC
            hdr[84:88] = b"DXT5"
            blk_opaque = bytes([255, 255, 0, 0, 0, 0, 0, 0]) + bytes(8)
            blk_transp = bytes([0, 0, 0, 0, 0, 0, 0, 0]) + bytes(8)
            with open(path, "wb") as f:
                f.write(hdr + blk_opaque + blk_transp)

        # Helper to strip FaceData (nface=0) on a minimal GTR2 quad so it is visual-only.
        def _make_visual_quad_gmt(name, corners, tex_name):
            raw = bytearray(gmt_gtr2.make_quad_gtr2_gmt(name, corners, tex_name))
            # Zero out nface/nnorm in header (mesh still points to valid verts/uvs/tris).
            struct.pack_into("<4I", raw, 0x174, 0, 0, 0, 0)
            return bytes(raw)

        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            maps_dir = os.path.join(tmp, "maps")
            os.makedirs(gmt_dir)
            os.makedirs(maps_dir)

            tree_dds = os.path.join(maps_dir, "tree_half.dds")
            _make_dxt5_half_alpha(tree_dds)
            amap = shadow_bake.load_dds_alpha(tree_dds)
            self.assertEqual(amap.shape, (4, 8))
            self.assertTrue(np.all(amap[:, :4] == 255))
            self.assertTrue(np.all(amap[:, 4:] == 0))

            # Coarse 20x20m visual road quad at Y=0.
            road_corners = (
                (-10.0, 0.0, -10.0), (10.0, 0.0, -10.0),
                (10.0, 0.0, 10.0), (-10.0, 0.0, 10.0),
            )
            road_path = os.path.join(gmt_dir, "road_vis.gmt")
            with open(road_path, "wb") as f:
                f.write(_make_visual_quad_gmt("road_vis", road_corners, "_white.dds"))

            # Place an opaque roof and an alpha-tested tree canopy along the sun ray above
            # two distinct spots on the road: (-4, 0, 0) and (+4, 0, 0).
            sx, sy, sz = svec
            h = 6.0
            t_ray = h / sy
            # Opaque block centered above (-4, 0, 0) along sun_vec:
            bx, bz = -4.0 + sx * t_ray, 0.0 + sz * t_ray
            bldg_corners = (
                (bx - 2.5, h, bz - 2.5), (bx + 2.5, h, bz - 2.5),
                (bx + 2.5, h, bz + 2.5), (bx - 2.5, h, bz + 2.5),
            )
            with open(os.path.join(gmt_dir, "bldg.gmt"), "wb") as f:
                f.write(_make_visual_quad_gmt("bldg", bldg_corners, "_white.dds"))

            # Alpha-tested tree canopy centered above (+4, 0, 0) along sun_vec:
            # U in [0, 0.5] is opaque (x in [tx-4, tx]), U in [0.5, 1] is transparent (x in [tx, tx+4]).
            tx, tz = 4.0 + sx * t_ray, 0.0 + sz * t_ray
            tree_corners = (
                (tx - 4.0, h, tz - 2.5), (tx + 4.0, h, tz - 2.5),
                (tx + 4.0, h, tz + 2.5), (tx - 4.0, h, tz + 2.5),
            )
            with open(os.path.join(gmt_dir, "tree_canopy.gmt"), "wb") as f:
                f.write(_make_visual_quad_gmt("tree_canopy", tree_corners, "tree_half.dds"))

            exported = [
                {
                    "gmt": "road_vis.gmt", "render": True, "timing": False, "physical": False,
                    "_meta": {
                        "render": True, "cast_shadows": False, "decal": False, "backdrop": False,
                        "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
                        "rf2_material": "road_asph", "ground_like": True, "track_surface": True, "upward": 1.0,
                    },
                },
                {
                    "gmt": "bldg.gmt", "render": True, "timing": False, "physical": False,
                    "_meta": {
                        "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
                        "alpha_test": False, "needs_blend": False, "shader": "ksPerPixel",
                        "rf2_material": "pit_bldg", "ground_like": False, "upward": 0.2,
                    },
                },
                {
                    "gmt": "tree_canopy.gmt", "render": True, "timing": False, "physical": False,
                    "_meta": {
                        "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
                        "alpha_test": True, "needs_blend": False, "shader": "ksTree",
                        "rf2_material": "tree_01", "ground_like": False, "upward": 0.0,
                    },
                },
            ]

            # Test baked_and_cars mode with an overhead bridge already carrying a live
            # Dynamic Solid ShadowCaster: bridge must be skipped by the baker (no
            # double-darkening on ShadowReceiver=True road), while tree_canopy still
            # bakes with exact DXT5 alpha transparency.
            with open(road_path, "rb") as f:
                road_orig = f.read()
            exported[1]["shadow"] = ("Solid", 64, "Dynamic")
            st_live = shadow_bake.bake_staged_shadows(
                tmp, exported, mode="baked_and_cars", track_time="08:00",
                cutouts={"tree_01": 128}, is_tree_fn=finalize_track.is_tree_or_grass_object,
                subdivide_max_edge=2.0,
            )
            self.assertEqual(st_live["casters"], 1)
            self.assertGreater(st_live["subdivided_gmts"], 0)
            self.assertGreater(st_live["verts_shadowed"], 0)
            parsed_live = shadow_bake._parse_gtr2_gmt(road_path)
            pos_live = parsed_live["meshes"][0]["pos"]
            col_live = parsed_live["meshes"][0]["dcolor"][:, 0]
            # Under opaque half of tree (x ~ +2.0, z ~ 0): darkened (< 200).
            under_tree_opaque = col_live[(np.abs(pos_live[:, 0] - 2.0) < 1.5) & (np.abs(pos_live[:, 2]) < 1.5)]
            self.assertTrue(len(under_tree_opaque) > 0 and np.min(under_tree_opaque) < 200)
            # Under transparent half of tree (x ~ +6.5, z ~ 0): unshadowed (255).
            under_tree_transp = col_live[(np.abs(pos_live[:, 0] - 6.5) < 1.0) & (np.abs(pos_live[:, 2]) < 1.0)]
            self.assertTrue(len(under_tree_transp) > 0 and np.all(under_tree_transp == 255))
            # Under live-caster bridge (x ~ -4.0, z ~ 0): NOT baked (255) to avoid double-shadowing.
            under_bldg_live = col_live[(np.abs(pos_live[:, 0] + 4.0) < 1.2) & (np.abs(pos_live[:, 2]) < 1.2)]
            self.assertTrue(len(under_bldg_live) > 0 and np.all(under_bldg_live == 255))

            # Restore road and keep live bridge caster flag -> in baked mode (road
            # ShadowReceiver=False, stripped FaceData), BOTH bridge AND tree_canopy
            # bake static shadows onto the road while the bridge's live caster
            # casts dynamic shadows onto cars.
            with open(road_path, "wb") as f:
                f.write(road_orig)
            st_b = shadow_bake.bake_staged_shadows(
                tmp, exported, mode="baked", track_time="08:00",
                cutouts={"tree_01": 128}, is_tree_fn=finalize_track.is_tree_or_grass_object,
                subdivide_max_edge=2.0,
            )
            self.assertEqual(st_b["casters"], 2)
            parsed_b = shadow_bake._parse_gtr2_gmt(road_path)
            pos_b = parsed_b["meshes"][0]["pos"]
            col_b = parsed_b["meshes"][0]["dcolor"][:, 0]
            under_bldg_b = col_b[(np.abs(pos_b[:, 0] + 4.0) < 1.2) & (np.abs(pos_b[:, 2]) < 1.2)]
            under_tree_b = col_b[(np.abs(pos_b[:, 0] - 2.0) < 1.5) & (np.abs(pos_b[:, 2]) < 1.5)]
            self.assertTrue(len(under_bldg_b) > 0 and np.min(under_bldg_b) < 200)
            self.assertTrue(len(under_tree_b) > 0 and np.min(under_tree_b) < 200)

    def test_shadow_bake_backface_guardrails_bushes_and_nan_normals(self):
        import numpy as np
        import shadow_bake

        svec, _elev, _azim, _raw = shadow_bake.sun_direction("08:00")
        sx, sy, sz = svec

        def _make_visual_quad_with_normal(name, corners, norm_xyz, tex_name="_white.dds"):
            raw = bytearray(gmt_gtr2.make_quad_gtr2_gmt(name, corners, tex_name))
            struct.pack_into("<4I", raw, 0x174, 0, 0, 0, 0)
            moff = struct.unpack_from("<I", raw, 0x170)[0] + 4
            vcount, voff_r = struct.unpack_from("<2I", raw, moff + 8)
            voff = voff_r + 4
            nx, ny, nz = norm_xyz
            for vi in range(vcount):
                struct.pack_into("<3f", raw, voff + vi * 32 + 12, nx, ny, nz)
            return bytes(raw)

        hnorm = (sx * sx + sz * sz) ** 0.5
        hx, hz = sx / hnorm, sz / hnorm  # horizontal unit vector toward sun
        px, pz = -hz, hx                 # horizontal perpendicular vector along rail

        def _vertical_quad(cx, cy, cz, half_w, half_h):
            return (
                (cx - px * half_w, cy - half_h, cz - pz * half_w),
                (cx + px * half_w, cy - half_h, cz + pz * half_w),
                (cx + px * half_w, cy + half_h, cz + pz * half_w),
                (cx - px * half_w, cy + half_h, cz - pz * half_w),
            )

        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)

            # 1. Sun-facing guardrail (normal = +sun) shaded by tall grandstand 8 m along sun_vec:
            #    MUST be darkened (~140) because GTR2 shines direct sun onto it.
            rail_lit_sh_path = os.path.join(gmt_dir, "grail_sunfacing_shadowed.gmt")
            with open(rail_lit_sh_path, "wb") as f:
                f.write(_make_visual_quad_with_normal(
                    "grail_sunfacing_shadowed", _vertical_quad(0.0, 1.0, 0.0, 2.0, 0.5),
                    (hx, 0.0, hz),
                ))

            # 2. Back-facing guardrail (normal = -sun, sun behind it) with grandstand 8 m behind it:
            #    MUST stay 255 (no double-darkening, since GTR2 already shades it via max(0, N.L)=0).
            rail_back_path = os.path.join(gmt_dir, "grail_backfacing.gmt")
            with open(rail_back_path, "wb") as f:
                f.write(_make_visual_quad_with_normal(
                    "grail_backfacing", _vertical_quad(0.0, 1.0, 0.0, 2.0, 0.5),
                    (-hx, 0.0, -hz),
                ))

            # Tall grandstand 8 m along sun_vec from (0, 1, 0):
            stand_path = os.path.join(gmt_dir, "grandstand.gmt")
            with open(stand_path, "wb") as f:
                f.write(_make_visual_quad_with_normal(
                    "grandstand",
                    _vertical_quad(sx * 8.0, 1.0 + sy * 8.0, sz * 8.0, 4.0, 3.0),
                    (-hx, 0.0, -hz),
                ))

            # 3. Bush sitting under the grandstand shadow (external_only receiver).
            bush_sh_path = os.path.join(gmt_dir, "bush_shadowed.gmt")
            with open(bush_sh_path, "wb") as f:
                f.write(_make_visual_quad_with_normal(
                    "bush_shadowed", _vertical_quad(0.0, 1.0, 0.0, 1.0, 0.5),
                    (0.0, 1.0, 0.0),
                ))

            # 4. Sunlit bush far away (x=-60) with a NaN normal on vertex 0.
            bush_sun_path = os.path.join(gmt_dir, "bush_sunlit.gmt")
            raw_bs = bytearray(_make_visual_quad_with_normal(
                "bush_sunlit", _vertical_quad(-60.0, 1.0, 0.0, 1.0, 0.5),
                (0.0, 1.0, 0.0),
            ))
            moff = struct.unpack_from("<I", raw_bs, 0x170)[0] + 4
            _vc, voff_r = struct.unpack_from("<2I", raw_bs, moff + 8)
            struct.pack_into("<3f", raw_bs, voff_r + 4 + 12, float("nan"), float("nan"), float("nan"))
            with open(bush_sun_path, "wb") as f:
                f.write(raw_bs)

            # 5. Guardrail with NaN normals under grandstand -> falls back to +Y, ~140, NOT 0.
            rail_nan_path = os.path.join(gmt_dir, "grail_nan.gmt")
            with open(rail_nan_path, "wb") as f:
                f.write(_make_visual_quad_with_normal(
                    "grail_nan", _vertical_quad(0.0, 1.0, 0.0, 1.0, 0.5),
                    (float("nan"), float("nan"), float("nan")),
                ))

            def _row(gmt, cast=False, is_bush=False):
                return {
                    "gmt": gmt, "render": True, "timing": False, "physical": False,
                    "_meta": {
                        "render": True, "cast_shadows": cast, "decal": False, "backdrop": False,
                        "alpha_test": is_bush, "needs_blend": False,
                        "shader": "ksTree" if is_bush else "ksPerPixel",
                        "rf2_material": "bush_01" if is_bush else "grails",
                        "ground_like": False, "upward": 0.0,
                    },
                }

            exported = [
                _row("grail_sunfacing_shadowed.gmt", cast=False),
                _row("grail_backfacing.gmt", cast=False),
                _row("grandstand.gmt", cast=True),
                _row("bush_shadowed.gmt", cast=True, is_bush=True),
                _row("bush_sunlit.gmt", cast=True, is_bush=True),
                _row("grail_nan.gmt", cast=False),
            ]
            st = shadow_bake.bake_staged_shadows(
                tmp, exported, mode="baked", track_time="08:00",
                is_tree_fn=finalize_track.is_tree_or_grass_object,
                subdivide_max_edge=0.0,
            )
            self.assertGreater(st["verts_shadowed"], 0)

            # Sun-facing guardrail behind grandstand MUST be darkened (~140).
            d_rail_sh = shadow_bake._parse_gtr2_gmt(rail_lit_sh_path)["meshes"][0]["dcolor"][:, 0]
            self.assertTrue(np.all(d_rail_sh < 160), f"Expected darkened sun-facing guardrail, got {d_rail_sh}")

            # Back-facing guardrail MUST stay 255 (zero double-darkening).
            d_rail_back = shadow_bake._parse_gtr2_gmt(rail_back_path)["meshes"][0]["dcolor"][:, 0]
            self.assertTrue(np.all(d_rail_back == 255), f"Expected unshadowed back-facing guardrail, got {d_rail_back}")

            # Bush sitting behind grandstand MUST be shadowed (~140).
            d_bush_sh = shadow_bake._parse_gtr2_gmt(bush_sh_path)["meshes"][0]["dcolor"][:, 0]
            self.assertTrue(np.all(d_bush_sh < 160), f"Expected shadowed bush, got {d_bush_sh}")

            # Sunlit bush with NaN normal MUST stay unshadowed (255) and never turn 0.
            d_bush_sun = shadow_bake._parse_gtr2_gmt(bush_sun_path)["meshes"][0]["dcolor"][:, 0]
            self.assertTrue(np.all(d_bush_sun == 255), f"Expected unshadowed bush, got {d_bush_sun}")

            # Shadowed guardrail with NaN normals MUST be ~140, NOT pitch-black 0.
            d_rail_nan = shadow_bake._parse_gtr2_gmt(rail_nan_path)["meshes"][0]["dcolor"][:, 0]
            self.assertTrue(np.all((d_rail_nan >= 120) & (d_rail_nan <= 160)), f"Bad NaN normal dcolor: {d_rail_nan}")

    def test_overhead_bridge_casters_and_a8l8_xlum(self):
        import subprocess
        import numpy as np

        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)
            aiw_path = os.path.join(tmp, "track.AIW")
            with open(aiw_path, "w", encoding="utf-8") as f:
                f.write("[Waypoint]\n")
                for z in range(0, 105, 5):
                    f.write(
                        f"wp_pos=(0.0,0.0,{float(z):.1f})\n"
                        "wp_width=(6.0,6.0,10.0,10.0)\n"
                        "wp_branchID=(0)\n"
                    )

            # 1. Large opaque bridge deck spanning x=-8..+8 at y=6.0 over z=48..54 (area=96m2, span=17m).
            bridge_corners = (
                (-8.0, 6.0, 48.0), (8.0, 6.0, 48.0),
                (8.0, 6.0, 54.0), (-8.0, 6.0, 54.0),
            )
            # 2. Roadside building off to the side at x=18..30, y=0..10 (NOT overhanging track).
            bldg_corners = (
                (18.0, 0.0, 40.0), (30.0, 0.0, 40.0),
                (30.0, 10.0, 52.0), (18.0, 10.0, 52.0),
            )
            # 3. Tiny overhead sign spanning x=-1..+1, y=5..6 (area=2m2, span=2m -> too small).
            sign_corners = (
                (-1.0, 5.0, 20.0), (1.0, 5.0, 20.0),
                (1.0, 6.0, 20.5), (-1.0, 6.0, 20.5),
            )
            # 4. Large alpha-tested tree canopy overhanging track -> excluded (foliage).
            tree_corners = (
                (-7.0, 7.0, 70.0), (7.0, 7.0, 70.0),
                (7.0, 7.0, 76.0), (-7.0, 7.0, 76.0),
            )
            for name, corners in (
                ("bridge", bridge_corners),
                ("bldg", bldg_corners),
                ("sign", sign_corners),
                ("tree", tree_corners),
            ):
                with open(os.path.join(gmt_dir, name + ".gmt"), "wb") as f:
                    f.write(gmt_gtr2.make_quad_gtr2_gmt(name, corners, "_white.dds"))

            def _mk_row(gmt, radius, alpha_test=False, shader="ksPerPixel"):
                return {
                    "gmt": gmt, "render": True, "timing": False, "physical": False,
                    "radius": radius, "tris": 2, "shadow": None,
                    "_meta": {
                        "render": True, "cast_shadows": True, "decal": False, "backdrop": False,
                        "alpha_test": alpha_test, "needs_blend": False, "shader": shader,
                        "rf2_material": "mat_" + gmt, "ground_like": False, "upward": 0.5,
                    },
                }

            rows = [
                _mk_row("bridge.gmt", 10.0),
                _mk_row("bldg.gmt", 12.0),
                _mk_row("sign.gmt", 2.0),
                _mk_row("tree.gmt", 10.0, alpha_test=True, shader="ksTree"),
            ]
            res = finalize_track.apply_overhead_bridge_casters(
                rows, gmt_dir=gmt_dir, aiw_path=aiw_path,
            )
            self.assertEqual(res["bridges"], 1)
            self.assertEqual(rows[0]["shadow"], ("Solid", 64, "Dynamic"))
            self.assertEqual(
                finalize_track.format_shadow_caster(rows[0]["shadow"]),
                "ShadowCaster=(Dynamic, Solid, 64, 64)",
            )
            self.assertEqual(
                finalize_track.format_shadow_caster(("Solid", 64)),
                "ShadowCaster=(Static, Solid, 64, 64)",
            )
            self.assertIsNone(rows[1]["shadow"])
            self.assertIsNone(rows[2]["shadow"])
            self.assertIsNone(rows[3]["shadow"])

            # Now test near-track structure dynamic casters in baked mode:
            # bridges keep priority, near-track opaque buildings/towers fill remaining
            # slots up to max_casters, and trees/far/low/road meshes are excluded.
            pit_corners = (
                (10.0, 0.0, 10.0), (10.0, 0.0, 45.0),
                (10.0, 12.0, 45.0), (10.0, 12.0, 10.0),
            )
            tower_corners = (
                (12.0, 0.0, 50.0), (12.0, 0.0, 56.0),
                (12.0, 8.0, 56.0), (12.0, 8.0, 50.0),
            )
            far_bldg_corners = (
                (70.0, 0.0, 20.0), (70.0, 0.0, 50.0),
                (70.0, 14.0, 50.0), (70.0, 14.0, 20.0),
            )
            low_wall_corners = (
                (9.0, 0.0, 20.0), (9.0, 0.0, 40.0),
                (9.0, 1.0, 40.0), (9.0, 1.0, 20.0),
            )
            for name, corners in (
                ("pit_bldg", pit_corners),
                ("tower", tower_corners),
                ("far_bldg", far_bldg_corners),
                ("low_wall", low_wall_corners),
            ):
                with open(os.path.join(gmt_dir, name + ".gmt"), "wb") as f:
                    f.write(gmt_gtr2.make_quad_gtr2_gmt(name, corners, "_white.dds"))

            pit_row = _mk_row("pit_bldg.gmt", 25.0)
            tower_row = _mk_row("tower.gmt", 8.0)
            far_row = _mk_row("far_bldg.gmt", 22.0)
            low_row = _mk_row("low_wall.gmt", 10.0)
            road_row = _mk_row("road_slab.gmt", 20.0)
            road_row["_meta"]["track_surface"] = True
            with open(os.path.join(gmt_dir, "road_slab.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_quad_gtr2_gmt("road_slab", pit_corners, "_white.dds"))

            ext_rows = [rows[0], pit_row, tower_row, far_row, low_row, road_row, rows[3]]
            # With cap=2 (1 bridge already assigned), only the highest-ranked structure
            # (pit_bldg) should be added while the bridge stays intact.
            sres_tight = finalize_track.apply_near_track_structure_casters(
                ext_rows, gmt_dir=gmt_dir, aiw_path=aiw_path, max_casters=2,
            )
            self.assertEqual(sres_tight["existing"], 1)
            self.assertEqual(sres_tight["structures"], 1)
            self.assertEqual(sres_tight["dropped"], 1)
            self.assertEqual(rows[0]["shadow"], ("Solid", 64, "Dynamic"))
            self.assertEqual(pit_row["shadow"], ("Solid", 64, "Dynamic"))
            self.assertIsNone(tower_row["shadow"])
            self.assertIsNone(far_row["shadow"])
            self.assertIsNone(low_row["shadow"])
            self.assertIsNone(road_row["shadow"])
            self.assertIsNone(rows[3]["shadow"])

            # With full default cap (50), both pit_bldg (64x64) and compact tower (32x32)
            # are selected, while far/low/road/tree remain excluded.
            pit_row["shadow"] = None
            sres_full = finalize_track.apply_near_track_structure_casters(
                ext_rows, gmt_dir=gmt_dir, aiw_path=aiw_path,
            )
            self.assertEqual(sres_full["structures"], 2)
            self.assertEqual(sres_full["dropped"], 0)
            self.assertEqual(pit_row["shadow"], ("Solid", 64, "Dynamic"))
            self.assertEqual(tower_row["shadow"], ("Solid", 32, "Dynamic"))
            self.assertIsNone(far_row["shadow"])
            self.assertIsNone(low_row["shadow"])
            self.assertIsNone(road_row["shadow"])
            self.assertIsNone(rows[3]["shadow"])

            # Verify fix_textures.py expands legacy D3D9 A8L8 DDS via -xlum (black RGB + preserved alpha, not green).
            if os.path.isfile(steam_paths.TEXCONV):
                tex_dir = os.path.join(tmp, "tex")
                os.makedirs(tex_dir)
                a8l8_path = os.path.join(tex_dir, "bridge_shadow.dds")
                hdr = bytearray(128)
                hdr[0:4] = b"DDS "
                struct.pack_into("<I", hdr, 4, 124)
                struct.pack_into("<3I", hdr, 8, 0x1007, 8, 8)  # height=8, width=8
                struct.pack_into("<I", hdr, 76, 32)
                struct.pack_into("<I", hdr, 80, 0x20001)  # DDPF_LUMINANCE | DDPF_ALPHAPIXELS
                struct.pack_into("<I", hdr, 88, 16)       # 16 bpp A8L8
                struct.pack_into("<4I", hdr, 92, 0x000000FF, 0, 0, 0x0000FF00)
                pixels = np.zeros((8, 8, 2), dtype=np.uint8)
                pixels[:, :, 0] = 0    # L = 0 (black)
                pixels[:, :, 1] = 150  # A = 150 (semi-transparent shadow)
                with open(a8l8_path, "wb") as f:
                    f.write(hdr + pixels.tobytes())

                fix_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fix_textures.py")
                r = subprocess.run(
                    [sys.executable, fix_py,
                     tex_dir, "--texconv", steam_paths.TEXCONV, "--scale", "1.0", "--jobs", "1"],
                    capture_output=True, text=True,
                )
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                with open(a8l8_path, "rb") as f:
                    out_raw = f.read()
                self.assertEqual(out_raw[84:88], b"DXT5")
                amap = __import__("shadow_bake").load_dds_alpha(a8l8_path)
                self.assertIsNotNone(amap)
                self.assertTrue(np.all((amap >= 145) & (amap <= 155)), f"Bad A8L8 alpha: {amap}")
                # Verify RGB565 endpoints in top mip (4 blocks) are pure black (0), NOT green!
                blks = np.frombuffer(out_raw, dtype=np.uint8, offset=128, count=4 * 16).reshape(4, 16)
                c0 = blks[:, 8:10].view("<u2").reshape(4)
                c1 = blks[:, 10:12].view("<u2").reshape(4)
                self.assertTrue(np.all(c0 == 0) and np.all(c1 == 0), f"A8L8 RGB not black: {c0}, {c1}")

    def test_shadow_receiver_keeps_facedata_and_rebuilds_on_subdivide(self):
        import struct
        import numpy as np
        import gmt_gtr2
        import shadow_bake

        exported = [
            {"gmt": "1ROAD.gmt", "physical": True, "timing": False, "shadow_receiver": False},
            {"gmt": "far_hill.gmt", "physical": True, "timing": False, "shadow_receiver": False},
            {"gmt": "asph_vis.gmt", "physical": False, "timing": False, "shadow_receiver": True},
            {"gmt": "bridge_01.gmt", "physical": False, "timing": False, "shadow_receiver": False,
             "shadow": ("Solid", 64, "Dynamic")},
            {"gmt": "tree_01.gmt", "physical": False, "timing": False, "shadow_receiver": False},
            {"gmt": "XFINISH.gmt", "physical": False, "timing": True, "shadow_receiver": False},
        ]
        for keep_mode in ("baked_and_cars", "full"):
            keep = finalize_track.gmt_face_keep_set(
                exported, far_offroad={"far_hill.gmt"}, mode=keep_mode,
            )
            self.assertIn("1road.gmt", keep)
            self.assertIn("asph_vis.gmt", keep)
            self.assertIn("bridge_01.gmt", keep)
            self.assertIn("xfinish.gmt", keep)
            self.assertNotIn("far_hill.gmt", keep)
            self.assertNotIn("tree_01.gmt", keep)

        # In baked mode: road visual FaceData is stripped, but live overhead bridge
        # casters keep FaceData so bridges cast dynamic shadows onto cars.
        keep_baked = finalize_track.gmt_face_keep_set(
            exported, far_offroad={"far_hill.gmt"}, mode="baked",
        )
        self.assertIn("1road.gmt", keep_baked)
        self.assertIn("xfinish.gmt", keep_baked)
        self.assertIn("bridge_01.gmt", keep_baked)
        self.assertNotIn("asph_vis.gmt", keep_baked)
        self.assertNotIn("far_hill.gmt", keep_baked)
        self.assertNotIn("tree_01.gmt", keep_baked)

        # In off mode: both visual road and shadow casters are stripped.
        keep_off = finalize_track.gmt_face_keep_set(
            exported, far_offroad={"far_hill.gmt"}, mode="off",
        )
        self.assertIn("1road.gmt", keep_off)
        self.assertIn("xfinish.gmt", keep_off)
        self.assertNotIn("asph_vis.gmt", keep_off)
        self.assertNotIn("bridge_01.gmt", keep_off)
        self.assertNotIn("far_hill.gmt", keep_off)
        self.assertNotIn("tree_01.gmt", keep_off)

        # Build a coarse GTR2 GMT WITH FaceData (nface > 0), representing a visual-only
        # ShadowReceiver=True road mesh that kept FaceData for GTR2 car-shadow projection.
        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)

            def _write_gmt_with_faces(path, verts, tris):
                nv = len(verts)
                vbuf = np.zeros((nv, 32), dtype=np.uint8)
                vbuf[:, 0:12] = np.asarray(verts, dtype="<f4").view(np.uint8).reshape(nv, 12)
                vbuf[:, 12:24] = np.tile(np.array([0.0, 1.0, 0.0], dtype="<f4"), (nv, 1)).view(np.uint8).reshape(nv, 12)
                vbuf[:, 24:28] = 255
                uvbuf = np.zeros((nv, 8), dtype="<f4")
                tbuf = np.asarray(tris, dtype="<u2")
                rec = [(None, 0x20004011, 0, False, np.asarray(verts, dtype="<f4"),
                        None, None, None, None, None, tbuf)]
                fb, nb, nf = shadow_bake._build_gtr2_faces_and_normals(rec)

                out = bytearray(gmt_gtr2.GTR2_HEADER_SIZE + gmt_gtr2.GTR2_MESH_SIZE)
                face_off = len(out)
                out.extend(fb)
                norm_off = len(out)
                out.extend(nb)
                voff = len(out)
                out.extend(vbuf.tobytes())
                uvoff = len(out)
                out.extend(uvbuf.tobytes())
                trioff = len(out)
                out.extend(tbuf.tobytes())
                mat_off = len(out)
                out.extend(struct.pack("<I", 0))
                struct.pack_into(
                    "<11I", out, gmt_gtr2.GTR2_HEADER_SIZE,
                    0x20004011, 0, nv, voff - 4, 0, uvoff - 4, 0, 0, 0,
                    len(tbuf) * 3, trioff - 4,
                )
                struct.pack_into("<2I", out, 0, mat_off - 4, gmt_gtr2.GTR2_GMT_FLAGS)
                out[gmt_gtr2.GTR2_MAGIC_OFFSET:gmt_gtr2.GTR2_MAGIC_OFFSET + len(gmt_gtr2.GTR2_GMT_MAGIC)] = gmt_gtr2.GTR2_GMT_MAGIC
                struct.pack_into(
                    "<8I", out, 0x16C,
                    1, gmt_gtr2.GTR2_HEADER_SIZE - 4,
                    nf, face_off - 4, nf, norm_off - 4, 0, voff - 4,
                )
                with open(path, "wb") as f:
                    f.write(out)

            quad_v = [[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 0.0, 10.0], [0.0, 0.0, 10.0]]
            quad_t = [[0, 1, 2], [0, 2, 3]]
            vis_road = os.path.join(gmt_dir, "asph_vis.gmt")
            phys_road = os.path.join(gmt_dir, "phys_road.gmt")
            caster_box = os.path.join(gmt_dir, "wall.gmt")
            _write_gmt_with_faces(vis_road, quad_v, quad_t)
            _write_gmt_with_faces(phys_road, quad_v, quad_t)
            _write_gmt_with_faces(
                caster_box,
                [[5.0, 0.0, 2.0], [5.0, 0.0, 8.0], [5.0, 6.0, 8.0], [5.0, 6.0, 2.0]],
                [[0, 1, 2], [0, 2, 3]],
            )

            # Default allow_faces=False leaves nface > 0 untouched.
            ch0, _, _ = shadow_bake.subdivide_visual_gtr2_gmt(vis_road, max_edge=2.5)
            self.assertFalse(ch0)
            self.assertEqual(gmt_gtr2.gtr2_gmt_face_count(vis_road), 2)

            rows = [
                {
                    "gmt": "asph_vis.gmt", "render": True, "physical": False,
                    "timing": False, "shadow_receiver": True,
                    "_meta": {"render": True, "track_surface": True, "upward": 1.0, "rf2_material": "road_1"},
                },
                {
                    "gmt": "phys_road.gmt", "render": True, "physical": True,
                    "timing": False, "shadow_receiver": True,
                    "_meta": {"render": True, "track_surface": True, "upward": 1.0, "rf2_material": "road_2"},
                },
                {
                    "gmt": "wall.gmt", "render": True, "physical": False,
                    "timing": False, "shadow_receiver": False,
                    "_meta": {"render": True, "cast_shadows": True, "upward": 0.0, "rf2_material": "wall_1"},
                },
            ]
            st = shadow_bake.bake_staged_shadows(
                tmp, rows, mode="baked", track_time="08:00",
                is_tree_fn=finalize_track.is_tree_or_grass_object,
                subdivide_max_edge=2.5,
            )
            # Only the non-physical visual road should be subdivided; physical road stays untouched.
            self.assertEqual(st["subdivided_gmts"], 1)
            self.assertEqual(gmt_gtr2.gtr2_gmt_face_count(phys_road), 2)

            # Subdivided visual road must rebuild valid GTR2 FaceData/NormalData matching its new tris.
            parsed_vis = shadow_bake._parse_gtr2_gmt(vis_road)
            n_tris_vis = len(parsed_vis["meshes"][0]["tris"])
            self.assertGreater(n_tris_vis, 2)
            self.assertEqual(gmt_gtr2.gtr2_gmt_face_count(vis_road), n_tris_vis)
            self.assertEqual(parsed_vis["nface"], n_tris_vis)

    def test_shadow_bake_subdivision_caps_filters_and_crack_free_selective(self):
        import numpy as np
        import shadow_bake

        # 1. Per-mesh GTR2 safety defaults stay strictly under signed 16-bit / 65535 limits.
        self.assertLessEqual(shadow_bake.SUBDIVIDE_MAX_VERTS, 30000)
        self.assertLessEqual(shadow_bake.SUBDIVIDE_MAX_TRIS, 20000)

        # 2. Surface tier classification rejects vertical guardrails, fences, cutouts, and backdrops.
        self.assertIsNone(shadow_bake._subdivide_surface_tier(
            {"render": True, "track_surface": True, "upward": 0.1, "rf2_material": "grail_01"}, {}
        ))
        self.assertIsNone(shadow_bake._subdivide_surface_tier(
            {"render": True, "decal": True, "upward": 0.05, "rf2_material": "fence_01"}, {}
        ))
        self.assertIsNone(shadow_bake._subdivide_surface_tier(
            {"render": True, "ground_like": True, "alpha_test": True, "upward": 0.95, "rf2_material": "grass_at"}, {}
        ))
        self.assertEqual(
            shadow_bake._subdivide_surface_tier(
                {"render": True, "track_surface": True, "upward": 0.95, "rf2_material": "grass_verge"}, {}
            ),
            "ground",
        )
        self.assertEqual(
            shadow_bake._subdivide_surface_tier(
                {"render": True, "track_surface": True, "upward": 1.0, "rf2_material": "asph_01"}, {}
            ),
            "road",
        )
        self.assertEqual(
            shadow_bake._subdivide_surface_tier(
                {"render": True, "decal": True, "track_surface": True, "upward": 1.0, "rf2_material": "whiteline_1"}, {}
            ),
            "road",
        )

        # 3. _subdivide_mesh_arrays enforces both max_tris and max_verts strictly.
        pos = np.array([[0, 0, 0], [40, 0, 0], [40, 0, 40], [0, 0, 40]], dtype=np.float32)
        norm = np.tile(np.array([0, 1, 0], dtype=np.float32), (4, 1))
        dcol = np.full((4, 4), 255, dtype=np.uint8)
        scol = np.zeros((4, 4), dtype=np.uint8)
        uvs = np.zeros((4, 8), dtype=np.float32)
        tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint16)
        ch, p_cap, _, _, _, _, _, t_cap = shadow_bake._subdivide_mesh_arrays(
            pos.copy(), norm.copy(), dcol.copy(), scol.copy(), uvs.copy(), None, tris.copy(),
            max_edge=2.0, max_verts=30000, max_tris=12, max_passes=4,
        )
        self.assertTrue(ch)
        self.assertLessEqual(len(t_cap), 12)
        self.assertEqual(len(t_cap), 8)  # pass 1 -> 8 tris, pass 2 (32 > 12) cleanly stopped

        # 4. Crack-free selective triangle subdivision: subdivide only one corner of a 2x2 grid.
        xs = np.array([0.0, 20.0, 40.0], dtype=np.float32)
        zs = np.array([0.0, 20.0, 40.0], dtype=np.float32)
        g_pos = np.array([[x, 0.0, z] for z in zs for x in xs], dtype=np.float32)
        g_tris = []
        for iz in range(2):
            for ix in range(2):
                i0 = iz * 3 + ix
                g_tris.append([i0, i0 + 1, i0 + 4])
                g_tris.append([i0, i0 + 4, i0 + 3])
        g_tris = np.array(g_tris, dtype=np.uint16)
        g_norm = np.tile(np.array([0, 1, 0], dtype=np.float32), (len(g_pos), 1))
        g_dcol = np.full((len(g_pos), 4), 255, dtype=np.uint8)
        g_scol = np.zeros((len(g_pos), 4), dtype=np.uint8)
        g_uvs = np.zeros((len(g_pos), 8), dtype=np.float32)
        svec, _, _, _ = shadow_bake.sun_direction("12:00")
        u_ax, v_ax, s_ax = shadow_bake._sun_basis(svec)
        # Single caster cell right above (5, 0, 5) at height +10 along sun ray.
        c_pt = np.array([5.0, 0.0, 5.0], dtype=np.float32) + np.asarray(svec, dtype=np.float32) * 10.0
        cu = int(np.floor(float(c_pt @ u_ax) / shadow_bake.GRID_CELL_SIZE))
        cv = int(np.floor(float(c_pt @ v_ax) / shadow_bake.GRID_CELL_SIZE))
        cd = float(c_pt @ s_ax)
        c_cells = {(cu << 32) ^ (cv & 0xFFFFFFFF): cd}

        ch_sel, p_sel, _, _, _, _, _, t_sel = shadow_bake._subdivide_mesh_arrays(
            g_pos.copy(), g_norm.copy(), g_dcol.copy(), g_scol.copy(), g_uvs.copy(), None, g_tris.copy(),
            max_edge=5.0, max_verts=30000, max_tris=20000, max_passes=3,
            caster_cells=c_cells, sun_basis=(u_ax, v_ax, s_ax), selective_tris=True,
        )
        ch_all, p_all, _, _, _, _, _, t_all = shadow_bake._subdivide_mesh_arrays(
            g_pos.copy(), g_norm.copy(), g_dcol.copy(), g_scol.copy(), g_uvs.copy(), None, g_tris.copy(),
            max_edge=5.0, max_verts=30000, max_tris=20000, max_passes=3,
        )
        self.assertTrue(ch_sel and ch_all)
        self.assertLess(len(t_sel), len(t_all))
        self.assertGreater(len(t_sel), len(g_tris))
        # Verify zero T-junctions: no vertex lies strictly in the interior of any triangle edge.
        edge_set = set()
        for a, b, c in t_sel.tolist():
            for u, v in ((a, b), (b, c), (c, a)):
                edge_set.add((min(u, v), max(u, v)))
        for u, v in edge_set:
            pu, pv = p_sel[u], p_sel[v]
            seg = pv - pu
            seg_len2 = float(np.dot(seg, seg))
            if seg_len2 < 1e-6:
                continue
            rel = p_sel - pu
            t_proj = (rel @ seg) / seg_len2
            perp = rel - t_proj[:, None] * seg[None, :]
            dist2 = np.sum(perp * perp, axis=1)
            t_junc = (t_proj > 1e-3) & (t_proj < 1.0 - 1e-3) & (dist2 < 1e-4)
            self.assertFalse(np.any(t_junc), f"T-junction detected on edge ({u}, {v})")

        # 5. End-to-end bake_staged_shadows: caster-footprint skip, near-track AIW culling,
        #    vertical rejection, and global vertex budget prioritizing roads over grass.
        svec08, _, _, _ = shadow_bake.sun_direction("08:00")
        sx, sy, sz = svec08
        t_ray = 6.0 / sy

        def _make_visual_quad(name, corners):
            raw = bytearray(gmt_gtr2.make_quad_gtr2_gmt(name, corners, "_white.dds"))
            struct.pack_into("<4I", raw, 0x174, 0, 0, 0, 0)
            return bytes(raw)

        def _caster_above(cx, cz):
            bx, bz = cx + sx * t_ray, cz + sz * t_ray
            return (
                (bx - 3.0, 6.0, bz - 3.0), (bx + 3.0, 6.0, bz - 3.0),
                (bx + 3.0, 6.0, bz + 3.0), (bx - 3.0, 6.0, bz + 3.0),
            )

        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)
            # AIW centerline along z = 0, x in [0..20].
            with open(os.path.join(tmp, "test.aiw"), "w", encoding="utf-8") as f:
                f.write("[Waypoint]\n")
                for wx in range(0, 25, 5):
                    f.write(f"wp_pos=({wx:.1f},0.0,0.0)\nwp_branchID=(0)\n")

            files = {
                "road_sh.gmt": ((-10, 0, -10), (10, 0, -10), (10, 0, 10), (-10, 0, 10)),
                "road_sun.gmt": ((190, 0, -10), (210, 0, -10), (210, 0, 10), (190, 0, 10)),
                "grass_near.gmt": ((-10, 0, 10), (10, 0, 10), (10, 0, 30), (-10, 0, 30)),
                "hill_far.gmt": ((-10, 0, 140), (10, 0, 140), (10, 0, 160), (-10, 0, 160)),
                "grail.gmt": ((-10, 0, 6), (10, 0, 6), (10, 1, 6), (-10, 1, 6)),
                "caster_road.gmt": _caster_above(0.0, 0.0),
                "caster_grass.gmt": _caster_above(0.0, 20.0),
                "caster_hill.gmt": _caster_above(0.0, 150.0),
            }
            for fn, corners in files.items():
                with open(os.path.join(gmt_dir, fn), "wb") as f:
                    f.write(_make_visual_quad(os.path.splitext(fn)[0], corners))

            exported = [
                {"gmt": "road_sh.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "track_surface": True, "ground_like": True, "upward": 1.0, "rf2_material": "asph_1"}},
                {"gmt": "road_sun.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "track_surface": True, "ground_like": True, "upward": 1.0, "rf2_material": "asph_2"}},
                {"gmt": "grass_near.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "track_surface": False, "ground_like": True, "upward": 1.0, "rf2_material": "gras_1"}},
                {"gmt": "hill_far.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "track_surface": False, "ground_like": True, "upward": 1.0, "rf2_material": "top2_1"}},
                {"gmt": "grail.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "track_surface": True, "ground_like": False, "upward": 0.0, "rf2_material": "grail_1"}},
                {"gmt": "caster_road.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "cast_shadows": True, "upward": 0.0, "rf2_material": "bldg_1"}},
                {"gmt": "caster_grass.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "cast_shadows": True, "upward": 0.0, "rf2_material": "bldg_2"}},
                {"gmt": "caster_hill.gmt", "render": True, "physical": False, "timing": False,
                 "_meta": {"render": True, "cast_shadows": True, "upward": 0.0, "rf2_material": "bldg_3"}},
            ]
            orig_n = len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "road_sh.gmt"))["meshes"][0]["pos"])
            st = shadow_bake.bake_staged_shadows(
                tmp, exported, mode="baked", track_time="08:00",
                is_tree_fn=finalize_track.is_tree_or_grass_object,
                subdivide_max_edge=2.5,
            )
            # Only road_sh and grass_near should be subdivided; road_sun (no caster),
            # hill_far (>40m from AIW), and grail (vertical) stay untouched at orig_n verts.
            self.assertEqual(st["subdivided_gmts"], 2)
            self.assertGreater(len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "road_sh.gmt"))["meshes"][0]["pos"]), orig_n)
            self.assertGreater(len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "grass_near.gmt"))["meshes"][0]["pos"]), orig_n)
            self.assertEqual(len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "road_sun.gmt"))["meshes"][0]["pos"]), orig_n)
            self.assertEqual(len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "hill_far.gmt"))["meshes"][0]["pos"]), orig_n)
            self.assertEqual(len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "grail.gmt"))["meshes"][0]["pos"]), orig_n)
            # Near grass (coarser 5m selective) must have fewer verts than crisp 2.5m road.
            n_road = len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "road_sh.gmt"))["meshes"][0]["pos"])
            n_grass = len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "grass_near.gmt"))["meshes"][0]["pos"])
            self.assertLess(n_grass, n_road)

            # Re-run on fresh files with tight global budget: road gets priority, budget respected.
            for fn, corners in files.items():
                with open(os.path.join(gmt_dir, fn), "wb") as f:
                    f.write(_make_visual_quad(os.path.splitext(fn)[0], corners))
            st_bud = shadow_bake.bake_staged_shadows(
                tmp, exported, mode="baked", track_time="08:00",
                is_tree_fn=finalize_track.is_tree_or_grass_object,
                subdivide_max_edge=2.5,
                max_added_verts=n_road - orig_n,
            )
            self.assertLessEqual(st_bud["subdivided_verts_added"], n_road - orig_n)
            self.assertEqual(len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "road_sh.gmt"))["meshes"][0]["pos"]), n_road)
            self.assertEqual(len(shadow_bake._parse_gtr2_gmt(os.path.join(gmt_dir, "grass_near.gmt"))["meshes"][0]["pos"]), orig_n)

    def test_track_brightness_config_materials_gdb_and_dds(self):
        # Config validation & INI loading.
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(steam_paths.load_config(tmp)["track_brightness"], 0.25)
            with open(os.path.join(tmp, "ac2gtr2.ini"), "w", encoding="utf-8") as f:
                f.write("[track]\ntrack_brightness=0.65\n")
            cfg = steam_paths.load_config(tmp)
            self.assertAlmostEqual(cfg["track_brightness"], 0.65)
            self.assertEqual(cfg["track_brightness_source"], "ini")
            with open(os.path.join(tmp, "ac2gtr2.ini"), "w", encoding="utf-8") as f:
                f.write("[track]\ntrack_brightness=1.5\n")
            with self.assertRaises(ValueError):
                steam_paths.load_config(tmp)
        with self.assertRaises(ValueError):
            steam_paths.validate_track_brightness(-0.1)
        with self.assertRaises(ValueError):
            steam_paths.validate_track_brightness(float("nan"))

        # .gdb lighting interpolation: 0.0 unchanged, 0.25 -> 188 (default), 0.5 -> 210, 1.0 -> 255 (full).
        base_light = finalize_track.gdb_lighting_colors(165, 255, 0.0)
        def_light = finalize_track.gdb_lighting_colors(165, 255, 0.25)
        mid_light = finalize_track.gdb_lighting_colors(165, 255, 0.5)
        max_light = finalize_track.gdb_lighting_colors(165, 255, 1.0)
        self.assertEqual(base_light["day_amb"], (165, 165, 165))
        self.assertEqual(def_light["day_amb"], (188, 188, 188))
        self.assertEqual(mid_light["day_amb"], (210, 210, 210))
        self.assertEqual(max_light["day_amb"], (255, 255, 255))
        self.assertGreater(max_light["sunrise_amb"][0], base_light["sunrise_amb"][0])
        self.assertGreater(max_light["rain_day_amb"][0], base_light["rain_day_amb"][0])

        # GMT material colors: 0.0 byte-exact, 0.25 lifts 25% toward 1.0, 0.5 lifts 50%,
        # 1.0 reaches full 1.0, preserving alpha, specular, and emissive.
        raw_cols = struct.pack(
            "<16f",
            0.40, 0.50, 0.60, 0.85,   # diffuse
            0.20, 0.30, 0.40, 0.75,   # ambient
            0.10, 0.10, 0.10, 1.00,   # specular
            0.00, 0.00, 0.00, 1.00,   # emissive
        )
        self.assertEqual(gmt_gtr2._brighten_material_colors(raw_cols, 0.0), raw_cols)
        def_cols = struct.unpack("<16f", gmt_gtr2._brighten_material_colors(raw_cols, 0.25))
        self.assertAlmostEqual(def_cols[0], 0.55, places=5)
        self.assertAlmostEqual(def_cols[4], 0.40, places=5)
        self.assertAlmostEqual(def_cols[3], 0.85, places=5)
        self.assertAlmostEqual(def_cols[8], 0.10, places=5)
        self.assertAlmostEqual(def_cols[12], 0.00, places=5)
        mid_cols = struct.unpack("<16f", gmt_gtr2._brighten_material_colors(raw_cols, 0.5))
        self.assertEqual(tuple(round(x, 5) for x in mid_cols[:3]), (0.70, 0.75, 0.80))
        self.assertEqual(tuple(round(x, 5) for x in mid_cols[4:7]), (0.60, 0.65, 0.70))
        max_cols = struct.unpack("<16f", gmt_gtr2._brighten_material_colors(raw_cols, 1.0))
        self.assertEqual(tuple(round(x, 5) for x in max_cols[:3]), (1.0, 1.0, 1.0))
        self.assertEqual(tuple(round(x, 5) for x in max_cols[4:7]), (1.0, 1.0, 1.0))
        self.assertAlmostEqual(max_cols[3], 0.85, places=5)
        self.assertAlmostEqual(max_cols[8], 0.10, places=5)
        self.assertAlmostEqual(max_cols[12], 0.00, places=5)

        # DXT1 & DXT5 RGB565 endpoint brightening: preserves headers, alpha blocks,
        # and DXT1 opaque vs 1-bit transparent ordering across edge cases.
        with tempfile.TemporaryDirectory() as tmp:
            def _make_dds(fourcc, blocks_bytes):
                hdr = bytearray(128)
                hdr[0:4] = b"DDS "
                struct.pack_into("<I", hdr, 4, 124)
                struct.pack_into("<III", hdr, 12, 4, 8, len(blocks_bytes))
                struct.pack_into("<I", hdr, 28, 1)
                hdr[84:88] = fourcc
                return bytes(hdr) + blocks_bytes

            # DXT1: block 0 opaque normal (c0 > c1), block 1 opaque crossing/collapsing
            # near white (c0 > c1), block 2 transparent (c0 <= c1).
            dxt1_blocks = (
                struct.pack("<HHI", (12 << 11) | (20 << 5) | 10, (6 << 11) | (10 << 5) | 5, 0x12345678)
                + struct.pack("<HHI", (30 << 11) | (58 << 5) | 28, (29 << 11) | (62 << 5) | 30, 0xAAAAAAAA)
                + struct.pack("<HHI", (8 << 11) | (16 << 5) | 8, (14 << 11) | (28 << 5) | 14, 0xE4E4E4E4)
            )
            p1 = os.path.join(tmp, "test_dxt1.dds")
            orig_dxt1 = _make_dds(b"DXT1", dxt1_blocks)
            with open(p1, "wb") as f:
                f.write(orig_dxt1)
            self.assertFalse(finalize_track.brighten_dds_rgb565(p1, 0.0))
            with open(p1, "rb") as f:
                self.assertEqual(f.read(), orig_dxt1)

            self.assertTrue(finalize_track.brighten_dds_rgb565(p1, 1.0))
            with open(p1, "rb") as f:
                out_dxt1 = f.read()
            self.assertEqual(len(out_dxt1), len(orig_dxt1))
            self.assertEqual(out_dxt1[:128], orig_dxt1[:128])
            b0_c0, b0_c1, _ = struct.unpack_from("<HHI", out_dxt1, 128)
            b1_c0, b1_c1, _ = struct.unpack_from("<HHI", out_dxt1, 136)
            b2_c0, b2_c1, _ = struct.unpack_from("<HHI", out_dxt1, 144)
            self.assertGreater(b0_c0, (12 << 11) | (20 << 5) | 10)
            self.assertGreater(b0_c0, b0_c1)   # opaque stayed opaque
            self.assertGreater(b1_c0, b1_c1)   # saturated opaque never flipped to transparent
            self.assertLessEqual(b2_c0, b2_c1) # 1-bit transparent stayed transparent

            # DXT5: alpha block bytes 0..8 must be untouched.
            alpha_block = bytes([0xAA, 0x55, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66])
            color_block = struct.pack("<HHI", (10 << 11) | (20 << 5) | 10, (4 << 11) | (8 << 5) | 4, 0x0F0F0F0F)
            p5 = os.path.join(tmp, "test_dxt5.dds")
            orig_dxt5 = _make_dds(b"DXT5", alpha_block + color_block)
            with open(p5, "wb") as f:
                f.write(orig_dxt5)
            self.assertTrue(finalize_track.brighten_dds_rgb565(p5, 0.7))
            with open(p5, "rb") as f:
                out_dxt5 = f.read()
            self.assertEqual(out_dxt5[128:136], alpha_block)
            c0_new, c1_new, idx_new = struct.unpack_from("<HHI", out_dxt5, 136)
            self.assertGreater(c0_new, (10 << 11) | (20 << 5) | 10)
            self.assertEqual(idx_new, 0x0F0F0F0F)

            # collect_diffuse_textures picks stage-0 diffuse and excludes bump/spec.
            rf2_bytes = _make_rf2_gmt(
                shader="L2BUMPSPECMAPT0",
                textures=[
                    ("road_diff.dds", 0x18, 1, 3, 0, 0),
                    ("road_spec.dds", 0x18, 1, 3, 0, 0),
                    ("road_nm.dds", 0x18, 1, 3, 0, 0),
                ],
            )
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)
            with open(os.path.join(gmt_dir, "road.gmt"), "wb") as f:
                f.write(gmt_gtr2.convert_rf2_to_gtr2(rf2_bytes, track_brightness=0.5))
            diff_texs = gmt_gtr2.collect_diffuse_textures(gmt_dir)
            self.assertEqual(diff_texs, {"road_diff.dds"})

    def test_detects_ac_vs_rf1_and_rf1_zip_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            ac_dir = os.path.join(tmp, "ac_track")
            os.makedirs(ac_dir)
            with open(os.path.join(ac_dir, "track.kn5"), "wb") as f:
                f.write(b"sc6969")
            self.assertEqual(rf1_track.detect_track_type(ac_dir), "ac")

            rf1_dir = os.path.join(tmp, "rf1_venue")
            lay_a = os.path.join(rf1_dir, "LayoutA")
            lay_b = os.path.join(rf1_dir, "LayoutB")
            os.makedirs(lay_a)
            os.makedirs(lay_b)
            with open(os.path.join(rf1_dir, "venue.mas"), "wb") as f:
                f.write(b"MAS")
            for lay_dir, stem in ((lay_a, "LayoutA"), (lay_b, "LayoutB")):
                with open(os.path.join(lay_dir, stem + ".scn"), "w", encoding="utf-8") as f:
                    f.write("CUBEASF\n")
                with open(os.path.join(lay_dir, stem + ".gdb"), "w", encoding="utf-8") as f:
                    f.write("%s\n{\n}\n" % stem)

            self.assertEqual(rf1_track.detect_track_type(rf1_dir), "rf1")
            self.assertEqual(rf1_track.rf1_layout_names(rf1_dir), ["LayoutA", "LayoutB"])
            # Direct layout folder resolves parent as asset_root.
            root, lays = rf1_track.find_rf1_layouts(lay_a)
            self.assertEqual(os.path.normcase(root), os.path.normcase(rf1_dir))
            self.assertEqual([l["name"] for l in lays], ["LayoutA"])

            # Stock Car Extreme detection via ReizaCommon / AdPack / StockV8 markers.
            sce_dir = os.path.join(tmp, "sce_venue")
            sce_lay = os.path.join(sce_dir, "CMP")
            os.makedirs(sce_lay)
            with open(os.path.join(sce_lay, "CMP.scn"), "w", encoding="utf-8") as f:
                f.write("CUBEASF\nSearchPath=ReizaCommon\nMASFile=AdPackStockcar.MAS\n")
            with open(os.path.join(sce_lay, "CMP.gdb"), "w", encoding="utf-8") as f:
                f.write("CMP\n{\n  Filter Properties = StockV8 *\n}\n")
            self.assertEqual(rf1_track.detect_track_type(sce_dir), "sce")

        # track_zip detects rF1 zip folders when no .kn5 exists.
        names = [
            "Miami22/miami22.mas",
            "Miami22/HRS/HRS.scn",
            "Miami22/HRS/HRS.gdb",
        ]
        self.assertEqual(track_zip.track_folders(names), ["Miami22"])

    def test_rf1_gmt_v200_conversion_scn_to_trk_and_gdb(self):
        # Build a synthetic rF1 GMT v2.00 with 2 meshes / 2 materials:
        #   mesh 0 -> mat 0 (rdax_main, L2USEVERTEXONLY + animated texture)
        #   mesh 1 -> mat 1 at +0x38 (L2BUMPSPECMAPT0 with 3 rF1 stages -> 5 GTR2 stages w/ 2 MATH)
        hdr = bytearray(gmt_gtr2.RF1_HEADER_MIN_SIZE)
        struct.pack_into("<I", hdr, 4, 0x04000020)
        struct.pack_into("<f", hdr, 0x008, 12.5)
        struct.pack_into("<2f", hdr, 0x0E4, 0.0, 2500.0)
        hdr[0x194:0x1D4] = gmt_gtr2._pad_ascii("rf1_road", 64)

        moff = len(hdr)
        mesh_desc0 = bytearray(gmt_gtr2.RF1_MESH_SIZE)
        mesh_desc1 = bytearray(gmt_gtr2.RF1_MESH_SIZE)
        foff = moff + 2 * gmt_gtr2.RF1_MESH_SIZE
        face = struct.pack("<4H2I4f", 0, 1, 2, 2, 0, 0, 0.0, 1.0, 0.0, 2.0)
        noff = foff + len(face)
        norm = struct.pack("<3fI", 0.0, 1.0, 0.0, 0)
        voff = noff + len(norm)
        verts = (
            struct.pack("<6f2I", 0.0, 2.0, 0.0, 0.0, 1.0, 0.0, 0xFFFFFFFF, 0)
            + struct.pack("<6f2I", 4.0, 2.0, 0.0, 0.0, 1.0, 0.0, 0xFFFFFFFF, 0)
            + struct.pack("<6f2I", 0.0, 2.0, 4.0, 0.0, 1.0, 0.0, 0xFFFFFFFF, 0)
        )
        uvoff = voff + len(verts)
        uvs = struct.pack("<8f", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0) * 3
        tanoff = uvoff + len(uvs)
        tans = struct.pack("<6f", 1.0, 0.0, 0.0, 0.0, 0.0, 1.0) * 3
        trioff = tanoff + len(tans)
        tris = struct.pack("<3H", 0, 1, 2)
        mat_off = trioff + len(tris)

        struct.pack_into(
            "<10I", mesh_desc0, 0,
            0x20004011, voff - 4, 0, uvoff - 4, 0, 0, 3, 0, 3, trioff - 4,
        )
        struct.pack_into("<I", mesh_desc0, 0x38, 0)
        struct.pack_into("<I", mesh_desc0, 0x4C, 0xFFFFFFFF)
        struct.pack_into(
            "<10I", mesh_desc1, 0,
            0x20004015, voff - 4, 0, uvoff - 4, 0, tanoff - 4, 3, 0, 3, trioff - 4,
        )
        struct.pack_into("<I", mesh_desc1, 0x38, 1)
        struct.pack_into("<I", mesh_desc1, 0x4C, 0xFFFFFFFF)
        struct.pack_into(
            "<8I", hdr, 0x174,
            2, moff - 4, 1, foff - 4, 1, noff - 4, 0, voff - 4,
        )
        struct.pack_into("<I", hdr, 0, mat_off - 4)

        mat = bytearray()
        mat.extend(struct.pack("<I", 2))
        # Material 0: rdax_main, L2USEVERTEXONLY, static + 3-frame animated tex.
        mat.extend(gmt_gtr2._pad_ascii("rdax_main", 64))
        mat.extend(struct.pack("<I", 0x68900003))
        mat.extend(struct.pack("<16f", *([1.0, 1.0, 1.0, 1.0] * 3 + [0.0, 0.0, 0.0, 1.0])))
        mat.extend(struct.pack("<2If", 2, 1, 1.0))
        for si, (sname, tc) in enumerate((("L0DIFFUSET0", 1), ("L1DIFFUSET0", 1), ("L2USEVERTEXONLY", 0))):
            sb = bytearray(gmt_gtr2.GTR2_SHADER_INFO_SIZE)
            struct.pack_into("<2I", sb, 0, si, tc)
            sb[8:72] = gmt_gtr2._pad_ascii(sname, 64)
            mat.extend(sb)
        mat.extend(bytes(gmt_gtr2.GTR2_MAT_POST_SHADERS_PAD))
        mat.extend(struct.pack("<I", 2))
        tb1 = bytearray(gmt_gtr2.GTR2_TEXTURE_SIZE)
        tb1[:64] = gmt_gtr2._pad_ascii("road.tga", 64)
        struct.pack_into("<IiII", tb1, 64, 0x18, -1, 1, 1)
        mat.extend(tb1)
        tb2 = bytearray(gmt_gtr2.GTR2_TEXTURE_SIZE + 4 * 3 + 12)
        tb2[:64] = gmt_gtr2._pad_ascii("flag.dds", 64)
        struct.pack_into("<IiII", tb2, 64, 0x18, -1, 3, 3)
        struct.pack_into("<3I", tb2, 80, 0, 1, 2)
        mat.extend(tb2)

        # Material 1: L2BUMPSPECMAPT0 with 3 rF1 textures (must expand to 5 with 2 MATH)
        # and GSCE/rF1 local/unique material/texture flags that must be stripped for GTR2.
        mat.extend(gmt_gtr2._pad_ascii("road_bump", 64))
        mat.extend(struct.pack("<I", 0x68940203))
        mat.extend(struct.pack("<16f", *([1.0, 1.0, 1.0, 1.0] * 3 + [0.0, 0.0, 0.0, 1.0])))
        mat.extend(struct.pack("<2If", 2, 1, 1.0))
        for first_t, tc, sname in ((0, 1, "L0DIFFUSET0"), (1, 1, "L1DIFFUSET0"), (2, 3, "L2BUMPSPECMAPT0")):
            sb = bytearray(gmt_gtr2.GTR2_SHADER_INFO_SIZE)
            struct.pack_into("<2I", sb, 0, first_t, tc)
            sb[8:72] = gmt_gtr2._pad_ascii(sname, 64)
            mat.extend(sb)
        mat.extend(bytes(gmt_gtr2.GTR2_MAT_POST_SHADERS_PAD))
        mat.extend(struct.pack("<I", 5))
        for tname in ("road.tga", "road.tga", "road.tga", "road_s.dds", "road_b.dds"):
            tb = bytearray(gmt_gtr2.GTR2_TEXTURE_SIZE)
            tb[:64] = gmt_gtr2._pad_ascii(tname, 64)
            struct.pack_into("<IiII", tb, 64, 0x118, -1, 1, 1)
            mat.extend(tb)

        rf1_raw = bytes(hdr + mesh_desc0 + mesh_desc1 + face + norm + verts + uvs + tans + tris + mat)
        self.assertTrue(gmt_gtr2.is_rf1_gmt(rf1_raw))
        gtr2_raw = gmt_gtr2.convert_rf1_to_gtr2(
            rf1_raw,
            tex_resolver=lambda t: "road.dds" if t.lower() == "road.tga" else t,
        )
        self.assertTrue(gmt_gtr2.is_gtr2_gmt(gtr2_raw))
        info = verify_install._gtr2_gmt_info(gtr2_raw)
        self.assertIsNotNone(info)
        self.assertEqual(info["trailing"], 0)
        self.assertEqual(info["shaders"], ["L2USEVERTEXPIXEL", "L2BUMPSPECMAPT0"])
        self.assertIn(b"road.dds", info["textures"])
        self.assertIn(b"flag.dds", info["textures"])
        self.assertEqual(gtr2_raw.count(b"MATH\x00"), 2)
        self.assertIn(b"road_rdax_main", gtr2_raw)
        # Verify unsupported GSCE/rF1 local material/texture flags were cleared.
        m1_off = gtr2_raw.index(b"road_bump\x00")
        self.assertEqual(struct.unpack_from("<I", gtr2_raw, m1_off + 64)[0], 0x68900003)
        m1_t0 = (m1_off + gmt_gtr2.GTR2_MAT_HEADER_SIZE
                 + 3 * gmt_gtr2.GTR2_SHADER_INFO_SIZE
                 + gmt_gtr2.GTR2_MAT_POST_SHADERS_PAD + 4)
        self.assertEqual(struct.unpack_from("<I", gtr2_raw, m1_t0 + 64)[0], 0x18)
        # Verify mesh 0 -> mat 0 and mesh 1 -> mat 1 in GTR2 108-byte mesh descriptors,
        # and that mesh 1 writes UVTangents offset at +0x1C (+0x18 unused = 0).
        out_moff = struct.unpack_from("<I", gtr2_raw, 0x170)[0] + 4
        self.assertEqual(struct.unpack_from("<I", gtr2_raw, out_moff + 4)[0], 0)
        m1_vals = struct.unpack_from("<11I", gtr2_raw, out_moff + gmt_gtr2.GTR2_MESH_SIZE)
        self.assertEqual(m1_vals[1], 1)
        self.assertEqual(m1_vals[6], 0)
        self.assertGreater(m1_vals[7], 0)
        # plane_d = dot((0,1,0), (0,2,0)) = 2.0
        out_foff = struct.unpack_from("<I", gtr2_raw, 0x178)[0] + 4
        plane_d = struct.unpack_from("<f", gtr2_raw, out_foff + 16)[0]
        self.assertAlmostEqual(plane_d, 2.0, places=4)

        # rF1-only shaders absent from GTR2 GFX.GTR map to stage-compatible stock shaders.
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("L2USEVERTEXONLY"), "L2USEVERTEXPIXEL")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("L0CMAPADDT0"), "L0CMAPT0")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("L1CMAPADDT0"), "L1CMAPT0")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("L2CMAPADDT0"), "L2CMAPT0")
        self.assertEqual(
            gmt_gtr2._remap_rf1_shader_name("L2DIFFUSET0LERPT1XT2T3VERTEXALPHA"),
            "L2DIFFUSET0XT1XT2T3",
        )
        self.assertEqual(
            gmt_gtr2._remap_rf1_shader_name("L2BUMPT0LERPT1VERTEXALPHA"),
            "L2BUMPT0XT1",
        )
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("L2DIFFUSET0"), "L2DIFFUSET0")
        # Stock Car Extreme / Reiza custom shaders map to stock GTR2 GFX.GTR shaders.
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("SIMPLEROADSHADERV2"), "L2BUMPT0XT1")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("ADVANCEDNONLINEDROADSHADERV2"), "L2BUMPT0XT1")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("TREESHADERBB"), "L2DIFFUSET0")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("TERRAINV2MAPPEDVC"), "L2DIFFUSET0")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("RZRUMBLESTRIP"), "L2BUMPT0")
        self.assertEqual(gmt_gtr2._remap_rf1_shader_name("DIFFUSEBUMPSPECR"), "L2BUMPSPECMAPT0")
        self.assertEqual(
            gmt_gtr2._remap_rf1_shader_name("L2BUMPCMAPSPECMAPADDSPECULARREFLECTT0"),
            "L2BUMPCMAPSPECMAPADDALPHAREFLECTT0",
        )

        # Test .scn -> .trk and .gdb conversion across track_shadows modes.
        with tempfile.TemporaryDirectory() as tmp:
            gmt_dir = os.path.join(tmp, "gmt")
            os.makedirs(gmt_dir)
            with open(os.path.join(gmt_dir, "road01.gmt"), "wb") as f:
                f.write(gtr2_raw)
            metrics = rf1_track._collect_gmt_metrics([gmt_dir])
            self.assertIn("road01.gmt", metrics)
            self.assertAlmostEqual(metrics["road01.gmt"][0], 12.5, places=3)
            self.assertEqual(metrics["road01.gmt"][1], 2)

            scn = os.path.join(tmp, "Test.scn")
            with open(scn, "w", encoding="utf-8") as f:
                f.write(
                    "CUBEASF\n"
                    "SearchPath=Test\n"
                    "MASFile=test.mas\n"
                    "MaxShadowRange(350.00)\n"
                    "Light=Direct00\n{\n  Type=Directional Color=(255,255,255)\n}\n"
                    "Instance=skyboxi\n{\n  MeshFile=horizon.gmt\n}\n"
                    "Instance=very_long_rf1_instance_name_exceeding_thirty_one_chars\n"
                    "{\n  MeshFile=road01.gmt CollTarget=True HATTarget=True ShadowReceiver=True "
                    "ShadowCaster=(Dynamic, Texture, 256, 256)\n}\n"
                    "Instance=small_solid\n"
                    "{\n  MeshFile=small_hut.gmt CollTarget=True HATTarget=False ShadowReceiver=True\n"
                    "  ShadowCaster=(Static, Solid, 128, 128)\n"
                    "  ShadowCaster=(Dynamic,Texture,32,32)\n}\n"
                    "Instance=med_solid\n"
                    "{\n  MeshFile=med_stand.gmt CollTarget=False HATTarget=False ShadowReceiver=True\n"
                    "  ShadowObject=(Static, Solid, 256, 256)\n}\n"
                    "Instance=huge_solid\n"
                    "{\n  MeshFile=huge_stand.gmt CollTarget=False HATTarget=False\n"
                    "  ShadowCaster=(Static, Solid, 128, 128)\n}\n"
                    "Instance=static_tex\n"
                    "{\n  MeshFile=tree01.gmt CollTarget=False HATTarget=False\n"
                    "  ShadowCaster=(Static, Texture, 256, 256)\n}\n"
                    "Instance=missing_obj\n{\n  MeshFile=does_not_exist.gmt\n}\n"
                )
            avail = {"road01.gmt", "small_hut.gmt", "med_stand.gmt", "huge_stand.gmt", "tree01.gmt"}
            fake_metrics = {
                "road01.gmt": (12.5, 100),
                "small_hut.gmt": (15.0, 200),
                "med_stand.gmt": (45.0, 1500),
                "huge_stand.gmt": (90.0, 1500),
                "tree01.gmt": (10.0, 50),
            }

            # full mode: keeps static solid/texture casters, all receivers, and authored range,
            # while still stripping Dynamic, Texture casters.
            trk_full, stats_full = rf1_track.convert_scn_to_trk(
                scn, "TestVenue", "Test", avail, "Instance=skyboxi\n{\n}\n",
                track_shadows="full", gmt_metrics=fake_metrics,
            )
            self.assertEqual(stats_full["instances"], 5)
            self.assertEqual(stats_full["skipped_missing"], 1)
            self.assertEqual(stats_full["renamed_long"], 1)
            self.assertEqual(stats_full["stripped_dynamic_casters"], 2)
            self.assertEqual(stats_full["shadow_casters"], 4)
            self.assertEqual(stats_full["shadow_receivers"], 3)
            self.assertIn("MaxShadowRange=(350.0)", trk_full)
            self.assertIn("ShadowCaster=(Static, Solid, 128, 128)", trk_full)
            self.assertIn("ShadowCaster=(Static, Texture, 256, 256)", trk_full)
            self.assertIn("ShadowObject=(Static, Solid, 256, 256)", trk_full)
            self.assertNotIn("ShadowCaster=(Dynamic", trk_full)
            self.assertNotIn("does_not_exist.gmt", trk_full)
            self.assertNotIn("Type=Directional", trk_full)
            for inst in __import__("re").findall(r"(?i)\bInstance=([^\s\{\}]+)", trk_full):
                self.assertLessEqual(len(inst), 31)

            # baked mode (default): caps range to 200m, keeps ShadowReceiver=True only on
            # HATTarget=True, strips Texture & >60m casters, downsizes compact solid casters.
            trk_cmp, stats_cmp = rf1_track.convert_scn_to_trk(
                scn, "TestVenue", "Test", avail, "Instance=skyboxi\n{\n}\n",
                track_shadows="baked", gmt_metrics=fake_metrics,
            )
            self.assertIn("MaxShadowRange=(200.0)", trk_cmp)
            self.assertEqual(stats_cmp["shadow_casters"], 2)
            self.assertEqual(stats_cmp["shadow_receivers"], 1)
            self.assertEqual(stats_cmp["stripped_receivers"], 2)
            self.assertIn("ShadowCaster=(Static, Solid, 32, 32)", trk_cmp)
            self.assertIn("ShadowObject=(Static, Solid, 64, 64)", trk_cmp)
            self.assertNotIn("Texture", trk_cmp)
            self.assertNotIn("128, 128", trk_cmp)
            self.assertNotIn("256, 256", trk_cmp)

            # off mode: strips all casters, caps range to 200m, keeps HATTarget=True receivers.
            trk_off, stats_off = rf1_track.convert_scn_to_trk(
                scn, "TestVenue", "Test", avail, "Instance=skyboxi\n{\n}\n",
                track_shadows="off", gmt_metrics=fake_metrics,
            )
            self.assertIn("MaxShadowRange=(200.0)", trk_off)
            self.assertEqual(stats_off["shadow_casters"], 0)
            self.assertEqual(stats_off["shadow_receivers"], 1)
            self.assertNotIn("ShadowCaster=", trk_off)
            self.assertNotIn("ShadowObject=", trk_off)

            # Texture filename space sanitizing & resolver.
            self.assertEqual(rf1_track.sanitize_texture_filename("ASFALTO 4.DDS"), "ASFALTO_4.DDS")
            self.assertEqual(rf1_track.sanitize_texture_filename("ABU DHABI  DOS.DDS"), "ABU_DHABI_DOS.DDS")
            res = rf1_track._make_tex_resolver(
                {"asfalto_4.dds", "my_flag00.dds"},
                {"asfalto_4": "ASFALTO_4.DDS"},
                renamed_maps={"asfalto 4.dds": "ASFALTO_4.DDS"},
            )
            self.assertEqual(res("ASFALTO 4.DDS"), "ASFALTO_4.DDS")
            self.assertEqual(res("ASFALTO 4.TGA"), "ASFALTO_4.DDS")
            self.assertEqual(res("MY FLAG.DDS"), "MY_FLAG.DDS")

            tdf = os.path.join(tmp, "Test.tdf")
            with open(tdf, "w", encoding="utf-8") as f:
                f.write("[FEEDBACK]\nDry=1.05\nWet=0.88\nMaterials=roada,road\n")
            gdb = os.path.join(tmp, "Test.gdb")
            with open(gdb, "w", encoding="utf-8") as f:
                f.write(
                    "Test\n{\n  TrackName = My Test\n  NorthDirection = 123\n"
                    "  DayAmbientRGB = (110,120,130)\n  Qualify Laptime = 72.5\n}\n"
                )
            used_venues = set()
            out_gdb = rf1_track.build_gtr2_gdb(
                gdb, "TestVenue", "Test", tdf_path=tdf,
                used_venue_names=used_venues, max_vehicles=24,
            )
            self.assertIn("DayAmbientColour = (110,120,130)", out_gdb)
            self.assertIn("NorthDir = 123", out_gdb)
            self.assertIn("RoadDryGrip = 1.050", out_gdb)
            self.assertIn("VenueName = My Test", out_gdb)
            self.assertIn("Max Vehicles = 24", out_gdb)
            # Second layout sharing the same TrackName/VenueName gets a distinct VenueName.
            out_gdb2 = rf1_track.build_gtr2_gdb(
                gdb, "TestVenue", "TestWet", tdf_path=tdf,
                used_venue_names=used_venues,
            )
            self.assertNotIn("VenueName = My Test\n", out_gdb2)

            # Multi-layout IDs & VenueNames avoid shared 4-char prefixes and prefix collisions.
            g1 = os.path.join(tmp, "MFinthen_DTM.gdb")
            g2 = os.path.join(tmp, "MFinthen_DTMwet.gdb")
            with open(g1, "w", encoding="utf-8") as f:
                f.write("MFinthen_DTM\n{\n  TrackName = Mainz-Finthen DTM\n  VenueName = Mainz-Finthen\n}\n")
            with open(g2, "w", encoding="utf-8") as f:
                f.write("MFinthen_DTMwet\n{\n  TrackName = Mainz-Finthen DTM wet\n  VenueName = Mainz-Finthen\n}\n")
            lays = [
                {"name": "MFinthen_DTM", "gdb": g1},
                {"name": "MFinthen_DTMwet", "gdb": g2},
            ]
            lids = rf1_track.assign_rf1_layout_ids(lays)
            self.assertNotEqual(lids["MFinthen_DTM"][:4].lower(), lids["MFinthen_DTMwet"][:4].lower())
            self.assertFalse(lids["MFinthen_DTMwet"].lower().startswith(lids["MFinthen_DTM"].lower()))
            vnames = rf1_track.assign_rf1_display_names(lays, "Mainz-Finthen")
            self.assertFalse(vnames["MFinthen_DTMwet"].lower().startswith(vnames["MFinthen_DTM"].lower()))

            # AIW garagespots > 3 is clamped to actual per-team GarPos count (<= 3).
            aiw_in = os.path.join(tmp, "in.AIW")
            aiw_out = os.path.join(tmp, "out.AIW")
            with open(aiw_in, "w", encoding="utf-8") as f:
                f.write(
                    "[Features]\nstartinggrid=104\npitspots=52\ngaragespots=30\n"
                    "[GRID]\nGridIndex=0\nGridIndex=1\n"
                    "[PITS]\nTeamIndex=0\nGarPos=(0,0,0,0)\nGarPos=(1,0,0,0)\nGarPos=(2,0,0,0)\n"
                )
            aiw_stats = rf1_track.sanitize_rf1_aiw(aiw_in, aiw_out)
            self.assertTrue(aiw_stats["clamped_garagespots"])
            self.assertTrue(aiw_stats["clamped_startinggrid"])
            self.assertTrue(aiw_stats["clamped_pitspots"])
            self.assertEqual(aiw_stats["garage_spots"], 3)
            self.assertEqual(aiw_stats["grid_spots"], 2)
            self.assertEqual(aiw_stats["team_spots"], 1)
            with open(aiw_out, encoding="utf-8") as f:
                aiw_txt = f.read()
                self.assertIn("garagespots=3", aiw_txt)
                self.assertIn("startinggrid=2", aiw_txt)
                self.assertIn("pitspots=1", aiw_txt)
            # Plain TGA header detection rejects encrypted GSCE TGA bytes.
            self.assertTrue(rf1_track._is_plain_tga(bytes([0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 64, 0, 64, 0, 32, 0])))
            self.assertFalse(rf1_track._is_plain_tga(bytes.fromhex("e83aab945f46b13e001eae02c08cac757575")))

            # Moveable=True and Change=False vs static material global/local disambiguation.
            dis_dir = os.path.join(tmp, "dis_gmt")
            os.makedirs(dis_dir)
            with open(os.path.join(dis_dir, "static_pole.gmt"), "wb") as f:
                f.write(gtr2_raw)
            with open(os.path.join(dis_dir, "balloon.gmt"), "wb") as f:
                f.write(gtr2_raw)
            with open(os.path.join(dis_dir, "xpitin.gmt"), "wb") as f:
                f.write(gtr2_raw)
            fake_trk = (
                "Instance=pole01\n{\n  MeshFile=static_pole.gmt CollTarget=True HATTarget=False\n}\n"
                "Instance=balloon01\n{\n  Moveable=True\n  MeshFile=balloon.gmt CollTarget=False HATTarget=False\n}\n"
                "Instance=xpitin\n{\n  Render=False Change=False\n  MeshFile=xpitin.gmt CollTarget=True HATTarget=False\n}\n"
            )
            n_mov, n_var = rf1_track._disambiguate_rf1_materials([dis_dir], [fake_trk])
            self.assertEqual(n_mov, 4)
            self.assertEqual(n_var, 0)
            with open(os.path.join(dis_dir, "balloon.gmt"), "rb") as f:
                b_raw = f.read()
            self.assertIn(b"road_rdax_main_m\x00", b_raw)
            self.assertIn(b"road_bump_m\x00", b_raw)
            with open(os.path.join(dis_dir, "xpitin.gmt"), "rb") as f:
                x_raw = f.read()
            self.assertIn(b"road_rdax_main_nc\x00", x_raw)

    def test_build_dist_release_archive_and_sha256(self):
        import datetime
        import build_dist
        import sha256sum

        self.assertEqual(
            os.path.basename(build_dist.release_dist_dir(r"C:\work", datetime.date(2026, 11, 26))),
            "ac2gtr2_20261126",
        )
        seven_zip = build_dist.find_7z()
        with tempfile.TemporaryDirectory() as tmp:
            rel_dir = build_dist.release_dist_dir(tmp, datetime.date(2026, 11, 26))
            os.makedirs(rel_dir)
            with open(os.path.join(rel_dir, "hello.txt"), "w", encoding="utf-8") as f:
                f.write("ac2gtr2 release test\n")
            archive_path, checksum_path, digest = build_dist.create_release_archive(rel_dir, seven_zip)
            self.assertTrue(os.path.isfile(archive_path))
            self.assertTrue(os.path.isfile(checksum_path))
            self.assertEqual(os.path.basename(archive_path), "ac2gtr2_20261126.7z")
            self.assertEqual(os.path.basename(checksum_path), "ac2gtr2_20261126.7z.sha256.txt")
            self.assertEqual(digest, sha256sum.sha256_file(archive_path))
            with open(checksum_path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "%s  ac2gtr2_20261126.7z\n" % digest)

        # _ignore_rfactortools strips unused GUI/Tcl/Tk/checksums while keeping CLI runtime.
        skipped = build_dist._ignore_rfactortools(".", [
            "masunpack.exe", "rfactorcrypt.exe", "python33.dll", "library.zip",
            "rfactortools._crypt.pyd", "PIL._imaging.pyd", "COPYING.txt",
            "rfactortools-gui.exe", "minised-gui.exe", "maspack.exe",
            "checksums", "data", "tcl", "tk", "tcl85.dll", "tk85.dll", "_tkinter.pyd",
        ])
        for keep in ("masunpack.exe", "rfactorcrypt.exe", "python33.dll", "library.zip",
                     "rfactortools._crypt.pyd", "PIL._imaging.pyd", "COPYING.txt"):
            self.assertNotIn(keep, skipped)
        for drop in ("rfactortools-gui.exe", "minised-gui.exe", "maspack.exe",
                     "checksums", "data", "tcl", "tk", "tcl85.dll", "tk85.dll", "_tkinter.pyd"):
            self.assertIn(drop, skipped)

    def test_no_hardcoded_local_tool_paths_and_dist_tool_resolution(self):
        import ast
        import io
        import pathlib
        import re
        import check_setup

        # 1. Verify no production Python file encodes a hardcoded drive-letter local path.
        repo_root = pathlib.Path(steam_paths.__file__).resolve().parent
        drive_pat = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]")
        offenders = []
        for py in sorted(repo_root.glob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"), filename=py.name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if drive_pat.search(node.value):
                        offenders.append("%s:%d: %r" % (py.name, node.lineno, node.value))
        self.assertEqual(offenders, [], "Hardcoded local paths found:\n" + "\n".join(offenders))

        # 2. Running from dist (frozen) ALWAYS uses dist-local paths even if env vars are set.
        with tempfile.TemporaryDirectory() as tmp:
            dist_root = os.path.join(tmp, "my_dist")
            os.makedirs(dist_root)
            fake_env = {
                "AC2GTR2_BLENDER": os.path.join(tmp, "external", "blender.exe"),
                "AC2GTR2_TEXCONV": os.path.join(tmp, "external", "texconv.exe"),
                "AC2GTR2_MASUNPACK": os.path.join(tmp, "external", "masunpack.exe"),
                "AC2GTR2_RFACTORCRYPT": os.path.join(tmp, "external", "rfactorcrypt.exe"),
                "AC2GTR2_AC_DIR": os.path.join(tmp, "external", "ac"),
                "AC2GTR2_GAME_DIR": os.path.join(tmp, "external", "gtr2"),
            }
            dist_paths = steam_paths.resolve_paths(app_root=dist_root, frozen=True, env=fake_env)
            self.assertTrue(dist_paths["IS_STANDALONE"])
            self.assertEqual(dist_paths["TOOLS_ROOT"], os.path.abspath(dist_root))
            self.assertEqual(dist_paths["BLENDER"], os.path.join(dist_root, "tools", "blender", "blender.exe"))
            self.assertEqual(dist_paths["BLENDER_STAGE"], os.path.join(dist_root, "tools", "blender_scripts", "blender_stage.py"))
            self.assertEqual(dist_paths["TEXCONV"], os.path.join(dist_root, "tools", "texconv", "texconv.exe"))
            self.assertEqual(dist_paths["MASUNPACK"], os.path.join(dist_root, "tools", "rfactortools", "masunpack.exe"))
            self.assertEqual(dist_paths["RFACTORCRYPT"], os.path.join(dist_root, "tools", "rfactortools", "rfactorcrypt.exe"))
            self.assertEqual(dist_paths["AC_DIR"], os.path.join(dist_root, "data", "ac"))
            self.assertEqual(dist_paths["GTR2_DIR"], os.path.join(dist_root, "data", "gtr2"))

            # 3. Running from Python directly gets all tools from <script_path>/dist/.
            src_root = os.path.join(tmp, "repo")
            os.makedirs(src_root)
            with open(os.path.join(src_root, "blender_stage.py"), "w", encoding="utf-8") as f:
                f.write("# stub\n")
            py_paths = steam_paths.resolve_paths(app_root=src_root, frozen=False, env={})
            expected_dist = os.path.join(src_root, "dist")
            self.assertFalse(py_paths["IS_STANDALONE"])
            self.assertEqual(py_paths["TOOLS_ROOT"], expected_dist)
            self.assertFalse(steam_paths.dist_ready(py_paths["TOOLS_ROOT"]))
            self.assertEqual(py_paths["BLENDER"], os.path.join(expected_dist, "tools", "blender", "blender.exe"))
            self.assertEqual(py_paths["TEXCONV"], os.path.join(expected_dist, "tools", "texconv", "texconv.exe"))
            self.assertEqual(py_paths["MASUNPACK"], os.path.join(expected_dist, "tools", "rfactortools", "masunpack.exe"))
            self.assertEqual(py_paths["RFACTORCRYPT"], os.path.join(expected_dist, "tools", "rfactortools", "rfactorcrypt.exe"))
            self.assertEqual(py_paths["AC_DIR"], os.path.join(expected_dist, "data", "ac"))
            self.assertEqual(py_paths["GTR2_DIR"], os.path.join(expected_dist, "data", "gtr2"))
            self.assertEqual(py_paths["BLENDER_STAGE"], os.path.join(src_root, "blender_stage.py"))

            # 4. check_setup requires build_dist.py to be run first when dist/ is missing.
            buf = io.StringIO()
            with mock.patch.object(steam_paths, "IS_STANDALONE", False), \
                    mock.patch.object(steam_paths, "TOOLS_ROOT", expected_dist), \
                    mock.patch.object(steam_paths, "AC_DIR", py_paths["AC_DIR"]), \
                    mock.patch.object(steam_paths, "GTR2_DIR", py_paths["GTR2_DIR"]), \
                    mock.patch.object(steam_paths, "TEXCONV", py_paths["TEXCONV"]), \
                    mock.patch.object(steam_paths, "APP_DIR", src_root), \
                    mock.patch.object(sys, "stdout", buf):
                ok = check_setup.check(need_blender=False)
            self.assertFalse(ok)
            self.assertIn("build_dist.py", buf.getvalue())

            # Once dist/tools and dist/data exist, dist_ready() is True.
            os.makedirs(os.path.join(expected_dist, "tools"))
            os.makedirs(os.path.join(expected_dist, "data"))
            self.assertTrue(steam_paths.dist_ready(expected_dist))

    def test_csp_hidden_meshes_reads_ext_config_is_renderable_zero(self):
        import convert_track

        with tempfile.TemporaryDirectory() as tmp:
            track_dir = os.path.join(tmp, "sebring_test")
            ext_dir = os.path.join(track_dir, "extension")
            os.makedirs(ext_dir)
            with open(os.path.join(ext_dir, "ext_config.ini"), "w", encoding="utf-8") as f:
                f.write(
                    "[MESH_ADJUSTMENT_...]\n"
                    "MESHES = crowd_sit0, OBJ5_SUB0\n"
                    "IS_RENDERABLE = 0\n\n"
                    "[MESH_ADJUSTMENT_...]\n"
                    "MESHES = 1ROAD14?\n"
                    "IS_VISIBLE = false\n\n"
                    "[MESH_ADJUSTMENT_...]\n"
                    "ACTIVE = 0\n"
                    "MESHES = disabled_mesh\n"
                    "IS_RENDERABLE = 0\n\n"
                    "[MESH_ADJUSTMENT_...]\n"
                    "CONDITION = NIGHT_SMOOTH\n"
                    "MESHES = night_only_mesh\n"
                    "IS_RENDERABLE = 0\n"
                )
            mesh_rx, mat_rx = convert_track.csp_hidden_meshes(track_dir, tmp)
            self.assertEqual(mat_rx, [])
            self.assertTrue(any(rx.match("crowd_sit0") for rx in mesh_rx))
            self.assertTrue(any(rx.match("obj5_sub0") for rx in mesh_rx))
            self.assertTrue(any(rx.match("1ROAD149") for rx in mesh_rx))
            self.assertFalse(any(rx.match("disabled_mesh") for rx in mesh_rx))
            self.assertFalse(any(rx.match("night_only_mesh") for rx in mesh_rx))
            self.assertFalse(any(rx.match("1ROAD100") for rx in mesh_rx))

    def test_rf1_vertexalpha_shaders_tangent_offset_and_image_textures(self):
        import gmt_gtr2
        import rf1_track

        def _make_tex_rec(name, stage):
            tb = bytearray(gmt_gtr2.GTR2_TEXTURE_SIZE)
            tb[:64] = gmt_gtr2._pad_ascii(name, 64)
            struct.pack_into("<I", tb, 72, 1)  # static texture
            struct.pack_into("<I", tb, 88, stage)
            return bytes(tb)

        def _make_rf1_mat(name, level_specs, tex_recs):
            buf = bytearray()
            mhdr = bytearray(gmt_gtr2.GTR2_MAT_HEADER_SIZE)
            mhdr[:64] = gmt_gtr2._pad_ascii(name, 64)
            buf.extend(mhdr)
            for first_t, cnt, sh_name in level_specs:
                sb = bytearray(gmt_gtr2.GTR2_SHADER_INFO_SIZE)
                struct.pack_into("<2I", sb, 0, first_t, cnt)
                sb[8:72] = gmt_gtr2._pad_ascii(sh_name, 64)
                buf.extend(sb)
            buf.extend(bytes(gmt_gtr2.GTR2_MAT_POST_SHADERS_PAD))
            buf.extend(struct.pack("<I", len(tex_recs)))
            for tr in tex_recs:
                buf.extend(tr)
            return bytes(buf)

        def _parse_gtr2_mats(mat_bytes):
            nmat = struct.unpack_from("<I", mat_bytes, 0)[0]
            pos = 4
            out = []
            for _ in range(nmat):
                mname = mat_bytes[pos:pos + 64].split(b"\x00", 1)[0].decode("ascii")
                pos += gmt_gtr2.GTR2_MAT_HEADER_SIZE
                lvs = []
                for _ in range(3):
                    ft, tc = struct.unpack_from("<2I", mat_bytes, pos)
                    sh = mat_bytes[pos + 8:pos + 72].split(b"\x00", 1)[0].decode("ascii")
                    lvs.append((sh, ft, tc))
                    pos += gmt_gtr2.GTR2_SHADER_INFO_SIZE
                pos += gmt_gtr2.GTR2_MAT_POST_SHADERS_PAD
                ntex = struct.unpack_from("<I", mat_bytes, pos)[0]
                pos += 4
                texs = []
                for _ in range(ntex):
                    sz = gmt_gtr2.tex_record_size(mat_bytes, pos)
                    tn = mat_bytes[pos:pos + 64].split(b"\x00", 1)[0].decode("ascii")
                    st = struct.unpack_from("<I", mat_bytes, pos + 88)[0]
                    texs.append((tn, st))
                    pos += sz
                out.append((mname, lvs, texs))
            return out

        # Build 3 rF1 materials matching Racalmuto's vertex-alpha terrain shaders:
        # 0: grvl8_0 (L2BUMPT0LERPT1VERTEXALPHA, 3 stages on L0 incl. MATH)
        mat0 = _make_rf1_mat(
            "grvl8_0",
            [
                (0, 3, "L0DIFFUSET0LERPT1VERTEXALPHA"),
                (3, 2, "L1DIFFUSET0LERPT1VERTEXALPHA"),
                (5, 3, "L2BUMPT0LERPT1VERTEXALPHA"),
            ],
            [
                _make_tex_rec("sand.dds", 0), _make_tex_rec("sat.dds", 1), _make_tex_rec("MATH", 2),
                _make_tex_rec("sand.dds", 0), _make_tex_rec("sat.dds", 1),
                _make_tex_rec("sand.dds", 0), _make_tex_rec("sat.dds", 1), _make_tex_rec("sand_b.dds", 2),
            ],
        )
        # 1: grass4_0 (L2DIFFUSET0LERPT1XT2T3VERTEXALPHA -> multiply T0xT1xT2+T3)
        mat1 = _make_rf1_mat(
            "grass4_0",
            [
                (0, 3, "L0DIFFUSET0LERPT1VERTEXALPHA"),
                (3, 2, "L1DIFFUSET0LERPT1VERTEXALPHA"),
                (5, 4, "L2DIFFUSET0LERPT1XT2T3VERTEXALPHA"),
            ],
            [
                _make_tex_rec("grass.dds", 0), _make_tex_rec("sat.dds", 1), _make_tex_rec("MATH", 2),
                _make_tex_rec("grass.dds", 0), _make_tex_rec("sat.dds", 1),
                _make_tex_rec("grass.dds", 0), _make_tex_rec("sat.dds", 1),
                _make_tex_rec("multi.dds", 2), _make_tex_rec("add.dds", 3),
            ],
        )
        # 2: grvl91_0 (L2BUMPSPECMAPT0LERPT1VERTEXALPHA -> L2BUMPT0XT1, bump stage 3 -> 2)
        mat2 = _make_rf1_mat(
            "grvl91_0",
            [
                (0, 3, "L0DIFFUSET0LERPT1VERTEXALPHA"),
                (3, 2, "L1DIFFUSET0LERPT1VERTEXALPHA"),
                (5, 4, "L2BUMPSPECMAPT0LERPT1VERTEXALPHA"),
            ],
            [
                _make_tex_rec("grv.dds", 0), _make_tex_rec("sat.dds", 1), _make_tex_rec("MATH", 2),
                _make_tex_rec("grv.dds", 0), _make_tex_rec("sat.dds", 1),
                _make_tex_rec("grv.dds", 0), _make_tex_rec("sat.dds", 1),
                _make_tex_rec("grv_s.dds", 2), _make_tex_rec("grv_b.dds", 3),
            ],
        )

        rewritten, _uv4 = gmt_gtr2._rewrite_rf1_materials(
            struct.pack("<I", 3) + mat0 + mat1 + mat2,
            remap_surfaces=False,
            mat_has_tangents={0: True, 1: False, 2: True},
        )
        parsed = _parse_gtr2_mats(rewritten)

        # grvl8_0: L0/L1 drop stray MATH -> 2 stages L*DIFFUSET0XT1; L2 -> L2BUMPT0XT1 (3 stages)
        self.assertEqual(parsed[0][1], [("L0DIFFUSET0XT1", 0, 2), ("L1DIFFUSET0XT1", 2, 2), ("L2BUMPT0XT1", 4, 3)])
        self.assertEqual(parsed[0][2][4:7], [("sand.dds", 0), ("sat.dds", 1), ("sand_b.dds", 2)])

        # grass4_0: L2 -> L2DIFFUSET0XT1XT2T3 (4 stages, multiply instead of additive)
        self.assertEqual(parsed[1][1], [("L0DIFFUSET0XT1", 0, 2), ("L1DIFFUSET0XT1", 2, 2), ("L2DIFFUSET0XT1XT2T3", 4, 4)])

        # grvl91_0: L2 -> L2BUMPT0XT1 with bump stage re-indexed from 3 to 2
        self.assertEqual(parsed[2][1], [("L0DIFFUSET0XT1", 0, 2), ("L1DIFFUSET0XT1", 2, 2), ("L2BUMPT0XT1", 4, 3)])
        self.assertEqual(parsed[2][2][4:7], [("grv.dds", 0), ("sat.dds", 1), ("grv_b.dds", 2)])

        # Verify convert_rf1_to_gtr2 writes tangent stream offset at +0x1C (and +0x18 == 0).
        rf1_hdr_size = gmt_gtr2.RF1_HEADER_MIN_SIZE
        rf1_hdr = bytearray(rf1_hdr_size + gmt_gtr2.RF1_MESH_SIZE)
        v_pos = len(rf1_hdr)
        rf1_hdr.extend(b"\x00" * (3 * gmt_gtr2.GTR2_VERTEX_SIZE))
        uv_pos = len(rf1_hdr)
        rf1_hdr.extend(b"\x00" * (3 * gmt_gtr2.GTR2_UV_SIZE))
        tan_pos = len(rf1_hdr)
        rf1_hdr.extend(b"\x00" * (3 * gmt_gtr2.GTR2_TANGENT_SIZE))
        tri_pos = len(rf1_hdr)
        rf1_hdr.extend(struct.pack("<3H", 0, 1, 2))
        mat_pos = len(rf1_hdr)
        rf1_hdr.extend(struct.pack("<I", 1) + mat0)
        struct.pack_into("<2I", rf1_hdr, 0, mat_pos - 4, 0x04000020)
        struct.pack_into("<8I", rf1_hdr, 0x174, 1, rf1_hdr_size - 4, 0, 0, 0, 0, 0, v_pos - 4)
        desc = rf1_hdr_size
        struct.pack_into(
            "<10I", rf1_hdr, desc,
            0x20004015, v_pos - 4, 0, uv_pos - 4, 0, tan_pos - 4, 3, 0, 3, tri_pos - 4,
        )
        struct.pack_into("<I", rf1_hdr, desc + 0x38, 0)
        gtr2_bytes = gmt_gtr2.convert_rf1_to_gtr2(bytes(rf1_hdr), remap_surfaces=False)
        vals = struct.unpack_from("<11I", gtr2_bytes, gmt_gtr2.GTR2_HEADER_SIZE)
        self.assertEqual(vals[6], 0)          # +0x18 unused
        self.assertGreater(vals[7], 0)        # +0x1C UVTangents offset

        # Verify TEXTURE_EXTS includes .jpg/.jpeg/.png and _convert_image_textures_to_dds updates maps.
        self.assertTrue({".jpg", ".jpeg", ".png"}.issubset(rf1_track.TEXTURE_EXTS))
        with tempfile.TemporaryDirectory() as tmp:
            for fn in ("TEXTURE0.JPG", "GREENFLAG.PNG"):
                with open(os.path.join(tmp, fn), "wb") as f:
                    f.write(b"dummy")
            fake_tc = os.path.join(tmp, "texconv.exe")
            with open(fake_tc, "wb") as f:
                f.write(b"MZ")
            reg = {"texture0.jpg": "TEXTURE0.JPG", "greenflag.png": "GREENFLAG.PNG"}
            ren = {}

            def _fake_run(cmd, **kw):
                out_dir = cmd[cmd.index("-o") + 1]
                src_p = cmd[-1]
                out_dds = os.path.join(out_dir, os.path.splitext(os.path.basename(src_p))[0] + ".dds")
                with open(out_dds, "wb") as f:
                    f.write(b"DDS " + b"\x00" * 124)
                return mock.Mock(returncode=0)

            with mock.patch.object(rf1_track.subprocess, "run", side_effect=_fake_run):
                n_conv = rf1_track._convert_image_textures_to_dds(
                    tmp, fake_tc, map_registry=reg, renamed_maps=ren
                )
            self.assertEqual(n_conv, 2)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "TEXTURE0.dds")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "GREENFLAG.dds")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "TEXTURE0.JPG")))
            self.assertEqual(ren["texture0.jpg"], "TEXTURE0.dds")
            self.assertEqual(ren["greenflag.png"], "GREENFLAG.dds")
            self.assertIn("texture0.dds", reg)
            self.assertNotIn("texture0.jpg", reg)

    def test_make_aiw_fallback_grid_starts(self):
        import make_aiw

        st = [((1.0, 0.0, 2.0), 0.1, "AC_START_0")]
        pt = [((3.0, 0.0, 4.0), 0.2, "AC_PIT_0"), ((5.0, 0.0, 6.0), 0.2, "AC_PIT_1")]
        hl = [((7.0, 0.0, 8.0), 0.3, "AC_HOTLAP_START_0")]
        wps = [(0.0, 0.0, float(i * 5), 6.0) for i in range(20)]

        # 1. Explicit AC_START wins when present.
        got, src = make_aiw.fallback_grid_starts(st, pits=pt, hotlaps=hl, wps=wps)
        self.assertIsNone(src)
        self.assertEqual(got, st)

        # 2. Missing AC_START falls back to AC_PIT (e.g. touge/drift tracks).
        got, src = make_aiw.fallback_grid_starts([], pits=pt, hotlaps=hl, wps=wps)
        self.assertEqual(src, "AC_PIT")
        self.assertEqual(got, pt)

        # 3. Missing AC_START and AC_PIT falls back to AC_HOTLAP_START.
        got, src = make_aiw.fallback_grid_starts([], pits=[], hotlaps=hl, wps=wps)
        self.assertEqual(src, "AC_HOTLAP_START")
        self.assertEqual(got, hl)

        # 4. Missing all markers synthesizes grid spots along waypoints.
        got, src = make_aiw.fallback_grid_starts([], pits=[], hotlaps=[], wps=wps)
        self.assertEqual(src, "waypoints")
        self.assertEqual(len(got), 8)
        self.assertEqual(got[0][0], (0.0, 0.0, 0.0))

        # 5. collect() captures AC_HOTLAP_START when hotlaps list is provided.
        ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10.0, 2.0, 30.0, 1]
        node_pit = types.SimpleNamespace(type=1, name="AC_PIT_0", matrix=ident, parent=None, vertex_count=0)
        node_hl = types.SimpleNamespace(type=1, name="AC_HOTLAP_START_0", matrix=ident, parent=None, vertex_count=0)
        fake_kn5 = types.SimpleNamespace(walk=lambda: [node_pit, node_hl])
        collected_hl = []
        s_out, p_out, _r, _s = make_aiw.collect(fake_kn5, hotlaps=collected_hl)
        self.assertEqual(s_out, [])
        self.assertEqual(len(p_out), 1)
        self.assertEqual(len(collected_hl), 1)
        self.assertEqual(collected_hl[0][2], "AC_HOTLAP_START_0")

    def test_node_is_renderable_honors_active_flag_and_ancestors(self):
        import convert_track
        import kn5

        placement = kn5.Node()
        placement.name = "__placement__"
        self.assertEqual(placement.active, 1)

        root = kn5.Node()
        root.name = "root"
        root.parent = placement

        road_vis = kn5.Node()
        road_vis.name = "polySurface10_SUB0"
        road_vis.visible = 1
        road_vis.renderable = 1
        road_vis.active = 1
        road_vis.parent = root
        self.assertTrue(convert_track.node_is_renderable(road_vis))

        # Invisible AC physics meshes (1ROAD/1WALL) often use active=0 with visible=1, renderable=1.
        phys_road = kn5.Node()
        phys_road.name = "1ROAD"
        phys_road.visible = 1
        phys_road.renderable = 1
        phys_road.active = 0
        phys_road.parent = root
        self.assertFalse(convert_track.node_is_renderable(phys_road))

        # Inactive ancestor hides child meshes.
        hidden_group = kn5.Node()
        hidden_group.name = "hidden_colliders"
        hidden_group.active = 0
        hidden_group.parent = root
        child = kn5.Node()
        child.name = "1WALL"
        child.visible = 1
        child.renderable = 1
        child.active = 1
        child.parent = hidden_group
        self.assertFalse(convert_track.node_is_renderable(child))

        # AC_* marker nodes and visible=0 / renderable=0 remain non-renderable.
        marker = kn5.Node()
        marker.name = "AC_PIT_0"
        marker.visible = 1
        marker.renderable = 1
        marker.active = 1
        marker.parent = root
        self.assertFalse(convert_track.node_is_renderable(marker))

    def test_make_aiw_select_pit_cluster_picks_single_area_and_caps_pitspots(self):
        import math
        import make_aiw

        # Two separate highway parking lots 1.5 km apart: 70 stalls + 20 stalls.
        boxes, lane = [], []
        for i in range(70):
            x = float(i * 6)
            boxes.append((x, 0.0, 0.0, 0.0))
            lane.append((x, 0.0, 7.0, 0.0))
        for i in range(20):
            x = 1500.0 + float(i * 6)
            boxes.append((x, 0.0, 500.0, 0.0))
            lane.append((x, 0.0, 507.0, 0.0))

        sel_b, sel_l, n_clusters = make_aiw.select_pit_cluster(boxes, lane)
        self.assertEqual(n_clusters, 2)
        self.assertEqual(len(sel_b), make_aiw.MAX_PIT_SPOTS)
        self.assertEqual(len(sel_l), make_aiw.MAX_PIT_SPOTS)
        # Every stall must come from the largest cluster (x < 500) with smooth steps.
        self.assertTrue(all(p[0] < 500.0 for p in sel_l))
        max_step = max(
            math.hypot(sel_l[i + 1][0] - sel_l[i][0], sel_l[i + 1][2] - sel_l[i][2])
            for i in range(len(sel_l) - 1)
        )
        self.assertLessEqual(max_step, 10.0)

        # Vertically stacked decks at the same XZ stay in separate clusters.
        deck_b = [(float(i * 6), 0.0, 0.0, 0.0) for i in range(6)] + [
            (float(i * 6), 12.0, 0.0, 0.0) for i in range(4)
        ]
        deck_l = [(float(i * 6), 0.0, 7.0, 0.0) for i in range(6)] + [
            (float(i * 6), 12.0, 7.0, 0.0) for i in range(4)
        ]
        sb, sl, nc = make_aiw.select_pit_cluster(deck_b, deck_l)
        self.assertEqual(nc, 2)
        self.assertEqual(len(sl), 6)
        self.assertTrue(all(p[1] == 0.0 for p in sl))

    def test_csp_shader_replacements_enable_tree_alpha_test_and_blend(self):
        import convert_track
        import kn5

        with tempfile.TemporaryDirectory() as root:
            ext_dir = os.path.join(root, "extension")
            os.makedirs(ext_dir)
            with open(os.path.join(ext_dir, "ext_config.ini"), "w", encoding="utf-8") as f:
                f.write(
                    "[SHADER_REPLACEMENT_...]\n"
                    "MATERIALS = ?TREE?, ?UGLY?\n"
                    "SHADER = ksTree\n"
                    "CAST_SHADOWS = 0\n\n"
                    "[SHADER_REPLACEMENT_...]\n"
                    "MATERIALS = ?TRANSPARENT?\n"
                    "BLEND_MODE = ALPHA_BLEND\n"
                    "IS_TRANSPARENT = 1\n\n"
                    "[SHADER_REPLACEMENT_...]\n"
                    "MATERIALS = ?ALPHA_?\n"
                    "BLEND_MODE = ALPHA_TEST\n"
                    "PROP_... = ksAlphaRef, 0.35\n\n"
                    "[SHADER_REPLACEMENT_...]\n"
                    "MATERIALS = NIGHT_ONLY\n"
                    "BLEND_MODE = ALPHA_BLEND\n"
                    "CONDITION = SUN_SMOOTH\n\n"
                    "[MESH_ADJUSTMENT_0]\n"
                    "MESHES = hidden_box, material:INVIS_MAT\n"
                    "IS_RENDERABLE = 0\n"
                )

            rules = convert_track.csp_shader_replacements(root, os.path.join(root, "no_ac"))
            self.assertEqual(len(rules), 3)

            def _mat(name):
                m = kn5.Material()
                m.name = name
                m.shader = "ksPerPixel"
                m.blend = 0
                m.alpha_tested = 0
                m.depth_mode = 0
                m.props = {"ksAlphaRef": 0.0}
                m.textures = {"txDiffuse": "tex.dds"}
                return m

            # 1. Tree material -> ksTree implies alpha_tested=1, ksAlphaRef=0.5, cast_shadows=False.
            m_tree = _mat("TREE_16_0_33_172")
            eff, cs, changed = convert_track.apply_csp_shader_replacements(m_tree, "T172", True, rules)
            self.assertTrue(changed)
            self.assertEqual(eff.shader, "ksTree")
            self.assertEqual(eff.alpha_tested, 1)
            self.assertEqual(eff.blend, 0)
            self.assertAlmostEqual(eff.props["ksAlphaRef"], 0.5)
            self.assertFalse(cs)
            self.assertEqual(m_tree.alpha_tested, 0)  # original not mutated

            # 2. TRANSPARENT -> blend=1.
            m_tr = _mat("TRANSPARENT_16_0_32_215")
            eff2, _, changed2 = convert_track.apply_csp_shader_replacements(m_tr, "win", True, rules)
            self.assertTrue(changed2)
            self.assertEqual(eff2.blend, 1)
            self.assertEqual(eff2.alpha_tested, 0)

            # 3. ALPHA_ -> alpha_tested=1 with explicit PROP ksAlphaRef=0.35.
            m_al = _mat("ALPHA_ROADLINE")
            eff3, _, changed3 = convert_track.apply_csp_shader_replacements(m_al, "lines", True, rules)
            self.assertTrue(changed3)
            self.assertEqual(eff3.alpha_tested, 1)
            self.assertAlmostEqual(eff3.props["ksAlphaRef"], 0.35)

            # 4. Conditional rule ignored.
            m_ni = _mat("NIGHT_ONLY")
            eff4, _, changed4 = convert_track.apply_csp_shader_replacements(m_ni, "night", True, rules)
            self.assertFalse(changed4)
            self.assertEqual(eff4.blend, 0)

            # 5. material: prefix inside [MESH_ADJUSTMENT] MESHES= is honored.
            hm_rx, hmat_rx = convert_track.csp_hidden_meshes(root, os.path.join(root, "no_ac"))
            self.assertTrue(any(r.match("hidden_box") for r in hm_rx))
            self.assertTrue(any(r.match("INVIS_MAT") for r in hmat_rx))

    def test_csp_animated_move_along_nodes_hides_staged_actors_only(self):
        import convert_track
        import kn5

        with tempfile.TemporaryDirectory() as root:
            ext_dir = os.path.join(root, "extension")
            os.makedirs(ext_dir)
            with open(os.path.join(ext_dir, "ext_config.ini"), "w", encoding="utf-8") as f:
                f.write(
                    "[ANIMATED_...]\n"
                    "NODE = KURESEN_TRAIN_0 ; lead car\n"
                    "MOVE_ALONG = INVISIBLE_LONG_TRAIN_PATH0\n"
                    "NODES_FOLLOWING = KURESEN_TRAIN_1, KURESEN_TRAIN_2\n\n"
                    "[ANIMATED_...]\n"
                    "NODE = WINDMILL_BLADES\n"
                    "SPIN = 0, 0, 1\n\n"
                    "[ANIMATED_...]\n"
                    "ACTIVE = 0\n"
                    "NODE = DISABLED_TRAIN\n"
                    "MOVE_ALONG = SOME_PATH\n"
                )

            rxs = convert_track.csp_animated_move_along_nodes(root, os.path.join(root, "no_ac"))
            self.assertEqual(len(rxs), 3)

            parent = kn5.Node()
            parent.name = "KURESEN_TRAIN_1"
            child_mesh = kn5.Node()
            child_mesh.name = "carriage_body_SUB0"
            child_mesh.parent = parent
            self.assertTrue(convert_track._node_or_ancestor_matches(child_mesh, rxs))

            lead = kn5.Node()
            lead.name = "KURESEN_TRAIN_0"
            self.assertTrue(convert_track._node_or_ancestor_matches(lead, rxs))

            # Path mesh, in-place animated nodes (no MOVE_ALONG), and disabled blocks stay visible.
            for keep_name in ("INVISIBLE_LONG_TRAIN_PATH0", "WINDMILL_BLADES", "DISABLED_TRAIN", "TOLLBOOTH_LEFT"):
                nd = kn5.Node()
                nd.name = keep_name
                self.assertFalse(convert_track._node_or_ancestor_matches(nd, rxs), keep_name)

    def test_fix_coincident_triangles_flips_backface_clone_and_drops_same_mat_dups(self):
        import numpy as np
        import convert_track
        import kn5

        def _make_node(name, verts, faces):
            nd = kn5.Node()
            nd.type = 2
            nd.name = name
            nd.active = 1
            nd.renderable = 1
            nd.verts = [tuple(v) for v in verts]
            nd.indices = [vi for f in faces for vi in f]
            nd.index_count = len(nd.indices)
            nd.uvs = [(0.0, 0.0)] * len(verts)
            nd.normals = [(0.0, 0.0, -1.0)] * len(verts)
            return nd

        # Two sign boards along +Z straight: driving direction is (0, 0, +1),
        # so oncoming-facing normals point toward (0, 0, -1).
        # Board 0 (z=10): properly flipped in clone; Board 1 (z=20): accidentally unflipped.
        v_front = [
            (0.0, 0.0, 10.0), (1.0, 0.0, 10.0), (1.0, 1.0, 10.0), (0.0, 1.0, 10.0),
            (0.0, 0.0, 20.0), (1.0, 0.0, 20.0), (1.0, 1.0, 20.0), (0.0, 1.0, 20.0),
        ]
        # cross((1,0,0), (1,1,0)) = (0,0,+1); reverse to get normal (0,0,-1) facing oncoming car
        f_front = [(0, 2, 1), (0, 3, 2), (4, 6, 5), (4, 7, 6)]
        # Clone has board 0 flipped (0,1,2),(0,2,3) -> (0,0,+1), board 1 unflipped (4,6,5),(4,7,6) -> (0,0,-1)
        f_back = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6)]

        # Same-material duplicate quad at z=30 (non-physical copy over physical surface)
        v_dup = [(0.0, 0.0, 30.0), (2.0, 0.0, 30.0), (2.0, 0.0, 32.0), (0.0, 0.0, 32.0)]
        f_dup = [(0, 1, 2), (0, 2, 3)]

        # Different-material non-clone road overlay at z=40 (opp=0, not a clone -> untouched)
        v_ov = [(0.0, 0.0, 40.0), (2.0, 0.0, 40.0), (2.0, 0.0, 42.0), (0.0, 0.0, 42.0)]
        f_ov = [(0, 1, 2), (0, 2, 3)]

        nodes = [
            _make_node("obj6347", v_front, f_front),
            _make_node("obj6347.001", v_front, f_back),
            _make_node("1ROAD_MAIN", v_dup, f_dup),
            _make_node("road_dup", v_dup, f_dup),
            _make_node("VISROAD_007", v_ov, f_ov),
            _make_node("VISROAD_sector2", v_ov, f_ov),
        ]
        rows = [
            {"id": "0:0", "mesh": "obj6347", "material_key": "MAT_100", "physical": False, "render": True, "tris": 4},
            {"id": "0:1", "mesh": "obj6347.001", "material_key": "MAT_FOST", "physical": False, "render": True, "tris": 4},
            {"id": "0:2", "mesh": "1ROAD_MAIN", "material_key": "ASPHALT", "physical": True, "render": True, "tris": 2},
            {"id": "0:3", "mesh": "road_dup", "material_key": "ASPHALT", "physical": False, "render": True, "tris": 2},
            {"id": "0:4", "mesh": "VISROAD_007", "material_key": "ROAD4L", "physical": False, "render": True, "tris": 2},
            {"id": "0:5", "mesh": "VISROAD_sector2", "material_key": "ROADSECTOR2", "physical": False, "render": True, "tris": 2},
        ]
        world_tris = {
            rows[i]["id"]: convert_track.extract_world_triangles(nodes[i])
            for i in range(len(nodes))
        }
        line_pts = [(0.0, 0.0, float(z)) for z in range(0, 60, 5)]

        flipped, dropped = convert_track.fix_coincident_triangles(rows, world_tris, line_pts=line_pts)
        self.assertEqual(flipped, 2)
        self.assertEqual(dropped, 2)
        self.assertNotIn("flip_faces", rows[0])
        self.assertEqual(rows[1].get("flip_faces"), [2, 3])
        self.assertNotIn("drop_faces", rows[2])  # physical mesh untouched
        self.assertEqual(rows[3].get("drop_faces"), [0, 1])
        self.assertFalse(rows[3]["render"])  # all faces dropped -> hidden
        self.assertNotIn("flip_faces", rows[4])
        self.assertNotIn("flip_faces", rows[5])

        # apply_face_repairs lives in mesh_coarsen (bundled into dist/tools/blender_scripts)
        import mesh_coarsen
        verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
        uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        faces = [(0, 1, 2), (0, 2, 3)]
        norms = [(0.0, 0.0, 1.0)] * 4
        ov, ou, of, on = mesh_coarsen.apply_face_repairs(
            verts, uvs, faces, norms, flip_faces=[1])
        self.assertEqual(of[0], (0, 1, 2))
        # Face 1 flipped; shared vertices 0 and 2 cloned so face 0 keeps +Z normal
        self.assertEqual(len(of), 2)
        self.assertGreater(len(ov), 4)
        for vi in of[0]:
            self.assertEqual(on[vi], (0.0, 0.0, 1.0))
        for vi in of[1]:
            self.assertEqual(on[vi], (0.0, 0.0, -1.0))
        # Verify geometric normal of flipped face 1 points -Z
        p0, p1, p2 = np.asarray(ov[of[1][0]]), np.asarray(ov[of[1][1]]), np.asarray(ov[of[1][2]])
        self.assertLess(float(np.cross(p1 - p0, p2 - p0)[2]), 0.0)

    def test_csp_shader_replacement_resources_props_and_multilayer_revert(self):
        import convert_track
        import kn5

        with tempfile.TemporaryDirectory() as root:
            track_dir = os.path.join(root, "melbourne_1998")
            ext_dir = os.path.join(track_dir, "extension")
            os.makedirs(ext_dir)
            ext_dds = os.path.join(ext_dir, "extra_mask.dds")
            with open(ext_dds, "wb") as f:
                f.write(b"DDS ")

            cfg = os.path.join(ext_dir, "ext_config.ini")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(
                    "[SHADER_REPLACEMENT_1]\n"
                    "MESHES = VISROAD?, VISPIT?, VISTARMAC?\n"
                    "SHADER = ksMultilayer_fresnel_nm\n"
                    "PROP_0 = ksAmbient, 0.25\n"
                    "PROP_1 = ksDiffuse, 0.15\n"
                    "PROP_2 = ksSpecular, 1\n"
                    "PROP_3 = ksSpecularEXP, 15\n"
                    "PROP_4 = multR, 0.4\n"
                    "PROP_5 = multB, 1\n"
                    "PROP_6 = magicMult, 1\n"
                    "PROP_7 = fresnelEXP, 2\n"
                    "PROP_8 = fresnelMaxLevel, 2\n"
                    "PROP_9 = tarmacSpecularMultiplier, 0.5\n"
                    "PROP_10 = detailNMMult, 30, 30\n"
                    "RESOURCE_0 = txMask\n"
                    "RESOURCE_TEXTURE_0 = ASPH-MASK5.DDS\n"
                    "RESOURCE_1 = txDetailR\n"
                    "RESOURCE_TEXTURE_1 = tarmac-detail3b.dds\n"
                    "RESOURCE_2 = txDetailNM\n"
                    "RESOURCE_TEXTURE_2 = tarmac-detail3_NM.dds\n"
                    "RESOURCE_3 = txDetailA\n"
                    "RESOURCE_TEXTURE_3 = nonexistent.dds\n"
                    "\n"
                    "[SHADER_REPLACEMENT_2]\n"
                    "MATERIALS = MATERIA375_1\n"
                    "SHADER = ksPerPixelAT\n"
                    "BLEND_MODE = ALPHA_TEST\n"
                    "\n"
                    "[SHADER_REPLACEMENT_3]\n"
                    "MATERIALS = EXT_ROAD\n"
                    "SHADER = ksMultilayer_fresnel_nm\n"
                    "RESOURCE_0 = txMask\n"
                    "RESOURCE_FILE_0 = extra_mask.dds\n"
                )

            rules = convert_track.csp_shader_replacements(track_dir, root)
            self.assertEqual(len(rules), 3)

            known = {
                "road.dds": "road.dds",
                "asph-mask5.dds": "asph-mask5.dds",
                "tarmac-detail3b.dds": "tarmac-detail3b.dds",
                "tarmac-detail3_nm.dds": "tarmac-detail3_NM.dds",
            }
            extra_files = {}

            def _mat(name, shader="ksPerPixel", props=None, textures=None):
                m = kn5.Material()
                m.name = name
                m.shader = shader
                m.blend = 0
                m.alpha_tested = 0
                m.depth_mode = 0
                m.props = dict(props or {})
                m.textures = dict(textures or {})
                return m

            # Plain ksPerPixel road mesh gets upgraded to ksMultilayer_fresnel_nm
            road = _mat(
                "ROAD271",
                props={"ksAmbient": 0.4, "ksDiffuse": 0.5, "ksSpecular": 0.1},
                textures={"txDiffuse": "road.dds"},
            )

            eff_road, _, changed = convert_track.apply_csp_shader_replacements(
                road, "VISROAD_001", True, rules,
                known_textures=known, extra_files=extra_files,
            )
            self.assertTrue(changed)
            self.assertEqual(eff_road.shader, "ksMultilayer_fresnel_nm")
            # Case-insensitive KN5 texture binding; missing texture skipped
            self.assertEqual(eff_road.textures["txMask"], "asph-mask5.dds")
            self.assertEqual(eff_road.textures["txDetailR"], "tarmac-detail3b.dds")
            self.assertEqual(eff_road.textures["txDetailNM"], "tarmac-detail3_NM.dds")
            self.assertNotIn("txDetailA", eff_road.textures)
            # ksAmbient / ksDiffuse preserved from KN5; specular & multilayer applied
            self.assertAlmostEqual(eff_road.props["ksAmbient"], 0.4)
            self.assertAlmostEqual(eff_road.props["ksDiffuse"], 0.5)
            self.assertAlmostEqual(eff_road.props["ksSpecular"], 1.0)
            self.assertAlmostEqual(eff_road.props["ksSpecularEXP"], 15.0)
            self.assertAlmostEqual(eff_road.props["multR"], 0.4)
            self.assertAlmostEqual(eff_road.props["fresnelMaxLevel"], 2.0)
            # Original material untouched
            self.assertEqual(road.shader, "ksPerPixel")
            self.assertEqual(road.textures, {"txDiffuse": "road.dds"})

            # Later ksPerPixelAT rule clears earlier CSP-injected multilayer slots
            pit_sign = _mat("MATERIA375_1", textures={"txDiffuse": "road.dds"})
            eff_sign, _, changed_sign = convert_track.apply_csp_shader_replacements(
                pit_sign, "VISPIT_003.001", True, rules,
                known_textures=known, extra_files=extra_files,
            )
            self.assertTrue(changed_sign)
            self.assertEqual(eff_sign.shader, "ksPerPixelAT")
            self.assertEqual(eff_sign.alpha_tested, 1)
            self.assertEqual(eff_sign.textures, {"txDiffuse": "road.dds"})

            # RESOURCE_FILE_0 resolves disk file and registers it in extra_files
            ext_mat = _mat("EXT_ROAD", textures={"txDiffuse": "road.dds"})
            eff_ext, _, changed_ext = convert_track.apply_csp_shader_replacements(
                ext_mat, "ROAD_EXT", True, rules,
                known_textures=known, extra_files=extra_files,
            )
            self.assertTrue(changed_ext)
            self.assertEqual(eff_ext.textures["txMask"], "extra_mask.dds")
            self.assertEqual(extra_files.get("extra_mask.dds"), ext_dds)

    def test_expand_under_rubber_family_unifies_sibling_road_materials(self):
        import convert_track

        road_tex = {
            "txDiffuse": "road.dds",
            "txMask": "asph-mask5.dds",
            "txDetailR": "tarmac-detail3b.dds",
            "txDetailNM": "tarmac-detail3_NM.dds",
        }
        grass_tex = {
            "txDiffuse": "grass.dds",
            "txMask": "grass-mask.dds",
            "txDetailR": "grass-detail.dds",
            "txDetailNM": "grass_NM.dds",
        }
        rows = [
            {"id": "0:0", "ac_material": "ROAD271", "material_key": "ROAD271",
             "render": True, "decal": False, "needs_blend": False,
             "track_surface": True, "upward": 1.0, "textures": road_tex},
            {"id": "0:1", "ac_material": "ROADGRD", "material_key": "ROADGRD",
             "render": True, "decal": False, "needs_blend": False,
             "track_surface": True, "upward": 1.0, "textures": road_tex},
            {"id": "0:2", "ac_material": "ROADLARG", "material_key": "ROADLARG",
             "render": True, "decal": False, "needs_blend": False,
             "track_surface": False, "upward": 1.0, "textures": road_tex},
            {"id": "0:3", "ac_material": "FAR_APRON", "material_key": "FAR_APRON",
             "render": True, "decal": False, "needs_blend": False,
             "track_surface": False, "upward": 1.0, "textures": road_tex},
            {"id": "0:4", "ac_material": "GRASS", "material_key": "GRASS",
             "render": True, "decal": False, "needs_blend": False,
             "track_surface": True, "upward": 1.0, "textures": grass_tex},
            {"id": "0:5", "ac_material": "ROAD_DECAL", "material_key": "ROAD_DECAL",
             "render": True, "decal": True, "needs_blend": False,
             "track_surface": True, "upward": 1.0, "textures": road_tex},
        ]
        line_pts = [(0.0, 0.0, float(z)) for z in range(0, 100, 5)]
        world_pts = {
            "0:0": [(0.0, 0.0, 10.0), (0.0, 0.0, 50.0)],
            "0:1": [(0.0, 0.0, 20.0)],
            "0:2": [(2.0, 0.0, 30.0)],      # short start/finish strip on lap
            "0:3": [(200.0, 0.0, 30.0)],    # far away from lap
            "0:4": [(5.0, 0.0, 30.0)],
            "0:5": [(0.0, 0.0, 30.0)],
        }
        expanded = convert_track.expand_under_rubber_family(
            rows, {"ROAD271"}, world_pts, line_pts
        )
        self.assertEqual(expanded, {"ROAD271", "ROADGRD", "ROADLARG"})

    def test_subdivide_large_physical_triangles_prevents_hat_holes(self):
        import numpy as np
        import mesh_coarsen

        # Classification: drivable/off-road physical meshes yes; barriers/timing/visual no
        self.assertTrue(mesh_coarsen.is_hat_physical_row(
            {"mesh": "1GRASS_008", "physical": True, "surface": "GRASS", "rf2_material": "gras_01"}))
        self.assertTrue(mesh_coarsen.is_hat_physical_row(
            {"mesh": "1SAND_007", "physical": True, "surface": "SAND", "rf2_material": "grvl_01"}))
        self.assertFalse(mesh_coarsen.is_hat_physical_row(
            {"mesh": "1WALL_003", "physical": True, "surface": "WALL", "rf2_material": "cwal_01"}))
        self.assertFalse(mesh_coarsen.is_hat_physical_row(
            {"mesh": "BARRIER_01", "physical": True, "surface": None, "rf2_material": "twall_01"}))
        self.assertFalse(mesh_coarsen.is_hat_physical_row(
            {"mesh": "VISROAD_001", "physical": False, "surface": None, "rf2_material": "ROAD271"}))
        self.assertFalse(mesh_coarsen.is_hat_physical_row(
            {"mesh": "xsector1", "physical": True, "timing": True, "rf2_material": "road_timing"}))

        def _check_subdivided(verts, uvs, faces, norms, expected_area, lin=None):
            ov, ou, of, on = mesh_coarsen.subdivide_large_triangles(
                verts, uvs, faces, norms, linear_matrix=lin)
            self.assertGreater(len(of), len(faces))
            tot_area = 0.0
            for a, b, c in of:
                pa, pb, pc = np.asarray(ov[a]), np.asarray(ov[b]), np.asarray(ov[c])
                if lin is not None:
                    M = np.asarray(lin)
                    wa, wb, wc = M @ pa, M @ pb, M @ pc
                else:
                    wa, wb, wc = pa, pb, pc
                for p, q in ((wa, wb), (wb, wc), (wc, wa)):
                    self.assertLessEqual(float(np.linalg.norm(q - p)), mesh_coarsen.MAX_HAT_TRI_EDGE + 1e-6)
                cr = np.cross(wb - wa, wc - wa)
                # Winding preserved (+Y upward)
                self.assertGreater(float(cr[1]), 0.0)
                tot_area += 0.5 * float(np.linalg.norm(cr))
            self.assertAlmostEqual(tot_area, expected_area, places=3)
            # Normals remain unit +Y
            for n in on:
                self.assertAlmostEqual(n[1], 1.0, places=5)
            return ov, ou, of, on

        # 1. Turn-1-style 70m x 35m grass quad (two tris sharing 78m diagonal)
        verts_q = [(0.0, 0.0, 0.0), (0.0, 0.0, 35.0), (70.0, 0.0, 35.0), (70.0, 0.0, 0.0)]
        uvs_q = [(0.0, 0.0), (0.0, 1.0), (2.0, 1.0), (2.0, 0.0)]
        faces_q = [(0, 1, 2), (0, 2, 3)]
        norms_q = [(0.0, 1.0, 0.0)] * 4
        ov, ou, of, _ = _check_subdivided(verts_q, uvs_q, faces_q, norms_q, 70.0 * 35.0)
        # UVs linearly match world position (u = x / 35, v = z / 35)
        for p, uv in zip(ov, ou):
            self.assertAlmostEqual(uv[0], p[0] / 35.0, places=5)
            self.assertAlmostEqual(uv[1], p[2] / 35.0, places=5)

        # 2. Turn-1-style 65m x 4m gravel strip (1SAND_007)
        verts_s = [(0.0, 0.0, 0.0), (0.0, 0.0, 4.0), (65.0, 0.0, 4.0), (65.0, 0.0, 0.0)]
        uvs_s = [(0.0, 0.0)] * 4
        _check_subdivided(verts_s, uvs_s, [(0, 1, 2), (0, 2, 3)], [(0.0, 1.0, 0.0)] * 4, 65.0 * 4.0)

        # 3. Large 198m x 78m infield grass triangle (needs multiple passes)
        verts_big = [(0.0, 0.0, 0.0), (0.0, 0.0, 78.0), (198.0, 0.0, 0.0)]
        _check_subdivided(verts_big, [(0.0, 0.0)] * 3, [(0, 1, 2)], [(0.0, 1.0, 0.0)] * 3, 0.5 * 198.0 * 78.0)

        # 4. World-space scaling via linear_matrix (25m local * 2 = 50m world -> split)
        verts_sc = [(0.0, 0.0, 0.0), (0.0, 0.0, 10.0), (25.0, 0.0, 0.0)]
        lin2 = ((2.0, 0.0, 0.0), (0.0, 2.0, 0.0), (0.0, 0.0, 2.0))
        _check_subdivided(verts_sc, [(0.0, 0.0)] * 3, [(0, 1, 2)], [(0.0, 1.0, 0.0)] * 3, 0.5 * 50.0 * 20.0, lin=lin2)

        # 5. Corrupted hairline sliver (200m x 0.1m) is NOT subdivided (left for HAT sliver guard)
        verts_sliv = [(0.0, 0.0, 0.0), (0.0, 0.0, 0.1), (200.0, 0.0, 0.0)]
        _, _, of_sliv, _ = mesh_coarsen.subdivide_large_triangles(
            verts_sliv, [(0.0, 0.0)] * 3, [(0, 1, 2)], [(0.0, 1.0, 0.0)] * 3)
        self.assertEqual(len(of_sliv), 1)

        # 6. Giant 1200m distant background triangle (>500m) is NOT subdivided
        verts_far = [(0.0, 0.0, 0.0), (0.0, 0.0, 600.0), (1200.0, 0.0, 0.0)]
        _, _, of_far, _ = mesh_coarsen.subdivide_large_triangles(
            verts_far, [(0.0, 0.0)] * 3, [(0, 1, 2)], [(0.0, 1.0, 0.0)] * 3)
        self.assertEqual(len(of_far), 1)

    def test_make_aiw_ac_pits_dedup_team_garages_and_parallel_vs_point_to_point(self):
        import math
        import make_aiw

        self.assertFalse(make_aiw.GARAGES_AT_GRID)

        # 1. Deduplicate identical node names / coincident markers (Targa Tas S01 pattern)
        dups = [
            ((0.0, 0.0, 0.0), 0.5, "AC_PIT_0"),
            ((0.0, 0.0, 0.0), 0.5, "AC_PIT_0"),
            ((0.1, 0.0, 0.1), 0.5, "AC_PIT_0_mesh"),
            ((0.0, 0.0, 6.0), 0.5, "AC_PIT_1"),
        ]
        deduped = make_aiw.deduplicate_markers(dups)
        self.assertEqual(len(deduped), 2)
        self.assertEqual([n for _, _, n in deduped], ["AC_PIT_0", "AC_PIT_1"])

        # 2. Team garage interleaving: zero overlaps for BOTH 2-car teams and 1-car teams
        boxes = [(0.0, 0.0, float(i * 7), 0.0) for i in range(10)]
        teams = make_aiw.assign_pit_team_garages(boxes, boxes)
        self.assertEqual(len(teams), 10)
        # First 5 teams (2-car series -> 10 cars using GarPos 0 & 1) cover all 10 unique stalls
        two_car_stalls = {g for _b, gs in teams[:5] for g in gs[:2]}
        self.assertEqual(len(two_car_stalls), 10)
        # All 10 teams (1-car series -> 10 cars using GarPos 0) cover all 10 unique stalls
        one_car_stalls = {gs[0] for _b, gs in teams}
        self.assertEqual(len(one_car_stalls), 10)

        # 3. Parallel pit lane (Melbourne-like): offsets fast lane laterally toward track
        wps = [(20.0, 0.0, float(z), 6.0) for z in range(-40, 120, 6)]

        class _RectGround:
            def __init__(self, x_min, x_max, z_min, z_max):
                self.b = (x_min, x_max, z_min, z_max)

            def on_road(self, x, z):
                return self.b[0] <= x <= self.b[1] and self.b[2] <= z <= self.b[3]

            def height(self, x, z, fallback):
                return fallback

        pits_par = [((0.0, 0.0, float(i * 7)), 0.0, "AC_PIT_%d" % i) for i in range(6)]
        pl_mel = make_aiw.pitlane_from_ac(pits_par, wps, _RectGround(-5.0, 6.0, -20.0, 60.0))
        self.assertIsNotNone(pl_mel)
        self.assertTrue(pl_mel["from_ac"])
        # Garages sit directly at AC_PIT positions (no 6m backward shift)
        self.assertEqual(pl_mel["garages"], pl_mel["boxes"])
        # Fast lane offset +4.5m toward main track (x=20) with lead-in and lead-out points
        self.assertEqual(len(pl_mel["lane"]), 8)
        self.assertAlmostEqual(pl_mel["lane"][1][0], 4.5, places=3)
        self.assertLess(pl_mel["lane"][0][2], pl_mel["boxes"][0][2])
        self.assertGreater(pl_mel["lane"][-1][2], pl_mel["boxes"][-1][2])

        # 4. Narrow point-to-point road (Targa Tas S01-like): stays on-road at 0m lateral offset
        wps_p2p = [(0.0, 0.0, float(z), 4.0) for z in range(-10, 200, 6)]
        pl_p2p = make_aiw.pitlane_from_ac(pits_par, wps_p2p, _RectGround(-2.0, 2.0, -20.0, 200.0))
        self.assertIsNotNone(pl_p2p)
        self.assertEqual(pl_p2p["garages"], pl_p2p["boxes"])
        self.assertAlmostEqual(pl_p2p["lane"][1][0], 0.0, places=3)

        # 5. Angled/perpendicular garages: projects pit lane forward along stall heading (+X)
        pits_ang = [((0.0, 0.0, float(i * 7)), math.pi / 2.0, "AC_PIT_%d" % i) for i in range(6)]
        pl_ang = make_aiw.pitlane_from_ac(pits_ang, wps, _RectGround(-2.0, 12.0, -20.0, 60.0))
        self.assertIsNotNone(pl_ang)
        self.assertAlmostEqual(pl_ang["lane"][1][0], 7.0, places=3)
        self.assertEqual(pl_ang["garages"], pl_ang["boxes"])

    def test_timing_gates_are_vertical_double_sided_and_cover_track_and_pitlane(self):
        import json
        import make_aiw

        with tempfile.TemporaryDirectory() as root:
            # 1. make_aiw.write_sector_polys emits vertical double-sided planes in GTR2 space
            wps = [(100.0, 1.0, float(i * 10), 6.0) for i in range(9)]
            pl = {"lane": [(76.0, 1.0, float(i * 10), 0.0) for i in range(3)]}  # pit lane 24m to -X
            sec_path = os.path.join(root, "sectors.json")
            make_aiw.write_sector_polys(wps, sec_path, pl=pl)
            specs = {s["name"]: s for s in json.load(open(sec_path))}
            self.assertEqual(set(specs), {"xfinish", "xsector1", "xsector2"})
            xf = specs["xfinish"]
            self.assertEqual(len(xf["verts"]), 8)
            self.assertEqual(len(xf["faces"]), 4)
            xs = [v[0] for v in xf["verts"]]
            ys = [v[1] for v in xf["verts"]]
            # Spans vertically from y-3 to y+15 and covers both main straight (x=100) and pit lane (x=76)
            self.assertAlmostEqual(min(ys), -2.0, places=3)
            self.assertAlmostEqual(max(ys), 16.0, places=3)
            self.assertLessEqual(min(xs), 70.0)
            self.assertGreaterEqual(max(xs), 120.0)

            # 2. finalize_track.stage_timing_gates generates exact vertical double-sided GTR2 GMTs
            aiw_lines = ["[Waypoint]"]
            for i, (wx, wy, wz, _) in enumerate(wps):
                sec = min(2, i // 3)
                aiw_lines.extend([
                    "wp_pos=(%.4f,%.4f,%.4f)" % (wx, wy, wz),
                    "wp_perp=(-1.0000,0.0000,0.0000)",
                    "wp_width=(6.000,6.000,4.000,4.000)",
                    "wp_score=(%d,%.3f)" % (sec, i * 10.0),
                    "wp_branchID=(0)",
                ])
            for lx, ly, lz, _ in pl["lane"]:
                aiw_lines.extend([
                    "wp_pos=(%.4f,%.4f,%.4f)" % (lx, ly, lz),
                    "wp_perp=(-1.0000,0.0000,0.0000)",
                    "wp_branchID=(1)",
                ])
            aiw_path = os.path.join(root, "track.AIW")
            with open(aiw_path, "w", encoding="utf-8") as f:
                f.write("\n".join(aiw_lines) + "\n")

            gmts_dir = os.path.join(root, "gmt")
            os.makedirs(gmts_dir)
            written = finalize_track.stage_timing_gates(gmts_dir, aiw_path)
            self.assertEqual(written, 3)

            for gname, expected_z in (("xfinish", 0.0), ("xsector1", 30.0), ("xsector2", 60.0)):
                d = open(os.path.join(gmts_dir, gname + ".gmt"), "rb").read()
                self.assertTrue(gmt_gtr2.is_gtr2_gmt(d))
                # 4 faces (double-sided vertical quad), 4 normals (GTR2 v2.10 header at 0x16C)
                _nm, _mo, nface, foff_r, nnorm, noff_r = struct.unpack_from("<6I", d, 0x16C)
                self.assertEqual((nface, nnorm), (4, 4))
                corners = struct.unpack_from("<24f", d, 0x01C)
                gxs, gys, gzs = corners[0::3], corners[1::3], corners[2::3]
                self.assertAlmostEqual(min(gys), -2.0, places=2)
                self.assertAlmostEqual(max(gys), 16.0, places=2)
                self.assertAlmostEqual(min(gzs), expected_z, places=2)
                self.assertAlmostEqual(max(gzs), expected_z, places=2)
                self.assertLessEqual(min(gxs), 80.0)
                self.assertGreaterEqual(max(gxs), 120.0)
                if gname == "xfinish":
                    # Pit lane at x=76 is well inside xfinish X range
                    self.assertLessEqual(min(gxs), 66.0)
                # Horizontal opposing normals (front +Z and back -Z, ny == 0)
                nzs = [struct.unpack_from("<3f", d, noff_r + 4 + fi * 16)[2] for fi in range(4)]
                nys = [abs(struct.unpack_from("<3f", d, noff_r + 4 + fi * 16)[1]) for fi in range(4)]
                self.assertTrue(all(ny < 1e-4 for ny in nys))
                self.assertTrue(any(nz > 0.9 for nz in nzs) and any(nz < -0.9 for nz in nzs))

    def test_curb_surface_map_and_zero_alpha_groove_filtering(self):
        import convert_track
        import kn5

        # 1. American-spelling CURB maps to rmbl (not road), preventing curb smoothing
        self.assertEqual(convert_track.SURFACE_MAP.get("CURB"), "rmbl")
        self.assertEqual(convert_track.SURFACE_MAP.get("KERB"), "rmbl")

        # 2. load_groove_mins + is_invisible_alpha_material
        with tempfile.TemporaryDirectory() as root:
            data_dir = os.path.join(root, "data")
            os.makedirs(data_dir)
            with open(os.path.join(data_dir, "groove.ini"), "w", encoding="utf-8") as f:
                f.write(
                    "[HEADER]\nGROOVES_NUMBER=3\n\n"
                    "[GROOVE_0]\nNAME=DARKGROOVE\nMIN=0.4\nMAX=1.1\n\n"
                    "[GROOVE_1]\nNAME=GROOVE1\nMIN=0\nMAX=1\n\n"
                    "[GROOVE_2]\nNAME=GROOVE_MIN_ON\nMIN=0.25\nMAX=1\n"
                )
            gmins = convert_track.load_groove_mins(root)
            self.assertAlmostEqual(gmins["darkgroove"], 0.4)
            self.assertAlmostEqual(gmins["groove1"], 0.0)

            def _m(shader, props):
                m = kn5.Material()
                m.shader = shader
                m.props = props
                return m

            # alpha=0 + MIN=0 -> hidden
            self.assertTrue(convert_track.is_invisible_alpha_material(
                _m("ksPerPixelAlpha", {"alpha": 0.0}), "GROOVE1", gmins))
            # alpha=0 + not in groove.ini -> hidden
            self.assertTrue(convert_track.is_invisible_alpha_material(
                _m("ksPerPixelAlpha", {"alpha": 0.0}), "OTHER_ZERO", gmins))
            # alpha=0 + groove.ini MIN=0.25 -> kept visible
            self.assertFalse(convert_track.is_invisible_alpha_material(
                _m("ksPerPixelAlpha", {"alpha": 0.0}), "GROOVE_MIN_ON", gmins))
            # alpha=0.3 -> kept visible
            self.assertFalse(convert_track.is_invisible_alpha_material(
                _m("ksPerPixelAlpha", {"alpha": 0.3}), "DARKGROOVE", gmins))
            # Non-ksPerPixelAlpha shader -> kept visible
            self.assertFalse(convert_track.is_invisible_alpha_material(
                _m("ksPerPixel", {"alpha": 0.0}), "ROAD", gmins))

    def test_road_smooth_skips_steep_curbs_and_visual_overlapping_road_patches(self):
        import numpy as np
        import road_smooth

        def _write_grid_rf2_gmt(path, mat_name, y_fn):
            xs = [float(i) for i in range(6)]
            zs = [float(j) for j in range(6)]
            verts = [(x, float(y_fn(x, z)), z) for z in zs for x in xs]
            tris = []
            for j in range(5):
                for i in range(5):
                    a = j * 6 + i
                    tris.extend((a, a + 1, a + 7, a, a + 7, a + 6))
            vcount = len(verts)
            tcount = len(tris)
            out = bytearray(gmt_gtr2.RF2_HEADER_SIZE)
            struct.pack_into("<I", out, 4, 0x04000020)
            ys = [p[1] for p in verts]
            struct.pack_into("<3f", out, 0x0C8, min(xs), min(ys), min(zs))
            struct.pack_into("<3f", out, 0x0D4, max(xs), max(ys), max(zs))
            out[0x1BC:0x1CC] = gmt_gtr2.RF2_GMT_MAGIC
            moff = len(out)
            mesh = bytearray(gmt_gtr2.RF2_MESH_SIZE)
            struct.pack_into("<10I", mesh, 0, 0x20004011, vcount, 0, tcount, 0, 0, 0, 0, 0, 0)
            out.extend(mesh)
            voff = len(out)
            for x, y, z in verts:
                v = bytearray(gmt_gtr2.RF2_VERTEX_SIZE)
                struct.pack_into("<6fI", v, 0, x, y, z, 0.0, 1.0, 0.0, 0xFFFFFFFF)
                out.extend(v)
            toff = len(out)
            out.extend(struct.pack("<%dH" % tcount, *tris))
            mat_off = len(out)
            out.extend(struct.pack("<I", 1))
            mat = bytearray(gmt_gtr2.RF2_MAT_HEADER_SIZE)
            mat[0:64] = gmt_gtr2._pad_ascii(mat_name, 64)
            out.extend(mat)
            struct.pack_into("<I", out, 0, mat_off - 4)
            struct.pack_into("<12I", out, 0x13C,
                             vcount, voff - 4, tcount, toff - 4,
                             1, moff - 4, 0, 0, 0, 0, 0, 0)
            with open(path, "wb") as f:
                f.write(out)

        def _read_ys(path):
            geom = road_smooth._read_rf2_gmt_geom(path)
            return geom[3][:, 1]

        with tempfile.TemporaryDirectory() as root:
            # Noisy surface (bump of +40mm at (2, 2))
            def noisy(x, z, bias=0.0):
                return bias + (0.04 if (int(x) == 2 and int(z) == 2) else 0.0)

            p_phys = os.path.join(root, "1ROAD.gmt")
            p_vis = os.path.join(root, "vis_road.gmt")
            p_patch = os.path.join(root, "3ROAD.gmt")
            p_steep = os.path.join(root, "2CURB.gmt")
            _write_grid_rf2_gmt(p_phys, "road_1", lambda x, z: noisy(x, z, 0.0))
            _write_grid_rf2_gmt(p_vis, "ASPHALT01", lambda x, z: noisy(x, z, 0.0))
            _write_grid_rf2_gmt(p_patch, "road_ASPHALT04", lambda x, z: noisy(x, z, 0.005))
            _write_grid_rf2_gmt(p_steep, "road_CURB", lambda x, z: noisy(x, z, 0.0))

            y_patch_before = _read_ys(p_patch).copy()
            y_steep_before = _read_ys(p_steep).copy()

            exported = [
                {"id": "0:0", "mesh": "1ROAD", "gmt": "1ROAD.gmt", "physical": True, "render": False},
                {"id": "0:1", "mesh": "vis_road", "gmt": "vis_road.gmt", "physical": False, "render": True},
                {"id": "0:2", "mesh": "3ROAD", "gmt": "3ROAD.gmt", "physical": True, "render": True},
                {"id": "0:3", "mesh": "2CURB", "gmt": "2CURB.gmt", "physical": True, "render": True},
            ]
            mdata = {"meshes": [
                {"id": "0:0", "mesh": "1ROAD", "rf2_material": "road_1", "upward": 1.0},
                {"id": "0:1", "mesh": "vis_road", "rf2_material": "ASPHALT01", "upward": 1.0},
                {"id": "0:2", "mesh": "3ROAD", "rf2_material": "road_ASPHALT04", "upward": 1.0},
                {"id": "0:3", "mesh": "2CURB", "rf2_material": "road_CURB", "upward": 0.2},
            ]}

            st = road_smooth.smooth_staged_road_gmts(root, exported, mdata=mdata, sigma=2.0)
            # Only invisible 1ROAD smoothed; 3ROAD skipped (overlaps unsmoothed vis_road); 2CURB skipped (upward<0.5)
            self.assertEqual(st["meshes"], 1)
            self.assertLess(float(_read_ys(p_phys).max()), 0.035)
            self.assertTrue(np.allclose(_read_ys(p_patch), y_patch_before))
            self.assertTrue(np.allclose(_read_ys(p_steep), y_steep_before))

    def test_ksperpixel_alpha_scale_and_stacked_overlay_helpers(self):
        import bake_layers
        import convert_track
        import mesh_coarsen

        # ksPerPixelAlpha scalar extraction and CARRIED_PROPS carry-through
        self.assertIn("alpha", convert_track.CARRIED_PROPS)
        self.assertAlmostEqual(
            bake_layers.ksperpixel_alpha_scale({
                "render": True, "shader": "ksPerPixelAlpha",
                "props": {"alpha": 0.3},
            }),
            0.3,
        )
        self.assertIsNone(bake_layers.ksperpixel_alpha_scale({
            "render": True, "shader": "ksPerPixelAlpha",
            "props": {"alpha": 1.0},
        }))
        self.assertIsNone(bake_layers.ksperpixel_alpha_scale({
            "render": True, "shader": "ksPerPixelAlpha",
            "props": {"alpha": 0.0},
        }))
        self.assertIsNone(bake_layers.ksperpixel_alpha_scale({
            "render": True, "shader": "ksPerPixel",
            "props": {"alpha": 0.5},
        }))

        # Flat blended overlay qualification
        groove = {
            "mesh": "DARKGROOVE", "ac_material": "DARK_GROOVES",
            "rf2_material": "DARK_GROOVES", "render": True, "physical": False,
            "backdrop": False, "needs_blend": True, "alpha_test": False,
            "upward": 1.0, "lod_in": 0.0, "lod_out": 0.0,
        }
        skid = dict(groove, mesh="SKIDS_SUB1", ac_material="SKIDS05", rf2_material="SKIDS05")
        crack = dict(groove, mesh="pPlane6216", ac_material="CRACK01", rf2_material="CRACK01")
        moss = dict(groove, mesh="pPlane6224_SUB4", ac_material="MOSS02",
                    rf2_material="MOSS02", needs_blend=False, alpha_test=True)
        glass_wall = dict(groove, mesh="WINDOW", upward=0.0)
        lod_decal = dict(groove, mesh="LOD_SKID", lod_out=500.0)
        phys_road = dict(groove, mesh="1ROAD", physical=True)
        river = dict(groove, mesh="WATER_01", ac_material="RIVERWATER", rf2_material="RIVERWATER")

        self.assertTrue(mesh_coarsen.is_flat_blended_overlay(groove))
        self.assertTrue(mesh_coarsen.is_flat_blended_overlay(skid))
        self.assertTrue(mesh_coarsen.is_flat_blended_overlay(moss, gradients={"MOSS02"}))
        self.assertFalse(mesh_coarsen.is_flat_blended_overlay(moss, cutout={"MOSS02"}))
        self.assertFalse(mesh_coarsen.is_flat_blended_overlay(glass_wall))
        self.assertFalse(mesh_coarsen.is_flat_blended_overlay(lod_decal))
        self.assertFalse(mesh_coarsen.is_flat_blended_overlay(phys_road))
        self.assertFalse(mesh_coarsen.is_flat_blended_overlay(river))

        # Bottom-to-top priority: groove < crack < skid < moss/leaves
        self.assertLess(
            mesh_coarsen.overlay_layer_priority(groove),
            mesh_coarsen.overlay_layer_priority(crack),
        )
        self.assertLess(
            mesh_coarsen.overlay_layer_priority(crack),
            mesh_coarsen.overlay_layer_priority(skid),
        )
        self.assertLess(
            mesh_coarsen.overlay_layer_priority(skid),
            mesh_coarsen.overlay_layer_priority(moss),
        )

        # Spatial bucketing + recursive spatial bisection keeps stacked layers together
        verts = [(10.0, 10.0, 0.0), (20.0, 10.0, 0.0), (20.0, 20.0, 0.0),
                 (300.0, 10.0, 0.0), (310.0, 10.0, 0.0), (310.0, 20.0, 0.0)]
        uvs = [(0.0, 0.0)] * 6
        faces = [(0, 1, 2), (3, 4, 5)]
        norms = [(0.0, 0.0, 1.0)] * 6
        tiles = mesh_coarsen.bucket_overlay_layer(verts, uvs, faces, norms, tile_size=250.0)
        self.assertEqual(sorted(tiles.keys()), [(0, 0), (1, 0)])

        # Bisection when combined tris > max_tris keeps both layers in each sub-tile
        l0 = (verts, uvs, faces, norms, "groove")
        l1 = (verts, uvs, faces, norms, "skid")
        chunks = mesh_coarsen.split_overlay_tile_layers([l0, l1], max_tris=2)
        self.assertEqual(len(chunks), 2)
        for ch in chunks:
            self.assertEqual([layer[4] for layer in ch], ["groove", "skid"])

    def test_split_double_sided_faces_preserves_back_side_and_drops_exact_dups(self):
        import mesh_coarsen

        # Single-sided quad: fast-path returns untouched objects
        verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0)]
        uvs = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)]
        norms = [(0.0, 0.0, 1.0)] * 4
        single_faces = [(0, 1, 2), (1, 3, 2)]
        ov, ouv, of, on = mesh_coarsen.split_double_sided_faces(verts, uvs, single_faces, norms)
        self.assertIs(ov, verts)
        self.assertEqual(of, single_faces)

        # Double-sided tree quad (shared vertex indices, opposite winding) plus
        # one exact same-winding duplicate and one degenerate triangle.
        ds_faces = [
            (0, 1, 2), (1, 3, 2),  # front
            (2, 3, 1), (2, 1, 0),  # back (opposite winding, shared indices)
            (1, 2, 0),             # exact same-winding cyclic dup of (0, 1, 2) -> drop
            (0, 0, 1),             # degenerate -> drop
        ]
        ov, ouv, of, on = mesh_coarsen.split_double_sided_faces(verts, uvs, ds_faces, norms)
        # 4 original front verts + 4 cloned back verts (reused across the two back tris)
        self.assertEqual(len(ov), 8)
        self.assertEqual(len(ouv), 8)
        self.assertEqual(len(on), 8)
        self.assertEqual(len(of), 4)
        # Front faces keep original indices, back faces use cloned indices >= 4
        self.assertEqual(of[:2], [(0, 1, 2), (1, 3, 2)])
        self.assertTrue(all(vi >= 4 for f in of[2:] for vi in f))
        # Every emitted unordered vertex triple is unique (Blender me.validate keeps 100%)
        tri_keys = [tuple(sorted(f)) for f in of]
        self.assertEqual(len(tri_keys), len(set(tri_keys)))
        # Cloned back vertices carry identical positions, UVs, and AC normals
        for bi, (a, b, c) in enumerate(of[2:]):
            orig = ds_faces[2 + bi]
            for ci, oi in zip((a, b, c), orig):
                self.assertEqual(ov[ci], verts[oi])
                self.assertEqual(ouv[ci], uvs[oi])
                self.assertEqual(on[ci], norms[oi])

    def test_make_aiw_right_perp_corridors_walls_and_min_curvature_line(self):
        import math
        import numpy as np
        import convert_track
        import make_aiw

        # 1. GTR2 left-handed RIGHT perpendicular: facing +X -> (0, -1), facing +Z -> (+1, 0)
        self.assertEqual(make_aiw.gtr2_right_xz(1.0, 0.0), (0.0, -1.0))
        self.assertEqual(make_aiw.gtr2_right_xz(0.0, 1.0), (1.0, 0.0))

        # 2. Paved surface filter excludes DIRT/CURB while keeping high-grip ROAD
        surf = {
            "ROAD": {"valid": True, "friction": 0.97},
            "DIRT": {"valid": True, "friction": 0.60},
            "CURB": {"valid": True, "friction": 0.85},
        }
        self.assertEqual(make_aiw.paved_surface_keys(surf, convert_track.key_stem), {"ROAD"})

        # 3. Synthetic 90-deg right turn road (width 6 m: +-3 m), vertical wall at +3.2 m right,
        #    steep cliff drop at -3.2 m left, and off-center guide hugging the right wall!
        road_tris = make_aiw.TriangleBuffer()
        solid_tris = make_aiw.TriangleBuffer()

        def add_quad(buf, p0, p1, p2, p3):
            recs = np.array([
                [p0[0], p0[2], p1[0], p1[2], p2[0], p2[2], p0[1], p1[1], p2[1]],
                [p0[0], p0[2], p2[0], p2[2], p3[0], p3[2], p0[1], p2[1], p3[1]],
            ], dtype=np.float64)
            buf.extend(recs)

        # Build a smooth open road going +X from x=0..60 then curving right (-Z) along R=25 m
        spine = []
        for s in range(0, 50, 2):
            spine.append((float(s), 0.0, 0.0))
        for deg in range(5, 95, 5):
            th = math.radians(deg)
            spine.append((50.0 + 25.0 * math.sin(th), 0.0, -25.0 * (1.0 - math.cos(th))))
        for s in range(2, 50, 2):
            spine.append((75.0, 0.0, -25.0 - float(s)))

        for i in range(len(spine) - 1):
            a, b = spine[i], spine[i + 1]
            rx, rz = make_aiw.gtr2_right_xz(b[0] - a[0], b[2] - a[2])
            # Paved road [-3.0, +3.0]
            p0 = (a[0] - 3.0 * rx, 0.0, a[2] - 3.0 * rz)
            p1 = (a[0] + 3.0 * rx, 0.0, a[2] + 3.0 * rz)
            p2 = (b[0] + 3.0 * rx, 0.0, b[2] + 3.0 * rz)
            p3 = (b[0] - 3.0 * rx, 0.0, b[2] - 3.0 * rz)
            add_quad(road_tris, p0, p1, p2, p3)
            add_quad(solid_tris, p0, p1, p2, p3)
            # Vertical wall at +3.2 m on RIGHT
            w0 = (a[0] + 3.2 * rx, 0.0, a[2] + 3.2 * rz)
            w1 = (b[0] + 3.2 * rx, 0.0, b[2] + 3.2 * rz)
            w2 = (b[0] + 3.2 * rx, 2.5, b[2] + 3.2 * rz)
            w3 = (a[0] + 3.2 * rx, 2.5, a[2] + 3.2 * rz)
            add_quad(solid_tris, w0, w1, w2, w3)
            # Steep cliff drop on LEFT from -3.0 m to -5.0 m (drops -2.0 m)
            c0 = (a[0] - 3.0 * rx, 0.0, a[2] - 3.0 * rz)
            c1 = (a[0] - 5.0 * rx, -2.0, a[2] - 5.0 * rz)
            c2 = (b[0] - 5.0 * rx, -2.0, b[2] - 5.0 * rz)
            c3 = (b[0] - 3.0 * rx, 0.0, b[2] - 3.0 * rz)
            add_quad(solid_tris, c0, c1, c2, c3)

        # Off-center guide line floating +0.45 m above road and hugging +2.0 m right!
        guide = []
        for i in range(len(spine)):
            a = spine[max(0, i - 1)]
            b = spine[min(len(spine) - 1, i + 1)]
            rx, rz = make_aiw.gtr2_right_xz(b[0] - a[0], b[2] - a[2])
            guide.append((spine[i][0] + 2.0 * rx, 0.45, spine[i][2] + 2.0 * rz))

        rp = make_aiw.SurfaceProbe(road_tris, cell=6.0)
        sp = make_aiw.SurfaceProbe(solid_tris, cell=6.0)
        wp = make_aiw.WallProbe(solid_tris, cell=6.0)
        wps, meta, _tot, is_open, _gw = make_aiw.build_track_waypoints(
            guide, rp, sp, wp, spacing=4.5
        )
        self.assertTrue(is_open)
        # Check interior stage waypoints (before return connector)
        stage_meta = [m for m in meta if m["road_l"] < 3.9]
        self.assertGreater(len(stage_meta), 20)
        for idx in range(3, len(stage_meta) - 3):
            x, y, z, _h = wps[idx]
            m = meta[idx]
            # Snapped to road surface y == 0.0 (not floating +0.45 m)
            self.assertAlmostEqual(y, 0.0, delta=0.05)
            # Invariant: 0 < road <= far <= coll, and stops at wall/cliff (~3.0-3.2 m)
            self.assertLessEqual(m["road_l"], m["far_l"] + 1e-6)
            self.assertLessEqual(m["far_l"], m["coll_l"] + 1e-6)
            self.assertLessEqual(m["road_r"], m["far_r"] + 1e-6)
            self.assertLessEqual(m["far_r"], m["coll_r"] + 1e-6)
            self.assertLessEqual(m["coll_r"], 3.6)
            self.assertLessEqual(m["coll_l"], 3.6)
            # Driving line keeps >= 1.5 m clearance from BOTH left cliff and right wall
            self.assertGreaterEqual(m["road_l"] + m["dry_lat"], 1.5)
            self.assertGreaterEqual(m["road_r"] - m["dry_lat"], 1.5)
            # wp_perp points to GTR2 RIGHT
            nx, _, nz, _ = wps[idx + 1]
            ex, ez = make_aiw.gtr2_right_xz(nx - x, nz - z)
            self.assertGreater(m["perp"][0] * ex + m["perp"][2] * ez, 0.95)

        # 2-row staggered parallel pit lane (Battenbergring pattern): stays smooth
        # along one constant lateral line clear of the main track (no zig-zag).
        class _PitGround:
            def on_road(self, x, z):
                return -12.0 <= x <= 5.0 and -20.0 <= z <= 120.0
            def height(self, x, z, fb):
                return fb

        main_wps = [(0.0, 0.0, float(z), 3.9) for z in range(-20, 120, 5)]
        staggered_pits = (
            [((-9.5, 0.0, float(i * 5)), 0.0, "AC_PIT_%d" % i) for i in range(10)]
            + [((-7.0, 0.0, float(i * 5)), 0.0, "AC_PIT_%d" % (10 + i)) for i in range(10)]
        )
        pl = make_aiw.pitlane_from_ac(staggered_pits, main_wps, _PitGround())
        self.assertIsNotNone(pl)
        lane_xs = [pt[0] for pt in pl["lane"]]
        # Constant lateral x (~ -4.5m), strictly clear of main track (-3.9m) and zero zig-zag!
        self.assertLess(max(lane_xs) - min(lane_xs), 0.05)
        self.assertLessEqual(max(lane_xs), -4.4)

        # Duplicate [SURFACE_8] headers (PATCH + PITLANE) both survive load_surfaces.
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "data"))
            with open(os.path.join(root, "data", "surfaces.ini"), "w", encoding="utf-8") as f:
                f.write(
                    "[SURFACE_8]\nKEY=PATCH\nFRICTION=0.99\nIS_VALID_TRACK=1\nIS_PITLANE=0\n"
                    "[SURFACE_8]\nKEY=PITLANE\nFRICTION=0.99\nIS_VALID_TRACK=1\nIS_PITLANE=1\n"
                )
            loaded = convert_track.load_surfaces(root, root)
            self.assertIn("PATCH", loaded)
            self.assertIn("PITLANE", loaded)

    def test_use_default_road_bump_amp_config_and_gdb(self):
        import json
        import steam_paths

        with tempfile.TemporaryDirectory() as root:
            # Default when ini is absent
            cfg = steam_paths.load_config(root)
            self.assertTrue(cfg["use_default_road_bump_amp"])
            self.assertEqual(cfg["use_default_road_bump_amp_source"], "default")

            # Explicit false in ac2gtr2.ini
            ini = os.path.join(root, "ac2gtr2.ini")
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\nuse_default_road_bump_amp=false\n")
            cfg = steam_paths.load_config(root)
            self.assertFalse(cfg["use_default_road_bump_amp"])
            self.assertEqual(cfg["use_default_road_bump_amp_source"], "ini")

            # Invalid boolean raises ValueError
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\nuse_default_road_bump_amp=maybe\n")
            with self.assertRaises(ValueError):
                steam_paths.load_config(root)

            # Pure helper check
            self.assertEqual(finalize_track.gdb_bump_amp_lines(True), "")
            self.assertEqual(
                finalize_track.gdb_bump_amp_lines(False),
                "\n  RoadBumpAmp = 0.000\n  RumbleBumpAmp = 0.000",
            )

            # End-to-end finalize_track.main() GDB output
            venue = "bump_amp_test"
            out_dir = os.path.join(root, venue)
            gmt_dir = os.path.join(out_dir, "gmt")
            os.makedirs(gmt_dir)
            rows = []
            for name in ("xfinish", "xsector1", "xsector2"):
                fn = name + ".gmt"
                with open(os.path.join(gmt_dir, fn), "wb") as f:
                    f.write(_make_rf2_gmt(name))
                rows.append({
                    "gmt": fn, "mesh": name, "physical": True,
                    "timing": True, "blend": False, "radius": 1.0,
                })
            with open(os.path.join(gmt_dir, "exported.json"), "w") as f:
                json.dump(rows, f)

            venue_dir = finalize_track.venue_dir_name(venue)
            layout_id = finalize_track.layout_identifier(venue)
            gdb_path = os.path.join(out_dir, "gtr2", venue_dir, layout_id + ".gdb")

            with mock.patch.object(sys, "argv", ["finalize_track.py", out_dir, "--use-default-road-bump-amp"]):
                finalize_track.main()
            with open(gdb_path, encoding="utf-8") as f:
                gdb_default = f.read()
            self.assertNotIn("RoadBumpAmp", gdb_default)
            self.assertNotIn("RumbleBumpAmp", gdb_default)

            with mock.patch.object(sys, "argv", ["finalize_track.py", out_dir, "--no-use-default-road-bump-amp"]):
                finalize_track.main()
            with open(gdb_path, encoding="utf-8") as f:
                gdb_zero = f.read()
            self.assertIn("  RoadBumpAmp = 0.000\n", gdb_zero)
            self.assertIn("  RumbleBumpAmp = 0.000\n", gdb_zero)

    def test_csp_material_pbr_inline_resource_and_extension_stubs(self):
        import bake_layers
        import convert_track
        import kn5

        with tempfile.TemporaryDirectory() as root:
            track_dir = os.path.join(root, "scotkart")
            ext_dir = os.path.join(track_dir, "extension")
            tex_override_dir = os.path.join(track_dir, "texture")
            os.makedirs(ext_dir)
            os.makedirs(tex_override_dir)

            for fn in (
                "scotkart_2_diff.dds",
                "scotkart_2_nm.dds",
                "scotkart_2_pbr_spec.dds",
                "bim_roof_diff.dds",
                "bim_roof_nm.dds",
                "scotkart_0_diff.dds",
                "other_stub.dds",
                "real_embedded.dds",
            ):
                with open(os.path.join(ext_dir, fn), "wb") as f:
                    f.write(b"DDS " + b"X" * 2048)

            with open(os.path.join(tex_override_dir, "from_texture_dir.dds"), "wb") as f:
                f.write(b"DDS " + b"T" * 4096)

            cfg = os.path.join(ext_dir, "ext_config.ini")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(
                    "[Material_PBR]\n"
                    "Materials = MAT_TRACK_2\n"
                    "TextureAlbedo = scotkart_2_diff.dds\n"
                    "TextureNormal = scotkart_2_nm.dds\n"
                    "TextureSpecular = scotkart_2_pbr_spec.dds\n"
                    "\n"
                    "[Material_PBR]\n"
                    "Materials = MAT_BIM_ROOF\n"
                    "TextureAlbedo = bim_roof_diff.dds\n"
                    "TextureNormal = bim_roof_nm.dds\n"
                    "\n"
                    "[SHADER_REPLACEMENT_SKYLIGHT_0]\n"
                    "ACTIVE = 1\n"
                    "MATERIALS = MAT_SKYLIGHT_0\n"
                    "CAST_SHADOWS = 0\n"
                    "RESOURCE_0 = txDiffuse, scotkart_0_diff.dds\n"
                    "RESOURCE_1 = txMaps, embedded_maps.dds\n"
                )

            rules = convert_track.csp_shader_replacements(track_dir, root)
            self.assertEqual(len(rules), 3)

            known = {
                "scotkart_2_diff.dds": "scotkart_2_diff.dds",
                "scotkart_2_nm.dds": "scotkart_2_nm.dds",
                "scotkart_0_diff.dds": "scotkart_0_diff.dds",
                "bim_roof_diff.dds": "bim_roof_diff.dds",
                "embedded_maps.dds": "embedded_maps.dds",
            }
            embedded_sizes = {
                "scotkart_2_diff.dds": 136,
                "scotkart_2_nm.dds": 136,
                "scotkart_0_diff.dds": 136,
                "bim_roof_diff.dds": 2048,
                "embedded_maps.dds": 1024,
            }
            extra_files = {}

            def _mat(name, shader="ksPerPixelMultiMap_NMDetail", textures=None, props=None):
                m = kn5.Material()
                m.name = name
                m.shader = shader
                m.blend = 0
                m.alpha_tested = 0
                m.depth_mode = 0
                m.props = dict(props or {"useDetail": 1.0})
                m.textures = dict(textures or {})
                return m

            track_mat = _mat(
                "MAT_TRACK_2",
                textures={
                    "txDiffuse": "scotkart_2_diff.dds",
                    "txNormal": "scotkart_2_nm.dds",
                    "txMaps": "scotkart_2_maps.dds",
                    "txDetail": "detail_kart_surface.dds",
                },
            )
            eff_track, _, changed = convert_track.apply_csp_shader_replacements(
                track_mat, "VIS_WOOD_001", True, rules,
                known_textures=known, extra_files=extra_files,
                embedded_sizes=embedded_sizes,
            )
            self.assertTrue(changed)
            self.assertEqual(eff_track.shader, "fuPBR")
            self.assertEqual(eff_track.textures["txDiffuse"], "scotkart_2_diff.dds")
            self.assertEqual(eff_track.textures["txNormal"], "scotkart_2_nm.dds")
            self.assertEqual(eff_track.textures["txMaps"], "scotkart_2_pbr_spec.dds")
            self.assertFalse(bake_layers.wants_bake({
                "shader": eff_track.shader,
                "props": eff_track.props,
                "textures": eff_track.textures,
            }))
            self.assertEqual(
                extra_files["scotkart_2_diff.dds"],
                os.path.join(ext_dir, "scotkart_2_diff.dds"),
            )
            self.assertNotIn("csp_scotkart_2_diff.dds", extra_files)

            roof_mat = _mat(
                "MAT_BIM_ROOF",
                shader="ksPerPixel",
                textures={"txDiffuse": "bim_roof_diff.dds"},
                props={},
            )
            eff_roof, _, changed = convert_track.apply_csp_shader_replacements(
                roof_mat, "VIS_BIM_ROOF", True, rules,
                known_textures=known, extra_files=extra_files,
                embedded_sizes=embedded_sizes,
            )
            self.assertTrue(changed)
            self.assertEqual(eff_roof.shader, "fuPBR")
            self.assertEqual(eff_roof.textures["txDiffuse"], "csp_bim_roof_diff.dds")
            self.assertEqual(eff_roof.textures["txNormal"], "bim_roof_nm.dds")
            self.assertIn("bim_roof_nm.dds", extra_files)

            sky_mat = _mat(
                "MAT_SKYLIGHT_0",
                shader="ksPerPixel",
                textures={"txDiffuse": "old.dds"},
                props={},
            )
            eff_sky, eff_cs, changed = convert_track.apply_csp_shader_replacements(
                sky_mat, "VIS_SKY", True, rules,
                known_textures=known, extra_files=extra_files,
                embedded_sizes=embedded_sizes,
            )
            self.assertTrue(changed)
            self.assertFalse(eff_cs)
            self.assertEqual(eff_sky.textures["txDiffuse"], "scotkart_0_diff.dds")
            self.assertEqual(eff_sky.textures["txMaps"], "embedded_maps.dds")
            self.assertEqual(
                extra_files["scotkart_0_diff.dds"],
                os.path.join(ext_dir, "scotkart_0_diff.dds"),
            )

            tex_dir = os.path.join(root, "out_textures")
            os.makedirs(tex_dir)
            with open(os.path.join(tex_dir, "other_stub.dds"), "wb") as f:
                f.write(b"DDS " + b"0" * 132)
            with open(os.path.join(tex_dir, "real_embedded.dds"), "wb") as f:
                f.write(b"DDS " + b"R" * 1024)
            with open(os.path.join(tex_dir, "from_texture_dir.dds"), "wb") as f:
                f.write(b"DDS " + b"R" * 1024)

            names = {
                "other_stub.dds": "other_stub.dds",
                "real_embedded.dds": "real_embedded.dds",
                "from_texture_dir.dds": "from_texture_dir.dds",
            }
            replaced = convert_track.loose_textures(track_dir, tex_dir, names)
            self.assertEqual(replaced, 2)
            self.assertGreater(os.path.getsize(os.path.join(tex_dir, "other_stub.dds")), 2000)
            self.assertEqual(os.path.getsize(os.path.join(tex_dir, "real_embedded.dds")), 1028)
            self.assertGreater(os.path.getsize(os.path.join(tex_dir, "from_texture_dir.dds")), 4000)

    def test_narrow_track_aiw_detection_centering_and_config(self):
        import math
        import make_aiw
        import steam_paths

        # 1. Config parsing & validation for aiw_narrow_mode
        with tempfile.TemporaryDirectory() as root:
            cfg_def = steam_paths.load_config(base_dir=root)
            self.assertEqual(cfg_def["aiw_narrow_mode"], "auto")
            self.assertEqual(cfg_def["aiw_narrow_mode_source"], "default")

            ini_path = os.path.join(root, steam_paths.INI_NAME)
            with open(ini_path, "w", encoding="utf-8") as f:
                f.write("[track]\naiw_narrow_mode=on\n")
            cfg_on = steam_paths.load_config(base_dir=root)
            self.assertEqual(cfg_on["aiw_narrow_mode"], "on")
            self.assertEqual(cfg_on["aiw_narrow_mode_source"], "ini")

            with open(ini_path, "w", encoding="utf-8") as f:
                f.write("[track]\naiw_narrow_mode=bogus\n")
            with self.assertRaises(ValueError):
                steam_paths.load_config(base_dir=root)

        class _RingProbe:
            def __init__(self, r_mid, half_w):
                self.r_mid = r_mid
                self.half_w = half_w

            def nearest(self, x, y, z, max_dy=2.5):
                r = math.hypot(x, z)
                return 0.0 if abs(r - self.r_mid) <= self.half_w else None

            def below(self, x, y, z, reach=1.5):
                return self.nearest(x, y, z, max_dy=reach)

        # 2. Wide circuit (R=40m, width=12m) -> NOT narrow
        wide_pts = [
            (40.0 * math.cos(2 * math.pi * i / 80), 0.0, 40.0 * math.sin(2 * math.pi * i / 80))
            for i in range(80)
        ]
        wide_info = make_aiw.analyze_track_narrowness(wide_pts, _RingProbe(40.0, 6.0))
        self.assertFalse(wide_info["is_narrow"])
        self.assertGreater(wide_info["med_width"], 10.0)

        # 3. Narrow tight kart stadium (R=6m hairpins + 30m straights, width=5m)
        class _StadiumProbe:
            def __init__(self, half_straight, r_turn, half_w):
                self.hs = half_straight
                self.r = r_turn
                self.hw = half_w

            def _dist(self, x, z):
                cx = max(-self.hs, min(self.hs, x))
                return abs(math.hypot(x - cx, z) - self.r)

            def nearest(self, x, y, z, max_dy=2.5):
                return 0.0 if self._dist(x, z) <= self.hw else None

            def below(self, x, y, z, reach=1.5):
                return self.nearest(x, y, z, max_dy=reach)

        class _StadiumWall:
            def __init__(self, probe):
                self.probe = probe

            def raycast(self, x, y, z, dx, dz, max_dist=22.0):
                d = 0.0
                while d <= max_dist:
                    if self.probe.nearest(x + dx * d, y, z + dz * d) is None:
                        return max(0.0, d - 0.1)
                    d += 0.1
                return max_dist

        hs, rt = 15.0, 6.0
        narrow_pts = []
        for k in range(15):
            narrow_pts.append((-hs + 2.0 * hs * k / 15.0, 0.0, rt))
        for k in range(20):
            ang = math.pi * 0.5 - math.pi * k / 20.0
            narrow_pts.append((hs + rt * math.cos(ang), 0.0, rt * math.sin(ang)))
        for k in range(15):
            narrow_pts.append((hs - 2.0 * hs * k / 15.0, 0.0, -rt))
        for k in range(20):
            ang = -math.pi * 0.5 - math.pi * k / 20.0
            narrow_pts.append((-hs + rt * math.cos(ang), 0.0, rt * math.sin(ang)))

        narrow_probe = _StadiumProbe(hs, rt, 2.5)
        narrow_wall = _StadiumWall(narrow_probe)
        narrow_info = make_aiw.analyze_track_narrowness(narrow_pts, narrow_probe)
        self.assertTrue(narrow_info["is_narrow"])
        self.assertLess(narrow_info["med_width"], 6.0)
        self.assertLessEqual(narrow_info["spacing"], 2.5)

        wps_std, meta_std, _, _, _ = make_aiw.build_track_waypoints(
            narrow_pts, narrow_probe, narrow_probe, narrow_wall,
            spacing=make_aiw.SPACING, narrow=False,
        )
        wps_nar, meta_nar, _, _, _ = make_aiw.build_track_waypoints(
            narrow_pts, narrow_probe, narrow_probe, narrow_wall,
            spacing=narrow_info["spacing"], narrow=True,
        )
        self.assertGreater(len(wps_nar), len(wps_std))
        max_lat_std = max(abs(m["dry_lat"]) for m in meta_std)
        max_lat_nar = max(abs(m["dry_lat"]) for m in meta_nar)
        self.assertLessEqual(max_lat_nar, max_lat_std + 0.05)
        self.assertLess(max_lat_nar, 0.55)
        self.assertLess(min(m["ev_mult"] for m in meta_nar), 1.0)

        # 4. Narrow blend_start_grid_center keeps launch zone centered without breaking bounds
        starts = [((0.0, 0.0, rt), 0.0, "AC_START_0")]
        anchor = make_aiw.blend_start_grid_center(wps_nar, starts, meta_nar, narrow=True)
        self.assertAlmostEqual(meta_nar[anchor]["dry_lat"], 0.0, places=3)

    def test_multilevel_pit_lane_ai_and_safe_pit_gate_clamping(self):
        import struct
        import finalize_track
        import make_aiw

        class _FlatGround:
            def on_road(self, x, z):
                return True

            def height(self, x, z, ref=0.0):
                return ref

        # Two-level main track:
        #   wp 0..19: ground floor (y=0.0) running +Z at x=0 (z=0..57)
        #   wp 20..39: upper deck (y=3.0) running -Z right above the pit area at x=12 (z=57..0)
        wps = []
        for i in range(20):
            wps.append((0.0, 0.0, float(i * 3), 2.5))
        for i in range(20):
            wps.append((12.0, 3.0, float((19 - i) * 3), 2.5))

        pits = [((10.0, 0.0, float(15 + i * 5)), 0.0, "AC_PIT_%d" % i) for i in range(5)]
        pit_ai_pts = [
            (0.2, 0.0, 0.0),
            (0.5, 0.0, 3.0),
            (5.0, 0.0, 6.0),
            (10.0, 0.0, 10.0),
            (10.0, 0.0, 20.0),
            (10.0, 0.0, 30.0),
            (10.0, 0.0, 40.0),
            (10.0, 0.0, 48.0),
            (5.0, 0.0, 54.0),
            (0.4, 0.0, 57.0),
        ]

        pl = make_aiw.pitlane_from_ac(pits, wps, _FlatGround(), pit_ai_pts=pit_ai_pts)
        self.assertIsNotNone(pl)
        self.assertTrue(pl.get("from_pit_ai"))
        self.assertLess(pl["entry"], 20)
        self.assertLess(pl["exit"], 20)
        self.assertLess(pl["boxes"][0][2], pl["boxes"][-1][2])

        pl_fb = make_aiw.pitlane_from_ac(pits, wps, _FlatGround(), pit_ai_pts=None)
        self.assertIsNotNone(pl_fb)
        self.assertLess(pl_fb["entry"], 20)
        self.assertLess(pl_fb["exit"], 20)
        self.assertLess(pl_fb["boxes"][0][2], pl_fb["boxes"][-1][2])

        with tempfile.TemporaryDirectory() as root:
            aiw_path = os.path.join(root, "multi.AIW")
            lines = ["[PITS]"]
            for bi, (bx, by, bz, _byaw) in enumerate(pl["boxes"]):
                lines.append("TeamIndex=%d" % bi)
                lines.append("PitPos=(%.3f,%.3f,%.3f)" % (bx, by, bz))
            lines.append("[Waypoint]")
            for i, (x, y, z, hw) in enumerate(wps):
                lines.extend([
                    "wp_pos=(%.4f,%.4f,%.4f)" % (x, y, z),
                    "wp_perp=(1.0000,0.0000,0.0000)",
                    "wp_width=(%.3f,%.3f,%.3f,%.3f)" % (hw, hw, hw, hw),
                    "wp_score=(%d,%.3f)" % (min(2, i // 14), i * 3.0),
                    "wp_branchID=(0)",
                ])
            for x, y, z, _yaw in pl["lane"]:
                lines.extend([
                    "wp_pos=(%.4f,%.4f,%.4f)" % (x, y, z),
                    "wp_perp=(1.0000,0.0000,0.0000)",
                    "wp_width=(2.000,2.000,2.500,2.500)",
                    "wp_score=(0,0.000)",
                    "wp_branchID=(1)",
                ])
            with open(aiw_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")

            gmts_dir = os.path.join(root, "gmts")
            os.makedirs(gmts_dir)
            finalize_track.stage_pit_gates(gmts_dir, aiw_path)
            for gname in ("xpitin", "xpitout"):
                with open(os.path.join(gmts_dir, gname + ".gmt"), "rb") as fh:
                    d = fh.read()
                corners = struct.unpack_from("<24f", d, 0x01C)
                xs, ys = corners[0::3], corners[1::3]
                self.assertLess(max(ys), 2.8)
                self.assertGreater(min(xs), 2.5)

    def test_non_ascii_gmt_names_are_sanitized_for_blender_and_finalize(self):
        import json

        bs_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "blender_stage.py",
        )
        with open(bs_path, encoding="utf-8") as f:
            src = f.read()
        ns = {}
        start = src.index("def sanitize(")
        end = src.index("\n\n", start)
        exec(src[start:end], ns)
        self.assertEqual(ns["sanitize"]("mini_poste_señal"), "mini_poste_se_al")
        self.assertEqual(ns["sanitize"]("mini_poste_se\uffc3\uffb1al"), "mini_poste_se__al")
        self.assertTrue(ns["sanitize"]("señales_de_curva").isascii())

        with tempfile.TemporaryDirectory() as root:
            venue = "españa_test"
            out_dir = os.path.join(root, venue)
            gmt_dir = os.path.join(out_dir, "gmt")
            os.makedirs(gmt_dir)

            bad_gmt = "mini_poste_se\uffc3\uffb1al.gmt"
            collide_gmt = "mini_poste_se__al.gmt"
            rows = []
            for fn, timing in (
                ("xfinish.gmt", True),
                ("xsector1.gmt", True),
                ("xsector2.gmt", True),
                (collide_gmt, False),
                (bad_gmt, False),
            ):
                with open(os.path.join(gmt_dir, fn), "wb") as f:
                    f.write(_make_rf2_gmt(os.path.splitext(fn)[0]))
                rows.append({
                    "gmt": fn, "mesh": os.path.splitext(fn)[0],
                    "physical": timing, "timing": timing,
                    "blend": False, "radius": 1.0,
                })
            with open(os.path.join(gmt_dir, "exported.json"), "w", encoding="utf-8") as f:
                json.dump(rows, f)

            with mock.patch.object(sys, "argv", ["finalize_track.py", out_dir, "--road-smoothness", "0"]):
                finalize_track.main()

            vdir = finalize_track.venue_dir_name(venue)
            lid = finalize_track.layout_identifier(venue)
            self.assertTrue(vdir.isascii())
            self.assertTrue(lid.isascii())
            staged_gmts = os.listdir(os.path.join(out_dir, "gtr2", vdir, "gmt"))
            self.assertTrue(all(n.isascii() for n in staged_gmts))
            self.assertIn("mini_poste_se__al.gmt", staged_gmts)
            self.assertIn("mini_poste_se__al_2.gmt", staged_gmts)
            trk_path = os.path.join(out_dir, "gtr2", vdir, lid + ".trk")
            with open(trk_path, encoding="utf-8") as f:
                trk = f.read()
            self.assertIn("MeshFile=mini_poste_se__al_2.gmt", trk)
            self.assertNotIn("\uffc3", trk)

    def test_backwards_grid_and_wall_aware_pit_bay(self):
        import math
        import make_aiw

        wps = []
        for i in range(20):
            wps.append((10.0 - i * 1.5, 0.0, 14.0, 2.0))
        for i in range(20):
            wps.append((-18.5 + i * 1.5, 0.0, -14.0, 2.0))

        backwards = [((8.0 - i * 2.0, 0.0, 14.0), -math.pi / 2.0, "AC_START_%d" % i) for i in range(6)]
        fixed = make_aiw.normalize_start_grid_order(backwards, wps)
        self.assertLess(fixed[0][0][0], fixed[-1][0][0])
        self.assertEqual(make_aiw.normalize_start_grid_order(fixed, wps), fixed)

        class _BayGround:
            def on_road(self, x, z):
                return (-20.0 <= x <= 12.0 and 12.0 <= z <= 15.8) or (-11.0 <= x <= 9.0 and 16.0 <= z <= 23.8)
            def height(self, x, z, ref=0.0):
                return ref

        class _BayWall:
            def raycast(self, x, y, z, dx, dz, max_dist=20.0):
                d = 0.0
                while d <= max_dist:
                    px, pz = x + dx * d, z + dz * d
                    if 15.8 <= pz <= 16.0 and not (-10.5 <= px <= -7.5):
                        return max(0.0, d)
                    if pz >= 24.0 or (pz > 16.0 and (px <= -11.5 or px >= 10.0)):
                        return max(0.0, d)
                    d += 0.25
                return max_dist

        on_track_pits = [((8.0 - i * 2.0, 0.0, 14.0), -math.pi / 2.0, "AC_PIT_%d" % i) for i in range(6)]
        pl = make_aiw.pitlane_from_ac(
            on_track_pits, wps, _BayGround(), wall_probe=_BayWall(), is_open=False,
        )
        self.assertIsNotNone(pl)
        self.assertTrue(pl.get("from_bay"))
        for bx, _by, bz, _byaw in pl["boxes"]:
            self.assertGreaterEqual(bz, 17.5)
            self.assertLessEqual(bz, 23.0)
        self.assertNotIn(pl["entry"], (0, 1))

    def test_road_spec_map_preserves_uniform_nonzero_alpha_on_specular_roads(self):
        import numpy as np
        import bake_layers

        with tempfile.TemporaryDirectory() as root:
            tex_dir = os.path.join(root, "textures")
            tmp_dir = os.path.join(root, "tmp")
            os.makedirs(tex_dir)
            os.makedirs(tmp_dir)
            # Dummy 16x16 DDS header so dds_size() returns (16, 16)
            for fn in ("road_uniform1.dds", "road_uniform0.dds", "road_varied.dds"):
                hdr = bytearray(128)
                hdr[0:4] = b"DDS "
                struct.pack_into("<II", hdr, 12, 16, 16)
                with open(os.path.join(tex_dir, fn), "wb") as f:
                    f.write(hdr)

            written = {}

            def fake_write_dds(stem, rgb, alpha, out_dir, tmp, texconv, keep_coverage=None):
                written[stem] = (rgb.shape, float(rgb.mean()))
                return stem + ".dds"

            def fake_to_rgba(path, tmp, w, h):
                base = os.path.basename(path)
                img = np.full((h, w, 4), 0.5, dtype=np.float32)
                if base == "road_uniform1.dds":
                    img[:, :, 3] = 1.0
                elif base == "road_uniform0.dds":
                    img[:, :, 3] = 0.0
                else:
                    img[:, :, 3] = 1.0
                    img[0, :, 3] = 0.0
                return img

            files = {
                "road_uniform1.dds": "road_uniform1.dds",
                "road_uniform0.dds": "road_uniform0.dds",
                "road_varied.dds": "road_varied.dds",
            }
            with mock.patch.object(bake_layers, "to_rgba", side_effect=fake_to_rgba), \
                    mock.patch.object(bake_layers, "write_dds", side_effect=fake_write_dds):
                # 1. Uniform alpha=1.0 with ksSpecular=1.0 (e.g. Melbourne ROADLARG/ROADPITEXIT) -> emits 4x4 white spec map
                m_spec = {
                    "rf2_material": "ROADLARG",
                    "textures": {"txDiffuse": "road_uniform1.dds"},
                    "props": {"ksSpecular": 1.0},
                }
                got = bake_layers.road_spec_map(m_spec, tex_dir, tmp_dir, files, "texconv.exe")
                self.assertEqual(got, "ROADLARG_spec.dds")
                self.assertEqual(written["ROADLARG_spec"][0], (4, 4, 3))
                self.assertAlmostEqual(written["ROADLARG_spec"][1], 1.0, places=3)

                # 2. Uniform alpha=1.0 with low ksSpecular=0.02 -> returns None unless allow_uniform=True
                m_matte = {
                    "rf2_material": "ROAD_MATTE",
                    "textures": {"txDiffuse": "road_uniform1.dds"},
                    "props": {"ksSpecular": 0.02},
                }
                self.assertIsNone(bake_layers.road_spec_map(m_matte, tex_dir, tmp_dir, files, "texconv.exe"))
                got_sib = bake_layers.road_spec_map(
                    m_matte, tex_dir, tmp_dir, files, "texconv.exe", allow_uniform=True,
                )
                self.assertEqual(got_sib, "ROAD_MATTE_spec.dds")

                # 3. Uniform alpha=0.0 -> returns None even with ksSpecular=1.0 / allow_uniform=True
                m_zero = {
                    "rf2_material": "ROAD_ZERO",
                    "textures": {"txDiffuse": "road_uniform0.dds"},
                    "props": {"ksSpecular": 1.0},
                }
                self.assertIsNone(
                    bake_layers.road_spec_map(m_zero, tex_dir, tmp_dir, files, "texconv.exe", allow_uniform=True)
                )

                # 4. Varying alpha -> writes full-size specular map as before
                m_var = {
                    "rf2_material": "ROAD271",
                    "textures": {"txDiffuse": "road_varied.dds"},
                    "props": {"ksSpecular": 1.0},
                }
                got_var = bake_layers.road_spec_map(m_var, tex_dir, tmp_dir, files, "texconv.exe")
                self.assertEqual(got_var, "ROAD271_spec.dds")
                self.assertEqual(written["ROAD271_spec"][0], (16, 16, 3))

    def test_wall_clamped_road_edge_keeps_indoor_lanes_separate(self):
        import math
        import make_aiw

        class _IndoorFloor:
            def nearest(self, x, y, z, max_dy=1.5):
                return 0.0 if (-25.0 <= x <= 25.0 and -15.0 <= z <= 15.0) else None

            def below(self, x, y, z, reach=1.5):
                return self.nearest(x, y, z, max_dy=reach)

        class _IndoorWalls:
            def raycast(self, ox, oy, oz, dx, dz, max_dist=20.0, **kw):
                best = float(max_dist)
                for wz, xlo, xhi in ((-6.0, -20.0, 20.0), (6.0, -20.0, 20.0), (0.0, -14.0, 14.0)):
                    if abs(dz) > 1e-8:
                        t = (wz - oz) / dz
                        if 0.05 < t < best:
                            hx = ox + dx * t
                            if xlo <= hx <= xhi:
                                best = t
                for wx in (-20.0, 20.0):
                    if abs(dx) > 1e-8:
                        t = (wx - ox) / dx
                        if 0.05 < t < best:
                            hz = oz + dz * t
                            if -6.0 <= hz <= 6.0:
                                best = t
                return best

        guide = []
        for i in range(15):
            guide.append((-14.0 + i * 2.0, 0.0, -3.0))
        for k in range(1, 8):
            a = -math.pi / 2.0 + math.pi * k / 8.0
            guide.append((14.0 + 3.0 * math.cos(a), 0.0, 3.0 * math.sin(a)))
        for i in range(15):
            guide.append((14.0 - i * 2.0, 0.0, 3.0))
        for k in range(1, 8):
            a = math.pi / 2.0 + math.pi * k / 8.0
            guide.append((-14.0 + 3.0 * math.cos(a), 0.0, 3.0 * math.sin(a)))

        floor = _IndoorFloor()
        walls = _IndoorWalls()

        ni = make_aiw.analyze_track_narrowness(guide, floor, wall_probe=walls)
        self.assertTrue(ni["is_narrow"])
        self.assertLess(ni["med_width"], 7.5)
        self.assertGreater(ni["med_width"], 5.0)

        wps, wp_meta, length, is_open, _gw = make_aiw.build_track_waypoints(
            guide, floor, floor, walls, spacing=ni["spacing"], narrow=True,
        )
        self.assertFalse(is_open)
        self.assertGreater(length, 65.0)
        for i in range(len(wps)):
            a = wps[i]
            b = wps[(i + 1) % len(wps)]
            self.assertFalse(make_aiw._wall_crosses_move(walls, a[0], a[1], a[2], b[0], b[2], min_clear=0.0))
            if -10.0 <= a[0] <= 10.0:
                self.assertGreater(abs(a[2]), 1.8)

    def test_webp_and_tiff_textures_map_to_dds_and_detect_magic(self):
        import convert_track

        mapped = convert_track.texture_filenames([
            "dor.webp",
            "Daek-155_70R12C-104_101N-MS-2.w1220.h1220.fill.webp",
            "sign.tif",
            "wall.TIFF",
        ])
        self.assertEqual(mapped["dor.webp"], "dor.dds")
        self.assertTrue(
            mapped["Daek-155_70R12C-104_101N-MS-2.w1220.h1220.fill.webp"].endswith(".dds")
        )
        self.assertEqual(mapped["sign.tif"], "sign.dds")
        self.assertEqual(mapped["wall.TIFF"], "wall.dds")

        with tempfile.TemporaryDirectory() as td:
            webp_p = os.path.join(td, "dor.dds")
            with open(webp_p, "wb") as f:
                f.write(b"RIFF\x24\x00\x00\x00WEBPVP8 \x00\x00\x00\x00")
            self.assertEqual(fix_textures.image_kind(webp_p), ".webp")

            tif_le = os.path.join(td, "sign.dds")
            with open(tif_le, "wb") as f:
                f.write(b"II*\x00\x08\x00\x00\x00\x00\x00\x00\x00")
            self.assertEqual(fix_textures.image_kind(tif_le), ".tif")

            tif_be = os.path.join(td, "wall.dds")
            with open(tif_be, "wb") as f:
                f.write(b"MM\x00*\x00\x00\x00\x08\x00\x00\x00\x00")
            self.assertEqual(fix_textures.image_kind(tif_be), ".tif")

            wav_p = os.path.join(td, "sound.dds")
            with open(wav_p, "wb") as f:
                f.write(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            self.assertIsNone(fix_textures.image_kind(wav_p))

    def test_make_cam_and_read_ini_ignore_stray_divider_lines(self):
        import convert_track
        import make_cam

        with tempfile.TemporaryDirectory() as td:
            cam_path = os.path.join(td, "cameras.ini")
            with open(cam_path, "w", encoding="utf-8") as f:
                f.write(
                    "[HEADER]\nVERSION=3\n\n"
                    "[CAMERA_0]\nNAME=CAM0\nPOSITION=1,2,-10.5DZ104\nFORWARD=0,0,1\nUP=0,1,0\n"
                    "MIN_FOV=30\nMAX_FOV=30\n\n"
                    "-------------------------------------------------------------------------------------\n\n"
                    "[CAMERA_1]\nNAME=CAM1\nPOSITION=4,5,6\nFORWARD=1,0,0\nUP=0,1,0\n"
                    "[CAMERA_2]\nNAME=BAD\nPOSITION=bad,val,here\nFORWARD=1,0,0\nUP=0,1,0\n"
                )
            cams = make_cam.read_cameras(td)
            self.assertEqual(len(cams), 2)
            self.assertEqual(cams[0]["pos"], [-1.0, 2.0, -10.5])
            self.assertEqual(cams[1]["pos"], [-4.0, 5.0, 6.0])

            ini = convert_track.read_ini(cam_path)
            self.assertEqual(ini["CAMERA_1"]["NAME"], "CAM1")

    def test_make_aiw_collect_captures_unmatched_physical_floor_as_fallback_road(self):
        import make_aiw
        import convert_track

        ident = [1.0, 0.0, 0.0, 0.0,
                 0.0, 1.0, 0.0, 0.0,
                 0.0, 0.0, 1.0, 0.0,
                 0.0, 0.0, 0.0, 1.0]

        def _mesh(name):
            return types.SimpleNamespace(
                name=name, type=2, parent=None, matrix=ident,
                raw=None, vertex_count=3,
                verts=[(0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (0.0, 0.0, 5.0)],
                indices=[0, 1, 2],
            )

        fake_kn5 = types.SimpleNamespace(
            walk=lambda: [_mesh("1FLOOR0"), _mesh("1WALL0"), _mesh("1OUT0"), _mesh("1PIT0")]
        )
        valid = {"ROAD", "PIT"}
        known = {"ROAD", "PIT", "OUT"} | set(convert_track.SURFACE_MAP.keys())
        road = make_aiw.TriangleBuffer()
        solid = make_aiw.TriangleBuffer()
        unmatched = make_aiw.TriangleBuffer()
        make_aiw.collect(fake_kn5, valid, road, solid,
                         unmatched_road=unmatched, known_keys=known)
        self.assertEqual(len(solid), 4)
        self.assertEqual(len(road), 1)
        self.assertEqual(len(unmatched), 1)

    def test_trk_direct_light_config_and_trk_output(self):
        import json

        with tempfile.TemporaryDirectory() as root:
            # Default when ini is absent: 0 (disabled)
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["trk_direct_light"], 0)
            self.assertEqual(cfg["trk_direct_light_source"], "default")

            # Explicit integer in ac2gtr2.ini
            ini = os.path.join(root, "ac2gtr2.ini")
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\ntrk_direct_light=230\n")
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["trk_direct_light"], 230)
            self.assertEqual(cfg["trk_direct_light_source"], "ini")

            # Out-of-range / non-integer values raise ValueError
            for bad in ("-1", "256", "12.5", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\ntrk_direct_light=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

            # Pure helper check
            self.assertEqual(finalize_track.trk_direct_light_block(0), "")
            blk = finalize_track.trk_direct_light_block(230)
            self.assertIn("Light=FDirect01\n", blk)
            self.assertIn("Type=Directional Color=(230, 230, 230) Dir=(0.5, -0.9, 0.5)", blk)

            # End-to-end finalize_track.main() .trk output
            venue = "direct_light_test"
            out_dir = os.path.join(root, venue)
            gmt_dir = os.path.join(out_dir, "gmt")
            os.makedirs(gmt_dir)
            rows = []
            for name in ("xfinish", "xsector1", "xsector2"):
                fn = name + ".gmt"
                with open(os.path.join(gmt_dir, fn), "wb") as f:
                    f.write(_make_rf2_gmt(name))
                rows.append({
                    "gmt": fn, "mesh": name, "physical": True,
                    "timing": True, "blend": False, "radius": 1.0,
                })
            with open(os.path.join(gmt_dir, "exported.json"), "w") as f:
                json.dump(rows, f)

            venue_dir = finalize_track.venue_dir_name(venue)
            layout_id = finalize_track.layout_identifier(venue)
            trk_path = os.path.join(out_dir, "gtr2", venue_dir, layout_id + ".trk")

            with mock.patch.object(sys, "argv", ["finalize_track.py", out_dir, "--trk-direct-light", "0"]):
                finalize_track.main()
            with open(trk_path, encoding="utf-8") as f:
                trk_default = f.read()
            self.assertNotIn("Light=FDirect01", trk_default)

            with mock.patch.object(sys, "argv", ["finalize_track.py", out_dir, "--trk-direct-light", "185"]):
                finalize_track.main()
            with open(trk_path, encoding="utf-8") as f:
                trk_lit = f.read()
            self.assertIn("Light=FDirect01\n{\n  Type=Directional Color=(185, 185, 185) Dir=(0.5, -0.9, 0.5)\n}", trk_lit)

    def test_albedo_cap_options_config_bake_and_material_stage(self):
        import bake_layers

        with tempfile.TemporaryDirectory() as root:
            # Defaults match GTR2 recommended mid-range values across all three options
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["surface_albedo"], 180.0)
            self.assertEqual(cfg["cutout_albedo"], 165.0)
            self.assertEqual(cfg["ground_albedo"], 130.0)
            self.assertEqual(cfg["surface_albedo_source"], "default")
            self.assertEqual(cfg["cutout_albedo_source"], "default")
            self.assertEqual(cfg["ground_albedo_source"], "default")

            # Custom values read unmodified from ac2gtr2.ini
            ini = os.path.join(root, "ac2gtr2.ini")
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\nsurface_albedo=185\ncutout_albedo=170\nground_albedo=145\n")
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["surface_albedo"], 185.0)
            self.assertEqual(cfg["cutout_albedo"], 170.0)
            self.assertEqual(cfg["ground_albedo"], 145.0)
            self.assertEqual(cfg["surface_albedo_source"], "ini")
            self.assertEqual(cfg["cutout_albedo_source"], "ini")
            self.assertEqual(cfg["ground_albedo_source"], "ini")

            # Out-of-range / invalid values raise ValueError
            for bad in ("0", "-10", "256", "nan", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\nsurface_albedo=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

        # bake_layers.albedo_caps honors unmodified option values
        drawn = {
            "wall_white": {"shader": "ksPerPixel", "ac_material": "wall", "flatness": 0.0, "track_surface": False},
            "fence_at": {"shader": "ksPerPixelAT", "ac_material": "fence", "flatness": 0.0, "track_surface": False},
            "road_line": {"shader": "ksPerPixel", "ac_material": "whiteline", "flatness": 1.0, "track_surface": True, "alpha_test": True},
        }
        lums = {"wall_white": 180.0, "fence_at": 160.0, "road_line": 200.0}
        p90 = {"wall_white": 200.0, "fence_at": 180.0, "road_line": 210.0}
        cutouts = {"fence_at"}

        # Default 115 dims all three
        dim_def = bake_layers.albedo_caps(drawn, lums, p90, cutouts)
        self.assertIn("wall_white", dim_def)
        self.assertIn("fence_at", dim_def)
        self.assertIn("road_line", dim_def)

        # Raised caps leave wall/fence untouched, gently dim road_line (145/200=0.725 -> 0.70)
        dim_custom = bake_layers.albedo_caps(
            drawn, lums, p90, cutouts,
            surface_albedo=205.0, cutout_albedo=170.0, ground_albedo=145.0,
        )
        self.assertNotIn("wall_white", dim_custom)
        self.assertNotIn("fence_at", dim_custom)
        self.assertAlmostEqual(dim_custom["road_line"], 0.70, places=5)

        # 255 disables capping across all three
        dim_off = bake_layers.albedo_caps(
            drawn, lums, p90, cutouts,
            surface_albedo=255.0, cutout_albedo=255.0, ground_albedo=255.0,
        )
        self.assertEqual(dim_off, {})

        # blender_stage.effective_material_albedo_cap preserves legacy 70/65 at default 115
        # and passes custom values unmodified
        class _StubMat:
            def __init__(self, *a, **kw):
                pass
            def __matmul__(self, _other):
                return self
            @staticmethod
            def Diagonal(*a, **kw):
                return _StubMat()

        stub_math = types.SimpleNamespace(Matrix=_StubMat, Vector=_StubMat)
        with mock.patch.dict(sys.modules, {"bpy": types.SimpleNamespace(),
                                           "addon_utils": types.SimpleNamespace(),
                                           "mathutils": stub_math}):
            import importlib
            bs = importlib.import_module("blender_stage")
            self.assertEqual(bs.effective_material_albedo_cap(None, 70.0), 70.0)
            self.assertEqual(bs.effective_material_albedo_cap(115.0, 70.0), 70.0)
            self.assertEqual(bs.effective_material_albedo_cap(115.0, 65.0), 65.0)
            self.assertEqual(bs.effective_material_albedo_cap(185.0, 70.0), 185.0)
            self.assertEqual(bs.effective_material_albedo_cap(170.0, 65.0), 170.0)
            self.assertEqual(bs.effective_material_albedo_cap(255.0, 70.0), 255.0)

    def test_road_brightness_and_road_albedo_options(self):
        import bake_layers

        with tempfile.TemporaryDirectory() as root:
            # Defaults disable manual multipliers/floor; preserve_road_brightness is True
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["road_brightness"], 1.0)
            self.assertEqual(cfg["road_brightness_source"], "default")
            self.assertTrue(cfg["preserve_road_brightness"])
            self.assertEqual(cfg["preserve_road_brightness_source"], "default")
            self.assertEqual(cfg["road_albedo"], 0.0)
            self.assertEqual(cfg["road_albedo_source"], "default")

            # Custom values load unmodified from ac2gtr2.ini
            ini = os.path.join(root, "ac2gtr2.ini")
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\nroad_brightness=2.5\npreserve_road_brightness=false\nroad_albedo=105\n")
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["road_brightness"], 2.5)
            self.assertEqual(cfg["road_brightness_source"], "ini")
            self.assertFalse(cfg["preserve_road_brightness"])
            self.assertEqual(cfg["preserve_road_brightness_source"], "ini")
            self.assertEqual(cfg["road_albedo"], 105.0)
            self.assertEqual(cfg["road_albedo_source"], "ini")

            # Invalid road_brightness values raise ValueError
            for bad in ("0", "0.05", "-1", "10.5", "nan", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\nroad_brightness=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

            # Invalid road_albedo values raise ValueError
            for bad in ("-1", "256", "inf", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\nroad_albedo=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

        # is_road_tarmac classification
        self.assertTrue(bake_layers.is_road_tarmac({
            "rf2_material": "road_ROAD_TRACKWIDE_WET_",
            "ac_material": "ROAD_TRACKWIDE_WET.",
            "flatness": 1.0, "under_rubber": True, "two_stage": {"base": "a.dds"},
        }))
        self.assertTrue(bake_layers.is_road_tarmac({
            "rf2_material": "NEWROAD",
            "ac_material": "NEWROAD",
            "flatness": 1.0, "track_surface": True, "two_stage": {"base": "b.dds"},
        }))
        self.assertTrue(bake_layers.is_road_tarmac({
            "rf2_material": "road_CONC_CONCRETEB_WET",
            "ac_material": "CONC_CONCRETEB_WET",
            "flatness": 1.0, "surface": "ROAD",
        }))
        # Non-tarmac surfaces must be excluded
        for non_road in (
            {"rf2_material": "rmbl_curb", "ac_material": "CURB", "flatness": 1.0, "track_surface": True},
            {"rf2_material": "road_VT_YELLOW", "ac_material": "VT_YELLOW", "flatness": 1.0, "surface": "ROAD"},
            {"rf2_material": "r_linemain", "ac_material": "whiteline", "flatness": 1.0, "track_surface": True},
            {"rf2_material": "gras_terrain", "ac_material": "terrain", "flatness": 1.0, "two_stage": {"base": "g.dds"}},
            {"rf2_material": "road_groove", "ac_material": "GROOVE", "flatness": 1.0, "under_rubber": True},
            {"rf2_material": "road_wall", "ac_material": "WALL", "flatness": 0.0, "surface": "ROAD"},
            {"rf2_material": "road_decal", "ac_material": "ROAD_DECAL", "flatness": 1.0, "decal": True, "under_rubber": True},
        ):
            self.assertFalse(bake_layers.is_road_tarmac(non_road), non_road)

        # road_tarmac_scale math
        self.assertEqual(bake_layers.road_tarmac_scale(22.0, 1.0, 0.0), 1.0)
        self.assertAlmostEqual(bake_layers.road_tarmac_scale(22.0, 4.0, 0.0), 4.0, places=5)
        self.assertAlmostEqual(bake_layers.road_tarmac_scale(100.0, 0.8, 0.0), 0.8, places=5)
        # Floor lifts dark 22 -> 110 (5.0x), leaves bright 120 untouched (1.0x)
        self.assertAlmostEqual(bake_layers.road_tarmac_scale(22.0, 1.0, 110.0), 5.0, places=5)
        self.assertEqual(bake_layers.road_tarmac_scale(120.0, 1.0, 110.0), 1.0)
        # Combined floor + multiplier (25 -> 100 = 4.0x, then * 1.25 = 5.0x)
        self.assertAlmostEqual(bake_layers.road_tarmac_scale(25.0, 1.25, 100.0), 5.0, places=5)
        # Safety cap prevents extreme gain on near-black textures
        self.assertEqual(bake_layers.road_tarmac_scale(5.0, 1.0, 200.0), bake_layers.ROAD_ALBEDO_MAX_GAIN)

        # road_ac_lift: preserves excess AC ksDiffuse/ksAmbient (> 1.0) when enabled
        dark_road = {
            "rf2_material": "road_ROAD_TRACKWIDE_WET_",
            "ac_material": "ROAD_TRACKWIDE_WET.",
            "flatness": 1.0, "under_rubber": True,
            "props": {"ksDiffuse": 0.80, "ksAmbient": 0.70},
        }
        self.assertAlmostEqual(
            bake_layers.road_ac_lift(dark_road, preserve_road_brightness=False),
            bake_layers.ROAD_LIFT, places=5,
        )
        self.assertGreater(
            bake_layers.road_ac_lift(dark_road, preserve_road_brightness=True), 2.0
        )
        # Normal road below anchor keeps ROAD_LIFT unchanged
        normal_road = {
            "rf2_material": "road_asphalt",
            "ac_material": "asphalt",
            "flatness": 1.0, "under_rubber": True,
            "props": {"ksDiffuse": 0.30, "ksAmbient": 0.30},
        }
        self.assertAlmostEqual(
            bake_layers.road_ac_lift(normal_road, preserve_road_brightness=True),
            bake_layers.ROAD_LIFT, places=5,
        )
        # Non-under_rubber tarmac (e.g. NEWROAD) gets excess lift when True, 1.0 when False
        newroad = {
            "rf2_material": "NEWROAD", "ac_material": "NEWROAD",
            "flatness": 1.0, "track_surface": True, "two_stage": {"base": "n.dds"},
            "props": {"ksDiffuse": 0.60, "ksAmbient": 0.65},
        }
        self.assertEqual(bake_layers.road_ac_lift(newroad, preserve_road_brightness=False), 1.0)
        self.assertGreater(bake_layers.road_ac_lift(newroad, preserve_road_brightness=True), 1.5)
        # Curbs are NOT lifted even with high ksDiffuse/ksAmbient
        curb = {
            "rf2_material": "rmbl_curb", "ac_material": "curb",
            "flatness": 1.0, "track_surface": True, "two_stage": {"base": "c.dds"},
            "props": {"ksDiffuse": 0.60, "ksAmbient": 0.60},
        }
        self.assertEqual(bake_layers.road_ac_lift(curb, preserve_road_brightness=True), 1.0)

    def test_tree_brightness_and_tree_albedo_options(self):
        import bake_layers

        with tempfile.TemporaryDirectory() as root:
            # Defaults: tree_brightness disabled (1.0), tree_albedo capped at 32.0
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["tree_brightness"], 1.0)
            self.assertEqual(cfg["tree_brightness_source"], "default")
            self.assertEqual(cfg["tree_albedo"], 32.0)
            self.assertEqual(cfg["tree_albedo_source"], "default")

            # Custom values load unmodified from ac2gtr2.ini
            ini = os.path.join(root, "ac2gtr2.ini")
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\ntree_brightness=0.75\ntree_albedo=85\n")
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["tree_brightness"], 0.75)
            self.assertEqual(cfg["tree_brightness_source"], "ini")
            self.assertEqual(cfg["tree_albedo"], 85.0)
            self.assertEqual(cfg["tree_albedo_source"], "ini")

            # Invalid tree_brightness values raise ValueError
            for bad in ("0", "0.05", "-0.5", "3.5", "nan", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\ntree_brightness=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

            # Invalid tree_albedo values raise ValueError
            for bad in ("-1", "256", "inf", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\ntree_albedo=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

        # is_tree_foliage matches Spa & Red Bull Ring trees/bushes
        for tree_row in (
            {"shader": "ksTree", "ac_material": "trees2", "textures": {"txDiffuse": "trees2_B.dds"}},
            {"shader": "ksTree", "ac_material": "pines", "textures": {"txDiffuse": "pines2.dds"}},
            {"shader": "ksPerPixelAT", "alpha_test": True, "ac_material": "bushes", "textures": {"txDiffuse": "trees2.dds"}, "card_height": 2.0},
            {"shader": "ksPerPixelAT", "alpha_test": True, "ac_material": "branch5", "textures": {"txDiffuse": "branch5.dds"}, "card_height": 2.5},
            {"shader": "ksGrass", "alpha_test": True, "ac_material": "treesline_C", "textures": {"txDiffuse": "treesline_E.dds"}, "card_height": 6.0},
            # LA Canyons far tree layers are flagged backdrop but are ksTree
            {"shader": "ksTree", "alpha_test": True, "backdrop": True, "ac_material": "bo_tree_far", "textures": {"txDiffuse": "bo_pines_low.dds"}, "card_height": 28.6},
            {"shader": "ksTree", "alpha_test": True, "backdrop": True, "ac_material": "bo_palms", "textures": {"txDiffuse": "bo_palm.dds"}, "card_height": 12.0},
        ):
            self.assertTrue(bake_layers.is_tree_foliage(tree_row), tree_row)

        # Excludes grass cards, tree shadows, fences, crowds, and opaque wood buildings
        for non_tree in (
            {"shader": "ksGrass", "alpha_test": True, "ac_material": "BUSHES", "textures": {"txDiffuse": "BBGRASS_D.dds"}, "card_height": 0.5},
            {"shader": "ksPerPixelAT", "alpha_test": True, "ac_material": "bbgrassb", "textures": {"txDiffuse": "bbgrass.dds"}, "card_height": 0.4},
            {"shader": "ksPerPixelAT", "alpha_test": True, "ac_material": "tree_shadow", "textures": {"txDiffuse": "tree_shadow.dds"}, "card_height": 3.0},
            {"shader": "ksPerPixelAT", "alpha_test": True, "ac_material": "fence2_at", "textures": {"txDiffuse": "fence-2.dds"}, "card_height": 2.0},
            {"shader": "ksPerPixelAT", "alpha_test": True, "ac_material": "people_sit", "textures": {"txDiffuse": "people_sit.dds"}, "card_height": 1.6},
            {"shader": "ksPerPixel", "ac_material": "house7 Slot #1", "textures": {"txDiffuse": "wood-plank-detail2.dds"}},
            # Non-ksTree backdrop (painted horizon treeline) stays excluded
            {"shader": "ksPerPixelAT", "alpha_test": True, "backdrop": True, "ac_material": "treeline_far", "textures": {"txDiffuse": "treeline.dds"}, "card_height": 20.0},
        ):
            self.assertFalse(bake_layers.is_tree_foliage(non_tree), non_tree)

        # tree_foliage_scale math
        self.assertEqual(bake_layers.tree_foliage_scale(140.0, 1.0, 0.0), 1.0)
        self.assertAlmostEqual(bake_layers.tree_foliage_scale(140.0, 0.7, 0.0), 0.7, places=5)
        self.assertAlmostEqual(bake_layers.tree_foliage_scale(160.0, 1.0, 80.0), 0.5, places=5)
        self.assertEqual(bake_layers.tree_foliage_scale(60.0, 1.0, 80.0), 1.0)
        self.assertAlmostEqual(bake_layers.tree_foliage_scale(160.0, 0.8, 80.0), 0.4, places=5)

    def test_effective_ini_writer_and_grouped_check_setup_output(self):
        import io
        import contextlib
        import check_setup

        with tempfile.TemporaryDirectory() as root:
            # Write effective INI with mix of default and custom values, then reload
            eff_path = os.path.join(root, steam_paths.INI_NAME)
            vals = dict(steam_paths.TRACK_CONFIG_DEFAULTS)
            vals["road_albedo"] = 105.0
            vals["tree_brightness"] = 0.75
            vals["grass_card_max_height"] = 1.5
            vals["grass_albedo"] = 100.0
            steam_paths.write_effective_config(eff_path, vals)

            reloaded = steam_paths.load_config(root)
            self.assertEqual(reloaded["road_albedo"], 105.0)
            self.assertEqual(reloaded["tree_brightness"], 0.75)
            self.assertEqual(reloaded["surface_albedo"], 180.0)
            self.assertEqual(reloaded["preserve_road_brightness"], True)
            self.assertEqual(reloaded["grass_card_max_height"], 1.5)
            self.assertEqual(reloaded["grass_albedo"], 100.0)

            # Verify check_setup prints each setting on its own line, grouped by source,
            # with (default) instead of (disabled)
            buf = io.StringIO()
            with mock.patch.object(steam_paths, "load_config", return_value=reloaded):
                with contextlib.redirect_stdout(buf):
                    check_setup.check(need_blender=False, track_brightness=0.5)
            out = buf.getvalue()
            self.assertIn("(from CLI)", out)
            self.assertIn("  track_brightness=0.5\n", out)
            self.assertIn("(from INI)", out)
            self.assertIn("  road_albedo=105\n", out)
            self.assertIn("  surface_albedo=180 (default)\n", out)
            self.assertIn("  road_brightness=1.0 (default)\n", out)
            self.assertIn("  grass_card_max_height=1.5\n", out)
            self.assertIn("  grass_albedo=100\n", out)
            self.assertNotIn("(disabled)", out)

    def test_grass_albedo_cap_and_config(self):
        import bake_layers

        with tempfile.TemporaryDirectory() as root:
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["grass_albedo"], 64.0)
            self.assertEqual(cfg["grass_albedo_source"], "default")

            ini = os.path.join(root, steam_paths.INI_NAME)
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\ngrass_albedo=80\n")
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["grass_albedo"], 80.0)
            self.assertEqual(cfg["grass_albedo_source"], "ini")

            for bad in ("-1", "256", "nan", "inf", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\ngrass_albedo=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

        self.assertAlmostEqual(
            bake_layers.grass_card_scale(
                grass_brightness=1.0, grass_albedo=0.0, lum=160.0
            ),
            0.8,
            places=5,
        )
        self.assertAlmostEqual(bake_layers.grass_card_scale(), 0.8, places=5)
        self.assertAlmostEqual(
            bake_layers.grass_card_scale(
                grass_brightness=1.0, grass_albedo=80.0, lum=160.0
            ),
            0.4,
            places=5,
        )
        self.assertAlmostEqual(
            bake_layers.grass_card_scale(
                grass_brightness=2.0, grass_albedo=80.0, lum=160.0
            ),
            0.8,
            places=5,
        )

    def test_grass_brightness_and_green_two_stage_ground_cap(self):
        import ast
        import bake_layers

        with tempfile.TemporaryDirectory() as root:
            # Default when missing
            cfg = steam_paths.load_config(root)
            self.assertEqual(cfg["grass_brightness"], 1.0)
            self.assertEqual(cfg["grass_brightness_source"], "default")
            self.assertEqual(cfg["grass_card_max_height"], 1.0)
            self.assertEqual(cfg["grass_card_max_height_source"], "default")

            # Valid custom grass_brightness in INI
            ini = os.path.join(root, steam_paths.INI_NAME)
            with open(ini, "w", encoding="utf-8") as f:
                f.write("[track]\ngrass_brightness=1.35\ngrass_card_max_height=1.5\n")
            cfg = steam_paths.load_config(root)
            self.assertAlmostEqual(cfg["grass_brightness"], 1.35, places=6)
            self.assertEqual(cfg["grass_brightness_source"], "ini")
            self.assertAlmostEqual(cfg["grass_card_max_height"], 1.5, places=6)
            self.assertEqual(cfg["grass_card_max_height_source"], "ini")

            # Invalid grass_brightness values raise ValueError
            for bad in ("0", "0.05", "3.5", "nan", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\ngrass_brightness=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)
            for bad in ("-0.1", "nan", "inf", "abc"):
                with open(ini, "w", encoding="utf-8") as f:
                    f.write("[track]\ngrass_card_max_height=%s\n" % bad)
                with self.assertRaises(ValueError):
                    steam_paths.load_config(root)

        # grass_card_scale scales GRASS_CARD_TEXTURE (0.8) by grass_brightness
        self.assertAlmostEqual(bake_layers.grass_card_scale(1.0), 0.8, places=5)
        self.assertAlmostEqual(bake_layers.grass_card_scale(1.25), 1.0, places=5)
        self.assertAlmostEqual(bake_layers.grass_card_scale(0.5), 0.4, places=5)
        bush = {
            "shader": "ksGrass",
            "card_height": 1.35,
            "ac_normals_up": 1.0,
            "alpha_test": True,
        }
        self.assertFalse(bake_layers.is_grass_card(bush))
        self.assertTrue(bake_layers.is_grass_card(bush, 1.5))
        self.assertFalse(bake_layers.is_tree_foliage(bush, 1.5))

        # Non-CSP ksPerPixelAT grass cards (e.g. Fonteny grass01 / grass03.dds)
        # must also classify as grass cards and be excluded from generic cutout caps.
        at_grass = {
            "render": True,
            "shader": "ksPerPixelAT",
            "ac_material": "grass01",
            "rf2_material": "grass01",
            "textures": {"txDiffuse": "grass03.dds"},
            "alpha_test": True,
            "flatness": 0.0,
            "card_height": 0.344,
            "ac_normals_up": 0.748,
            "props": {"ksAmbient": 0.36, "ksDiffuse": 0.26},
        }
        self.assertTrue(bake_layers.is_grass_card(at_grass))
        self.assertFalse(bake_layers.is_tree_foliage(at_grass))
        # Excluded from generic albedo_caps so grass_albedo/grass_brightness own it
        self.assertNotIn(
            "grass01",
            bake_layers.albedo_caps(
                {"grass01": at_grass},
                {"grass01": 200.0},
                {"grass01": 210.0},
                {"grass01"},
                cutout_albedo=165.0,
            ),
        )
        # Non-grass cutouts, flat grass decals, shadow cards, and tall cards stay False
        self.assertFalse(bake_layers.is_grass_card({
            "shader": "ksPerPixelAT", "ac_material": "haystack",
            "textures": {"txDiffuse": "haystack.dds"},
            "alpha_test": True, "flatness": 0.1, "card_height": 0.5,
        }))
        self.assertFalse(bake_layers.is_grass_card({
            "shader": "ksPerPixelAT", "ac_material": "grass_edge",
            "textures": {"txDiffuse": "grass_edge.dds"},
            "alpha_test": True, "flatness": 0.98, "card_height": 0.1,
        }))
        self.assertFalse(bake_layers.is_grass_card({
            "shader": "ksPerPixelAT", "ac_material": "grass_shadow",
            "textures": {"txDiffuse": "grass_shadow.dds"},
            "alpha_test": True, "flatness": 0.0, "card_height": 0.3,
        }))
        self.assertFalse(bake_layers.is_grass_card(dict(at_grass, card_height=1.2)))
        self.assertTrue(bake_layers.is_grass_card(dict(at_grass, card_height=1.2), 1.5))

        # Verify blender_stage.is_cutout_grass_card mirrors bake_layers without bpy
        bs_path_gc = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "blender_stage.py",
        )
        bs_src = open(bs_path_gc, encoding="utf-8").read()
        bs_tree = ast.parse(bs_src, bs_path_gc)
        gc_nodes = [
            n for n in bs_tree.body
            if (isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id in ("GRASS_CARD_MAX_HEIGHT", "_GRASS_CARD_TOKENS")
                        for t in n.targets))
            or (isinstance(n, ast.FunctionDef) and n.name == "is_cutout_grass_card")
        ]
        gc_ns = {}
        exec(compile(ast.Module(body=gc_nodes, type_ignores=[]), bs_path_gc, "exec"), gc_ns)
        bs_is_cutout_grass = gc_ns["is_cutout_grass_card"]
        self.assertTrue(bs_is_cutout_grass(at_grass))
        self.assertFalse(bs_is_cutout_grass(dict(at_grass, card_height=1.2)))
        self.assertFalse(bs_is_cutout_grass(dict(at_grass, flatness=0.9)))
        self.assertFalse(bs_is_cutout_grass({
            "shader": "ksPerPixelAT", "ac_material": "fence_mesh",
            "textures": {"txDiffuse": "fence-mesh.dds"},
            "alpha_test": True, "flatness": 0.0, "card_height": 0.5,
        }))

        # is_green_two_stage_ground matches bright green two-stage lawns (e.g. ks_silverstone1967)
        lawn = {
            "render": True, "two_stage": {"base": "grass_shad_base.dds", "detail": "grass_shad_detail.dds"},
            "flatness": 0.98, "ac_material": "grass-shad", "rf2_material": "grass_shad",
            "surface": "GRASS", "track_surface": True, "grass_fx": False,
        }
        self.assertTrue(bake_layers.is_green_two_stage_ground(lawn, [175.5, 197.7, 105.7]))
        # Skips non-green sand/gravel
        self.assertFalse(bake_layers.is_green_two_stage_ground(lawn, [180.0, 165.0, 130.0]))
        # Skips grass_fx lawns (already dimmed by GRASS_GROUND_DIM in blender_stage)
        self.assertFalse(bake_layers.is_green_two_stage_ground(dict(lawn, grass_fx=True), [175.5, 197.7, 105.7]))
        # Skips tarmac roads
        road = dict(lawn, ac_material="ROAD", rf2_material="road_main", surface="ROAD")
        self.assertFalse(bake_layers.is_green_two_stage_ground(road, [90.0, 95.0, 90.0]))
        # Skips steep upright geometry
        self.assertFalse(bake_layers.is_green_two_stage_ground(dict(lawn, flatness=0.2), [175.5, 197.7, 105.7]))

        # ground_two_stage_cap_scale math (Silverstone 1967 lawn examples)
        self.assertEqual(bake_layers.ground_two_stage_cap_scale(130.0, 140.0), 1.0)
        self.assertAlmostEqual(bake_layers.ground_two_stage_cap_scale(188.0, 140.0), 0.75, places=5)
        self.assertAlmostEqual(bake_layers.ground_two_stage_cap_scale(160.0, 140.0), 0.90, places=5)
        self.assertEqual(bake_layers.ground_two_stage_cap_scale(220.0, 0.0), 1.0)

        # Verify blender_stage.track_has_dimmed_grass_ground without importing bpy
        bs_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "blender_stage.py",
        )
        src = open(bs_path, encoding="utf-8").read()
        tree = ast.parse(src, bs_path)
        fn_node = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "track_has_dimmed_grass_ground"
        )
        ns = {}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), bs_path, "exec"), ns)
        has_dimmed = ns["track_has_dimmed_grass_ground"]

        self.assertFalse(has_dimmed(
            [{"render": True, "rf2_material": "grass_shad", "grass_fx": False}],
            {"grass_shad": [175.0, 198.0, 106.0]},
        ))
        self.assertFalse(has_dimmed(
            [{"render": True, "rf2_material": "sand", "grass_fx": True}],
            {"sand": [180.0, 165.0, 130.0]},
        ))
        self.assertTrue(has_dimmed(
            [{"render": True, "rf2_material": "grass_shad", "grass_fx": True}],
            {"grass_shad": [175.0, 198.0, 106.0]},
        ))

    def test_make_aiw_ac_fast_lane_preservation_borders_and_narrow_hairpin(self):
        import math
        import make_aiw

        # 1. validate_ac_borders: accepts clean borders, sanitizes isolated raycast spikes, rejects zeros
        n = 120
        sL = [5.5] * n
        sR = [5.5] * n
        sL[40] = 500.0  # isolated mod raycast blowout
        cl, cr = make_aiw.validate_ac_borders(sL, sR, closed=True)
        self.assertIsNotNone(cl)
        self.assertLess(max(cl), 10.0)
        self.assertAlmostEqual(cl[40], 5.5, delta=0.5)
        bad_l, bad_r = make_aiw.validate_ac_borders([0.0] * n, [5.0] * n, closed=True)
        self.assertIsNone(bad_l)
        self.assertIsNone(bad_r)

        # 2. Wide oval circuit (R=50m, straights=120m, width=12m) with a huge +18m
        #    pit-entry tarmac apron along one straight and an authored AC racing line
        #    that uses outside -> apex -> outside (+-4.0 m) while staying straight on straights.
        class _OvalApronProbe:
            def nearest(self, x, y, z, max_dy=2.5):
                # Straight 1 along z=+50 (x in [-60, 60]) has a huge +18m right-side pit apron!
                if -60.0 <= x <= 60.0 and 44.0 <= z <= 74.0:
                    return 0.0
                if -60.0 <= x <= 60.0 and -56.0 <= z <= -44.0:
                    return 0.0
                if x > 60.0 and abs(math.hypot(x - 60.0, z) - 50.0) <= 6.0:
                    return 0.0
                if x < -60.0 and abs(math.hypot(x + 60.0, z) - 50.0) <= 6.0:
                    return 0.0
                return None

            def below(self, x, y, z, reach=1.5):
                # Flat runoff out to +-15 m around the oval
                cx = max(-60.0, min(60.0, x))
                return 0.0 if abs(math.hypot(x - cx, z) - 50.0) <= 15.0 else None

        # Build dense clockwise oval centerline & AC racing line
        ctr_pts, fast_pts, f_sL, f_sR = [], [], [], []
        # Top straight (-60 -> +60 at z=+50, heading +X, GTR2 right = -Z)
        for k in range(80):
            x = -60.0 + 120.0 * k / 80.0
            lat = -3.5  # stay left (outside) on straight
            ctr_pts.append((x, 0.0, 50.0))
            fast_pts.append((x, 0.0, 50.0 - lat))  # +right = -Z
            f_sL.append(6.0 + lat)
            f_sR.append(6.0 - lat)
        # Right semicircle (heading clockwise around (60, 0), R=50)
        for k in range(80):
            ang = 0.5 * math.pi - math.pi * k / 80.0
            cx, cz = 60.0 + 50.0 * math.cos(ang), 50.0 * math.sin(ang)
            # Inward (GTR2 right) is (-cos(ang), -sin(ang))
            lat = -3.5 + 7.5 * math.sin(math.pi * k / 80.0)  # outside -3.5 -> apex +4.0 -> outside -3.5
            ctr_pts.append((cx, 0.0, cz))
            fast_pts.append((cx - math.cos(ang) * lat, 0.0, cz - math.sin(ang) * lat))
            f_sL.append(6.0 + lat)
            f_sR.append(6.0 - lat)
        # Bottom straight (+60 -> -60 at z=-50, heading -X, GTR2 right = +Z)
        for k in range(80):
            x = 60.0 - 120.0 * k / 80.0
            lat = -3.5
            ctr_pts.append((x, 0.0, -50.0))
            fast_pts.append((x, 0.0, -50.0 + lat))
            f_sL.append(6.0 + lat)
            f_sR.append(6.0 - lat)
        # Left semicircle around (-60, 0)
        for k in range(80):
            ang = -0.5 * math.pi - math.pi * k / 80.0
            cx, cz = -60.0 + 50.0 * math.cos(ang), 50.0 * math.sin(ang)
            lat = -3.5 + 7.5 * math.sin(math.pi * k / 80.0)
            ctr_pts.append((cx, 0.0, cz))
            fast_pts.append((cx - math.cos(ang) * lat, 0.0, cz - math.sin(ang) * lat))
            f_sL.append(6.0 + lat)
            f_sR.append(6.0 - lat)

        probe = _OvalApronProbe()
        ac_data = {"pts": fast_pts, "side_l": f_sL, "side_r": f_sR, "speed": None}
        wps, meta, _tot, is_open, _gw = make_aiw.build_track_waypoints(
            fast_pts, probe, probe, None, spacing=4.5, narrow=False, ac_fast_data=ac_data,
        )
        self.assertFalse(is_open)
        # Top straight wp_pos stays centered around z=+50 (NOT pulled into the +18 m pit apron!)
        top_zs = [w[2] for w in wps if -40.0 <= w[0] <= 40.0 and w[2] > 0.0]
        self.assertTrue(len(top_zs) >= 10)
        self.assertLess(max(abs(z - 50.0) for z in top_zs), 0.5)
        # Preserved AC racing line uses full corner width (std > 1.5 m, apex > +3.5 m)
        drys = [m["dry_lat"] for m in meta]
        self.assertGreater(max(drys), 3.5)
        self.assertLess(min(drys), -3.0)
        # Visual groove alpha active on corners and wet line differs from dry line
        self.assertGreater(max(m["galpha"] for m in meta), 0.1)
        max_wet_diff = max(abs(m["wet_lat"] - m["dry_lat"]) for m in meta)
        self.assertGreater(max_wet_diff, 0.3)
        # Realistic lap time estimate (< 25 s for ~550 m oval, not 550/25=22s slow constant)
        drv_pts = [
            (wps[i][0] + meta[i]["perp"][0] * meta[i]["dry_lat"],
             wps[i][1],
             wps[i][2] + meta[i]["perp"][2] * meta[i]["dry_lat"])
            for i in range(len(wps))
        ]
        lt = make_aiw.estimate_lap_time(drv_pts, closed=True, narrow=False)
        self.assertGreater(lt, 10.0)
        self.assertLess(lt, 22.0)

        # 3. Narrow mode tight zero-runoff hairpin (R=8 m, coll=3.2 m) slows down cleanly
        hp_pts = []
        for k in range(12):
            hp_pts.append((float(k * 2.5), 0.0, 8.0))
        for k in range(1, 13):
            ang = 0.5 * math.pi - math.pi * k / 12.0
            hp_pts.append((30.0 + 8.0 * math.cos(ang), 0.0, 8.0 * math.sin(ang)))
        for k in range(1, 13):
            hp_pts.append((30.0 - float(k * 2.5), 0.0, -8.0))
        n_hp = len(hp_pts)
        evs_nar = make_aiw.compute_corner_speed_mult(
            hp_pts, [3.2] * n_hp, [3.2] * n_hp, [0.0] * n_hp,
            closed=False, narrow=True, road_l=[3.1] * n_hp, road_r=[3.1] * n_hp,
        )
        self.assertLess(min(evs_nar), 0.85)

    def test_vcr_drag_and_drop_generates_aiw_and_errors_when_track_missing(self):
        import gzip
        import io
        import math
        from contextlib import redirect_stdout, redirect_stderr
        import ac2gtr2
        import gmt_gtr2
        import vcr_aiw

        def _make_vcr_bytes(trk_name, aiw_name, frames):
            buf = bytearray()
            buf.extend(b"//[[gMb1.000f (c)2004    ]] [[000000000000]]\n")
            buf.extend(b"IRSR")
            buf.extend(struct.pack("<f", 1.05))
            tb = trk_name.encode("ascii")
            buf.extend(struct.pack("<I", len(tb)) + tb)
            ab = aiw_name.encode("ascii")
            buf.extend(struct.pack("<I", len(ab)) + ab)
            buf.extend(b"\x00" * 11)
            cars = [
                (0, b"PLAYER", b"Driver One", b"TEST_CAR.CAR"),
                (1, b"AI One", b"AI Two", b"TEST_CAR.CAR"),
            ]
            buf.extend(struct.pack("<I", len(cars)))
            for slot, d1, d2, cf in cars:
                buf.append(slot)
                buf.append(len(d1))
                buf.extend(d1)
                buf.append(len(d2))
                buf.extend(d2)
                buf.extend(cf + b"\x00" * (64 - len(cf)))
                buf.extend(b"\x00" * 68)
                buf.extend(struct.pack("<I", 0xF49DC5AE))
            total_ev = sum(len(evs) for _t, evs in frames)
            dur = frames[-1][0] if frames else 0.0
            buf.append(0)
            buf.extend(struct.pack("<IIf", len(frames), total_ev, dur))
            for t, evs in frames:
                buf.extend(struct.pack("<fH", t, len(evs)))
                for slot, x, y, z in evs:
                    rec = bytearray(57)
                    rec[0] = slot
                    rec[1] = 52
                    rec[2] = 0x00
                    rec[3] = 0x26
                    struct.pack_into("<6f", rec, 33, x, y, z, 0.0, 0.1, 0.0)
                    buf.extend(rec)
            return gzip.compress(bytes(buf))

        with tempfile.TemporaryDirectory() as tmp:
            gtr2_root = os.path.join(tmp, "GTR2")
            replay_dir = os.path.join(gtr2_root, "ReplayData")
            track_dir = os.path.join(gtr2_root, "GameData", "Locations", "test_oval")
            gmt_dir = os.path.join(track_dir, "gmt")
            os.makedirs(replay_dir, exist_ok=True)
            os.makedirs(gmt_dir, exist_ok=True)

            # Build circular road ring (R=80m, width=12m: r in [74..86]) as a real GTR2 GMT
            n_seg = 96
            verts, vnorms, uvs, tris = [], [], [], []
            for i in range(n_seg):
                ang = 2.0 * math.pi * i / n_seg
                ca, sa = math.cos(ang), math.sin(ang)
                for r in (74.0, 86.0):
                    verts.append((r * ca, 0.0, r * sa))
                    vnorms.append((0.0, 1.0, 0.0))
                    uvs.append((0.0, 0.0))
            for i in range(n_seg):
                j = (i + 1) % n_seg
                a0, a1 = 2 * i, 2 * i + 1
                b0, b1 = 2 * j, 2 * j + 1
                tris.append((a0, b0, b1))
                tris.append((a0, b1, a1))
            road_gmt = gmt_gtr2.make_mesh_gtr2_gmt(
                "01ROAD", verts, vnorms, uvs, tris, texture="_invisible.dds"
            )
            with open(os.path.join(gmt_dir, "01ROAD.gmt"), "wb") as f:
                f.write(road_gmt)

            xf_gmt = gmt_gtr2.make_quad_gtr2_gmt(
                "xfinish",
                [(74.0, 0.0, 0.0), (86.0, 0.0, 0.0), (86.0, 4.0, 0.0), (74.0, 4.0, 0.0)],
            )
            with open(os.path.join(gmt_dir, "xfinish.gmt"), "wb") as f:
                f.write(xf_gmt)

            trk_path = os.path.join(track_dir, "test_oval.TRK")
            with open(trk_path, "w", encoding="ascii") as f:
                f.write(
                    "CUBEASF\n"
                    "SearchPath=GameData\\Locations\\test_oval\\gmt\n"
                    "Instance=01ROAD { MeshFile=01ROAD.gmt CollTarget=True HATTarget=True }\n"
                    "Instance=xfinish { MeshFile=xfinish.gmt CollTarget=False HATTarget=False }\n"
                )

            # Build 2.4 laps around the R=80m circle (crossing xfinish 3 times -> 2 complete laps)
            frames = []
            n_steps = 240
            for k in range(n_steps):
                t = k * 0.2
                ang = 2.0 * math.pi * (k / 90.0) - 0.1
                x0, z0 = 80.0 * math.cos(ang), 80.0 * math.sin(ang)
                x1, z1 = 79.0 * math.cos(ang - 0.12), 79.0 * math.sin(ang - 0.12)
                frames.append((t, [(0, x0, 0.31, z0), (1, x1, 0.31, z1)]))

            vcr_path = os.path.join(replay_dir, "my_oval_run.Vcr")
            with open(vcr_path, "wb") as f:
                f.write(_make_vcr_bytes("test_oval.TRK", "test_oval.AIW", frames))

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = ac2gtr2.main([vcr_path])
            self.assertEqual(rc, 0, msg=err_buf.getvalue())

            stdout = out_buf.getvalue()
            self.assertIn("VCR Replay Summary", stdout)
            self.assertIn("test_oval.TRK", stdout)
            self.assertIn("2 complete lap(s)", stdout)
            self.assertIn("How to Install", stdout)
            self.assertIn(os.path.join(track_dir, "test_oval.AIW"), stdout)

            expected_aiw = os.path.join(replay_dir, "my_oval_run.AIW")
            self.assertTrue(os.path.isfile(expected_aiw))
            with open(expected_aiw, "r", encoding="utf-8") as f:
                aiw_txt = f.read()
            self.assertIn("[Features]", aiw_txt)
            self.assertIn("startinggrid=36", aiw_txt)
            self.assertIn("[GRID]", aiw_txt)
            self.assertIn("GridIndex=35", aiw_txt)
            self.assertNotIn("WARNING: Only", stdout)
            self.assertIn("[Waypoint]", aiw_txt)
            self.assertIn("wp_pos=(", aiw_txt)
            self.assertIn("wp_width=(", aiw_txt)

            # Tiny track that fits fewer than 36 spots emits a CLI warning
            tiny_dir = os.path.join(gtr2_root, "GameData", "Locations", "tiny_ring")
            tiny_gmt_dir = os.path.join(tiny_dir, "gmt")
            os.makedirs(tiny_gmt_dir, exist_ok=True)
            t_verts, t_norms, t_uvs, t_tris = [], [], [], []
            n_t = 48
            for i in range(n_t):
                ang = 2.0 * math.pi * i / n_t
                ca, sa = math.cos(ang), math.sin(ang)
                for r in (16.0, 22.0):  # R=19m -> ~119m circumference, 6m wide (1-wide -> ~11 spots)
                    t_verts.append((r * ca, 0.0, r * sa))
                    t_norms.append((0.0, 1.0, 0.0))
                    t_uvs.append((0.0, 0.0))
            for i in range(n_t):
                j = (i + 1) % n_t
                a0, a1, b0, b1 = 2 * i, 2 * i + 1, 2 * j, 2 * j + 1
                t_tris.append((a0, b0, b1))
                t_tris.append((a0, b1, a1))
            with open(os.path.join(tiny_gmt_dir, "01ROAD.gmt"), "wb") as f:
                f.write(gmt_gtr2.make_mesh_gtr2_gmt("01ROAD", t_verts, t_norms, t_uvs, t_tris, texture="_invisible.dds"))
            with open(os.path.join(tiny_dir, "tiny_ring.TRK"), "w", encoding="ascii") as f:
                f.write(
                    "CUBEASF\n"
                    "SearchPath=GameData\\Locations\\tiny_ring\\gmt\n"
                    "Instance=01ROAD { MeshFile=01ROAD.gmt CollTarget=True HATTarget=True }\n"
                )
            tiny_frames = []
            for k in range(180):
                t = k * 0.2
                ang = 2.0 * math.pi * (k / 50.0)
                tiny_frames.append((t, [(0, 19.0 * math.cos(ang), 0.31, 19.0 * math.sin(ang))]))
            tiny_vcr = os.path.join(replay_dir, "tiny_run.Vcr")
            with open(tiny_vcr, "wb") as f:
                f.write(_make_vcr_bytes("tiny_ring.TRK", "tiny_ring.AIW", tiny_frames))
            out_t, err_t = io.StringIO(), io.StringIO()
            with redirect_stdout(out_t), redirect_stderr(err_t):
                rc_t = ac2gtr2.main([tiny_vcr])
            self.assertEqual(rc_t, 0, msg=err_t.getvalue())
            self.assertIn("WARNING: Only", out_t.getvalue())
            self.assertIn("/36 starting grid spots fit safely", out_t.getvalue())

            # Missing track returns non-zero error
            bad_vcr = os.path.join(replay_dir, "missing_track.Vcr")
            with open(bad_vcr, "wb") as f:
                f.write(_make_vcr_bytes("nonexistent_track_xyz.TRK", "nonexistent.AIW", frames))
            out2, err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                rc2 = ac2gtr2.main([bad_vcr])
            self.assertNotEqual(rc2, 0)
            self.assertIn("nonexistent_track_xyz.TRK", err2.getvalue())

    def test_roadside_pole_spikes_and_wide_hairpin_do_not_zigzag_or_force_narrow(self):
        import math
        import make_aiw

        class _StraightWideRoad:
            def __init__(self, half_w=7.5):
                self.hw = half_w

            def heights(self, x, z):
                if -20.0 <= x <= 220.0 and abs(z) <= self.hw:
                    return [0.0]
                return []

            def below(self, x, y, z, reach=3.0):
                return 0.0 if self.heights(x, z) else None

            def nearest(self, x, y, z, max_dy=2.0):
                return 0.0 if self.heights(x, z) else None

        class _SpikyPoleWalls:
            # Isolated signposts at x=40, 70, 100 protruding inward to z=+4.0 on +Z side
            def raycast(self, ox, oy, oz, dx, dz, max_dist=20.0, **kw):
                if dz > 0.5 and any(abs(ox - px) < 1.5 for px in (40.0, 70.0, 100.0)):
                    return max(0.5, 4.0 - oz)
                return max_dist

        guide = [(float(x), 0.0, 0.0) for x in range(0, 180, 3)]
        road = _StraightWideRoad(half_w=7.5)
        walls = _SpikyPoleWalls()

        # 1. Even in forced narrow=True mode, isolated roadside poles must NOT create zigzags
        wps, meta, _tlen, _is_open, _gw = make_aiw.build_track_waypoints(
            guide, road, road, walls, spacing=2.5, narrow=True,
        )
        max_ang = 0.0
        for i in range(5, len(wps) - 255):
            if meta[i].get("is_return"):
                continue
            p0, p1, p2 = wps[i - 1], wps[i], wps[i + 1]
            v1x, v1z = p1[0] - p0[0], p1[2] - p0[2]
            v2x, v2z = p2[0] - p1[0], p2[2] - p1[2]
            l1, l2 = math.hypot(v1x, v1z), math.hypot(v2x, v2z)
            if l1 > 0.2 and l2 > 0.2:
                ang = math.degrees(math.acos(max(-1.0, min(1.0, (v1x * v2x + v1z * v2z) / (l1 * l2)))))
                max_ang = max(max_ang, ang)
        self.assertLess(max_ang, 4.0, "Isolated roadside poles induced %.1f deg zigzag" % max_ang)

        # 2. A wide 15 m highway with one tight switchback (or trailing 180 deg bounce)
        #    must NOT auto-activate narrow mode.
        wide_with_hairpin = [(float(k * 4.5), 0.0, 0.0) for k in range(30)]
        # Add one R=7m hairpin (36 deg turn per 4.5m step)
        cx, cz = 30 * 4.5, 7.0
        for k in range(1, 7):
            a = -0.5 * math.pi + math.pi * k / 6.0
            wide_with_hairpin.append((cx + 7.0 * math.cos(a), 0.0, cz + 7.0 * math.sin(a)))
        for k in range(1, 30):
            wide_with_hairpin.append((cx - float(k * 4.5), 0.0, 14.0))

        class _AlwaysWideRoad:
            def heights(self, x, z):
                return [0.0]
            def below(self, x, y, z, reach=3.0):
                return 0.0
            def nearest(self, x, y, z, max_dy=2.0):
                return 0.0

        info = make_aiw.analyze_track_narrowness(wide_with_hairpin, _AlwaysWideRoad())
        self.assertFalse(info["is_narrow"])
        self.assertGreater(info["med_width"], 12.0)

    def test_clip_occluded_backing_faces(self):
        import math
        import mesh_coarsen

        # 1. Candidate classification: upright trackside buildings can carry
        #    track_surface=True (e.g. Fonteny's pit-building, flatness 0.126,
        #    ground_like=False) and must still be eligible; actual ground meshes
        #    are excluded via ground_like, under_rubber, two_stage_used, or flatness.
        ok_row = {
            "render": True, "physical": False, "backdrop": False,
            "decal": False, "timing": False, "track_surface": True,
            "ground_like": False, "under_rubber": False,
            "rf2_material": "pit_building",
            "needs_blend": False, "alpha_test": False,
            "shader": "ksPerPixel", "flatness": 0.126, "tris": 1718,
        }
        self.assertTrue(mesh_coarsen.is_backing_clip_candidate(ok_row))
        for override in (
            {"render": False},
            {"physical": True},
            {"backdrop": True},
            {"decal": True},
            {"timing": True},
            {"ground_like": True},
            {"under_rubber": True},
            {"needs_blend": True},
            {"alpha_test": True},
            {"shader": "ksTree"},
            {"shader": "ksGrass"},
            {"shader": "ksPerPixelAT"},
            {"shader": "ksPerPixelAlpha"},
            {"shader": "ksMultilayer"},
            {"flatness": 0.9},
            {"tris": 1},
        ):
            bad = dict(ok_row)
            bad.update(override)
            self.assertFalse(mesh_coarsen.is_backing_clip_candidate(bad), override)
        self.assertFalse(mesh_coarsen.is_backing_clip_candidate(ok_row, cutout={"pit_building"}))
        self.assertFalse(mesh_coarsen.is_backing_clip_candidate(ok_row, gradients={"pit_building"}))
        self.assertFalse(mesh_coarsen.is_backing_clip_candidate(ok_row, two_stage_used={"pit_building"}))

        # Helper: add a quad (v0, v1, v2, v3) facing +Z with UVs and +Z normals
        def add_quad(verts, uvs, faces, norms, p0, p1, p2, p3, uv_rect=(0.0, 0.0, 1.0, 1.0), nrm=None):
            b = len(verts)
            verts.extend([p0, p1, p2, p3])
            u0, v0, u1, v1 = uv_rect
            uvs.extend([(u0, v0), (u1, v0), (u1, v1), (u0, v1)])
            if nrm is None:
                e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
                e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
                nx = e1[1] * e2[2] - e1[2] * e2[1]
                ny = e1[2] * e2[0] - e1[0] * e2[2]
                nz = e1[0] * e2[1] - e1[1] * e2[0]
                nl = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                nrm = (nx / nl, ny / nl, nz / nl)
            norms.extend([nrm] * 4)
            faces.append((b, b + 1, b + 2))
            faces.append((b, b + 2, b + 3))

        # 2. Sealed protruding columns (+15 mm and +26 mm) in front of a 10 m backing wall
        #    (reproduces Fonteny pit-building south wall where D16 Z-fights at 34 m)
        verts, uvs, faces, norms = [], [], [], []
        add_quad(
            verts, uvs, faces, norms,
            (0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 1.0, 0.0), (0.0, 1.0, 0.0),
            uv_rect=(0.0, 0.0, 1.0, 1.0),
        )
        for x0, x1, z_front, z_back in ((3.0, 3.3, 0.026, -0.20), (6.0, 6.3, 0.015, 0.0)):
            add_quad(
                verts, uvs, faces, norms,
                (x0, 0.0, z_front), (x1, 0.0, z_front), (x1, 1.0, z_front), (x0, 1.0, z_front),
            )
            add_quad(
                verts, uvs, faces, norms,
                (x0, 0.0, z_back), (x0, 0.0, z_front), (x0, 1.0, z_front), (x0, 1.0, z_back),
            )
            add_quad(
                verts, uvs, faces, norms,
                (x1, 0.0, z_front), (x1, 0.0, z_back), (x1, 1.0, z_back), (x1, 1.0, z_front),
            )

        ov, ou, of, on = mesh_coarsen.clip_occluded_backing_faces(verts, uvs, faces, norms)
        self.assertIsNot(of, faces)
        self.assertEqual(len(ov), len(ou))
        self.assertEqual(len(ov), len(on))

        wall_area = 0.0
        for a, b, c in of:
            pa, pb, pc = ov[a], ov[b], ov[c]
            if max(abs(pa[2]), abs(pb[2]), abs(pc[2])) < 1e-5:
                e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
                e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
                nz = e1[0] * e2[1] - e1[1] * e2[0]
                self.assertGreater(nz, 0.0, "Backing wall winding must stay +Z")
                wall_area += 0.5 * nz
                cx = (pa[0] + pb[0] + pc[0]) / 3.0
                self.assertFalse(3.001 < cx < 3.299, "Unclipped backing tri behind col1 at x=%.3f" % cx)
                self.assertFalse(6.001 < cx < 6.299, "Unclipped backing tri behind col2 at x=%.3f" % cx)
                for vi in (a, b, c):
                    self.assertAlmostEqual(ou[vi][0], ov[vi][0] / 10.0, places=4)
                    self.assertAlmostEqual(ou[vi][1], ov[vi][1], places=4)
                    self.assertAlmostEqual(on[vi][2], 1.0, places=4)
        self.assertAlmostEqual(wall_area, 9.4, places=3)

        # Idempotent on second pass
        ov2, ou2, of2, on2 = mesh_coarsen.clip_occluded_backing_faces(ov, ou, of, on)
        self.assertIs(of2, of)

        # 3. Unsealed floating flat sign (+20 mm in front of wall, no side walls) must NOT clip wall
        fv, fu, ff, fn = [], [], [], []
        add_quad(fv, fu, ff, fn, (0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 2.0, 0.0), (0.0, 2.0, 0.0))
        add_quad(fv, fu, ff, fn, (2.0, 0.5, 0.020), (3.0, 0.5, 0.020), (3.0, 1.5, 0.020), (2.0, 1.5, 0.020))
        rv, ru, rf, rn = mesh_coarsen.clip_occluded_backing_faces(fv, fu, ff, fn)
        self.assertIs(rf, ff)

        # 4. Coplanar opposite-diagonal duplicate quads + smaller coplanar detail quad
        cv, cu, cf, cn = [], [], [], []
        add_quad(cv, cu, cf, cn, (0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 2.0, 0.0), (0.0, 2.0, 0.0))
        b = len(cv)
        cv.extend([(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 2.0, 0.0), (0.0, 2.0, 0.0)])
        cu.extend([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
        cn.extend([(0.0, 0.0, 1.0)] * 4)
        cf.extend([(b, b + 1, b + 3), (b + 1, b + 2, b + 3)])
        add_quad(cv, cu, cf, cn, (0.5, 0.5, 0.0), (1.5, 0.5, 0.0), (1.5, 1.5, 0.0), (0.5, 1.5, 0.0))

        ov_c, _ou_c, of_c, _on_c = mesh_coarsen.clip_occluded_backing_faces(cv, cu, cf, cn)
        total_c_area = 0.0
        for a, b_i, c in of_c:
            pa, pb, pc = ov_c[a], ov_c[b_i], ov_c[c]
            nz = (pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0])
            self.assertGreater(nz, 0.0)
            total_c_area += 0.5 * nz
        self.assertAlmostEqual(total_c_area, 4.0, places=3)

        # 5. Negative-determinant (mirrored) + scaled linear_matrix preserves exact local winding
        mv, mu, mf, mn = [], [], [], []
        add_quad(
            mv, mu, mf, mn,
            (0.0, 0.0, 0.0), (500.0, 0.0, 0.0), (500.0, 100.0, 0.0), (0.0, 100.0, 0.0),
        )
        add_quad(
            mv, mu, mf, mn,
            (200.0, 0.0, 2.5), (230.0, 0.0, 2.5), (230.0, 100.0, 2.5), (200.0, 100.0, 2.5),
        )
        add_quad(
            mv, mu, mf, mn,
            (200.0, 0.0, -10.0), (200.0, 0.0, 2.5), (200.0, 100.0, 2.5), (200.0, 100.0, -10.0),
        )
        add_quad(
            mv, mu, mf, mn,
            (230.0, 0.0, 2.5), (230.0, 0.0, -10.0), (230.0, 100.0, -10.0), (230.0, 100.0, 2.5),
        )
        lin3_mir = ((-0.01, 0.0, 0.0), (0.0, 0.01, 0.0), (0.0, 0.0, 0.01))
        ov_m, _ou_m, of_m, _on_m = mesh_coarsen.clip_occluded_backing_faces(
            mv, mu, mf, mn, linear_matrix=lin3_mir,
        )
        self.assertIsNot(of_m, mf)
        mir_wall_area = 0.0
        for a, b_i, c in of_m:
            pa, pb, pc = ov_m[a], ov_m[b_i], ov_m[c]
            if max(abs(pa[2]), abs(pb[2]), abs(pc[2])) < 1e-4:
                nz = (pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0])
                self.assertGreater(nz, 0.0, "Mirrored local winding must be preserved")
                mir_wall_area += 0.5 * nz * 0.0001
        self.assertAlmostEqual(mir_wall_area, 4.7, places=3)

        # 6. Verify blender_stage.py wires up the backing-wall clipper
        bs_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "blender_stage.py",
        )
        with open(bs_path, encoding="utf-8") as bf:
            bs_src = bf.read()
        self.assertIn("is_backing_clip_candidate", bs_src)
        self.assertIn("clip_occluded_backing_faces", bs_src)

    def test_gtr2_hard_caps_aiw_pits_and_grids(self):
        import make_aiw
        import rf1_track

        self.assertEqual(make_aiw.MAX_PIT_SPOTS, 52)
        self.assertEqual(make_aiw.MAX_GRID_SPOTS, 104)
        self.assertEqual(rf1_track.MAX_RF1_PIT_SPOTS, 52)
        self.assertEqual(rf1_track.MAX_RF1_GRID_SPOTS, 104)

        with tempfile.TemporaryDirectory() as tmp:
            aiw_in = os.path.join(tmp, "sebring.AIW")
            aiw_out = os.path.join(tmp, "sebring_out.AIW")
            lines = [
                "//[[gMa1.000f (c)2004    ]] [[]]",
                "[Features]",
                "pitlanes=1",
                "startinggrid=120",
                "pitspots=60",
                "garagespots=3",
                "",
                "[GRID]",
            ]
            for i in range(120):
                lines.append("GridIndex=%d\nPos=(%d.0,0.0,0.0)\nOri=(0.0,0.0,0.0)" % (i, i))
            lines.append("\n[PITS]")
            for i in range(60):
                lines.append(
                    "TeamIndex=%d\nPitPos=(%d.0,0.0,10.0)\nPitOri=(0.0,0.0,0.0)\n"
                    "GarPos=(0,%d.0,0.0,15.0)\nGarOri=(0,0.0,0.0,0.0)\n"
                    "GarPos=(1,%d.0,0.0,15.0)\nGarOri=(1,0.0,0.0,0.0)\n"
                    "GarPos=(2,%d.0,0.0,15.0)\nGarOri=(2,0.0,0.0,0.0)"
                    % (i, i, i, i, i)
                )
            with open(aiw_in, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")

            stats = rf1_track.sanitize_rf1_aiw(aiw_in, aiw_out)
            self.assertEqual(stats["team_spots"], 52)
            self.assertEqual(stats["grid_spots"], 104)
            self.assertTrue(stats["clamped_pitspots"])
            self.assertTrue(stats["clamped_startinggrid"])
            with open(aiw_out, encoding="utf-8") as f:
                out_txt = f.read()
            self.assertIn("pitspots=52", out_txt)
            self.assertIn("startinggrid=104", out_txt)
            self.assertIn("TeamIndex=51", out_txt)
            self.assertNotIn("TeamIndex=52", out_txt)
            self.assertIn("GridIndex=103", out_txt)
            self.assertNotIn("GridIndex=104", out_txt)

    def test_scenery_merge_planner_and_world_merge(self):
        import mesh_coarsen

        # Small tracks below thresholds are left untouched (empty plan).
        small_rows = [
            {"id": "0:%d" % i, "mesh": "prop_%d" % i, "rf2_material": "metal",
             "physical": False, "render": True, "tris": 100, "centre": [10.0, 0.0, 10.0]}
            for i in range(20)
        ]
        self.assertEqual(mesh_coarsen.plan_scenery_merges(small_rows, set(), set()), {})

        # Heavy track above threshold groups same-material same-tile static visual
        # scenery while keeping physical, backdrop, decal, two-stage, and different
        # tile/LOD meshes excluded or separated.
        heavy_rows = []
        for i in range(1900):
            heavy_rows.append({
                "id": "0:%d" % i,
                "mesh": "car_%d" % i,
                "rf2_material": "metal" if i % 2 == 0 else "yellow2",
                "physical": False,
                "render": True,
                "tris": 200,
                "centre": [10.0 if i < 1800 else 600.0, 0.0, 10.0],
                "shader": "ksPerPixel",
            })
        heavy_rows.append({
            "id": "0:phys", "mesh": "1ROAD0", "rf2_material": "metal",
            "physical": True, "render": True, "tris": 200, "centre": [10.0, 0.0, 10.0],
        })
        heavy_rows.append({
            "id": "0:bg", "mesh": "bg0", "rf2_material": "metal",
            "physical": False, "render": True, "backdrop": True, "tris": 200,
            "centre": [10.0, 0.0, 10.0],
        })
        plan = mesh_coarsen.plan_scenery_merges(heavy_rows, set(), set())
        self.assertNotIn("0:phys", plan)
        self.assertNotIn("0:bg", plan)
        self.assertIn("0:0", plan)
        self.assertEqual(plan["0:0"], plan["0:2"])
        self.assertNotEqual(plan["0:0"], plan["0:1"])       # different material
        self.assertNotEqual(plan["0:0"], plan["0:1800"])    # different 250 m tile

        # World geometry concatenation preserves vertices, UVs, faces, normals.
        g1 = ([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 0), (1, 0), (0, 1)], [(0, 1, 2)], [(0, 0, 1)] * 3)
        g2 = ([(2, 0, 0), (3, 0, 0), (2, 1, 0)], [(0, 0), (1, 0), (0, 1)], [(0, 1, 2)], [(0, 1, 0)] * 3)
        mv, mu, mf, mn = mesh_coarsen.merge_world_geometries([g1, g2])
        self.assertEqual(len(mv), 6)
        self.assertEqual(len(mu), 6)
        self.assertEqual(mf, [(0, 1, 2), (3, 4, 5)])
        self.assertEqual(mn[0], (0, 0, 1))
        self.assertEqual(mn[3], (0, 1, 0))

    def test_finalize_apply_instance_budget_hard_cap(self):
        import finalize_track

        # Under budget: 1:1 untouched.
        small = [{"gmt": "m%d.gmt" % i, "physical": False, "render": True, "radius": 5.0, "tris": 100}
                 for i in range(10)]
        entries, kept, stats = finalize_track.apply_instance_budget(small, max_instances=100, reserved=10)
        self.assertEqual(len(entries), 10)
        self.assertEqual(len(kept), 10)
        self.assertEqual(stats["grouped_gmts"], 0)
        self.assertEqual(stats["dropped_gmts"], 0)

        # Over budget (e.g. 4500 GMTs vs 3800 cap): physical/timing/shadow protected,
        # static visual GMTs grouped losslessly so total instances <= budget and 0 dropped.
        rows = []
        for i in range(400):
            rows.append({
                "gmt": "road_%d.gmt" % i, "physical": True, "render": True,
                "material": "road_tarmac", "radius": 50.0, "tris": 1000,
            })
        rows.append({
            "gmt": "bridge.gmt", "physical": False, "render": True,
            "material": "metal", "radius": 30.0, "tris": 500,
            "shadow": ("Dynamic", "Solid", 64, 64),
        })
        for i in range(4100):
            rows.append({
                "gmt": "prop_%d.gmt" % i, "physical": False, "render": True,
                "material": "mat_%d" % (i % 40), "radius": 2.0 + (i % 10),
                "tris": 50, "blend": False,
            })
        entries, kept, stats = finalize_track.apply_instance_budget(
            rows, max_instances=finalize_track.MAX_TRK_INSTANCES,
            reserved=finalize_track.RESERVED_TRK_INSTANCES,
        )
        budget = finalize_track.MAX_TRK_INSTANCES - finalize_track.RESERVED_TRK_INSTANCES
        self.assertLessEqual(len(entries), budget)
        self.assertEqual(len(kept), len(rows))
        self.assertEqual(stats["dropped_gmts"], 0)
        self.assertGreater(stats["grouped_gmts"], 0)
        # Every physical and shadow-caster row must remain a standalone 1-row instance.
        for e in entries:
            if any(r.get("physical") or r.get("shadow") for r in e["rows"]):
                self.assertEqual(len(e["rows"]), 1)


if __name__ == "__main__":
    unittest.main()
