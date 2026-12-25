"""Deterministic, boundary-preserving mesh coarsening for Blender stage.

Runs inside Blender (Stage 6, before ``split_node``) using Blender's C++
Quadric Error Metric (QEM) ``DECIMATE`` modifier in ``COLLAPSE`` mode:

  - Controlled by ``mesh_coarsening`` in ``[0.0, 1.0]`` (0.0 disables).
  - Welds KN5-duplicated vertices at UV seams and hard creases while
    preserving per-corner UVs and custom AC split normals, so flat-shaded
    scenery and roads decimate cleanly instead of appearing 100% boundary.
  - Pins all true open boundary / non-manifold vertices (chunk borders and
    billboard quad edges) via a vertex group so adjacent track chunks stay
    watertight and tree/grass billboard cards remain intact.
  - Preserves UV seams and detected sharp creases via ``delimit``.
  - Applies role-specific target ratios so physical roads/kerbs and decals
    stay conservative while visual terrain and scenery reduce more strongly.
"""
import math

# Meshes below this triangle count (signs, posts, single cards, tiny props)
# save negligible memory and are left untouched.
MIN_TRIS = 64

# Target collapse ratio at mesh_coarsening == 1.0 (strongest safe coarsening
# where major track geometry, UVs, and chunk seams remain intact).
ROLE_MIN_RATIO = {
    "road_physical": 0.50,       # drivable physical meshes, visual+physical roads, decals
    "track_visual": 0.40,        # non-physical visual road/verge/grass/gravel surfaces
    "collision_offtrack": 0.35,  # invisible off-track & wall collision shells
    "scenery": 0.25,             # hills, buildings, grandstands, props
}

# Surface keywords (matched against AC surface name) treated as off-track or
# wall collision when render=False and physical=True. Any unknown physical
# surface defaults to the safer ``road_physical`` tier.
OFFTRACK_SURFACE_TOKENS = (
    "GRASS", "SAND", "GRAVEL", "DIRT", "WALL", "FENCE",
    "BARRIER", "TERRAIN", "SOIL", "MUD", "SNOW", "NOCUT",
)

# Dot-product threshold below which an edge between two faces with different
# AC loop normals is marked sharp (approx. 8 degrees).
SHARP_NORMAL_DOT = 0.99

# Welding distance in metres for collapsing KN5 seam-duplicate vertices.
WELD_DIST = 1e-4

# Billboard / foliage card thinning configuration (for disconnected ksGrass /
# ksTree card clusters that boundary-pinned edge collapse leaves untouched).
BILLBOARD_MIN_COMPS = 16
BILLBOARD_MIN_SMALL_FRAC = 0.70
BILLBOARD_WELD_DECIMALS = 2  # 1 cm position quantization to group crossed cards

# (min_keep_ratio_at_c1, max_tris_per_component)
BILLBOARD_ROLES = {
    "grass_cards": (0.30, 16),   # ksGrass: keep 100% -> 30% (up to -70%)
    "tree_cards": (0.50, 128),   # ksTree:  keep 100% -> 50% (up to -50%)
}


def validate_coarsening(value):
    """Validate normalized mesh_coarsening in [0.0, 1.0] and return float."""
    val = float(value)
    if not math.isfinite(val) or not (0.0 <= val <= 1.0):
        raise ValueError(
            "mesh_coarsening must be between 0.0 and 1.0, got %r" % (value,)
        )
    return val


def classify_mesh_role(row, ntris=None):
    """Return the coarsening role for a material_map mesh row, or None to skip."""
    if row is None:
        return None
    tris = int(row.get("tris", 0) if ntris is None else ntris)
    if tris < MIN_TRIS:
        return None
    if row.get("backdrop") or row.get("timing"):
        return None
    render = bool(row.get("render", True))
    physical = bool(row.get("physical", False))
    if not render and not physical:
        return None
    if physical:
        if not render:
            surf = str(row.get("surface") or "").upper()
            if any(tok in surf for tok in OFFTRACK_SURFACE_TOKENS):
                return "collision_offtrack"
        return "road_physical"
    if row.get("decal"):
        return "road_physical"
    if row.get("track_surface"):
        return "track_visual"
    return "scenery"


def coarsen_ratio(coarsening, role):
    """Map mesh_coarsening in [0.0, 1.0] and role to a Blender DECIMATE ratio."""
    c = validate_coarsening(coarsening)
    if c == 0.0 or role is None:
        return 1.0
    min_ratio = ROLE_MIN_RATIO.get(role)
    if min_ratio is None:
        return 1.0
    return round(1.0 - c * (1.0 - min_ratio), 6)


def classify_billboard_role(row, ntris=None):
    """Return a billboard thinning role for ksGrass/ksTree meshes, else None."""
    if row is None:
        return None
    tris = int(row.get("tris", 0) if ntris is None else ntris)
    if tris < MIN_TRIS:
        return None
    if not row.get("render", True) or row.get("physical"):
        return None
    if row.get("backdrop") or row.get("decal") or row.get("timing"):
        return None
    shader = str(row.get("shader") or "")
    if shader == "ksGrass":
        return "grass_cards"
    if shader == "ksTree":
        return "tree_cards"
    return None


def billboard_keep_ratio(coarsening, billboard_role):
    """Map mesh_coarsening in [0.0, 1.0] to fraction of foliage cards kept."""
    c = validate_coarsening(coarsening)
    if c == 0.0 or billboard_role not in BILLBOARD_ROLES:
        return 1.0
    min_keep, _max_comp = BILLBOARD_ROLES[billboard_role]
    return round(1.0 - c * (1.0 - min_keep), 6)


def _part1by1(n):
    """Spread lower 16 bits of n into even bit positions for 2D Morton coding."""
    n &= 0xFFFF
    n = (n | (n << 8)) & 0x00FF00FF
    n = (n | (n << 4)) & 0x0F0F0F0F
    n = (n | (n << 2)) & 0x33333333
    n = (n | (n << 1)) & 0x55555555
    return n


def _morton2d(x, z):
    return _part1by1(x) | (_part1by1(z) << 1)


