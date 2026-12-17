# Projet
Outil en ligne de commande qui vérifie qu'une sauvegarde PostgreSQL se
restaure vraiment, dans un conteneur Docker jetable.

# Code
- Python 3, bibliothèque standard uniquement
- Fonctions courtes, une seule responsabilité, noms explicites en anglais
- Type hints partout
- Aucun commentaire ni docstring
- Messages d'erreur clairs, pas de traceback pour une erreur prévue
- Rien de plus que ce qui est demandé

# Tests
- Tester pour de vrai avec backup.dump, casse.dump et vide.dump avant de
  dire que c'est fini
- Toujours supprimer les conteneurs et leurs volumes

# Git
- Ne jamais faire de push, je le fais moi-même
- Petits commits, messages courts en anglais à l'impératif
- Aucun co-author ni mention d'un outil
- Ne jamais committer de fichier .dump

# Façon de travailler
- Montrer un plan court et attendre mon accord avant de coder
- À la fin, expliquer simplement chaque fonction
