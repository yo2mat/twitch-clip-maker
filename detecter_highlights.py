"""
Étape 2 : détection des moments forts par analyse audio (pics de volume) avec ffmpeg.

Principe :
  1. ffmpeg mesure le niveau sonore (RMS, en dB) sur des fenêtres de durée fixe
     (ex: 1 seconde) tout au long de la VOD, via le filtre audio "astats".
  2. Toute fenêtre dont le niveau dépasse le seuil configuré (--seuil-db) devient
     une "candidate" (rire, cri, moment intense...).
  3. Parmi les candidates, on garde les pics les plus forts en respectant un
     espacement minimum entre eux (--espacement-min), pour éviter de garder
     plusieurs fois le même moment.
  4. Pour chaque pic gardé, on définit un clip = [pic - marge_avant, pic + marge_apres].
     Les clips qui se chevauchent sont fusionnés en un seul.

Utilisable seul :
    python detecter_highlights.py vods/vod.mp4 --sortie highlights.json

Ou importé par pipeline.py via detecter_highlights().
"""

import argparse
import json
import re
import subprocess
import sys

from utils import ErreurPipeline, formater_duree_ffmpeg, verifier_ffmpeg

MOTIF_TEMPS = re.compile(r"pts_time:(?P<temps>[\d.]+)")
MOTIF_RMS = re.compile(r"lavfi\.astats\.Overall\.RMS_level=(?P<valeur>-?[\d.]+|-inf)")

FREQUENCE_ECHANTILLONNAGE = 44100  # Hz, fréquence fixe utilisée pour l'analyse audio


def _duree_video(chemin_video):
    """Retourne la durée totale de la vidéo en secondes, via ffprobe."""
    _, ffprobe = verifier_ffmpeg()
    commande = [
        ffprobe, "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        chemin_video,
    ]
    resultat = subprocess.run(commande, capture_output=True, text=True)
    try:
        return float(resultat.stdout.strip())
    except ValueError:
        raise ErreurPipeline(
            f"Impossible de lire la durée de la vidéo avec ffprobe.\n"
            f"Le fichier '{chemin_video}' est-il bien une vidéo valide ?\n"
            f"Détail ffprobe : {resultat.stderr.strip()}"
        )


def _mesurer_volume_par_fenetre(chemin_video, taille_fenetre_s):
    """
    Lance ffmpeg pour mesurer le niveau RMS (en dB) de l'audio sur des fenêtres
    successives de `taille_fenetre_s` secondes.
    Retourne une liste de tuples (temps_en_secondes, niveau_rms_db).
    """
    ffmpeg, _ = verifier_ffmpeg()
    echantillons_par_fenetre = max(1, int(FREQUENCE_ECHANTILLONNAGE * taille_fenetre_s))

    # asetnsamples : découpe l'audio en blocs de N échantillons = nos fenêtres d'analyse
    # astats reset=1 : recalcule les statistiques à chaque bloc (pas de moyenne cumulée)
    # ametadata print : affiche le RMS de chaque bloc sur la sortie standard
    filtre_audio = (
        f"asetnsamples=n={echantillons_par_fenetre},"
        "astats=metadata=1:reset=1,"
        "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-"
    )

    commande = [
        ffmpeg, "-i", chemin_video,
        "-vn", "-ac", "1", "-ar", str(FREQUENCE_ECHANTILLONNAGE),  # audio seul, mono -> analyse rapide
        "-af", filtre_audio,
        "-f", "null", "-",
    ]

    print("[i] Analyse audio en cours (cela peut prendre un moment sur une longue VOD)...")
    processus = subprocess.run(commande, capture_output=True, text=True)

    points = []
    temps_courant = None
    for ligne in processus.stdout.splitlines():
        m_temps = MOTIF_TEMPS.search(ligne)
        if m_temps:
            temps_courant = float(m_temps.group("temps"))
            continue
        m_rms = MOTIF_RMS.search(ligne)
        if m_rms and temps_courant is not None:
            valeur = m_rms.group("valeur")
            db = -100.0 if valeur == "-inf" else float(valeur)
            points.append((temps_courant, db))
            temps_courant = None

    if not points:
        raise ErreurPipeline(
            "L'analyse audio n'a produit aucune donnée exploitable.\n"
            "Vérifie que le fichier vidéo contient bien une piste audio.\n"
            f"Sortie ffmpeg (fin) :\n{processus.stderr[-2000:]}"
        )

    return points


