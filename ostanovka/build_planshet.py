# -*- coding: utf-8 -*-
"""Планшет 550×750 мм (вертикальный) — павильон «Волна».
Масштабы: генплан 1:200, фасад / разрез А–А / план 1:50, узел 1:10.
SVG строится в миллиметрах листа: при печати 100 % масштабы точные.
Чертежи фасада, разреза и плана берутся из build.py (лист А3) и переставляются."""
import math, base64, re, sys

SRC = open("build.py", encoding="utf-8").read()
helpers, rest = SRC.split("# ------------------------------------------------------------------ document")
exec(helpers)

def section(name):
    i = rest.index(f"# ================================================================== {name}")
    j = rest.find("# ==================================================================", i + 10)
    return rest[i:j if j > 0 else len(rest)]

def run(code, repl):
    for a, b in repl:
        assert a in code, a
        code = code.replace(a, b)
    exec(code, globals())

W, H = 550, 750
PAPER = "#faf7f1"
PERSP = sys.argv[1] if len(sys.argv) > 1 else "perspektiva.jpg"
persp_b64 = base64.b64encode(open(PERSP, "rb").read()).decode()

# ---- шапка SVG: берём <defs> из А3
head = rest.split("add(f'''", 1)[1].split("''')", 1)[0]
head = head.replace("{W}", str(W)).replace("{H}", str(H)).replace("{WOODF}", WOODF).replace("{ROOF}", ROOF)
head = re.sub(r'<clipPath id="skclip">.*?</clipPath>', '', head)
head = head.replace('<rect x="20" y="5" width="395" height="287"', f'<rect x="10" y="10" width="{W-20}" height="{H-20}"')
add(head)

def title(x, y, name, scale, w=None):
    text(x, y, name, size=6.0, family="DejaVu Serif", letter_spacing="0.25")
    text(x, y + 5.6, scale, size=3.2, fill="#7a6e63")
    if w: add(f'<line x1="{f(x)}" y1="{f(y+1.6)}" x2="{f(x+w)}" y2="{f(y+1.6)}" stroke="{INK}" stroke-width="0.3"/>')

L = 18          # левое поле содержимого
R = W - 18      # правое

add('<!--SEC:title-->')
# ================================================================== ЗАГОЛОВОК
text(L, 40, "ОСТАНОВКА", size=24, family="DejaVu Serif", letter_spacing="2.5")
text(L + 1, 52, "остановочный павильон «Волна» · биоорганика в городской среде", size=5.2,
     family="DejaVu Serif", font_style="italic", fill="#6b5f54")
add(f'<line x1="{L+1}" y1="57" x2="{R}" y2="57" stroke="{INK}" stroke-width="0.35"/>')
for i, (a, b) in enumerate([("длина", "6,00 м"), ("глубина", "2,14 м"), ("высота", "3,25 м"),
                            ("навес", "12,8 м²"), ("мест", "6")]):
    x = 330 + i * 41
    text(x, 34, b, size=7.0, family="DejaVu Serif")
    text(x, 41, a, size=3.0, fill="#7a6e63")

add('<!--SEC:persp-->')
# ================================================================== ПЕРСПЕКТИВА
py0, ph = 64, 262
add(f'<clipPath id="pclip"><rect x="{L}" y="{py0}" width="{R-L}" height="{ph}"/></clipPath>')
add(f'<image x="{L}" y="{py0}" width="{R-L}" height="{ph}" preserveAspectRatio="xMidYMid slice" clip-path="url(#pclip)" '
    f'xlink:href="data:image/jpeg;base64,{persp_b64}"/>')
add(f'<rect x="{L}" y="{py0}" width="{R-L}" height="{ph}" fill="none" stroke="{INK}" stroke-width="0.3"/>')
add(f'<rect x="{L}" y="{py0+ph-13}" width="78" height="13" fill="{PAPER}" opacity="0.92"/>')
text(L + 4, py0 + ph - 5, "ПЕРСПЕКТИВА", size=5.4, family="DejaVu Serif", letter_spacing="0.25")

