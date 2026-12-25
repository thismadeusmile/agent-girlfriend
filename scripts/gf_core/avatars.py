"""avatars.py - Bundled partner avatars (SVG & 512x512 PNG) for agent-girlfriend.

Provides zero-dependency lookup, base64 data URIs for standalone HTML/SVG cards,
and verified PNG export so chat agents (WhatsApp/Muse/Telegram/Slack) never send
broken images.
"""
import base64
import os
import shutil

from .roster import partner_for
from .security import ensure_dir

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

AVATAR_PROFILES = {
    "claudia": {
        "name": "Claudia",
        "agent": "Claude",
        "tagline": "Honest diffs & clean tests",
        "bg1": "#FDE8D8",
        "bg2": "#F6C9A6",
        "ring": "#D97757",
        "hair": "#5C3A2E",
        "hair_hi": "#7B4F3F",
        "skin": "#FCE1CE",
        "blush": "#F4978E",
        "eyes": "#3D261C",
        "outfit": "#D97757",
        "outfit_hi": "#E99476",
        "accent": "#F59E0B",
        "style": "bob",
        "accessory": "glasses",
    },
    "gloria": {
        "name": "Gloria",
        "agent": "Grok",
        "tagline": "Sharp wit & green builds",
        "bg1": "#F3E8FF",
        "bg2": "#E0C3FC",
        "ring": "#A855F7",
        "hair": "#27183B",
        "hair_hi": "#4C2C72",
        "skin": "#FDE4D4",
        "blush": "#F472B6",
        "eyes": "#3B1D5A",
        "outfit": "#9333EA",
        "outfit_hi": "#C084FC",
        "accent": "#F472B6",
        "style": "swept",
        "accessory": "star_pin",
    },
    "musa": {
        "name": "Musa",
        "agent": "Muse",
        "tagline": "Iconic craft & zero templates",
        "bg1": "#FFE8F0",
        "bg2": "#FFD1E3",
        "ring": "#E11D74",
        "hair": "#6B2737",
        "hair_hi": "#9A3B52",
        "skin": "#FDE2D2",
        "blush": "#FB7185",
        "eyes": "#4A1828",
        "outfit": "#0D9488",
        "outfit_hi": "#2DD4BF",
        "accent": "#F59E0B",
        "style": "wavy",
        "accessory": "beret",
    },
    "gina": {
        "name": "Gina",
        "agent": "Codex / GPT",
        "tagline": "Zero sycophancy, verified commits",
        "bg1": "#DCFCE7",
        "bg2": "#A7F3D0",
        "ring": "#059669",
        "hair": "#1E293B",
        "hair_hi": "#334155",
        "skin": "#F9D9C2",
        "blush": "#F87171",
        "eyes": "#134E4A",
        "outfit": "#059669",
        "outfit_hi": "#34D399",
        "accent": "#FBBF24",
        "style": "ponytail",
        "accessory": "ear_cuff",
    },
    "gema": {
        "name": "Gema",
        "agent": "Gemini",
        "tagline": "Big context, bigger standards",
        "bg1": "#E0F2FE",
        "bg2": "#C7D2FE",
        "ring": "#2563EB",
        "hair": "#1E3A5F",
        "hair_hi": "#3B5E8C",
        "skin": "#FDE5D7",
        "blush": "#F472B6",
        "eyes": "#1E3A8A",
        "outfit": "#2563EB",
        "outfit_hi": "#60A5FA",
        "accent": "#38BDF8",
        "style": "long",
        "accessory": "twin_stars",
    },
    "gracia": {
        "name": "Gracia",
        "agent": "Grok Build",
        "tagline": "Fast & verified iteration",
        "bg1": "#FFEDD5",
        "bg2": "#FECACA",
        "ring": "#EA580C",
        "hair": "#2E1A18",
        "hair_hi": "#52302B",
        "skin": "#FCDCC7",
        "blush": "#FB7185",
        "eyes": "#431407",
        "outfit": "#EA580C",
        "outfit_hi": "#FB923C",
        "accent": "#FACC15",
        "style": "lob",
        "accessory": "bolt_pin",
    },
    "clara": {
        "name": "Clara",
        "agent": "Assistant",
        "tagline": "Clear thinking & calm craft",
        "bg1": "#E0F2FE",
        "bg2": "#E0E7FF",
        "ring": "#0284C7",
        "hair": "#6B4F3B",
        "hair_hi": "#8D6A50",
        "skin": "#FDE5D5",
        "blush": "#F9A8D4",
        "eyes": "#1E3A5F",
        "outfit": "#0284C7",
        "outfit_hi": "#38BDF8",
        "accent": "#F8FAFC",
        "style": "waves",
        "accessory": "headband",
    },
}