def thin_billboard_cards(verts, uvs, faces, normals, keep_ratio,
                         max_comp_tris=128):
    """Deterministically thin disconnected foliage card components in space.

    Groups triangles into connected components by quantized 3D vertex position
    (so crossed X-cards and multi-quad tree canopies stay together), sorts
    eligible small components along a 2D horizontal Morton (Z-order) curve, and
    keeps ``keep_ratio`` of them via a Bresenham accumulator for uniform spatial
    density without bald patches.

    Returns ``(out_verts, out_uvs, out_faces, out_normals)`` if triangle count
    decreased, otherwise the original ``(verts, uvs, faces, normals)``.
    """
    ntri = len(faces)
    if keep_ratio >= 0.9999 or keep_ratio <= 0.0 or ntri < MIN_TRIS:
        return verts, uvs, faces, normals

    # Union-Find over faces sharing any quantized vertex position (1 cm).
    parent = list(range(ntri))
    vmap = {}
    dec = BILLBOARD_WELD_DECIMALS
    for t, (a, b, c) in enumerate(faces):
        for vi in (a, b, c):
            vx, vy, vz = verts[vi]
            key = (round(vx, dec), round(vy, dec), round(vz, dec))
            prev = vmap.get(key)
            if prev is None:
                vmap[key] = t
            else:
                ra = prev
                while parent[ra] != ra:
                    parent[ra] = parent[parent[ra]]
                    ra = parent[ra]
                rb = t
                while parent[rb] != rb:
                    parent[rb] = parent[parent[rb]]
                    rb = parent[rb]
                if ra != rb:
                    parent[rb] = ra

    comps = {}
    for t in range(ntri):
        r = t
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        lst = comps.get(r)
        if lst is None:
            comps[r] = [t]
        else:
            lst.append(t)

    small_comps = []
    large_comps = []
    small_tris = 0
    for f_list in comps.values():
        if len(f_list) <= max_comp_tris:
            small_comps.append(f_list)
            small_tris += len(f_list)
        else:
            large_comps.append(f_list)

    if (len(small_comps) < BILLBOARD_MIN_COMPS
            or small_tris < ntri * BILLBOARD_MIN_SMALL_FRAC):
        return verts, uvs, faces, normals

    # Compute component centroids (AC world coordinates: X/Z horizontal, Y up).
    centroids = []
    min_x = min_z = float("inf")
    max_x = max_z = float("-inf")
    for f_list in small_comps:
        sx = sy = sz = 0.0
        cnt = len(f_list) * 3
        for t in f_list:
            a, b, c = faces[t]
            va, vb, vc = verts[a], verts[b], verts[c]
            sx += va[0] + vb[0] + vc[0]
            sy += va[1] + vb[1] + vc[1]
            sz += va[2] + vb[2] + vc[2]
        cx, cy, cz = sx / cnt, sy / cnt, sz / cnt
        if cx < min_x:
            min_x = cx
        if cx > max_x:
            max_x = cx
        if cz < min_z:
            min_z = cz
        if cz > max_z:
            max_z = cz
        centroids.append((cx, cy, cz, f_list[0], f_list))

    span_x = (max_x - min_x) or 1.0
    span_z = (max_z - min_z) or 1.0
    scale_x = 65535.0 / span_x
    scale_z = 65535.0 / span_z

    order = [
        (
            _morton2d(int((cx - min_x) * scale_x), int((cz - min_z) * scale_z)),
            round(cy, 2),
            first_t,
            f_list,
        )
        for cx, cy, cz, first_t, f_list in centroids
    ]
    order.sort(key=lambda item: (item[0], item[1], item[2]))

    kept_face_mask = [False] * ntri
    for f_list in large_comps:
        for t in f_list:
            kept_face_mask[t] = True

    acc = 0.0
    kept_small = 0
    for _m, _y, _ft, f_list in order:
        acc += keep_ratio
        if acc >= 1.0 - 1e-9:
            acc -= 1.0
            kept_small += 1
            for t in f_list:
                kept_face_mask[t] = True

    if kept_small == 0 or kept_small >= len(small_comps):
        return verts, uvs, faces, normals

    has_uvs = bool(uvs) and len(uvs) == len(verts)
    has_normals = bool(normals) and len(normals) == len(verts)
    remap = {}
    out_verts = []
    out_uvs = [] if has_uvs else uvs
    out_normals = [] if has_normals else None
    out_faces = []

    for t, keep in enumerate(kept_face_mask):
        if not keep:
            continue
        face = []
        for vi in faces[t]:
            ni = remap.get(vi)
            if ni is None:
                ni = remap[vi] = len(out_verts)
                out_verts.append(verts[vi])
                if has_uvs:
                    out_uvs.append(uvs[vi])
                if has_normals:
                    out_normals.append(normals[vi])
            face.append(ni)
        out_faces.append(tuple(face))

    if not out_faces or len(out_faces) >= ntri:
        return verts, uvs, faces, normals
    return out_verts, out_uvs, out_faces, out_normals


