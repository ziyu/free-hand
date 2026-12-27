-- Free Hand's keys and window rules for Hyprland (Lua config), for a setup without the dotfiles
-- it comes from: require this file from hyprland.lua. Free Hand won't act without the STOP bind,
-- which it knows by its description, so keep that as it is.
--
-- Hyprland runs binds only for real keyboards, never for the AI's virtual one, so the AI can't
-- press any of these.

hl.bind("SUPER + Escape", hl.dsp.exec_cmd("freehand stop"),
    { description = "Stop the screen AI", submap_universal = true, locked = true })
hl.bind("SUPER + SHIFT + Escape", hl.dsp.exec_cmd("freehand resume"),
    { description = "Resume the screen AI", submap_universal = true, locked = true })
hl.bind("SUPER + SHIFT + A", hl.dsp.exec_cmd("freehand prompt ask"), { description = "Ask the AI about the screen" })
hl.bind("SUPER + SHIFT + D", hl.dsp.exec_cmd("freehand prompt act"), { description = "Let the AI act on the screen" })
hl.bind("SUPER + SHIFT + R", hl.dsp.exec_cmd("freehand say --selection"), { description = "Read the selection aloud" })
hl.bind("SUPER + SHIFT + W", hl.dsp.workspace.toggle_special("freehand"), { description = "Show the screen AI's desktop" })

-- The AI's cursor is hidden for each screenshot: without a fade-out, or it is still in the picture
hl.layer_rule({
    name = "freehand-cursor",
    match = { namespace = "^freehand-cursor$" },
    no_anim = true,
})

-- The sandbox (a nested sway; its window's class is wlroots) lives in its own special
-- workspace and keeps drawing while hidden, or the AI's screenshots of it would hang
hl.window_rule({
    name = "freehand-sandbox",
    match = { class = "^wlroots$" },
    workspace = "special:freehand silent",
    render_unfocused = true,
})
