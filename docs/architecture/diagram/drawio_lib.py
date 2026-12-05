#!/usr/bin/env python3
"""Shared draw.io XML primitives for the generators in this directory."""
import base64, datetime, re, subprocess
from pathlib import Path
from xml.sax.saxutils import escape

ICONS = Path(__file__).resolve().parents[3] / "node_modules"  # lucide-static and simple-icons, from package.json
BG, FG, MUTED, LINE = "#171717", "#e5e5e5", "#a3a3a3", "#d4d4d4"
cells = []
G = {}  # id -> (x, y, w, h) as drawn, so links can name a port by its absolute position
DY = 0
TH = 320
DX, DXFROM = 0, 99999  # slide everything right of DXFROM by DX: how a diagram sits 20px from its sidebar
TOPDY = 0
EDGE_FONT, HDR_FONT, SUB_FONT, ICON = 10, 15, 10, 18
CARD_FONT = 12
def Y(y):
    return y + (TOPDY if y >= 60 else 0) + (DY if y >= TH else 0)

def X(x):
    return x + (DX if x >= DXFROM else 0)

def at(id, side, v):
    """An exit/entry port on one side of a cell ("t", "b", "l", "r"), given as an absolute
    x (top/bottom) or y (left/right). Saves working the fraction out by hand:
    link(..., exit=at("ctl", "b", 1264), entry=at("XEN", "t", 1264)) draws a straight drop."""
    x, y, w, h = G[id]
    if side in "tb":
        return (round((X(v) - x) / w, 4), 0 if side == "t" else 1)
    return (0 if side == "l" else 1, round((Y(v) - y) / h, 4))

def attr(s):
    return escape(s, {'"': "&quot;"})

_cache = {}
def icon(name, color=FG):
    key = (name, color)
    if key in _cache:
        return _cache[key]
    lib, n = name.split(":")
    if lib == "lu":
        svg = (ICONS / "lucide-static/icons" / f"{n}.svg").read_text()
        svg = svg.replace("currentColor", color)
        svg = re.sub(r'class="[^"]*"', "", svg)
    else:
        svg = (ICONS / "simple-icons/icons" / f"{n}.svg").read_text()
        svg = svg.replace("<svg ", f'<svg fill="{color}" ', 1)
    b64 = base64.b64encode(svg.encode()).decode()
    _cache[key] = b64
    return b64


def text(id, html_, x, y, w, h, parent="1", extra=""):
    st = f"text;html=1;strokeColor=none;fillColor=none;fontColor={FG};fontFamily=Helvetica;align=left;verticalAlign=top;whiteSpace=wrap;" + extra
    G[id] = (X(x), Y(y), w, h)
    cells.append(f'<mxCell id="{id}" value="{attr(html_)}" style="{st}" vertex="1" parent="{parent}">'
                 f'<mxGeometry x="{X(x)}" y="{Y(y)}" width="{w}" height="{h}" as="geometry"/></mxCell>')


PL = {  # line planes
    "phys": ("#d4d4d4", False, 2.0), "tun": ("#4ade80", False, 1.8), "wg": ("#f87171", True, 1.4),
    "ts": ("#60a5fa", True, 1.5), "mgmt": ("#fb923c", False, 1.8), "sec": ("#a3e635", True, 1.5),
    "id": ("#2dd4bf", False, 1.5), "bk": ("#c084fc", False, 1.6), "mon": ("#facc15", False, 1.4),
    "api": ("#18bcf2", False, 1.4),
}

