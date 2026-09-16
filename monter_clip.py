"""
Étape 5 (optionnelle) : monte automatiquement un clip au format TikTok / YouTube
Shorts, sans passer par CapCut :

  - recadrage vertical 1080x1920 (plusieurs styles : "recadrage" = suivi intelligent
    du visage (voir smart_reframe.py), "flou" = fond flou, "duo" = cam en haut /
    gameplay en bas)
  - sous-titres générés avec Whisper (local, gratuit) et brûlés dans l'image,
    en gros, mot par mot, avec le mot en cours surligné
  - normalisation du volume (loudnorm) pour que tous les clips sortent au même
    niveau sonore, comme attendu par les plateformes

Tout tourne en local : ffmpeg pour l'image et le son, faster-whisper pour la
reconnaissance vocale. Aucun service en ligne, aucune API payante.

Usage sur un seul clip :
    python monter_clip.py "clips/clip_01_00h12m34s.mp4"

Usage sur tout un dossier (saute les clips déjà montés) :
    python monter_clip.py clips_tries

Le fichier de sous-titres (.ass) est enregistré à côté du clip source : si tu
relances le montage avec d'autres réglages d'image, la transcription n'est pas
refaite (c'est l'étape la plus lente).
"""

import argparse
import glob
import os
import re
import subprocess
import sys
import tempfile
import textwrap

from detecter_highlights import _duree_video, _mesurer_volume_par_fenetre
from smart_reframe import (
    CONFIDENCE_PAR_DEFAUT,
    SAMPLE_EVERY_PAR_DEFAUT,
    SMOOTHING_PAR_DEFAUT,
    recadrer_intelligent,
)
from utils import ErreurPipeline, formater_duree_ffmpeg, trouver_demucs, verifier_ffmpeg

LARGEUR = 1080
HAUTEUR = 1920

MODELE_PAR_DEFAUT = "small"
LANGUE_PAR_DEFAUT = "fr"

# Les clips sont découpés [pic_audio - 5s, pic_audio + 25s] (voir detecter_highlights.py) :
# le vrai "punch" arrive donc ~5s après le début, ce qui fait un hook mou pour Shorts/TikTok.
# On cherche ce pic dans les premières secondes et on coupe la mise en place en trop.
RECHERCHE_PIC_HOOK_S = 8.0
MARGE_AVANT_PIC_HOOK_S = 1.3
DECALAGE_HOOK_MIN_S = 2.0

# La coupe-hook ne doit jamais faire descendre un clip sous cette durée finale.
DUREE_MIN_SORTIE_S = 30.0

# Regroupement des mots en "cartons" de sous-titres : court = plus rythmé.
MOTS_MAX_PAR_CARTON = 3
DUREE_MAX_CARTON_S = 1.6
COUPURE_SILENCE_S = 0.6

COULEUR_TEXTE = "&H00FFFFFF"      # blanc (format ASS : &HAABBGGRR)
COULEUR_SURLIGNAGE = "&H0000E5FF"  # jaune/orange vif
COULEUR_CONTOUR = "&H00000000"     # noir

# Texte de contexte optionnel (question posée avant chaque montage, voir _demander_contexte) :
# incrusté en haut de l'image pendant les premières secondes du clip, pour que les viewers qui
# tombent dessus en plein milieu de l'action comprennent la situation sans avoir suivi le stream.
# Durée à l'écran variable selon la longueur du texte (temps de lecture, ~170 mots/min) plutôt
# que fixe : un carton d'un mot n'a pas besoin de 4s, une phrase longue en a besoin de plus.
DUREE_CONTEXTE_BASE_S = 1.2    # temps incompressible pour que l'oeil accroche le carton
DUREE_CONTEXTE_PAR_MOT_S = 0.35
DUREE_CONTEXTE_MIN_S = 2.0
DUREE_CONTEXTE_MAX_S = 6.0
CONTEXTE_TAILLE_POLICE = 56
CONTEXTE_MARGE_HAUT = 140
CONTEXTE_LARGEUR_CAR = 28
COULEUR_FOND_CONTEXTE = "&H80000000"  # noir semi-transparent (format ASS : &HAABBGGRR)


