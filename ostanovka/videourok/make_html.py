# Собирает urok.html — пошаговое «черчение» планшета для видеоурока.
import re, json, sys, base64
svg = open(sys.argv[1], encoding="utf-8").read()
color_png = sys.argv[2]
out = sys.argv[3]

open_tag = svg[:svg.index(">", svg.index("<svg")) + 1]
body = svg[len(open_tag):svg.rindex("</svg>")]
parts = re.split(r"<!--SEC:([a-z0-9]+)-->", body)
head = parts[0]
defs_end = head.index("</defs>") + len("</defs>")
defs, headrest = head[:defs_end], head[defs_end:]
# headrest: фон + рамка
bg, frame = headrest.strip().split("\n", 1) if "\n" in headrest.strip() else (headrest, "")
groups = [f'<g data-sec="frame">{frame}</g>']
for i in range(1, len(parts), 2):
    groups.append(f'<g data-sec="{parts[i]}">{parts[i+1]}</g>')
color_b64 = base64.b64encode(open(color_png, "rb").read()).decode()

sheet = (f'<svg id="sheet" class="la" xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
         f'viewBox="0 0 550 750" preserveAspectRatio="xMidYMid meet" width="1180" height="1010">'
         f'{defs}<rect x="-2000" y="-2000" width="5000" height="5000" fill="#3a3f44"/>'
         f'<rect x="0" y="0" width="550" height="750" fill="#fdfcf9" class="paper"/>'
         f'{"".join(groups)}<g id="ov"></g>'
         f'<image id="color" x="0" y="0" width="550" height="750" opacity="0" xlink:href="data:image/png;base64,{color_b64}"/></svg>')

html = open(sys.argv[4], encoding="utf-8").read().replace("%%SHEET%%", sheet)
open(out, "w", encoding="utf-8").write(html)
print("ok", len(html) // 1024, "KB")
