"""
Fonctions utilitaires partagées par les scripts du pipeline :
- vérification des dépendances (ffmpeg, ffprobe)
- petits helpers de formatage de temps utilisés pour les commandes ffmpeg et les noms de fichiers
"""

import glob
import os
import shutil
import sys


class ErreurPipeline(Exception):
    """Erreur volontairement levée par le pipeline, avec un message clair destiné à l'utilisateur."""
    pass


def _chemins_secours_windows(nom_exe):
    """
    Cherche l'exécutable à des emplacements Windows courants si le PATH n'est pas encore à jour
    (typiquement juste après une installation via winget, avant d'avoir redémarré le terminal).
    """
    motifs = [
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages") + rf"\**\{nom_exe}.exe",
        os.path.expandvars(r"%ProgramFiles%\ffmpeg\bin") + f"\\{nom_exe}.exe",
        os.path.expandvars(r"%ProgramFiles(x86)%\ffmpeg\bin") + f"\\{nom_exe}.exe",
        rf"C:\ffmpeg\bin\{nom_exe}.exe",
    ]
    for motif in motifs:
        trouves = glob.glob(motif, recursive=True)
        if trouves:
            return trouves[0]
    return None


def trouver_executable(nom):
    """Trouve un exécutable dans le PATH, avec repli sur quelques emplacements Windows courants."""
    chemin = shutil.which(nom)
    if chemin:
        return chemin
    if sys.platform == "win32":
        return _chemins_secours_windows(nom)
    return None


def verifier_ffmpeg():
    """
    Vérifie que ffmpeg et ffprobe sont disponibles.
    Retourne (chemin_ffmpeg, chemin_ffprobe) ou lève ErreurPipeline avec des instructions claires.
    """
    ffmpeg = trouver_executable("ffmpeg")
    ffprobe = trouver_executable("ffprobe")
    if not ffmpeg or not ffprobe:
        raise ErreurPipeline(
            "ffmpeg (et/ou ffprobe) est introuvable sur cette machine.\n"
            "Ce sont des outils indispensables pour télécharger et découper les vidéos.\n\n"
            "Installation recommandée (Windows, via winget) :\n"
            "    winget install --id Gyan.FFmpeg -e\n\n"
            "Ensuite, ferme et rouvre ton terminal (le PATH doit être rechargé), puis relance le pipeline.\n"
            "Autre solution : télécharger ffmpeg manuellement sur https://ffmpeg.org/download.html\n"
            "et l'ajouter au PATH."
        )
    return ffmpeg, ffprobe


# Repli si `pip install demucs` a échoué dans l'environnement principal : sous Windows,
# le Python du Microsoft Store installe dans un chemin déjà long, et les fichiers internes
# de Torch peuvent dépasser la limite de longueur de chemin (WinError 206). La solution qui
# marche à coup sûr est un venv dédié à la racine du disque :
#     python -m venv C:\venv-clipmaker
#     C:\venv-clipmaker\Scripts\pip install demucs
CHEMIN_DEMUCS_REPLI = r"C:\venv-clipmaker\Scripts\demucs.exe"


def trouver_demucs():
    """Trouve l'exécutable demucs (isolation voix/musique), avec repli sur un venv dédié
    si l'installation a échoué dans l'environnement principal. Retourne None si absent."""
    chemin = trouver_executable("demucs")
    if chemin:
        return chemin
    return CHEMIN_DEMUCS_REPLI if os.path.exists(CHEMIN_DEMUCS_REPLI) else None


def formater_horodatage_fichier(secondes):
    """12345.6 -> '03h25m45s' (utilisé pour nommer les fichiers de clips)"""
    secondes = max(0, int(secondes))
    h = secondes // 3600
    m = (secondes % 3600) // 60
    s = secondes % 60
    return f"{h:02d}h{m:02d}m{s:02d}s"


def formater_duree_ffmpeg(secondes):
    """12345.6 -> '03:25:45.600' (format accepté par les options -ss/-t de ffmpeg)"""
    secondes = max(0.0, secondes)
    h = int(secondes // 3600)
    m = int((secondes % 3600) // 60)
    s = secondes % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"
