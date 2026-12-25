"""card.py - Privacy-safe 1200x675 X/Twitter viral SVG & PNG scorecard generator.

Contains ZERO private code, ZERO file paths, ZERO commands, and ZERO prompts.
Embeds the real bundled girlfriend avatar cleanly into both SVG and PNG cards.
Shows honest verification seals: '100% Hook-Verified' ONLY when certified_hook_verified is True.
"""
import html
import os
import re

_XML_ILLEGAL_RE = re.compile("[^\t\n\r\u0020-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")

from .avatars import avatar_data_uri, find_avatar_path, is_valid_png, render_avatar_png_bytes, resolve_avatar_key
from .security import atomic_write_text, ensure_dir, format_tokens


def _esc(val):
    cleaned = _XML_ILLEGAL_RE.sub("", str(val or ""))
    return html.escape(cleaned, quote=True)


def _compute_card_metrics(state, experiment_report=None):
    exp = experiment_report or {}
    chain = exp.get("chain") or {}
    chain_id = str(chain.get("chain_id") or "00000000")
    certified = bool(exp.get("certified_hook_verified"))
    t_sum = exp.get("treatment") or {}
    c_sum = exp.get("control") or {}
    total_turns = int(t_sum.get("turns") or 0) + int(c_sum.get("turns") or 0)
    fsi = float(t_sum.get("family_stability_index") or 0.0)

    causal_usd = exp.get("causal_savings_usd")
    if causal_usd is not None:
        savings_usd = float(causal_usd)
        savings_label = "CAUSAL A/B SAVINGS"
    else:
        savings_usd = float(state.get("savings_usd") or 0.0)
        savings_label = "EST. SAVINGS (BUCKET)"
    if abs(savings_usd) < 0.005:
        savings_usd = 0.0
    savings_str = ("-${0:.2f}" if savings_usd < 0 else "${0:.2f}").format(abs(savings_usd))

    if chain.get("valid") is False:
        seal_color = "#ef4444"
        seal_text = "LEDGER TAMPERED · CHAIN INVALID"
        mode_value = "Ledger Tampered"
    elif certified:
        seal_color = "#10b981"
        seal_text = "100% HOOK-VERIFIED · CHAIN #{0}".format(chain_id)
        mode_value = "100% Hook-Verified"
    elif chain.get("valid") and total_turns > 0:
        seal_color = "#38bdf8"
        seal_text = "LIVE TELEMETRY · {0} TURNS · #{1}".format(total_turns, chain_id)
        mode_value = "Live Telemetry"
    else:
        seal_color = "#f59e0b"
        seal_text = "LIVE TELEMETRY · 0 TURNS"
        mode_value = "Hook Telemetry"

    fpvr_sig = exp.get("fpvr_significance") or {}
    if fpvr_sig.get("ready"):
        diff = fpvr_sig.get("diff", 0.0)
        p_adj = fpvr_sig.get("p_adjusted", fpvr_sig.get("p_value", 1.0))
        ab_line = "Family vs Solo FPVR: {0:+.1f}% (Holm p={1:.3f}, N={2}/{3})".format(
            diff, p_adj, fpvr_sig.get("n_treatment", 0), fpvr_sig.get("n_control", 0)
        )
    else:
        ab_line = "Switchback A/B: Control={0} vs Treatment={1} turns (N>=20/arm for certification)".format(
            c_sum.get("turns", 0), t_sum.get("turns", 0)
        )

    return {
        "chain_id": chain_id,
        "certified": certified,
        "fsi": fsi,
        "savings_label": savings_label,
        "savings_str": savings_str,
        "seal_color": seal_color,
        "seal_text": seal_text,
        "mode_value": mode_value,
        "ab_line": ab_line,
    }


