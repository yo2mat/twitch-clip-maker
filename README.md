# Clip Maker — pipeline local et gratuit pour découper tes highlights Twitch

Ce pipeline télécharge une VOD Twitch, détecte automatiquement les moments les
plus intenses en analysant le **volume audio** (rires, cris, moments forts —
pas besoin de chat actif), puis découpe la VOD en petits clips `.mp4` prêts à
être importés dans CapCut.

Tout tourne **en local sur ta machine**, avec des outils gratuits :
[ffmpeg](https://ffmpeg.org/) et [twitch-dl](https://twitch-dl.bezdomni.net/).
Aucun service payant, aucune API tierce.

## Comment ça marche (en bref)

1. **Téléchargement** (`telecharger_vod.py`) : récupère la VOD avec twitch-dl.
2. **Détection** (`detecter_highlights.py`) : ffmpeg mesure le volume audio
   (en dB) toutes les X secondes sur toute la VOD. Chaque passage au-dessus
   d'un seuil devient un "pic" candidat. On garde les pics les plus forts en
   respectant un espacement minimum entre eux. Pour chaque pic gardé, le clip
   s'étend ensuite tant que le son reste fort autour du pic (durée variable :
   une réaction brève donne un clip court, un moment qui reste intense
   longtemps donne un clip plus long), puis une petite marge de contexte fixe
   est ajoutée de chaque côté, le tout borné par une durée minimum et maximum.
3. **Découpage** (`decouper_clips.py`) : ffmpeg découpe la VOD en un fichier
   `.mp4` par moment détecté.
4. **Tri** (`trier_clips.py`, optionnel) : classe les clips du plus prometteur
   au moins prometteur pour TikTok/YouTube Shorts, pour prioriser ton montage.
5. **Montage** (`monter_clip.py`, optionnel) : recadre en vertical 1080x1920
   en suivant le visage détecté (`smart_reframe.py`), ajoute des sous-titres
   brûlés dans l'image et normalise le son — un clip prêt à poster sans
   passer par CapCut. L'ordre exact : découpe du clip -> recadrage
   intelligent -> sous-titres -> export final.

`pipeline.py` enchaîne automatiquement les étapes 1 à 3. Les étapes 4 et 5 se
lancent à part une fois les clips découpés (voir plus bas).

## Prérequis

- **Python 3.9+** — déjà installé si tu peux lire ce fichier avec `python --version`.
- **ffmpeg** (fournit aussi `ffprobe`) — obligatoire pour le téléchargement et le découpage.
  - Windows (recommandé) :
    ```bash
    winget install --id Gyan.FFmpeg -e
    ```
    Puis **ferme et rouvre ton terminal** pour que la commande `ffmpeg` soit reconnue.
  - Sinon : télécharge sur https://ffmpeg.org/download.html et ajoute le dossier `bin` au PATH.
- **twitch-dl** — pas besoin de l'installer toi-même : `telecharger_vod.py`
  l'installe automatiquement au premier lancement (`pip install twitch-dl`).
  Si tu préfères le faire à l'avance :
    ```bash
    python -m pip install -r requirements.txt
    ```
- **opencv-python / mediapipe / numpy** — utilisés par `smart_reframe.py` pour le
  recadrage intelligent (suivi de visage). Pas besoin de les installer toi-même :
  `monter_clip.py` les installe automatiquement au premier lancement (comme
  twitch-dl ci-dessus). Le modèle de détection de visage (~230 Ko) est lui aussi
  téléchargé et mis en cache automatiquement au premier recadrage.

## Utilisation en une seule commande

Ouvre un terminal dans le dossier du projet, puis :

```bash
python pipeline.py "https://www.twitch.tv/videos/1234567890"
```

Ce que ça produit :
- `vods/vod.mp4` — la VOD téléchargée (réutilisée si tu relances le pipeline, pas retéléchargée)
- `highlights.json` — la liste des timestamps détectés
- `clips/clip_01_00h12m34s.mp4`, `clip_02_...mp4`, ... — les clips candidats, un par moment fort

