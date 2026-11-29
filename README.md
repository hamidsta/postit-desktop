# Post-it de bureau

Un post-it jaune qui reste affiché sur l'écran de Windows, par-dessus les autres fenêtres, pour noter ses tâches et les cocher.

![Capture du Post-it](capture.png)

## Ce que fait l'app

- **Une tâche par ligne** : cliquez dans le post-it et tapez. `Entrée` crée la tâche suivante, `Retour arrière` sur une ligne vide la supprime.
- **Case à cocher** : cliquez sur la case à gauche d'une tâche pour la marquer comme faite (elle apparaît barrée). Recliquez pour la décocher.
- **Crayon** : cliquez sur l'icône crayon, puis tracez un trait sur une ligne à la souris ou au stylet. La tâche rayée compte comme faite et le trait reste visible. `Échap` ou un nouveau clic sur le crayon quitte ce mode.
- **Copier / coller** : sélectionnez du texte à la souris, avec `Maj` + flèches, par double-clic (ligne entière) ou `Ctrl+A`. `Ctrl+C` copie, `Ctrl+X` coupe, `Ctrl+V` colle ; sans sélection, `Ctrl+C` copie la ligne entière. Coller plusieurs lignes crée une tâche par ligne. Le clic droit propose aussi « Copier toute la liste » (avec les cases `[x]` et les sous-tâches).
- **Sous-tâches** : cliquez sur la petite icône de note au bout d'une tâche pour ouvrir un mini-carnet jaune rattaché à cette tâche. On y écrit des sous-tâches (les phrases longues passent à la ligne) et on les coche de la même façon. Un compteur `2/3` s'affiche à côté de l'icône. Quand toutes les sous-tâches sont cochées, la tâche du post-it est cochée automatiquement ; cocher ou décocher la tâche fait de même pour toutes ses sous-tâches.
- **Défiler** : molette de la souris. Une petite flèche apparaît en bas (ou en haut) uniquement quand des tâches sont cachées dans ce sens ; un clic dessus fait défiler.
- **Déplacer** : glissez le bandeau du haut.
- **Redimensionner** : glissez le coin replié, en bas à droite.
- **Épingle** : chaque clic passe au mode suivant. *Premier plan* (rond clair) : le post-it reste au-dessus de toutes les fenêtres. *Arrière-plan* (rond foncé) : il reste collé sur le bureau, derrière toutes les fenêtres, à l'endroit où vous l'avez posé. *Non épinglé* (épingle pâle) : il se comporte comme une fenêtre ordinaire. Le mode est aussi dans le menu du clic droit et il est mémorisé.
- **Icône près de l'horloge** : tant que l'app tourne, une icône post-it est présente dans la zone de notification (souvent dans le petit panneau ouvert par la flèche `^`). Clic gauche : masquer ou réafficher le post-it. Clic droit : menu (afficher, masquer, premier plan, quitter).
- **Croix** : quitte l'app (l'icône disparaît). Relancez-la pour retrouver le post-it tel quel.
- **Clic droit sur le post-it** : menu avec « Effacer les tâches terminées » et « Masquer ».

Les tâches, la position, la taille et l'état de l'épingle sont enregistrés automatiquement dans `%APPDATA%\PostIt\state.json`.

## Lancer

Il faut Windows et Python 3 (tkinter est inclus, aucune autre installation).

- Double-cliquez sur **`Lancer Post-it.bat`**.
- Pour un raccourci sur le Bureau, ou pour lancer le post-it au démarrage de Windows, double-cliquez sur **`Installer raccourcis.bat`** et choisissez 1, 2 ou 3.

Une seule fenêtre s'ouvre à la fois : relancer l'app alors qu'elle tourne déjà ne fait rien.

## Tests

```powershell
python -m pytest test_postit.py -q
```

Ils couvrent la sauvegarde de l'état et la détection du trait de crayon, sans ouvrir de fenêtre.
