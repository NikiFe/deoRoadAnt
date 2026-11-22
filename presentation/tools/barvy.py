"""Zkouška barevných stupnic mapy pro lidi s poruchou barvocitu.

Každou barvu převede simulací protanopie, deuteranopie a tritanopie (Machado, Oliveira, Fernandes 2009,
plná porucha) a změří, jak daleko od sebe zůstanou sousední třídy stupnice (rozdíl dE v prostoru CIE Lab,
nad 10 jsou dvě barvy na mapě bezpečně rozlišitelné). Barvy jsou z web/src/theme.ts.

    python3 presentation/tools/barvy.py
"""
import math

MATICE = {
    "normální zrak": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    "protanopie": [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
    "deuteranopie": [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]],
    "tritanopie": [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.303900]],
}
STUPNICE = {
    "vnímání ulice (5 tříd)": ["#1D5FA6", "#5E9ED3", "#A3A097", "#E7834F", "#B2182B"],
    "vnímání ulice, tmavý vzhled": ["#4C9BE8", "#9CCBEA", "#7D858F", "#F2A07B", "#F0544C"],
    "dopad scénáře (víc aut, méně aut)": ["#D9480F", "#1971C2"],
    "provoz v čase (5 tříd)": ["#CFC5E6", "#B09BDD", "#8D6BCF", "#5F33AE", "#370E73"],
}


def linearni(hex_):
    c = [int(hex_.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c]


def lab(rgb):
    r, g, b = [min(1, max(0, v)) for v in rgb]
    x = 0.4124 * r + 0.3576 * g + 0.1805 * b
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = 0.0193 * r + 0.1192 * g + 0.9505 * b
    f = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116  # noqa: E731
    fx, fy, fz = f(x / 0.95047), f(y), f(z / 1.08883)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


for nazev, barvy in STUPNICE.items():
    print(nazev)
    for zrak, m in MATICE.items():
        body = [lab([sum(m[i][j] * c[j] for j in range(3)) for i in range(3)]) for c in map(linearni, barvy)]
        sousede = [math.dist(body[i], body[i + 1]) for i in range(len(body) - 1)]
        print(f"  {zrak:14s} nejmenší rozdíl sousedních tříd dE {min(sousede):5.1f}, krajní třídy dE {math.dist(body[0], body[-1]):5.1f}, "
              f"světlost L* {[round(p[0]) for p in body]}")