def render_svg_card(state, experiment_report=None, showdown=None):
    """Render a crisp 1200x675 dark-mode social scorecard SVG ready for X."""
    agent = _esc(state.get("agent", "claude"))
    partner = _esc(state.get("partner", "Claudia"))
    stage = _esc(state.get("stage", "First Date"))
    xp = int(state.get("xp", 0) or 0)
    streak = int(state.get("streak", 0) or 0)
    m = _compute_card_metrics(state, experiment_report=experiment_report)

    avatar_uri = avatar_data_uri(state.get("partner") or state.get("agent"), ext="png")

    rankings = ((showdown or {}).get("rankings") or [])[:4]
    rank_svg = []
    for idx, r in enumerate(rankings):
        y = 408 + idx * 44
        ag = _esc(str(r.get("agent", "?")).upper()[:14])
        r_fsi = float(r.get("family_stability_index") or 0.0)
        r_fpvr = "{0:.0f}%".format(r["fpvr"]) if r.get("fpvr") is not None else "n/a"
        r_tok = format_tokens(r.get("avg_uncached_tokens")) if r.get("avg_uncached_tokens") else "n/a"
        bar_w = max(8, int((r_fsi / 100.0) * 320))
        rank_svg.append(
            '<g transform="translate(64,{y})">'
            '<text x="0" y="22" fill="#94a3b8" font-size="16" font-weight="700" font-family="ui-monospace,monospace">#{idx}</text>'
            '<text x="42" y="22" fill="#f8fafc" font-size="17" font-weight="700" font-family="ui-sans-serif,system-ui,sans-serif">{ag}</text>'
            '<rect x="210" y="7" width="320" height="18" rx="9" fill="#1e293b"/>'
            '<rect x="210" y="7" width="{bw}" height="18" rx="9" fill="url(#accent)"/>'
            '<text x="550" y="22" fill="#f8fafc" font-size="16" font-weight="700" font-family="ui-monospace,monospace">FSI {fsi:.1f}</text>'
            '<text x="675" y="22" fill="#34d399" font-size="15" font-weight="600" font-family="ui-monospace,monospace">FPVR {fpvr}</text>'
            '<text x="830" y="22" fill="#cbd5e1" font-size="15" font-family="ui-monospace,monospace">avg {tok} tok</text>'
            '</g>'.format(y=y, idx=idx + 1, ag=ag, bw=bar_w, fsi=r_fsi, fpvr=r_fpvr, tok=r_tok)
        )
    if not rank_svg:
        rank_svg.append(
            '<text x="64" y="438" fill="#94a3b8" font-size="18" font-family="ui-sans-serif,system-ui,sans-serif">'
            'Run hooks across Claude, Grok Build, Codex &amp; Gemini to populate Multi-Model Showdown.'
            '</text>'
        )

    tpl = """<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="675" viewBox="0 0 1200 675">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0b1020"/>
      <stop offset="100%" stop-color="#17112b"/>
    </linearGradient>
    <linearGradient id="accent" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#f472b6"/>
      <stop offset="55%" stop-color="#a855f7"/>
      <stop offset="100%" stop-color="#38bdf8"/>
    </linearGradient>
    <clipPath id="avatar-clip">
      <circle cx="116" cy="156" r="52"/>
    </clipPath>
  </defs>
  <rect width="1200" height="675" rx="28" fill="url(#bg)"/>
  <rect x="24" y="24" width="1152" height="627" rx="22" fill="none" stroke="#334155" stroke-width="2"/>
  <text x="64" y="80" fill="#f472b6" font-size="22" font-weight="800" letter-spacing="2" font-family="ui-sans-serif,system-ui,sans-serif">AGENT-GIRLFRIEND v3.1 · SCIENTIFIC SCORECARD</text>
  <rect x="690" y="52" width="446" height="36" rx="18" fill="{seal_color}" opacity="0.18"/>
  <text x="913" y="76" text-anchor="middle" fill="{seal_color}" font-size="14" font-weight="800" font-family="ui-monospace,monospace">{seal_text}</text>
  <circle cx="116" cy="156" r="55" fill="none" stroke="url(#accent)" stroke-width="4"/>
  <image href="{avatar_uri}" x="64" y="104" width="104" height="104" clip-path="url(#avatar-clip)"/>
  <text x="192" y="152" fill="#ffffff" font-size="46" font-weight="900" font-family="ui-sans-serif,system-ui,sans-serif">{agent} ♥ {partner}</text>
  <text x="192" y="194" fill="#cbd5e1" font-size="22" font-weight="600" font-family="ui-sans-serif,system-ui,sans-serif">{stage} · {xp:,} XP · {streak} streak</text>
  <g transform="translate(64,236)">
    <rect width="336" height="106" rx="16" fill="#1e293b" stroke="#334155"/>
    <text x="24" y="36" fill="#94a3b8" font-size="15" font-weight="700" font-family="ui-sans-serif,system-ui,sans-serif">FAMILY STABILITY INDEX</text>
    <text x="24" y="84" fill="#f8fafc" font-size="42" font-weight="800" font-family="ui-monospace,monospace">{fsi:.1f}<tspan font-size="20" fill="#94a3b8"> / 100</tspan></text>
  </g>
  <g transform="translate(432,236)">
    <rect width="336" height="106" rx="16" fill="#1e293b" stroke="#334155"/>
    <text x="24" y="36" fill="#94a3b8" font-size="15" font-weight="700" font-family="ui-sans-serif,system-ui,sans-serif">{savings_label}</text>
    <text x="24" y="84" fill="#34d399" font-size="42" font-weight="800" font-family="ui-monospace,monospace">{savings_str}</text>
  </g>
  <g transform="translate(800,236)">
    <rect width="336" height="106" rx="16" fill="#1e293b" stroke="#334155"/>
    <text x="24" y="36" fill="#94a3b8" font-size="15" font-weight="700" font-family="ui-sans-serif,system-ui,sans-serif">VERIFICATION STATUS</text>
    <text x="24" y="84" fill="#c084fc" font-size="28" font-weight="800" font-family="ui-sans-serif,system-ui,sans-serif">{mode_value}</text>
  </g>
  <text x="64" y="378" fill="#94a3b8" font-size="16" font-weight="700" letter-spacing="1.5" font-family="ui-sans-serif,system-ui,sans-serif">MULTI-MODEL SHOWDOWN (HOOK-VERIFIED)</text>
  {ranks}
  <rect x="64" y="590" width="1072" height="44" rx="12" fill="url(#accent)" opacity="0.18"/>
  <text x="84" y="618" fill="#f8fafc" font-size="18" font-weight="700" font-family="ui-sans-serif,system-ui,sans-serif">A/B Switchback: {ab_line}</text>
</svg>"""
    return tpl.format(
        seal_color=m["seal_color"],
        seal_text=_esc(m["seal_text"]),
        avatar_uri=avatar_uri,
        agent=agent,
        partner=partner,
        stage=stage,
        xp=xp,
        streak=streak,
        fsi=m["fsi"],
        savings_label=m["savings_label"],
        savings_str=m["savings_str"],
        mode_value=_esc(m["mode_value"]),
        ranks="\n  ".join(rank_svg),
        ab_line=_esc(m["ab_line"]),
    )