def coarsen_geometry(verts, uvs, faces, normals, ratio, preserve_uvs=True,
                     preserve_normals=True, weld_dist=WELD_DIST):
    """Decimate one triangle mesh in Blender while pinning open boundaries.

    Args:
        verts: list of ``(x, y, z)`` positions.
        uvs: list of ``(u, v)`` coordinates matching ``verts`` (or None/empty).
        faces: list of ``(a, b, c)`` triangle vertex index tuples.
        normals: list of ``(nx, ny, nz)`` per-vertex normals matching ``verts``
            (or None).
        ratio: Blender ``DECIMATE`` target ratio in ``(0.0, 1.0)``.
        preserve_uvs: keep per-corner UVs and delimit collapses at UV seams.
        preserve_normals: preserve custom AC split normals and mark sharp creases.
        weld_dist: distance for welding coincident seam vertices before boundary
            detection.

    Returns:
        ``(out_verts, out_uvs, out_faces, out_normals)`` if triangle count
        decreased, otherwise the original ``(verts, uvs, faces, normals)``.
    """
    if ratio >= 0.9999 or len(faces) < MIN_TRIS:
        return verts, uvs, faces, normals

    import bpy
    import bmesh
    from mathutils import Vector

    orig_ntris = len(faces)
    has_uvs = bool(uvs) and len(uvs) == len(verts)
    has_normals = bool(preserve_normals and normals and len(normals) == len(verts))

    me = bpy.data.meshes.new("_coarsen_tmp")
    ob = None
    ev = None
    em = None
    try:
        me.from_pydata(verts, [], faces)
        me.validate(verbose=False)
        if len(me.polygons) < MIN_TRIS:
            return verts, uvs, faces, normals

        # Attach UV layer before welding so bmesh keeps per-corner UVs across
        # UV seams when coincident vertices merge.
        if has_uvs:
            uv_layer = me.uv_layers.new(name="UVMap")
            nloops = len(me.loops)
            lv = [0] * nloops
            me.loops.foreach_get("vertex_index", lv)
            uvflat = [0.0] * (nloops * 2)
            for i, vi in enumerate(lv):
                u, v = uvs[vi]
                uvflat[i * 2] = u
                uvflat[i * 2 + 1] = v
            uv_layer.data.foreach_set("uv", uvflat)

        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            n_layer = None
            if has_normals and len(bm.verts) == len(normals):
                n_layer = bm.loops.layers.float_vector.new("_ac_nrm")
                for f in bm.faces:
                    f.smooth = True
                    for loop in f.loops:
                        loop[n_layer] = normals[loop.vert.index]

            if weld_dist > 0.0:
                bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=weld_dist)

            bm.verts.index_update()
            bm.edges.ensure_lookup_table()

            # Pin every vertex incident to an open boundary or non-manifold edge.
            boundary_v = set()
            has_sharp = False
            for e in bm.edges:
                lf = e.link_faces
                if len(lf) != 2:
                    boundary_v.add(e.verts[0].index)
                    boundary_v.add(e.verts[1].index)
                elif n_layer is not None:
                    # Mark edges whose pre-weld AC normals disagree as sharp so
                    # DECIMATE preserves architectural creases and kerb steps.
                    v0 = e.verts[0]
                    n0 = n1 = None
                    for l in lf[0].loops:
                        if l.vert == v0:
                            n0 = l[n_layer]
                            break
                    for l in lf[1].loops:
                        if l.vert == v0:
                            n1 = l[n_layer]
                            break
                    if n0 is not None and n1 is not None:
                        if Vector(n0).dot(Vector(n1)) < SHARP_NORMAL_DOT:
                            e.smooth = False
                            has_sharp = True

            nverts = len(bm.verts)
            if nverts == 0 or len(boundary_v) >= nverts:
                return verts, uvs, faces, normals

            loop_nrms = None
            if n_layer is not None:
                loop_nrms = [
                    tuple(loop[n_layer])
                    for f in bm.faces
                    for loop in f.loops
                ]
                bm.loops.layers.float_vector.remove(n_layer)

            bm.to_mesh(me)
        finally:
            bm.free()

        if loop_nrms is not None and len(loop_nrms) == len(me.loops):
            me.use_auto_smooth = True
            me.normals_split_custom_set(loop_nrms)

        ob = bpy.data.objects.new("_coarsen_tmp", me)
        bpy.context.collection.objects.link(ob)

        if boundary_v:
            interior = [i for i in range(len(me.vertices)) if i not in boundary_v]
            if not interior:
                return verts, uvs, faces, normals
            vg = ob.vertex_groups.new(name="_interior")
            vg.add(interior, 1.0, "REPLACE")

        mod = ob.modifiers.new("Decimate", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = float(ratio)
        mod.use_collapse_triangulate = True
        if boundary_v:
            mod.vertex_group = "_interior"
            mod.vertex_group_factor = 1.0
        delimit = set()
        if preserve_uvs and me.uv_layers:
            delimit.add("UV")
        if has_sharp:
            delimit.add("SHARP")
        if delimit:
            mod.delimit = delimit

        deps = bpy.context.evaluated_depsgraph_get()
        ev = ob.evaluated_get(deps)
        em = ev.to_mesh()

        # Count output triangles (fanning any unexpected >3-gon defensively).
        out_ntris = sum(max(0, len(p.loop_indices) - 2) for p in em.polygons)
        if out_ntris == 0 or out_ntris >= orig_ntris:
            return verts, uvs, faces, normals

        if has_normals:
            em.calc_normals_split()

        uv_data = em.uv_layers[0].data if (has_uvs and em.uv_layers) else None
        em_verts = em.vertices
        em_loops = em.loops

        out_verts = []
        out_uvs = []
        out_normals = [] if has_normals else None
        out_faces = []
        corner_map = {}

        for poly in em.polygons:
            lidx = poly.loop_indices
            n = len(lidx)
            if n < 3:
                continue
            ring = []
            for li in lidx:
                loop = em_loops[li]
                vi = loop.vertex_index
                if uv_data is not None:
                    u, v = uv_data[li].uv
                    uv_t = (float(u), float(v))
                    uv_k = (round(uv_t[0], 5), round(uv_t[1], 5))
                else:
                    uv_t = (0.0, 0.0)
                    uv_k = None
                if has_normals:
                    no = loop.normal
                    n_t = (float(no.x), float(no.y), float(no.z))
                    n_k = (round(n_t[0], 4), round(n_t[1], 4), round(n_t[2], 4))
                else:
                    n_t = None
                    n_k = None
                key = (vi, uv_k, n_k)
                idx = corner_map.get(key)
                if idx is None:
                    idx = corner_map[key] = len(out_verts)
                    co = em_verts[vi].co
                    out_verts.append((float(co.x), float(co.y), float(co.z)))
                    out_uvs.append(uv_t)
                    if has_normals:
                        out_normals.append(n_t)
                ring.append(idx)
            a = ring[0]
            for j in range(1, n - 1):
                b, c = ring[j], ring[j + 1]
                if a != b and b != c and c != a:
                    out_faces.append((a, b, c))

        if not out_faces or len(out_faces) >= orig_ntris:
            return verts, uvs, faces, normals
        return out_verts, out_uvs, out_faces, out_normals
    finally:
        if ev is not None and em is not None:
            ev.to_mesh_clear()
        if ob is not None:
            bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.meshes.remove(me, do_unlink=True)


def apply_face_repairs(verts, uvs, faces, normals, drop_faces=None, flip_faces=None):
    """Apply per-triangle drops and winding/normal flips before Blender export.

    ``drop_faces`` removes exact duplicate triangles; ``flip_faces`` reverses
    triangle winding ``(a, b, c) -> (a, c, b)`` and negates vertex normals for
    those triangles, duplicating any vertex shared with unflipped faces so
    neighbouring unflipped triangles keep their original normals.
    """
    drop_set = set(drop_faces) if drop_faces else set()
    flip_set = set(flip_faces) - drop_set if flip_faces else set()
    if not drop_set and not flip_set:
        return verts, uvs, faces, normals

    out_verts = list(verts)
    out_uvs = list(uvs) if uvs is not None else None
    out_norms = list(normals) if normals is not None else None

    kept_unflipped_verts = set()
    if flip_set and out_norms is not None:
        for ti, f in enumerate(faces):
            if ti not in drop_set and ti not in flip_set:
                kept_unflipped_verts.update(f)

    flipped_clone = {}
    negated_inplace = set()
    out_faces = []
    for ti, (a, b, c) in enumerate(faces):
        if ti in drop_set:
            continue
        if ti in flip_set:
            if out_norms is not None:
                remapped = []
                for vi in (a, c, b):
                    if vi in kept_unflipped_verts:
                        new_vi = flipped_clone.get(vi)
                        if new_vi is None:
                            new_vi = len(out_verts)
                            out_verts.append(out_verts[vi])
                            if out_uvs is not None:
                                out_uvs.append(out_uvs[vi])
                            nx, ny, nz = out_norms[vi]
                            out_norms.append((-nx, -ny, -nz))
                            flipped_clone[vi] = new_vi
                        remapped.append(new_vi)
                    else:
                        if vi not in negated_inplace:
                            nx, ny, nz = out_norms[vi]
                            out_norms[vi] = (-nx, -ny, -nz)
                            negated_inplace.add(vi)
                        remapped.append(vi)
                out_faces.append(tuple(remapped))
            else:
                out_faces.append((a, c, b))
        else:
            out_faces.append((a, b, c))
    return out_verts, out_uvs, out_faces, out_norms


def split_double_sided_faces(verts, uvs, faces, normals=None):
    """Clone shared vertices on opposite-winding duplicate faces before Blender import.

    AC foliage/billboard/fence meshes (such as ``ksTree`` cards) often store a
    double-sided card as two triangles sharing the exact same 3 vertex indices
    in opposite winding order, ``(a, b, c)`` and ``(c, b, a)``. Blender's
    ``Mesh.from_pydata`` + ``Mesh.validate`` forbids two polygons sharing an
    unordered vertex set ``{a, b, c}`` and deletes half the triangles — often
    keeping the front winding on one half of a quad and the back winding on the
    other half, causing back-face culling to slice trees diagonally in two.

    Allocating one cloned back-side copy per referenced vertex preserves both
    sides intact (with identical positions, UVs, and AC vertex normals) while
    cleanly dropping exact same-winding duplicate triangles.
    """
    if not faces:
        return verts, uvs, faces, normals

    seen = {}
    has_dup = False
    for a, b, c in faces:
        if a == b or b == c or c == a:
            has_dup = True
            break
        key = (a, b, c) if a < b < c else tuple(sorted((a, b, c)))
        if key in seen:
            has_dup = True
            break
        seen[key] = True
    if not has_dup:
        return verts, uvs, faces, normals

    out_verts = list(verts)
    out_uvs = list(uvs) if uvs is not None else None
    out_norms = list(normals) if normals is not None else None
    out_faces = []
    # Map sorted (v0, v1, v2) -> bitmask of emitted orientations: 1 (even), 2 (odd).
    emitted = {}
    back_remap = {}

    for a, b, c in faces:
        if a == b or b == c or c == a:
            continue
        key = tuple(sorted((a, b, c)))
        s0, s1, s2 = key
        ori_bit = 1 if (a, b, c) in ((s0, s1, s2), (s1, s2, s0), (s2, s0, s1)) else 2
        mask = emitted.get(key, 0)
        if mask & ori_bit:
            continue
        emitted[key] = mask | ori_bit
        if mask == 0:
            out_faces.append((a, b, c))
        else:
            cloned = []
            for vi in (a, b, c):
                bi = back_remap.get(vi)
                if bi is None:
                    bi = back_remap[vi] = len(out_verts)
                    out_verts.append(out_verts[vi])
                    if out_uvs is not None:
                        out_uvs.append(out_uvs[vi])
                    if out_norms is not None:
                        out_norms.append(out_norms[vi])
                cloned.append(bi)
            out_faces.append(tuple(cloned))
    return out_verts, out_uvs, out_faces, out_norms


# Maximum edge length (metres, world space) for physical HAT ground triangles.
# Kept safely below finalize_track.MAX_TERRAIN_HAT_SPAN (50 m) and
# gmt_gtr2.SLIVER_SPAN_LIMIT (50 m) so coarse AC grass/gravel runoff quads are
# subdivided instead of dropped from collision FaceData (which punched
# invisible holes where cars fell through rendered grass/sand).
MAX_HAT_TRI_EDGE = 40.0
# Skip subdividing corrupted hairline needle slivers (<0.5 m wide) or distant
# background mountain polygons (>500 m) so existing HAT safety guards still
# drop/cull them without multiplying useless triangles.
MIN_SUBDIVIDE_ALTITUDE = 0.5
MAX_SUBDIVIDE_EDGE = 500.0
MAX_SUBDIVIDE_PASSES = 4

HAT_BARRIER_PREFIXES = (
    "cwal_", "twall_", "grdr_", "cmwl_", "cema_",
    "wall_", "twal_", "safer_",
)
HAT_BARRIER_KEYS = ("WALL", "BARRIER", "GUARDRAIL", "TYREWALL", "SAFER", "FENCE")


def is_hat_physical_row(row):
    """Return True for physical non-barrier meshes that become HATTarget=True."""
    if not row or not row.get("physical") or row.get("timing"):
        return False
    rf2_mat = (row.get("rf2_material") or "").lower()
    if rf2_mat.startswith(HAT_BARRIER_PREFIXES):
        return False
    surf = (row.get("surface") or "").upper()
    if any(surf.startswith(k) for k in HAT_BARRIER_KEYS):
        return False
    mesh = (row.get("mesh") or "").lstrip("0123456789").upper()
    if any(mesh.startswith(k) for k in HAT_BARRIER_KEYS):
        return False
    return True


def subdivide_large_triangles(verts, uvs, faces, normals,
                              max_edge=MAX_HAT_TRI_EDGE,
                              max_passes=MAX_SUBDIVIDE_PASSES,
                              min_altitude=MIN_SUBDIVIDE_ALTITUDE,
                              max_subdivide_edge=MAX_SUBDIVIDE_EDGE,
                              linear_matrix=None):
    """Subdivide oversized physical triangles crack-free so all edges stay <= max_edge.

    Uses threshold-edge midpoint subdivision: every edge whose world-space length
    exceeds ``max_edge`` is split at its exact midpoint (interpolating position,
    UVs, and re-normalized vertex normals). Because edge splitting depends only
    on the two endpoint positions, adjacent triangles sharing a long edge split
    it at the exact same midpoint (zero T-junctions, exact winding and plane
    preserved).

    Corrupted hairline slivers (altitude < ``min_altitude``) and giant background
    polygons (longest edge > ``max_subdivide_edge``) are left untouched so
    downstream HAT safety filters still drop or cull them.
    """
    if not faces or max_edge <= 0.0 or max_passes <= 0:
        return verts, uvs, faces, normals

    max_edge_sq = float(max_edge) * float(max_edge)
    max_sub_sq = float(max_subdivide_edge) * float(max_subdivide_edge)
    min_alt = float(min_altitude)

    if linear_matrix is not None:
        m00, m01, m02 = linear_matrix[0][0], linear_matrix[0][1], linear_matrix[0][2]
        m10, m11, m12 = linear_matrix[1][0], linear_matrix[1][1], linear_matrix[1][2]
        m20, m21, m22 = linear_matrix[2][0], linear_matrix[2][1], linear_matrix[2][2]

        def _world_vec(pa, pb):
            dx = pb[0] - pa[0]
            dy = pb[1] - pa[1]
            dz = pb[2] - pa[2]
            return (
                m00 * dx + m01 * dy + m02 * dz,
                m10 * dx + m11 * dy + m12 * dz,
                m20 * dx + m21 * dy + m22 * dz,
            )
    else:
        def _world_vec(pa, pb):
            return (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])

    def _dist_sq(pa, pb):
        vx, vy, vz = _world_vec(pa, pb)
        return vx * vx + vy * vy + vz * vz

    # Fast scan: avoid copying anything when every triangle is already small.
    needs_work = False
    for a, b, c in faces:
        pa, pb, pc = verts[a], verts[b], verts[c]
        e0 = _dist_sq(pa, pb)
        e1 = _dist_sq(pb, pc)
        e2 = _dist_sq(pc, pa)
        longest_sq = max(e0, e1, e2)
        if max_edge_sq < longest_sq <= max_sub_sq:
            needs_work = True
            break
    if not needs_work:
        return verts, uvs, faces, normals

    out_verts = list(verts)
    out_uvs = list(uvs) if uvs is not None else None
    out_norms = list(normals) if normals is not None else None
    cur_faces = list(faces)

    for _pass in range(max_passes):
        mid_cache = {}
        next_faces = []
        split_any = False

        def _midpoint(u, v):
            key = (u, v) if u < v else (v, u)
            idx = mid_cache.get(key)
            if idx is not None:
                return idx
            idx = len(out_verts)
            pu, pv = out_verts[u], out_verts[v]
            out_verts.append((
                (pu[0] + pv[0]) * 0.5,
                (pu[1] + pv[1]) * 0.5,
                (pu[2] + pv[2]) * 0.5,
            ))
            if out_uvs is not None:
                uu, uv = out_uvs[u], out_uvs[v]
                out_uvs.append(((uu[0] + uv[0]) * 0.5, (uu[1] + uv[1]) * 0.5))
            if out_norms is not None:
                nu, nv = out_norms[u], out_norms[v]
                nx, ny, nz = nu[0] + nv[0], nu[1] + nv[1], nu[2] + nv[2]
                nl = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nl > 1e-9:
                    out_norms.append((nx / nl, ny / nl, nz / nl))
                else:
                    out_norms.append(nu)
            mid_cache[key] = idx
            return idx

        for a, b, c in cur_faces:
            pa, pb, pc = out_verts[a], out_verts[b], out_verts[c]
            vab = _world_vec(pa, pb)
            vbc = _world_vec(pb, pc)
            vca = _world_vec(pc, pa)
            e0 = vab[0] * vab[0] + vab[1] * vab[1] + vab[2] * vab[2]
            e1 = vbc[0] * vbc[0] + vbc[1] * vbc[1] + vbc[2] * vbc[2]
            e2 = vca[0] * vca[0] + vca[1] * vca[1] + vca[2] * vca[2]
            longest_sq = max(e0, e1, e2)
            if longest_sq <= max_edge_sq or longest_sq > max_sub_sq:
                next_faces.append((a, b, c))
                continue
            # Check triangle altitude perpendicular to longest edge (world space)
            # so degenerate hairline slivers stay untouched for HAT sliver culling.
            cx = vab[1] * (-vca[2]) - vab[2] * (-vca[1])
            cy = vab[2] * (-vca[0]) - vab[0] * (-vca[2])
            cz = vab[0] * (-vca[1]) - vab[1] * (-vca[0])
            twice_area = math.sqrt(cx * cx + cy * cy + cz * cz)
            longest = math.sqrt(longest_sq)
            if longest <= 1e-9 or (twice_area / longest) < min_alt:
                next_faces.append((a, b, c))
                continue

            s0 = e0 > max_edge_sq
            s1 = e1 > max_edge_sq
            s2 = e2 > max_edge_sq
            count = (1 if s0 else 0) + (1 if s1 else 0) + (1 if s2 else 0)
            split_any = True

            if count == 3:
                mab = _midpoint(a, b)
                mbc = _midpoint(b, c)
                mca = _midpoint(c, a)
                next_faces.append((a, mab, mca))
                next_faces.append((mab, b, mbc))
                next_faces.append((mca, mbc, c))
                next_faces.append((mab, mbc, mca))
            elif count == 2:
                # Cyclically rotate so the unsplit edge is (b, c), preserving winding.
                if not s0:
                    a, b, c = c, a, b
                elif not s2:
                    a, b, c = b, c, a
                mab = _midpoint(a, b)
                mca = _midpoint(c, a)
                next_faces.append((a, mab, mca))
                # Split remaining quad (mab, b, c, mca) along its shorter diagonal.
                if _dist_sq(out_verts[mab], out_verts[c]) <= _dist_sq(out_verts[b], out_verts[mca]):
                    next_faces.append((mab, b, c))
                    next_faces.append((mab, c, mca))
                else:
                    next_faces.append((mab, b, mca))
                    next_faces.append((b, c, mca))
            else:
                # count == 1: cyclically rotate so the split edge is (a, b).
                if s1:
                    a, b, c = b, c, a
                elif s2:
                    a, b, c = c, a, b
                mab = _midpoint(a, b)
                next_faces.append((a, mab, c))
                next_faces.append((mab, b, c))

        cur_faces = next_faces
        if not split_any:
            break

    return out_verts, out_uvs, cur_faces, out_norms


