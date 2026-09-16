"""
Pipeline principal : à partir d'un lien de VOD Twitch, produit un dossier de clips
candidats prêts à être importés dans CapCut (recadrage vertical, sous-titres, export).

Enchaîne automatiquement les 3 étapes :
  1. Téléchargement de la VOD (twitch-dl)          -> telecharger_vod.py
  2. Détection des moments forts par analyse audio  -> detecter_highlights.py
  3. Découpage en clips séparés                     -> decouper_clips.py

Usage minimal :
    python pipeline.py "https://www.twitch.tv/videos/1234567890"

Tous les réglages ont une valeur par défaut raisonnable mais sont ajustables en
ligne de commande (voir "python pipeline.py --help"). Voir aussi le README.md.
"""

import argparse
import sys

from decouper_clips import decouper_clips
from detecter_highlights import detecter_highlights
from telecharger_vod import telecharger_vod
from utils import ErreurPipeline


def main():
    parser = argparse.ArgumentParser(
        description="Pipeline complet : VOD Twitch -> clips candidats pour CapCut.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("url", help="Lien de la VOD Twitch")

    groupe_dossiers = parser.add_argument_group("Dossiers")
    groupe_dossiers.add_argument("--dossier-vods", default="vods", help="Dossier de téléchargement de la VOD")
    groupe_dossiers.add_argument("--dossier-clips", default="clips", help="Dossier de sortie des clips")

    groupe_telechargement = parser.add_argument_group("Téléchargement")
    groupe_telechargement.add_argument("--qualite", default="source",
                                        help="Qualité de téléchargement (source, 720p, 480p, audio_only...)")

    groupe_detection = parser.add_argument_group("Détection des moments forts")
    groupe_detection.add_argument("--seuil-db", type=float, default=-20.0,
                                   help="Volume (en dB) au-delà duquel une fenêtre est considérée comme un pic")
    groupe_detection.add_argument("--fenetre", type=float, default=1.0,
                                   help="Taille de la fenêtre d'analyse audio, en secondes")
    groupe_detection.add_argument("--espacement-min", type=float, default=30.0,
                                   help="Écart minimum (en secondes) entre deux pics détectés")
    groupe_detection.add_argument("--marge-avant", type=float, default=4.0,
                                   help="Marge de contexte fixe (en secondes) ajoutée avant le moment fort")
    groupe_detection.add_argument("--marge-apres", type=float, default=5.0,
                                   help="Marge de contexte fixe (en secondes) ajoutée après le moment fort")
    groupe_detection.add_argument("--marge-soutien", type=float, default=6.0,
                                   help="Écart (en dB) sous --seuil-db qui compte encore comme 'ça reste fort' : "
                                        "détermine jusqu'où le clip s'étend autour du pic (durée variable)")
    groupe_detection.add_argument("--tolerance-creux", type=float, default=3.0,
                                   help="Durée max (en secondes) d'un creux de volume toléré sans couper l'extension")
    groupe_detection.add_argument("--duree-min", type=float, default=30.0,
                                   help="Durée minimum garantie par clip")
    groupe_detection.add_argument("--duree-max", type=float, default=90.0,
                                   help="Durée maximum d'un clip (recentré sur le pic au-delà)")

    args = parser.parse_args()

    try:
        print("=== Étape 1/3 : téléchargement de la VOD ===")
        chemin_vod = telecharger_vod(args.url, args.dossier_vods, args.qualite)

        print("\n=== Étape 2/3 : détection des moments forts ===")
        moments = detecter_highlights(
            chemin_vod,
            seuil_db=args.seuil_db,
            taille_fenetre_s=args.fenetre,
            espacement_min_s=args.espacement_min,
            marge_avant_s=args.marge_avant,
            marge_apres_s=args.marge_apres,
            marge_soutien_db=args.marge_soutien,
            tolerance_creux_s=args.tolerance_creux,
            duree_min_s=args.duree_min,
            duree_max_s=args.duree_max,
            fichier_sortie="highlights.json",
        )

        if not moments:
            print("\n[!] Pipeline terminé sans clip généré.")
            print("    Essaie de relancer avec un seuil plus sensible, ex : --seuil-db -28")
            sys.exit(0)

        print("\n=== Étape 3/3 : découpage des clips ===")
        decouper_clips(chemin_vod, moments, args.dossier_clips)

        print(f"\n[OK] Pipeline terminé ! Clips prêts dans le dossier '{args.dossier_clips}/'.")
        print("     Importe-les dans CapCut pour le recadrage vertical, les sous-titres et l'export.")

    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n[!] Interrompu par l'utilisateur.")
        sys.exit(130)


if __name__ == "__main__":
    main()