Il ne te reste plus qu'à importer le contenu du dossier `clips/` dans CapCut.

## Ajuster les réglages

Si les résultats ne sont pas satisfaisants (trop de clips, pas assez, clips
mal cadrés...), relance `pipeline.py` avec d'autres options. Rien n'est
recalculé depuis zéro : seule la VOD déjà téléchargée est réutilisée.

```bash
python pipeline.py "https://www.twitch.tv/videos/1234567890" --seuil-db -25 --espacement-min 45
```

| Option              | Par défaut | Effet |
|---------------------|-----------:|-------|
| `--seuil-db`        | `-20`      | Niveau audio (en dB) à partir duquel un moment est considéré comme "fort". **Plus bas (ex: -30) = plus de clips détectés** (plus sensible). **Plus haut (ex: -12) = moins de clips**, seulement les pics vraiment très forts. |
| `--fenetre`          | `1.0`      | Durée (secondes) de chaque bloc d'analyse audio. Descendre à `0.5` pour repérer des pics très courts, monter à `2` pour lisser le bruit ambiant. |
| `--espacement-min`  | `30`       | Écart minimum (secondes) entre deux pics gardés, pour éviter d'avoir 10 clips quasi identiques sur le même moment. Augmente si tu as trop de clips qui se ressemblent. |
| `--marge-avant`     | `4`        | Secondes de contexte fixe ajoutées **avant** le moment fort détecté (pour avoir le contexte qui y mène). |
| `--marge-apres`     | `5`        | Secondes de contexte fixe ajoutées **après** le moment fort détecté. |
| `--marge-soutien`   | `6`        | Écart (en dB) sous `--seuil-db` qui compte encore comme "ça reste fort" : détermine jusqu'où le clip s'étend autour du pic. Plus grand = clips qui s'étendent plus facilement (plus longs en moyenne). |
| `--tolerance-creux` | `3`        | Durée (secondes) d'un creux de volume toléré sans arrêter l'extension (évite de couper sur une respiration ou un silence bref au milieu d'un rire). |
| `--duree-min`       | `30`       | Durée plancher d'un clip (jamais en dessous, même pour une réaction brève). |
| `--duree-max`       | `90`       | Durée plafond d'un clip (recentré sur le pic et coupé à cette durée si le son reste fort plus longtemps). |
| `--qualite`         | `source`   | Qualité de téléchargement de la VOD (`source`, `720p`, `480p`...). Baisse-la pour un téléchargement plus rapide si la qualité max n'est pas nécessaire pour repérer les moments forts. |
| `--dossier-vods`    | `vods`     | Dossier où est enregistrée la VOD téléchargée. |
| `--dossier-clips`   | `clips`    | Dossier où sont enregistrés les clips. |

**Astuce** : si `pipeline.py` te dit "Aucun pic détecté", baisse `--seuil-db`
(par exemple `-25` puis `-30`) jusqu'à obtenir des résultats. Si au contraire
tu as beaucoup trop de clips, monte `--seuil-db` (ex: `-15`) et/ou augmente
`--espacement-min`.

Tu peux aussi lancer les 3 étapes séparément si besoin :

```bash
python telecharger_vod.py "https://www.twitch.tv/videos/1234567890"
python detecter_highlights.py vods/vod.mp4 --seuil-db -22 --sortie highlights.json
python decouper_clips.py vods/vod.mp4 highlights.json
```

C'est utile pour ré-essayer différents réglages de détection sans re-télécharger
la VOD à chaque fois.

## Gestion des erreurs

Chaque script vérifie ses prérequis et affiche un message clair en français si
quelque chose ne va pas, par exemple :
- `ffmpeg` non installé → instructions d'installation affichées directement.
- Lien de VOD invalide ou VOD expirée/indisponible → message explicite après l'échec du téléchargement.
- Aucune piste audio dans la vidéo → message explicite pendant l'analyse.
- Aucun pic détecté → suggestion d'ajuster `--seuil-db`.
- Échec de l'assemblage final sur les VODs très longues (bug connu de twitch-dl,
  message `Joining files failed`) → le pipeline retente automatiquement avec une
  méthode d'assemblage alternative, sans action de ta part.