# Stacked flat blended ground/road overlays (grooves, skid marks, cracks,
# fallen leaves, moss). In gMotor 2.0, transparent (0x20) instances sort
# back-to-front by bounding-sphere center distance and write depth; keeping
# overlapping road decals in separate GMTs causes draw-order flips and Z-culling
# as the camera approaches. Merging them per spatial tile in bottom-to-top
# order with strictly increasing vertical lifts keeps their appearance constant
# from every distance and angle.
OVERLAY_BASE_LIFT = 0.010
OVERLAY_STACK_STEP = 0.003
OVERLAY_MIN_UPWARD = 0.8


def is_flat_blended_overlay(row, gradients=(), cutout=(), two_stage_used=()):
    """Return True for rendered non-physical flat alpha-blended ground overlays."""
    if not row or not row.get("render", True):
        return False
    if row.get("physical") or row.get("backdrop"):
        return False
    mat_name = row.get("rf2_material") or ""
    if mat_name in two_stage_used:
        return False
    if row.get("alpha_test") and mat_name in cutout:
        return False
    use_blend = bool(
        (row.get("needs_blend") and not row.get("alpha_test"))
        or (mat_name in gradients)
    )
    if not use_blend:
        return False
    if float(row.get("upward", 0.0)) < OVERLAY_MIN_UPWARD:
        return False
    if float(row.get("lod_in", 0.0)) > 0.0 or float(row.get("lod_out", 0.0)) > 0.0:
        return False
    token = ("%s %s" % (row.get("mesh", ""), row.get("ac_material", ""))).lower()
    if any(w in token for w in ("water", "river", "lake", "pond", "ocean", "stream")):
        return False
    return True


