"""
Génère des diapositives "visuelles" (icônes + mots-clés) pour la soutenance PFE.
Objectif : remplacer les diapos très textuelles par des images sur lesquelles
le présentateur parle. Thème sombre "tech / IA" assorti au deck existant.

Usage :
    python scripts/generate_slides.py

Sortie : docs/figures/slides/*.png  (format 16:9, prêt pour Canva / PowerPoint)
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Circle, Polygon, Wedge, Arc, Rectangle

OUT = Path(__file__).resolve().parents[1] / "docs" / "figures" / "slides"
OUT.mkdir(parents=True, exist_ok=True)

W, H = 16.0, 9.0  # canvas 16:9

C = {
    "navy0": "#050b22",
    "navy1": "#0a1a44",
    "blue": "#1e63d6",
    "cyan": "#38bdf8",
    "cyan_l": "#7dd3fc",
    "violet": "#8b5cf6",
    "white": "#f1f5ff",
    "muted": "#9db4e6",
    "red": "#f87171",
    "amber": "#fbbf24",
    "green": "#34d399",
    "card": "#0e2456",
    "cardline": "#2a4a92",
}


# ---------------------------------------------------------------- background
def background(ax, glow_xy=(12.5, 6.6), glow_c=C["cyan"]):
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")

    # dégradé vertical navy
    res = 400
    top = np.array([5, 11, 34]) / 255
    bot = np.array([11, 30, 78]) / 255
    grad = np.zeros((res, res, 3))
    for i in range(res):
        t = i / (res - 1)
        grad[i, :, :] = top * (1 - t) + bot * t
    ax.imshow(grad, extent=[0, W, 0, H], aspect="auto", origin="upper", zorder=0)

    # halo lumineux
    gx, gy = glow_xy
    yy, xx = np.mgrid[0:res, 0:res]
    px = xx / (res - 1) * W
    py = (1 - yy / (res - 1)) * H
    d = np.sqrt((px - gx) ** 2 + (py - gy) ** 2)
    alpha = np.clip(1 - d / 7.0, 0, 1) ** 2 * 0.45
    from matplotlib.colors import to_rgb
    rgb = np.array(to_rgb(glow_c))
    halo = np.zeros((res, res, 4))
    halo[..., :3] = rgb
    halo[..., 3] = alpha
    ax.imshow(halo, extent=[0, W, 0, H], aspect="auto", origin="upper", zorder=1)

    # étoiles
    rng = np.random.default_rng(7)
    sx = rng.uniform(0, W, 130)
    sy = rng.uniform(0, H, 130)
    ss = rng.uniform(1, 9, 130)
    ax.scatter(sx, sy, s=ss, c="white", alpha=0.5, zorder=2, edgecolors="none")

    # constellation (haut-droite)
    pts = np.array([[11.2, 8.2], [12.1, 7.4], [13.0, 8.0], [13.8, 7.1],
                    [12.6, 6.6], [11.6, 6.9], [14.4, 7.8]])
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            if np.linalg.norm(pts[i] - pts[j]) < 1.5:
                ax.plot(*zip(pts[i], pts[j]), color=C["cyan_l"], lw=0.7, alpha=0.4, zorder=2)
    ax.scatter(pts[:, 0], pts[:, 1], s=22, color=C["cyan_l"], alpha=0.8, zorder=3, edgecolors="none")


# ---------------------------------------------------------------- icônes
def _circle_bg(ax, cx, cy, r, color):
    ax.add_patch(Circle((cx, cy), r * 1.35, facecolor=color, alpha=0.16, edgecolor="none", zorder=5))
    ax.add_patch(Circle((cx, cy), r * 1.05, facecolor="none", edgecolor=color, lw=2.2, zorder=6))


def icon_cloud(ax, cx, cy, r, color):
    _circle_bg(ax, cx, cy, r, color)
    s = r * 0.5
    for dx, dy, rr in [(-0.45, -0.05, 0.42), (0.05, 0.18, 0.5), (0.5, -0.05, 0.4)]:
        ax.add_patch(Circle((cx + dx * s * 2, cy + dy * s * 2), rr * s * 2, facecolor=color, edgecolor="none", zorder=7))
    ax.add_patch(Rectangle((cx - 0.9 * s, cy - 0.5 * s), 1.8 * s, 0.6 * s, facecolor=color, edgecolor="none", zorder=7))
    # flèche download (dépendance)
    ax.plot([cx, cx], [cy + 0.1 * s, cy - 0.9 * s], color=C["navy1"], lw=2.4, zorder=8)
    ax.add_patch(Polygon([[cx - 0.28 * s, cy - 0.6 * s], [cx + 0.28 * s, cy - 0.6 * s], [cx, cy - 1.0 * s]],
                         closed=True, facecolor=C["navy1"], edgecolor="none", zorder=8))


def icon_broken_link(ax, cx, cy, r, color):
    _circle_bg(ax, cx, cy, r, color)
    s = r
    ax.add_patch(Arc((cx - 0.32 * s, cy), 0.7 * s, 0.45 * s, angle=0, theta1=90, theta2=270, edgecolor=color, lw=4, zorder=7))
    ax.add_patch(Arc((cx + 0.32 * s, cy), 0.7 * s, 0.45 * s, angle=0, theta1=-90, theta2=90, edgecolor=color, lw=4, zorder=7))
    for dx in (-0.05, 0.05):
        ax.plot([cx + dx * s, cx + dx * s * 3], [cy + 0.28 * s, cy + 0.5 * s], color=color, lw=3, zorder=7)
        ax.plot([cx + dx * s, cx + dx * s * 3], [cy - 0.28 * s, cy - 0.5 * s], color=color, lw=3, zorder=7)


def icon_shield_alert(ax, cx, cy, r, color):
    _circle_bg(ax, cx, cy, r, color)
    s = r
    pts = [[cx, cy + 1.0 * s], [cx + 0.75 * s, cy + 0.6 * s], [cx + 0.75 * s, cy - 0.3 * s],
           [cx, cy - 1.0 * s], [cx - 0.75 * s, cy - 0.3 * s], [cx - 0.75 * s, cy + 0.6 * s]]
    ax.add_patch(Polygon(pts, closed=True, facecolor=color, alpha=0.9, edgecolor="none", zorder=7))
    ax.plot([cx, cx], [cy + 0.45 * s, cy - 0.15 * s], color=C["navy1"], lw=3.5, zorder=8)
    ax.add_patch(Circle((cx, cy - 0.45 * s), 0.09 * s, facecolor=C["navy1"], edgecolor="none", zorder=8))


def icon_gear(ax, cx, cy, r, color):
    _circle_bg(ax, cx, cy, r, color)
    s = r * 0.9
    for k in range(8):
        a = k * np.pi / 4
        ax.add_patch(Rectangle((cx - 0.12 * s, cy + 0.55 * s), 0.24 * s, 0.35 * s,
                               angle=np.degrees(a), rotation_point=(cx, cy),
                               facecolor=color, edgecolor="none", zorder=7))
    ax.add_patch(Circle((cx, cy), 0.62 * s, facecolor=color, edgecolor="none", zorder=8))
    ax.add_patch(Circle((cx, cy), 0.26 * s, facecolor=C["navy1"], edgecolor="none", zorder=9))


def icon_memory(ax, cx, cy, r, color):
    _circle_bg(ax, cx, cy, r, color)
    s = r
    w, h = 1.2 * s, 0.35 * s
    for i, dy in enumerate((0.55, 0.0, -0.55)):
        ax.add_patch(FancyBboxPatch((cx - w / 2, cy + dy * s - h / 2), w, h,
                                    boxstyle="round,pad=0.0,rounding_size=0.08",
                                    facecolor=color if i != 1 else "none",
                                    edgecolor=color, lw=2.4, alpha=0.9, zorder=7))
    # ellipse top (cylindre / DB)
    ax.add_patch(Arc((cx, cy + 0.72 * s), w, 0.28 * s, edgecolor=color, lw=2.4, zorder=8))


def icon_bolt(ax, cx, cy, r, color):
    _circle_bg(ax, cx, cy, r, color)
    s = r
    pts = [[cx + 0.15 * s, cy + 0.95 * s], [cx - 0.45 * s, cy + 0.05 * s], [cx + 0.02 * s, cy + 0.05 * s],
           [cx - 0.15 * s, cy - 0.95 * s], [cx + 0.5 * s, cy + 0.1 * s], [cx + 0.02 * s, cy + 0.1 * s]]
    ax.add_patch(Polygon(pts, closed=True, facecolor=color, edgecolor="none", zorder=7))


def icon_brain(ax, cx, cy, r, color):
    _circle_bg(ax, cx, cy, r, color)
    s = r
    ax.add_patch(Circle((cx - 0.2 * s, cy), 0.55 * s, facecolor=color, edgecolor="none", zorder=7))
    ax.add_patch(Circle((cx + 0.25 * s, cy + 0.05 * s), 0.45 * s, facecolor=color, edgecolor="none", zorder=7))
    ax.plot([cx - 0.45 * s, cx + 0.45 * s], [cy + 0.15 * s, cy + 0.15 * s], color=C["navy1"], lw=2, zorder=8)
    ax.plot([cx - 0.35 * s, cx + 0.35 * s], [cy - 0.15 * s, cy - 0.15 * s], color=C["navy1"], lw=2, zorder=8)


# ---------------------------------------------------------------- carte
def card(ax, x, y, w, h, accent, icon_fn, title, sub=""):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.22",
                                facecolor=C["card"], edgecolor=accent, lw=2.2, alpha=0.92, zorder=4))
    icon_fn(ax, x + w / 2, y + h - 1.05, 0.6, accent)
    ax.text(x + w / 2, y + h - 2.35, title, ha="center", va="center", color=C["white"],
            fontsize=17, fontweight="bold", zorder=8, wrap=True)
    if sub:
        ax.text(x + w / 2, y + 0.65, sub, ha="center", va="center", color=C["muted"],
                fontsize=11.5, zorder=8)


def header(ax, kicker, title, kicker_color):
    ax.text(1.1, 8.25, kicker.upper(), color=kicker_color, fontsize=15, fontweight="bold",
            zorder=8)
    ax.plot([1.15, 2.9], [8.02, 8.02], color=kicker_color, lw=3, zorder=8)
    ax.text(1.1, 7.35, title, color=C["white"], fontsize=30, fontweight="bold", zorder=8)


def footer(ax, num):
    ax.text(15.2, 0.5, str(num), color=C["muted"], fontsize=15, ha="right", zorder=8)


# ---------------------------------------------------------------- slides
def slide_defis():
    fig, ax = plt.subplots(figsize=(W, H), dpi=170)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    background(ax, glow_xy=(13.5, 7.0), glow_c=C["blue"])
    header(ax, "Le problème", "Des agents puissants… mais à risques", C["cyan"])
    ax.text(1.1, 6.35, "Derrière l'enthousiasme des agents IA autonomes se cachent\nde sérieux défis :",
            color=C["muted"], fontsize=14.5, va="top", zorder=8)

    cw, ch, gap = 4.2, 3.9, 0.55
    x0 = (W - (3 * cw + 2 * gap)) / 2
    y0 = 0.9
    card(ax, x0, y0, cw, ch, C["red"], icon_cloud, "Dépendance\nau cloud", "Données hébergées chez des tiers")
    card(ax, x0 + (cw + gap), y0, cw, ch, C["amber"], icon_broken_link, "Manque\nd'autonomie réelle", "Toujours besoin d'internet & d'API")
    card(ax, x0 + 2 * (cw + gap), y0, cw, ch, C["violet"], icon_shield_alert, "Sécurité &\npersonnalisation", "Peu de contrôle, peu adaptable")
    footer(ax, 5)
    out = OUT / "slide-defis.png"
    fig.savefig(out, facecolor=C["navy0"], bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    print(f"OK: {out}")


def slide_solution():
    fig, ax = plt.subplots(figsize=(W, H), dpi=170)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    background(ax, glow_xy=(2.6, 7.2), glow_c=C["cyan"])
    header(ax, "La solution", "Un agent IA autonome, ouvert et sécurisé", C["green"])

    # tags attributs
    tags = [("Open-source", C["green"]), ("Auto-hébergé (local / serveur)", C["cyan"]), ("Sécurisé", C["violet"])]
    tx = 1.1
    for label, col in tags:
        w = 0.42 + len(label) * 0.16
        ax.add_patch(FancyBboxPatch((tx, 6.15), w, 0.6, boxstyle="round,pad=0.02,rounding_size=0.3",
                                    facecolor=col, alpha=0.18, edgecolor=col, lw=1.8, zorder=6))
        ax.text(tx + w / 2, 6.45, label, ha="center", va="center", color=C["white"],
                fontsize=12.5, fontweight="bold", zorder=8)
        tx += w + 0.4

    ax.text(1.1, 5.5, "3 fonctionnalités clés qui le distinguent des assistants classiques :",
            color=C["muted"], fontsize=14.5, va="top", zorder=8)

    cw, ch, gap = 4.2, 3.9, 0.55
    x0 = (W - (3 * cw + 2 * gap)) / 2
    y0 = 0.9
    card(ax, x0, y0, cw, ch, C["cyan"], icon_gear, "Autonomie\nréelle", "Décide et agit sans supervision")
    card(ax, x0 + (cw + gap), y0, cw, ch, C["violet"], icon_memory, "Mémoire\npersistante", "Se souvient du contexte dans le temps")
    card(ax, x0 + 2 * (cw + gap), y0, cw, ch, C["green"], icon_bolt, "Automatisation\navancée", "Enchaîne les tâches de bout en bout")
    footer(ax, 7)
    out = OUT / "slide-solution.png"
    fig.savefig(out, facecolor=C["navy0"], bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    print(f"OK: {out}")


def slide_quotidien():
    fig, ax = plt.subplots(figsize=(W, H), dpi=170)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    background(ax, glow_xy=(2.4, 3.0), glow_c=C["cyan"])
    header(ax, "Contexte", "Les assistants IA sont deja dans notre quotidien", C["cyan"])
    ax.text(1.1, 6.38, "Ils apportent une vraie valeur, mais restent souvent passifs :", color=C["muted"],
            fontsize=14.5, va="top", zorder=8)

    cw, ch, gap = 4.2, 3.9, 0.55
    x0 = (W - (3 * cw + 2 * gap)) / 2
    y0 = 1.0
    card(ax, x0, y0, cw, ch, C["cyan"], icon_brain, "Repondre\naux questions", "Aide rapide et conversationnelle")
    card(ax, x0 + (cw + gap), y0, cw, ch, C["green"], icon_memory, "Rediger des\nemails", "Gain de temps operationnel")
    card(ax, x0 + 2 * (cw + gap), y0, cw, ch, C["amber"], icon_bolt, "Generer des\nidees", "Support creatif et brouillons")

    ax.text(8.0, 0.62, "Limite actuelle : peu d'autonomie metier", color=C["white"],
            fontsize=13.5, fontweight="bold", ha="center", zorder=8)
    footer(ax, 3)
    out = OUT / "slide-quotidien.png"
    fig.savefig(out, facecolor=C["navy0"], bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    print(f"OK: {out}")


def slide_benchmark():
    fig, ax = plt.subplots(figsize=(W, H), dpi=170)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    background(ax, glow_xy=(13.6, 6.8), glow_c=C["blue"])
    header(ax, "Etat de l'art", "Copilot, Gemini, ChatGPT : forts mais incomplets", C["violet"])

    def tool_card(x, y, w, h, accent, name, pluses, minus):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.22",
                                    facecolor=C["card"], edgecolor=accent, lw=2.2, alpha=0.92, zorder=4))
        ax.text(x + 0.35, y + h - 0.6, name, color=C["white"], fontsize=18, fontweight="bold", zorder=8)
        py = y + h - 1.2
        for t in pluses:
            ax.text(x + 0.38, py, "✓  " + t, color=C["green"], fontsize=11.5, fontweight="bold", zorder=8)
            py -= 0.46
        ax.plot([x + 0.32, x + w - 0.32], [py + 0.14, py + 0.14], color=accent, lw=1.2, alpha=0.8, zorder=8)
        py -= 0.15
        for t in minus:
            ax.text(x + 0.38, py, "✕  " + t, color=C["red"], fontsize=11.5, fontweight="bold", zorder=8)
            py -= 0.46

    cw, ch, gap = 4.9, 5.0, 0.45
    x0 = (W - (3 * cw + 2 * gap)) / 2
    y0 = 1.25
    tool_card(
        x0, y0, cw, ch, C["cyan"], "Microsoft Copilot",
        ["Outlook/Teams bien integre"], ["Personnalisation limitee", "Pas d'autonomie complete"],
    )
    tool_card(
        x0 + (cw + gap), y0, cw, ch, C["amber"], "Google Gemini",
        ["Bon pour emails/documents"], ["Orchestration multi-services faible", "Logique entreprise limitee"],
    )
    tool_card(
        x0 + 2 * (cw + gap), y0, cw, ch, C["violet"], "ChatGPT",
        ["Excellent moteur LLM"], ["Connexion native SI insuffisante", "Pas agent autonome entreprise"],
    )

    ax.text(8.0, 0.62, "Opportunite : un agent autonome, connecte au metier, et auto-heberge",
            color=C["white"], fontsize=13.2, fontweight="bold", ha="center", zorder=8)
    footer(ax, 11)
    out = OUT / "slide-benchmark.png"
    fig.savefig(out, facecolor=C["navy0"], bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    print(f"OK: {out}")


def _num_badge(ax, x, y, n, color):
    ax.add_patch(Circle((x, y), 0.22, facecolor=color, edgecolor="white", lw=1.5, zorder=9))
    ax.text(x, y, str(n), ha="center", va="center", color="white", fontsize=11, fontweight="bold", zorder=10)


def slide_methodologie_cadre():
    """Diapo 1/2 : pourquoi Scrum, cycle, principes, rôles — aérée et lisible."""
    fig, ax = plt.subplots(figsize=(W, H), dpi=170)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    background(ax, glow_xy=(13.2, 7.0), glow_c=C["cyan"])
    header(ax, "Méthodologie", "Scrum — cadre itératif et incrémental", C["cyan"])
    ax.text(
        1.1, 6.45,
        "Choisi pour livrer un agent IA robuste, sécurisé et évolutif, étape par étape.",
        color=C["muted"], fontsize=13.5, va="top", zorder=8,
    )

    # --- Cycle de sprint (gauche) ---
    ax.add_patch(FancyBboxPatch(
        (0.7, 0.85), 7.2, 5.2, boxstyle="round,pad=0.02,rounding_size=0.22",
        facecolor=C["card"], edgecolor=C["cyan"], lw=2.0, alpha=0.92, zorder=4,
    ))
    ax.text(4.3, 5.7, "CYCLE D'UN SPRINT (2 semaines)", ha="center", color=C["cyan"],
            fontsize=14, fontweight="bold", zorder=8)

    steps = [
        (1, "Planification", "Objectifs + tâches du sprint"),
        (2, "Développement", "Code, intégrations, features"),
        (3, "Test & validation", "Contrôles, qualité, sécurité"),
        (4, "Revue du sprint", "Démo & feedback métier"),
        (5, "Rétrospective", "Amélioration du process"),
    ]
    colors_s = [C["cyan"], C["green"], C["amber"], C["violet"], C["blue"]]
    for i, ((n, title, sub), col) in enumerate(zip(steps, colors_s)):
        y = 4.85 - i * 0.72
        _num_badge(ax, 1.3, y, n, col)
        ax.text(1.75, y + 0.12, title, color=C["white"], fontsize=13.5, fontweight="bold",
                va="center", zorder=8)
        ax.text(1.75, y - 0.22, sub, color=C["muted"], fontsize=11, va="center", zorder=8)
        if i < len(steps) - 1:
            ax.annotate("", xy=(1.3, y - 0.45), xytext=(1.3, y - 0.18),
                        arrowprops=dict(arrowstyle="->", color=col, lw=1.4), zorder=7)

    ax.add_patch(FancyBboxPatch(
        (5.15, 1.15), 2.4, 1.15, boxstyle="round,pad=0.02,rounding_size=0.15",
        facecolor=C["navy1"], edgecolor=C["amber"], lw=1.8, zorder=6,
    ))
    ax.text(6.35, 1.85, "Daily Scrum", ha="center", color=C["amber"],
            fontsize=12, fontweight="bold", zorder=8)
    ax.text(6.35, 1.4, "Point quotidien\n(15 min)", ha="center", color=C["muted"],
            fontsize=10, zorder=8)

    # --- Principes (haut droite) ---
    ax.add_patch(FancyBboxPatch(
        (8.2, 3.55), 7.1, 2.5, boxstyle="round,pad=0.02,rounding_size=0.22",
        facecolor=C["card"], edgecolor=C["violet"], lw=2.0, alpha=0.92, zorder=4,
    ))
    ax.text(8.5, 5.65, "PRINCIPES CLÉS", color=C["violet"], fontsize=13, fontweight="bold", zorder=8)
    principes = [
        ("Transparence", "Vision claire du progrès"),
        ("Inspection", "Vérification régulière"),
        ("Adaptation", "Ajustement continu"),
        ("Livraison incrémentale", "Valeur à chaque sprint"),
    ]
    for i, (t, s) in enumerate(principes):
        col = i % 2
        row = i // 2
        x = 8.55 + col * 3.4
        y = 4.85 - row * 0.85
        ax.text(x, y, "▸  " + t, color=C["white"], fontsize=12.5, fontweight="bold", zorder=8)
        ax.text(x + 0.35, y - 0.32, s, color=C["muted"], fontsize=11, zorder=8)

    # --- Rôles (bas droite) ---
    ax.add_patch(FancyBboxPatch(
        (8.2, 0.85), 7.1, 2.5, boxstyle="round,pad=0.02,rounding_size=0.22",
        facecolor=C["card"], edgecolor=C["green"], lw=2.0, alpha=0.92, zorder=4,
    ))
    ax.text(8.5, 2.95, "ORGANISATION DE L'ÉQUIPE", color=C["green"], fontsize=13, fontweight="bold", zorder=8)
    roles = [
        ("Product Owner", "Vision produit & priorités métier"),
        ("Scrum Master", "Facilitation & suppression des blocages"),
        ("Équipe de développement", "Conception, code, tests, livraison"),
    ]
    for i, (t, s) in enumerate(roles):
        y = 2.4 - i * 0.55
        ax.text(8.55, y, "●  " + t, color=C["white"], fontsize=12.5, fontweight="bold", zorder=8)
        ax.text(11.7, y, s, color=C["muted"], fontsize=11, zorder=8)

    footer(ax, "9a")
    out = OUT / "slide-methodologie-cadre.png"
    fig.savefig(out, facecolor=C["navy0"], bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    print(f"OK: {out}")


def slide_methodologie_sprints():
    """Diapo 2/2 : backlog + 8 sprints détaillés + bénéfices."""
    fig, ax = plt.subplots(figsize=(W, H), dpi=170)
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    background(ax, glow_xy=(2.5, 7.2), glow_c=C["violet"])
    header(ax, "Méthodologie — suite", "Nos 8 sprints & bénéfices concrets", C["violet"])

    # Flux backlog
    ax.text(1.1, 6.55, "Flux de travail", color=C["cyan"], fontsize=12, fontweight="bold", zorder=8)
    flow = [
        ("Product Backlog", "Fonctionnalités\npriorisées"),
        ("Sprint Backlog", "Tâches du\nsprint courant"),
        ("Incrément", "Feature livrée\n& testée"),
    ]
    for i, (t, s) in enumerate(flow):
        x = 1.1 + i * 4.0
        ax.add_patch(FancyBboxPatch(
            (x, 5.35), 3.4, 1.05, boxstyle="round,pad=0.02,rounding_size=0.15",
            facecolor=C["card"], edgecolor=C["cyan"], lw=1.8, zorder=4,
        ))
        ax.text(x + 1.7, 6.05, t, ha="center", color=C["white"], fontsize=12.5, fontweight="bold", zorder=8)
        ax.text(x + 1.7, 5.6, s, ha="center", color=C["muted"], fontsize=10, zorder=8)
        if i < 2:
            ax.annotate("", xy=(x + 3.55, 5.85), xytext=(x + 3.4, 5.85),
                        arrowprops=dict(arrowstyle="->", color=C["cyan"], lw=2), zorder=7)

    # 8 sprints — grille 2x4
    ax.text(1.1, 4.95, "Roadmap des sprints (application au projet PFE Agent)", color=C["amber"],
            fontsize=12, fontweight="bold", zorder=8)
    sprints = [
        (1, "Architecture & installation", "Socle technique, repo, env"),
        (2, "Gmail & polling", "Lecture mails, file d'attente"),
        (3, "Worker & orchestration", "Jobs asynchrones, process_job"),
        (4, "Azure OpenAI", "LLM, génération de réponses"),
        (5, "Sécurité & Content Safety", "Phishing, policy, contrôles"),
        (6, "Dashboard & interface", "UI React admin / employé"),
        (7, "Monitoring, audit & traces", "Observabilité, métriques"),
        (8, "Meetings automatiques", "Calendar / Meet, automatisation"),
    ]
    cols_s = [C["cyan"], C["green"], C["amber"], C["violet"], C["blue"], C["cyan"], C["green"], C["amber"]]
    for i, ((n, title, detail), col) in enumerate(zip(sprints, cols_s)):
        col_i = i % 4
        row_i = i // 4
        x = 1.1 + col_i * 3.65
        y = 3.55 - row_i * 1.45
        ax.add_patch(FancyBboxPatch(
            (x, y), 3.4, 1.25, boxstyle="round,pad=0.02,rounding_size=0.15",
            facecolor=C["card"], edgecolor=col, lw=1.8, alpha=0.95, zorder=4,
        ))
        _num_badge(ax, x + 0.35, y + 0.85, n, col)
        ax.text(x + 0.75, y + 0.85, "Sprint " + str(n), color=col, fontsize=11, fontweight="bold",
                va="center", zorder=8)
        ax.text(x + 0.25, y + 0.45, title, color=C["white"], fontsize=11.5, fontweight="bold", zorder=8)
        ax.text(x + 0.25, y + 0.18, detail, color=C["muted"], fontsize=10, zorder=8)

    # Bénéfices
    ax.add_patch(FancyBboxPatch(
        (1.1, 0.35), 13.8, 0.7, boxstyle="round,pad=0.02,rounding_size=0.12",
        facecolor=C["card"], edgecolor=C["green"], lw=1.8, zorder=4,
    ))
    ax.text(1.35, 0.7, "Bénéfices :", color=C["green"], fontsize=11.5, fontweight="bold", va="center", zorder=8)
    ax.text(
        3.2, 0.7,
        "Flexibilité aux besoins  ·  Livraison rapide de valeur  ·  Qualité & sécurité continues  ·  Visibilité du progrès",
        color=C["white"], fontsize=11.5, va="center", zorder=8,
    )

    footer(ax, "9b")
    out = OUT / "slide-methodologie-sprints.png"
    fig.savefig(out, facecolor=C["navy0"], bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    print(f"OK: {out}")


if __name__ == "__main__":
    slide_quotidien()
    slide_defis()
    slide_solution()
    slide_benchmark()
    slide_methodologie_cadre()
    slide_methodologie_sprints()