add('<!--SEC:genplan-->')
# ================================================================== ГЕНПЛАН 1:200
G0 = 340
title(L, G0, "ГЕНЕРАЛЬНЫЙ ПЛАН", "М 1:200", 95)
U0, U1, V0, V1 = -22.0, 29.6, -18.0, 14.4          # 51.6 × 32.4 м  ->  258 × 162 мм
gv = View(L - U0 * 5, G0 + 10 + V1 * 5, 5)
add(f'<clipPath id="gp"><rect x="{f(gv.p(U0,V1)[0])}" y="{f(gv.p(U0,V1)[1])}" width="{f((U1-U0)*5)}" height="{f((V1-V0)*5)}"/></clipPath><g clip-path="url(#gp)">')
gv.rect(U0, V0, U1, V1, fill="url(#grass)")
# поперечная улица справа
gv.rect(19.5, V0, 26.5, V1, fill="#c9c6c1")
gv.line(23.0, V0, 23.0, V1, stroke="#ffffff", stroke_width=0.3, stroke_dasharray="3 2")
gv.rect(17.5, -0.6, 19.5, V1, fill="url(#tiles200)"); gv.rect(26.5, -0.6, 28.5, V1, fill="url(#tiles200)")
gv.rect(17.5, V0, 19.5, -8.0, fill="url(#tiles200)"); gv.rect(26.5, V0, 28.5, -8.0, fill="url(#tiles200)")
# основная улица
gv.rect(U0, -8.0, U1, -0.6, fill="#c9c6c1")
gv.rect(U0, -10.6, 19.5, -8.0, fill="url(#tiles200)"); gv.rect(26.5, -10.6, U1, -8.0, fill="url(#tiles200)")
gv.rect(U0, -0.6, 19.5, 3.0, fill="url(#tiles200)"); gv.rect(26.5, -0.6, U1, 3.0, fill="url(#tiles200)")
for a, b in ((U0, 19.5), (26.5, U1)):
    for v in (-0.6, -8.0):
        gv.line(a, v, b, v, stroke=INK, stroke_width=0.35)
    gv.line(a, 3.0, b, 3.0, stroke=INK, stroke_width=0.2); gv.line(a, -10.6, b, -10.6, stroke=INK, stroke_width=0.2)
for u in (19.5, 26.5):
    gv.line(u, V0, u, -8.0, stroke=INK, stroke_width=0.35); gv.line(u, -0.6, u, V1, stroke=INK, stroke_width=0.35)
gv.line(U0, -4.3, 19.5, -4.3, stroke="#ffffff", stroke_width=0.35, stroke_dasharray="3 2")
gv.line(26.5, -4.3, U1, -4.3, stroke="#ffffff", stroke_width=0.35, stroke_dasharray="3 2")
# переходы
for i in range(6):
    gv.rect(11.0 + i * 0.8, -8.0, 11.4 + i * 0.8, -0.6, fill="#ffffff")
    gv.rect(19.5, -1.4 - i * 0.8, 26.5, -1.0 - i * 0.8, fill="#ffffff")
# зона остановки: зигзаг и тактильная полоса
gv.path([(-12 + i * 1.0, -1.0 if i % 2 else -1.9) for i in range(0, 23)], close=False, fill="none", stroke="#e3b81c", stroke_width=0.3)
gv.rect(-12, -0.6, 10, -0.1, fill="#f0d98a")
gv.rect(-10.0, -3.75, 2.0, -1.25, fill="#ffffff", stroke=INK, stroke_width=0.2, rx=0.4)
gv.text(-4, -2.85, "автобус", size=2.2, anchor="middle", fill="#6b645d")
# жилой дом напротив
gv.rect(-18, V0 - 1, 12, -13.0, fill="#e8e2d8", stroke=INK, stroke_width=0.35)
gv.rect(-18, V0 - 1, 12, -13.0, fill="url(#earth)", opacity=0.35)
gv.text(-3, -15.8, "жилой дом", size=2.4, anchor="middle", fill="#5a544e")
# сквер: плавные «биоорганические» дорожки
path1 = [(8.2, 3.0), (8.8, 5.2), (11.0, 7.0), (14.0, 8.0), (17.5, 8.2)]
path2 = [(-21.9, 9.5), (-16, 8.0), (-10, 9.8), (-4, 11.2), (2, 10.0), (7, 8.4), (11.0, 7.0)]
for pth, wd in ((path1, 1.8), (path2, 1.6)):
    c = catmull(pth, 12)
    Lp, Rp = offset(c, lambda t: wd)
    gv.path(Lp + Rp[::-1], fill="url(#tiles200)", stroke=INK, stroke_width=0.15)