def overlay_layer_priority(row):
    """Bottom-to-top stacking rank for flat blended road/ground overlays.

    Lower rank sits closer to the road and draws first; higher rank lifts
    slightly above it and draws later so upper layers always pass Z-test.
    """
    token = ("%s %s" % (row.get("mesh", ""), row.get("ac_material", ""))).lower()
    if any(w in token for w in ("groove", "rubber", "marbles")):
        return 0
    if any(w in token for w in ("crack", "patch", "tar", "repair")):
        return 1
    if any(w in token for w in ("skid", "brake", "tire", "tyre")):
        return 2
    if any(w in token for w in (
        "leaf", "leaves", "moss", "debris", "dirt", "mud", "sand", "gravel", "oil"
    )):
        return 4
    return 3


def bucket_overlay_layer(verts, uvs, faces, normals, tile_size=250.0):
    """Partition Blender-space overlay geometry into 2D horizontal grid tiles."""
    if not faces:
        return {}
    inv = 1.0 / float(tile_size) if tile_size > 0.0 else 0.0
    buckets = {}
    for a, b, c in faces:
        if a == b or b == c or c == a:
            continue
        if inv > 0.0:
            pa, pb, pc = verts[a], verts[b], verts[c]
            cx = (pa[0] + pb[0] + pc[0]) * (1.0 / 3.0)
            cy = (pa[1] + pb[1] + pc[1]) * (1.0 / 3.0)
            key = (math.floor(cx * inv), math.floor(cy * inv))
        else:
            key = (0, 0)
        buckets.setdefault(key, []).append((a, b, c))

    src_n = normals if normals and len(normals) == len(verts) else None
    out = {}
    for key, tfaces in buckets.items():
        remap = {}
        tv, tu, tf, tn = [], [], [], ([] if src_n is not None else None)
        for a, b, c in tfaces:
            tri = []
            for vi in (a, b, c):
                local = remap.get(vi)
                if local is None:
                    local = remap[vi] = len(tv)
                    tv.append(verts[vi])
                    tu.append(uvs[vi])
                    if src_n is not None:
                        tn.append(src_n[vi])
                tri.append(local)
            tf.append(tuple(tri))
        out[key] = (tv, tu, tf, tn)
    return out


def split_overlay_tile_layers(layers, max_tris=20000, max_verts=60000, _depth=0):
    """Recursively bisect a stacked overlay tile if it exceeds GMT index limits.

    ``layers`` is a list of ``(verts, uvs, faces, normals, tag)`` tuples in
    bottom-to-top order. Spatial bisection keeps overlapping layers together in
    the same sub-tile GMT instead of separating them across different instances.
    """
    total_tris = sum(len(layer[2]) for layer in layers)
    total_verts = sum(len(layer[0]) for layer in layers)
    if (total_tris <= max_tris and total_verts <= max_verts) or _depth >= 6:
        return [layers]

    xs = [v[0] for layer in layers for v in layer[0]]
    ys = [v[1] for layer in layers for v in layer[0]]
    if not xs:
        return [layers]
    span_x = max(xs) - min(xs)
    span_y = max(ys) - min(ys)
    axis = 0 if span_x >= span_y else 1
    mid = 0.5 * (min(xs) + max(xs)) if axis == 0 else 0.5 * (min(ys) + max(ys))

    left_layers, right_layers = [], []
    for verts, uvs, faces, normals, tag in layers:
        src_n = normals if normals and len(normals) == len(verts) else None
        lf, rf = [], []
        for a, b, c in faces:
            cent = (verts[a][axis] + verts[b][axis] + verts[c][axis]) * (1.0 / 3.0)
            if cent <= mid:
                lf.append((a, b, c))
            else:
                rf.append((a, b, c))
        for dst, sub_faces in ((left_layers, lf), (right_layers, rf)):
            if not sub_faces:
                continue
            remap = {}
            tv, tu, tf, tn = [], [], [], ([] if src_n is not None else None)
            for a, b, c in sub_faces:
                tri = []
                for vi in (a, b, c):
                    local = remap.get(vi)
                    if local is None:
                        local = remap[vi] = len(tv)
                        tv.append(verts[vi])
                        tu.append(uvs[vi])
                        if src_n is not None:
                            tn.append(src_n[vi])
                    tri.append(local)
                tf.append(tuple(tri))
            dst.append((tv, tu, tf, tn, tag))

    if not left_layers or not right_layers:
        return [layers]
    return (
        split_overlay_tile_layers(left_layers, max_tris, max_verts, _depth + 1)
        + split_overlay_tile_layers(right_layers, max_tris, max_verts, _depth + 1)
    )


# Geometric backing-wall clipping for GTR2's 16-bit Z-buffer (D3D9Format::D16).
# With ClipPlanes=(0.50, 15000.00), one D16 quantization step is ~35 mm at 34 m
# (and ~45 mm at 39 m), so shallow extruded architectural columns/pilasters/trim
# protruding 15-40 mm in front of a continuous backing wall actively Z-fight
# against the wall's baked AO shadow behind them. Subtracting the occluded region
# of any parallel backing face behind a sealed 3D protrusion (or coplanar
# duplicate) removes the hidden surface with exact barycentric UV/normal
# interpolation, preventing Z-fighting at any distance without leaving holes.
BACKING_CLIP_MAX_GAP = 0.045
BACKING_CLIP_MIN_GAP = 0.002
BACKING_CLIP_COPLANAR_TOL = 0.002
BACKING_CLIP_NORMAL_DOT = 0.995
BACKING_CLIP_SEAL_DOT = 0.85
BACKING_CLIP_SEAL_REACH = 0.002
BACKING_CLIP_MIN_FACE_AREA = 0.01
BACKING_CLIP_MIN_OVERLAP_AREA = 5e-4
BACKING_CLIP_MIN_OUT_AREA = 1e-5
BACKING_CLIP_MAX_TRIS = 60000
BACKING_CLIP_MAX_FLATNESS = 0.75


def is_backing_clip_candidate(row, ntris=None, cutout=(), gradients=(),
                              two_stage_used=()):
    """Return True for opaque upright/3D rendered meshes eligible for backing-face clipping.

    Note: ``convert_track`` can set ``track_surface=True`` on upright trackside
    buildings near the circuit (e.g. Fonteny's ``pit-building``, flatness 0.126),
    so ground surfaces are excluded via ``ground_like``, ``under_rubber``,
    ``two_stage_used``, and ``flatness > 0.75`` rather than ``track_surface``.
    """
    if not row or not row.get("render", True):
        return False
    if (row.get("physical") or row.get("backdrop") or row.get("decal")
            or row.get("timing") or row.get("under_rubber")
            or row.get("ground_like")):
        return False
    tris = int(row.get("tris", 0) if ntris is None else ntris)
    if tris < 2 or tris > BACKING_CLIP_MAX_TRIS:
        return False
    mat_name = row.get("rf2_material") or ""
    if mat_name in two_stage_used or mat_name in cutout or mat_name in gradients:
        return False
    if row.get("needs_blend") or row.get("alpha_test"):
        return False
    shader = str(row.get("shader") or "")
    if any(tok in shader for tok in ("Tree", "Grass", "AT", "Alpha", "Multilayer")):
        return False
    if float(row.get("flatness", 0.0)) > BACKING_CLIP_MAX_FLATNESS:
        return False
    return True


def _clip_poly_halfplane(poly, ex, ey, qx, qy, keep_left=True, eps=1e-9):
    """Clip a 2D convex polygon against the half-plane of directed edge (q -> q + e)."""
    if not poly:
        return []
    out = []
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        da = ex * (ay - qy) - ey * (ax - qx)
        db = ex * (by - qy) - ey * (bx - qx)
        if not keep_left:
            da = -da
            db = -db
        in_a = da >= -eps
        in_b = db >= -eps
        if in_a:
            out.append((ax, ay))
            if not in_b:
                denom = da - db
                if abs(denom) > 1e-15:
                    t = da / denom
                    out.append((ax + t * (bx - ax), ay + t * (by - ay)))
        elif in_b:
            denom = da - db
            if abs(denom) > 1e-15:
                t = da / denom
                out.append((ax + t * (bx - ax), ay + t * (by - ay)))
    return out


def _poly2d_area(poly):
    """Signed 2D area of a polygon (positive for CCW)."""
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def _poly_tri_intersect_area(poly, tri2d):
    """Area of the 2D intersection of convex ``poly`` with CCW triangle ``tri2d``."""
    rem = poly
    for i in range(3):
        qx, qy = tri2d[i]
        rx, ry = tri2d[(i + 1) % 3]
        rem = _clip_poly_halfplane(rem, rx - qx, ry - qy, qx, qy, keep_left=True)
        if len(rem) < 3:
            return 0.0
    return _poly2d_area(rem)


