# Figures pour le rapport LaTeX

## Diagrammes intégrés dans `rapport_pfe.tex`

| Fichier | Label LaTeX | Emplacement |
|---------|-------------|-------------|
| `usecase-general.png` | `fig:uc-general` | Chapitre 2 — cas d'utilisation |
| `architecture-complete-pfe-agent.png` | `fig:arch-complete` | Chapitre 3 — vue d'ensemble |
| `architecture-physique-pfe-agent.png` | `fig:arch-phys` | Chapitre 3 — architecture physique |
| `architecture-logique-pfe-agent.png` | `fig:arch-log` | Chapitre 3 — architecture logique |
| `diagramme-classes.png` | `fig:classes` | Chapitre 3 — modèle de classes |
| `sequence-gmail.png` | `fig:seq-gmail` | Chapitre 3 — séquence email |
| `logo-insomea.png` | (page de garde) | Titre |

Régénérer les architectures :

```bash
python scripts/generate_architecture_diagrams.py
```

## Compilation

```bash
cd docs
pdflatex rapport_pfe.tex
pdflatex rapport_pfe.tex
```

Les maquettes dashboard / espace employé / email Outlook restent en **TikZ** dans le chapitre 4.
