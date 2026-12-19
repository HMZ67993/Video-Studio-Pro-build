# Test fonts

`TestArabicOnly-Regular.ttf` exists because the per-glyph fallback tests need a font that has
Arabic and no Latin. Picking one by family name made those tests depend on the machine: the box
they were written on has Noto Sans Arabic installed, and a Windows runner has neither Noto nor
DejaVu, so `resolve_font` fell through its fallback chain to a font that covers both scripts and the
test asserted the opposite of what it meant. A shipped fixture is the same font everywhere.

Source: Noto Naskh Arabic Regular, from the Debian package `fonts-noto-core` 20201225-1build1
(`/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf`).
Copyright 2019-2020 Google LLC. SIL Open Font License 1.1; the licence text is `OFL.txt` in this
folder.

What was changed: subset to U+0020, U+0600-U+06FF and U+FE70-U+FEFF. That keeps the Arabic letters,
the presentation forms a shaper produces when HarfBuzz/raqm is unavailable, and the space, and
removes every Latin glyph on purpose. The family was renamed to "Test Arabic Only" so no Noto name
is reused, which is OFL condition 3.

Regenerate with:

    python3 - <<'EOF'
    from fontTools import subset
    src = "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf"
    out = "tests/fixtures/fonts/TestArabicOnly-Regular.ttf"
    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.notdef_outline = True
    options.recalc_bounds = True
    options.drop_tables += ["DSIG"]
    font = subset.load_font(src, options)
    s = subset.Subsetter(options=options)
    s.populate(unicodes=[0x20] + list(range(0x0600, 0x0700)) + list(range(0xFE70, 0xFF00)))
    s.subset(font)
    names = {1: "Test Arabic Only", 3: "TestArabicOnly-1.0", 4: "Test Arabic Only",
             6: "TestArabicOnly-Regular", 16: "Test Arabic Only", 17: "Regular",
             21: "Test Arabic Only", 22: "Regular"}
    for record in font["name"].names:
        if record.nameID in names:
            record.string = names[record.nameID]
    subset.save_font(font, out, options)
    EOF

This folder is a test fixture. It is not part of the build: Nuitka is told `--nofollow-import-to=tests`
and the ZIP is made from `dist/`, so nothing here ships to a buyer.
