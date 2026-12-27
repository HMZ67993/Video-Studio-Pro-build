# -*- coding: utf-8 -*-
"""Show a Pro control as available but locked, rather than hiding it.

He was explicit that the free edition must not feel like a crippled demo. Hiding a Pro control makes
the application look like it cannot do the thing; disabling it with the reason in front of the user
says what it is and what unlocks it. Every gate in the interface goes through here, and every
decision comes from video_studio_entitlements, so the interface cannot invent a rule of its own.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QMessageBox, QWidget

import video_studio_entitlements as ent
from video_studio_i18n import tr

LOCK_MARK = " 🔒"


def lock_note(key: str, lang: str) -> str:
    return tr("locked_suffix", lang)


def tooltip(key: str, lang: str) -> str:
    return tr("locked_tooltip", lang, reason=ent.reason(key, lang))


def apply_lock(widget: Optional[QWidget], key: str, lang: str) -> bool:
    """Disable a control that this copy may not use, and say why. True when it stayed enabled."""
    if widget is None:
        return True
    if ent.allowed(key):
        return True
    widget.setEnabled(False)
    widget.setToolTip(tooltip(key, lang))
    return False


def lock_combo_item(combo: QComboBox, index: int, key: str, lang: str) -> None:
    """Mark one entry of a combo as Pro and make it unselectable."""
    if ent.allowed(key) or index < 0:
        return
    combo.setItemText(index, combo.itemText(index) + LOCK_MARK)
    model = combo.model()
    item = model.item(index) if hasattr(model, "item") else None
    if item is not None:
        item.setEnabled(False)
    combo.setItemData(index, tooltip(key, lang), 3)  # Qt.ToolTipRole


FAMILY_ROLE = int(Qt.ItemDataRole.UserRole) + 1


def mark_locked_families(combo: QComboBox, lang: str) -> int:
    """Mark every family this copy may not use, and return how many were marked.

    A free copy has three fonts, so the box itself must stay usable; only the families are locked.

    The mark goes in the item's *text*, which is what QFontComboBox reports as the current family -
    so a marked box reports "DejaVu Sans <mark>" and any allowlist check then runs against a name
    with a symbol in it. The real family is stored on every row here, mark or no mark, and
    `family_name()` is how the rest of the code asks for it.
    """
    # Every non-free family shares one policy decision. Calling font_allowed() for each row
    # re-read and re-validated the local entitlement document hundreds of times while opening
    # the popup. Resolve the signed policy once, then only touch rows whose state actually changes.
    custom_fonts_allowed = ent.allowed("custom_fonts")
    free_families = {str(name).strip().casefold() for name in ent.free_fonts()}
    locked_tip = tooltip("custom_fonts", lang) if not custom_fonts_allowed else ""
    model = combo.model()
    marked = 0
    for row in range(combo.count()):
        text = combo.itemText(row)
        stored = combo.itemData(row, FAMILY_ROLE)
        text_family = text.replace(LOCK_MARK, "").strip()
        family = stored.strip() if isinstance(stored, str) and stored.strip() == text_family else text_family
        if not family:
            continue
        if not isinstance(stored, str) or stored.strip() != family:
            combo.setItemData(row, family, FAMILY_ROLE)

        should_lock = not custom_fonts_allowed and family.casefold() not in free_families
        has_lock = LOCK_MARK in text
        item = model.item(row) if hasattr(model, "item") else None
        if should_lock:
            if not has_lock:
                combo.setItemText(row, family + LOCK_MARK)
            if item is not None and item.toolTip() != locked_tip:
                item.setToolTip(locked_tip)
            marked += 1
        else:
            if has_lock:
                combo.setItemText(row, family)
            if item is not None and has_lock:
                item.setToolTip("")
    return marked


def family_name(combo: QComboBox) -> str:
    """The real family name for the current row, without the lock mark.

    QFontComboBox builds its current font from the item text, so `currentFont().family()` carries
    the mark once a family is locked. This reads the family that was stored when the list was
    marked, and falls back to stripping the mark for a box that was never marked.
    """
    row = combo.currentIndex()
    if row >= 0:
        stored = combo.itemData(row, FAMILY_ROLE)
        if isinstance(stored, str) and stored.strip():
            return stored.strip()
    return combo.currentText().replace(LOCK_MARK, "").strip()


def explain(parent: Optional[QWidget], key: str, lang: str) -> None:
    QMessageBox.information(
        parent, tr("locked_title", lang),
        tr("locked_body", lang, reason=ent.reason(key, lang)),
    )


def guarded(parent: Optional[QWidget], key: str, lang: str, action: Callable[[], Any]) -> bool:
    """Run the action if this copy may use the feature; otherwise explain and do nothing."""
    if ent.allowed(key):
        action()
        return True
    explain(parent, key, lang)
    return False
