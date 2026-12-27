"""
Laying a photographed page out flat, so that Tesseract can read it.

Cookbook pages have columns, and a page in an open book curves. Tesseract then joins lines
across the columns and misreads words where the lines bend. So, before reading:

1. the light is evened out, leaving only the ink;
2. the ink is grown until the lines of one paragraph or list touch, but not the next column:
   each connected area is a block;
3. the blocks are put in reading order, the left column before the right;
4. each block is straightened by finding the bend that makes its lines sharpest;
5. the blocks are stacked in one tall column, which Tesseract reads in one go.

Everything is measured in letter heights, so the size of the photo doesn't matter. It runs in
the photo helper process (photo_reader.py) and needs only Pillow.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

SCALE = 4  # blocks are found and measured on a picture this many times smaller
INK_LEVEL = 28  # how much darker than the paper around it counts as ink
REACH = 1.7  # how many letter heights the ink is grown, in both directions
MIN_LETTERS = 30  # fewer marks than this is not a page of text
MAX_BLOCKS = 60  # a photo of food has many; a page of text has far fewer
SLIVER = 0.15  # of the photo's width: narrower than this at its edge is the page next to it
MOST_SQUEEZE = 0.1  # how much closer together lines may be at one place than at the left edge
STEEPEST = 0.28  # the steepest line tried, as height over width (about 16 degrees)


class Run(NamedTuple):
    """A row of touching ink: from x `start` up to `end`, at height `y`."""

    y: int
    start: int
    end: int


class Box(NamedTuple):
    """A rectangle, with `right` and `bottom` just outside it."""

    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True)
class Block:
    """One paragraph, list or heading: the area it covers, in SCALE times smaller pixels."""

    runs: list[Run]
    box: Box


@dataclass(frozen=True)
class Sheet:
    """The page laid out: the picture for Tesseract, and where each block starts in it."""

    image: Image.Image
    block_tops: list[int]


def even_ink(photo: Image.Image) -> Image.Image:
    """The ink of a grey photo, white on black, without its shadows and bright spots."""
    small = photo.resize(
        (max(1, photo.width // 8), max(1, photo.height // 8)), Image.Resampling.BOX
    )
    paper = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(5))
    return ImageChops.subtract(paper.resize(photo.size), photo)


def _box(runs: list[Run]) -> Box:
    return Box(
        min(run.start for run in runs),
        min(run.y for run in runs),
        max(run.end for run in runs),
        max(run.y for run in runs) + 1,
    )


def _connected(mask: Image.Image) -> list[list[Run]]:
    """The separate white areas of a black and white picture."""
    width, height = mask.size
    data = mask.tobytes()
    parent: list[int] = []

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    runs: list[Run] = []
    above: list[int] = []
    for y in range(height):
        row = data[y * width : (y + 1) * width]
        current: list[int] = []
        start = row.find(b"\xff")
        while start >= 0:
            end = row.find(b"\x00", start)
            end = width if end < 0 else end
            number = len(runs)
            parent.append(number)
            runs.append(Run(y, start, end))
            for other in above:
                if runs[other].start <= end and start <= runs[other].end:
                    parent[root(number)] = root(other)
            current.append(number)
            start = row.find(b"\xff", end)
        above = current
    areas: dict[int, list[Run]] = defaultdict(list)
    for number, run in enumerate(runs):
        areas[root(number)].append(run)
    return list(areas.values())


def _letter_height(marks: list[Box]) -> int:
    """The usual height of a letter, or 0 when there are too few to be a page of text."""
    heights = sorted(
        int(mark.bottom - mark.top)
        for mark in marks
        if 3 <= mark.bottom - mark.top <= 60 and 2 <= mark.right - mark.left <= 90
    )
    return heights[len(heights) * 2 // 3] if len(heights) >= MIN_LETTERS else 0


def find_blocks(ink: Image.Image) -> tuple[list[Block], int]:
    """The blocks of text in the ink, and the height of a letter (0 when it isn't a page)."""
    small = ink.resize((ink.width // SCALE, ink.height // SCALE), Image.Resampling.BOX)
    marks = [(runs, _box(runs)) for runs in _connected(small.point(_above(INK_LEVEL)))]
    letter = _letter_height([box for _, box in marks])
    if not letter:
        return [], 0

    text = Image.new("L", small.size, 0)
    draw = ImageDraw.Draw(text)
    for runs, box in marks:
        width, height = box.right - box.left, box.bottom - box.top
        if height <= letter * 4 and width <= letter * 20 and max(width, height) >= 2:
            for run in runs:  # not the edge of the page, a picture or a speck
                draw.line((run.start, run.y, run.end - 1, run.y), fill=255)
    grown = text.filter(ImageFilter.BoxBlur(letter * REACH / 2)).point(_above(0))
    blocks = [Block(runs, _box(runs)) for runs in _connected(grown)]
    blocks = [
        block
        for block in blocks
        if block.box.right - block.box.left >= letter * 3
        and block.box.bottom - block.box.top >= letter
        and not _is_sliver(block.box, small.width, letter)
    ]
    blocks.sort(key=lambda block: -sum(run.end - run.start for run in block.runs))
    return blocks[:MAX_BLOCKS], letter


def _is_sliver(box: Box, page_width: int, letter: int) -> bool:
    """True for the cut-off lines of the page next to this one, at the edge of the photo."""
    at_edge = box.left <= letter or box.right >= page_width - letter
    return at_edge and box.right - box.left < page_width * SLIVER


def _above(level: int) -> Callable[[int], int]:
    """For Image.point: white where the picture is brighter than `level`, black elsewhere."""
    return lambda value: 255 if value > level else 0


def _cut_height(block: Block, other: Block, letter: int) -> int | None:
    """Where to cut a block that wraps round another one, or None if it doesn't."""
    box, inner = block.box, other.box
    across = min(box.right, inner.right) - max(box.left, inner.left)
    down = min(box.bottom, inner.bottom) - max(box.top, inner.top)
    area = (inner.right - inner.left) * (inner.bottom - inner.top)
    if across < 2 * letter or down < 2 * letter or across * down < 0.5 * area:
        return None
    ink_at: dict[int, int] = defaultdict(int)
    for run in block.runs:
        if box.top + letter < run.y < box.bottom - letter:
            ink_at[run.y] += run.end - run.start
    for edge in (inner.top, inner.bottom):
        near = [y for y in ink_at if abs(y - edge) <= 1.5 * letter]
        if near:
            return min(near, key=lambda y: ink_at[y])
    return None


def split_wrapped(blocks: list[Block], letter: int) -> list[Block]:
    """Cut each block that wraps round another, such as a line over both columns that touches
    the left one, where the other block starts or ends."""
    waiting, done = list(blocks), []
    while waiting:
        block = waiting.pop()
        cuts = (_cut_height(block, other, letter) for other in (*waiting, *done))
        cut = next((height for height in cuts if height is not None), None)
        if cut is None:
            done.append(block)
            continue
        upper = [run for run in block.runs if run.y < cut]
        lower = [run for run in block.runs if run.y >= cut]
        waiting.extend(Block(runs, _box(runs)) for runs in (upper, lower) if runs)
    return done


_Placed = tuple[Block, Box]


def _groups(items: list[_Placed], low: int, high: int) -> list[list[_Placed]]:
    """The items split wherever a gap runs all the way through, along x (low 0, high 2) or
    y (low 1, high 3)."""
    groups: list[list[_Placed]] = []
    end = 0.0
    for item in sorted(items, key=lambda placed: placed[1][low]):
        if not groups or item[1][low] >= end:
            groups.append([item])
            end = item[1][high]
        else:
            groups[-1].append(item)
            end = max(end, item[1][high])
    return groups


def _in_order(items: list[_Placed]) -> list[_Placed]:
    if len(items) < 2:
        return items
    columns = _groups(items, 0, 2)
    if len(columns) > 1:
        return [item for column in columns for item in _in_order(column)]
    bands = _groups(items, 1, 3)
    if len(bands) == 1:
        return sorted(items, key=lambda placed: placed[1].top)
    ordered: list[_Placed] = []
    together = bands[0]
    for band in bands[1:]:
        if len(_groups(together + band, 0, 2)) > 1:
            together = together + band  # still the same columns, so read down, not across
        else:
            ordered += _in_order(together)
            together = band
    return ordered + _in_order(together)


def reading_order(blocks: list[Block], letter: int) -> list[Block]:
    """The blocks as a person reads them: down the left column, then down the right. A block
    across the whole page, such as the title, separates what is above and below it."""
    placed = []
    for block in blocks:  # a little smaller, as the boxes of slanted lines overlap
        left, top, right, bottom = block.box
        x, y = min(0.8 * letter, (right - left) * 0.2), min(1.5 * letter, (bottom - top) * 0.4)
        placed.append((block, Box(left + x, top + y, right - x, bottom - y)))
    return [block for block, _ in _in_order(placed)]


class Bend(NamedTuple):
    """How far the lines of a block drop on their way to the right, in small pixels.

    At `x` (0 to 1 across the block) the drop is slope*x + curve*x² + end*x³; the `_down`
    values are added in proportion to how far down the block the line is, because a page curves
    more at one end than the other.
    """

    slope: float = 0.0
    curve: float = 0.0
    end: float = 0.0
    slope_down: float = 0.0
    curve_down: float = 0.0
    end_down: float = 0.0

    def drop(self, x: float) -> tuple[float, float]:
        """The drop at `x` for the top line, and what the bottom line adds to it."""
        return (
            ((self.end * x + self.curve) * x + self.slope) * x,
            ((self.end_down * x + self.curve_down) * x + self.slope_down) * x,
        )


def find_bend(ink: Image.Image) -> Bend:
    """The bend of a block's lines: the one that, undone, makes the lines sharpest.

    The block is cut into narrow strips. Undoing the right bend lines the strips' ink up in
    the fewest rows, which makes the sum of the squares of the rows the largest.
    """
    width, height = ink.size
    count = max(4, min(32, width // 6))
    data = ink.resize((count, height), Image.Resampling.BOX).tobytes()
    strips = []
    for i in range(count):
        dark = [(y, value) for y, value in enumerate(data[i::count]) if value]
        if dark:
            strips.append(((i + 0.5) / count, dark))

    def sharpness(bend: Bend) -> int:
        rows = [0] * height
        for x, dark in strips:
            drop, more = bend.drop(x)
            if abs(more) > height * MOST_SQUEEZE:
                return 0  # squashing the letters flat would look sharpest of all
            keep = 1 - more / height
            for y, value in dark:
                row = int(y * keep - drop + 0.5)
                if 0 <= row < height:
                    rows[row] += value
        return sum(row * row for row in rows)

    steepest = STEEPEST * width
    best = Bend()
    top = sharpness(best)
    for i in range(-14, 15):
        tried = Bend(slope=steepest * i / 14)
        score = sharpness(tried)
        if score > top * 1.02:
            best, top = tried, score

    # Then change one value at a time, by smaller and smaller steps. Bending keeps the end of
    # the line about where it was, so that it isn't also a turn.
    changes = (
        Bend(slope=0.5),
        Bend(curve=1, slope=-0.9),
        Bend(end=1, slope=-0.8),
        Bend(slope_down=1),
        Bend(curve_down=1, slope_down=-0.9),
        Bend(end_down=1, slope_down=-0.8),
    )
    step = steepest / 7
    for _ in range(5):
        for _ in range(4):
            before = top
            for change in changes:
                for size in (step, -step):
                    tried = Bend(*(a + size * b for a, b in zip(best, change, strict=True)))
                    score = sharpness(tried)
                    if score > top * 1.003:
                        best, top = tried, score
            if top == before:
                break
        step /= 2
    return best


def straighten(ink: Image.Image, block: Block) -> Image.Image | None:
    """One block's ink with its lines level and nothing of its neighbors, or None if empty."""
    left, top, right, bottom = (int(value) for value in block.box)
    small_size = (right - left, bottom - top)
    mask = Image.new("L", small_size, 0)
    draw = ImageDraw.Draw(mask)
    for run in block.runs:
        draw.line((run.start - left, run.y - top, run.end - 1 - left, run.y - top), fill=255)
    width, height = small_size[0] * SCALE, small_size[1] * SCALE
    area = (left * SCALE, top * SCALE, left * SCALE + width, top * SCALE + height)
    own = ImageChops.multiply(ink.crop(area), mask.resize((width, height)))
    bend = find_bend(own.resize(small_size, Image.Resampling.BOX))

    def source(x: float, y: float) -> tuple[float, float]:
        """Where in the bent block the point (x, y) of the straight one comes from."""
        drop, more = bend.drop(x / width)
        keep = 1 - more / small_size[1]  # find_bend keeps this well above 0
        return x, (y + drop * SCALE) / keep

    # Room for the lines' ends, which may come from above or below where they started.
    shifts = [source(width * i / 10, y)[1] - y for i in range(11) for y in (0, height)]
    first, last = -int(max(0.0, *shifts)), height - int(min(0.0, *shifts))
    across = [width * i // 16 for i in range(17)]
    down = [(last - first) * i // 4 for i in range(5)]
    mesh = []
    for x0, x1 in zip(across, across[1:], strict=False):
        for y0, y1 in zip(down, down[1:], strict=False):
            corners = ((x0, y0), (x0, y1), (x1, y1), (x1, y0))
            quad = [value for x, y in corners for value in source(x, y + first)]
            mesh.append(((x0, y0, x1, y1), quad))
    straight = own.transform(
        (width, last - first), Image.Transform.MESH, mesh, Image.Resampling.BILINEAR
    )
    inside = straight.point(_above(INK_LEVEL)).getbbox()
    return straight.crop(inside) if inside else None


def lay_out(photo: Image.Image) -> Sheet | None:
    """The photographed page as one straight column, black on white.

    Args:
        photo: The photo: grey, and the right way up.

    Returns:
        The sheet, or None when the photo doesn't look like a page of text.
    """
    ink = even_ink(photo)
    blocks, letter = find_blocks(ink)
    ordered = reading_order(split_wrapped(blocks, letter), letter)
    pieces = [piece for block in ordered if (piece := straighten(ink, block))]
    if not pieces:
        return None
    gap = int(letter * SCALE * 1.5)
    size = (
        max(piece.width for piece in pieces) + 2 * gap,
        sum(piece.height + gap for piece in pieces) + gap,
    )
    sheet = Image.new("L", size, 0)
    tops = []
    y = gap
    for piece in pieces:
        tops.append(y)
        sheet.paste(piece, (gap, y))
        y += piece.height + gap
    return Sheet(ImageOps.invert(ImageOps.autocontrast(sheet, cutoff=(0, 0.5))), tops)