def _subtract_tri_from_polys(polys, tri2d,
                             min_clip_area=BACKING_CLIP_MIN_OVERLAP_AREA,
                             min_out_area=BACKING_CLIP_MIN_OUT_AREA):
    """Subtract CCW 2D triangle ``tri2d`` from a list of CCW convex polygons."""
    result = []
    changed = False
    for poly in polys:
        if _poly_tri_intersect_area(poly, tri2d) <= min_clip_area:
            result.append(poly)
            continue
        changed = True
        rem = poly
        for i in range(3):
            qx, qy = tri2d[i]
            rx, ry = tri2d[(i + 1) % 3]
            ex, ey = rx - qx, ry - qy
            outside = _clip_poly_halfplane(rem, ex, ey, qx, qy, keep_left=False)
            if len(outside) >= 3 and _poly2d_area(outside) > min_out_area:
                result.append(outside)
            rem = _clip_poly_halfplane(rem, ex, ey, qx, qy, keep_left=True)
            if len(rem) < 3:
                break
    return result, changed


def _tris_overlap_2d(p0, p1, p2, nb, q0, q1, q2,
                     min_area=BACKING_CLIP_MIN_OVERLAP_AREA):
    """Return True if triangles ``(p0,p1,p2)`` and ``(q0,q1,q2)`` overlap in plane ``nb``."""
    ux = p1[0] - p0[0]
    uy = p1[1] - p0[1]
    uz = p1[2] - p0[2]
    ul = math.sqrt(ux * ux + uy * uy + uz * uz)
    if ul < 1e-9:
        return False
    inv_u = 1.0 / ul
    ux *= inv_u
    uy *= inv_u
    uz *= inv_u
    vx = nb[1] * uz - nb[2] * uy
    vy = nb[2] * ux - nb[0] * uz
    vz = nb[0] * uy - nb[1] * ux

    b1x = ul
    b1y = 0.0
    d2x, d2y, d2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    b2x = d2x * ux + d2y * uy + d2z * uz
    b2y = d2x * vx + d2y * vy + d2z * vz

    q0x = (q0[0] - p0[0]) * ux + (q0[1] - p0[1]) * uy + (q0[2] - p0[2]) * uz
    q0y = (q0[0] - p0[0]) * vx + (q0[1] - p0[1]) * vy + (q0[2] - p0[2]) * vz
    q1x = (q1[0] - p0[0]) * ux + (q1[1] - p0[1]) * uy + (q1[2] - p0[2]) * uz
    q1y = (q1[0] - p0[0]) * vx + (q1[1] - p0[1]) * vy + (q1[2] - p0[2]) * vz
    q2x = (q2[0] - p0[0]) * ux + (q2[1] - p0[1]) * uy + (q2[2] - p0[2]) * uz
    q2y = (q2[0] - p0[0]) * vx + (q2[1] - p0[1]) * vy + (q2[2] - p0[2]) * vz

    bminx = min(0.0, b1x, b2x)
    bmaxx = max(0.0, b1x, b2x)
    qminx = min(q0x, q1x, q2x)
    qmaxx = max(q0x, q1x, q2x)
    if qmaxx <= bminx + 1e-4 or qminx >= bmaxx - 1e-4:
        return False
    bminy = min(0.0, b1y, b2y)
    bmaxy = max(0.0, b1y, b2y)
    qminy = min(q0y, q1y, q2y)
    qmaxy = max(q0y, q1y, q2y)
    if qmaxy <= bminy + 1e-4 or qminy >= bmaxy - 1e-4:
        return False

    bt = [(0.0, 0.0), (b1x, b1y), (b2x, b2y)]
    if _poly2d_area(bt) < 0.0:
        bt.reverse()
    qt = [(q0x, q0y), (q1x, q1y), (q2x, q2y)]
    if _poly2d_area(qt) < 0.0:
        qt.reverse()
    return _poly_tri_intersect_area(bt, qt) > min_area