def tint(color, a=0.15):
    """Opaque fill: color at strength a over BG, so fills match and nothing underneath muddies them."""
    c = [int(color[i:i + 2], 16) for i in (1, 3, 5)]; b = [int(BG[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(y + a * (x - y)):02x}" for x, y in zip(c, b))


def last_updated(script):
    """Today if the generator or this library has uncommitted changes, else their last commit date."""
    here = Path(script).resolve().parent
    srcs = [Path(script).name, "drawio_lib.py"]
    git = lambda *a: subprocess.run(["git", *a, "--", *srcs], cwd=here, capture_output=True, text=True)
    try:
        if not git("status", "--porcelain").stdout.strip():
            date = git("log", "-1", "--format=%cs").stdout.strip()
            if date:
                return date
    except OSError:
        pass
    return datetime.date.today().isoformat()

def swatch(id, plane, x, cy, w=28):
    """A legend line sample drawn as a shape: glyphs like ━ and ┅ change width with the viewer's font."""
    c, dashed, sw = PL[plane]
    st = f"shape=line;html=1;strokeColor={c};strokeWidth={sw};fillColor=none;" + ("dashed=1;dashPattern=5 4;" if dashed else "")
    G[id] = (X(x), Y(cy - 5), w, 10)
    cells.append(f'<mxCell id="{id}" value="" style="{st}" vertex="1" parent="1">'
                 f'<mxGeometry x="{X(x)}" y="{Y(cy - 5)}" width="{w}" height="10" as="geometry"/></mxCell>')

def rect(id, x, y, w, h, stroke, fill=None, op=8, dashed=False, r=8, label="", extra=""):
    st = (f"rounded=1;absoluteArcSize=1;arcSize={r};html=1;strokeColor={stroke};strokeWidth=1.4;"
          f"fillColor={fill or stroke};fillOpacity={op};fontColor={FG};fontFamily=Helvetica;fontSize=11;"
          f"align=left;verticalAlign=top;spacingLeft=10;spacingTop=1;whiteSpace=wrap;")
    if dashed:
        st += "dashed=1;dashPattern=6 4;"
    G[id] = (X(x), Y(y), w, h)
    cells.append(f'<mxCell id="{id}" value="{attr(label)}" style="{st}{extra}" vertex="1" parent="1">'
                 f'<mxGeometry x="{X(x)}" y="{Y(y)}" width="{w}" height="{h}" as="geometry"/></mxCell>')

def blob(id, x, y, w, h, color, op=22):
    st = f"ellipse;html=1;strokeColor={color};strokeWidth=1.2;fillColor={color};fillOpacity={op};"
    G[id] = (X(x), Y(y), w, h)
    cells.append(f'<mxCell id="{id}" value="" style="{st}" vertex="1" parent="1">'
                 f'<mxGeometry x="{X(x)}" y="{Y(y)}" width="{w}" height="{h}" as="geometry"/></mxCell>')

def img(ic, s=16):
    return f'<img src="data:image/svg+xml;base64,{icon(ic)}" width="{s}" height="{s}" style="vertical-align:-3px">'

def card(id, title, lines, ic, x, y, w, h, stroke="#737373", fill="#1f1f1f", size=None):
    size = CARD_FONT if size is None else size
    G[id] = (X(x), Y(y), w, h)
    body = f'{img(ic, ICON)}&nbsp;<b style="font-size:{size}px">{escape(title)}</b>'
    if lines:
        body += "<br>" + "<br>".join(f'<span style="color:{MUTED};font-size:{SUB_FONT}px">{l}</span>' for l in lines)
    st = (f"rounded=1;absoluteArcSize=1;arcSize=10;html=1;strokeColor={stroke};strokeWidth=1.5;fillColor={fill};"
          f"fontColor={FG};fontFamily=Helvetica;align=left;verticalAlign=middle;spacingLeft=8;spacingRight=4;whiteSpace=wrap;")
    cells.append(f'<mxCell id="{id}" value="{attr(body)}" style="{st}" vertex="1" parent="1">'
                 f'<mxGeometry x="{X(x)}" y="{Y(y)}" width="{w}" height="{h}" as="geometry"/></mxCell>')

def pill(id, txt, x, y, w, color, h=22, size=10):
    st = (f"rounded=1;arcSize=50;html=1;strokeColor={color};strokeWidth=1.3;fillColor=#171717;fontColor={FG};"
          f"fontFamily=Helvetica;fontSize={size};align=center;verticalAlign=middle;whiteSpace=wrap;")
    G[id] = (X(x), Y(y), w, h)
    cells.append(f'<mxCell id="{id}" value="{attr(txt)}" style="{st}" vertex="1" parent="1">'
                 f'<mxGeometry x="{X(x)}" y="{Y(y)}" width="{w}" height="{h}" as="geometry"/></mxCell>')

def link(id, s, t, plane, label="", exit=None, entry=None, pts=None, lx=None, arrow=True, both=False):
    c, dashed, w = PL[plane]
    st = (f"edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;strokeColor={c};strokeWidth={w};"
          f"endArrow={'classicThin' if arrow else 'none'};endFill=1;endSize=7;fontColor={c};fontSize={EDGE_FONT};fontFamily=Helvetica;"
          f"labelBackgroundColor={BG};labelBorderColor={c};spacing=3;jumpStyle=arc;jumpSize=9;")
    if dashed:
        st += "dashed=1;dashPattern=5 4;"
    if both:
        st += "startArrow=classicThin;startFill=1;startSize=7;"
    for nm, v in (("exit", exit), ("entry", entry)):
        if v:
            st += f"{nm}X={v[0]};{nm}Y={v[1]};{nm}Dx=0;{nm}Dy=0;"
    g = f'<mxGeometry{"" if lx is None else f" x=\"{lx}\""} relative="1" as="geometry">'
    if pts:
        g += '<Array as="points">' + "".join(f'<mxPoint x="{X(p[0])}" y="{p[1] if len(p) == 3 else Y(p[1])}"/>' for p in pts) + "</Array>"
    g += "</mxGeometry>"
    lab = "&nbsp;" + escape(label).replace("\n", "<br>&nbsp;") + "&nbsp;" if label else ""
    cells.append(f'<mxCell id="{id}" value="{attr(lab)}" style="{st}" edge="1" parent="1" source="{s}" target="{t}">{g}</mxCell>')

def header(id, txt, x, y, color):
    w = 30 + int(len(txt) * HDR_FONT * 0.58)
    st = (f"rounded=0;html=1;strokeColor={color};strokeWidth=1.5;fillColor=#171717;fontColor={FG};fontFamily=Helvetica;fontSize={HDR_FONT};"
          f"fontStyle=1;align=center;verticalAlign=middle;")
    G[id] = (X(x), Y(y) - 4, w, HDR_FONT + 13)
    cells.append(f'<mxCell id="{id}" value="{attr(txt)}" style="{st}" vertex="1" parent="1">'
                 f'<mxGeometry x="{X(x)}" y="{Y(y) - 4}" width="{w}" height="{HDR_FONT + 13}" as="geometry"/></mxCell>')

def configure(**kw):
    """Set layout constants (fonts, the Y() and X() shifts) before drawing."""
    globals().update(kw)

def write(out, diagram_id, name, dx, dy, page_w, page_h):
    xml = (f'<mxfile host="upshot"><diagram id="{diagram_id}" name="{name}">'
           f'<mxGraphModel dx="{dx}" dy="{dy}" grid="0" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" '
           f'fold="1" page="1" pageScale="1" pageWidth="{page_w}" pageHeight="{page_h}" background="{BG}" math="0" shadow="0">'
           f'<root><mxCell id="0"/><mxCell id="1" parent="0"/>' + "".join(cells) + "</root></mxGraphModel></diagram></mxfile>\n")
    open(out, "w").write(xml)
    print("wrote", out, len(cells), "cells")
