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
   respectant un espacement minimum entre eux, puis on ajoute une marge avant
   et après chaque pic pour former un clip.
3. **Découpage** (`decouper_clips.py`) : ffmpeg découpe la VOD en un fichier
   `.mp4` par moment détecté.

`pipeline.py` enchaîne les 3 étapes automatiquement.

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
| `--marge-avant`     | `5`        | Secondes gardées **avant** le pic détecté (pour avoir le contexte qui mène au moment fort). |
| `--marge-apres`     | `25`       | Secondes gardées **après** le pic détecté. |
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

Si malgré tout un téléchargement échoue en cours de route (coupure réseau...),
relance simplement la même commande : les segments déjà téléchargés sont mis en
cache par twitch-dl et ne sont pas retéléchargés.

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
