"""2x SSAA animated charts (bar, horizontal, grouped, stacked, donut, pie, area) and bento KPI cards."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from . import easing, layout, motion

VERSION = 1
CHART_KINDS: tuple[str, ...] = ("bar", "horizontal", "grouped", "stacked", "donut", "pie", "area")

_NUM_RE = re.compile(r"^([^\d+-]*[+-]?)\s*(\d[\d,]*(?:\.\d+)?)\s*(.*)$")


def _palette(accent: str, n: int, custom: list | None = None) -> list[tuple[int, int, int]]:
    base = layout.parse_hex(accent, (255, 210, 63))
    defaults = [
        base,
        (78, 168, 222),
        (72, 199, 142),
        (242, 132, 92),
        (168, 130, 235),
        (235, 190, 75),
        (98, 210, 200),
        (229, 107, 138),
    ]
    cols: list[tuple[int, int, int]] = []
    for i in range(max(1, n)):
        if custom and i < len(custom) and custom[i]:
            cols.append(layout.parse_hex(custom[i], defaults[i % len(defaults)]))
        else:
            cols.append(defaults[i % len(defaults)])
    return cols


def _bg_colors(sc: dict, bg_mode: str = "dark") -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    bg_spec = sc.get("bg") or sc.get("background") or bg_mode or "dark"
    if isinstance(bg_spec, str) and bg_spec.strip().lower() == "light":
        bg = (244, 241, 234)
    elif isinstance(bg_spec, str) and bg_spec.strip().lower() in ("dark", "slate", "noir", "ink"):
        bg = (18, 20, 26)
    elif isinstance(bg_spec, str) and bg_spec.strip().startswith("#"):
        bg = layout.parse_hex(bg_spec, (18, 20, 26))
    else:
        bg = (18, 20, 26)
    is_light = layout.luma(bg) > 135
    fg = (24, 24, 28) if is_light else (244, 241, 234)
    muted = (105, 102, 96) if is_light else (160, 165, 178)
    card_bg = layout.mix_color(bg, (255, 255, 255), 0.72) if is_light else layout.mix_color(bg, (255, 255, 255), 0.06)
    return bg, fg, muted, card_bg


def normalize_chart_data(sc: dict) -> dict:
    """Normalize either legacy `bars` or `series` + `labels` chart data."""
    raw_kind = str(sc.get("chart_type") or sc.get("kind") or "bar").strip().lower().replace("-", "_")
    if raw_kind not in CHART_KINDS:
        raise ValueError(f"unknown chart_type {raw_kind!r}; choose from {', '.join(CHART_KINDS)}")

    labels: list[str] = [str(x) for x in (sc.get("labels") or [])]
    series_out: list[dict[str, Any]] = []

    raw_bars = sc.get("bars")
    raw_series = sc.get("series")

    if raw_series:
        if all(isinstance(v, (int, float)) for v in raw_series):
            vals = [float(v) for v in raw_series]
            if not labels:
                labels = [str(i + 1) for i in range(len(vals))]
            series_out.append({"name": str(sc.get("title") or "Series 1"), "values": vals, "color": sc.get("color")})
        else:
            for idx, item in enumerate(raw_series):
                if not isinstance(item, dict):
                    raise ValueError(f"chart series entry {idx + 1} must be an object with 'values'")
                vals = [float(v) for v in (item.get("values") or [])]
                if not vals:
                    raise ValueError(f"chart series {item.get('name', idx + 1)!r} has empty values")
                series_out.append({
                    "name": str(item.get("name") or f"Series {idx + 1}"),
                    "values": vals,
                    "color": item.get("color"),
                })
            if not labels:
                labels = [str(i + 1) for i in range(len(series_out[0]["values"]))]
            expected = len(labels)
            for s in series_out:
                if len(s["values"]) != expected:
                    raise ValueError(f"chart series {s['name']!r} length {len(s['values'])} does not match labels length {expected}")
    elif raw_bars:
        vals: list[float] = []
        bar_labels: list[str] = []
        for idx, b in enumerate(raw_bars):
            if isinstance(b, dict):
                bar_labels.append(str(b.get("label") or b.get("name") or idx + 1))
                vals.append(float(b.get("value", 0)))
            elif isinstance(b, (list, tuple)) and len(b) >= 2:
                bar_labels.append(str(b[0]))
                vals.append(float(b[1]))
            else:
                raise ValueError(f"chart bar entry {idx + 1} must be [label, value]")
        labels = labels or bar_labels
        series_out.append({"name": str(sc.get("title") or "Value"), "values": vals, "color": None})
    else:
        raise ValueError("chart scene requires either non-empty 'bars' or 'series'")

    return {
        "kind": raw_kind,
        "labels": labels,
        "series": series_out,
        "title": str(sc.get("title") or ""),
        "subtitle": str(sc.get("subtitle") or ""),
        "unit": str(sc.get("unit") or ""),
    }


def _fmt_num(val: float, unit: str = "") -> str:
    if abs(val - round(val)) < 1e-6:
        core = f"{int(round(val)):,}"
    elif abs(val) >= 100:
        core = f"{val:,.1f}"
    else:
        core = f"{val:,.2f}".rstrip("0").rstrip(".")
    if not unit:
        return core
    if unit in ("$", "€", "£"):
        return f"{unit}{core}"
    return f"{core}{unit}"


def chart_frame(
    sc: dict,
    t: float,
    d: float,
    w: int,
    h: int,
    accent: str = "#FFD23F",
    bg_mode: str = "dark",
    fonts: dict | None = None,
    scale: int | None = None,
) -> Image.Image:
    data = normalize_chart_data(sc)
    kind = data["kind"]
    labels = data["labels"]
    series = data["series"]
    title = data["title"]
    subtitle = data["subtitle"]
    unit = data["unit"]

    bg, fg, muted, panel = _bg_colors(sc, bg_mode)
    grid_col = layout.mix_color(bg, fg, 0.14)
    ez = sc.get("easing") or sc.get("_easing") or "snappy"
    anim_dur = max(0.35, min(d * 0.72, 1.35))
    prog_all = max(0.0, easing.ease(ez, min(1.0, max(0.0, t) / anim_dur)))

    c = layout.Canvas(w, h, bg=bg, scale=scale, fonts=fonts)
    m = min(w, h)
    pad_x = w * 0.08
    pad_y = h * 0.09
    root = layout.Box(pad_x, pad_y, w - 2 * pad_x, h - 2 * pad_y)

    y_top = root.y
    if title:
        tsize = max(18.0, m * 0.048)
        c.text((root.x, y_top), title, "heading", tsize, fg + (255,), anchor="la")
        y_top += tsize * 1.25
    if subtitle:
        ssize = max(12.0, m * 0.025)
        c.text((root.x, y_top), subtitle, "body", ssize, muted + (255,), anchor="la")
        y_top += ssize * 1.35
    if title or subtitle:
        y_top += m * 0.02

    # Legend if multi-series (for grouped, stacked, area)
    show_series_legend = len(series) > 1 and kind not in ("donut", "pie")
    colors = _palette(accent, max(len(series), len(labels)), [s.get("color") for s in series])
    if show_series_legend:
        lx = root.x
        lsize = max(11.0, m * 0.022)
        dot = lsize * 0.7
        for si, s in enumerate(series):
            col = colors[si % len(colors)]
            c.rounded_rect((lx, y_top + (lsize - dot) * 0.4, lx + dot, y_top + (lsize - dot) * 0.4 + dot), dot * 0.3, fill=col + (255,))
            lx += dot + m * 0.01
            c.text((lx, y_top), s["name"], "body", lsize, fg + (235,), anchor="la")
            tw, _ = c.text_size(s["name"], "body", lsize)
            lx += tw + m * 0.03
        y_top += lsize * 1.7

    plot = layout.Box(root.x, y_top, root.w, max(40.0, root.bottom - y_top))
    label_sz = max(11.0, m * 0.024)
    val_sz = max(11.0, m * 0.023)

    if kind in ("donut", "pie"):
        vals = [max(0.0, v) for v in series[0]["values"]]
        total_v = sum(vals) or 1.0
        n_slices = len(vals)
        slice_cols = _palette(accent, n_slices, sc.get("colors"))
        vertical = h > w * 1.05
        if vertical:
            ring_box, leg_box = plot.split_v([0.62, 0.38], gap=m * 0.03)
        else:
            ring_box, leg_box = plot.split_h([0.56, 0.44], gap=m * 0.04)
        dia = min(ring_box.w, ring_box.h) * 0.86
        cx, cy = ring_box.center
        outer = layout.Box(cx - dia * 0.5, cy - dia * 0.5, dia, dia)
        sweep_limit = 360.0 * min(1.0, prog_all)
        ang = -90.0
        for idx, (lab, v) in enumerate(zip(labels, vals)):
            frac = v / total_v
            ang_span = frac * 360.0
            drawn = max(0.0, min(ang_span, sweep_limit - (ang + 90.0)))
            if drawn > 0.3:
                col = slice_cols[idx % len(slice_cols)]
                gap_deg = 1.6 if n_slices > 1 and drawn > 4.0 else 0.0
                c.pieslice(outer, ang + gap_deg * 0.5, ang + drawn - gap_deg * 0.5, fill=col + (255,))
            ang += ang_span
        if kind == "donut":
            inner_r = dia * 0.58
            inner = layout.Box(cx - inner_r * 0.5, cy - inner_r * 0.5, inner_r, inner_r)
            c.ellipse(inner, fill=bg + (255,))
            center_val = _fmt_num(total_v * min(1.0, prog_all), unit)
            c.text((cx, cy - m * 0.015), center_val, "heading", max(16.0, dia * 0.14), fg + (255,), anchor="mm")
            sub_lab = str(sc.get("center_label") or "Total")
            c.text((cx, cy + dia * 0.11), sub_lab, "body", max(11.0, dia * 0.06), muted + (230,), anchor="mm")

        # Slice legend
        row_h = min(leg_box.h / max(1, n_slices), max(28.0, m * 0.075))
        start_y = leg_box.y + max(0.0, (leg_box.h - row_h * n_slices) * 0.5)
        for idx, (lab, v) in enumerate(zip(labels, vals)):
            ry = start_y + idx * row_h
            col = slice_cols[idx % len(slice_cols)]
            swatch = max(10.0, m * 0.022)
            c.rounded_rect((leg_box.x, ry + (row_h - swatch) * 0.5, leg_box.x + swatch, ry + (row_h + swatch) * 0.5),
                           swatch * 0.3, fill=col + (255,))
            pct = 100.0 * v / total_v
            c.text((leg_box.x + swatch + m * 0.02, ry + row_h * 0.5), lab, "body", label_sz, fg + (245,), anchor="lm")
            right_txt = f"{_fmt_num(v, unit)}  ({pct:.0f}%)"
            c.text((leg_box.right, ry + row_h * 0.5), right_txt, "mono", val_sz * 0.92, muted + (245,), anchor="rm")
        return c.finish()

    if kind == "horizontal":
        n = max(1, len(labels))
        vals = series[0]["values"]
        max_v = max([abs(v) for v in vals] + [1e-6])
        row_h = min(plot.h / n, max(28.0, m * 0.11))
        gap_y = max(4.0, row_h * 0.22)
        bar_h = max(10.0, row_h - gap_y)
        lab_w = min(plot.w * 0.32, max([c.text_size(lb, "body", label_sz)[0] for lb in labels] + [40.0]) + m * 0.03)
        val_w = max(55.0, m * 0.12)
        track_x = plot.x + lab_w
        track_w = max(40.0, plot.w - lab_w - val_w)
        peak_i = int(np.argmax(vals))
        top_y = plot.y + max(0.0, (plot.h - n * row_h) * 0.5)
        for i, (lb, v) in enumerate(zip(labels, vals)):
            delay = 0.06 * i
            u = max(0.0, min(1.0, (t - delay) / max(0.25, anim_dur - delay)))
            k = max(0.0, easing.ease(ez, u))
            y0 = top_y + i * row_h + gap_y * 0.5
            c.rounded_rect((track_x, y0, track_x + track_w, y0 + bar_h), bar_h * 0.3, fill=panel + (220,))
            bw = max(2.0, track_w * (max(0.0, v) / max_v) * k)
            col = colors[0] if i == peak_i else layout.mix_color(colors[0], muted, 0.35)
            c.rounded_rect((track_x, y0, track_x + bw, y0 + bar_h), bar_h * 0.3, fill=col + (255,))
            c.text((track_x - m * 0.02, y0 + bar_h * 0.5), lb, "body", label_sz, fg + (245,), anchor="rm")
            if k > 0.05:
                c.text((track_x + track_w + m * 0.02, y0 + bar_h * 0.5), _fmt_num(v * min(1.0, k), unit), "mono", val_sz,
                       fg + (235,), anchor="lm")
        return c.finish()

    if kind == "area":
        axis_bottom = plot.bottom - label_sz * 1.9
        area_box = layout.Box(plot.x + m * 0.05, plot.y + m * 0.02, plot.w - m * 0.07, max(40.0, axis_bottom - plot.y - m * 0.02))
        all_vals = [v for s in series for v in s["values"]]
        max_v = max(all_vals + [1e-6]) * 1.12
        # Horizontal gridlines
        for g in range(5):
            gy = area_box.y + area_box.h * (g / 4.0)
            c.line([(area_box.x, gy), (area_box.right, gy)], fill=grid_col + (180,), width=1.2)
            tick_v = max_v * (1.0 - g / 4.0)
            c.text((area_box.x - m * 0.015, gy), _fmt_num(tick_v, unit), "mono", val_sz * 0.8, muted + (210,), anchor="rm")
        n_pts = max(1, len(labels))
        xs = [area_box.x + (area_box.w * (i / max(1, n_pts - 1))) for i in range(n_pts)]
        for i, lb in enumerate(labels):
            if n_pts <= 10 or i % max(1, n_pts // 6) == 0 or i == n_pts - 1:
                c.text((xs[i], axis_bottom + m * 0.015), lb, "body", label_sz * 0.9, muted + (235,), anchor="ma")
        reveal = min(1.0, prog_all)
        for si, s in enumerate(series):
            col = colors[si % len(colors)]
            pts = [(xs[i], area_box.bottom - (area_box.h * max(0.0, s["values"][i]) / max_v) * min(1.0, prog_all)) for i in range(n_pts)]
            if len(pts) >= 2:
                poly = [(pts[0][0], area_box.bottom)] + pts + [(pts[-1][0], area_box.bottom)]
                # Semi-transparent fill composited cleanly at full canvas precision
                overlay = Image.new("RGBA", c.img.size, (0, 0, 0, 0))
                od = ImageDraw.Draw(overlay, "RGBA")
                od.polygon([(px * c.s, py * c.s) for px, py in poly], fill=col + (75,))
                c.img.alpha_composite(overlay)
                c.draw = ImageDraw.Draw(c.img, "RGBA")
                c.line(pts, fill=col + (255,), width=max(2.5, m * 0.0045))
            r_dot = max(3.5, m * 0.007)
            for px, py in pts:
                if reveal > 0.1:
                    c.ellipse((px - r_dot, py - r_dot, px + r_dot, py + r_dot), fill=col + (255,), outline=bg + (255,), width=1.5)
        return c.finish()

    # Column charts: "bar", "grouped", "stacked"
    n_cats = max(1, len(labels))
    axis_bottom = plot.bottom - label_sz * 2.1
    col_box = layout.Box(plot.x + m * 0.05, plot.y + val_sz * 1.4, plot.w - m * 0.06, max(40.0, axis_bottom - plot.y - val_sz * 1.4))
    if kind == "stacked":
        totals = [sum(max(0.0, s["values"][ci]) for s in series) for ci in range(n_cats)]
        max_v = max(totals + [1e-6]) * 1.12
    else:
        max_v = max([abs(v) for s in series for v in s["values"]] + [1e-6]) * 1.12

    for g in range(5):
        gy = col_box.y + col_box.h * (g / 4.0)
        c.line([(col_box.x, gy), (col_box.right, gy)], fill=grid_col + (180,), width=1.2)
        c.text((col_box.x - m * 0.015, gy), _fmt_num(max_v * (1.0 - g / 4.0), unit), "mono", val_sz * 0.8, muted + (210,), anchor="rm")

    cat_slot = col_box.w / n_cats
    group_w = cat_slot * 0.68
    peak_i = int(np.argmax(series[0]["values"])) if kind == "bar" else -1

    for ci, lb in enumerate(labels):
        cx0 = col_box.x + ci * cat_slot + (cat_slot - group_w) * 0.5
        delay = 0.05 * ci
        u = max(0.0, min(1.0, (t - delay) / max(0.25, anim_dur - delay)))
        k = max(0.0, easing.ease(ez, u))
        c.text((col_box.x + (ci + 0.5) * cat_slot, axis_bottom + m * 0.015), lb, "body", label_sz * 0.95, muted + (240,), anchor="ma")

        if kind == "bar":
            v = max(0.0, series[0]["values"][ci])
            bh = max(2.0, col_box.h * (v / max_v) * k)
            col = colors[0] if ci == peak_i else layout.mix_color(colors[0], muted, 0.35)
            by0 = col_box.bottom - bh
            c.rounded_rect((cx0, by0, cx0 + group_w, col_box.bottom), min(10.0, group_w * 0.18), fill=col + (255,))
            if k > 0.15:
                c.text((cx0 + group_w * 0.5, by0 - m * 0.015), _fmt_num(v * min(1.0, k), unit), "mono", val_sz * 0.9, fg + (240,), anchor="mb")
        elif kind == "grouped":
            ns = max(1, len(series))
            sub_gap = min(8.0, group_w * 0.08)
            sub_w = max(4.0, (group_w - sub_gap * (ns - 1)) / ns)
            for si, s in enumerate(series):
                v = max(0.0, s["values"][ci])
                bh = max(2.0, col_box.h * (v / max_v) * k)
                sx0 = cx0 + si * (sub_w + sub_gap)
                col = colors[si % len(colors)]
                c.rounded_rect((sx0, col_box.bottom - bh, sx0 + sub_w, col_box.bottom), min(7.0, sub_w * 0.22), fill=col + (255,))
        else:  # stacked
            cur_y = col_box.bottom
            for si, s in enumerate(series):
                v = max(0.0, s["values"][ci])
                seg_h = max(1.0, col_box.h * (v / max_v) * k)
                top_y = cur_y - seg_h
                col = colors[si % len(colors)]
                rad = min(8.0, group_w * 0.16) if si == len(series) - 1 else 0.0
                c.rounded_rect((cx0, top_y, cx0 + group_w, cur_y), rad, fill=col + (255,))
                cur_y = top_y
            if k > 0.15:
                tot = sum(max(0.0, s["values"][ci]) for s in series)
                c.text((cx0 + group_w * 0.5, cur_y - m * 0.015), _fmt_num(tot * min(1.0, k), unit), "mono", val_sz * 0.9, fg + (240,), anchor="mb")

    return c.finish()


def _animated_value(raw: str, k: float) -> str:
    s = str(raw)
    m = _NUM_RE.match(s)
    if not m:
        return s
    prefix, num_str, suffix = m.group(1), m.group(2), m.group(3)
    has_comma = "," in num_str
    decimals = len(num_str.split(".", 1)[1]) if "." in num_str else 0
    target = float(num_str.replace(",", ""))
    val = target * max(0.0, min(1.0, k))
    if decimals > 0:
        formatted = f"{val:,.{decimals}f}" if has_comma else f"{val:.{decimals}f}"
    else:
        formatted = f"{int(round(val)):,}" if has_comma else f"{int(round(val))}"
    return f"{prefix}{formatted}{suffix}"


def _pack_bento_boxes(cards: list[dict], area: layout.Box, cols: int, gap: float) -> list[layout.Box]:
    c = max(1, cols)
    rows_cells: list[list[tuple[int, int, int]]] = []  # (card_idx, col_start, span)
    cur_row: list[tuple[int, int, int]] = []
    col_used = 0
    for idx, card in enumerate(cards):
        span = max(1, min(c, int(card.get("span", 1))))
        if col_used + span > c:
            rows_cells.append(cur_row)
            cur_row = []
            col_used = 0
        cur_row.append((idx, col_used, span))
        col_used += span
    if cur_row:
        rows_cells.append(cur_row)

    n_rows = max(1, len(rows_cells))
    row_boxes = area.split_v([1.0] * n_rows, gap=gap)
    col_w = (area.w - gap * (c - 1)) / c
    out: list[layout.Box] = [area] * len(cards)
    for r_idx, row in enumerate(rows_cells):
        rb = row_boxes[r_idx]
        for idx, col_start, span in row:
            bx = area.x + col_start * (col_w + gap)
            bw = col_w * span + gap * (span - 1)
            out[idx] = layout.Box(bx, rb.y, bw, rb.h)
    return out


def bento_frame(
    sc: dict,
    t: float,
    d: float,
    w: int,
    h: int,
    accent: str = "#FFD23F",
    bg_mode: str = "dark",
    fonts: dict | None = None,
    scale: int | None = None,
) -> Image.Image:
    cards = [c for c in (sc.get("cards") or []) if isinstance(c, dict)]
    if not cards:
        raise ValueError("bento scene requires non-empty 'cards' list")

    bg, fg, muted, card_bg = _bg_colors(sc, bg_mode)
    acc_rgb = layout.parse_hex(accent, (255, 210, 63))
    ez = sc.get("easing") or sc.get("_easing") or "snappy"
    c = layout.Canvas(w, h, bg=bg, scale=scale, fonts=fonts)
    m = min(w, h)
    pad_x = w * 0.075
    pad_y = h * 0.085
    root = layout.Box(pad_x, pad_y, w - 2 * pad_x, h - 2 * pad_y)

    y_top = root.y
    title = str(sc.get("title") or "")
    subtitle = str(sc.get("subtitle") or "")
    if title:
        tsize = max(18.0, m * 0.048)
        c.text((root.x, y_top), title, "heading", tsize, fg + (255,), anchor="la")
        y_top += tsize * 1.25
    if subtitle:
        ssize = max(12.0, m * 0.024)
        c.text((root.x, y_top), subtitle, "body", ssize, muted + (255,), anchor="la")
        y_top += ssize * 1.35
    if title or subtitle:
        y_top += m * 0.02

    grid_box = layout.Box(root.x, y_top, root.w, max(60.0, root.bottom - y_top))
    if sc.get("columns"):
        cols = max(1, int(sc["columns"]))
    elif h > w * 1.05:
        cols = 1 if len(cards) <= 3 else 2
    else:
        cols = 2 if len(cards) in (2, 4) else (1 if len(cards) == 1 else 3)

    gap = max(10.0, m * 0.024)
    boxes = _pack_bento_boxes(cards, grid_box, cols, gap)

    for idx, (card, box) in enumerate(zip(cards, boxes)):
        delay = idx * 0.08
        anim_d = max(0.35, min(d * 0.55, 0.75))
        u = max(0.0, min(1.0, (t - delay) / anim_d))
        k = max(0.0, easing.ease(ez, u))
        alpha_k = min(1.0, u * 1.8)
        if alpha_k <= 0.01:
            continue
        slide_y = (1.0 - min(1.2, k)) * m * 0.025
        b = layout.Box(box.x, box.y + slide_y, box.w, box.h)

        hi = bool(card.get("highlight"))
        card_col = layout.parse_hex(card.get("color"), acc_rgb) if (hi or card.get("color")) else card_bg
        fill_col = layout.mix_color(bg, card_col, 0.24 if hi else 1.0) if hi else card_bg
        border_col = card_col if hi else layout.mix_color(card_bg, fg, 0.14)
        rad = max(12.0, min(b.w, b.h) * 0.08)
        a255 = int(round(255 * alpha_k))
        c.rounded_rect(b, rad, fill=fill_col + (a255,), outline=border_col + (int(round(190 * alpha_k)),), width=2.0 if hi else 1.2)

        inner = b.inset(min(b.w, b.h) * 0.12)
        lab_sz = max(11.0, min(inner.h * 0.16, m * 0.026))
        val_sz = max(20.0, min(inner.h * 0.42, m * 0.072))
        note_sz = max(10.0, min(inner.h * 0.14, m * 0.022))

        lab = str(card.get("label") or "")
        if lab:
            c.text((inner.x, inner.y), lab, "body", lab_sz, muted + (a255,), anchor="la")

        raw_val = str(card.get("value") or "")
        val_str = _animated_value(raw_val, min(1.0, u * 1.15))
        vy = inner.y + lab_sz * 1.55
        c.text((inner.x, vy), val_str, "heading", val_sz, (card_col if hi else fg) + (a255,), anchor="la")

        delta = card.get("delta")
        if delta:
            d_str = str(delta)
            is_neg = d_str.strip().startswith("-")
            d_col = (232, 93, 93) if is_neg else (72, 199, 142)
            dw, dh = c.text_size(d_str, "mono", note_sz)
            px = inner.right - dw - note_sz * 1.2
            py = inner.y
            c.rounded_rect((px, py, inner.right, py + dh + note_sz * 0.7), (dh + note_sz * 0.7) * 0.45, fill=d_col + (int(round(45 * alpha_k)),))
            c.text((px + note_sz * 0.6, py + note_sz * 0.35), d_str, "mono", note_sz, d_col + (a255,), anchor="la")

        spark = card.get("sparkline")
        if isinstance(spark, (list, tuple)) and len(spark) >= 2:
            sp_vals = [float(v) for v in spark]
            smin, smax = min(sp_vals), max(sp_vals)
            span = (smax - smin) or 1.0
            sp_top = max(vy + val_sz * 1.1, inner.bottom - inner.h * 0.24)
            sp_h = max(12.0, inner.bottom - sp_top)
            pts = [
                (
                    inner.x + inner.w * (j / (len(sp_vals) - 1)),
                    sp_top + sp_h * (1.0 - (v - smin) / span),
                )
                for j, v in enumerate(sp_vals)
            ]
            c.line(pts, fill=card_col + (a255,), width=max(2.0, m * 0.004))
        elif card.get("note"):
            c.text((inner.x, inner.bottom), str(card["note"]), "body", note_sz, muted + (a255,), anchor="ls")

    return c.finish()


def scene_video(sc: dict, d: float, w: int, h: int, fps: float, out: Path, accent: str = "#FFD23F", bg_mode: str = "dark") -> None:
    ang, samples = easing.motion_blur_params(
        sc,
        float(sc.get("shutter_angle", sc.get("_shutter_angle", 0.0))),
        int(sc.get("motion_samples", sc.get("_motion_samples", 1))),
    )
    sc_scale = layout.ssaa_scale()
    fonts = sc.get("_fonts")
    wr = motion.Writer(out, w, h, fps)
    try:
        for i in range(max(1, round(d * fps))):
            t = i / fps
            if ang > 0.0 and samples > 1:
                im = easing.motion_blur_frame(
                    lambda tau: chart_frame(sc, max(0.0, tau), d, w, h, accent=accent, bg_mode=bg_mode, fonts=fonts, scale=sc_scale),
                    t, fps, shutter_angle=ang, samples=samples,
                )
            else:
                im = chart_frame(sc, t, d, w, h, accent=accent, bg_mode=bg_mode, fonts=fonts, scale=sc_scale)
            wr.put(np.asarray(im.convert("RGB"), dtype=np.uint8))
    finally:
        wr.close()


def bento_scene_video(sc: dict, d: float, w: int, h: int, fps: float, out: Path, accent: str = "#FFD23F", bg_mode: str = "dark") -> None:
    ang, samples = easing.motion_blur_params(
        sc,
        float(sc.get("shutter_angle", sc.get("_shutter_angle", 0.0))),
        int(sc.get("motion_samples", sc.get("_motion_samples", 1))),
    )
    sc_scale = layout.ssaa_scale()
    fonts = sc.get("_fonts")
    wr = motion.Writer(out, w, h, fps)
    try:
        for i in range(max(1, round(d * fps))):
            t = i / fps
            if ang > 0.0 and samples > 1:
                im = easing.motion_blur_frame(
                    lambda tau: bento_frame(sc, max(0.0, tau), d, w, h, accent=accent, bg_mode=bg_mode, fonts=fonts, scale=sc_scale),
                    t, fps, shutter_angle=ang, samples=samples,
                )
            else:
                im = bento_frame(sc, t, d, w, h, accent=accent, bg_mode=bg_mode, fonts=fonts, scale=sc_scale)
            wr.put(np.asarray(im.convert("RGB"), dtype=np.uint8))
    finally:
        wr.close()