# площадка-клумба (органическая форма)
blob = [(-9 + 3.2 * math.cos(a) * (1 + .18 * math.sin(3 * a)), 5.6 + 2.0 * math.sin(a) * (1 + .18 * math.cos(2 * a))) for a in [i / 40 * 2 * math.pi for i in range(40)]]
gv.path(blob, fill="#c8d4b0", stroke="#6f7f5c", stroke_width=0.18)
for (u, v) in [(-10, 5.8), (-8.4, 5.0), (-7.6, 6.4), (-9.6, 4.6)]:
    gv.circle(u, v, 0.45, fill="#e9b9b0", stroke="#9c6d65", stroke_width=0.1)
# деревья
trees = [(-19, 5.0, 2.0), (-15, 12.6, 2.3), (-14, 4.6, 1.8), (-4.6, 5.2, 1.8), (-0.6, 6.0, 2.1), (3.4, 5.4, 1.8),
         (6.6, 12.4, 2.2), (0.5, 13.2, 1.9), (-8, 13.0, 2.0), (13.5, 11.6, 2.0), (15.0, 4.6, 1.6),
         (-20, -15.0, 1.5), (14.8, -14.6, 1.6), (29.0, 6.0, 1.7), (29.0, -14, 1.6)]
for (u, v, r) in trees:
    gv.circle(u + 0.3, v - 0.3, r, fill="#9aa68a", opacity=0.35)
    gv.circle(u, v, r, fill="#b7c39f", stroke="#6f7f5c", stroke_width=0.18)
    gv.circle(u, v, 0.15, fill="#6f7f5c")
for (u, v) in [(-0.6, 3.6), (0.4, 3.9), (1.5, 3.55), (4.6, 3.7), (5.6, 3.95), (6.6, 3.6)]:
    gv.circle(u, v, 0.6, fill="#c3ceab", stroke="#7f8f6c", stroke_width=0.12)
# скамьи сквера
for (u, v) in [(-6.5, 10.6), (4.5, 9.4)]:
    gv.rect(u, v, u + 1.8, v + 0.5, fill="#cfa06a", stroke=INK, stroke_width=0.12)
# павильон
gv.path([(0, -0.22), (6.0, -0.22), (6.0, 1.92), (0, 1.92)], fill="#cfa06a", stroke=INK, stroke_width=0.45)
for xr in (0.3, 1.65, 3.0, 4.35, 5.7):
    gv.line(xr, -0.22, xr, 1.92, stroke="#8a5a2b", stroke_width=0.15)
gv.circle(-1.0, -0.3, 0.18, fill=INK)
gv.circle(6.6, 1.4, 0.25, fill="none", stroke=INK, stroke_width=0.15)
add('</g>')
gv.rect(U0, V0, U1, V1, fill="none", stroke=INK, stroke_width=0.3)
def gl(u, v, t, **a): gv.text(u, v, t, size=2.3, fill="#3d3732", **a)
gl(-21.3, -6.3, "проезжая часть"); gl(-21.3, 0.8, "тротуар"); gl(-21.3, 3.8, "сквер")
gl(10.6, -7.4, "пешеходный переход", anchor="end")
gv.line(3.0, 0.85, 8.0, -0.2, stroke=INK, stroke_width=0.14)
add(f'<circle cx="{f(gv.p(3,0.85)[0])}" cy="{f(gv.p(3,0.85)[1])}" r="0.4" fill="{INK}"/>')
gl(8.2, -0.25, "павильон «Волна»", weight=600)
gl(-1.3, 0.9, "знак «А»", anchor="end")
gl(-9, 2.2, "цветник", anchor="middle")
gv.text(23.0, 12.0, "ул.", size=2.2, anchor="middle", fill="#5a544e")

