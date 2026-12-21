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
    # Do not shortcut on the local Pro licence: the signed server document may independently
    # deny custom fonts for a particular binding, even when the licence itself is Pro.
    model = combo.model()
    marked = 0
    for row in range(combo.count()):
        family = combo.itemText(row).replace(LOCK_MARK, "").strip()
        combo.setItemData(row, family, FAMILY_ROLE)
        if not family or ent.font_allowed(family):
            continue
        if LOCK_MARK not in combo.itemText(row):
            combo.setItemText(row, family + LOCK_MARK)
        item = model.item(row) if hasattr(model, "item") else None
        if item is not None:
            item.setToolTip(tooltip("custom_fonts", lang))
        marked += 1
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
