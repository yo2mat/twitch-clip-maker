"""
Étape 1 : téléchargement d'une VOD Twitch avec twitch-dl (100% gratuit, local).

Utilisable seul :
    python telecharger_vod.py "https://www.twitch.tv/videos/1234567890"

Ou importé par pipeline.py via la fonction telecharger_vod().
"""

import argparse
import glob
import os
import subprocess
import sys

from utils import ErreurPipeline, verifier_ffmpeg


def verifier_twitch_dl():
    """
    S'assure que le paquet Python 'twitch-dl' est installé.
    Si besoin, l'installe automatiquement (pip install, local, gratuit) comme demandé.
    """
    verification = subprocess.run(
        [sys.executable, "-m", "twitchdl", "--version"],
        capture_output=True, text=True,
    )
    if verification.returncode == 0:
        return

    print("[i] twitch-dl n'est pas installé, installation automatique en cours (pip)...")
    installation = subprocess.run([sys.executable, "-m", "pip", "install", "--user", "twitch-dl"])
    if installation.returncode != 0:
        raise ErreurPipeline(
            "Impossible d'installer twitch-dl automatiquement.\n"
            "Installe-le manuellement avec la commande :\n"
            "    python -m pip install --user twitch-dl"
        )

    verification = subprocess.run(
        [sys.executable, "-m", "twitchdl", "--version"],
        capture_output=True, text=True,
    )
    if verification.returncode != 0:
        raise ErreurPipeline(
            "twitch-dl a été installé mais ne se lance pas correctement.\n"
            f"Détail : {verification.stderr}"
        )
    print("[OK] twitch-dl installé.")


def _dossier_cache_segments(dossier_sortie):
    """
    Modèle de chemin pour le cache des segments vidéo temporaires, PLACÉ DANS LE PROJET
    plutôt que dans AppData\\Local.

    Pourquoi : ce Python est installé depuis le Microsoft Store, ce qui fait que Windows
    redirige silencieusement (virtualise) tout ce qu'il écrit sous AppData\\Local vers un
    dossier privé propre à l'application. twitch-dl (qui tourne avec ce Python) voit donc
    ses propres fichiers là-bas, mais ffmpeg (un programme classique, non issu du Store)
    regarde au véritable emplacement AppData\\Local et n'y trouve rien : d'où l'erreur
    "No such file or directory" bien que les fichiers existent "quelque part". En utilisant
    un dossier dans le projet (non concerné par cette virtualisation), Python et ffmpeg
    voient exactement les mêmes fichiers.
    """
    return os.path.join(os.path.abspath(dossier_sortie), "_cache_segments", "{id}", "{quality}")


def _telecharger_assemblage_normal(url, qualite, modele_sortie, chemin_final, dossier_cache):
    """Tentative standard : twitch-dl télécharge les segments et les assemble lui-même via ffmpeg."""
    commande = [
        sys.executable, "-m", "twitchdl", "download",
        url,
        "-q", qualite,
        "-o", modele_sortie,
        "--cache-dir", dossier_cache,
        "--overwrite",
    ]
    # Pas de capture_output ici : on laisse twitch-dl afficher sa barre de progression en direct.
    subprocess.run(commande)
    return os.path.exists(chemin_final)


def _trouver_dossier_cache_peuple(url, dossier_sortie):
    """
    Retrouve le dossier où twitch-dl a mis en cache les segments vidéo déjà téléchargés
    pour cette VOD (il n'est supprimé qu'après un assemblage réussi, donc il est encore
    là si l'assemblage a échoué).
    """
    from twitchdl.utils import parse_video_identifier

    video_id = parse_video_identifier(url)
    if not video_id:
        return None

    motif = os.path.join(os.path.abspath(dossier_sortie), "_cache_segments", video_id, "*")
    dossiers = [d for d in glob.glob(motif) if os.path.isdir(d)]
    if not dossiers:
        return None
    # S'il y a plusieurs qualités en cache (essais précédents), on prend la plus récente.
    return max(dossiers, key=os.path.getmtime)


def _assembler_segments_avec_ffmpeg(segments, chemin_final):
    """Assemble une liste de segments .ts (déjà triés chronologiquement) en un .mp4, avec ffmpeg."""
    ffmpeg, _ = verifier_ffmpeg()
    dossier_sortie = os.path.dirname(chemin_final) or "."
    liste_path = os.path.join(dossier_sortie, "_segments_a_assembler.txt")

    def ecrire_liste():
        with open(liste_path, "w", encoding="utf-8") as f:
            for segment in segments:
                chemin_absolu = os.path.abspath(segment).replace("'", "'\\''")
                f.write(f"file '{chemin_absolu}'\n")

    ecrire_liste()
    commande = [
        ffmpeg, "-y",
        "-f", "concat", "-safe", "0",
        "-i", liste_path,
        "-c", "copy",
        chemin_final,
    ]
    resultat = subprocess.run(commande, capture_output=True, text=True)

    if resultat.returncode != 0 or not os.path.exists(chemin_final):
        # Sur certains flux, l'audio a besoin d'être reformaté pour rentrer dans un .mp4.
        ecrire_liste()
        commande = [
            ffmpeg, "-y",
            "-f", "concat", "-safe", "0",
            "-i", liste_path,
            "-c", "copy", "-bsf:a", "aac_adtstoasc",
            chemin_final,
        ]
        resultat = subprocess.run(commande, capture_output=True, text=True)

    os.remove(liste_path)
    succes = resultat.returncode == 0 and os.path.exists(chemin_final)

    if not succes:
        print("[!] Détail de l'erreur ffmpeg lors de l'assemblage :")
        print(resultat.stderr[-2000:] if resultat.stderr else "(aucune sortie ffmpeg)")

    return succes


