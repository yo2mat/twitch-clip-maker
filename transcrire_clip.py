"""
Transcrit l'audio d'un clip en texte avec Whisper (reconnaissance vocale gratuite
et open-source, qui tourne 100% en local sur ta machine — rien n'est envoyé en ligne).

Sert à savoir ce qui se dit dans un clip sans avoir à le décrire soi-même, pour
ensuite en tirer un titre + des hashtags TikTok/YouTube Shorts.

Usage sur un seul clip :
    python transcrire_clip.py "clip fini/clip_01_00h12m34s.mp4"

Usage sur tout un dossier (transcrit tous les .mp4, saute ceux déjà faits) :
    python transcrire_clip.py "clip fini"

Au tout premier lancement, le modèle Whisper est téléchargé automatiquement en
local (quelques centaines de Mo, une seule fois, mis en cache ensuite).
"""

import argparse
import glob
import os
import sys

from utils import ErreurPipeline, verifier_ffmpeg

MODELE_PAR_DEFAUT = "small"
LANGUE_PAR_DEFAUT = "fr"


def _charger_modele(modele):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ErreurPipeline(
            "Le paquet 'faster-whisper' n'est pas installé.\n"
            "Installe-le avec la commande :\n"
            "    python -m pip install --user faster-whisper"
        )

    print(f"[i] Chargement du modèle Whisper '{modele}' (téléchargé automatiquement au premier lancement)...")
    return WhisperModel(modele, device="cpu", compute_type="int8")


def transcrire(chemin_clip, modele=None, langue=LANGUE_PAR_DEFAUT):
    """Transcrit un fichier vidéo/audio et retourne le texte complet (une seule chaîne)."""
    verifier_ffmpeg()

    if not os.path.exists(chemin_clip):
        raise ErreurPipeline(f"Fichier introuvable : {chemin_clip}")

    if modele is None:
        modele = _charger_modele(MODELE_PAR_DEFAUT)
    elif isinstance(modele, str):
        modele = _charger_modele(modele)

    print(f"[i] Transcription de {os.path.basename(chemin_clip)}...")
    segments, _info = modele.transcribe(chemin_clip, language=langue, beam_size=5)
    texte = " ".join(segment.text.strip() for segment in segments).strip()
    return texte


def transcrire_dossier(dossier, modele_nom=MODELE_PAR_DEFAUT, langue=LANGUE_PAR_DEFAUT):
    """
    Transcrit tous les .mp4 d'un dossier. Sauvegarde chaque transcription dans un
    .txt à côté du clip, et saute les clips déjà transcrits (le .txt existe déjà).
    Retourne un dict {chemin_clip: texte}.
    """
    clips = sorted(glob.glob(os.path.join(dossier, "*.mp4")))
    if not clips:
        print(f"[!] Aucun fichier .mp4 trouvé dans '{dossier}'.")
        return {}

    modele = None
    resultats = {}

    for chemin_clip in clips:
        chemin_txt = os.path.splitext(chemin_clip)[0] + ".txt"

        if os.path.exists(chemin_txt):
            print(f"[i] {os.path.basename(chemin_clip)} déjà transcrit, ignoré.")
            with open(chemin_txt, "r", encoding="utf-8") as f:
                resultats[chemin_clip] = f.read()
            continue

        if modele is None:
            modele = _charger_modele(modele_nom)

        texte = transcrire(chemin_clip, modele, langue)
        with open(chemin_txt, "w", encoding="utf-8") as f:
            f.write(texte)

        resultats[chemin_clip] = texte
        print(f"    -> {texte[:100]}{'...' if len(texte) > 100 else ''}")

    return resultats


def main():
    parser = argparse.ArgumentParser(
        description="Transcrit l'audio d'un clip (ou d'un dossier de clips) avec Whisper (local, gratuit)."
    )
    parser.add_argument("chemin", help="Fichier vidéo à transcrire, ou dossier contenant plusieurs .mp4")
    parser.add_argument("--modele", default=MODELE_PAR_DEFAUT,
                         help="Taille du modèle Whisper : tiny, base, small, medium... (défaut: small)")
    parser.add_argument("--langue", default=LANGUE_PAR_DEFAUT, help="Code langue (défaut: fr)")
    args = parser.parse_args()

    try:
        if os.path.isdir(args.chemin):
            resultats = transcrire_dossier(args.chemin, args.modele, args.langue)
            print(f"\n[OK] {len(resultats)} clip(s) transcrit(s) (fichiers .txt créés à côté de chaque clip).")
        else:
            texte = transcrire(args.chemin, args.modele, args.langue)
            chemin_txt = os.path.splitext(args.chemin)[0] + ".txt"
            with open(chemin_txt, "w", encoding="utf-8") as f:
                f.write(texte)
            print("\n=== Transcription ===")
            print(texte if texte else "(aucun texte détecté)")
            print(f"\n[OK] Sauvegardé dans {chemin_txt}")
    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
