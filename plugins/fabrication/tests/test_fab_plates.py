import struct
import zlib
from array import array

import fab_plates
import pytest
from fab_db import FabError
from fab_project import IDENTITY, MeshData
from project_fixtures import box

RED, GREEN, WHITE, BLACK = "#C12E1F", "#00AE42", "#FFFFFF", "#000000"
BED = (256.0, 256.0)


def read_png(path):
    """(width, height, rows of (r, g, b)) of an 8-bit RGB PNG with no row filters."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    at, idat = 8, b""
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        assert struct.unpack(">I", data[at + 8 + size:at + 12 + size])[0] == zlib.crc32(kind + body)
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
            assert (depth, colour) == (8, 2)
        elif kind == b"IDAT":
            idat += body
        at += 12 + size
    raw = zlib.decompress(idat)
    stride = 3 * width + 1
    assert len(raw) == height * stride and set(raw[::stride]) == {0}
    return width, height, [[tuple(raw[y * stride + 1 + 3 * x:y * stride + 4 + 3 * x])
                            for x in range(width)] for y in range(height)]


def shape(mesh, colours=(RED, WHITE, GREEN, BLACK), own=1, role="part", transform=IDENTITY):
    return {"mesh": mesh, "transform": transform, "colours": list(colours), "own": own,
            "role": role}


def where(rows, test):
    return [(x, y) for y, row in enumerate(rows) for x, p in enumerate(row) if test(p)]


def is_red(p):
    return p[0] > 90 and p[0] > 2.5 * p[1] and p[0] > 2.5 * p[2]


def is_green(p):
    return p[1] > 80 and p[0] < 40 and p[2] < p[1]


def extent(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


def plate(tmp_path, shapes, bed=BED, name="plate.png"):
    fab_plates.plate_picture(shapes, bed, tmp_path / name)
    return read_png(tmp_path / name)


def test_plate_picture_is_a_png_with_the_colors(tmp_path):
    width, height, rows = plate(tmp_path, [shape(box(40, 40, 10, at=(128, 128, 5)))])
    assert max(width, height) == 1000
    assert is_red(rows[height // 2][width // 2])
    assert rows[0][0] == fab_plates.BACKGROUND


def test_x_is_right_and_y_is_up(tmp_path):
    width, height, rows = plate(tmp_path, [shape(box(30, 30, 10, at=(216, 216, 5)))])
    xs, ys = zip(*where(rows, is_red))
    assert min(xs) > width / 2 and max(ys) < height / 2


def test_higher_face_wins(tmp_path):
    big = shape(box(100, 100, 10, at=(128, 128, 5)), own=2)
    small = shape(box(20, 20, 10, at=(128, 128, 15)))
    for order in ([big, small], [small, big]):
        width, height, rows = plate(tmp_path, order, name=f"{order[0]['own']}.png")
        assert is_red(rows[height // 2][width // 2])


def test_a_face_shows_its_own_slot(tmp_path):
    mesh = box(40, 40, 10, at=(128, 128, 5), slots=[3] * 36)
    width, height, rows = plate(tmp_path, [shape(mesh)])
    assert is_green(rows[height // 2][width // 2])


@pytest.mark.parametrize("role", ["blocker", "enforcer", "modifier", "negative"])
def test_blocker_and_modifier_are_outlines(tmp_path, role):
    part = shape(box(80, 80, 10, at=(128, 128, 5)))
    over = shape(box(40, 40, 10, at=(128, 128, 30)), own=3, role=role)
    width, height, rows = plate(tmp_path, [part, over])
    assert is_red(rows[height // 2][width // 2])
    assert not where(rows, is_green) or role == "enforcer"
    lines = where(rows, lambda p: p == fab_plates.OUTLINES[role])
    assert lines and 135 < extent(lines)[0] < 165  # the 40 mm outline, about 3.7 px a mm


def test_an_outline_shows_on_a_part_of_its_own_color(tmp_path):
    green = "#" + bytes(fab_plates.OUTLINES["enforcer"]).hex().upper()
    part = shape(box(80, 80, 10, at=(128, 128, 5)), colours=[green])
    over = shape(box(40, 40, 10, at=(128, 128, 30)), role="enforcer")
    _, height, rows = plate(tmp_path, [part, over])
    line = [x for x, p in enumerate(rows[height // 2]) if p == fab_plates.OUTLINES["enforcer"]]
    assert rows[height // 2][min(line) - 1] == fab_plates.EDGE_OF_PART


def test_outline_colors_are_all_different():
    assert len(set(fab_plates.OUTLINES.values())) == 4
    assert fab_plates.OUTLINES["blocker"] == (255, 140, 0)
    assert fab_plates.OUTLINES["modifier"] == (0, 90, 255)


def test_part_past_the_bed_edge_is_visible(tmp_path):
    width, _, rows = plate(tmp_path, [shape(box(40, 40, 10, at=(256, 128, 5)))])
    red = where(rows, is_red)
    edge = where(rows, lambda p: p == fab_plates.BED_EDGE)
    assert extent(red)[0] > 100 and max(x for x, _ in red) < width - 1
    right = max(x for x, _ in edge)
    assert min(x for x, _ in red) < right < max(x for x, _ in red)


def test_far_away_part_does_not_grow_the_picture_without_limit(tmp_path):
    near = shape(box(40, 40, 10, at=(128, 128, 5)))
    far = shape(box(40, 40, 10, at=(1e6, 128, 5)))
    width, height, rows = plate(tmp_path, [near, far])
    assert max(width, height) == 1000
    near = where(rows, lambda p: is_red(p) and p != fab_plates.OFF_PICTURE)
    assert extent(near)[0] > 120  # the bed still fills the picture
    mark = where(rows, lambda p: p == fab_plates.OFF_PICTURE)
    assert mark and min(x for x, _ in mark) > width - 40  # it says where the far part went


def test_thin_wall_is_not_lost(tmp_path):
    _, _, rows = plate(tmp_path, [shape(box(0.05, 60, 10, at=(128.1, 128, 5)))])
    assert extent(where(rows, is_red))[1] > 200


def test_tiny_triangles_fill_their_pixel(tmp_path):
    mesh = box(0.1, 0.1, 0.1, at=(128, 128, 5))
    _, _, rows = plate(tmp_path, [shape(mesh)])
    assert where(rows, is_red)


def test_mirrored_part_is_not_black(tmp_path):
    mirror = (-1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 256.0, 0.0, 0.0)
    mesh = box(40, 40, 10, at=(128, 128, 5))
    _, _, plain = plate(tmp_path, [shape(mesh)], name="a.png")
    width, height, rows = plate(tmp_path, [shape(mesh, transform=mirror)], name="b.png")
    assert rows[height // 2][width // 2] == plain[height // 2][width // 2]


@pytest.mark.parametrize("colour", [BLACK, "#010101"])
def test_near_black_still_shows_its_shape(tmp_path, colour):
    # a pyramid: four slopes that face four ways
    mesh = MeshData(array("d", [88, 88, 0, 168, 88, 0, 168, 168, 0, 88, 168, 0, 128, 128, 40]),
                    array("i", [0, 1, 4, 1, 2, 4, 2, 3, 4, 3, 0, 4]), array("B", [0] * 4), 0, {})
    width, height, rows = plate(tmp_path, [shape(mesh, colours=[colour])])
    cx, cy = width // 2, height // 2
    faces = [rows[cy][cx - 90], rows[cy][cx + 90], rows[cy - 90][cx], rows[cy + 90][cx]]
    assert len(set(faces)) >= 3 and max(map(max, faces)) - min(map(max, faces)) >= 25
    assert all(max(p) < 120 for p in faces) and fab_plates.BACKGROUND not in faces
    assert min(fab_plates.BACKGROUND) > 120 and max(fab_plates.BACKGROUND) < 220


@pytest.mark.parametrize("colours,own", [([], 1), (["red"], 1), ([None], 1), ([RED], 7)])
def test_missing_or_bad_color_uses_the_fallback(tmp_path, colours, own):
    mesh = box(40, 40, 10, at=(128, 128, 5))
    width, height, rows = plate(tmp_path, [shape(mesh, colours=colours, own=own)])
    r, g, b = rows[height // 2][width // 2]
    assert r > 150 and b > 150 and g < 60


def test_color_with_alpha_is_read(tmp_path):
    mesh = box(40, 40, 10, at=(128, 128, 5))
    width, height, rows = plate(tmp_path, [shape(mesh, colours=[RED + "FF"])])
    assert is_red(rows[height // 2][width // 2])


def test_pair_uses_one_scale(tmp_path):
    out = tmp_path / "pair.png"
    fab_plates.pair_picture([shape(box(40, 40, 40))], [shape(box(20, 20, 20), own=3)], out)
    width, height, rows = read_png(out)
    assert max(width, height) == 1000
    old, new = where(rows, is_red), where(rows, is_green)
    assert max(x for x, _ in old) < width / 2 < min(x for x, _ in new)
    for half in (lambda y: y < height / 2, lambda y: y > height / 2):
        a = extent([p for p in old if half(p[1])])
        b = extent([p for p in new if half(p[1])])
        assert a[0] == pytest.approx(2 * b[0], abs=2) and a[1] == pytest.approx(2 * b[1], abs=2)


def test_pair_shows_top_above_front(tmp_path):
    out = tmp_path / "pair.png"
    flat = [shape(box(40, 30, 10, at=(500, 500, 0)))]
    fab_plates.pair_picture(flat, flat, out)
    width, height, rows = read_png(out)
    left = [p for p in where(rows, is_red) if p[0] < width / 2]
    top = extent([p for p in left if p[1] < height * 0.7])
    front = extent([p for p in left if p[1] > height * 0.7])
    assert top[1] == pytest.approx(3 * front[1], abs=4) and top[0] == pytest.approx(front[0], abs=2)


def test_pair_front_views_stand_on_one_line(tmp_path):
    out = tmp_path / "pair.png"
    fab_plates.pair_picture([shape(box(40, 40, 10, at=(0, 0, 5)))],
                            [shape(box(40, 40, 30, at=(0, 0, 15)), own=3)], out)
    _, _, rows = read_png(out)
    bottoms = [max(y for _, y in where(rows, test)) for test in (is_red, is_green)]
    assert bottoms[0] == pytest.approx(bottoms[1], abs=1)


def test_empty_mesh_does_not_fail(tmp_path):
    empty = MeshData(array("d"), array("i"), array("B"), 0, {})
    width, height, rows = plate(tmp_path, [shape(empty)])
    assert max(width, height) == 1000 and where(rows, lambda p: p == fab_plates.BED_EDGE)
    fab_plates.pair_picture([shape(empty)], [], tmp_path / "pair.png")
    assert max(read_png(tmp_path / "pair.png")[:2]) == 1000


def test_an_existing_file_is_not_replaced(tmp_path):
    (tmp_path / "plate.png").write_bytes(b"mine")
    with pytest.raises(FabError):
        fab_plates.plate_picture([], BED, tmp_path / "plate.png")
    assert (tmp_path / "plate.png").read_bytes() == b"mine"


def inlay(n, top):
    """A 16 mm square face at height `top`, cut into n by n squares."""
    step = 16 / n
    v = array("d", (c for j in range(n + 1) for i in range(n + 1)
                    for c in (120 + i * step, 120 + j * step, top)))
    t = array("i")
    for j in range(n):
        for i in range(n):
            a = j * (n + 1) + i
            t.extend((a, a + 1, a + n + 2, a, a + n + 2, a + n + 1))
    return MeshData(v, t, array("B", bytes(len(t) // 3)), 0, {})


@pytest.mark.parametrize("top,shows", [(10, True), (9.99995, True), (9.99, False)])
@pytest.mark.parametrize("fine", [False, True])
def test_a_flush_later_part_wins(tmp_path, top, shows, fine):
    base = shape(box(40, 40, 10, at=(128, 128, 5)), own=2)
    red = inlay(200, top) if fine else box(16, 16, 10, at=(128, 128, top - 5))
    width, height, rows = plate(tmp_path, [base, shape(red)])
    assert is_red(rows[height // 2][width // 2]) == shows


def test_a_flush_thin_inlay_is_not_lost(tmp_path):
    base = shape(box(40, 40, 10, at=(128, 128, 5)), own=2)
    _, _, rows = plate(tmp_path, [base, shape(box(0.05, 16, 10, at=(128.1, 128, 5)))])
    assert where(rows, is_red)


def test_too_much_overlap_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(fab_plates, "MAX_PIXELS_DRAWN", 1000)
    with pytest.raises(FabError, match="overlap too much"):
        plate(tmp_path, [shape(box(40, 40, 10, at=(128, 128, 5)))])
    with pytest.raises(FabError, match="overlap too much"):
        plate(tmp_path, [shape(inlay(100, 10))])
    assert not list(tmp_path.glob("*.png"))


def test_outline_masks_share_the_work_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(fab_plates, "MAX_PIXELS_DRAWN", 250_000)
    mesh = box(80, 80, 10, at=(128, 128, 5))
    plate(tmp_path, [shape(mesh)])
    with pytest.raises(FabError, match="overlap too much"):
        plate(tmp_path, [shape(mesh), shape(mesh, role="blocker")], name="both.png")
    assert not (tmp_path / "both.png").exists()


def test_a_part_that_runs_far_off_leaves_the_bed_large(tmp_path):
    long = shape(box(1e6 - 200, 40, 10, at=((1e6 + 200) / 2, 128, 5)))
    width, _, rows = plate(tmp_path, [long])
    edge = [x for x, _ in where(rows, lambda p: p == fab_plates.BED_EDGE)]
    assert (max(edge) - min(edge)) / width > 0.6 and where(rows, is_red)


def pair(tmp_path, old_at, new_at):
    fab_plates.pair_picture([shape(box(20, 20, 20, at=old_at))],
                            [shape(box(20, 20, 20, at=new_at), own=3)], tmp_path / "p.png")
    width, height, rows = read_png(tmp_path / "p.png")
    return width, where(rows, is_red), where(rows, is_green)


@pytest.mark.parametrize("move", [30, -30])
def test_pair_shows_a_sideways_move(tmp_path, move):
    width, old, new = pair(tmp_path, (100, 100, 10), (100 + move, 100, 10))
    mm = extent(old)[0] / 20
    shift = min(x for x, _ in new) - width / 2 - min(x for x, _ in old)
    assert shift == pytest.approx(move * mm, abs=2)


@pytest.mark.parametrize("lift", [30, -30])
def test_pair_shows_a_lift(tmp_path, lift):
    _, old, new = pair(tmp_path, (0, 0, 50), (0, 0, 50 + lift))
    mm = extent(old)[0] / 20
    # the front view is the lower one
    rise = max(y for _, y in old) - max(y for _, y in new)
    assert rise == pytest.approx(lift * mm, abs=2)