def _selectionner_pics(points, seuil_db, espacement_min_s):
    """
    Sélectionne les pics de volume :
    - garde uniquement les fenêtres dont le niveau dépasse `seuil_db`
    - les trie du plus fort au plus faible, puis les accepte un par un tant qu'ils
      restent à au moins `espacement_min_s` de tous les pics déjà acceptés
      (= suppression des quasi-doublons, en gardant toujours le plus fort des deux)
    Retourne la liste des temps de pics (secondes), triée chronologiquement.
    """
    candidats = [(t, db) for t, db in points if db >= seuil_db]
    candidats.sort(key=lambda item: item[1], reverse=True)

    pics_gardes = []
    for temps, _db in candidats:
        if all(abs(temps - t_existant) >= espacement_min_s for t_existant in pics_gardes):
            pics_gardes.append(temps)

    return sorted(pics_gardes)


def _construire_intervalles(pics, marge_avant_s, marge_apres_s, duree_totale_s):
    """Transforme chaque pic en intervalle [debut, fin], puis fusionne les intervalles qui se chevauchent."""
    intervalles = []
    for pic in pics:
        debut = max(0.0, pic - marge_avant_s)
        fin = min(duree_totale_s, pic + marge_apres_s)
        intervalles.append([debut, fin])

    intervalles.sort(key=lambda i: i[0])
    fusionnes = []
    for debut, fin in intervalles:
        if fusionnes and debut <= fusionnes[-1][1]:
            fusionnes[-1][1] = max(fusionnes[-1][1], fin)
        else:
            fusionnes.append([debut, fin])
    return fusionnes


def detecter_highlights(chemin_video, seuil_db=-20.0, taille_fenetre_s=1.0,
                         espacement_min_s=30.0, marge_avant_s=5.0, marge_apres_s=25.0,
                         fichier_sortie=None):
    """
    Analyse `chemin_video` et retourne la liste des moments forts sous forme de
    dicts {"debut": ..., "fin": ...} (secondes). Écrit aussi le résultat en JSON
    dans `fichier_sortie` si un chemin est fourni.
    """
    print(f"[i] Vidéo : {chemin_video}")
    print(f"[i] Réglages : seuil={seuil_db}dB  fenêtre={taille_fenetre_s}s  "
          f"espacement_min={espacement_min_s}s  marges=-{marge_avant_s}s/+{marge_apres_s}s")

    duree = _duree_video(chemin_video)
    points = _mesurer_volume_par_fenetre(chemin_video, taille_fenetre_s)
    pics = _selectionner_pics(points, seuil_db, espacement_min_s)

    if not pics:
        print(
            "[!] Aucun pic détecté avec ces réglages.\n"
            "    Essaie de baisser --seuil-db (ex: passer de -20 à -25 ou -30) pour être moins strict."
        )
        if fichier_sortie:
            with open(fichier_sortie, "w", encoding="utf-8") as f:
                json.dump([], f)
        return []

    moments = [{"debut": d, "fin": f} for d, f in _construire_intervalles(pics, marge_avant_s, marge_apres_s, duree)]

    print(f"[OK] {len(moments)} moment(s) fort(s) détecté(s) sur {len(pics)} pic(s) audio.")
    for i, m in enumerate(moments, start=1):
        print(f"     clip {i:02d} : {formater_duree_ffmpeg(m['debut'])} -> {formater_duree_ffmpeg(m['fin'])}")

    if fichier_sortie:
        with open(fichier_sortie, "w", encoding="utf-8") as f:
            json.dump(moments, f, indent=2, ensure_ascii=False)
        print(f"[i] Timestamps enregistrés dans {fichier_sortie}")

    return moments


def main():
    parser = argparse.ArgumentParser(
        description="Détecte les moments forts d'une VOD par analyse des pics de volume audio.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("video", help="Chemin du fichier vidéo à analyser")
    parser.add_argument("--seuil-db", type=float, default=-20.0,
                         help="Niveau audio (en dB) au-delà duquel une fenêtre est considérée comme un pic")
    parser.add_argument("--fenetre", type=float, default=1.0,
                         help="Taille de la fenêtre d'analyse, en secondes")
    parser.add_argument("--espacement-min", type=float, default=30.0,
                         help="Écart minimum (en secondes) entre deux pics détectés")
    parser.add_argument("--marge-avant", type=float, default=5.0,
                         help="Marge (en secondes) gardée avant chaque pic")
    parser.add_argument("--marge-apres", type=float, default=25.0,
                         help="Marge (en secondes) gardée après chaque pic")
    parser.add_argument("--sortie", default="highlights.json",
                         help="Fichier JSON dans lequel écrire les timestamps détectés")
    args = parser.parse_args()

    try:
        detecter_highlights(
            args.video,
            seuil_db=args.seuil_db,
            taille_fenetre_s=args.fenetre,
            espacement_min_s=args.espacement_min,
            marge_avant_s=args.marge_avant,
            marge_apres_s=args.marge_apres,
            fichier_sortie=args.sortie,
        )
    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
