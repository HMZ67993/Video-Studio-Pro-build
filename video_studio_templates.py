# -*- coding: utf-8 -*-
"""Ready-made titles, lower thirds and openers that are built here, not bought.

WHAT A TEMPLATE IS
A template is a small, fixed piece of timeline plus the slots a person fills in. It carries:

  * named text slots - each with a bilingual default, a role (title, subtitle, lower third,
    call to action, price, label), a position in the frame and a time range;
  * named media slots - places where the user's own footage goes. A template never invents media:
    it says what it needs and leaves the dropping to the user;
  * an accent colour, used in the text itself (a call to action or a price), so the result looks
    designed without shipping a single image file;
  * a category, a preferred aspect and a total duration.

Everything is drawn from what the app already has: the text renderer (with Arabic shaping and
bidi), transitions and animations. No stock art is used, so there is no licence question and no
asset to lose.

What a template does NOT insert is a decorative sticker clip. The sticker compositor draws from a
file on disk, and a template has no business writing files while it is being applied; inserting a
clip with no source would put a clip on the timeline that renders nothing, which is worse than no
decoration. The `accent_sticker` field is kept as the design note for the day the gallery can
render the built-in set to a PNG in the app's own stickers folder, which belongs in the UI layer
where the data directory is known, not in this pure module.

WHAT HAPPENS WHEN THE PROJECT IS A DIFFERENT SHAPE OR LANGUAGE

  * Shape. All geometry is stored normalised (0..1 of the frame) and converted at apply time from
    the project's own aspect, so a template made for a wide frame lays out correctly in a vertical
    one. The preferred aspect is a recommendation shown in the gallery, never a requirement. The one
    thing that cannot be scaled away is legibility: if the computed font size would fall under
    LEGIBILITY_FLOOR the text is set at the floor and a warning comes back with the result.
  * Language. Text is filled in at apply time from the project's language, and Arabic slots are
    aligned for right-to-left where the role's position calls for it (a lower third sits at the
    right in Arabic and at the left in English). Switching the application language afterwards does
    not rewrite text that is already on the timeline: by then it is the user's text, not ours.

Applying a template returns clips and warnings. It never mutates the project - the caller decides
where they go, so an accidental apply is one undo away and nothing is half-written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from video_studio_core import ASPECT_RATIOS, TextStyleSettings, TimelineClip
from video_studio_text import alpha_bounds, render_text_layer

# Below this the text is not readable on a phone screen, so it is clamped and reported.
LEGIBILITY_FLOOR = 16

# Font size as a fraction of the frame's short side. Using the short side keeps a title the same
# apparent size in 16:9 and 9:16 instead of shrinking it in the vertical frame.
ROLE_SCALE: Dict[str, float] = {
    "title": 0.085,
    "subtitle": 0.048,
    "lower_third": 0.042,
    "cta": 0.050,
    "price": 0.070,
    "label": 0.038,
}

CATEGORIES: Tuple[Tuple[str, str, str], ...] = (
    ("intro_outro", "المقدمة والخاتمة", "Intro and outro"),
    ("reels_shorts", "ريلز وشورتس", "Reels and Shorts"),
    ("product", "فيديو منتج", "Product video"),
    ("educational", "فيديو تعليمي", "Educational"),
    ("photo_show", "عرض صور ومناسبات", "Photo show and occasions"),
    ("lower_third", "شارات الأسماء", "Lower thirds"),
    ("animated_title", "عناوين متحركة", "Animated titles"),
)


@dataclass(frozen=True)
class TextSlot:
    """One fillable text field. Position and size are normalised to the frame."""

    key: str
    label_ar: str
    label_en: str
    default_ar: str
    default_en: str
    role: str
    x: float            # centre of the text, 0..1 from the left
    y: float            # centre of the text, 0..1 from the top
    start: float = 0.0  # seconds from the start of the template
    duration: float = 3.0
    color_hex: str = "#FFFFFF"
    bold: bool = True
    background: bool = False
    bg_hex: str = "#0D3B42"
    align_group: str = ""   # slots in one group share a right edge (a name plate's two lines)


@dataclass(frozen=True)
class MediaSlot:
    key: str
    label_ar: str
    label_en: str
    kind: str = "video"     # video | image


@dataclass(frozen=True)
class Template:
    id: str
    category: str
    name_ar: str
    name_en: str
    preferred_aspect: str
    duration_s: float
    text_slots: Tuple[TextSlot, ...]
    media_slots: Tuple[MediaSlot, ...] = ()
    accent_sticker: str = ""
    accent_hex: str = "#00D2E6"
    anim_in: str = "fade"
    anim_out: str = "fade"

    def slot(self, key: str) -> Optional[TextSlot]:
        for item in self.text_slots:
            if item.key == key:
                return item
        return None


@dataclass
class PlacedClip:
    """A clip plus the kind of track it belongs on. The caller owns the insertion."""

    clip: TimelineClip
    track_type: str


@dataclass
class TemplateApplication:
    template: Template
    clips: List[PlacedClip] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def text_values(self) -> Dict[str, str]:
        """The text that was actually placed, by slot key, so a caller can offer to edit it."""
        out: Dict[str, str] = {}
        for placed in self.clips:
            slot_key = placed.clip.ai_metadata.get("template_slot")
            if slot_key:
                out[str(slot_key)] = placed.clip.text_style.text
        return out


def _font_size(role: str, width: int, height: int) -> Tuple[int, bool]:
    """Font size for a role, and whether it had to be clamped to the legibility floor."""
    short_side = max(1, min(width, height))
    raw = int(round(short_side * ROLE_SCALE.get(role, ROLE_SCALE["label"])))
    if raw < LEGIBILITY_FLOOR:
        return LEGIBILITY_FLOOR, True
    return raw, False


def slot_x(slot: TextSlot, lang: str) -> float:
    """Where the slot sits horizontally, mirrored for right-to-left text.

    A lower third at the left in English belongs at the right in Arabic; the template stores one
    number and this is where the mirroring happens, so the two languages agree on the design
    instead of both hugging the same edge.
    """
    if lang.lower() == "ar" and abs(slot.x - 0.5) > 0.02:
        return 1.0 - slot.x
    return slot.x


def _rendered_text_bounds(style: TextStyleSettings, width: int, height: int):
    """Measure the visible text bounds without allocating a full-resolution RGBA/BGR frame.

    Template placement only needs geometry. Rendering a 1920x1080 (or larger) transparent frame
    for every text slot made opening/inserting a template needlessly expensive. The renderer scales
    font metrics and effects from the canvas height, so a reduced canvas gives the same layout at a
    smaller raster size. Keep the effective font at >=10 px (the renderer's own floor), then map
    the measured bounds back into project coordinates.
    """
    try:
        effective_font_px = max(10.0, float(style.font_size) * float(height) / 1080.0)
        sample_scale = min(1.0, max(0.25, 10.0 / effective_font_px))
        sample_width = max(1, int(round(width * sample_scale)))
        sample_height = max(1, int(round(height * sample_scale)))
        _bgr, alpha = render_text_layer(style, sample_width, sample_height)
        bounds = alpha_bounds(alpha)
    except Exception:
        return None
    if not bounds:
        return None
    x0, y0, x1, y1 = bounds
    sx, sy = width / float(sample_width), height / float(sample_height)
    return x0 * sx, y0 * sy, x1 * sx, y1 * sy


def _text_box(style: TextStyleSettings, width: int, height: int):
    """(centre x, centre y, half width, half height) of where this text actually draws."""
    bounds = _rendered_text_bounds(style, width, height)
    if bounds is None:
        return None
    x0, y0, x1, y1 = bounds
    if x1 <= x0 or y1 <= y0:
        return None
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0)


def _text_anchor(style: TextStyleSettings, width: int, height: int) -> Tuple[Optional[float], Optional[float]]:
    """Centre of where this text actually draws, in frame pixels, before any pos offset."""
    bounds = _rendered_text_bounds(style, width, height)
    if bounds is None:
        return None, None
    x0, y0, x1, y1 = bounds
    if x1 <= x0 or y1 <= y0:
        return None, None
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def apply_template(template_id: str, project, values: Optional[Dict[str, str]] = None,
                   lang: Optional[str] = None, start_at: float = 0.0) -> TemplateApplication:
    """Build the template's clips for this project. Pure: the project is not modified.

    `values` overrides individual slots by key (the user's own words). `lang` defaults to the
    project's language. `start_at` shifts the whole template along the timeline.
    """
    target = get(template_id)
    if target is None:
        raise KeyError(f"unknown template: {template_id}")
    language = (lang or getattr(project, "lang", "") or "ar").lower()
    values = dict(values or {})

    base_w, base_h = ASPECT_RATIOS.get(getattr(project, "aspect_ratio", "16:9"), (1920, 1080))
    result = TemplateApplication(template=target)
    boxes = {}

    for slot in target.text_slots:
        size, clamped = _font_size(slot.role, base_w, base_h)
        if clamped:
            result.warnings.append(
                f"{slot.key}: text clamped to {LEGIBILITY_FLOOR}px at {base_w}x{base_h}")
        text = values.get(slot.key) or (slot.default_ar if language == "ar" else slot.default_en)
        # A slot placed off-centre is a lower third or a side label: in Arabic it sits at the
        # right, in English at the left, and every line of it shares that side.
        align = "center"
        if abs(slot.x - 0.5) > 0.02:
            align = "right" if language == "ar" else "left"
        style = TextStyleSettings(
            text=text,
            font_size=size,
            bold=slot.bold,
            align=align,
            text_color_hex=slot.color_hex,
            stroke_color_hex="#000000",
            stroke_width=max(2, size // 16),
            bg_enabled=slot.background,
            bg_color_hex=slot.bg_hex,
        )
        # The text renderer does not draw at the centre of the frame: it draws at its own default
        # anchor (bottom-centre, like a subtitle). pos_x/pos_y are offsets from that anchor, so the
        # offset has to be measured against where the glyphs actually land, not against the middle
        # of the frame. Getting this wrong put every lower third off the bottom of the picture.
        box = _text_box(style, base_w, base_h)
        anchor_x = box[0] if box else None
        anchor_y = box[1] if box else None
        boxes[slot.key] = box
        pos_x = slot_x(slot, language) * base_w - anchor_x
        pos_y = slot.y * base_h - anchor_y
        if anchor_x is None:
            result.warnings.append(f"{slot.key}: could not measure the text; placed at the default anchor")

        clip = TimelineClip(
            name=f"{target.name_en} - {slot.label_en}",
            clip_type="text",
            timeline_start=start_at + slot.start,
            duration=max(0.3, slot.duration),
            source_out=max(0.3, slot.duration),
            pos_x=round(pos_x or 0.0, 2),
            pos_y=round(pos_y or 0.0, 2),
            anim_in=target.anim_in,
            anim_out=target.anim_out,
            anim_duration=min(0.6, max(0.15, slot.duration / 4.0)),
            text_style=style,
            ai_metadata={"template_id": target.id, "template_slot": slot.key, "template_role": slot.role},
        )
        result.clips.append(PlacedClip(clip=clip, track_type="text"))

    # Slots in the same group share a right edge. Without this, a name plate's second line is
    # aligned to the frame margin by its own font size and its edge does not meet the name's.
    for group in {slot.align_group for slot in target.text_slots if slot.align_group}:
        members = [c for c in result.clips
                   if target.slot(str(c.clip.ai_metadata.get("template_slot", "")))
                   and target.slot(str(c.clip.ai_metadata["template_slot"])).align_group == group]
        measured = []
        for placed in members:
            box = boxes.get(str(placed.clip.ai_metadata["template_slot"]))
            if box:
                # In Arabic the group hangs off its right edge, in English off its left one.
                edge = placed.clip.pos_x + box[2] if language == "ar" else placed.clip.pos_x - box[2]
                measured.append((placed, edge))
        if len(measured) < 2:
            continue
        target_edge = min(edge for _placed, edge in measured) if language == "ar" else \
            max(edge for _placed, edge in measured)
        for placed, edge in measured:
            placed.clip.pos_x += target_edge - edge

    if target.media_slots:
        result.warnings.append(
            "media needed: " + ", ".join(slot.label_en for slot in target.media_slots))
    return result


def insert_template(project, application: TemplateApplication) -> List[str]:
    """Put an applied template on the project's tracks and return the clip ids added.

    Separate from apply_template so the preview, the tests and the undo stack all see the same
    clips: nothing touches the project until this is called.
    """
    added: List[str] = []
    # One undo step for the whole insertion. add_track() pushes a snapshot of its own, so without
    # the group a single Ctrl+Z would undo only the new track and leave the clips behind.
    with project.undo_group():
        for placed in application.clips:
            track = next((t for t in project.tracks if t.track_type == placed.track_type), None)
            if track is None:
                track = project.add_track(placed.track_type)
            track.clips.append(placed.clip)
            added.append(placed.clip.id)
    return added


def get(template_id: str) -> Optional[Template]:
    for item in TEMPLATES:
        if item.id == template_id:
            return item
    return None


def by_category(category: str) -> List[Template]:
    """Templates in one category, or all of them when the category is empty (the gallery's "All")."""
    if not category:
        return list(TEMPLATES)
    return [item for item in TEMPLATES if item.category == category]


def categories() -> Sequence[Tuple[str, str, str]]:
    return CATEGORIES


TEMPLATES: Tuple[Template, ...] = (
    Template(
        id="intro_bold", category="intro_outro", name_ar="مقدمة قوية", name_en="Bold intro",
        preferred_aspect="16:9", duration_s=5.0, accent_sticker="sparkle",
        text_slots=(
            TextSlot("title", "العنوان", "Title", "عنوان الفيديو", "Your video title", "title",
                     0.5, 0.44, 0.4, 3.2),
            TextSlot("subtitle", "العنوان الفرعي", "Subtitle", "سطر توضيحي قصير", "A short line underneath",
                     "subtitle", 0.5, 0.56, 0.7, 2.6, color_hex="#CFFAFE"),
        ),
    ),
    Template(
        id="outro_thanks", category="intro_outro", name_ar="خاتمة ودعوة", name_en="Outro with a call to action",
        preferred_aspect="16:9", duration_s=5.0, accent_sticker="heart",
        text_slots=(
            TextSlot("thanks", "الشكر", "Thanks", "شكرًا للمشاهدة", "Thanks for watching", "title",
                     0.5, 0.42, 0.3, 3.0),
            TextSlot("cta", "الدعوة", "Call to action", "اشترك في القناة", "Subscribe for more", "cta",
                     0.5, 0.55, 1.0, 2.4, color_hex="#FFD60A"),
        ),
    ),
    Template(
        id="reels_hook", category="reels_shorts", name_ar="خطاف ريلز", name_en="Reels hook",
        preferred_aspect="9:16", duration_s=8.0, accent_sticker="flame",
        text_slots=(
            TextSlot("hook", "الجملة الأولى", "Hook", "أول 3 ثوانٍ تحدد كل شيء", "The first three seconds decide everything",
                     "title", 0.5, 0.30, 0.2, 2.5),
            TextSlot("body", "المحتوى", "Body", "اكتب فكرتك هنا", "Put your point here", "subtitle",
                     0.5, 0.45, 2.7, 2.6),
            TextSlot("cta", "الدعوة", "Call to action", "تابع للمزيد", "Follow for more", "cta",
                     0.5, 0.80, 5.5, 2.2, color_hex="#FFD60A"),
        ),
    ),
    Template(
        id="shorts_caption", category="reels_shorts", name_ar="تعليق شورتس", name_en="Shorts caption",
        preferred_aspect="9:16", duration_s=6.0,
        text_slots=(
            TextSlot("line1", "السطر الأول", "Line one", "اكتب هنا", "Write here", "subtitle",
                     0.5, 0.72, 0.2, 2.6, background=True),
            TextSlot("line2", "السطر الثاني", "Line two", "ثم هنا", "Then here", "subtitle",
                     0.5, 0.80, 2.8, 2.6, background=True),
        ),
    ),
    Template(
        id="product_price", category="product", name_ar="منتج وسعر", name_en="Product and price",
        preferred_aspect="16:9", duration_s=6.0, accent_sticker="star",
        media_slots=(MediaSlot("product", "صورة المنتج", "Product shot", "image"),),
        text_slots=(
            TextSlot("name", "اسم المنتج", "Product name", "اسم المنتج", "Product name", "title",
                     0.5, 0.22, 0.2, 3.0),
            TextSlot("price", "السعر", "Price", "١٠٠٠ جنيه", "EGP 1,000", "price",
                     0.5, 0.80, 0.6, 3.0, color_hex="#FFD60A"),
            TextSlot("cta", "الدعوة", "Call to action", "اطلبه الآن", "Order now", "cta",
                     0.5, 0.90, 1.0, 2.4, color_hex="#FFFFFF"),
        ),
    ),
    Template(
        id="product_features", category="product", name_ar="ثلاث ميزات", name_en="Three features",
        preferred_aspect="16:9", duration_s=9.0, accent_sticker="check",
        text_slots=(
            TextSlot("f1", "الميزة الأولى", "Feature one", "الميزة الأولى", "First feature", "subtitle",
                     0.5, 0.30, 0.2, 2.6),
            TextSlot("f2", "الميزة الثانية", "Feature two", "الميزة الثانية", "Second feature", "subtitle",
                     0.5, 0.45, 2.8, 2.6),
            TextSlot("f3", "الميزة الثالثة", "Feature three", "الميزة الثالثة", "Third feature", "subtitle",
                     0.5, 0.60, 5.4, 2.6),
            TextSlot("cta", "الدعوة", "Call to action", "جرّبه اليوم", "Try it today", "cta",
                     0.5, 0.82, 8.0, 1.0, color_hex="#FFD60A"),
        ),
    ),
    Template(
        id="lesson_step", category="educational", name_ar="خطوة تعليمية", name_en="Lesson step",
        preferred_aspect="16:9", duration_s=6.0, accent_sticker="lightning",
        text_slots=(
            TextSlot("step", "رقم الخطوة", "Step number", "الخطوة ١", "Step 1", "label",
                     0.14, 0.14, 0.0, 6.0, color_hex="#FFD60A"),
            TextSlot("title", "عنوان الخطوة", "Step title", "عنوان الخطوة", "What this step does", "title",
                     0.5, 0.24, 0.2, 3.0),
            TextSlot("note", "ملاحظة", "Note", "ملاحظة قصيرة", "A short note", "subtitle",
                     0.5, 0.36, 0.4, 3.0, color_hex="#CFFAFE"),
        ),
    ),
    Template(
        id="photo_show", category="photo_show", name_ar="عرض صور", name_en="Photo show",
        preferred_aspect="16:9", duration_s=8.0, accent_sticker="sparkle",
        media_slots=(MediaSlot("photos", "الصور", "Photos", "image"),),
        text_slots=(
            TextSlot("title", "العنوان", "Title", "ذكرى جميلة", "A good memory", "title",
                     0.5, 0.40, 0.2, 3.0),
            TextSlot("date", "التاريخ", "Date", "ديسمبر ٢٠٢٦", "December 2026", "subtitle",
                     0.5, 0.52, 0.6, 3.0, color_hex="#CFFAFE"),
        ),
    ),
    Template(
        id="lower_third_name", category="lower_third", name_ar="شارة اسم", name_en="Name plate",
        preferred_aspect="16:9", duration_s=4.0,
        text_slots=(
            TextSlot("name", "الاسم", "Name", "الاسم الكامل", "Full name", "lower_third",
                     0.24, 0.82, 0.1, 3.6, background=True, align_group="plate"),
            TextSlot("role", "الصفة", "Role", "المهنة أو الصفة", "Role or title", "label",
                     0.24, 0.89, 0.2, 3.4, color_hex="#CFFAFE", bold=False, align_group="plate"),
        ),
    ),
    Template(
        id="title_animated", category="animated_title", name_ar="عنوان متحرك", name_en="Animated title",
        preferred_aspect="16:9", duration_s=4.0,
        text_slots=(
            TextSlot("title", "العنوان", "Title", "عنوان كبير", "A big title", "title",
                     0.5, 0.48, 0.0, 4.0),
        ),
    ),
)