def _det3(m):
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def clip_occluded_backing_faces(verts, uvs, faces, normals=None,
                                linear_matrix=None,
                                max_gap=BACKING_CLIP_MAX_GAP,
                                min_gap=BACKING_CLIP_MIN_GAP,
                                coplanar_tol=BACKING_CLIP_COPLANAR_TOL,
                                min_face_area=BACKING_CLIP_MIN_FACE_AREA):
    """Clip backing-wall triangles occluded by shallow sealed protrusions or coplanar overlaps.

    For each pair of same-facing parallel triangles ``(F, B)`` (``dot >= 0.995``)
    whose 2D projections overlap:

    - **Shallow protrusion** (all 3 vertices of ``F`` lie in ``[min_gap, max_gap]``
      in front of plane ``B``): subtracts ``F`` from ``B`` only when ``F`` is
      sealed into plane ``B`` (at least 2 vertices of ``F`` share a 2 mm
      neighborhood with a non-parallel side face reaching within 2 mm of or
      penetrating behind plane ``B``), so floating unsealed signs never punch
      holes in walls.
    - **Coplanar overlap** (all 3 vertices of ``F`` lie within ``±coplanar_tol``
      of plane ``B``): subtracts the higher-priority face (smaller area bucket,
      tie-broken by earlier index) from the lower-priority face. Because the
      ordering is a strict total order, the disjoint union of surviving pieces
      covers the exact original surface with zero overlaps and zero holes.

    All geometric tests run in world-scaled coordinates (using ``linear_matrix``
    if supplied), while output vertices, UVs, and normals are interpolated in
    local coordinates via exact barycentric weights of each clipped backing
    triangle.
    """
    ntri = len(faces)
    if ntri < 2 or ntri > BACKING_CLIP_MAX_TRIS:
        return verts, uvs, faces, normals

    if linear_matrix is not None:
        m00, m01, m02 = linear_matrix[0][0], linear_matrix[0][1], linear_matrix[0][2]
        m10, m11, m12 = linear_matrix[1][0], linear_matrix[1][1], linear_matrix[1][2]
        m20, m21, m22 = linear_matrix[2][0], linear_matrix[2][1], linear_matrix[2][2]
        wverts = [
            (
                m00 * x + m01 * y + m02 * z,
                m10 * x + m11 * y + m12 * z,
                m20 * x + m21 * y + m22 * z,
            )
            for x, y, z in verts
        ]
        nsign = -1.0 if _det3(linear_matrix) < 0.0 else 1.0
    else:
        wverts = verts
        nsign = 1.0

    fnorms = [None] * ntri
    fc = [0.0] * ntri
    farea = [0.0] * ntri
    faabb = [None] * ntri
    valid_tris = []
    for ti, (a, b, c) in enumerate(faces):
        if a == b or b == c or c == a:
            continue
        p0, p1, p2 = wverts[a], wverts[b], wverts[c]
        e1x, e1y, e1z = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        e2x, e2y, e2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = (e1y * e2z - e1z * e2y) * nsign
        ny = (e1z * e2x - e1x * e2z) * nsign
        nz = (e1x * e2y - e1y * e2x) * nsign
        nl = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nl < 1e-8:
            continue
        inv = 1.0 / nl
        nx *= inv
        ny *= inv
        nz *= inv
        fnorms[ti] = (nx, ny, nz)
        fc[ti] = nx * p0[0] + ny * p0[1] + nz * p0[2]
        area = 0.5 * nl
        farea[ti] = area
        if area >= min_face_area:
            faabb[ti] = (
                min(p0[0], p1[0], p2[0]), max(p0[0], p1[0], p2[0]),
                min(p0[1], p1[1], p2[1]), max(p0[1], p1[1], p2[1]),
                min(p0[2], p1[2], p2[2]), max(p0[2], p1[2], p2[2]),
            )
            valid_tris.append(ti)

    if len(valid_tris) < 2:
        return verts, uvs, faces, normals

    pos_faces = None

    def _get_pos_faces():
        nonlocal pos_faces
        if pos_faces is None:
            pos_faces = {}
            for ti, (a, b, c) in enumerate(faces):
                if fnorms[ti] is None:
                    continue
                for vi in (a, b, c):
                    p = wverts[vi]
                    key = (
                        int(round(p[0] * 500.0)),
                        int(round(p[1] * 500.0)),
                        int(round(p[2] * 500.0)),
                    )
                    lst = pos_faces.get(key)
                    if lst is None:
                        pos_faces[key] = [ti]
                    else:
                        lst.append(ti)
        return pos_faces

    def _is_sealed(fi, nb, cb):
        pf = _get_pos_faces()
        a, b, c = faces[fi]
        nbx, nby, nbz = nb
        sealed_verts = 0
        for vi in (a, b, c):
            p = wverts[vi]
            kx = int(round(p[0] * 500.0))
            ky = int(round(p[1] * 500.0))
            kz = int(round(p[2] * 500.0))
            found = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        lst = pf.get((kx + dx, ky + dy, kz + dz))
                        if not lst:
                            continue
                        for si in lst:
                            if si == fi:
                                continue
                            ns = fnorms[si]
                            if ns is None:
                                continue
                            if abs(ns[0] * nbx + ns[1] * nby + ns[2] * nbz) >= BACKING_CLIP_SEAL_DOT:
                                continue
                            sa, sb, sc = faces[si]
                            sp0, sp1, sp2 = wverts[sa], wverts[sb], wverts[sc]
                            smin = min(
                                nbx * sp0[0] + nby * sp0[1] + nbz * sp0[2] - cb,
                                nbx * sp1[0] + nby * sp1[1] + nbz * sp1[2] - cb,
                                nbx * sp2[0] + nby * sp2[1] + nbz * sp2[2] - cb,
                            )
                            if smin <= BACKING_CLIP_SEAL_REACH:
                                found = True
                                break
                        if found:
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                sealed_verts += 1
                if sealed_verts >= 2:
                    return True
        return False

    def _coplanar_prio(ti):
        return (int(math.floor(math.log2(max(farea[ti], 1e-4)) * 2.0)), ti)

    pairs_seen = set()
    occluders_for = {}
    pad = max_gap + 0.002

    for shift in (0.0, 0.125):
        nbins = {}
        for ti in valid_tris:
            n = fnorms[ti]
            key = (
                int(math.floor((n[0] + shift) * 4.0)),
                int(math.floor((n[1] + shift) * 4.0)),
                int(math.floor((n[2] + shift) * 4.0)),
            )
            nbins.setdefault(key, []).append(ti)
        for tlist in nbins.values():
            m = len(tlist)
            if m < 2:
                continue
            # Sweep along whichever AABB axis spans the widest range in this bin.
            spans = (
                max(faabb[i][1] for i in tlist) - min(faabb[i][0] for i in tlist),
                max(faabb[i][3] for i in tlist) - min(faabb[i][2] for i in tlist),
                max(faabb[i][5] for i in tlist) - min(faabb[i][4] for i in tlist),
            )
            if spans[0] >= spans[1] and spans[0] >= spans[2]:
                lo_s, hi_s, o1_lo, o1_hi, o2_lo, o2_hi = 0, 1, 2, 3, 4, 5
            elif spans[1] >= spans[2]:
                lo_s, hi_s, o1_lo, o1_hi, o2_lo, o2_hi = 2, 3, 0, 1, 4, 5
            else:
                lo_s, hi_s, o1_lo, o1_hi, o2_lo, o2_hi = 4, 5, 0, 1, 2, 3

            tlist.sort(key=lambda idx: faabb[idx][lo_s])
            for idx_i in range(m):
                i = tlist[idx_i]
                ai = faabb[i]
                ni = fnorms[i]
                ci = fc[i]
                max_s_i = ai[hi_s] + pad
                ia, ib, ic = faces[i]
                ip0, ip1, ip2 = wverts[ia], wverts[ib], wverts[ic]
                for idx_j in range(idx_i + 1, m):
                    j = tlist[idx_j]
                    aj = faabb[j]
                    if aj[lo_s] > max_s_i:
                        break
                    if (aj[o1_hi] < ai[o1_lo] - pad or aj[o1_lo] > ai[o1_hi] + pad
                            or aj[o2_hi] < ai[o2_lo] - pad or aj[o2_lo] > ai[o2_hi] + pad):
                        continue
                    pk = (i, j) if i < j else (j, i)
                    if pk in pairs_seen:
                        continue
                    pairs_seen.add(pk)
                    nj = fnorms[j]
                    if ni[0] * nj[0] + ni[1] * nj[1] + ni[2] * nj[2] < BACKING_CLIP_NORMAL_DOT:
                        continue
                    ja, jb, jc = faces[j]
                    jp0, jp1, jp2 = wverts[ja], wverts[jb], wverts[jc]
                    dj0 = ni[0] * jp0[0] + ni[1] * jp0[1] + ni[2] * jp0[2] - ci
                    dj1 = ni[0] * jp1[0] + ni[1] * jp1[1] + ni[2] * jp1[2] - ci
                    dj2 = ni[0] * jp2[0] + ni[1] * jp2[1] + ni[2] * jp2[2] - ci
                    dj_min = min(dj0, dj1, dj2)
                    dj_max = max(dj0, dj1, dj2)

                    if dj_min >= min_gap and dj_max <= max_gap:
                        if _tris_overlap_2d(ip0, ip1, ip2, ni, jp0, jp1, jp2):
                            if _is_sealed(j, ni, ci):
                                occluders_for.setdefault(i, []).append(j)
                    elif dj_max <= -min_gap and dj_min >= -max_gap:
                        if _tris_overlap_2d(jp0, jp1, jp2, nj, ip0, ip1, ip2):
                            if _is_sealed(i, nj, fc[j]):
                                occluders_for.setdefault(j, []).append(i)
                    elif dj_min >= -coplanar_tol and dj_max <= coplanar_tol:
                        if _tris_overlap_2d(ip0, ip1, ip2, ni, jp0, jp1, jp2):
                            if _coplanar_prio(i) < _coplanar_prio(j):
                                occluders_for.setdefault(j, []).append(i)
                            else:
                                occluders_for.setdefault(i, []).append(j)

    if not occluders_for:
        return verts, uvs, faces, normals

    has_uvs = bool(uvs) and len(uvs) == len(verts)
    has_norms = bool(normals) and len(normals) == len(verts)
    out_verts = list(verts)
    out_uvs = list(uvs) if has_uvs else uvs
    out_norms = list(normals) if has_norms else normals
    out_faces = []
    any_clipped = False

    for bi, face in enumerate(faces):
        f_list = occluders_for.get(bi)
        if not f_list:
            out_faces.append(face)
            continue

        ba, bb, bc = face
        p0, p1, p2 = wverts[ba], wverts[bb], wverts[bc]
        nb = fnorms[bi]
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        ul = math.sqrt(ux * ux + uy * uy + uz * uz)
        if ul < 1e-9 or nb is None:
            out_faces.append(face)
            continue
        inv_u = 1.0 / ul
        ux *= inv_u
        uy *= inv_u
        uz *= inv_u
        vx = nb[1] * uz - nb[2] * uy
        vy = nb[2] * ux - nb[0] * uz
        vz = nb[0] * uy - nb[1] * ux

        b1x = ul
        b1y = 0.0
        d2x, d2y, d2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        b2x = d2x * ux + d2y * uy + d2z * uz
        b2y = d2x * vx + d2y * vy + d2z * vz
        denom = b1x * b2y - b1y * b2x
        if abs(denom) < 1e-12:
            out_faces.append(face)
            continue

        b_tri = [(0.0, 0.0), (b1x, b1y), (b2x, b2y)]
        if denom < 0.0:
            b_tri.reverse()
        polys = [b_tri]
        face_changed = False
        for fi in f_list:
            fa, fb, fc_i = faces[fi]
            qp0, qp1, qp2 = wverts[fa], wverts[fb], wverts[fc_i]
            f_tri = [
                (
                    (qp0[0] - p0[0]) * ux + (qp0[1] - p0[1]) * uy + (qp0[2] - p0[2]) * uz,
                    (qp0[0] - p0[0]) * vx + (qp0[1] - p0[1]) * vy + (qp0[2] - p0[2]) * vz,
                ),
                (
                    (qp1[0] - p0[0]) * ux + (qp1[1] - p0[1]) * uy + (qp1[2] - p0[2]) * uz,
                    (qp1[0] - p0[0]) * vx + (qp1[1] - p0[1]) * vy + (qp1[2] - p0[2]) * vz,
                ),
                (
                    (qp2[0] - p0[0]) * ux + (qp2[1] - p0[1]) * uy + (qp2[2] - p0[2]) * uz,
                    (qp2[0] - p0[0]) * vx + (qp2[1] - p0[1]) * vy + (qp2[2] - p0[2]) * vz,
                ),
            ]
            if _poly2d_area(f_tri) < 0.0:
                f_tri.reverse()
            polys, ch = _subtract_tri_from_polys(polys, f_tri)
            if ch:
                face_changed = True
                if not polys:
                    break

        if not face_changed:
            out_faces.append(face)
            continue

        any_clipped = True
        va_l, vb_l, vc_l = verts[ba], verts[bb], verts[bc]
        if has_uvs:
            uva, uvb, uvc = uvs[ba], uvs[bb], uvs[bc]
        if has_norms:
            na_l, nb_l, nc_l = normals[ba], normals[bb], normals[bc]
        inv_denom = 1.0 / denom
        v_cache = {}

        def _vertex_at(px, py):
            w1 = (px * b2y - py * b2x) * inv_denom
            w2 = (b1x * py - b1y * px) * inv_denom
            w0 = 1.0 - w1 - w2
            if abs(w0 - 1.0) < 1e-6 and abs(w1) < 1e-6 and abs(w2) < 1e-6:
                return ba
            if abs(w1 - 1.0) < 1e-6 and abs(w0) < 1e-6 and abs(w2) < 1e-6:
                return bb
            if abs(w2 - 1.0) < 1e-6 and abs(w0) < 1e-6 and abs(w1) < 1e-6:
                return bc
            ckey = (round(px, 5), round(py, 5))
            idx = v_cache.get(ckey)
            if idx is not None:
                return idx
            idx = len(out_verts)
            out_verts.append((
                w0 * va_l[0] + w1 * vb_l[0] + w2 * vc_l[0],
                w0 * va_l[1] + w1 * vb_l[1] + w2 * vc_l[1],
                w0 * va_l[2] + w1 * vb_l[2] + w2 * vc_l[2],
            ))
            if has_uvs:
                out_uvs.append((
                    w0 * uva[0] + w1 * uvb[0] + w2 * uvc[0],
                    w0 * uva[1] + w1 * uvb[1] + w2 * uvc[1],
                ))
            if has_norms:
                nx_i = w0 * na_l[0] + w1 * nb_l[0] + w2 * nc_l[0]
                ny_i = w0 * na_l[1] + w1 * nb_l[1] + w2 * nc_l[1]
                nz_i = w0 * na_l[2] + w1 * nb_l[2] + w2 * nc_l[2]
                nl_i = math.sqrt(nx_i * nx_i + ny_i * ny_i + nz_i * nz_i)
                if nl_i > 1e-9:
                    out_norms.append((nx_i / nl_i, ny_i / nl_i, nz_i / nl_i))
                else:
                    out_norms.append(na_l)
            v_cache[ckey] = idx
            return idx

        flip_wind = denom < 0.0
        for poly in polys:
            if len(poly) < 3:
                continue
            ring = [_vertex_at(px, py) for px, py in poly]
            r0 = ring[0]
            for k in range(1, len(ring) - 1):
                r1, r2 = ring[k], ring[k + 1]
                if r0 == r1 or r1 == r2 or r2 == r0:
                    continue
                if flip_wind:
                    out_faces.append((r0, r2, r1))
                else:
                    out_faces.append((r0, r1, r2))

    if not any_clipped:
        return verts, uvs, faces, normals
    return out_verts, out_uvs, out_faces, out_norms