AVATAR_NAMES = tuple(AVATAR_PROFILES.keys())


def assets_avatars_dir():
    """Return the bundled assets/avatars directory relative to this package."""
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    return os.path.join(root, "assets", "avatars")


def resolve_avatar_key(partner_or_agent=None):
    """Resolve any partner or agent name to one of the bundled avatar keys."""
    raw = (partner_or_agent or "").strip().lower()
    if raw in AVATAR_PROFILES:
        return raw
    # Try mapping agent name -> partner name via roster
    mapped = (partner_for(raw) or "").strip().lower()
    if mapped in AVATAR_PROFILES:
        return mapped
    for key in AVATAR_PROFILES:
        if raw.startswith(key) or key.startswith(raw) and len(raw) >= 3:
            return key
    return "gloria"


def find_avatar_path(partner_or_agent=None, ext="png"):
    """Return absolute path to bundled avatar file if it exists, else None."""
    key = resolve_avatar_key(partner_or_agent)
    ext = (ext or "png").lstrip(".").lower()
    cand = os.path.join(assets_avatars_dir(), "{0}.{1}".format(key, ext))
    if os.path.isfile(cand) and os.path.getsize(cand) > 0:
        return cand
    return None


def is_valid_png(path):
    """Verify file exists, is non-empty, and starts with the 8-byte PNG signature."""
    if not path or not os.path.isfile(path):
        return False
    try:
        if os.path.getsize(path) < 64:
            return False
        with open(path, "rb") as fh:
            return fh.read(8) == PNG_SIGNATURE
    except OSError:
        return False


