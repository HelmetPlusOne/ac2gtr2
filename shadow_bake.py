"""Static sun-shadow baking into GTR2 v2.10 GMT vertex diffuse colors.

Bakes shadows from trackside objects (all ``cast_shadows`` meshes not already
emitting a live overhead bridge ``ShadowCaster``) directly into receiver
``TVertex.dcolor`` (BGRA) using the exact solar direction for ``track_time``
on July 1 at Spa-Francorchamps latitude (50.44 deg N).

Because gMotor 2.0's stock shaders (``L2DIFFUSET0``, ``L2BUMPT0XT1``,
``L2BUMPSPECMAPT0``) multiply surface lighting by ``TVertex.dcolor``, baked
shadows work across every track material (including two-stage tiled roads)
with zero extra textures, zero runtime FPS cost, and minimal gMotor 2.0 shadow
render-target usage — leaving the live shadow pool for cars and overhead
bridges.
"""
import math
import os
import struct

import numpy as np

import gmt_gtr2
import steam_paths

DEFAULT_LATITUDE = steam_paths.DEFAULT_TRACK_LATITUDE  # 50.44 deg N (Spa-Francorchamps)
DEFAULT_NORTH_DIR = 270.0
JULY_1_DAY_OF_YEAR = 182
MIN_BAKE_SUN_ELEV_DEG = 15.0

SHADOW_DARKNESS = 0.45
SOFT_TAP_RADIUS = 0.45
SOFT_TAPS = (
    (0.0, 0.0),
    (SOFT_TAP_RADIUS, 0.15),
    (-SOFT_TAP_RADIUS, -0.15),
    (-0.15, SOFT_TAP_RADIUS),
    (0.15, -SOFT_TAP_RADIUS),
)
GRID_CELL_SIZE = 8.0
SAME_MESH_BIAS = 0.60
OTHER_MESH_BIAS = 0.25
SUBDIVIDE_MAX_EDGE = 2.5
SUBDIVIDE_MAX_VERTS = 40000
SUBDIVIDE_MAX_PASSES = 4
PAIR_CHUNK_BUDGET = 65536


def sun_direction(track_time=steam_paths.DEFAULT_TRACK_TIME,
                  latitude=DEFAULT_LATITUDE,
                  north_dir=DEFAULT_NORTH_DIR,
                  day_of_year=JULY_1_DAY_OF_YEAR,
                  min_elevation_deg=MIN_BAKE_SUN_ELEV_DEG):
    """Compute unit world vector pointing toward the sun in GTR2 coordinates.

    Uses standard solar geometry for ``track_time`` (``HH:MM``) on
    ``day_of_year`` (182 = July 1) at ``latitude`` (default 50.44 deg N,
    Circuit de Spa-Francorchamps) and ``north_dir`` (default 270 deg).

    Returns ``(sun_vec_xyz, eff_elev_deg, azim_deg, raw_elev_deg)``.
    """
    norm_time = steam_paths.validate_track_time(track_time)
    hh, mm = (int(p) for p in norm_time.split(":"))
    hours = hh + mm / 60.0

    # Solar declination for day_of_year (July 1 -> +23.12 deg).
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + day_of_year) / 365.0))
    lat = math.radians(float(latitude))
    hour_angle = math.radians((hours - 12.0) * 15.0)

    sin_alt = (
        math.sin(lat) * math.sin(decl)
        + math.cos(lat) * math.cos(decl) * math.cos(hour_angle)
    )
    sin_alt = max(-1.0, min(1.0, sin_alt))
    raw_alt = math.asin(sin_alt)
    raw_elev_deg = math.degrees(raw_alt)

    cos_alt = math.cos(raw_alt)
    denom = math.cos(lat) * cos_alt
    if abs(denom) < 1e-6:
        azim = math.pi if float(latitude) >= 0.0 else 0.0
    else:
        cos_az = (math.sin(decl) - math.sin(lat) * sin_alt) / denom
        cos_az = max(-1.0, min(1.0, cos_az))
        azim = math.acos(cos_az)
        if hour_angle > 0.0:
            azim = 2.0 * math.pi - azim
    azim_deg = math.degrees(azim) % 360.0

    eff_elev_deg = max(float(min_elevation_deg), raw_elev_deg)
    eff_alt = math.radians(eff_elev_deg)

    # GTR2 world (DirectX left-handed): +Y up, +Z North, +X East at NorthDir=0.
    # NorthDir rotates geographic North clockwise around +Y looking down from +Y
    # (so NorthDir=0 -> North=+Z, East=+X; NorthDir=270 -> North=-X, East=+Z).
    theta = math.radians(float(north_dir)) + azim
    sx = math.cos(eff_alt) * math.sin(theta)
    sy = math.sin(eff_alt)
    sz = math.cos(eff_alt) * math.cos(theta)
    norm = math.sqrt(sx * sx + sy * sy + sz * sz) or 1.0
    return (sx / norm, sy / norm, sz / norm), eff_elev_deg, azim_deg, raw_elev_deg