add('<!--SEC:rose-->')
# --- роза ветров + путь солнца (отдельный круг в углу сквера, север вверх)
RW = 30
rcx, rcy = R - 40, G0 + 58
add(f'<circle cx="{rcx}" cy="{rcy}" r="{RW+5}" fill="{PAPER}" stroke="{INK}" stroke-width="0.25"/>')
for rr in (RW * 0.33, RW * 0.66, RW):
    add(f'<circle cx="{rcx}" cy="{rcy}" r="{f(rr)}" fill="none" stroke="#b9b0a4" stroke-width="0.15" stroke-dasharray="1 0.8"/>')
dirs = ["С", "СВ", "В", "ЮВ", "Ю", "ЮЗ", "З", "СЗ"]
wind = [14, 19, 12, 8, 7, 11, 13, 16]          # % повторяемости (ориентировочно)
for i in range(8):
    a = math.radians(i * 45)
    add(f'<line x1="{rcx}" y1="{rcy}" x2="{f(rcx+math.sin(a)*(RW+5))}" y2="{f(rcy-math.cos(a)*(RW+5))}" stroke="#b9b0a4" stroke-width="0.15"/>')
    tx, ty = rcx + math.sin(a) * (RW + 9), rcy - math.cos(a) * (RW + 9) + 1.3
    text(tx, ty, dirs[i], size=3.0 if len(dirs[i]) == 1 else 2.5, anchor="middle", weight=600 if i == 0 else 400)
pts = []
for i in range(8):
    a = math.radians(i * 45); r = RW * wind[i] / 20
    pts.append(f"{f(rcx+math.sin(a)*r)},{f(rcy-math.cos(a)*r)}")
add(f'<polygon points="{" ".join(pts)}" fill="#5f87a8" fill-opacity="0.28" stroke="#2f5878" stroke-width="0.45"/>')
# путь солнца (широта Ташкента ≈ 41,3° с.ш.): лето, равноденствие, зима
phi = math.radians(41.3)
def sunpath(decl):
    d = math.radians(decl); out = []
    for k_ in range(-90, 91):
        Hh = math.radians(k_ * 1.0)
        sh = math.sin(phi) * math.sin(d) + math.cos(phi) * math.cos(d) * math.cos(Hh)
        h = math.asin(sh)
        if h < 0: continue
        az = math.atan2(math.sin(Hh), math.cos(Hh) * math.sin(phi) - math.tan(d) * math.cos(phi)) + math.pi  # от севера по часовой
        r = RW * (1 - math.degrees(h) / 90)
        out.append((rcx + math.sin(az) * r, rcy - math.cos(az) * r))
    return out
for decl, col, lab in ((23.44, "#d9822b", "22 июня"), (0, "#e0a930", "21 марта / 23 сент."), (-23.44, "#c9b25a", "22 дек.")):
    sp = sunpath(decl)
    add(f'<path d="M{" L".join(f"{f(x)},{f(y)}" for x, y in sp)}" fill="none" stroke="{col}" stroke-width="0.7"/>')
    for (x, y), nm in ((sp[0], "восход"), (sp[-1], "закат")):
        add(f'<circle cx="{f(x)}" cy="{f(y)}" r="1.1" fill="{col}"/>')