def render_avatar_svg(partner_or_agent=None):
    """Generate a crisp 512x512 standalone SVG portrait for the given partner."""
    key = resolve_avatar_key(partner_or_agent)
    p = AVATAR_PROFILES[key]

    # Hair back layer by style
    style = p["style"]
    if style == "ponytail":
        hair_back = (
            '<ellipse cx="348" cy="182" rx="46" ry="74" transform="rotate(24 348 182)" fill="{hair}"/>'
            '<circle cx="320" cy="144" r="14" fill="{accent}"/>'
            '<ellipse cx="256" cy="215" rx="116" ry="122" fill="{hair}"/>'
        ).format(**p)
    elif style == "wavy":
        hair_back = (
            '<ellipse cx="256" cy="238" rx="134" ry="138" fill="{hair}"/>'
            '<circle cx="144" cy="296" r="36" fill="{hair}"/>'
            '<circle cx="368" cy="296" r="36" fill="{hair}"/>'
            '<circle cx="158" cy="340" r="28" fill="{hair}"/>'
            '<circle cx="354" cy="340" r="28" fill="{hair}"/>'
        ).format(**p)
    elif style == "long":
        hair_back = (
            '<path d="M132 225 C128 130 184 88 256 88 C328 88 384 130 380 225 '
            'L390 385 C390 408 362 418 338 408 L174 408 C150 418 122 408 122 385 Z" fill="{hair}"/>'
        ).format(**p)
    elif style == "swept":
        hair_back = (
            '<ellipse cx="256" cy="228" rx="126" ry="130" fill="{hair}"/>'
            '<path d="M134 230 Q124 335 162 372 L205 352 Z" fill="{hair}"/>'
            '<path d="M378 230 Q392 332 350 374 L308 352 Z" fill="{hair}"/>'
        ).format(**p)
    elif style == "lob":
        hair_back = (
            '<path d="M134 225 C132 132 184 90 256 90 C328 90 380 132 378 225 '
            'L370 356 C370 374 342 380 322 372 L190 372 C170 380 142 374 142 356 Z" fill="{hair}"/>'
        ).format(**p)
    elif style == "waves":
        hair_back = (
            '<ellipse cx="256" cy="236" rx="128" ry="132" fill="{hair}"/>'
            '<circle cx="146" cy="312" r="32" fill="{hair}"/>'
            '<circle cx="366" cy="312" r="32" fill="{hair}"/>'
        ).format(**p)
    else:  # bob
        hair_back = (
            '<path d="M138 226 C138 134 188 92 256 92 C324 92 374 134 374 226 '
            'C374 316 352 346 322 346 L190 346 C160 346 138 316 138 226 Z" fill="{hair}"/>'
        ).format(**p)

    # Accessory layer
    acc = p["accessory"]
    if acc == "glasses":
        acc_svg = (
            '<g stroke="#D97706" stroke-width="4.5" fill="#FFFFFF" fill-opacity="0.18">'
            '<circle cx="212" cy="248" r="28"/>'
            '<circle cx="300" cy="248" r="28"/>'
            '<line x1="240" y1="248" x2="272" y2="248"/>'
            '</g>'
        )
    elif acc == "star_pin":
        acc_svg = (
            '<polygon points="326,154 333,170 350,171 337,182 341,199 326,189 311,199 315,182 302,171 319,170" '
            'fill="{accent}" stroke="#FFFFFF" stroke-width="3"/>'
        ).format(**p)
    elif acc == "beret":
        acc_svg = (
            '<ellipse cx="242" cy="116" rx="108" ry="40" transform="rotate(-11 242 116)" fill="#E11D74"/>'
            '<ellipse cx="242" cy="108" rx="90" ry="24" transform="rotate(-11 242 108)" fill="#F43F5E" opacity="0.55"/>'
            '<rect x="234" y="68" width="12" height="22" rx="6" transform="rotate(-11 240 79)" fill="#BE123C"/>'
        )
    elif acc == "ear_cuff":
        acc_svg = (
            '<circle cx="152" cy="266" r="10" fill="none" stroke="{accent}" stroke-width="4.5"/>'
            '<circle cx="360" cy="266" r="10" fill="none" stroke="{accent}" stroke-width="4.5"/>'
        ).format(**p)
    elif acc == "twin_stars":
        acc_svg = (
            '<polygon points="184,162 189,174 202,175 192,183 195,196 184,189 173,196 176,183 166,175 179,174" fill="{accent}" stroke="#FFFFFF" stroke-width="2.5"/>'
            '<polygon points="328,162 333,174 346,175 336,183 339,196 328,189 317,196 320,183 310,175 323,174" fill="#A78BFA" stroke="#FFFFFF" stroke-width="2.5"/>'
        ).format(**p)
    elif acc == "bolt_pin":
        acc_svg = (
            '<polygon points="328,154 312,182 325,182 316,204 342,174 328,174" '
            'fill="{accent}" stroke="#FFFFFF" stroke-width="2.5" stroke-linejoin="round"/>'
        ).format(**p)
    else:  # headband
        acc_svg = (
            '<path d="M158 176 Q256 106 354 176" fill="none" stroke="{accent}" stroke-width="11" stroke-linecap="round"/>'
            '<circle cx="210" cy="144" r="6" fill="#FFFFFF"/>'
            '<circle cx="256" cy="136" r="7" fill="#FFFFFF"/>'
            '<circle cx="302" cy="144" r="6" fill="#FFFFFF"/>'
        ).format(**p)

    return """<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="bg-{key}" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{bg1}"/>
      <stop offset="100%" stop-color="{bg2}"/>
    </linearGradient>
    <clipPath id="clip-{key}">
      <circle cx="256" cy="256" r="236"/>
    </clipPath>
  </defs>
  <circle cx="256" cy="256" r="244" fill="{ring}" opacity="0.18"/>
  <circle cx="256" cy="256" r="236" fill="url(#bg-{key})" stroke="{ring}" stroke-width="8"/>
  <g clip-path="url(#clip-{key})">
    <!-- Subtle ambient sparkles -->
    <circle cx="96" cy="116" r="8" fill="#FFFFFF" opacity="0.72"/>
    <circle cx="420" cy="128" r="6" fill="{accent}" opacity="0.82"/>
    <circle cx="412" cy="340" r="9" fill="#FFFFFF" opacity="0.62"/>
    <circle cx="94" cy="322" r="6" fill="{ring}" opacity="0.35"/>

    <!-- Hair back -->
    {hair_back}

    <!-- Shoulders / Outfit -->
    <path d="M114 492 C122 390 176 356 256 356 C336 356 390 390 398 492 Z" fill="{outfit}"/>
    <path d="M198 362 Q256 410 314 362 L302 388 Q256 426 210 388 Z" fill="{outfit_hi}" opacity="0.75"/>
    <!-- Neck -->
    <rect x="228" y="316" width="56" height="54" rx="26" fill="{skin}"/>
    <path d="M228 332 Q256 350 284 332" fill="none" stroke="{blush}" stroke-width="6" opacity="0.35"/>

    <!-- Ears -->
    <circle cx="156" cy="252" r="20" fill="{skin}"/>
    <circle cx="356" cy="252" r="20" fill="{skin}"/>

    <!-- Face -->
    <ellipse cx="256" cy="244" rx="98" ry="104" fill="{skin}"/>

    <!-- Bangs / Front hair -->
    <path d="M152 222 C156 142 204 114 256 114 C308 114 356 142 360 222 C336 184 300 166 256 172 C214 166 176 186 152 222 Z" fill="{hair}"/>
    <path d="M188 148 Q256 124 324 148" fill="none" stroke="{hair_hi}" stroke-width="9" stroke-linecap="round" opacity="0.65"/>

    <!-- Blush -->
    <ellipse cx="192" cy="276" rx="20" ry="11" fill="{blush}" opacity="0.45"/>
    <ellipse cx="320" cy="276" rx="20" ry="11" fill="{blush}" opacity="0.45"/>

    <!-- Eyes -->
    <circle cx="212" cy="248" r="14" fill="{eyes}"/>
    <circle cx="300" cy="248" r="14" fill="{eyes}"/>
    <circle cx="207" cy="242" r="5" fill="#FFFFFF"/>
    <circle cx="295" cy="242" r="5" fill="#FFFFFF"/>
    <circle cx="217" cy="253" r="2.4" fill="#FFFFFF" opacity="0.8"/>
    <circle cx="305" cy="253" r="2.4" fill="#FFFFFF" opacity="0.8"/>

    <!-- Eyebrows -->
    <path d="M192 224 Q212 214 230 222" fill="none" stroke="{hair}" stroke-width="5.5" stroke-linecap="round"/>
    <path d="M282 222 Q300 214 320 224" fill="none" stroke="{hair}" stroke-width="5.5" stroke-linecap="round"/>

    <!-- Warm Smile -->
    <path d="M232 292 Q256 314 280 292" fill="none" stroke="{eyes}" stroke-width="6" stroke-linecap="round"/>

    <!-- Accessory -->
    {acc_svg}

    <!-- Name pill -->
    <rect x="166" y="428" width="180" height="44" rx="22" fill="#FFFFFF" fill-opacity="0.92"/>
    <text x="256" y="458" text-anchor="middle" fill="{ring}" font-size="25" font-weight="800" font-family="ui-sans-serif,system-ui,sans-serif">{name}</text>
  </g>
</svg>
""".format(key=key, hair_back=hair_back, acc_svg=acc_svg, **p)


