#!/usr/bin/env python3
"""Generate the upgraded AST Figure 1 preserving the original 5-panel visual design.

Inherits 100% of the visual artwork, layout, palette, ISS 3D render, camera photo,
rectangular FOV pyramid, rose subheaders, teal ADP panel, and route plot from
OrbInspectLatex/figures/fig01_framework/viability_preserving_rollout_adp.{svg,drawio}
(which is never modified), updating only the targeted text/math labels to reflect the
upgraded Dual-Frontier LB-VR-ADP framework, multi-TOF passive-safe SOOAs, time-varying
illumination, Lyapunov tracking tube, and event-triggered online replanning.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/paper"))

import align_figure_notation as afn  # noqa: E402
from align_figure_notation import M, T, line, style_dict  # noqa: E402

SOURCE_DIR = ROOT / "OrbInspectLatex/figures/fig01_framework"
SOURCE_STEM = "viability_preserving_rollout_adp"
OUT_DIR = ROOT / "OrbInspectAST/figures/fig01_framework_ast"
OUT_STEM = "lb_vr_adp_framework"
OUT_PDF = ROOT / "OrbInspectAST/figures/fig01_architecture.pdf"

NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
ET.register_namespace("xhtml", "http://www.w3.org/1999/xhtml")

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


def find_chrome() -> str:
    for path in CHROME_CANDIDATES:
        if Path(path).exists():
            return path
    raise RuntimeError("No Chromium/Chrome executable found for SVG-to-PDF rendering.")


def render_label_svg(cell, lines, stem: str, min_size: float = 17.5):
    """Wrapper around afn.label_svg that allows slightly wider expressions down to min_size."""
    x, y, w, h = afn.geometry(cell)
    style = style_dict(cell)
    original_size = float(style["fontSize"])
    color = style.get("fontColor", "#000000")
    bold = int(style.get("fontStyle", "0")) & 1
    font = afn.pymupdf.Font("hebo" if bold else "helv")
    size = original_size
    for _ in range(18):
        widths = [
            sum(
                font.text_length(r["value"], fontsize=size)
                if r["kind"] == "text"
                else afn.math_svg(r["value"], size, color)[1]
                for r in runs
            )
            for runs in lines
        ]
        line_metrics = []
        for runs in lines:
            ascents, descents = [size * 0.82], [size * 0.22]
            for run in runs:
                if run["kind"] == "math":
                    _, _, mh, depth = afn.math_svg(run["value"], size, color)
                    ascents.append(mh - depth)
                    descents.append(depth)
            ascent, descent = max(ascents), max(descents)
            line_metrics.append((max(size * 1.2, ascent + descent), ascent, descent))
        total_h = sum(m[0] for m in line_metrics)
        factor = min(1.0, (w - 2.0) / max(widths), h / total_h)
        if factor >= 0.999:
            break
        size *= factor * 0.996

    if size < min_size:
        raise AssertionError(
            f"Label {cell.get('id')} shrank to {size:.2f}pt (< {min_size}pt): {lines}"
        )

    afn.set_style(cell, fontSize=f"{size:.5f}", whiteSpace="nowrap", overflow="fill")
    cell.set("value", afn.native_value(lines))
    cell.set("notationSource", json.dumps(lines, ensure_ascii=False))
    group = ET.Element(
        "{" + NS + "}g",
        id=f"label-{stem}-{cell.get('id')}",
        **{
            "data-cell-id": cell.get("id"),
            "data-notation-source": json.dumps(lines, ensure_ascii=False),
        },
    )
    top = y + (h - total_h) / 2.0
    for i, runs in enumerate(lines):
        line_h, ascent, descent = line_metrics[i]
        align = style.get("align", "center")
        left = (
            x
            if align == "left"
            else (x + w - widths[i] if align == "right" else x + (w - widths[i]) / 2.0)
        )
        baseline = top + (line_h - ascent - descent) / 2.0 + ascent
        for run in runs:
            if run["kind"] == "text":
                e = ET.SubElement(
                    group,
                    "{" + NS + "}text",
                    x=str(left),
                    y=str(baseline),
                    **{
                        "font-family": "Arial,Helvetica,sans-serif",
                        "font-size": str(size),
                        "font-weight": "700" if bold else "400",
                        "fill": color,
                    },
                )
                e.text = run["value"].replace(" ", "\u00a0")
                left += font.text_length(run["value"], fontsize=size)
            else:
                math_el, mw, mh, depth = afn.math_svg(run["value"], size, color)
                sub = ET.SubElement(
                    group,
                    "{" + NS + "}g",
                    transform=f"translate({left},{baseline - mh + depth})",
                )
                sub.extend(copy.deepcopy(list(math_el)))
                left += mw
        top += line_h
    return group, {
        "id": cell.get("id"),
        "font_size": round(size, 2),
        "orig_size": original_size,
        "width": round(max(widths), 1),
        "box_width": w,
    }


def ast_label_updates() -> dict[str, list]:
    """Exact AST LB-VR-ADP label replacements matching OrbInspectAST/main.tex."""
    return {
        # Panel II: Camera, LOS & Sun
        "99": line(T("II. Camera, LOS & Sun")),
        "129": line(T("Range · FOV · LOS · Sun/shadow")),
        "131": line(T("Valid targets → "), M(r"G_j(t)")),
        "133": line(M(r"s=(j,\mathbf{m},\boldsymbol{\beta},t,b_{\Delta v},b_T,h)")),
        # Panel III: Multi-TOF HCW -> Passive-Safe SOOA
        "hcw-c-1": line(T("III. Multi-TOF HCW → Passive-Safe SOOA")),
        "hcw-c-8": line(T("Multi-TOF · 90–450 s")),
        "hcw-c-20": line(M(r"\mathbf{x}_{ij,\tau}(t),\;\mathbf{u}_{ij,\tau}(t)")),
        "hcw-c-24": line(T("Input, speed, slew")),
        "hcw-c-26": line(T("Tube clearance")),
        "hcw-c-28": line(T("Passive drift")),
        "hcw-c-29": line(T("All pass: "), M(r"\chi_{ij,\tau}=1")),
        "hcw-c-33": line(T("SOOA "), M(r"\mathsf{a}_{ij,\tau}")),
        "hcw-c-39": line(M(r"\ell_{ij,\tau}")),
        "hcw-c-44": line(T("Node: view + "), M(r"G_j(t)")),
        # Panel IV: Dual-Frontier LB-VR-ADP
        "adp-d-1": line(T("IV. Dual-Frontier LB-VR-ADP")),
        "adp-d-3": line(T("1  Dual-frontier search")),
        "adp-d-6": line(T("Queues "), M(r"\mathcal{O}_L,\mathcal{O}_U"), T(" · LB prune")),
        "adp-d-5": line(T("2  Fortified portfolio tails")),
        "adp-d-7": line(T("5-policy "), M(r"\mathcal{M}"), T(" + carried tail "), M(r"\tilde{\pi}_k")),
        "adp-d-34": line(T("Certified incumbent")),
        "adp-d-35": line(M(r"U=\min(\tilde{\pi}_k,\mathcal{M})")),
        "adp-d-37": line(T("Pruned / infeasible")),
        "adp-d-38": line(M(r"\widehat{V}_0^{\mathcal{M}}(s)=+\infty")),
        "adp-d-39": line(M(r"a=(j',\tau)\in\mathcal{U}_s(s)")),
        "adp-d-40": line(T("Within "), M(r"(H,B_{\Delta v},B_T)"), T(" & "), M(r"\tau_{\mathrm{comp}}")),
        "adp-d-44": line(T("3  Dual set-cover lower bound & anytime gap certificate")),
        "adp-d-46": line(
            M(r"L_{\mathrm{root}}\leq V^\star(s)\leq U,\quad \varepsilon_{\mathrm{gap}}=(U-L_{\mathrm{root}})/L_{\mathrm{root}}")
        ),
        # Panel V: Online Replanning
        "235": line(T("V. Online Replanning")),
        "237": line(T("Action "), M(r"a^\star=(j^\star,\tau^\star)")),
        "238": line(T("Carry "), M(r"\tilde{\pi}_{k+1}"), T(" & gap "), M(r"\varepsilon_{\mathrm{gap}}")),
        "242": line(T("LQR + "), M(r"J_2"), T(" closed-loop")),
        "243": line(M(r"\|\mathbf{e}_r\|_2\leq r_{\mathrm{tube}}^{\mathrm{cont}}"), T(" (Thm. 4)")),
        "371": line(T("Event-triggered online replan")),
    }


def export_svg_to_pdf(svg_path: Path, pdf_path: Path) -> None:
    chrome = find_chrome()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = Path(tmpdir) / "render.html"
        svg_uri = svg_path.resolve().as_uri()
        html_path.write_text(
            f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  @page {{ size: 1650px 983px; margin: 0; }}
  html, body {{
    margin: 0; padding: 0;
    width: 1650px; height: 983px;
    overflow: hidden; background: #ffffff;
  }}
  img, object {{
    display: block; width: 1650px; height: 983px; border: 0;
  }}
</style>
</head>
<body>
  <object type="image/svg+xml" data="{svg_uri}" width="1650" height="983"></object>
</body>
</html>
""",
            encoding="utf-8",
        )
        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--allow-file-access-from-files",
            "--print-to-pdf-no-header",
            f"--print-to-pdf={pdf_path.resolve()}",
            html_path.resolve().as_uri(),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not pdf_path.exists():
            raise RuntimeError(
                f"Chrome PDF export failed (rc={res.returncode}):\n{res.stderr}"
            )


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    native = ET.parse(SOURCE_DIR / f"{SOURCE_STEM}.drawio").getroot()
    svg = ET.parse(SOURCE_DIR / f"{SOURCE_STEM}.svg").getroot()

    cells = {c.get("id"): c for c in native.findall(".//mxCell")}
    groups = {g.get("data-cell-id"): g for g in svg.iter() if g.get("data-cell-id")}
    parents = {child: parent for parent in svg.iter() for child in parent}

    updates = ast_label_updates()
    metrics = []
    for cid, lines in updates.items():
        if cid not in cells:
            raise KeyError(f"Missing drawio cell {cid}")
        if cid not in groups:
            raise KeyError(f"Missing SVG data-cell-id {cid}")
        cell = cells[cid]
        # Micro-adjustments for comfortable padding inside native boxes
        if cid == "371":
            afn.change_geometry(cell, x=835, width=485)
        elif cid == "adp-d-38":
            x0, y0, w0, h0 = afn.geometry(cell)
            afn.change_geometry(cell, y=y0 + 4.0)
        elif cid in ("242", "243"):
            x0, y0, w0, h0 = afn.geometry(cell)
            afn.change_geometry(cell, x=x0 + 8.0, width=w0 - 16.0)
        group, metric = render_label_svg(cell, lines, "ASTFigure1", min_size=17.5)
        metrics.append(metric)

        # Native draw.io coordinates are offset by (-16, -14) in the exported SVG.
        wrapper = ET.Element("{" + NS + "}g", transform="translate(-16,-14)")
        wrapper.append(group)

        target = groups[cid]
        parent = parents[target]
        if parent.get("transform") == "translate(-16,-14)" and len(parent) == 1:
            target, parent = parent, parents[parent]
        idx = list(parent).index(target)
        parent.remove(target)
        parent.insert(idx, wrapper)

    out_drawio = OUT_DIR / f"{OUT_STEM}.drawio"
    out_svg = OUT_DIR / f"{OUT_STEM}.svg"
    ET.ElementTree(native).write(out_drawio, encoding="utf-8", xml_declaration=True)
    raw = ET.tostring(svg, encoding="unicode")
    raw = "\n".join(l.rstrip(" \t") for l in raw.splitlines()) + "\n"
    out_svg.write_text(raw, encoding="utf-8")

    export_svg_to_pdf(out_svg, OUT_PDF)

    print(f"Wrote {out_drawio}")
    print(f"Wrote {out_svg}")
    print(f"Wrote {OUT_PDF}")
    print("\nLabel typography metrics:")
    for m in metrics:
        flag = "  <-- SHRUNK" if m["font_size"] < m["orig_size"] - 3.0 else ""
        print(
            f"  {m['id']:10s} | {m['font_size']:5.2f}pt (orig {m['orig_size']:4.1f}pt) | "
            f"w={m['width']:5.1f}/{m['box_width']:5.1f}{flag}"
        )


if __name__ == "__main__":
    main()