# солнце в зените (полдень, лето)
spm = sunpath(23.44); mx_, my_ = spm[len(spm) // 2]
add(f'<g transform="translate({f(mx_)},{f(my_)})"><circle r="2" fill="#f2c14e" stroke="#c98a1a" stroke-width="0.3"/>' +
    "".join(f'<line x1="{f(math.cos(a)*2.8)}" y1="{f(math.sin(a)*2.8)}" x2="{f(math.cos(a)*4)}" y2="{f(math.sin(a)*4)}" stroke="#c98a1a" stroke-width="0.3"/>' for a in [i * math.pi / 4 for i in range(8)]) + '</g>')
e = sunpath(0)
text(e[0][0] + 3, e[0][1] - 2, "восход", size=2.6, fill="#a05a10", weight=600)
text(e[-1][0] - 3, e[-1][1] - 2, "закат", size=2.6, fill="#a05a10", anchor="end", weight=600)
text(rcx, rcy + RW + 17, "РОЗА ВЕТРОВ И ПУТЬ СОЛНЦА", size=3.2, anchor="middle", family="DejaVu Serif", letter_spacing="0.15")
lg = [("#2f5878", "ветер, % повторяемости"), ("#d9822b", "солнце 22 июня"), ("#e0a930", "равноденствие"), ("#c9b25a", "солнце 22 декабря")]
for i, (c_, t_) in enumerate(lg):
    yy = rcy + RW + 23 + i * 4.2
    add(f'<line x1="{rcx-26}" y1="{f(yy-1)}" x2="{rcx-20}" y2="{f(yy-1)}" stroke="{c_}" stroke-width="0.9"/>')
    text(rcx - 18, yy, t_, size=2.5, fill="#4a423b")

add('<!--SEC:concept-->')
# ================================================================== КОНЦЕПЦИЯ «БИООРГАНИКА»
cx0, cy0 = 290, G0
title(cx0, cy0, "КОНЦЕПЦИЯ · БИООРГАНИКА", "форма из природы", 120)
conc = ["Форма павильона рождена природой. Рёбра-рамы повторяют",
        "прожилки листа и рёбра живого организма, волнообразная",
        "кровля — движение ветра и воды. В павильоне нет прямых",
        "углов в силуэте: всё течёт и изгибается, как растение.",
        "Материалы натуральные — клеёное дерево, стекло, зелень",
        "в кашпо; павильон продолжает сквер, а не спорит с ним."]
for i, l in enumerate(conc):
    text(cx0, cy0 + 14 + i * 4.6, l, size=3.0, fill="#4a423b")
# пиктограммы: лист → рёбра → волна → павильон
py_ = cy0 + 50
def leaf(ox, oy):
    add(f'<path d="M{ox},{oy+12} C{ox+4},{oy+2} {ox+14},{oy-2} {ox+22},{oy} C{ox+18},{oy+8} {ox+8},{oy+14} {ox},{oy+12} Z" fill="#c8d4b0" stroke="{INK}" stroke-width="0.3"/>')
    add(f'<path d="M{ox},{oy+12} C{ox+8},{oy+7} {ox+15},{oy+3} {ox+22},{oy}" fill="none" stroke="{INK}" stroke-width="0.25"/>')
    for t in (0.25, 0.45, 0.65):
        bx_, by_ = ox + 22 * t, oy + 12 - 12 * t * 0.95
        add(f'<path d="M{f(bx_)},{f(by_)} q2,-3 5,-3.5" fill="none" stroke="{INK}" stroke-width="0.18"/>')
def ribs_ic(ox, oy):
    for j in range(5):
        x = ox + j * 4.6
        add(f'<path d="M{f(x)},{oy+13} C{f(x-0.3)},{oy+6} {f(x+0.5)},{oy+1} {f(x+4)},{f(oy+0.5-0.6*math.sin(j))}" fill="none" stroke="#a4703c" stroke-width="1"/>')
def wave_ic(ox, oy):
    add(f'<path d="M{ox},{oy+6} C{ox+6},{oy-1} {ox+11},{oy-1} {ox+13},{oy+5} S{ox+19},{oy+11} {ox+24},{oy+3}" fill="none" stroke="#5f87a8" stroke-width="1.2"/>')
    add(f'<path d="M{ox},{oy+10} C{ox+6},{oy+3} {ox+11},{oy+3} {ox+13},{oy+9} S{ox+19},{oy+15} {ox+24},{oy+7}" fill="none" stroke="#5f87a8" stroke-width="0.5"/>')
def pav_ic(ox, oy):
    add(f'<path d="M{ox},{oy+3} C{ox+7},{oy-1} {ox+13},{oy+5} {ox+24},{oy+1}" fill="none" stroke="{INK}" stroke-width="1"/>')
    for j in range(5):
        x = ox + 1 + j * 5.5
        add(f'<line x1="{f(x)}" y1="{f(oy+2.5-math.sin(j)*0.8)}" x2="{f(x)}" y2="{oy+14}" stroke="#a4703c" stroke-width="0.9"/>')
    add(f'<line x1="{ox-1}" y1="{oy+14}" x2="{ox+25}" y2="{oy+14}" stroke="{INK}" stroke-width="0.4"/>')
labels = ["лист", "рёбра", "волна", "павильон"]
for j, fn in enumerate((leaf, ribs_ic, wave_ic, pav_ic)):
    ox = cx0 + j * 34
    fn(ox, py_)
    text(ox + 11, py_ + 21, labels[j], size=2.8, anchor="middle", fill="#6b5f54")
    if j < 3: text(ox + 28.5, py_ + 9, "→", size=4.5, anchor="middle")
# ориентация
ori = ["Ориентация: павильон открыт на юг, к дороге. Утром солнце",
       "с востока, вечером — с запада: задняя стеклянная стенка",
       "и боковое стекло защищают от преобладающих С–СВ ветров,",
       "волна кровли даёт тень в полдень."]
for i, l in enumerate(ori):
    text(cx0, py_ + 32 + i * 4.4, l, size=2.8, fill="#4a423b")

add('<!--SEC:persp2-->')
# вторая перспектива — вид с тротуара
p2_b64 = base64.b64encode(open(sys.argv[2], "rb").read()).decode() if len(sys.argv) > 2 else None
if p2_b64:
    vx, vy, vw, vh = cx0, py_ + 52, 150, 70
    add(f'<clipPath id="p2clip"><rect x="{vx}" y="{vy}" width="{vw}" height="{vh}"/></clipPath>')
    add(f'<image x="{vx}" y="{vy}" width="{vw}" height="{vh}" preserveAspectRatio="xMidYMid slice" clip-path="url(#p2clip)" xlink:href="data:image/jpeg;base64,{p2_b64}"/>')
    add(f'<rect x="{vx}" y="{vy}" width="{vw}" height="{vh}" fill="none" stroke="{INK}" stroke-width="0.25"/>')
    text(vx + vw + 3, vy + vh - 1, "вид с тротуара", size=2.6, fill="#6b5f54")

# ================================================================== ФАСАД / РАЗРЕЗ А–А / ПЛАН  (1:50)
k = 20
R4 = 528            # верх ряда
add('<!--SEC:facade-->')
run(section("ФАСАД 1:50"), [
    ("fv = View(192, 92, k)", f"fv = View({L+40}, {R4+90}, k)"),
    ('title(186, 17, "ФАСАД", "М 1:50", 30)', f'title({L}, {R4}, "ФАСАД", "М 1:50", 40)'),
])
add('<!--SEC:razrez-->')
run(section("РАЗРЕЗ 1-1 1:50"), [
    ("xv = View(305, 196, k)", f"xv = View({L+222}, {R4+90}, k)"),
    ('title(285, 116, "РАЗРЕЗ 1–1", "М 1:50", 46)', f'title({L+190}, {R4}, "РАЗРЕЗ А–А", "М 1:50", 56)'),
])
add('<!--SEC:plan-->')
run(section("ПЛАН 1:50"), [
    ("pv = FlipView(56, 215, k)", f"pv = FlipView({R-140}, {R4+62}, k)"),
    ('title(26, 166, "ПЛАН", "М 1:50  (на отм. +1.000)", 44)', f'title({R-172}, {R4}, "ПЛАН", "М 1:50  (на отм. +1.000)", 60)'),
    ('"1", size=2.4, anchor="middle", weight=600', '"А", size=2.6, anchor="middle", weight=600'),
])

add('<!--SEC:mat-->')
# ================================================================== МАТЕРИАЛЫ
R5 = 650
run(section("МАТЕРИАЛЫ / ЭКСПЛИКАЦИЯ"), [
    ("mx, my = 196, 224", f"mx, my = {L}, {R5}"),
    ('title(mx, my, "МАТЕРИАЛЫ И КОНСТРУКЦИИ", "экспликация к разрезу 1–1", 90)',
     'title(mx, my, "МАТЕРИАЛЫ", "экспликация к разрезу А–А", 90)'),
    ("x = mx + col*108; y = my + 10 + row*12.2", "x = mx + col*112; y = my + 12 + row*12.6"),
])

add('<!--SEC:uzel-->')
# ================================================================== УЗЕЛ 1 · 1:10
nk = 100                                  # 1 м = 100 мм на листе
NX0 = 240
title(NX0, R5, "УЗЕЛ 1", "М 1:10 · опирание ребра", 50)
nv = View(NX0 + 42, R5 + 62, nk)          # (0,0) — верх ростверка по оси ребра
# грунт / покрытие по сторонам
nv.rect(-0.38, -0.06, -0.25, 0.0, fill="#cbc4ba", stroke=INK, stroke_width=VIS)
nv.rect(0.25, -0.06, 0.38, 0.0, fill="#cbc4ba", stroke=INK, stroke_width=VIS)
nv.rect(-0.38, -0.10, -0.25, -0.06, fill="#d8d2c8", stroke=INK, stroke_width=THIN)
nv.rect(0.25, -0.10, 0.38, -0.06, fill="#d8d2c8", stroke=INK, stroke_width=THIN)
# ростверк
nv.path([(-0.25, 0), (0.25, 0), (0.25, -0.12), (0.22, -0.135), (0.25, -0.15), (-0.25, -0.15), (-0.22, -0.135), (-0.25, -0.12)],
        fill=CONC, stroke=INK, stroke_width=CUT)
nv.line(-0.30, -0.135, 0.30, -0.135, stroke=INK, stroke_width=THIN)          # линия обрыва
# анкеры M16
for u in (-0.11, 0.11):
    nv.rect(u - 0.008, -0.13, u + 0.008, 0.045, fill=STEEL)
    nv.rect(u - 0.016, 0.02, u + 0.016, 0.034, fill=STEEL)
# опорная пластина 300×20 и боковые щёки 10 мм
nv.rect(-0.15, 0.0, 0.15, 0.02, fill=STEEL, stroke=INK, stroke_width=0.2)
for s in (-1, 1):
    nv.rect(s * 0.09, 0.02, s * 0.10, 0.22, fill=STEEL, stroke=INK, stroke_width=0.15)
# клеёное ребро 180 мм (зазор 10 мм снизу)
nv.path([(-0.09, 0.03), (0.09, 0.03), (0.09, 0.30), (0.05, 0.315), (0.09, 0.33), (-0.09, 0.33), (-0.05, 0.315), (-0.09, 0.30)],
        fill="url(#woodcut)", stroke=INK, stroke_width=CUT)
for j in range(1, 4):
    u = -0.09 + j * 0.045
    nv.line(u, 0.03, u, 0.32, stroke="#8a5a2b", stroke_width=0.12)
# болты M12 сквозные
for z in (0.09, 0.17):
    nv.line(-0.125, z, 0.125, z, stroke=STEEL, stroke_width=0.9)
    for s in (-1, 1):
        nv.rect(s * 0.10 + (0 if s > 0 else -0.018), z - 0.012, s * 0.10 + (0.018 if s > 0 else 0), z + 0.012, fill=STEEL)
# выноски
def nlab(u, w, tu, tw, t, anchor="start"):
    a = nv.p(u, w); b = nv.p(tu, tw)
    add(f'<line x1="{f(a[0])}" y1="{f(a[1])}" x2="{f(b[0])}" y2="{f(b[1])}" stroke="{INK}" stroke-width="0.14"/>')
    add(f'<circle cx="{f(a[0])}" cy="{f(a[1])}" r="0.45" fill="{INK}"/>')
    text(b[0] + (1 if anchor == "start" else -1), b[1] + 0.9, t, size=2.4, anchor=anchor, fill="#3d3732")
nlab(0.0, 0.26, 0.42, 0.30, "ребро — клеёная лиственница 180 мм")
nlab(0.095, 0.20, 0.42, 0.235, "щёки — сталь 10 мм, оцинк.")
nlab(0.12, 0.17, 0.42, 0.17, "болты М12, 2 шт.")
nlab(0.0, 0.025, 0.42, 0.105, "зазор 10 мм (проветривание)")
nlab(0.13, 0.01, 0.42, 0.04, "опорная пластина 300×20")
nlab(0.11, -0.05, 0.42, -0.03, "анкеры М16 в бетон")
nlab(0.20, -0.10, 0.42, -0.10, "ростверк — бетон В25")
nlab(-0.32, -0.03, -0.42, 0.05, "плитка 60 мм", anchor="end")
# размеры узла
yb_ = nv.p(0, -0.15)[1]
dim_h(nv.p(-0.09, 0)[0], nv.p(0.09, 0)[0], nv.p(0, 0.37)[1], "180", ext_from=nv.p(0, 0.33)[1], size=2.2)
dim_h(nv.p(-0.15, 0)[0], nv.p(0.15, 0)[0], yb_ + 5, "300", ext_from=nv.p(0, 0.0)[1] + 1, size=2.2)
dim_h(nv.p(-0.25, 0)[0], nv.p(0.25, 0)[0], yb_ + 10, "500", ext_from=yb_ + 1, size=2.2)
dim_v(nv.p(0, 0.02)[1], nv.p(0, 0.22)[1], nv.p(-0.15, 0)[0], "200", ext_from=nv.p(-0.10, 0)[0], size=2.2)
# маркер узла на разрезе А–А (у основания задней стойки)
ax, ay = xv.p(1.70, 0.05)
add(f'<circle cx="{f(ax)}" cy="{f(ay)}" r="5.5" fill="none" stroke="{INK}" stroke-width="0.25" stroke-dasharray="1.2 0.8"/>')
add(f'<line x1="{f(ax-3.9)}" y1="{f(ay+3.9)}" x2="{f(ax-7)}" y2="{f(ay+10.5)}" stroke="{INK}" stroke-width="0.15"/>')
add(f'<circle cx="{f(ax-8)}" cy="{f(ay+12.6)}" r="2.3" fill="{PAPER}" stroke="{INK}" stroke-width="0.25"/>')
text(ax - 8, ay + 13.5, "1", size=2.6, anchor="middle", weight=600)

add('<!--SEC:tep-->')
# ================================================================== ЛИНЕЙКИ, ТЭП, ШТАМП
def scalebar(x, y, k_, meters, step, label):
    n = int(round(meters / step))
    for i in range(n):
        add(f'<rect x="{f(x+i*step*k_)}" y="{f(y)}" width="{f(step*k_)}" height="1.5" fill="{INK if i % 2 == 0 else PAPER}" stroke="{INK}" stroke-width="0.15"/>')
    for i in range(n + 1):
        text(x + i * step * k_, y + 4.6, f"{i*step:g}", size=2.2, anchor="middle")
    text(x + meters * k_ + 2.5, y + 1.6, "м", size=2.3)
    text(x, y - 1.8, label, size=2.5, fill="#6b5f54")
SX = 395
scalebar(SX, R5 + 6, 5, 20, 5, "М 1:200")
scalebar(SX, R5 + 18, 20, 4, 1, "М 1:50")
scalebar(SX, R5 + 30, 100, 0.5, 0.1, "М 1:10")
tep = [("Длина павильона", "6,00 м"), ("Глубина (по кровле)", "2,14 м"), ("Высота в верхней точке", "3,25 м"),
       ("Площадь под навесом", "12,8 м²"), ("Посадочных мест", "6"), ("Шаг рёбер-рам", "1,35 м")]
text(SX, R5 + 44, "ТЕХНИКО-ЭКОНОМИЧЕСКИЕ ПОКАЗАТЕЛИ", size=2.8, family="DejaVu Serif", letter_spacing="0.12")
for i, (a, b) in enumerate(tep):
    yy = R5 + 49.5 + i * 3.9
    text(SX, yy, a, size=2.5, fill="#4a423b"); text(R, yy, b, size=2.5, anchor="end", weight=600)
    add(f'<line x1="{SX}" y1="{f(yy+1)}" x2="{R}" y2="{f(yy+1)}" stroke="#d2c9bd" stroke-width="0.12"/>')
# штамп
sy = H - 10 - 14
add(f'<rect x="{R-122}" y="{sy}" width="122" height="14" fill="{PAPER}" stroke="{INK}" stroke-width="0.4"/>')
add(f'<line x1="{R-122}" y1="{sy+7}" x2="{R}" y2="{sy+7}" stroke="{INK}" stroke-width="0.15"/><line x1="{R-42}" y1="{sy}" x2="{R-42}" y2="{sy+14}" stroke="{INK}" stroke-width="0.15"/>')
text(R - 120, sy + 5, "Павильон «Волна» · биоорганика", size=2.6)
text(R - 120, sy + 12, "Выполнил(а):", size=2.4, fill="#6b5f54")
text(R - 40, sy + 5, "Планшет 550×750", size=2.4)
text(R - 40, sy + 12, "М 1:200, 1:50, 1:10", size=2.3)

add('</svg>')
open("planshet_55x75.svg", "w", encoding="utf-8").write("\n".join(OUT))
print("ok")