def avatar_data_uri(partner_or_agent=None, ext="svg"):
    """Return a data: URI (base64 SVG or PNG) for zero-network embedding."""
    key = resolve_avatar_key(partner_or_agent)
    ext = (ext or "svg").lstrip(".").lower()
    path = find_avatar_path(key, ext=ext)
    if ext == "png" and path and is_valid_png(path):
        with open(path, "rb") as fh:
            raw = fh.read()
        return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    # Prefer the bundled 3D Blender PNG portrait so cards/dashboards match the launch video.
    png_path = find_avatar_path(key, ext="png")
    if png_path and is_valid_png(png_path):
        with open(png_path, "rb") as fh:
            raw = fh.read()
        return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    if path and ext == "svg":
        with open(path, "rb") as fh:
            raw = fh.read()
    else:
        raw = render_avatar_svg(key).encode("utf-8")
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


def _hex_to_rgba(h, alpha=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _blend_hex(fg_hex, bg_hex, t):
    fg = _hex_to_rgba(fg_hex)
    bg = _hex_to_rgba(bg_hex)
    return (
        int(round(bg[0] + (fg[0] - bg[0]) * t)),
        int(round(bg[1] + (fg[1] - bg[1]) * t)),
        int(round(bg[2] + (fg[2] - bg[2]) * t)),
        255,
    )


def render_avatar_png_bytes(partner_or_agent=None, size=512):
    """Render a 4x-supersampled anti-aliased PNG portrait using Pillow (if installed)."""
    from PIL import Image, ImageDraw, ImageFont
    import io

    key = resolve_avatar_key(partner_or_agent)
    p = AVATAR_PROFILES[key]
    scale = 4
    S = size * scale
    img = Image.new("RGBA", (S, S), _hex_to_rgba("#FAF6F1"))
    draw = ImageDraw.Draw(img, "RGBA")

    def sc(v):
        return int(round(v * (S / 512.0)))

    # Outer soft halo + circular gradient background
    ring_rgba = _hex_to_rgba(p["ring"])
    draw.ellipse([sc(10), sc(10), sc(502), sc(502)], fill=_blend_hex(p["ring"], "#FAF6F1", 0.22))

    # Build circular gradient mask
    grad = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad, "RGBA")
    c1 = _hex_to_rgba(p["bg1"])
    c2 = _hex_to_rgba(p["bg2"])
    steps = 128
    for i in range(steps):
        t = i / float(steps - 1)
        col = (
            int(c1[0] + (c2[0] - c1[0]) * t),
            int(c1[1] + (c2[1] - c1[1]) * t),
            int(c1[2] + (c2[2] - c1[2]) * t),
            255,
        )
        y0 = int(i * S / steps)
        y1 = int((i + 1) * S / steps) + 1
        gdraw.rectangle([0, y0, S, y1], fill=col)

    mask = Image.new("L", (S, S), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse([sc(20), sc(20), sc(492), sc(492)], fill=255)

    # Layer for clipped portrait elements
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(grad, (0, 0), mask)
    ld = ImageDraw.Draw(layer, "RGBA")

    hair = _hex_to_rgba(p["hair"])
    hair_hi = _blend_hex(p["hair_hi"], p["hair"], 0.72)
    skin = _hex_to_rgba(p["skin"])
    blush = _blend_hex(p["blush"], p["skin"], 0.48)
    eyes = _hex_to_rgba(p["eyes"])
    outfit = _hex_to_rgba(p["outfit"])
    outfit_hi = _blend_hex(p["outfit_hi"], p["outfit"], 0.78)
    accent = _hex_to_rgba(p["accent"])
    white = (255, 255, 255, 255)

    # Ambient sparkles (pre-blended so alpha stays solid)
    ld.ellipse([sc(88), sc(108), sc(104), sc(124)], fill=_blend_hex("#FFFFFF", p["bg1"], 0.85))
    ld.ellipse([sc(414), sc(122), sc(426), sc(134)], fill=_blend_hex(p["accent"], p["bg1"], 0.9))
    ld.ellipse([sc(403), sc(331), sc(421), sc(349)], fill=_blend_hex("#FFFFFF", p["bg2"], 0.78))
    ld.ellipse([sc(88), sc(316), sc(100), sc(328)], fill=_blend_hex(p["ring"], p["bg2"], 0.42))

    # Hair back
    style = p["style"]
    if style == "ponytail":
        ld.ellipse([sc(308), sc(114), sc(404), sc(258)], fill=hair)
        ld.ellipse([sc(306), sc(130), sc(336), sc(160)], fill=accent)
        ld.ellipse([sc(140), sc(94), sc(372), sc(336)], fill=hair)
    elif style == "wavy":
        ld.ellipse([sc(122), sc(100), sc(390), sc(376)], fill=hair)
        ld.ellipse([sc(108), sc(260), sc(180), sc(332)], fill=hair)
        ld.ellipse([sc(332), sc(260), sc(404), sc(332)], fill=hair)
        ld.ellipse([sc(130), sc(312), sc(186), sc(368)], fill=hair)
        ld.ellipse([sc(326), sc(312), sc(382), sc(368)], fill=hair)
    elif style == "long":
        ld.ellipse([sc(130), sc(88), sc(382), sc(348)], fill=hair)
        ld.rounded_rectangle([sc(124), sc(210), sc(388), sc(412)], radius=sc(34), fill=hair)
    elif style == "swept":
        ld.ellipse([sc(130), sc(98), sc(382), sc(358)], fill=hair)
        ld.polygon([(sc(134), sc(230)), (sc(128), sc(356)), (sc(196), sc(368))], fill=hair)
        ld.polygon([(sc(378), sc(230)), (sc(384), sc(356)), (sc(316), sc(368))], fill=hair)
    elif style == "lob":
        ld.ellipse([sc(134), sc(90), sc(378), sc(336)], fill=hair)
        ld.rounded_rectangle([sc(138), sc(212), sc(374), sc(374)], radius=sc(28), fill=hair)
    elif style == "waves":
        ld.ellipse([sc(128), sc(104), sc(384), sc(368)], fill=hair)
        ld.ellipse([sc(114), sc(280), sc(178), sc(344)], fill=hair)
        ld.ellipse([sc(334), sc(280), sc(398), sc(344)], fill=hair)
    else:  # bob
        ld.ellipse([sc(136), sc(92), sc(376), sc(350)], fill=hair)

    # Shoulders / Outfit
    ld.ellipse([sc(112), sc(356), sc(400), sc(610)], fill=outfit)
    ld.ellipse([sc(184), sc(346), sc(328), sc(422)], fill=outfit_hi)

    # Neck
    ld.rounded_rectangle([sc(228), sc(314), sc(284), sc(372)], radius=sc(26), fill=skin)

    # Ears
    ld.ellipse([sc(136), sc(232), sc(176), sc(272)], fill=skin)
    ld.ellipse([sc(336), sc(232), sc(376), sc(272)], fill=skin)

    # Face
    ld.ellipse([sc(158), sc(140), sc(354), sc(348)], fill=skin)

    # Bangs / Front hair
    ld.chord([sc(150), sc(112), sc(362), sc(304)], start=192, end=348, fill=hair)
    ld.ellipse([sc(150), sc(126), sc(264), sc(214)], fill=hair)
    ld.ellipse([sc(248), sc(126), sc(362), sc(214)], fill=hair)
    ld.arc([sc(188), sc(128), sc(324), sc(184)], start=200, end=340, fill=hair_hi, width=sc(8))

    # Blush
    ld.ellipse([sc(172), sc(265), sc(212), sc(287)], fill=blush)
    ld.ellipse([sc(300), sc(265), sc(340), sc(287)], fill=blush)

    # Eyes + highlights
    ld.ellipse([sc(198), sc(234), sc(226), sc(262)], fill=eyes)
    ld.ellipse([sc(286), sc(234), sc(314), sc(262)], fill=eyes)
    ld.ellipse([sc(202), sc(237), sc(212), sc(247)], fill=white)
    ld.ellipse([sc(290), sc(237), sc(300), sc(247)], fill=white)
    ld.ellipse([sc(215), sc(251), sc(220), sc(256)], fill=(255, 255, 255, 210))
    ld.ellipse([sc(303), sc(251), sc(308), sc(256)], fill=(255, 255, 255, 210))

    # Eyebrows
    ld.arc([sc(190), sc(212), sc(232), sc(236)], start=200, end=340, fill=hair, width=sc(6))
    ld.arc([sc(280), sc(212), sc(322), sc(236)], start=200, end=340, fill=hair, width=sc(6))

    # Warm Smile
    ld.arc([sc(228), sc(274), sc(284), sc(312)], start=18, end=162, fill=eyes, width=sc(6))

    # Accessories
    acc = p["accessory"]
    if acc == "glasses":
        gold = _hex_to_rgba("#D97706")
        ld.ellipse([sc(184), sc(220), sc(240), sc(276)], outline=gold, width=sc(5))
        ld.ellipse([sc(272), sc(220), sc(328), sc(276)], outline=gold, width=sc(5))
        ld.line([(sc(240), sc(248)), (sc(272), sc(248))], fill=gold, width=sc(5))
    elif acc == "star_pin":
        pts = [(326, 154), (333, 170), (350, 171), (337, 182), (341, 199),
               (326, 189), (311, 199), (315, 182), (302, 171), (319, 170)]
        ld.polygon([(sc(x), sc(y)) for x, y in pts], fill=accent, outline=white)
    elif acc == "beret":
        ld.ellipse([sc(138), sc(76), sc(348), sc(158)], fill=_hex_to_rgba("#E11D74"))
        ld.ellipse([sc(158), sc(84), sc(324), sc(136)], fill=_blend_hex("#F43F5E", "#E11D74", 0.65))
        ld.rounded_rectangle([sc(234), sc(64), sc(248), sc(88)], radius=sc(6), fill=_hex_to_rgba("#BE123C"))
    elif acc == "ear_cuff":
        ld.ellipse([sc(142), sc(256), sc(162), sc(276)], outline=accent, width=sc(5))
        ld.ellipse([sc(350), sc(256), sc(370), sc(276)], outline=accent, width=sc(5))
    elif acc == "twin_stars":
        for cx, col in ((184, accent), (328, _hex_to_rgba("#A78BFA"))):
            pts = [(cx, 162), (cx + 5, 174), (cx + 18, 175), (cx + 8, 183), (cx + 11, 196),
                   (cx, 189), (cx - 11, 196), (cx - 8, 183), (cx - 18, 175), (cx - 5, 174)]
            ld.polygon([(sc(x), sc(y)) for x, y in pts], fill=col, outline=white)
    elif acc == "bolt_pin":
        pts = [(328, 154), (312, 182), (325, 182), (316, 204), (342, 174), (328, 174)]
        ld.polygon([(sc(x), sc(y)) for x, y in pts], fill=accent, outline=white)
    else:  # headband
        ld.arc([sc(156), sc(116), sc(356), sc(260)], start=205, end=335, fill=accent, width=sc(12))
        for px, py, pr in ((210, 144, 6), (256, 136, 7), (302, 144, 6)):
            ld.ellipse([sc(px - pr), sc(py - pr), sc(px + pr), sc(py + pr)], fill=white)

    # Name pill at bottom
    ld.rounded_rectangle([sc(166), sc(426), sc(346), sc(472)], radius=sc(23), fill=(255, 255, 255, 255))
    font = None
    for fpath in (
        "/usr/share/fonts/truetype/sand-box/custom/Open Sauce Sans/OpenSauceSans-Bold.ttf",
        "/usr/share/fonts/truetype/sand-box/custom/Open Sauce Sans/OpenSauceSans-SemiBold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if os.path.isfile(fpath):
            try:
                font = ImageFont.truetype(fpath, sc(26))
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    bbox = ld.textbbox((0, 0), p["name"], font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    ld.text((sc(256) - tw // 2, sc(449) - th // 2 - bbox[1]), p["name"], fill=ring_rgba, font=font)

    # Composite clipped portrait onto main canvas and draw crisp border ring
    img.paste(layer, (0, 0), mask)
    draw.ellipse([sc(20), sc(20), sc(492), sc(492)], outline=ring_rgba, width=sc(8))

    out = img.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def export_avatar(out_path, partner_or_agent=None):
    """Write a verified valid PNG avatar to out_path and return the absolute path."""
    key = resolve_avatar_key(partner_or_agent)
    out_abs = os.path.abspath(out_path)
    ensure_dir(os.path.dirname(out_abs), 0o755)
    bundled = find_avatar_path(key, ext="png")
    if bundled and is_valid_png(bundled):
        if os.path.abspath(bundled) != out_abs:
            shutil.copyfile(bundled, out_abs)
    else:
        data = render_avatar_png_bytes(key, size=512)
        with open(out_abs, "wb") as fh:
            fh.write(data)
    if not is_valid_png(out_abs):
        raise RuntimeError("Generated avatar is not a valid PNG: " + out_abs)
    return out_abs


def generate_all_bundled_assets():
    """Generate/refresh all bundled SVG and 512x512 PNG avatars in assets/avatars/."""
    out_dir = assets_avatars_dir()
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for key in AVATAR_NAMES:
        svg_path = os.path.join(out_dir, key + ".svg")
        with open(svg_path, "w", encoding="utf-8") as fh:
            fh.write(render_avatar_svg(key))
        png_path = os.path.join(out_dir, key + ".png")
        # Never overwrite the bundled 3D Blender portraits with the flat fallback drawing.
        if is_valid_png(png_path):
            png_bytes = open(png_path, "rb").read()
        else:
            png_bytes = render_avatar_png_bytes(key, size=512)
            with open(png_path, "wb") as fh:
                fh.write(png_bytes)
        if not is_valid_png(png_path):
            raise RuntimeError("Invalid PNG generated for " + key)
        written.append((key, svg_path, png_path, len(png_bytes)))
    return written