# --------------------------------------------------------------------------- #
# Sous-titres
# --------------------------------------------------------------------------- #

def _mots_avec_horodatage(chemin_clip, modele, langue):
    """Transcrit le clip et retourne la liste des mots [(debut, fin, texte), ...]."""
    segments, _info = modele.transcribe(
        chemin_clip, language=langue, beam_size=5, word_timestamps=True
    )

    mots = []
    for segment in segments:
        for mot in (segment.words or []):
            texte = mot.word.strip()
            if not texte:
                continue
            # Whisper découpe parfois les élisions ("l'" / "heure") : on les recolle
            # pour éviter des sous-titres du type "L 'HEURE".
            if mots and (texte[0] in "'’" or mots[-1][2][-1] in "'’"):
                debut, _fin, precedent = mots[-1]
                mots[-1] = (debut, float(mot.end), precedent + texte)
                continue
            mots.append((float(mot.start), float(mot.end), texte))
    return mots


def _grouper_mots(mots):
    """Regroupe les mots en cartons courts (coupe sur un silence, une durée ou un nombre de mots)."""
    cartons = []
    courant = []

    for mot in mots:
        if courant:
            debut_carton = courant[0][0]
            fin_precedente = courant[-1][1]
            trop_long = (mot[1] - debut_carton) > DUREE_MAX_CARTON_S
            trop_de_mots = len(courant) >= MOTS_MAX_PAR_CARTON
            silence = (mot[0] - fin_precedente) > COUPURE_SILENCE_S
            if trop_long or trop_de_mots or silence:
                cartons.append(courant)
                courant = []
        courant.append(mot)

    if courant:
        cartons.append(courant)
    return cartons