def _telecharger_assemblage_secours(url, dossier_sortie, chemin_final):
    """
    Solution de repli utilisée quand l'assemblage standard de twitch-dl échoue
    (message "Joining files failed"). Ça arrive surtout quand certains segments n'ont
    pas pu être téléchargés (coupure réseau, segments manquants côté Twitch pendant
    les coupures pub...).

    Plutôt que de redemander à twitch-dl (dont l'option --concat plante sur Windows),
    on récupère directement les segments .ts déjà téléchargés dans son cache et on les
    assemble nous-mêmes avec ffmpeg. Les segments manquants sont simplement ignorés :
    mieux vaut un clip avec un petit saut qu'aucun clip du tout.
    """
    dossier_cache = _trouver_dossier_cache_peuple(url, dossier_sortie)
    if not dossier_cache:
        return False

    segments = sorted(glob.glob(os.path.join(dossier_cache, "*.ts")))
    if not segments:
        return False

    print(f"[i] {len(segments)} segment(s) vidéo récupéré(s) depuis le cache de twitch-dl.")
    print("[i] Assemblage avec ffmpeg en cours...")

    return _assembler_segments_avec_ffmpeg(segments, chemin_final)


def telecharger_vod(url, dossier_sortie="vods", qualite="source"):
    """
    Télécharge la VOD `url` dans `dossier_sortie/vod.mp4`.
    Retourne le chemin complet du fichier téléchargé.
    Lève ErreurPipeline avec un message clair en cas d'échec (VOD introuvable, expirée, etc.)
    """
    verifier_ffmpeg()
    verifier_twitch_dl()

    os.makedirs(dossier_sortie, exist_ok=True)
    modele_sortie = os.path.join(dossier_sortie, "vod.{format}")
    chemin_final = os.path.join(dossier_sortie, "vod.mp4")

    if os.path.exists(chemin_final):
        print(
            f"[i] {chemin_final} existe déjà, téléchargement ignoré.\n"
            "    (supprime ce fichier si tu veux forcer un nouveau téléchargement)"
        )
        return chemin_final

    print(f"[i] Téléchargement de la VOD (qualité: {qualite}) vers {chemin_final} ...")

    dossier_cache = _dossier_cache_segments(dossier_sortie)
    reussi = _telecharger_assemblage_normal(url, qualite, modele_sortie, chemin_final, dossier_cache)

    if not reussi:
        print(
            "\n[!] L'assemblage standard a échoué (problème connu de twitch-dl sur "
            "certaines VODs, souvent les plus longues).\n"
            "[i] Nouvelle tentative avec une méthode d'assemblage alternative..."
        )
        reussi = _telecharger_assemblage_secours(url, dossier_sortie, chemin_final)

    if not reussi:
        raise ErreurPipeline(
            "Le téléchargement a échoué : aucun fichier vidéo n'a été produit, même après\n"
            "une tentative avec une méthode d'assemblage alternative.\n"
            "Causes possibles :\n"
            "  - le lien de la VOD est incorrect ou incomplet\n"
            "  - la VOD n'existe plus (les VODs Twitch expirent après un certain temps\n"
            "    si tu n'es pas partenaire/affilié Twitch Turbo)\n"
            "  - la VOD est réservée aux abonnés (nécessite un jeton d'authentification,\n"
            "    non géré par ce pipeline)\n"
            "  - coupure réseau pendant le téléchargement : relance simplement la commande,\n"
            "    les segments déjà téléchargés seront réutilisés\n"
            "Relis le message affiché par twitch-dl ci-dessus pour plus de détails."
        )

    print(f"[OK] VOD téléchargée : {chemin_final}")
    return chemin_final


def main():
    parser = argparse.ArgumentParser(description="Télécharge une VOD Twitch avec twitch-dl.")
    parser.add_argument("url", help="Lien de la VOD Twitch (ex: https://www.twitch.tv/videos/1234567890)")
    parser.add_argument("--dossier-sortie", default="vods", help="Dossier où enregistrer la VOD (défaut: vods)")
    parser.add_argument(
        "--qualite", default="source",
        help="Qualité vidéo : source, 720p, 480p, audio_only... (défaut: source)",
    )
    args = parser.parse_args()

    try:
        telecharger_vod(args.url, args.dossier_sortie, args.qualite)
    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