- `opencv-python` / `mediapipe` manquants (recadrage intelligent) → installés
  automatiquement au premier lancement, comme `twitch-dl`.
- Clip introuvable pour le recadrage intelligent → message explicite avant tout
  traitement.
- Aucun visage détecté sur tout le clip → message clair dans les logs, le
  recadrage reste centré par défaut (identique à l'ancien recadrage fixe), le
  montage continue normalement.

Si malgré tout un téléchargement échoue en cours de route (coupure réseau...),
relance simplement la même commande : les segments déjà téléchargés sont mis en
cache par twitch-dl et ne sont pas retéléchargés.

## Trier les clips par potentiel Shorts/TikTok

Une fois les clips candidats découpés dans `clips/`, tu en as sûrement trop
pour tous les monter. `trier_clips.py` les classe du plus prometteur au moins
prometteur pour TikTok/YouTube Shorts, pour que tu n'aies plus qu'à prendre
les meilleurs et les glisser dans CapCut :

```bash
python trier_clips.py
```

Ça produit :
- `tri_clips.md` — un classement complet avec le score de chaque clip et
  pourquoi (hook fort, plusieurs pics de réaction, durée idéale...).
- `clips_tries/` — les mêmes clips que `clips/`, en lien direct (aucun espace
  disque supplémentaire), renommés avec un préfixe de rang (`001_score81_...`,
  `002_score80_...`) pour qu'ils apparaissent déjà triés du meilleur au moins
  bon quand tu les importes dans CapCut.

Le classement se base sur des signaux locaux qui corrèlent avec la rétention
sur ces plateformes (pas sur une vraie API TikTok/YouTube, qui n'existe pas
publiquement) : force du "hook" dans les 3 premières secondes, nombre de pics
de réaction dans le clip, contraste calme/pic, et durée proche de la
fourchette idéale d'un Short (~15-45s). C'est un outil de priorisation, pas
une garantie de viralité.

Options utiles :

```bash
# Bonus de score si des mots-clés de réaction ("wtf", "incroyable", "mdr"...)
# apparaissent dans la transcription Whisper de chaque clip (plus lent : ~10-20s/clip en CPU)
python trier_clips.py --transcrire

# Ne créer des liens triés que pour les 20 meilleurs clips
python trier_clips.py --top 20

# Trier un autre dossier (ex: après avoir déjà sélectionné une présélection)
python trier_clips.py "clip fini" --dossier-tries "clip fini/tries"
```

## Montage automatique au format TikTok / Shorts

`monter_clip.py` fait le montage à ta place, sans CapCut : il recadre le clip en
vertical **1080x1920** en suivant le visage détecté (`smart_reframe.py`, via
MediaPipe), génère les sous-titres avec Whisper et les **brûle dans l'image**
(gros texte, mot par mot, mot en cours surligné), te pose une petite question
de contexte pour l'incruster en intro, et normalise le volume pour que tous
tes clips sortent au même niveau sonore.

Les étapes s'enchaînent dans cet ordre : découpe du clip -> **recadrage
intelligent** (suivi de visage) -> génération des sous-titres -> **question de
contexte** -> export final (sous-titres + carton de contexte brûlés, son
normalisé).

### Carton de contexte (question interactive)

Avant chaque clip, une question apparaît dans le terminal :

```
Contexte pour clip_07_00h42m10s.mp4 (Entrée pour passer) :
```

Si tu tapes une courte phrase (ex : "Il venait de perdre contre un noob"),
elle est incrustée en haut de l'image en tout début de clip, dans un carton
semi-transparent — utile pour qu'un viewer qui tombe sur le clip sans avoir
suivi le stream comprenne la situation immédiatement. Appuie sur Entrée sans
rien écrire pour ne pas en mettre.

La durée d'affichage du carton n'est pas fixe : elle suit le temps de lecture
du texte (~170 mots/min, entre 2s et 6s), pour qu'un texte court ne traîne
pas inutilement et qu'un texte long ait le temps d'être lu.

Cette réponse n'est **jamais mise en cache** (contrairement aux sous-titres
`.ass` et au recadrage `_recadre.mp4`) : elle est redemandée à chaque montage,
même sans `--refaire`, tant que le clip n'a pas déjà été monté. Pour un
lancement non-interactif (tâche de fond, script), désactive la question avec
`--sans-contexte`.