def _horodatage_ass(secondes):
    """12.34 -> '0:00:12.34' (format attendu par les fichiers .ass)"""
    secondes = max(0.0, secondes)
    h = int(secondes // 3600)
    m = int((secondes % 3600) // 60)
    s = secondes % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _echapper_ass(texte):
    """Neutralise les caractères qui ont un sens spécial dans une ligne de dialogue ASS."""
    return texte.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _entete_ass(taille_police, police, marge_bas):
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {LARGEUR}
PlayResY: {HAUTEUR}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Clip,{police},{taille_police},{COULEUR_TEXTE},{COULEUR_TEXTE},{COULEUR_CONTOUR},{COULEUR_CONTOUR},-1,0,0,0,100,100,0,0,1,6,3,2,60,60,{marge_bas},1
Style: Contexte,{police},{CONTEXTE_TAILLE_POLICE},{COULEUR_TEXTE},{COULEUR_TEXTE},{COULEUR_CONTOUR},{COULEUR_FOND_CONTEXTE},-1,0,0,0,100,100,0,0,3,0,0,8,80,80,{CONTEXTE_MARGE_HAUT},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _lignes_dialogue(cartons, majuscules, surlignage):
    """Construit les lignes Dialogue : un carton par groupe, ou un par mot si le surlignage est actif."""
    lignes = []

    for carton in cartons:
        textes = [_echapper_ass(m[2]) for m in carton]
        if majuscules:
            textes = [t.upper() for t in textes]

        if not surlignage:
            debut, fin = carton[0][0], carton[-1][1]
            lignes.append((debut, fin, " ".join(textes)))
            continue

        for i, (debut_mot, fin_mot, _t) in enumerate(carton):
            # Le dernier mot du carton reste affiché jusqu'à la fin du carton.
            fin = carton[-1][1] if i == len(carton) - 1 else carton[i + 1][0]
            rendu = " ".join(
                f"{{\\c{COULEUR_SURLIGNAGE}}}{t}{{\\c{COULEUR_TEXTE}}}" if j == i else t
                for j, t in enumerate(textes)
            )
            lignes.append((debut_mot, max(fin, debut_mot + 0.05), rendu))

    return [
        f"Dialogue: 0,{_horodatage_ass(d)},{_horodatage_ass(f)},Clip,,0,0,0,,{{\\fad(80,80)}}{texte}"
        for d, f, texte in lignes
    ]


def _duree_contexte(texte):
    """Durée d'affichage du carton de contexte, calée sur le temps de lecture du texte
    (plus de mots = plus de temps), bornée par un plancher/plafond."""
    nb_mots = max(1, len(texte.split()))
    duree = DUREE_CONTEXTE_BASE_S + nb_mots * DUREE_CONTEXTE_PAR_MOT_S
    return max(DUREE_CONTEXTE_MIN_S, min(DUREE_CONTEXTE_MAX_S, duree))


def _ligne_dialogue_contexte(texte, duree_s=None):
    """Construit la ligne de dialogue ASS du texte de contexte (carton en haut de l'image,
    affiché en intro du clip). Indépendant des sous-titres mot par mot et jamais mis en cache :
    redemandé (et reconstruit) à chaque montage, voir _demander_contexte()."""
    texte = texte.strip()
    if duree_s is None:
        duree_s = _duree_contexte(texte)
    texte_echappe = _echapper_ass(texte)
    lignes = textwrap.wrap(texte_echappe, width=CONTEXTE_LARGEUR_CAR) or [texte_echappe]
    rendu = "\\N".join(lignes)
    return (f"Dialogue: 0,{_horodatage_ass(0)},{_horodatage_ass(duree_s)},Contexte,,0,0,0,,"
            f"{{\\fad(200,300)}}{rendu}")


def _demander_contexte(chemin_clip):
    """Pose une petite question interactive avant le montage pour que le contexte du clip
    (pourquoi ce moment est fort) soit incrusté en intro, à l'usage des viewers qui tombent
    dessus sans avoir suivi le stream. Entrée sans rien taper = pas de texte de contexte.
    Retourne None aussi si l'entrée standard n'est pas interactive (ex : lancé en tâche de fond)."""
    try:
        reponse = input(f"Contexte pour {os.path.basename(chemin_clip)} (Entrée pour passer) : ").strip()
    except EOFError:
        return None
    return reponse or None


def generer_sous_titres(chemin_clip, chemin_ass, modele, langue, taille_police,
                        police, marge_bas, majuscules, surlignage):
    """Transcrit le clip et écrit le fichier .ass de sous-titres. Retourne False si aucune parole détectée."""
    print(f"[i] Transcription de {os.path.basename(chemin_clip)} (Whisper, en local)...")
    mots = _mots_avec_horodatage(chemin_clip, modele, langue)
    if not mots:
        return False

    cartons = _grouper_mots(mots)
    contenu = _entete_ass(taille_police, police, marge_bas)
    contenu += "\n".join(_lignes_dialogue(cartons, majuscules, surlignage)) + "\n"

    with open(chemin_ass, "w", encoding="utf-8") as f:
        f.write(contenu)

    print(f"    -> {len(mots)} mot(s) en {len(cartons)} carton(s) de sous-titres")
    return True


def _debut_hook(chemin_clip):
    """
    Cherche le moment le plus fort dans les premières secondes du clip (le vrai
    "punch" du highlight) et retourne de combien de secondes on peut couper le
    début pour y arriver plus vite, sans couper la mise en place immédiate.
    Retourne 0.0 si le pic est déjà proche du début ou si l'analyse échoue.
    """
    try:
        points = _mesurer_volume_par_fenetre(chemin_clip, 0.5)
    except ErreurPipeline:
        return 0.0

    fenetre = [(t, db) for t, db in points if t <= RECHERCHE_PIC_HOOK_S]
    if not fenetre:
        return 0.0

    temps_pic, _db = max(fenetre, key=lambda p: p[1])
    decalage = temps_pic - MARGE_AVANT_PIC_HOOK_S
    return decalage if decalage >= DECALAGE_HOOK_MIN_S else 0.0


def _isoler_voix(chemin_clip, dossier_travail):
    """
    Sépare la voix de la musique de fond avec Demucs (modèle 'htdemucs', tourne en
    local) et retourne le chemin du fichier ne contenant que la voix du streamer.
    Le jeu, une chanson en fond, un jingle... déclenchent des revendications de
    droits d'auteur (Content ID) qui bloquent le clip dans certains pays ; retirer
    la musique avant l'export règle le problème à la source.
    Retourne None si Demucs est indisponible ou échoue : le clip garde alors son
    son d'origine (avec la musique de fond).
    """
    demucs = trouver_demucs()
    if not demucs:
        print(
            "[!] Demucs introuvable : le clip garde son audio d'origine (risque de "
            "revendication de droits d'auteur sur la musique de fond).\n"
            "    Installe-le avec : pip install demucs\n"
            "    (si ça échoue avec 'Nom de fichier ou extension trop long', crée un "
            "venv dédié à la racine du disque :\n"
            r"     python -m venv C:\venv-clipmaker && C:\venv-clipmaker\Scripts\pip install demucs)"
        )
        return None

    print("[i] Isolation de la voix (Demucs, en local)...")
    commande = [
        demucs, "--two-stems=vocals", "-n", "htdemucs",
        "-o", dossier_travail, os.path.abspath(chemin_clip),
    ]
    resultat = subprocess.run(commande, capture_output=True, text=True)
    if resultat.returncode != 0:
        print(f"[!] Isolation vocale échouée, le clip garde son audio d'origine.\n"
              f"    Détail : {resultat.stderr[-800:]}")
        return None

    nom = os.path.splitext(os.path.basename(chemin_clip))[0]
    chemin_voix = os.path.join(dossier_travail, "htdemucs", nom, "vocals.wav")
    if not os.path.exists(chemin_voix):
        print("[!] Isolation vocale échouée (fichier de sortie manquant), audio d'origine conservé.")
        return None
    return chemin_voix


_MOTIF_DIALOGUE_ASS = re.compile(
    r"^(Dialogue: \d+,)(\d+:\d{2}:\d{2}\.\d{2}),(\d+:\d{2}:\d{2}\.\d{2}),(.*)$"
)


def _horodatage_ass_vers_secondes(horodatage):
    h, m, s = horodatage.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _decaler_ass(contenu, decalage_s):
    """Retranche `decalage_s` à toutes les lignes Dialogue (les events qui tombent
    avant 0 sont supprimés). Utilisé quand le début du clip est coupé pour le hook."""
    if decalage_s <= 0:
        return contenu

    lignes = []
    for ligne in contenu.splitlines():
        m = _MOTIF_DIALOGUE_ASS.match(ligne)
        if not m:
            lignes.append(ligne)
            continue
        prefixe, debut_s, fin_s, reste = m.groups()
        debut = _horodatage_ass_vers_secondes(debut_s) - decalage_s
        fin = _horodatage_ass_vers_secondes(fin_s) - decalage_s
        if fin <= 0:
            continue
        lignes.append(f"{prefixe}{_horodatage_ass(max(0.0, debut))},{_horodatage_ass(fin)},{reste}")
    return "\n".join(lignes) + "\n"


# --------------------------------------------------------------------------- #
# Image
# --------------------------------------------------------------------------- #

def _zone_cam(valeur):
    """Parse '--cam x,y,l,h' (en pixels de la vidéo source) pour le style 'duo'."""
    try:
        x, y, l, h = [int(v.strip()) for v in valeur.split(",")]
    except ValueError:
        raise ErreurPipeline(
            f"Zone webcam invalide : '{valeur}'.\n"
            "Format attendu : --cam x,y,largeur,hauteur (en pixels de la VOD source),\n"
            "par exemple --cam 1500,780,420,300 pour une cam en bas à droite d'une VOD 1920x1080."
        )
    return x, y, l, h


def _filtre_image(style, cam):
    """Construit le filtre ffmpeg qui transforme la vidéo source en 1080x1920, sortie sur [v]."""
    if style == "recadrage":
        # Le recadrage 9:16 (suivi de visage) est déjà fait en amont par smart_reframe.py :
        # l'entrée ici est déjà à la bonne taille, il ne reste qu'à fixer le SAR.
        return "[0:v]setsar=1[v]"

    if style == "flou":
        # Vidéo entière centrée sur un fond flou tiré de la vidéo elle-même.
        return (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={LARGEUR}:{HAUTEUR}:force_original_aspect_ratio=increase,"
            f"crop={LARGEUR}:{HAUTEUR},gblur=sigma=30,eq=brightness=-0.08[fond];"
            f"[fg]scale={LARGEUR}:-2[avant];"
            f"[fond][avant]overlay=(W-w)/2:(H-h)/2,setsar=1[v]"
        )

    if style == "duo":
        if not cam:
            raise ErreurPipeline(
                "Le style 'duo' a besoin de savoir où est la webcam dans la VOD source.\n"
                "Ajoute par exemple : --cam 1500,780,420,300 (x,y,largeur,hauteur en pixels)."
            )
        x, y, l, h = cam
        hauteur_cam = 840
        hauteur_jeu = HAUTEUR - hauteur_cam
        return (
            f"[0:v]split=2[c][j];"
            f"[c]crop={l}:{h}:{x}:{y},"
            f"scale={LARGEUR}:{hauteur_cam}:force_original_aspect_ratio=increase,"
            f"crop={LARGEUR}:{hauteur_cam},setsar=1[cam];"
            f"[j]crop=ih:ih:(iw-ih)/2:0,scale={LARGEUR}:{hauteur_jeu},setsar=1[jeu];"
            f"[cam][jeu]vstack=inputs=2[v]"
        )

    raise ErreurPipeline(f"Style de montage inconnu : {style}")


def _monter_avec_ffmpeg(ffmpeg, chemin_video, chemin_ass, chemin_sortie, style, cam,
                        debut=0.0, chemin_audio_isole=None, texte_contexte=None,
                        taille_police=86, police="Arial", marge_bas=420):
    """Lance ffmpeg : sous-titres brûlés + son normalisé sur `chemin_video` (déjà recadré
    en 9:16 en amont pour le style 'recadrage', voir `recadrer_intelligent`).
    `debut` (secondes) coupe le début du clip (mise en place avant le hook) si > 0.
    `chemin_audio_isole`, si fourni, remplace l'audio d'origine (ex : piste vocale
    sans musique de fond produite par Demucs, voir `_isoler_voix`).
    `texte_contexte`, si fourni, ajoute un carton de contexte en intro (voir
    `_ligne_dialogue_contexte`) : construit à la volée, jamais écrit dans `chemin_ass`
    (le cache persistant des sous-titres mot par mot)."""
    filtre = _filtre_image(style, cam)

    # Le filtre `subtitles` digère mal les chemins Windows (C:\...) : on copie le .ass
    # dans un dossier temporaire et on lance ffmpeg depuis ce dossier, avec un nom simple.
    with tempfile.TemporaryDirectory() as tmp:
        if chemin_ass or texte_contexte:
            if chemin_ass:
                with open(chemin_ass, "r", encoding="utf-8") as src:
                    contenu = src.read()
                contenu = _decaler_ass(contenu, debut)
            else:
                contenu = _entete_ass(taille_police, police, marge_bas)
            if texte_contexte:
                contenu += _ligne_dialogue_contexte(texte_contexte) + "\n"

            nom_local = "sous_titres.ass"
            with open(os.path.join(tmp, nom_local), "w", encoding="utf-8") as dst:
                dst.write(contenu)
            filtre += f";[v]subtitles={nom_local}[vout]"
            sortie_video = "[vout]"
        else:
            sortie_video = "[v]"

        commande = [ffmpeg, "-y"]
        if debut > 0:
            commande += ["-ss", formater_duree_ffmpeg(debut)]
        commande += ["-i", os.path.abspath(chemin_video)]

        if chemin_audio_isole:
            # Piste vocale isolée : même décalage `-ss` pour rester synchro avec la vidéo.
            if debut > 0:
                commande += ["-ss", formater_duree_ffmpeg(debut)]
            commande += ["-i", os.path.abspath(chemin_audio_isole)]
            mappage_audio = "1:a"
        else:
            mappage_audio = "0:a?"

        commande += [
            "-filter_complex", filtre,
            "-map", sortie_video, "-map", mappage_audio,
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-profile:v", "high",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            os.path.abspath(chemin_sortie),
        ]
        resultat = subprocess.run(commande, capture_output=True, text=True, cwd=tmp)

    ok = resultat.returncode == 0 and os.path.exists(chemin_sortie)
    return ok, resultat


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #

def monter_clip(chemin_clip, dossier_sortie="clips_montes", style="recadrage", decal_x=0.0,
                cam=None, modele=None, langue=LANGUE_PAR_DEFAUT, sous_titres=True,
                taille_police=86, police="Arial", marge_bas=420, majuscules=True,
                surlignage=True, couper_avant_hook=True, isoler_voix=True,
                smoothing=SMOOTHING_PAR_DEFAUT, sample_every=SAMPLE_EVERY_PAR_DEFAUT,
                confidence=CONFIDENCE_PAR_DEFAUT, refaire=False, demander_contexte=True):
    """Monte un clip et retourne le chemin du fichier produit (ou None en cas d'échec)."""
    ffmpeg, _ = verifier_ffmpeg()

    if not os.path.exists(chemin_clip):
        raise ErreurPipeline(f"Fichier introuvable : {chemin_clip}")

    os.makedirs(dossier_sortie, exist_ok=True)
    nom = os.path.splitext(os.path.basename(chemin_clip))[0]
    chemin_sortie = os.path.join(dossier_sortie, f"{nom}_vertical.mp4")

    if os.path.exists(chemin_sortie) and not refaire:
        print(f"[i] {os.path.basename(chemin_sortie)} existe déjà, ignoré (--refaire pour le remonter).")
        return chemin_sortie

    texte_contexte = _demander_contexte(chemin_clip) if demander_contexte else None

    # --- Recadrage intelligent (suivi de visage), avant la génération des sous-titres ---
    if style == "recadrage":
        if decal_x:
            print("[i] --decal-x est ignoré avec le recadrage intelligent "
                  "(le suivi de visage pilote déjà la position du cadre).")
        chemin_video = os.path.splitext(chemin_clip)[0] + "_recadre.mp4"
        if os.path.exists(chemin_video) and not refaire:
            print(f"[i] Recadrage intelligent déjà généré pour {os.path.basename(chemin_clip)}, réutilisé "
                  "(--refaire pour le régénérer, par exemple après avoir changé --smoothing/--sample-every/--confidence).")
        else:
            recadrer_intelligent(
                chemin_clip, chemin_video, largeur=LARGEUR, hauteur=HAUTEUR,
                smoothing=smoothing, sample_every=sample_every, confidence=confidence,
            )
    else:
        chemin_video = chemin_clip

    chemin_ass = None
    if sous_titres:
        chemin_ass = os.path.splitext(chemin_clip)[0] + ".ass"
        if os.path.exists(chemin_ass) and not refaire:
            print(f"[i] Sous-titres déjà générés pour {os.path.basename(chemin_clip)}, réutilisés.")
        else:
            if modele is None or isinstance(modele, str):
                from transcrire_clip import _charger_modele
                modele = _charger_modele(modele or MODELE_PAR_DEFAUT)
            trouve = generer_sous_titres(chemin_clip, chemin_ass, modele, langue,
                                          taille_police, police, marge_bas, majuscules, surlignage)
            if not trouve:
                print("[!] Aucune parole détectée : le clip sera monté sans sous-titres.")
                chemin_ass = None

    debut_hook = _debut_hook(chemin_clip) if couper_avant_hook else 0.0
    if debut_hook > 0:
        duree_clip = _duree_video(chemin_clip)
        debut_hook_plafonne = min(debut_hook, max(0.0, duree_clip - DUREE_MIN_SORTIE_S))
        if debut_hook_plafonne < debut_hook:
            print(f"[i] Coupe-hook réduite à {debut_hook_plafonne:.1f}s (au lieu de {debut_hook:.1f}s) "
                  f"pour garder un clip d'au moins {DUREE_MIN_SORTIE_S:.0f}s.")
        debut_hook = debut_hook_plafonne
        if debut_hook > 0:
            print(f"[i] Pic détecté à {debut_hook + MARGE_AVANT_PIC_HOOK_S:.1f}s : "
                  f"on coupe {debut_hook:.1f}s de mise en place pour un hook plus rapide.")

    print(f"[i] Montage de {os.path.basename(chemin_clip)} (style '{style}')...")
    with tempfile.TemporaryDirectory() as dossier_demucs:
        chemin_voix = _isoler_voix(chemin_clip, dossier_demucs) if isoler_voix else None
        ok, resultat = _monter_avec_ffmpeg(ffmpeg, chemin_video, chemin_ass, chemin_sortie,
                                            style, cam, debut_hook, chemin_voix, texte_contexte,
                                            taille_police, police, marge_bas)

    if not ok:
        detail = resultat.stderr[-1500:]
        if "No such filter" in detail and "subtitles" in detail:
            raise ErreurPipeline(
                "Ton ffmpeg n'a pas le filtre 'subtitles' (compilé sans libass).\n"
                "Réinstalle-le avec :\n"
                "    winget install --id Gyan.FFmpeg -e\n"
                "ou relance le montage sans sous-titres : --sans-sous-titres"
            )
        print(f"[ERREUR] Montage échoué pour {os.path.basename(chemin_clip)}.\nDétail ffmpeg :\n{detail}")
        return None

    print(f"    -> {chemin_sortie}")
    if texte_contexte:
        print(f"    (texte de contexte incrusté en intro : \"{texte_contexte}\")")
    return chemin_sortie


def _lister_clips(dossier):
    tous = sorted(glob.glob(os.path.join(dossier, "*.mp4")))
    # On exclut les sorties déjà montées ET les intermédiaires de recadrage intelligent
    # (générés à côté du clip source, voir monter_clip()) pour ne pas les reprendre comme entrée.
    return [c for c in tous if not c.endswith("_vertical.mp4") and not c.endswith("_recadre.mp4")]


def monter_dossier(dossier, **options):
    """Monte tous les .mp4 d'un dossier. Retourne la liste des fichiers produits."""
    clips = _lister_clips(dossier)
    if not clips:
        print(f"[!] Aucun clip .mp4 trouvé dans '{dossier}'.")
        return []

    modele = options.pop("modele", None)
    if options.get("sous_titres", True) and modele is None:
        from transcrire_clip import _charger_modele
        modele = _charger_modele(options.pop("modele_whisper", MODELE_PAR_DEFAUT))
    else:
        options.pop("modele_whisper", None)

    produits = []
    for i, chemin in enumerate(clips, start=1):
        print(f"\n=== Clip {i}/{len(clips)} : {os.path.basename(chemin)} ===")
        try:
            resultat = monter_clip(chemin, modele=modele, **options)
        except ErreurPipeline as e:
            print(f"[!] {os.path.basename(chemin)} ignoré : {e}")
            continue
        if resultat:
            produits.append(resultat)

    return produits


def main():
    parser = argparse.ArgumentParser(
        description="Monte automatiquement un clip (ou un dossier de clips) au format vertical "
                    "TikTok/Shorts : recadrage 9:16, sous-titres brûlés, son normalisé.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("chemin", help="Clip .mp4 à monter, ou dossier contenant plusieurs clips")
    parser.add_argument("--dossier-sortie", default="clips_montes", help="Dossier où écrire les clips montés")
    parser.add_argument("--style", default="recadrage", choices=["recadrage", "flou", "duo"],
                         help="recadrage = crop 9:16 en suivant le visage détecté (smart_reframe.py) ; "
                              "flou = vidéo entière sur fond flou ; "
                              "duo = webcam en haut, gameplay en bas (nécessite --cam)")
    parser.add_argument("--decal-x", type=float, default=0.0,
                         help="Obsolète : ignoré depuis le passage au recadrage intelligent "
                              "(le suivi de visage pilote déjà la position du cadre)")
    parser.add_argument("--cam", help="Style 'duo' : zone de la webcam dans la source, en pixels 'x,y,largeur,hauteur'")
    parser.add_argument("--smoothing", type=int, default=SMOOTHING_PAR_DEFAUT,
                         help="Style 'recadrage' : largeur (en frames) de la moyenne mobile qui lisse la "
                              "trajectoire du visage suivi (plus haut = plus stable mais plus lent à suivre "
                              "un déplacement ; plus bas = plus réactif mais peut trembler)")
    parser.add_argument("--sample-every", type=int, default=SAMPLE_EVERY_PAR_DEFAUT,
                         help="Style 'recadrage' : ne détecter le visage qu'une frame sur N (plus rapide ; "
                              "monter si le recadrage est trop lent, descendre à 1 pour un suivi plus précis)")
    parser.add_argument("--confidence", type=float, default=CONFIDENCE_PAR_DEFAUT,
                         help="Style 'recadrage' : confiance minimale (0-1) pour qu'une détection de visage "
                              "soit prise en compte (descendre si le visage n'est pas détecté)")
    parser.add_argument("--sans-sous-titres", action="store_true", help="Ne pas générer ni brûler de sous-titres")
    parser.add_argument("--sans-contexte", action="store_true",
                         help="Ne pas poser la question de contexte avant chaque clip (pas de carton d'intro) ; "
                              "utile pour un lancement non-interactif (tâche de fond, script)")
    parser.add_argument("--sans-coupe-hook", action="store_true",
                         help="Ne pas couper la mise en place avant le pic sonore (garde le clip tel quel)")
    parser.add_argument("--sans-isolation-voix", action="store_true",
                         help="Garder l'audio d'origine (avec musique de fond) au lieu d'isoler la voix "
                              "avec Demucs ; attention, la musique de fond peut déclencher une "
                              "revendication de droits d'auteur (Content ID) sur YouTube/TikTok")
    parser.add_argument("--sans-surlignage", action="store_true",
                         help="Sous-titres sans mot en cours surligné (tout le carton en blanc)")
    parser.add_argument("--sans-majuscules", action="store_true", help="Garder la casse d'origine des sous-titres")
    parser.add_argument("--taille-police", type=int, default=86, help="Taille des sous-titres (sur une image 1080x1920)")
    parser.add_argument("--police", default="Arial", help="Police des sous-titres (doit être installée sur la machine)")
    parser.add_argument("--marge-bas", type=int, default=420,
                         help="Distance des sous-titres au bas de l'image (évite l'interface TikTok)")
    parser.add_argument("--modele", default=MODELE_PAR_DEFAUT, help="Taille du modèle Whisper (tiny, base, small, medium...)")
    parser.add_argument("--langue", default=LANGUE_PAR_DEFAUT, help="Code langue de la transcription")
    parser.add_argument("--refaire", action="store_true",
                         help="Remonter les clips déjà montés et regénérer les sous-titres")
    args = parser.parse_args()

    try:
        cam = _zone_cam(args.cam) if args.cam else None
        options = dict(
            dossier_sortie=args.dossier_sortie,
            style=args.style,
            decal_x=args.decal_x,
            cam=cam,
            smoothing=args.smoothing,
            sample_every=args.sample_every,
            confidence=args.confidence,
            langue=args.langue,
            sous_titres=not args.sans_sous_titres,
            demander_contexte=not args.sans_contexte,
            couper_avant_hook=not args.sans_coupe_hook,
            isoler_voix=not args.sans_isolation_voix,
            taille_police=args.taille_police,
            police=args.police,
            marge_bas=args.marge_bas,
            majuscules=not args.sans_majuscules,
            surlignage=not args.sans_surlignage,
            refaire=args.refaire,
        )

        if os.path.isdir(args.chemin):
            produits = monter_dossier(args.chemin, modele_whisper=args.modele, **options)
            print(f"\n[OK] {len(produits)} clip(s) monté(s) dans '{args.dossier_sortie}/'.")
        else:
            resultat = monter_clip(args.chemin, modele=args.modele, **options)
            if not resultat:
                sys.exit(1)
            print(f"\n[OK] Clip monté : {resultat}")
    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