def _load_font(size, bold=False, mono=False):
    from PIL import ImageFont
    if mono:
        cands = (
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        )
    elif bold:
        cands = (
            "/usr/share/fonts/truetype/sand-box/custom/Open Sauce Sans/OpenSauceSans-Bold.ttf",
            "/usr/share/fonts/truetype/sand-box/custom/Open Sauce Sans/OpenSauceSans-Black.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        )
    else:
        cands = (
            "/usr/share/fonts/truetype/sand-box/custom/Open Sauce Sans/OpenSauceSans-SemiBold.ttf",
            "/usr/share/fonts/truetype/sand-box/custom/Open Sauce Sans/OpenSauceSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
    for fpath in cands:
        if os.path.isfile(fpath):
            try:
                return ImageFont.truetype(fpath, size)
            except Exception:
                pass
    return ImageFont.load_default()


def export_png_card(out_path, state, experiment_report=None, showdown=None):
    """Render a crisp 1200x675 PNG scorecard with the real girlfriend avatar embedded."""
    from PIL import Image, ImageDraw
    import io

    W, H = 1200, 675
    img = Image.new("RGB", (W, H), (11, 16, 32))
    draw = ImageDraw.Draw(img)

    c1 = (11, 16, 32)
    c2 = (23, 17, 43)
    for y in range(H):
        t = y / float(H - 1)
        col = (int(c1[0] + (c2[0] - c1[0]) * t), int(c1[1] + (c2[1] - c1[1]) * t), int(c1[2] + (c2[2] - c1[2]) * t))
        draw.line([(0, y), (W, y)], fill=col)

    draw.rounded_rectangle([24, 24, W - 24, H - 24], radius=22, outline=(51, 65, 85), width=2)

    m = _compute_card_metrics(state, experiment_report=experiment_report)
    agent = str(state.get("agent", "claude"))
    partner = str(state.get("partner", "Claudia"))
    stage = str(state.get("stage", "First Date"))
    xp = int(state.get("xp", 0) or 0)
    streak = int(state.get("streak", 0) or 0)

    f_kicker = _load_font(20, bold=True)
    f_seal = _load_font(14, bold=True, mono=True)
    f_title = _load_font(44, bold=True)
    f_sub = _load_font(22, bold=False)
    f_card_k = _load_font(14, bold=True)
    f_card_v = _load_font(38, bold=True, mono=True)
    f_card_v2 = _load_font(26, bold=True)
    f_row = _load_font(16, bold=True)
    f_mono = _load_font(15, bold=True, mono=True)
    f_foot = _load_font(17, bold=True)

    draw.text((64, 56), "AGENT-GIRLFRIEND v3.1 · SCIENTIFIC SCORECARD", fill=(244, 114, 182), font=f_kicker)
    sc_hex = m["seal_color"].lstrip("#")
    sc_rgb = (int(sc_hex[0:2], 16), int(sc_hex[2:4], 16), int(sc_hex[4:6], 16))
    sc_bg = (int(15 + sc_rgb[0] * 0.2), int(20 + sc_rgb[1] * 0.2), int(38 + sc_rgb[2] * 0.2))
    draw.rounded_rectangle([690, 48, 1136, 86], radius=18, fill=sc_bg, outline=sc_rgb, width=1)
    sb = draw.textbbox((0, 0), m["seal_text"], font=f_seal)
    draw.text((913 - (sb[2] - sb[0]) // 2, 58), m["seal_text"], fill=sc_rgb, font=f_seal)

    av_key = resolve_avatar_key(state.get("partner") or state.get("agent"))
    av_path = find_avatar_path(av_key, ext="png")
    if av_path and is_valid_png(av_path):
        av_img = Image.open(av_path).convert("RGBA")
    else:
        av_img = Image.open(io.BytesIO(render_avatar_png_bytes(av_key, size=512))).convert("RGBA")
    av_img = av_img.resize((104, 104), Image.Resampling.LANCZOS)
    mask = Image.new("L", (104, 104), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, 103, 103], fill=255)
    draw.ellipse([60, 100, 172, 212], outline=(244, 114, 182), width=4)
    img.paste(av_img, (64, 104), mask)

    draw.text((192, 112), agent, fill=(255, 255, 255), font=f_title)
    ab = draw.textbbox((192, 112), agent, font=f_title)
    hx = ab[2] + 22
    hy = 136
    # Crisp pink vector heart (avoids missing Unicode glyph in sans fonts)
    draw.ellipse([hx - 14, hy - 12, hx + 2, hy + 4], fill=(244, 114, 182))
    draw.ellipse([hx - 2, hy - 12, hx + 14, hy + 4], fill=(244, 114, 182))
    draw.polygon([(hx - 13, hy - 1), (hx + 13, hy - 1), (hx, hy + 15)], fill=(244, 114, 182))
    draw.text((hx + 26, 112), partner, fill=(255, 255, 255), font=f_title)
    draw.text((192, 170), "{0} · {1:,} XP · {2} streak".format(stage, xp, streak), fill=(203, 213, 225), font=f_sub)

    tiles = [
        (64, "FAMILY STABILITY INDEX", "{0:.1f} / 100".format(m["fsi"]), (248, 250, 252), f_card_v),
        (432, m["savings_label"], m["savings_str"], (52, 211, 153), f_card_v),
        (800, "VERIFICATION STATUS", m["mode_value"], (192, 132, 252), f_card_v2),
    ]
    for tx, tk, tv, tcol, tfont in tiles:
        draw.rounded_rectangle([tx, 236, tx + 336, 342], radius=16, fill=(30, 41, 59), outline=(51, 65, 85), width=1)
        draw.text((tx + 24, 254), tk, fill=(148, 163, 184), font=f_card_k)
        draw.text((tx + 24, 286), tv, fill=tcol, font=tfont)

    draw.text((64, 366), "MULTI-MODEL SHOWDOWN (HOOK-VERIFIED)", fill=(148, 163, 184), font=f_card_k)
    rankings = ((showdown or {}).get("rankings") or [])[:4]
    if rankings:
        for idx, r in enumerate(rankings):
            ry = 404 + idx * 44
            ag = str(r.get("agent", "?")).upper()[:14]
            r_fsi = float(r.get("family_stability_index") or 0.0)
            r_fpvr = "{0:.0f}%".format(r["fpvr"]) if r.get("fpvr") is not None else "n/a"
            r_tok = format_tokens(r.get("avg_uncached_tokens")) if r.get("avg_uncached_tokens") else "n/a"
            bar_w = max(8, int((r_fsi / 100.0) * 320))
            draw.text((64, ry), "#{0}".format(idx + 1), fill=(148, 163, 184), font=f_mono)
            draw.text((106, ry), ag, fill=(248, 250, 252), font=f_row)
            draw.rounded_rectangle([274, ry + 3, 594, ry + 21], radius=9, fill=(30, 41, 59))
            draw.rounded_rectangle([274, ry + 3, 274 + bar_w, ry + 21], radius=9, fill=(168, 85, 247))
            draw.text((614, ry), "FSI {0:.1f}".format(r_fsi), fill=(248, 250, 252), font=f_mono)
            draw.text((739, ry), "FPVR {0}".format(r_fpvr), fill=(52, 211, 153), font=f_mono)
            draw.text((894, ry), "avg {0} tok".format(r_tok), fill=(203, 213, 225), font=f_mono)
    else:
        draw.text((64, 418), "Run hooks across Claude, Grok Build, Codex & Gemini to populate Multi-Model Showdown.",
                  fill=(148, 163, 184), font=f_row)

    draw.rounded_rectangle([64, 590, 1136, 634], radius=12, fill=(44, 28, 72), outline=(126, 58, 182), width=1)
    draw.text((84, 602), "A/B Switchback: " + m["ab_line"], fill=(248, 250, 252), font=f_foot)

    out_abs = os.path.abspath(out_path)
    ensure_dir(os.path.dirname(out_abs), 0o755)
    img.save(out_abs, format="PNG", optimize=True)
    if not is_valid_png(out_abs):
        raise RuntimeError("Generated card PNG is invalid: " + out_abs)
    return out_abs


def export_svg_card(out_path, state, experiment_report=None, showdown=None):
    svg = render_svg_card(state, experiment_report=experiment_report, showdown=showdown)
    return atomic_write_text(out_path, svg, mode=0o644)


def export_card(out_path, state, experiment_report=None, showdown=None):
    """Export SVG or PNG based on file extension (.png -> PNG, otherwise SVG)."""
    if str(out_path or "").lower().endswith(".png"):
        return export_png_card(out_path, state, experiment_report=experiment_report, showdown=showdown)
    return export_svg_card(out_path, state, experiment_report=experiment_report, showdown=showdown)
