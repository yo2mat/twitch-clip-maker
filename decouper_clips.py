"""
Étape 3 : découpage de la VOD en clips séparés, à partir d'une liste d'intervalles,
avec ffmpeg (copie directe des flux : rapide, pas de ré-encodage sauf si nécessaire).

Utilisable seul :
    python decouper_clips.py vods/vod.mp4 highlights.json --dossier-sortie clips

Ou importé par pipeline.py via decouper_clips().
"""

import argparse
import json
import os
import subprocess
import sys

from utils import ErreurPipeline, formater_duree_ffmpeg, formater_horodatage_fichier, verifier_ffmpeg


def _decouper_un_clip(ffmpeg, chemin_video, debut, duree, chemin_sortie):
    """Découpe un seul clip. Essaie d'abord une copie directe des flux (rapide),
    puis se rabat sur un ré-encodage si la copie échoue (arrive parfois selon le format source)."""
    commande_copie = [
        ffmpeg, "-y",
        "-ss", formater_duree_ffmpeg(debut),
        "-i", chemin_video,
        "-t", formater_duree_ffmpeg(duree),
        "-c", "copy",
        "-avoid_negative_ts", "make_zero",
        chemin_sortie,
    ]
    resultat = subprocess.run(commande_copie, capture_output=True, text=True)
    if resultat.returncode == 0 and os.path.exists(chemin_sortie):
        return True, resultat

    commande_reencodage = [
        ffmpeg, "-y",
        "-ss", formater_duree_ffmpeg(debut),
        "-i", chemin_video,
        "-t", formater_duree_ffmpeg(duree),
        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
        chemin_sortie,
    ]
    resultat = subprocess.run(commande_reencodage, capture_output=True, text=True)
    return (resultat.returncode == 0 and os.path.exists(chemin_sortie)), resultat


def decouper_clips(chemin_video, moments, dossier_sortie="clips"):
    """
    Découpe `chemin_video` selon la liste `moments` (dicts avec les clés "debut"/"fin" en secondes).
    Crée un fichier clip_NN_HHhMMmSSs.mp4 par moment dans `dossier_sortie`.
    Retourne la liste des chemins de fichiers créés avec succès.
    """
    if not os.path.exists(chemin_video):
        raise ErreurPipeline(f"Fichier vidéo introuvable : {chemin_video}")

    ffmpeg, _ = verifier_ffmpeg()

    if not moments:
        print("[!] Aucun moment à découper.")
        return []

    os.makedirs(dossier_sortie, exist_ok=True)
    chemins_crees = []

    for i, moment in enumerate(moments, start=1):
        debut, fin = float(moment["debut"]), float(moment["fin"])
        duree = fin - debut
        if duree <= 0:
            print(f"[!] Moment {i} ignoré (durée invalide : {duree}s)")
            continue

        horodatage = formater_horodatage_fichier(debut)
        nom_fichier = f"clip_{i:02d}_{horodatage}.mp4"
        chemin_sortie = os.path.join(dossier_sortie, nom_fichier)

        print(f"[i] Découpage {i}/{len(moments)} -> {nom_fichier} ({duree:.0f}s)")
        ok, resultat = _decouper_un_clip(ffmpeg, chemin_video, debut, duree, chemin_sortie)

        if not ok:
            print(f"[ERREUR] Impossible de créer {nom_fichier}.\nDétail ffmpeg :\n{resultat.stderr[-1000:]}")
            continue

        chemins_crees.append(chemin_sortie)

    print(f"[OK] {len(chemins_crees)}/{len(moments)} clip(s) créé(s) dans '{dossier_sortie}/'.")
    return chemins_crees


def main():
    parser = argparse.ArgumentParser(description="Découpe une vidéo en clips à partir d'un fichier de timestamps JSON.")
    parser.add_argument("video", help="Chemin de la vidéo source à découper")
    parser.add_argument("timestamps", help="Fichier JSON produit par detecter_highlights.py")
    parser.add_argument("--dossier-sortie", default="clips", help="Dossier de sortie des clips (défaut: clips)")
    args = parser.parse_args()

    try:
        with open(args.timestamps, "r", encoding="utf-8") as f:
            moments = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"[ERREUR] Impossible de lire '{args.timestamps}' : {e}")
        sys.exit(1)

    try:
        decouper_clips(args.video, moments, args.dossier_sortie)
    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