```bash
# Un seul clip
python monter_clip.py "clips/clip_01_00h12m34s.mp4"

# Tout un dossier (idéal après le tri : les meilleurs clips d'abord)
python monter_clip.py clips_tries
```

Les fichiers montés arrivent dans `clips_montes/`, suffixés `_vertical.mp4`,
prêts à être postés. Les clips déjà montés sont ignorés à la relance (utilise
`--refaire` pour les remonter).

| Option                | Par défaut     | Effet |
|-----------------------|---------------:|-------|
| `--style`             | `recadrage`    | `recadrage` = crop 9:16 en suivant le visage détecté (recadrage intelligent, voir plus bas). `flou` = vidéo entière au centre sur un fond flou (ne coupe rien). `duo` = webcam en haut / gameplay en bas (nécessite `--cam`). |
| `--smoothing`         | `15`           | Style `recadrage` : largeur (en frames) de la moyenne mobile qui lisse la trajectoire du visage suivi. **Plus haut = plus stable** mais réagit plus lentement à un déplacement. **Plus bas = plus réactif** mais peut trembler. |
| `--sample-every`      | `2`            | Style `recadrage` : ne détecte le visage qu'une frame sur N (la position est maintenue entre deux échantillons puis lissée). Monte cette valeur si le recadrage est trop lent ; descends-la (jusqu'à `1`) pour un suivi plus précis sur une action rapide. |
| `--confidence`        | `0.5`          | Style `recadrage` : confiance minimale (0-1) pour qu'une détection de visage soit prise en compte. Baisse-la (ex: `0.3`) si le visage n'est pas détecté (mauvais éclairage, visage de profil...) ; monte-la si le recadrage suit autre chose qu'un vrai visage. |
| `--decal-x`           | `0`            | Obsolète : ignoré depuis le passage au recadrage intelligent (conservé pour compatibilité). |
| `--cam`               | —              | Style `duo` : position de ta webcam dans la VOD source, en pixels `x,y,largeur,hauteur` (ex: `--cam 1500,780,420,300`). |
| `--taille-police`     | `86`           | Taille des sous-titres (sur une image 1080x1920). |
| `--marge-bas`         | `420`          | Hauteur des sous-titres au-dessus du bas de l'image, pour ne pas passer sous l'interface TikTok. |
| `--police`            | `Arial`        | Police des sous-titres (doit être installée sur ta machine, ex: `Impact`, `Arial Black`). |
| `--sans-surlignage`   | —              | Sous-titres tout blancs, sans le mot en cours en jaune. |
| `--sans-majuscules`   | —              | Garde la casse d'origine au lieu de tout mettre en majuscules. |
| `--sans-sous-titres`  | —              | Recadrage + son uniquement (montage beaucoup plus rapide, pas de Whisper). |
| `--sans-contexte`     | —              | Ne pas poser la question de contexte avant chaque clip (pas de carton d'intro) ; utile pour un lancement non-interactif. |
| `--modele`            | `small`        | Taille du modèle Whisper (`tiny` = rapide et approximatif, `medium` = lent et précis). |
| `--refaire`           | —              | Remonte les clips déjà montés, régénère les sous-titres et refait le recadrage intelligent. |

Le fichier de sous-titres est enregistré en `.ass` à côté du clip source : si tu
relances le montage avec un autre cadrage, la transcription (l'étape la plus
lente) n'est pas refaite. Tu peux même ouvrir ce `.ass` dans un éditeur de texte
pour corriger un mot mal reconnu, puis relancer le montage.

### Recadrage intelligent (suivi de visage)

Pour le style `recadrage` (par défaut), le cadrage 9:16 n'est plus fixe/centré :
`smart_reframe.py` détecte le visage à l'écran (MediaPipe) et déplace la fenêtre
de recadrage pour le garder centré, avec un lissage pour éviter les saccades. Le
résultat intermédiaire est mis en cache à côté du clip source
(`clip_01_..._recadre.mp4`), comme le fichier `.ass` des sous-titres : il n'est
pas régénéré à la relance sauf avec `--refaire`.

**Si le recadrage suit mal le visage** (reste centré alors qu'un visage est bien
visible, ou saute sur autre chose) : baisse `--confidence` (ex: `0.3`) pour que
des détections moins nettes soient acceptées, ou augmente `--sample-every` à `1`
pour détecter le visage sur chaque frame plutôt qu'une sur deux.

**Si le recadrage tremble ou saccade** : augmente `--smoothing` (ex: `25` ou
`30`) pour lisser davantage la trajectoire. À l'inverse, si le cadrage met trop
de temps à suivre un déplacement rapide (le streamer qui bouge brusquement),
baisse `--smoothing` (ex: `8`).

```bash
# Suivi plus réactif et plus précis, quitte à être un peu plus lent à calculer
python monter_clip.py "clips/clip_01_00h12m34s.mp4" --sample-every 1 --smoothing 10

# Le visage n'est pas détecté (éclairage faible, visage de profil...)
python monter_clip.py "clips/clip_01_00h12m34s.mp4" --confidence 0.3 --refaire
```

Si **aucun visage n'est détecté sur tout le clip**, `smart_reframe.py` l'indique
clairement dans les logs et recadre au centre par défaut (comportement identique
à l'ancien recadrage fixe) — rien n'est cassé, le montage continue normalement.

**Enchaînement complet type :**

```bash
python pipeline.py "https://www.twitch.tv/videos/1234567890"
python trier_clips.py --top 10
python monter_clip.py clips_tries
```

## Titre + hashtags pour un clip fini

Une fois qu'un clip est monté dans CapCut (recadrage vertical + sous-titres) et
posé dans `clip fini/`, tu peux le faire transcrire automatiquement pour obtenir
un titre et des hashtags adaptés, sans avoir à décrire toi-même ce qui s'y passe :

```bash
python transcrire_clip.py "clip fini/clip_01_00h12m34s.mp4"
```

Ça transcrit l'audio en local avec **Whisper** (reconnaissance vocale gratuite et
open-source — aucune donnée envoyée en ligne) et sauvegarde le texte dans un
fichier `.txt` à côté du clip. Donne ensuite ce texte à Claude pour obtenir un
titre + des hashtags TikTok/YouTube Shorts adaptés au contenu réel du clip.

Tu peux aussi transcrire tout un dossier d'un coup (il saute automatiquement les
clips déjà transcrits) :

```bash
python transcrire_clip.py "clip fini"
```

Au tout premier lancement, le modèle Whisper (quelques centaines de Mo) est
téléchargé une seule fois et mis en cache localement.

## Limites connues

- Une VOD Twitch expire au bout d'un certain temps (plus vite si tu n'es pas
  affilié/partenaire) : télécharge-la avant qu'elle disparaisse.
- Les VODs réservées aux abonnés ne sont pas gérées par ce pipeline (twitch-dl
  le permettrait via un jeton d'authentification, mais ce n'est pas branché ici).
- La détection est basée uniquement sur le volume audio : un moment fort
  silencieux (ex: un jumpscare visuel sans cri) ne sera pas détecté. À
  l'inverse, de la musique forte ou du bruit ambiant élevé peut générer de
  faux positifs — ajuste `--seuil-db` selon ta configuration audio.
- Les clips produits sont des **candidats** : ce n'est pas une sélection
  parfaite, l'idée est de te faire gagner du temps en pré-découpant la VOD
  avant montage dans CapCut.
