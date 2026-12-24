"""card.py - Privacy-safe 1200x675 X/Twitter viral SVG scorecard generator.

Contains ZERO private code, ZERO file paths, ZERO commands, and ZERO prompts.
Shows honest verification seals: '100% Hook-Verified' ONLY when certified_hook_verified is True.
100% Python 3 stdlib.
"""
import html
import re

_XML_ILLEGAL_RE = re.compile("[^\t\n\r\u0020-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")

from .security import atomic_write_text, format_tokens


def _esc(val):
    cleaned = _XML_ILLEGAL_RE.sub("", str(val or ""))
    return html.escape(cleaned, quote=True)


def render_svg_card(state, experiment_report=None, showdown=None):
    """Render a crisp 1200x675 dark-mode social scorecard SVG ready for X."""
    agent = _esc(state.get("agent", "claude"))
    partner = _esc(state.get("partner", "Claudia"))
    stage = _esc(state.get("stage", "First Date"))
    xp = int(state.get("xp", 0) or 0)
    streak = int(state.get("streak", 0) or 0)

    exp = experiment_report or {}
    chain = exp.get("chain") or {}
    chain_id = _esc(chain.get("chain_id") or "00000000")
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
  </defs>
  <rect width="1200" height="675" rx="28" fill="url(#bg)"/>
  <rect x="24" y="24" width="1152" height="627" rx="22" fill="none" stroke="#334155" stroke-width="2"/>
  <text x="64" y="88" fill="#f472b6" font-size="22" font-weight="800" letter-spacing="2" font-family="ui-sans-serif,system-ui,sans-serif">AGENT-GIRLFRIEND v3 · SCIENTIFIC SCORECARD</text>
  <rect x="690" y="58" width="446" height="36" rx="18" fill="{seal_color}" opacity="0.18"/>
  <text x="913" y="82" text-anchor="middle" fill="{seal_color}" font-size="14" font-weight="800" font-family="ui-monospace,monospace">{seal_text}</text>
  <text x="64" y="156" fill="#ffffff" font-size="48" font-weight="900" font-family="ui-sans-serif,system-ui,sans-serif">{agent} ♥ {partner}</text>
  <text x="64" y="198" fill="#cbd5e1" font-size="22" font-weight="600" font-family="ui-sans-serif,system-ui,sans-serif">{stage} · {xp:,} XP · {streak} streak</text>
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
        seal_color=seal_color,
        seal_text=seal_text,
        agent=agent,
        partner=partner,
        stage=stage,
        xp=xp,
        streak=streak,
        fsi=fsi,
        savings_label=savings_label,
        savings_str=savings_str,
        mode_value=mode_value,
        ranks="\n  ".join(rank_svg),
        ab_line=_esc(ab_line),
    )


def export_svg_card(out_path, state, experiment_report=None, showdown=None):
    svg = render_svg_card(state, experiment_report=experiment_report, showdown=showdown)
    return atomic_write_text(out_path, svg, mode=0o644)
