# -*- coding: utf-8 -*-
"""VSP feature identifiers and display metadata, aligned with Preview D1 registry v1."""
from dataclasses import dataclass
from typing import Dict, FrozenSet, Tuple

@dataclass(frozen=True)
class Feature:
    feature_id: str
    name_en: str
    name_ar: str
    category: str

FEATURES: Tuple[Feature, ...] = (
    Feature("ai_auto_cutout", "Smart person cutout", "عزل الشخص تلقائياً", "ai_tools"),
    Feature("ai_auto_reframe", "Auto reframe", "إعادة التأطير التلقائي", "ai_tools"),
    Feature("ai_beat_detection", "Music beat detection", "كشف إيقاع الموسيقى", "ai_tools"),
    Feature("ai_motion_tracking", "Motion tracking", "تتبّع الحركة", "ai_tools"),
    Feature("ai_noise_reduction", "Audio noise reduction", "تقليل ضوضاء الصوت", "ai_tools"),
    Feature("ai_scene_split", "Scene detection and auto split", "كشف المشاهد والتقسيم التلقائي", "ai_tools"),
    Feature("ai_silence_remover", "Silence remover", "إزالة الصمت", "ai_tools"),
    Feature("ai_whisper_captions", "Automatic captions (Whisper)", "ترجمة تلقائية (Whisper)", "ai_tools"),
    Feature("app_language", "Arabic and English interface", "واجهة عربية وإنجليزية", "application"),
    Feature("app_updates", "Update check", "فحص التحديثات", "operational"),
    Feature("appearance_themes", "Theme and accent colours", "المظهر والألوان", "application"),
    Feature("audio_ducking", "Auto ducking", "خفض الموسيقى تلقائياً", "audio"),
    Feature("audio_equalizer", "Audio equaliser", "معادل الصوت", "audio"),
    Feature("audio_level_fades", "Volume, fades and pan", "المستوى والتلاشي والاتجاه", "audio"),
    Feature("audio_preview", "Audio preview playback", "معاينة الصوت", "playback_preview"),
    Feature("audio_recording", "Microphone recording", "التسجيل من الميكروفون", "audio"),
    Feature("audio_templates", "Audio templates", "قوالب الصوت", "audio"),
    Feature("audio_volume_curve", "Audio level curve", "منحنى مستوى الصوت", "audio"),
    Feature("chroma_key", "Chroma key", "مفتاح اللون", "video_effects"),
    Feature("clip_duplicate", "Duplicate clip", "تكرار المقطع", "editing_timeline"),
    Feature("clip_freeze_frame", "Freeze frame", "تجميد إطار", "video_effects"),
    Feature("clip_move", "Move clip", "تحريك المقطع", "editing_timeline"),
    Feature("clip_paste", "Copy and paste clips", "نسخ ولصق المقاطع", "editing_timeline"),
    Feature("clip_speed_change", "Constant speed change", "تغيير سرعة ثابت", "video_effects"),
    Feature("clip_speed_curve", "Speed curve", "منحنى السرعة", "video_effects"),
    Feature("clip_split", "Split clip", "تقسيم المقطع", "editing_timeline"),
    Feature("clip_trim", "Trim clip", "قص المقطع", "editing_timeline"),
    Feature("color_grade", "Colour grading", "تصحيح الألوان", "video_effects"),
    Feature("cube_lut", "Cube LUT", "ملف LUT", "video_effects"),
    Feature("custom_fonts", "Font library", "مكتبة الخطوط", "text_titles"),
    Feature("detach_audio", "Detach audio from video", "فصل الصوت عن الفيديو", "audio"),
    Feature("export_4k", "4K export", "تصدير 4K", "export_render"),
    Feature("export_audio_mix", "Audio mix on export", "مزج الصوت عند التصدير", "audio"),
    Feature("export_nvenc", "NVENC hardware encoding", "ترميز NVENC", "export_render"),
    Feature("export_quality_presets", "Quality presets", "إعدادات الجودة", "export_render"),
    Feature("export_video", "Export video", "تصدير الفيديو", "export_render"),
    Feature("export_wav_audio", "Export audio as WAV", "تصدير الصوت WAV", "audio"),
    Feature("file_integrity_check", "File integrity check", "سلامة الملفات", "operational"),
    Feature("in_app_guide", "In-app guide", "الدليل داخل البرنامج", "application"),
    Feature("keyframes", "Keyframes", "إطارات مفتاحية", "video_effects"),
    Feature("licence_activation", "Licence activation", "تفعيل الترخيص", "operational"),
    Feature("licence_offline_grace", "Offline grace period", "فترة العمل دون اتصال", "operational"),
    Feature("mask_effect", "Mask", "قناع", "video_effects"),
    Feature("media_bin_restore", "Media bin restored on open", "استعادة قائمة الوسائط عند الفتح", "media_project"),
    Feature("media_import", "Import media", "استيراد الوسائط", "media_project"),
    Feature("media_thumbnails", "Media thumbnails", "صور مصغّرة للوسائط", "media_project"),
    Feature("payment_options", "Purchase options and manual payment", "خيارات الشراء والدفع اليدوي", "operational"),
    Feature("preview_canvas_transform", "Canvas move and scale", "تحريك وتحجيم العناصر", "playback_preview"),
    Feature("preview_playback", "Preview playback", "معاينة التشغيل", "playback_preview"),
    Feature("project_new", "New project", "مشروع جديد", "media_project"),
    Feature("project_open_save", "Open and save project", "فتح وحفظ المشروع", "media_project"),
    Feature("project_recent_files", "Recent projects", "المشاريع الأخيرة", "media_project"),
    Feature("proxy_media", "Proxy media", "وسائط بديلة للمعاينة", "editing_timeline"),
    Feature("ripple_delete", "Ripple delete", "حذف مع سحب", "editing_timeline"),
    Feature("social_export_presets", "Social export presets", "إعدادات النشر الاجتماعي", "export_render"),
    Feature("stabilization", "Video stabilization", "تثبيت الفيديو", "video_effects"),
    Feature("sticker_library", "Sticker library", "مكتبة الملصقات", "stickers"),
    Feature("sticker_own_images", "Your own sticker images", "صورك كملصقات", "stickers"),
    Feature("subtitle_styles", "Subtitle styles", "أنماط الترجمة", "subtitles"),
    Feature("subtitles_arabic_layout", "Arabic subtitle layout", "تنسيق الترجمة العربية", "subtitles"),
    Feature("subtitles_bilingual", "Bilingual subtitles", "ترجمة ثنائية اللغة", "subtitles"),
    Feature("subtitles_editor", "Subtitle editor", "محرر الترجمة", "subtitles"),
    Feature("subtitles_srt_io", "SRT import and export", "استيراد وتصدير SRT", "subtitles"),
    Feature("templates_library", "Template library", "مكتبة القوالب", "templates"),
    Feature("text_animations", "Text in and out animations", "حركات دخول وخروج النص", "text_titles"),
    Feature("text_box", "Text background box", "خلفية النص", "text_titles"),
    Feature("text_clips", "Text and titles", "النصوص والعناوين", "text_titles"),
    Feature("text_glow", "Text glow", "توهج النص", "text_titles"),
    Feature("text_outline", "Text outline", "حدود النص", "text_titles"),
    Feature("text_presets", "Text style presets", "قوالب تنسيق النص", "text_titles"),
    Feature("text_reflection", "Text reflection", "انعكاس النص", "text_titles"),
    Feature("text_shadow", "Text shadow", "ظل النص", "text_titles"),
    Feature("timeline_markers", "Timeline markers", "علامات التايم لاين", "editing_timeline"),
    Feature("timeline_multi_track", "Multi-track timeline", "تايم لاين متعدد المسارات", "editing_timeline"),
    Feature("timeline_range_remove", "Remove a time range", "حذف نطاق زمني", "editing_timeline"),
    Feature("timeline_snapping", "Snapping", "الالتصاق", "editing_timeline"),
    Feature("transition_ab", "A/B transitions", "انتقالات بين المقاطع", "transitions"),
    Feature("undo_redo", "Undo and redo", "تراجع وإعادة", "editing_timeline"),
)
OPERATIONAL_CAPABILITIES: Tuple[Feature, ...] = tuple(f for f in FEATURES if f.category == 'operational')
REQUIRED_FREE_FEATURE_IDS: FrozenSet[str] = frozenset(["app_language","appearance_themes","audio_level_fades","audio_preview","audio_recording","audio_templates","chroma_key","clip_duplicate","clip_freeze_frame","clip_move","clip_paste","clip_speed_change","clip_split","clip_trim","color_grade","cube_lut","detach_audio","export_audio_mix","export_quality_presets","export_video","export_wav_audio","in_app_guide","keyframes","mask_effect","media_bin_restore","media_import","media_thumbnails","preview_canvas_transform","preview_playback","project_new","project_open_save","project_recent_files","proxy_media","ripple_delete","stabilization","subtitles_arabic_layout","subtitles_editor","subtitles_srt_io","text_animations","text_box","text_clips","text_glow","text_presets","text_reflection","timeline_markers","timeline_multi_track","timeline_range_remove","timeline_snapping","transition_ab","undo_redo"])
FEATURE_IDS: FrozenSet[str] = frozenset(f.feature_id for f in FEATURES if f.category != 'operational')
OPERATIONAL_IDS: FrozenSet[str] = frozenset(f.feature_id for f in OPERATIONAL_CAPABILITIES)
ALL_IDS: FrozenSet[str] = frozenset(f.feature_id for f in FEATURES)
PRO_ONLY_FEATURE_IDS: FrozenSet[str] = frozenset({
    "export_4k", "export_nvenc",
    "ai_auto_cutout", "ai_auto_reframe", "ai_beat_detection", "ai_motion_tracking",
    "ai_noise_reduction", "ai_scene_split", "ai_silence_remover", "ai_whisper_captions",
    "audio_volume_curve", "clip_speed_curve", "audio_ducking", "audio_equalizer",
    "subtitle_styles", "subtitles_bilingual", "templates_library", "social_export_presets",
    "custom_fonts", "text_shadow", "text_outline", "sticker_library", "sticker_own_images",
})
if not PRO_ONLY_FEATURE_IDS.issubset(ALL_IDS):
    raise RuntimeError("Pro-only feature registry contains an unknown feature id")
if REQUIRED_FREE_FEATURE_IDS & PRO_ONLY_FEATURE_IDS:
    raise RuntimeError("A Pro-only feature is marked as required Free")
BY_ID: Dict[str, Feature] = {f.feature_id: f for f in FEATURES}

def known(feature_id: str) -> bool:
    return feature_id in ALL_IDS

def is_operational(feature_id: str) -> bool:
    return feature_id in OPERATIONAL_IDS

def category_of(feature_id: str) -> str:
    feature = BY_ID.get(feature_id)
    return feature.category if feature else ''
