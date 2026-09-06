"""
Diagrammes d'architecture style présentation PFE (2 panneaux côte à côte).
Version lisible : espacement large, polices agrandies, sans chevauchement.
Usage: python scripts/generate_architecture_diagrams.py
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Circle
from matplotlib.lines import Line2D

OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "figures"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Palette alignée sur la photo de référence
COL = {
    "bg": "#f5f7fa",
    "title": "#1a365d",
    "border": "#4a5568",
    "blue": "#dbeafe",
    "blue_d": "#3b82f6",
    "green": "#d1fae5",
    "green_d": "#10b981",
    "orange": "#ffedd5",
    "orange_d": "#f97316",
    "purple": "#ede9fe",
    "purple_d": "#8b5cf6",
    "azure": "#e0f2fe",
    "azure_d": "#0284c7",
    "grey": "#f1f5f9",
    "grey_d": "#64748b",
    "text": "#1e293b",
    "muted": "#64748b",
    "white": "#ffffff",
}


def rbox(ax, x, y, w, h, fc, ec=None, lw=1.5, radius=0.08, alpha=1.0, zorder=1, linestyle="-"):
    ec = ec or COL["border"]
    p = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0.012,rounding_size={radius}",
        facecolor=fc, edgecolor=ec, linewidth=lw, alpha=alpha, zorder=zorder,
        linestyle=linestyle,
    )
    ax.add_patch(p)
    return p


def arrow(ax, x1, y1, x2, y2, color="#334155", lw=1.6, ls="-"):
    a = FancyArrowPatch(
        (x1, y1), (x2, y2),
        arrowstyle="-|>", mutation_scale=13, linewidth=lw, color=color,
        linestyle=ls, zorder=5,
    )
    ax.add_patch(a)


def badge(ax, x, y, text, bg, size=9):
    c = Circle((x, y), 0.17, facecolor=bg, edgecolor="white", linewidth=1.5, zorder=8)
    ax.add_patch(c)
    ax.text(x, y, text, ha="center", va="center", fontsize=size, fontweight="bold",
            color="white", zorder=9)


def icon_circle(ax, x, y, label, color, r=0.28, fs=8):
    c = Circle((x, y), r, facecolor=color, edgecolor="white", linewidth=2, zorder=6)
    ax.add_patch(c)
    ax.text(x, y, label, ha="center", va="center", fontsize=fs, fontweight="bold",
            color="white", zorder=7)


def chip(ax, x, y, w, text, ec, fs=6.5):
    rbox(ax, x, y, w, 0.30, COL["white"], ec=ec, lw=1.0, radius=0.05)
    ax.text(x + w / 2, y + 0.15, text, ha="center", va="center", fontsize=fs, color=ec)


# ----------------------------------------------------------------------------
def draw_physical_panel(ax):
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 10)
    ax.axis("off")

    rbox(ax, 0.15, 0.15, 9.7, 9.7, COL["white"], ec="#cbd5e1", lw=2)
    ax.text(5, 9.52, "1. ARCHITECTURE PHYSIQUE", ha="center", fontsize=16, fontweight="bold", color=COL["title"])
    ax.text(5, 9.12, "Où ça tourne", ha="center", fontsize=10.5, color=COL["muted"], style="italic")

    # --- Poste / Navigateur ---
    rbox(ax, 0.45, 6.35, 3.95, 2.45, COL["blue"], ec=COL["blue_d"], lw=2)
    ax.text(0.68, 8.48, "Poste / Navigateur", fontsize=11.5, fontweight="bold", color=COL["blue_d"])
    icon_circle(ax, 1.02, 7.85, "Rx", "#38bdf8")
    ax.text(1.48, 7.85, "pfe_agent  ·  React", fontsize=9.5, fontweight="bold", color=COL["text"], va="center")
    for i, ln in enumerate(["REACT_APP_API_BASE_URL", "JWT + SSO Microsoft", "Espace Admin + Employé"]):
        ax.text(0.7, 7.12 - i * 0.36, "•  " + ln, fontsize=8.7, color=COL["text"])

    # --- Utilisateur ---
    ax.plot([4.4, 4.95], [7.55, 7.75], "--", color=COL["muted"], lw=1.1)
    icon_circle(ax, 5.2, 7.85, "U", "#94a3b8")
    ax.text(5.2, 7.3, "Utilisateur /\nAdministrateur", ha="center", va="top", fontsize=7.8, color=COL["muted"])

    # --- Hôte PFE ---
    rbox(ax, 0.45, 2.9, 5.95, 3.15, COL["green"], ec=COL["green_d"], lw=2)
    ax.text(0.68, 5.73, "Hôte PFE (Serveur)", fontsize=11.5, fontweight="bold", color=COL["green_d"])
    icon_circle(ax, 1.02, 5.18, "Py", "#3776ab")
    ax.text(1.48, 5.18, "Python + uvicorn  ·  :8000", fontsize=9.2, fontweight="bold", color=COL["text"], va="center")
    ax.text(0.68, 4.58, "Fichiers :  .env · credentials.json · token.json · graph_token.json",
            fontsize=7.6, color=COL["muted"])
    rbox(ax, 0.65, 3.05, 5.55, 1.38, COL["white"], ec=COL["green_d"], lw=1.2)
    ax.text(0.83, 4.18, "Application API", fontsize=9.3, fontweight="bold", color=COL["green_d"])
    items = [
        "Routes FastAPI  (/auth · /admin · /employee)",
        "Orchestration  (poller Gmail/Outlook · worker)",
        "Logique métier  (policy · importance · human_review)",
        "Intégrations  (Google · Microsoft · Azure)",
    ]
    for i, it in enumerate(items):
        ax.text(0.87, 3.86 - i * 0.26, "▸  " + it, fontsize=7.4, color=COL["text"])

    # --- MongoDB ---
    rbox(ax, 0.45, 0.95, 5.95, 1.55, COL["purple"], ec=COL["purple_d"], lw=2)
    ax.text(0.68, 2.23, "MongoDB (Données)", fontsize=10.5, fontweight="bold", color=COL["purple_d"])
    icon_circle(ax, 1.02, 1.5, "DB", "#47a248")
    ax.text(1.52, 1.68, "Local ou Managé  ·  TCP :27017", fontsize=8.6, fontweight="bold", color=COL["text"])
    ax.text(1.52, 1.3, "agent_jobs · audit_log · conversation_memory · users", fontsize=7.6, color=COL["muted"])

    # --- Google ---
    rbox(ax, 6.65, 6.35, 3.0, 2.45, COL["orange"], ec=COL["orange_d"], lw=2)
    ax.text(6.87, 8.48, "Google (Hébergé)", fontsize=10.5, fontweight="bold", color=COL["orange_d"])
    icon_circle(ax, 7.22, 7.85, "G", "#ea4335")
    ax.text(7.68, 7.85, "Gmail API", fontsize=9.2, fontweight="bold", color=COL["text"], va="center")
    ax.text(6.87, 7.1, "•  Google Calendar + Meet", fontsize=8.2, color=COL["text"])
    ax.text(6.87, 6.72, "•  OAuth 2.0", fontsize=8.2, color=COL["text"])

    # --- Microsoft ---
    rbox(ax, 6.65, 3.75, 3.0, 2.3, "#ede9fe", ec="#7c3aed", lw=2)
    ax.text(6.87, 5.73, "Microsoft (Cloud)", fontsize=10.5, fontweight="bold", color="#7c3aed")
    icon_circle(ax, 7.22, 5.1, "M", "#0078d4")
    ax.text(7.68, 5.1, "Microsoft Graph", fontsize=9.2, fontweight="bold", color=COL["text"], va="center")
    ax.text(6.87, 4.4, "•  Outlook Mail + Teams", fontsize=8.2, color=COL["text"])
    ax.text(6.87, 4.02, "•  MSAL OAuth (SSO)", fontsize=8.2, color=COL["text"])

    # --- Azure ---
    rbox(ax, 6.65, 0.95, 3.0, 2.5, COL["azure"], ec=COL["azure_d"], lw=2)
    ax.text(6.87, 3.15, "Azure (Services Cloud)", fontsize=10.5, fontweight="bold", color=COL["azure_d"])
    icon_circle(ax, 7.1, 2.72, "Az", "#0078d4", r=0.24, fs=7.5)
    ax.text(7.5, 2.72, "Azure", fontsize=9, fontweight="bold", color=COL["text"], va="center")
    for i, t in enumerate(["Azure OpenAI (LLM)", "Content Safety", "Document Intelligence", "Application Insights"]):
        ax.text(6.87, 2.28 - i * 0.34, "•  " + t, fontsize=8.1, color=COL["text"])

    # --- Flèches ---
    arrow(ax, 2.4, 6.35, 2.4, 6.05, color=COL["blue_d"], lw=2)
    ax.text(2.6, 6.18, "HTTPS", fontsize=7.5, fontweight="bold", color=COL["blue_d"], va="center")
    arrow(ax, 2.4, 2.9, 2.4, 2.5, color=COL["purple_d"], lw=2)
    ax.text(2.6, 2.68, "TCP :27017", fontsize=7.5, fontweight="bold", color=COL["purple_d"], va="center")
    arrow(ax, 6.4, 5.2, 6.65, 6.9, color=COL["orange_d"], lw=1.6, ls="--")
    arrow(ax, 6.4, 4.7, 6.65, 4.9, color="#7c3aed", lw=1.6, ls="--")
    arrow(ax, 6.4, 3.4, 6.65, 2.3, color=COL["azure_d"], lw=1.6, ls="--")
    ax.text(6.5, 5.9, "HTTPS", fontsize=6.8, fontweight="bold", color=COL["muted"], rotation=68)

    # --- Légende ---
    handles = [
        Line2D([0], [0], color=COL["blue_d"], lw=2.2),
        Line2D([0], [0], color=COL["purple_d"], lw=2.2),
        Line2D([0], [0], color=COL["orange_d"], lw=2.0, linestyle="--"),
        Line2D([0], [0], color=COL["azure_d"], lw=2.0, linestyle="--"),
    ]
    labels = ["Flux principal (HTTPS)", "Connexion base de données", "Appels services externes", "Flux OAuth / Cloud"]
    ax.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 0.005),
              fontsize=8, frameon=True, ncol=2, handlelength=2.2, columnspacing=1.6)


# ----------------------------------------------------------------------------
def draw_logical_panel(ax):
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 10)
    ax.axis("off")

    rbox(ax, 0.15, 0.15, 9.7, 9.7, COL["white"], ec="#cbd5e1", lw=2)
    ax.text(4.15, 9.52, "2. ARCHITECTURE LOGIQUE", ha="center", fontsize=16, fontweight="bold", color=COL["title"])
    ax.text(4.15, 9.12, "Couches & flux  —  5 couches identifiées", ha="center", fontsize=10.5,
            color=COL["muted"], style="italic")
    badge(ax, 7.9, 9.32, "5", COL["title"], size=9)
    ax.text(8.12, 9.32, "COUCHES", fontsize=8, fontweight="bold", color=COL["title"], va="center")

    lx = 0.4
    layer_w = 6.05
    cx = lx + 1.0
    lh = 1.42
    gap = 0.14
    y_top0 = 8.55

    def layer_shell(idx, bg, ec, title, icon, sub):
        top = y_top0 - idx * (lh + gap)
        yy = top - lh
        rbox(ax, lx, yy, layer_w, lh, bg, ec=ec, lw=1.9)
        icon_circle(ax, lx + 0.5, yy + lh / 2 + 0.08, icon, ec)
        ax.text(lx + 0.5, yy + 0.3, sub, ha="center", fontsize=7.2, fontweight="bold", color=COL["text"])
        ax.text(cx, top - 0.24, title, fontsize=9, fontweight="bold", color=ec)
        if idx < 4:
            arrow(ax, lx + layer_w / 2, yy - 0.01, lx + layer_w / 2, yy - gap + 0.02, color=ec, lw=1.4)
        return top, yy

    # Couche 1
    top, yy = layer_shell(0, COL["blue"], COL["blue_d"], "COUCHE 1 — PRÉSENTATION (Front-end)", "Rx", "React")
    for i, b in enumerate([
        "Dashboard · Gmail · Traces · Security · Costs",
        "Employé : Messages · Réunions · Profil",
        "Auth JWT + SSO Microsoft  →  HTTPS / JSON",
    ]):
        ax.text(cx, top - 0.62 - i * 0.32, "▸  " + b, fontsize=8, color=COL["text"])

    # Couche 2
    top, yy = layer_shell(1, COL["green"], COL["green_d"], "COUCHE 2 — API (Back-end)", "API", "FastAPI")
    ax.text(cx, top - 0.58, "▸  Routes REST FastAPI (JWT protégé)", fontsize=8, color=COL["text"])
    eps = ["/health", "/auth/login", "/admin/status", "/admin/metrics", "/admin/gmail/history", "/employee/messages"]
    for j, ep in enumerate(eps):
        px = cx + (j % 3) * 1.68
        py = (yy + 0.42) if j < 3 else (yy + 0.08)
        chip(ax, px, py, 1.55, ep, COL["green_d"], fs=6.4)

    # Couche 3
    top, yy = layer_shell(2, COL["orange"], COL["orange_d"], "COUCHE 3 — ORCHESTRATION (Background)", "Job", "Async")
    ax.text(cx, top - 0.58, "▸  Boucle asynchrone  ·  statuts : queued → processing → done | needs_review",
            fontsize=7.4, color=COL["text"])
    boxes = [("Poller", "lit Gmail/Outlook"), ("File d'attente", "agent_jobs"), ("Worker", "process_job()")]
    bw = 1.55
    for k, (t, s) in enumerate(boxes):
        bx = cx + k * 1.72
        rbox(ax, bx, yy + 0.12, bw, 0.55, COL["white"], ec=COL["orange_d"], lw=1.1)
        ax.text(bx + bw / 2, yy + 0.5, t, ha="center", fontsize=7, fontweight="bold", color=COL["orange_d"])
        ax.text(bx + bw / 2, yy + 0.24, s, ha="center", fontsize=6.2, color=COL["muted"])
        if k < 2:
            arrow(ax, bx + bw + 0.01, yy + 0.39, bx + 1.72 - 0.01, yy + 0.39, color=COL["orange_d"], lw=1.2)

    # Couche 4
    top, yy = layer_shell(3, COL["purple"], COL["purple_d"], "COUCHE 4 — DOMAINE (Logique Métier)", "Py", "Python")
    ax.text(cx, top - 0.58, "▸  Modules métier  ·  human_review (approuver · modifier · rejeter)",
            fontsize=7.6, color=COL["text"])
    mods = ["policy", "rules", "scoring", "memory", "phishing", "safety", "OCR", "review"]
    mw = 0.58
    for k, m in enumerate(mods):
        mx = cx + k * 0.63
        rbox(ax, mx, yy + 0.14, mw, 0.28, COL["white"], ec=COL["purple_d"], lw=0.9, radius=0.04)
        ax.text(mx + mw / 2, yy + 0.28, m, ha="center", va="center", fontsize=5.7, color=COL["purple_d"])

    # Couche 5
    top, yy = layer_shell(4, COL["grey"], COL["grey_d"], "COUCHE 5 — PERSISTANCE (Données)", "DB", "MongoDB")
    ax.text(cx, top - 0.58, "▸  MongoDB — collections principales", fontsize=8, color=COL["text"])
    cols = ["agent_jobs", "audit_log", "conv_memory", "users"]
    cw = 1.15
    for k, cname in enumerate(cols):
        cxx = cx + k * 1.24
        rbox(ax, cxx, yy + 0.12, cw, 0.5, "#e2e8f0", ec=COL["grey_d"], lw=1.2, radius=0.05)
        ax.text(cxx + cw / 2, yy + 0.37, cname, ha="center", va="center", fontsize=6.0,
                fontweight="bold", color=COL["grey_d"])

    # --- Sidebar : flux métier ---
    fx = 6.6
    rbox(ax, fx, 0.9, 3.1, 7.6, "#eff6ff", ec=COL["blue_d"], lw=1.9, radius=0.06, linestyle=(0, (5, 3)))
    ax.text(fx + 1.55, 8.2, "FLUX MÉTIER TYPIQUE", ha="center", fontsize=9, fontweight="bold", color=COL["blue_d"])
    ax.text(fx + 1.55, 7.82, "Traitement email (Gmail / Outlook)", ha="center", fontsize=7, color=COL["muted"])
    steps = [
        "Poller lit les messages non lus",
        "Job créé et mis en file (queued)",
        "Worker réclame le job (claim)",
        "Score d'importance → needs_review ?",
        "Appel LLM + policy + sécurité",
        "Brouillon ou envoi (Gmail / Graph)",
        "Intervention employé si besoin",
        "Mise à jour job + audit + mémoire",
    ]
    sy = 7.1
    for i, s in enumerate(steps):
        by = sy - i * 0.78
        rbox(ax, fx + 0.18, by, 2.74, 0.6, COL["white"], ec="#bfdbfe", lw=1.0, radius=0.05)
        badge(ax, fx + 0.45, by + 0.3, str(i + 1), COL["blue_d"], size=7.5)
        ax.text(fx + 0.72, by + 0.3, s, fontsize=7, color=COL["text"], va="center")

    # --- Légende couches ---
    leg = [
        mpatches.Patch(facecolor=COL["blue"], edgecolor=COL["blue_d"], label="Couche 1 — Présentation"),
        mpatches.Patch(facecolor=COL["green"], edgecolor=COL["green_d"], label="Couche 2 — API"),
        mpatches.Patch(facecolor=COL["orange"], edgecolor=COL["orange_d"], label="Couche 3 — Orchestration"),
        mpatches.Patch(facecolor=COL["purple"], edgecolor=COL["purple_d"], label="Couche 4 — Domaine"),
        mpatches.Patch(facecolor=COL["grey"], edgecolor=COL["grey_d"], label="Couche 5 — Persistance"),
    ]
    ax.legend(handles=leg, loc="lower left", bbox_to_anchor=(0.02, 0.005), fontsize=7,
              frameon=True, ncol=2, handlelength=1.4, columnspacing=1.2)


# ----------------------------------------------------------------------------
def generate_combined():
    fig = plt.figure(figsize=(21, 11), dpi=170, facecolor=COL["bg"])
    ax1 = fig.add_axes([0.01, 0.03, 0.485, 0.92])
    ax2 = fig.add_axes([0.505, 0.03, 0.485, 0.92])
    fig.text(0.5, 0.975, "PFE Agent — INSOMEA Assistant  |  Architectures Physique & Logique",
             ha="center", fontsize=16, fontweight="bold", color=COL["title"])
    draw_physical_panel(ax1)
    draw_logical_panel(ax2)
    out = OUT_DIR / "architecture-complete-pfe-agent.png"
    fig.savefig(out, bbox_inches="tight", facecolor=fig.get_facecolor(), pad_inches=0.15)
    plt.close(fig)
    print(f"OK: {out}")


def generate_separate():
    fig, ax = plt.subplots(figsize=(11, 11), dpi=170, facecolor=COL["bg"])
    draw_physical_panel(ax)
    out = OUT_DIR / "architecture-physique-pfe-agent.png"
    fig.savefig(out, bbox_inches="tight", facecolor=fig.get_facecolor(), pad_inches=0.12)
    plt.close(fig)
    print(f"OK: {out}")

    fig, ax = plt.subplots(figsize=(11, 11), dpi=170, facecolor=COL["bg"])
    draw_logical_panel(ax)
    out = OUT_DIR / "architecture-logique-pfe-agent.png"
    fig.savefig(out, bbox_inches="tight", facecolor=fig.get_facecolor(), pad_inches=0.12)
    plt.close(fig)
    print(f"OK: {out}")


if __name__ == "__main__":
    generate_combined()
    generate_separate()