# ---------------------------------------------------------------------------
# Lossless spatial-material merging for high-instance tracks
# ---------------------------------------------------------------------------
# GTR2's scene loader has tight instance/object ceilings (~4096). Dense AC
# tracks (e.g. Sebring 66 with thousands of individual paddock props and parked
# cars) can easily exceed 4096 exported GMT instances even after coarsening.
# Merging static visual-only scenery meshes that share identical material,
# shader, LOD, shadow, and alpha properties inside each 250 m spatial tile
# slashes both GMT file count and TRK instance count with zero geometry loss.
SCENERY_MERGE_TRIGGER_CHUNKS = 2500
SCENERY_MERGE_TRIGGER_MESHES = 1800
SCENERY_MERGE_TILE_SIZE = 250.0
SCENERY_MERGE_MAX_SOURCE_TRIS = 12000


def scenery_merge_key(row, gradients, two_stage_used,
                      tile_size=SCENERY_MERGE_TILE_SIZE):
    """Return a deterministic spatial-material merge key for static visual scenery.

    Returns ``None`` for physical/collidable meshes, timing gates, backdrops,
    decals, track surfaces, two-stage materials, hidden meshes, or meshes that
    are already large standalone chunks.
    """
    if row is None:
        return None
    if not row.get("render", True) or row.get("physical"):
        return None
    if row.get("timing") or row.get("backdrop") or row.get("decal"):
        return None
    if row.get("track_surface"):
        return None
    mat = row.get("rf2_material") or ""
    if not mat or mat in two_stage_used:
        return None
    tris = int(row.get("tris", 0) or 0)
    if tris <= 0 or tris >= SCENERY_MERGE_MAX_SOURCE_TRIS:
        return None

    centre = row.get("centre") or (0.0, 0.0, 0.0)
    t = float(tile_size)
    tx = int(math.floor(float(centre[0]) / t))
    tz = int(math.floor(float(centre[2]) / t))
    blend = bool(row.get("needs_blend", False) or mat in gradients)
    lod_in = round(float(row.get("lod_in", 0.0) or 0.0), 1)
    lod_out = round(float(row.get("lod_out", 0.0) or 0.0), 1)
    card_h = float(row.get("card_height", 0.0) or 0.0)
    low_card = bool(card_h > 0.0 and card_h <= 1.0)
    return (
        mat,
        tx,
        tz,
        blend,
        bool(row.get("alpha_test", False)),
        bool(row.get("cast_shadows", False)),
        str(row.get("shader") or ""),
        round(float(row.get("uv_repeat", 1.0) or 1.0), 4),
        lod_in,
        lod_out,
        low_card,
    )


def plan_scenery_merges(rows, gradients, two_stage_used, overlay_ids=(),
                        trigger_chunks=SCENERY_MERGE_TRIGGER_CHUNKS,
                        trigger_meshes=SCENERY_MERGE_TRIGGER_MESHES,
                        max_tris=20000,
                        tile_size=SCENERY_MERGE_TILE_SIZE):
    """Plan lossless spatial-material merge groups for instance-heavy tracks.

    Returns a dict mapping ``row["id"]`` (or ``row["mesh"]`` if ``id`` is
    absent) to its merge group key for every mesh belonging to a group of 2+
    static visual-only scenery meshes. Returns ``{}`` on normal-sized tracks
    below the trigger thresholds.
    """
    active = [
        r for r in rows
        if r.get("render", True) or r.get("physical")
    ]
    if not active:
        return {}
    mt = max(1, int(max_tris))
    est_chunks = sum(
        max(1, (int(r.get("tris", 0) or 0) + mt - 1) // mt)
        for r in active
    )
    if est_chunks < int(trigger_chunks) and len(active) < int(trigger_meshes):
        return {}

    ovl_set = set(overlay_ids)
    groups = {}
    for r in active:
        rid = r.get("id") if r.get("id") is not None else r.get("mesh")
        if rid in ovl_set:
            continue
        key = scenery_merge_key(r, gradients, two_stage_used, tile_size=tile_size)
        if key is None:
            continue
        groups.setdefault(key, []).append(rid)

    plan = {}
    for key, rids in groups.items():
        if len(rids) >= 2:
            for rid in rids:
                plan[rid] = key
    return plan


def merge_world_geometries(geoms):
    """Concatenate world-space ``(verts, uvs, faces, normals)`` tuples into one."""
    out_verts = []
    out_uvs = []
    out_faces = []
    has_any_norms = any(g[3] is not None for g in geoms if len(g) > 3)
    out_norms = [] if has_any_norms else None

    for g in geoms:
        v, u, f = g[0], g[1], g[2]
        n = g[3] if len(g) > 3 else None
        vbase = len(out_verts)
        out_verts.extend(v)
        out_uvs.extend(u)
        out_faces.extend((vbase + a, vbase + b, vbase + c) for a, b, c in f)
        if out_norms is not None:
            if n is not None and len(n) == len(v):
                out_norms.extend(n)
            else:
                out_norms.extend([(0.0, 0.0, 1.0)] * len(v))

    return out_verts, out_uvs, out_faces, out_norms
