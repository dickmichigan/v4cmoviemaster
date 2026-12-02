"""The raw colour data of the themes: the base ("Coffee") palette and the colour roles, grouped as
Settings → Theme shows them. No imports, so theme.py and themes.py can both use it."""

# ---------------------------------------------------------------- palette
# Duotone: neutral charcoal greys for the page and panels, warm coffee-brown greys for the
# cards that sit on them, a cooler grey for inputs, and caramel as the single accent.
# Every colour the app draws comes from these roles (Settings → Theme edits them); a few tints,
# like the green "finished" and red "failed" cards, are derived from them in set_palette().
# This is the "Coffee" scheme: the base every built-in scheme is derived from (see themes.py). The
# app's default scheme (theme.DEFAULT_PALETTE) is "Midnight".
COFFEE_PALETTE = {
    # backgrounds
    "bg": "#121110",             # page: near-black charcoal
    "panel": "#1b1918",          # panels: neutral grey
    "panel_hi": "#211f1d",
    "card": "#2a2420",           # cards: brown-grey
    "card_hi": "#342c27",
    "card_border": "#3a322c",
    "card_border_hi": "#4a3f37",
    # inputs and lines
    "input": "#252423",          # inputs: cool grey
    "input_hi": "#2e2c2b",
    "border": "#2e2a27",
    "border_hi": "#4a413b",
    # text
    "text": "#efe6dd",
    "muted": "#a3958a",
    "faint": "#6f655d",
    # accent
    "accent": "#c8925f",         # caramel
    "accent_hi": "#dcaa7a",
    "accent_dim": "#5c4532",
    "accent_text": "#1a120d",
    "select": "#3b2d23",
    "select_border": "#7d5c43",
    "tab_border": "#4d3d31",
    "encode_pill": "#e2ceba",          # what gets encoded (1080p 3200k, ...): neutral, a hint of accent
    # buttons
    "button": "#2e2c2b",
    "button_hover": "#3a3633",
    "button_pressed": "#2a2725",
    "button_border": "#4a413b",
    "button_border_hover": "#5e544d",
    # task states (the same in every built-in theme)
    "running": "#c8925f",        # work in progress: the original caramel orange-yellow
    "running_card": "#2f271e",   # a card that's processing
    "done": "#86c274",           # finished work
    "done_card": "#232c24",      # a finished card
    "failed": "#e0645a",         # failed work
    "failed_card": "#2e201f",    # a failed card
    "danger_text": "#f2908a",
}

# Shown in Settings → Theme, in this order.
PALETTE_GROUPS = [
    ("Backgrounds", [("bg", "Page"), ("panel", "Panels"), ("panel_hi", "Raised panels"),
                     ("card", "Cards"), ("card_hi", "Cards (hover)"), ("card_border", "Card outline"),
                     ("card_border_hi", "Card outline (hover)")]),
    ("Inputs and lines", [("input", "Inputs"), ("input_hi", "Inputs (raised)"), ("border", "Lines"),
                          ("border_hi", "Lines (strong)")]),
    ("Text", [("text", "Text"), ("muted", "Muted text"), ("faint", "Faint text")]),
    ("Accent", [("accent", "Accent"), ("accent_hi", "Accent (bright)"), ("accent_dim", "Accent (dim)"),
                ("accent_text", "Text on accent"), ("select", "Selection"),
                ("select_border", "Selection outline"), ("tab_border", "Selected tab outline"),
                ("encode_pill", "Encode pills")]),
    ("Buttons", [("button", "Button"), ("button_hover", "Button (hover)"), ("button_pressed", "Button (pressed)"),
                 ("button_border", "Button outline"), ("button_border_hover", "Button outline (hover)")]),
    ("In progress", [("running", "Progress colour"), ("running_card", "Card")]),
    ("Finished", [("done", "Finished colour"), ("done_card", "Card")]),
    ("Failed", [("failed", "Failed colour"), ("failed_card", "Card")]),
    ("Other", [("danger_text", "Delete / remove text")]),
]
PALETTE_KEYS = [k for _, rows in PALETTE_GROUPS for k, _ in rows]