def _sun_basis(sun_vec):
    s = np.asarray(sun_vec, dtype=np.float64)
    s = s / (np.linalg.norm(s) or 1.0)
    ref = np.array([0.0, 0.0, 1.0]) if abs(s[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(ref, s)
    u = u / (np.linalg.norm(u) or 1.0)
    v = np.cross(s, u)
    v = v / (np.linalg.norm(v) or 1.0)
    return u.astype(np.float32), v.astype(np.float32), s.astype(np.float32)


def load_dds_alpha(path):
    """Decode the top-mip alpha channel of a DX9 DDS file into ``(H, W)`` uint8."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    if len(raw) < 128 or raw[:4] != b"DDS ":
        return None
    height, width = struct.unpack_from("<2I", raw, 12)
    if width <= 0 or height <= 0 or width > 8192 or height > 8192:
        return None
    pf_flags = struct.unpack_from("<I", raw, 80)[0]
    fourcc = raw[84:88]
    rgb_bits = struct.unpack_from("<I", raw, 88)[0]

    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    nblk = bw * bh

    if fourcc == b"DXT5":
        need = 128 + nblk * 16
        if len(raw) < need:
            return None
        blks = np.frombuffer(raw, dtype=np.uint8, offset=128, count=nblk * 16).reshape(nblk, 16)
        a0 = blks[:, 0].astype(np.int32)
        a1 = blks[:, 1].astype(np.int32)
        pal = np.empty((nblk, 8), dtype=np.uint8)
        pal[:, 0] = a0
        pal[:, 1] = a1
        gt = a0 > a1
        for k in range(2, 8):
            v_gt = ((8 - k) * a0 + (k - 1) * a1) // 7
            if k < 6:
                v_le = ((6 - k) * a0 + (k - 1) * a1) // 5
            elif k == 6:
                v_le = np.zeros_like(a0)
            else:
                v_le = np.full_like(a0, 255)
            pal[:, k] = np.where(gt, v_gt, v_le).astype(np.uint8)
        # 48-bit index field across bytes 2..7 (little-endian).
        bits = (
            blks[:, 2].astype(np.uint64)
            | (blks[:, 3].astype(np.uint64) << 8)
            | (blks[:, 4].astype(np.uint64) << 16)
            | (blks[:, 5].astype(np.uint64) << 24)
            | (blks[:, 6].astype(np.uint64) << 32)
            | (blks[:, 7].astype(np.uint64) << 40)
        )
        shifts = np.arange(0, 48, 3, dtype=np.uint64)[None, :]
        idx = ((bits[:, None] >> shifts) & np.uint64(7)).astype(np.int32)
        row_ids = np.arange(nblk, dtype=np.int32)[:, None]
        alpha = pal[row_ids, idx].reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3)
        return np.ascontiguousarray(alpha.reshape(bh * 4, bw * 4)[:height, :width])

    if fourcc == b"DXT3":
        need = 128 + nblk * 16
        if len(raw) < need:
            return None
        blks = np.frombuffer(raw, dtype=np.uint8, offset=128, count=nblk * 16).reshape(nblk, 16)
        ab = blks[:, :8]
        lo = (ab & 0x0F) * 17
        hi = ((ab >> 4) & 0x0F) * 17
        pix = np.empty((nblk, 16), dtype=np.uint8)
        pix[:, 0::2] = lo
        pix[:, 1::2] = hi
        alpha = pix.reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3)
        return np.ascontiguousarray(alpha.reshape(bh * 4, bw * 4)[:height, :width])

    if fourcc == b"DXT1":
        need = 128 + nblk * 8
        if len(raw) < need:
            return None
        blks = np.frombuffer(raw, dtype=np.uint8, offset=128, count=nblk * 8).reshape(nblk, 8)
        c0 = blks[:, 0:2].view("<u2").reshape(nblk)
        c1 = blks[:, 2:4].view("<u2").reshape(nblk)
        idx32 = blks[:, 4:8].view("<u4").reshape(nblk)
        has_punch = c0 <= c1
        shifts = np.arange(0, 32, 2, dtype=np.uint32)[None, :]
        codes = (idx32[:, None] >> shifts) & np.uint32(3)
        transparent = has_punch[:, None] & (codes == 3)
        alpha = np.where(transparent, np.uint8(0), np.uint8(255))
        alpha = alpha.reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3)
        return np.ascontiguousarray(alpha.reshape(bh * 4, bw * 4)[:height, :width])

    if (pf_flags & 0x40) and rgb_bits == 32:
        need = 128 + width * height * 4
        if len(raw) < need:
            return None
        img = np.frombuffer(raw, dtype=np.uint8, offset=128, count=width * height * 4)
        return np.ascontiguousarray(img.reshape(height, width, 4)[:, :, 3])

    return None


def _gmt_material_diffuse_textures(data):
    """Map material index -> lowercased stage-0 diffuse DDS filename in a GTR2 GMT."""
    result = {}
    if len(data) < gmt_gtr2.GTR2_HEADER_SIZE or not gmt_gtr2.is_gtr2_gmt(data):
        return result
    mat_off = struct.unpack_from("<I", data, 0)[0] + 4
    if mat_off + 4 > len(data):
        return result
    nmat = struct.unpack_from("<I", data, mat_off)[0]
    pos = mat_off + 4
    for mi in range(nmat):
        need = (
            gmt_gtr2.GTR2_MAT_HEADER_SIZE
            + 3 * gmt_gtr2.GTR2_SHADER_INFO_SIZE
            + gmt_gtr2.GTR2_MAT_POST_SHADERS_PAD
            + 4
        )
        if pos + need > len(data):
            break
        pos += gmt_gtr2.GTR2_MAT_HEADER_SIZE
        # Level 2 (highest detail) is the 3rd shader info block.
        l2_first = 0
        l2_count = 0
        for lv in range(3):
            ft, tc = struct.unpack_from("<2I", data, pos)
            if lv == 2:
                l2_first, l2_count = ft, tc
            pos += gmt_gtr2.GTR2_SHADER_INFO_SIZE
        pos += gmt_gtr2.GTR2_MAT_POST_SHADERS_PAD
        ntex = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        tex_names = []
        for _ in range(ntex):
            if pos + 80 > len(data):
                break
            sz = gmt_gtr2.tex_record_size(data, pos)
            if pos + sz > len(data):
                break
            tname = data[pos:pos + 64].split(b"\x00", 1)[0].decode(
                "ascii", errors="replace"
            ).strip().lower()
            tex_names.append(tname)
            pos += sz
        if l2_count > 0 and l2_first < len(tex_names):
            result[mi] = tex_names[l2_first]
        elif tex_names:
            result[mi] = tex_names[0]
    return result


def _parse_gtr2_gmt(path):
    """Parse mesh streams and material diffuse map names from a GTR2 v2.10 GMT."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if len(data) < gmt_gtr2.GTR2_HEADER_SIZE or not gmt_gtr2.is_gtr2_gmt(data):
        return None
    nmesh, moff_r, nface, _foff_r, _nnorm, _noff_r, _b0, _fv_r = struct.unpack_from(
        "<8I", data, 0x16C
    )
    moff = moff_r + 4
    if moff + nmesh * gmt_gtr2.GTR2_MESH_SIZE > len(data):
        return None
    mat_tex = _gmt_material_diffuse_textures(data)
    meshes = []
    for mi in range(nmesh):
        mbase = moff + mi * gmt_gtr2.GTR2_MESH_SIZE
        (mflags, m_mat, vcount, voff_r, _u0, uvoff_r, _u1,
         tanoff_r, _u2, tcount, trioff_r) = struct.unpack_from("<11I", data, mbase)
        if vcount == 0 or tcount < 3:
            continue
        voff = voff_r + 4
        uvoff = uvoff_r + 4
        trioff = trioff_r + 4
        if (voff + vcount * gmt_gtr2.GTR2_VERTEX_SIZE > len(data)
                or uvoff + vcount * gmt_gtr2.GTR2_UV_SIZE > len(data)
                or trioff + tcount * 2 > len(data)):
            continue
        vraw = np.frombuffer(
            data, dtype=np.uint8, offset=voff, count=vcount * gmt_gtr2.GTR2_VERTEX_SIZE
        ).reshape(vcount, gmt_gtr2.GTR2_VERTEX_SIZE)
        pos = vraw[:, 0:12].view("<f4").reshape(vcount, 3).copy()
        norm = vraw[:, 12:24].view("<f4").reshape(vcount, 3).copy()
        dcolor = vraw[:, 24:28].copy()
        uvs = np.frombuffer(
            data, dtype="<f4", offset=uvoff, count=vcount * 8
        ).reshape(vcount, 8)
        uv0 = uvs[:, 0:2].copy()
        tris = np.frombuffer(
            data, dtype="<u2", offset=trioff, count=(tcount // 3) * 3
        ).reshape(-1, 3).copy()
        meshes.append({
            "mi": mi,
            "mflags": mflags,
            "m_mat": m_mat,
            "vcount": vcount,
            "voff": voff,
            "pos": pos,
            "norm": norm,
            "dcolor": dcolor,
            "uv0": uv0,
            "tris": tris,
            "diffuse_dds": mat_tex.get(m_mat, ""),
        })
    return {"data": data, "nface": nface, "meshes": meshes}


def _subdivide_mesh_arrays(pos, norm, dcolor, scolor, uvs, tans, tris,
                           max_edge=SUBDIVIDE_MAX_EDGE,
                           max_verts=SUBDIVIDE_MAX_VERTS,
                           max_passes=SUBDIVIDE_MAX_PASSES):
    """Crack-free deterministic 1-2-3-4 midpoint subdivision for edges > ``max_edge``."""
    max_edge2 = float(max_edge) * float(max_edge)
    changed = False
    for _pass in range(max_passes):
        if len(tris) == 0 or len(pos) >= max_verts:
            break
        pa = pos[tris[:, 0]]
        pb = pos[tris[:, 1]]
        pc = pos[tris[:, 2]]
        lab2 = np.sum((pb - pa) ** 2, axis=1)
        lbc2 = np.sum((pc - pb) ** 2, axis=1)
        lca2 = np.sum((pa - pc) ** 2, axis=1)
        sab = lab2 > max_edge2
        sbc = lbc2 > max_edge2
        sca = lca2 > max_edge2
        any_split = sab | sbc | sca
        if not np.any(any_split):
            break

        # Collect unique split edges canonically as (min(u, v), max(u, v)).
        e_parts = []
        if np.any(sab):
            e_parts.append(tris[sab][:, [0, 1]])
        if np.any(sbc):
            e_parts.append(tris[sbc][:, [1, 2]])
        if np.any(sca):
            e_parts.append(tris[sca][:, [2, 0]])
        edges = np.concatenate(e_parts, axis=0)
        lo = np.minimum(edges[:, 0], edges[:, 1]).astype(np.int64)
        hi = np.maximum(edges[:, 0], edges[:, 1]).astype(np.int64)
        ekeys = (lo << 32) | hi
        ukeys, first_idx = np.unique(ekeys, return_index=True)
        n_new = len(ukeys)
        if len(pos) + n_new > max_verts:
            break

        u_lo = lo[first_idx]
        u_hi = hi[first_idx]
        base_v = len(pos)
        mid_pos = 0.5 * (pos[u_lo] + pos[u_hi])
        mid_norm = 0.5 * (norm[u_lo] + norm[u_hi])
        nlen = np.linalg.norm(mid_norm, axis=1, keepdims=True)
        mid_norm = np.where(nlen > 1e-6, mid_norm / np.maximum(nlen, 1e-6), norm[u_lo])
        mid_dcol = ((dcolor[u_lo].astype(np.uint16) + dcolor[u_hi].astype(np.uint16)) >> 1).astype(np.uint8)
        mid_scol = ((scolor[u_lo].astype(np.uint16) + scolor[u_hi].astype(np.uint16)) >> 1).astype(np.uint8)
        mid_uvs = 0.5 * (uvs[u_lo] + uvs[u_hi])
        if tans is not None:
            mid_tans = 0.5 * (tans[u_lo] + tans[u_hi])
            for sl in (slice(0, 3), slice(3, 6)):
                tl = np.linalg.norm(mid_tans[:, sl], axis=1, keepdims=True)
                mid_tans[:, sl] = np.where(
                    tl > 1e-6, mid_tans[:, sl] / np.maximum(tl, 1e-6), tans[u_lo, sl]
                )
            tans = np.concatenate([tans, mid_tans], axis=0)

        pos = np.concatenate([pos, mid_pos], axis=0)
        norm = np.concatenate([norm, mid_norm], axis=0)
        dcolor = np.concatenate([dcolor, mid_dcol], axis=0)
        scolor = np.concatenate([scolor, mid_scol], axis=0)
        uvs = np.concatenate([uvs, mid_uvs], axis=0)

        # Look up midpoint vertex index for each triangle edge via searchsorted.
        def _lookup_mid(i0, i1, mask):
            out = np.full(len(tris), -1, dtype=np.int32)
            if not np.any(mask):
                return out
            a = np.minimum(i0[mask], i1[mask]).astype(np.int64)
            b = np.maximum(i0[mask], i1[mask]).astype(np.int64)
            k = (a << 32) | b
            pos_idx = np.searchsorted(ukeys, k)
            out[mask] = base_v + pos_idx.astype(np.int32)
            return out

        m0 = _lookup_mid(tris[:, 0], tris[:, 1], sab)
        m1 = _lookup_mid(tris[:, 1], tris[:, 2], sbc)
        m2 = _lookup_mid(tris[:, 2], tris[:, 0], sca)

        a = tris[:, 0].astype(np.int32)
        b = tris[:, 1].astype(np.int32)
        c = tris[:, 2].astype(np.int32)
        code = (
            sab.astype(np.int32)
            | (sbc.astype(np.int32) << 1)
            | (sca.astype(np.int32) << 2)
        )
        out_tris = []

        # 0 split edges -> keep original
        sel = code == 0
        if np.any(sel):
            out_tris.append(np.stack([a[sel], b[sel], c[sel]], axis=1))

        # 1 split edge -> 2 triangles
        for bit, (v0, v1, v2, mv) in (
            (1, (a, b, c, m0)),
            (2, (b, c, a, m1)),
            (4, (c, a, b, m2)),
        ):
            sel = code == bit
            if np.any(sel):
                out_tris.append(np.stack([v0[sel], mv[sel], v2[sel]], axis=1))
                out_tris.append(np.stack([mv[sel], v1[sel], v2[sel]], axis=1))

        # 2 split edges -> 3 triangles (split remaining quad cleanly)
        for bits, (v0, v1, v2, ma, mb) in (
            (3, (a, b, c, m0, m1)),   # ab & bc split
            (6, (b, c, a, m1, m2)),   # bc & ca split
            (5, (c, a, b, m2, m0)),   # ca & ab split
        ):
            sel = code == bits
            if np.any(sel):
                out_tris.append(np.stack([ma[sel], v1[sel], mb[sel]], axis=1))
                out_tris.append(np.stack([v0[sel], ma[sel], mb[sel]], axis=1))
                out_tris.append(np.stack([v0[sel], mb[sel], v2[sel]], axis=1))

        # 3 split edges -> 4 triangles
        sel = code == 7
        if np.any(sel):
            out_tris.append(np.stack([a[sel], m0[sel], m2[sel]], axis=1))
            out_tris.append(np.stack([m0[sel], b[sel], m1[sel]], axis=1))
            out_tris.append(np.stack([m2[sel], m1[sel], c[sel]], axis=1))
            out_tris.append(np.stack([m0[sel], m1[sel], m2[sel]], axis=1))

        tris = np.concatenate(out_tris, axis=0).astype(np.uint16)
        changed = True

    return changed, pos, norm, dcolor, scolor, uvs, tans, tris


def _build_gtr2_faces_and_normals(mesh_records):
    """Build GTR2 36-byte FaceData and 16-byte NormalData from subdivided meshes."""
    face_dt = np.dtype([
        ("v0", "<u2"), ("v1", "<u2"), ("v2", "<u2"), ("flg", "<u2"),
        ("mesh", "<u4"), ("ni", "<u4"), ("plane_d", "<f4"),
        ("cx", "<f4"), ("cy", "<f4"), ("cz", "<f4"), ("radius", "<f4"),
    ])
    norm_dt = np.dtype([
        ("nx", "<f4"), ("ny", "<f4"), ("nz", "<f4"), ("sg", "<u4"),
    ])
    face_parts = []
    norm_parts = []
    ni_base = 0
    for mi, rec in enumerate(mesh_records):
        pos = rec[4]
        tris = rec[10]
        if len(tris) == 0:
            continue
        p0 = pos[tris[:, 0]].astype(np.float64)
        p1 = pos[tris[:, 1]].astype(np.float64)
        p2 = pos[tris[:, 2]].astype(np.float64)
        cross = -np.cross(p1 - p0, p2 - p0)
        lengths = np.linalg.norm(cross, axis=1)
        keep = lengths > 1e-6
        n_kept = int(np.count_nonzero(keep))
        if n_kept == 0:
            continue
        kt = tris[keep]
        kp0 = p0[keep]
        kp1 = p1[keep]
        kp2 = p2[keep]
        kcross = cross[keep]
        inv_len = 1.0 / lengths[keep]
        nx = kcross[:, 0] * inv_len
        ny = kcross[:, 1] * inv_len
        nz = kcross[:, 2] * inv_len
        centroid = (kp0 + kp1 + kp2) / 3.0
        r0 = np.linalg.norm(kp0 - centroid, axis=1)
        r1 = np.linalg.norm(kp1 - centroid, axis=1)
        r2 = np.linalg.norm(kp2 - centroid, axis=1)
        radius = np.maximum(np.maximum(r0, r1), r2)
        plane_d = nx * kp0[:, 0] + ny * kp0[:, 1] + nz * kp0[:, 2]
        ax, ay, az = np.abs(nx), np.abs(ny), np.abs(nz)
        is_x = (ax >= ay) & (ax >= az)
        is_y = (~is_x) & (ay >= ax) & (ay >= az)
        flg = np.where(
            is_x,
            np.where(nx >= 0.0, 0, 1),
            np.where(is_y, np.where(ny >= 0.0, 2, 3), np.where(nz >= 0.0, 4, 5)),
        ).astype(np.uint16)

        fa = np.zeros(n_kept, dtype=face_dt)
        na = np.zeros(n_kept, dtype=norm_dt)
        fa["v0"] = kt[:, 0]
        fa["v1"] = kt[:, 1]
        fa["v2"] = kt[:, 2]
        fa["flg"] = flg
        fa["mesh"] = mi
        fa["ni"] = np.arange(ni_base, ni_base + n_kept, dtype=np.uint32)
        fa["plane_d"] = plane_d.astype(np.float32)
        fa["cx"] = centroid[:, 0].astype(np.float32)
        fa["cy"] = centroid[:, 1].astype(np.float32)
        fa["cz"] = centroid[:, 2].astype(np.float32)
        fa["radius"] = radius.astype(np.float32)
        na["nx"] = nx.astype(np.float32)
        na["ny"] = ny.astype(np.float32)
        na["nz"] = nz.astype(np.float32)
        face_parts.append(fa)
        norm_parts.append(na)
        ni_base += n_kept

    if not face_parts:
        return b"", b"", 0
    return (
        np.concatenate(face_parts).tobytes(),
        np.concatenate(norm_parts).tobytes(),
        ni_base,
    )


def subdivide_visual_gtr2_gmt(path, max_edge=SUBDIVIDE_MAX_EDGE,
                              max_verts=SUBDIVIDE_MAX_VERTS,
                              max_passes=SUBDIVIDE_MAX_PASSES,
                              allow_faces=False):
    """Subdivide coarse visual GTR2 GMT meshes in-place.

    When ``allow_faces`` is False (default), GMTs carrying ``FaceData``
    (``nface > 0``) are left untouched. When ``allow_faces`` is True (used for
    non-physical ``ShadowReceiver=True`` visual road GMTs that retain
    ``FaceData`` for GTR2 projected car shadows), ``FaceData`` and
    ``NormalData`` are rebuilt from the subdivided triangles.
    Returns ``(changed, old_verts, new_verts)``.
    """
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return False, 0, 0
    if len(data) < gmt_gtr2.GTR2_HEADER_SIZE or not gmt_gtr2.is_gtr2_gmt(data):
        return False, 0, 0

    mat_off_r = struct.unpack_from("<I", data, 0)[0]
    mat_off = mat_off_r + 4
    nmesh, moff_r, nface, _foff_r, _nnorm, _noff_r, _b0, _fv_r = struct.unpack_from(
        "<8I", data, 0x16C
    )
    if (nface != 0 and not allow_faces) or nmesh == 0:
        return False, 0, 0
    moff = moff_r + 4
    if moff != gmt_gtr2.GTR2_HEADER_SIZE:
        return False, 0, 0
    if moff + nmesh * gmt_gtr2.GTR2_MESH_SIZE > len(data) or mat_off > len(data):
        return False, 0, 0

    any_changed = False
    old_total = 0
    new_total = 0
    mesh_records = []
    for mi in range(nmesh):
        mbase = moff + mi * gmt_gtr2.GTR2_MESH_SIZE
        raw_desc = bytearray(data[mbase:mbase + gmt_gtr2.GTR2_MESH_SIZE])
        (mflags, m_mat, vcount, voff_r, _u0, uvoff_r, _u1,
         tanoff_r, _u2, tcount, trioff_r) = struct.unpack_from("<11I", raw_desc, 0)
        voff = voff_r + 4
        uvoff = uvoff_r + 4
        trioff = trioff_r + 4
        has_tan = bool((mflags & gmt_gtr2.MESH_FLAG_TANGENTS) and tanoff_r)
        tanoff = (tanoff_r + 4) if has_tan else None

        vraw = np.frombuffer(
            data, dtype=np.uint8, offset=voff, count=vcount * gmt_gtr2.GTR2_VERTEX_SIZE
        ).reshape(vcount, gmt_gtr2.GTR2_VERTEX_SIZE)
        pos = vraw[:, 0:12].view("<f4").reshape(vcount, 3).copy()
        norm = vraw[:, 12:24].view("<f4").reshape(vcount, 3).copy()
        dcolor = vraw[:, 24:28].copy()
        scolor = vraw[:, 28:32].copy()
        uvs = np.frombuffer(
            data, dtype="<f4", offset=uvoff, count=vcount * 8
        ).reshape(vcount, 8).copy()
        tans = (
            np.frombuffer(data, dtype="<f4", offset=tanoff, count=vcount * 6)
            .reshape(vcount, 6).copy()
            if has_tan else None
        )
        tris = np.frombuffer(
            data, dtype="<u2", offset=trioff, count=(tcount // 3) * 3
        ).reshape(-1, 3).copy()

        old_total += vcount
        ch, pos, norm, dcolor, scolor, uvs, tans, tris = _subdivide_mesh_arrays(
            pos, norm, dcolor, scolor, uvs, tans, tris,
            max_edge=max_edge, max_verts=max_verts, max_passes=max_passes,
        )
        if ch:
            any_changed = True
        new_total += len(pos)
        mesh_records.append((raw_desc, mflags, m_mat, has_tan, pos, norm, dcolor, scolor, uvs, tans, tris))

    if not any_changed:
        return False, old_total, old_total

    # Rebuild GTR2 GMT keeping header & materials verbatim and updating streams.
    # If the original GMT carried FaceData (e.g. visual ShadowReceiver=True road
    # meshes for GTR2 car-shadow projection), rebuild FaceData/NormalData too.
    out = bytearray(data[:gmt_gtr2.GTR2_HEADER_SIZE + nmesh * gmt_gtr2.GTR2_MESH_SIZE])
    out_nface = 0
    face_off = 0
    norm_off = 0
    if nface > 0:
        faces_bytes, norms_bytes, out_nface = _build_gtr2_faces_and_normals(mesh_records)
        if out_nface > 0:
            face_off = len(out)
            out.extend(faces_bytes)
            norm_off = len(out)
            out.extend(norms_bytes)

    first_vert_off = None
    for mi, (raw_desc, mflags, m_mat, has_tan, pos, norm, dcolor, scolor, uvs, tans, tris) in enumerate(mesh_records):
        nv = len(pos)
        nt = len(tris) * 3
        vbuf = np.empty((nv, gmt_gtr2.GTR2_VERTEX_SIZE), dtype=np.uint8)
        vbuf[:, 0:12] = np.ascontiguousarray(pos, dtype="<f4").view(np.uint8).reshape(nv, 12)
        vbuf[:, 12:24] = np.ascontiguousarray(norm, dtype="<f4").view(np.uint8).reshape(nv, 12)
        vbuf[:, 24:28] = dcolor
        vbuf[:, 28:32] = scolor

        m_voff = len(out)
        if first_vert_off is None:
            first_vert_off = m_voff
        out.extend(vbuf.tobytes())

        m_uvoff = len(out)
        out.extend(np.ascontiguousarray(uvs, dtype="<f4").tobytes())

        if has_tan and tans is not None:
            m_tanoff = len(out)
            out.extend(np.ascontiguousarray(tans, dtype="<f4").tobytes())
            tan_rel = m_tanoff - 4
        else:
            tan_rel = 0

        m_trioff = len(out)
        out.extend(np.ascontiguousarray(tris, dtype="<u2").tobytes())

        struct.pack_into(
            "<11I", raw_desc, 0,
            mflags, m_mat, nv, m_voff - 4, 0, m_uvoff - 4, 0, tan_rel, 0, nt, m_trioff - 4,
        )
        mbase = gmt_gtr2.GTR2_HEADER_SIZE + mi * gmt_gtr2.GTR2_MESH_SIZE
        out[mbase:mbase + gmt_gtr2.GTR2_MESH_SIZE] = raw_desc

    new_mat_off = len(out)
    out.extend(data[mat_off:])
    struct.pack_into("<I", out, 0, new_mat_off - 4)
    struct.pack_into(
        "<8I", out, 0x16C,
        nmesh, gmt_gtr2.GTR2_HEADER_SIZE - 4,
        out_nface, (face_off - 4) if out_nface else 0,
        out_nface, (norm_off - 4) if out_nface else 0,
        0,
        (first_vert_off - 4) if first_vert_off is not None else 0,
    )

    with open(path, "wb") as f:
        f.write(out)
    return True, old_total, new_total


def _is_subdividable_surface(meta, row):
    """Return True for visual road/ground/kerb/ground-decal surfaces."""
    if meta is None:
        return False
    if meta.get("ground_like") or meta.get("track_surface") or meta.get("decal"):
        return True
    rf2_prefix = str(meta.get("rf2_material", "")).split("_", 1)[0].lower()
    if rf2_prefix in ("road", "conc", "rmbl", "gras", "grvl", "dirt", "sand"):
        return float(meta.get("upward", 0.0)) >= 0.7
    return False


def _is_bake_caster(meta, row, mode, is_tree_fn):
    if meta is None or not row.get("render", True) or row.get("timing"):
        return False
    if not meta.get("render", True) or not meta.get("cast_shadows"):
        return False
    # In baked_and_cars mode, overhead bridges that emit live GTR2
    # ShadowCaster=(Dynamic, Solid, ...) project real-time shadows onto both
    # cars and ShadowReceiver=True road/ground; skip baking them to prevent
    # double-darkening the tarmac underneath. In baked mode, road/ground has
    # ShadowReceiver=False (and stripped FaceData), so bridges only cast live
    # shadows onto cars and must also be baked into the road surface.
    if mode == "baked_and_cars" and row.get("shadow") is not None:
        return False
    if meta.get("decal") or meta.get("backdrop"):
        return False
    if meta.get("needs_blend") and not meta.get("alpha_test"):
        return False
    if float(meta.get("upward", 0.0)) >= 0.9:
        return False
    return True


def _is_bake_receiver(meta, row, is_tree_fn):
    if not row.get("render", True) or row.get("timing"):
        return False
    if meta is None:
        return bool(row.get("physical"))
    if meta.get("backdrop"):
        return False
    # All visible non-backdrop track objects — including guardrails, walls,
    # fences, bushes, 3D grass tufts, and foliage — can receive baked shadows
    # cast onto them by surrounding trees/stands/structures.
    return True


def _is_external_only_receiver(meta, row, is_tree_fn):
    """Return True for foliage/cutout objects that receive only external shadows.

    Prevents intersecting cross-quad trees, bushes, 3D grass tufts, and
    alpha-tested fences from self-shadowing while still shadowing them cleanly
    when they sit inside a grandstand's, building's, or taller tree's shadow.
    """
    if meta is None:
        return False
    if is_tree_fn(meta, row):
        return True
    if meta.get("alpha_test") and not meta.get("decal"):
        return True
    return False


def bake_staged_shadows(stage_dir, exported, mode="baked",
                        track_time=steam_paths.DEFAULT_TRACK_TIME,
                        latitude=DEFAULT_LATITUDE,
                        north_dir=DEFAULT_NORTH_DIR,
                        cutouts=None,
                        is_tree_fn=None,
                        subdivide_max_edge=SUBDIVIDE_MAX_EDGE,
                        shadow_darkness=SHADOW_DARKNESS):
    """Bake static sun shadows into staged GTR2 GMT ``TVertex.dcolor`` in-place.

    Active in ``baked`` and ``baked_and_cars`` modes: casts baked shadows from
    all ``cast_shadows`` track objects (trees, grass, grandstands, pit
    buildings, walls, props) that do not already emit a live overhead bridge
    ``ShadowCaster``.
    """
    sun_vec, eff_elev, azim_deg, raw_elev = sun_direction(
        track_time=track_time, latitude=latitude, north_dir=north_dir,
    )
    stats = {
        "mode": mode,
        "track_time": steam_paths.validate_track_time(track_time),
        "latitude": float(latitude),
        "sun_elev_deg": eff_elev,
        "sun_azim_deg": azim_deg,
        "raw_elev_deg": raw_elev,
        "casters": 0,
        "receivers": 0,
        "subdivided_gmts": 0,
        "verts_total": 0,
        "verts_shadowed": 0,
        "alpha_textures": 0,
    }
    if mode not in ("baked", "baked_and_cars"):
        return stats

    if is_tree_fn is None:
        import finalize_track
        is_tree_fn = finalize_track.is_tree_or_grass_object

    gmt_dir = os.path.join(stage_dir, "gmt")
    maps_dir = os.path.join(stage_dir, "maps")
    if not os.path.isdir(gmt_dir):
        return stats

    cutouts_map = cutouts or {}
    u_axis, v_axis, s_axis = _sun_basis(sun_vec)

    # Deduplicate by lowercased GMT filename (each staged GMT is a unique mesh file).
    caster_rows = []
    receiver_rows = []
    seen_casters = set()
    seen_receivers = set()
    for row in exported:
        gmt = row.get("gmt") or ""
        if not gmt:
            continue
        low = gmt.lower()
        meta = row.get("_meta")
        if low not in seen_casters and _is_bake_caster(meta, row, mode, is_tree_fn):
            seen_casters.add(low)
            caster_rows.append(row)
        if low not in seen_receivers and _is_bake_receiver(meta, row, is_tree_fn):
            seen_receivers.add(low)
            receiver_rows.append(row)

    if not caster_rows or not receiver_rows:
        return stats

    # Step 1: Adaptively subdivide coarse visual-only road/ground/kerb GMTs
    # so baked shadows have crisp ~1.5-2.5 m vertex resolution with zero seams.
    # Physical/timing GMTs are never subdivided so physics/HAT stay untouched.
    if subdivide_max_edge and subdivide_max_edge > 0.0:
        for row in receiver_rows:
            if (not row.get("physical")
                    and not row.get("timing")
                    and _is_subdividable_surface(row.get("_meta"), row)):
                gp = os.path.join(gmt_dir, row["gmt"])
                ch, _ov, _nv = subdivide_visual_gtr2_gmt(
                    gp, max_edge=subdivide_max_edge, allow_faces=True,
                )
                if ch:
                    stats["subdivided_gmts"] += 1

    # Step 2: Load all receiver vertices and project to sun-space (u, v, d).
    rec_records = []  # list of (gmt_path, parsed_meshes_slice_info)
    ru_list = []
    rv_list = []
    rd_list = []
    rfacing_list = []
    rext_only_list = []
    rgid_list = []

    gmt_id_map = {}
    next_gid = 0
    total_verts = 0
    up_fallback = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    for row in receiver_rows:
        gp = os.path.join(gmt_dir, row["gmt"])
        parsed = _parse_gtr2_gmt(gp)
        if not parsed or not parsed["meshes"]:
            continue
        low = row["gmt"].lower()
        gid = gmt_id_map.get(low)
        if gid is None:
            gid = next_gid
            gmt_id_map[low] = gid
            next_gid += 1
        ext_only = _is_external_only_receiver(row.get("_meta"), row, is_tree_fn)
        mesh_slices = []
        for m in parsed["meshes"]:
            pos = m["pos"]
            norm = m["norm"]
            nv = len(pos)
            u = pos @ u_axis
            v = pos @ v_axis
            d = pos @ s_axis
            # Sanitize & unit-normalize vertex normals (some AC meshes contain
            # NaN or unnormalized normals that would otherwise poison shade).
            finite = np.all(np.isfinite(norm), axis=1)
            safe_raw = np.where(finite[:, None], norm, np.float32(0.0))
            nlen = np.linalg.norm(safe_raw, axis=1)
            valid_n = finite & (nlen > 1e-6)
            safe_norm = np.where(
                valid_n[:, None],
                safe_raw / np.maximum(nlen[:, None], np.float32(1e-6)),
                up_fallback,
            )
            ndotl = safe_norm @ s_axis
            # On solid opaque surfaces (guardrails, walls, barriers, buildings),
            # GTR2's real-time directional light already drops to 0 (ambient-only)
            # whenever ndotl <= 0, so baked shadows must fade out via ``facing``
            # to avoid double-darkening already-shaded back-facing sides.
            facing = np.clip(ndotl / np.float32(0.20), np.float32(0.0), np.float32(1.0)).astype(np.float32)
            start = total_verts
            total_verts += nv
            ru_list.append(u)
            rv_list.append(v)
            rd_list.append(d)
            rfacing_list.append(facing)
            rext_only_list.append(np.full(nv, ext_only, dtype=bool))
            rgid_list.append(np.full(nv, gid, dtype=np.int32))
            mesh_slices.append((m["voff"], nv, start, total_verts))
        rec_records.append((gp, mesh_slices))

    if total_verts == 0:
        return stats

    stats["receivers"] = len(rec_records)
    stats["verts_total"] = total_verts

    ru = np.concatenate(ru_list)
    rv = np.concatenate(rv_list)
    rd = np.concatenate(rd_list)
    rfacing = np.concatenate(rfacing_list)
    rext_only = np.concatenate(rext_only_list)
    rgid = np.concatenate(rgid_list)

    # Bin receiver points into 2D sun-space cells of size GRID_CELL_SIZE.
    inv_cell = 1.0 / GRID_CELL_SIZE
    rcu = np.floor(ru * inv_cell).astype(np.int64)
    rcv = np.floor(rv * inv_cell).astype(np.int64)
    rkeys = (rcu << 32) ^ (rcv & 0xFFFFFFFF)
    order = np.argsort(rkeys)
    skeys = rkeys[order]
    ukeys, starts, counts = np.unique(skeys, return_index=True, return_counts=True)

    # Sorted arrays for contiguous cache-friendly cell access.
    ru_s = ru[order]
    rv_s = rv[order]
    rd_s = rd[order]
    rfacing_s = rfacing[order]
    rext_only_s = rext_only[order]
    rgid_s = rgid[order]

    cell_info = {}
    for k, s, c in zip(ukeys, starts, counts):
        e = int(s + c)
        si = int(s)
        cell_info[int(k)] = (si, e, float(np.min(rd_s[si:e])))

    # 5-tap soft shadow occlusion buffers (in sorted receiver order), split
    # between external casters (cgid != rgid) and self-occlusion (cgid == rgid).
    n_taps = len(SOFT_TAPS)
    occ_other = np.zeros((n_taps, total_verts), dtype=bool)
    occ_self = np.zeros((n_taps, total_verts), dtype=bool)
    tap_du = np.array([t[0] for t in SOFT_TAPS], dtype=np.float32)
    tap_dv = np.array([t[1] for t in SOFT_TAPS], dtype=np.float32)

    alpha_cache = {}
    maps_lookup = {}
    if os.path.isdir(maps_dir):
        for fn in os.listdir(maps_dir):
            maps_lookup[fn.lower()] = os.path.join(maps_dir, fn)

    def _get_alpha_map(dds_low):
        if not dds_low:
            return None
        if dds_low in alpha_cache:
            return alpha_cache[dds_low]
        p = maps_lookup.get(dds_low)
        amap = load_dds_alpha(p) if p else None
        alpha_cache[dds_low] = amap
        if amap is not None:
            stats["alpha_textures"] += 1
        return amap

    # Step 3: Raycast all caster meshes against occupied sun-space receiver cells.
    pad = SOFT_TAP_RADIUS + 0.05
    casters_used = 0
    for row in caster_rows:
        gp = os.path.join(gmt_dir, row["gmt"])
        parsed = _parse_gtr2_gmt(gp)
        if not parsed or not parsed["meshes"]:
            continue
        casters_used += 1
        low = row["gmt"].lower()
        cgid = gmt_id_map.get(low, -1)
        meta = row.get("_meta") or {}
        is_at = bool(meta.get("alpha_test"))
        rf2_mat = meta.get("rf2_material") or ""
        alpha_ref = int(cutouts_map.get(rf2_mat, 128)) if is_at else 0

        for m in parsed["meshes"]:
            pos = m["pos"]
            tris = m["tris"]
            if len(tris) == 0:
                continue
            cu_v = pos @ u_axis
            cv_v = pos @ v_axis
            cd_v = pos @ s_axis

            # Quick mesh-level cell overlap check.
            m_cu0 = int(math.floor((float(np.min(cu_v)) - pad) * inv_cell))
            m_cu1 = int(math.floor((float(np.max(cu_v)) + pad) * inv_cell))
            m_cv0 = int(math.floor((float(np.min(cv_v)) - pad) * inv_cell))
            m_cv1 = int(math.floor((float(np.max(cv_v)) + pad) * inv_cell))

            hit_cells = []
            for cx in range(m_cu0, m_cu1 + 1):
                cx_sh = cx << 32
                for cy in range(m_cv0, m_cv1 + 1):
                    info = cell_info.get(cx_sh ^ (cy & 0xFFFFFFFF))
                    if info is not None:
                        hit_cells.append((cx, cy, info[0], info[1], info[2]))
            if not hit_cells:
                continue

            i0, i1, i2 = tris[:, 0], tris[:, 1], tris[:, 2]
            u0, u1, u2 = cu_v[i0], cu_v[i1], cu_v[i2]
            v0, v1, v2 = cv_v[i0], cv_v[i1], cv_v[i2]
            d0, d1, d2 = cd_v[i0], cd_v[i1], cd_v[i2]

            e0u = u1 - u0
            e0v = v1 - v0
            e1u = u2 - u0
            e1v = v2 - v0
            det = e0u * e1v - e0v * e1u
            valid = np.abs(det) > 1e-6
            if not np.any(valid):
                continue

            u0, v0, d0 = u0[valid], v0[valid], d0[valid]
            u1, v1, d1 = u1[valid], v1[valid], d1[valid]
            u2, v2, d2 = u2[valid], v2[valid], d2[valid]
            e0u, e0v = e0u[valid], e0v[valid]
            e1u, e1v = e1u[valid], e1v[valid]
            inv_det = (1.0 / det[valid]).astype(np.float32)
            dd1 = d1 - d0
            dd2 = d2 - d0

            t_umin = np.minimum(np.minimum(u0, u1), u2) - pad
            t_umax = np.maximum(np.maximum(u0, u1), u2) + pad
            t_vmin = np.minimum(np.minimum(v0, v1), v2) - pad
            t_vmax = np.maximum(np.maximum(v0, v1), v2) + pad
            t_dmax = np.maximum(np.maximum(d0, d1), d2)

            t_cu0 = np.floor(t_umin * inv_cell).astype(np.int64)
            t_cu1 = np.floor(t_umax * inv_cell).astype(np.int64)
            t_cv0 = np.floor(t_vmin * inv_cell).astype(np.int64)
            t_cv1 = np.floor(t_vmax * inv_cell).astype(np.int64)

            amap = _get_alpha_map(m["diffuse_dds"]) if is_at else None
            if amap is not None:
                uv0_arr = m["uv0"]
                tu0 = uv0_arr[i0[valid], 0]
                tv0 = uv0_arr[i0[valid], 1]
                dtu1 = uv0_arr[i1[valid], 0] - tu0
                dtv1 = uv0_arr[i1[valid], 1] - tv0
                dtu2 = uv0_arr[i2[valid], 0] - tu0
                dtv2 = uv0_arr[i2[valid], 1] - tv0
                ah, aw = amap.shape

            for cx, cy, p_start, p_end, c_min_d in hit_cells:
                is_self = rgid_s[p_start:p_end] == cgid
                ext_cell = rext_only_s[p_start:p_end]
                sunlit_solid = (~ext_cell) & (rfacing_s[p_start:p_end] > np.float32(0.0))
                can_other_t0 = (~is_self) & (ext_cell | sunlit_solid)
                can_other_tN = (~is_self) & sunlit_solid
                can_self_base = is_self & sunlit_solid
                if not (np.any(can_other_t0) or np.any(can_self_base)):
                    continue

                t_sel = np.nonzero(
                    (t_cu0 <= cx) & (t_cu1 >= cx)
                    & (t_cv0 <= cy) & (t_cv1 >= cy)
                    & (t_dmax > c_min_d + OTHER_MESH_BIAS)
                )[0]
                if len(t_sel) == 0:
                    continue

                p_ru = ru_s[p_start:p_end]
                p_rv = rv_s[p_start:p_end]
                p_rd = rd_s[p_start:p_end]
                p_bias = np.where(
                    is_self, np.float32(SAME_MESH_BIAS), np.float32(OTHER_MESH_BIAS)
                )

                nt = len(t_sel)
                np_cell = p_end - p_start
                t_step = max(1, PAIR_CHUNK_BUDGET // max(1, np_cell))

                for ti0 in range(0, nt, t_step):
                    ts = t_sel[ti0:ti0 + t_step]
                    su0 = u0[ts][:, None]
                    sv0 = v0[ts][:, None]
                    sd0 = d0[ts][:, None]
                    se0u = e0u[ts][:, None]
                    se0v = e0v[ts][:, None]
                    se1u = e1u[ts][:, None]
                    se1v = e1v[ts][:, None]
                    sinv = inv_det[ts][:, None]
                    sdd1 = dd1[ts][:, None]
                    sdd2 = dd2[ts][:, None]

                    for tap_i in range(n_taps):
                        oo = occ_other[tap_i, p_start:p_end]
                        os_ = occ_self[tap_i, p_start:p_end]
                        # External-only foliage/grass/cutout receivers use the
                        # center tap (tap 0) only — they are already finely
                        # scattered and skip 4x redundant penumbra work.
                        can_o = can_other_t0 if tap_i == 0 else can_other_tN
                        active = (can_o & (~oo)) | (can_self_base & (~oo) & (~os_))
                        if not np.any(active):
                            continue
                        a_idx = np.nonzero(active)[0]
                        pu = (p_ru[a_idx] + tap_du[tap_i])[None, :] - su0
                        pv = (p_rv[a_idx] + tap_dv[tap_i])[None, :] - sv0
                        w1 = (pu * se1v - pv * se1u) * sinv
                        w2 = (se0u * pv - se0v * pu) * sinv
                        inside = (w1 >= -1e-4) & (w2 >= -1e-4) & (w1 + w2 <= 1.0001)
                        if not np.any(inside):
                            continue
                        dhit = sd0 + w1 * sdd1 + w2 * sdd2
                        hit = inside & (dhit > (p_rd[a_idx] + p_bias[a_idx])[None, :])
                        if not np.any(hit):
                            continue
                        if amap is not None:
                            hi_t, hi_p = np.nonzero(hit)
                            gt_idx = ts[hi_t]
                            bw1 = w1[hi_t, hi_p]
                            bw2 = w2[hi_t, hi_p]
                            su = tu0[gt_idx] + bw1 * dtu1[gt_idx] + bw2 * dtu2[gt_idx]
                            sv = tv0[gt_idx] + bw1 * dtv1[gt_idx] + bw2 * dtv2[gt_idx]
                            px = np.floor((su % 1.0) * aw).astype(np.int32) % aw
                            py = np.floor((sv % 1.0) * ah).astype(np.int32) % ah
                            opaque = amap[py, px] >= alpha_ref
                            if not np.any(opaque):
                                continue
                            occ_local = a_idx[np.unique(hi_p[opaque])]
                        else:
                            occ_local = a_idx[np.any(hit, axis=0)]
                        is_s_hit = is_self[occ_local]
                        other_hits = occ_local[~is_s_hit]
                        self_hits = occ_local[is_s_hit]
                        if len(other_hits):
                            occ_other[tap_i, p_start + other_hits] = True
                        if len(self_hits):
                            occ_self[tap_i, p_start + self_hits] = True

    stats["casters"] = casters_used

    # Combine external and self occlusion per tap, then unsort to receiver order.
    # Solid opaque surfaces (guardrails, walls, barriers, buildings, road/ground)
    # scale baked occlusion by ``rfacing_s`` (0 when ndotl <= 0) so back-facing
    # sides that GTR2 already shades via max(0, N.L)=0 are never double-darkened.
    # Two-sided foliage/grass/alpha-tested fences (rext_only_s) apply external
    # tap-0 occlusion directly so they darken cleanly under bridges/stands/trees.
    eff_occ_s = np.zeros(total_verts, dtype=np.float32)
    for tap_i in range(n_taps):
        eff_occ_s += np.where(
            occ_other[tap_i] | occ_self[tap_i],
            rfacing_s,
            np.float32(0.0),
        )
    eff_occ_s *= np.float32(1.0 / n_taps)
    eff_occ_s = np.where(
        rext_only_s,
        occ_other[0].astype(np.float32),
        eff_occ_s,
    )

    eff_occ = np.empty(total_verts, dtype=np.float32)
    eff_occ[order] = eff_occ_s

    shade = np.float32(1.0) - np.float32(shadow_darkness) * eff_occ
    shadowed_mask = shade < np.float32(0.995)
    stats["verts_shadowed"] = int(np.sum(shadowed_mask))

    # Step 4: Write darkened TVertex.dcolor RGB (preserving alpha) back to receiver GMTs.
    for gp, mesh_slices in rec_records:
        needs_write = any(
            bool(np.any(shadowed_mask[s:e])) for _voff, _nv, s, e in mesh_slices
        )
        if not needs_write:
            continue
        with open(gp, "rb") as f:
            buf = bytearray(f.read())
        for voff, nv, s, e in mesh_slices:
            if not np.any(shadowed_mask[s:e]):
                continue
            sh = shade[s:e][:, None]
            view = np.frombuffer(
                buf, dtype=np.uint8, offset=voff, count=nv * gmt_gtr2.GTR2_VERTEX_SIZE
            ).reshape(nv, gmt_gtr2.GTR2_VERTEX_SIZE)
            rgb = view[:, 24:27].astype(np.float32) * sh
            view[:, 24:27] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
        with open(gp, "wb") as f:
            f.write(buf)

    return stats
