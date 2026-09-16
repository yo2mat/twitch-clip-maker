"""
Recadrage vertical intelligent : transforme un clip en 9:16 en suivant le
visage détecté (MediaPipe Face Detection) au lieu d'un crop fixe/centré,
avec un lissage de la trajectoire pour éviter les saccades quand le visage
bouge vite ou qu'une détection est bruitée.

Utilisable seul :
    python smart_reframe.py clips/clip_01_00h03m51s.mp4 clips/clip_01_00h03m51s_recadre.mp4

Ou importé par monter_clip.py via recadrer_intelligent(), qui l'utilise comme
étape de recadrage avant la génération des sous-titres.

Principe :
  1. Une frame sur N (--sample-every) est passée à MediaPipe pour détecter le
     visage le plus confiant (détecter à chaque frame serait inutilement
     lent : un visage ne bouge pas assez vite pour le justifier).
  2. Entre deux échantillons, la dernière position connue est conservée (pas
     de détection sur un échantillon = la fenêtre ne bouge pas).
  3. La trajectoire du centre du visage est lissée par une moyenne mobile de
     largeur --smoothing frames, pour absorber les à-coups.
  4. Chaque frame est recadrée sur une fenêtre 9:16 (largeur = hauteur de la
     source, comme l'ancien crop fixe) centrée sur la position lissée, la
     fenêtre étant toujours clampée pour rester dans l'image.
  5. Si aucun visage n'est détecté sur tout le clip, la fenêtre reste centrée
     par défaut : comportement identique à l'ancien recadrage fixe.

L'audio d'origine est remuxé tel quel sur la vidéo recadrée : ce script ne
touche pas au son.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from utils import ErreurPipeline, verifier_ffmpeg

LARGEUR_PAR_DEFAUT = 1080
HAUTEUR_PAR_DEFAUT = 1920

SMOOTHING_PAR_DEFAUT = 15
SAMPLE_EVERY_PAR_DEFAUT = 2
CONFIDENCE_PAR_DEFAUT = 0.5

# Modèle officiel MediaPipe (API Tasks, ~230 Ko) : mediapipe >= 0.10 a retiré l'ancienne
# API mp.solutions.face_detection au profit de cette API à base de modèle téléchargé.
URL_MODELE_VISAGE = (
    "https://storage.googleapis.com/mediapipe-models/face_detector/"
    "blaze_face_short_range/float16/latest/blaze_face_short_range.tflite"
)
CHEMIN_CACHE_MODELE = os.path.join(
    os.path.expanduser("~"), ".cache", "clip_maker", "blaze_face_short_range.tflite"
)


def verifier_dependances_recadrage():
    """
    S'assure que opencv-python, mediapipe et numpy sont installés.
    Si besoin, les installe automatiquement (pip, en local, gratuit), comme demandé.
    Retourne les modules importés (cv2, mediapipe, numpy).
    """
    try:
        import cv2
        import mediapipe as mp
        import numpy as np
        return cv2, mp, np
    except ImportError:
        pass

    print("[i] opencv-python / mediapipe / numpy manquants, installation automatique en cours (pip)...")
    installation = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--user", "opencv-python", "mediapipe", "numpy"]
    )
    if installation.returncode != 0:
        raise ErreurPipeline(
            "Impossible d'installer automatiquement opencv-python / mediapipe / numpy.\n"
            "Installe-les manuellement avec la commande :\n"
            "    python -m pip install --user opencv-python mediapipe numpy"
        )

    try:
        import cv2
        import mediapipe as mp
        import numpy as np
        return cv2, mp, np
    except ImportError as e:
        raise ErreurPipeline(
            "opencv-python / mediapipe / numpy ont été installés mais ne se chargent pas correctement.\n"
            f"Détail : {e}"
        )


def _telecharger_modele_visage():
    """Télécharge (une seule fois, mis en cache dans ~/.cache/clip_maker) le modèle MediaPipe
    de détection de visage, et retourne son chemin local."""
    if os.path.exists(CHEMIN_CACHE_MODELE):
        return CHEMIN_CACHE_MODELE

    print("[i] Téléchargement du modèle MediaPipe de détection de visage (une seule fois, ~230 Ko)...")
    os.makedirs(os.path.dirname(CHEMIN_CACHE_MODELE), exist_ok=True)
    try:
        urllib.request.urlretrieve(URL_MODELE_VISAGE, CHEMIN_CACHE_MODELE)
    except (urllib.error.URLError, OSError) as e:
        raise ErreurPipeline(
            "Impossible de télécharger le modèle MediaPipe de détection de visage.\n"
            f"URL : {URL_MODELE_VISAGE}\nDétail : {e}\n"
            "Vérifie ta connexion internet, ou télécharge-le manuellement à cette adresse "
            f"et place-le dans : {CHEMIN_CACHE_MODELE}"
        )
    return CHEMIN_CACHE_MODELE


def _creer_detecteur_visage(mp, confidence):
    """Crée un détecteur de visage MediaPipe (API Tasks), modèle téléchargé/mis en cache si besoin."""
    from mediapipe.tasks.python import vision, BaseOptions

    chemin_modele = _telecharger_modele_visage()
    options = vision.FaceDetectorOptions(
        base_options=BaseOptions(model_asset_path=chemin_modele),
        min_detection_confidence=confidence,
    )
    return vision.FaceDetector.create_from_options(options)


def _centre_visage_le_plus_confiant(cv2, mp, detecteur, frame):
    """Retourne le centre X (en pixels) du visage le plus confiant dans `frame` (BGR, OpenCV), ou None si rien détecté."""
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    image_mp = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
    resultat = detecteur.detect(image_mp)
    if not resultat.detections:
        return None
    meilleure = max(
        resultat.detections,
        key=lambda d: d.categories[0].score if d.categories else 0.0,
    )
    boite = meilleure.bounding_box
    return boite.origin_x + boite.width / 2


def _detecter_trajectoire(cv2, mp, chemin_entree, sample_every, confidence):
    """
    Parcourt la vidéo une première fois pour repérer, frame par frame, le centre X du
    visage suivi (position maintenue entre deux échantillons).
    Retourne (centres, nb_frames, nb_echantillons_avec_visage, largeur, hauteur, fps).
    """
    capture = cv2.VideoCapture(chemin_entree)
    if not capture.isOpened():
        raise ErreurPipeline(f"Impossible d'ouvrir la vidéo avec OpenCV : {chemin_entree}")

    largeur = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    hauteur = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
    centre_defaut = largeur / 2

    detecteur = _creer_detecteur_visage(mp, confidence)

    centres = []
    dernier_centre_connu = None
    nb_echantillons_avec_visage = 0
    index_frame = 0

    while True:
        ok, frame = capture.read()
        if not ok:
            break

        if index_frame % max(1, sample_every) == 0:
            centre = _centre_visage_le_plus_confiant(cv2, mp, detecteur, frame)
            if centre is not None:
                dernier_centre_connu = centre
                nb_echantillons_avec_visage += 1

        # Avant la toute première détection, on reste centré par défaut.
        centres.append(dernier_centre_connu if dernier_centre_connu is not None else centre_defaut)
        index_frame += 1

    capture.release()
    detecteur.close()

    return centres, index_frame, nb_echantillons_avec_visage, largeur, hauteur, fps


def _lisser_trajectoire(np, centres, largeur_fenetre):
    """Moyenne mobile centrée (fenêtre `largeur_fenetre`, en frames) sur la trajectoire du centre du visage."""
    if largeur_fenetre <= 1 or len(centres) <= 1:
        return list(centres)

    tableau = np.array(centres, dtype=np.float64)
    noyau = np.ones(largeur_fenetre) / largeur_fenetre
    demi = largeur_fenetre // 2
    tableau_etendue = np.pad(tableau, (demi, largeur_fenetre - 1 - demi), mode="edge")
    lisse = np.convolve(tableau_etendue, noyau, mode="valid")
    return lisse[: len(centres)].tolist()


def _ecrire_video_recadree(cv2, ffmpeg, chemin_entree, chemin_sortie, centres_lisses,
                            largeur_source, hauteur_source, largeur_fenetre, largeur_sortie,
                            hauteur_sortie, fps):
    """Réécrit la vidéo frame par frame en suivant `centres_lisses`, puis remuxe l'audio d'origine."""
    with tempfile.TemporaryDirectory() as tmp:
        chemin_silencieux = os.path.join(tmp, "recadre_silencieux.mp4")

        capture = cv2.VideoCapture(chemin_entree)
        ecrivain = cv2.VideoWriter(
            chemin_silencieux, cv2.VideoWriter_fourcc(*"mp4v"), fps, (largeur_sortie, hauteur_sortie)
        )

        demi_largeur = largeur_fenetre // 2
        x_max = max(0, largeur_source - largeur_fenetre)

        index_frame = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break

            centre_x = centres_lisses[index_frame] if index_frame < len(centres_lisses) else largeur_source / 2
            x_debut = max(0, min(x_max, int(round(centre_x - demi_largeur))))
            recadre = frame[0:hauteur_source, x_debut:x_debut + largeur_fenetre]
            redimensionne = cv2.resize(recadre, (largeur_sortie, hauteur_sortie), interpolation=cv2.INTER_LANCZOS4)
            ecrivain.write(redimensionne)
            index_frame += 1

        capture.release()
        ecrivain.release()

        # La vidéo recadrée est muette (OpenCV n'écrit pas l'audio) : on remuxe l'audio
        # d'origine dessus. Ré-encodage en x264 au passage (le pass final de montage
        # ré-encodera de toute façon pour brûler les sous-titres).
        commande = [
            ffmpeg, "-y",
            "-i", chemin_silencieux,
            "-i", os.path.abspath(chemin_entree),
            "-map", "0:v:0", "-map", "1:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            os.path.abspath(chemin_sortie),
        ]
        resultat = subprocess.run(commande, capture_output=True, text=True)

    return resultat.returncode == 0 and os.path.exists(chemin_sortie), resultat


def recadrer_intelligent(chemin_entree, chemin_sortie, largeur=LARGEUR_PAR_DEFAUT, hauteur=HAUTEUR_PAR_DEFAUT,
                          smoothing=SMOOTHING_PAR_DEFAUT, sample_every=SAMPLE_EVERY_PAR_DEFAUT,
                          confidence=CONFIDENCE_PAR_DEFAUT):
    """
    Recadre `chemin_entree` en `largeur`x`hauteur` (9:16 par défaut) en suivant le visage
    détecté, audio d'origine conservé. Écrit le résultat dans `chemin_sortie` et retourne ce chemin.
    Lève ErreurPipeline si la vidéo est introuvable, si ffmpeg/mediapipe manquent, ou si
    l'écriture échoue.
    """
    if not os.path.exists(chemin_entree):
        raise ErreurPipeline(f"Vidéo introuvable : {chemin_entree}")

    ffmpeg, _ = verifier_ffmpeg()
    cv2, mp, np = verifier_dependances_recadrage()

    print(f"[i] Recadrage intelligent de {os.path.basename(chemin_entree)} (suivi de visage, MediaPipe)...")

    centres, nb_frames, nb_echantillons_avec_visage, largeur_source, hauteur_source, fps = \
        _detecter_trajectoire(cv2, mp, chemin_entree, sample_every, confidence)

    if nb_frames == 0:
        raise ErreurPipeline(f"Aucune frame lisible dans la vidéo : {chemin_entree}")

    if nb_echantillons_avec_visage == 0:
        print("[!] Aucun visage détecté sur ce clip : recadrage centré par défaut "
              "(identique à l'ancien recadrage fixe). Essaie de baisser --confidence si le "
              "visage est bien présent mais mal détecté.")

    largeur_fenetre = min(largeur_source, max(1, round(hauteur_source * largeur / hauteur)))
    centres_lisses = _lisser_trajectoire(np, centres, smoothing)

    ok, resultat = _ecrire_video_recadree(
        cv2, ffmpeg, chemin_entree, chemin_sortie, centres_lisses,
        largeur_source, hauteur_source, largeur_fenetre, largeur, hauteur, fps,
    )
    if not ok:
        detail = resultat.stderr[-1500:] if resultat.stderr else "(aucune sortie ffmpeg)"
        raise ErreurPipeline(f"Échec de l'écriture de la vidéo recadrée : {chemin_sortie}\nDétail ffmpeg :\n{detail}")

    print(f"    -> {chemin_sortie} "
          f"({nb_echantillons_avec_visage} échantillon(s) avec visage sur {nb_frames} frame(s))")
    return chemin_sortie


def main():
    parser = argparse.ArgumentParser(
        description="Recadre une vidéo en vertical (9:16 par défaut) en suivant le visage détecté "
                    "(MediaPipe), avec lissage de la trajectoire pour éviter les saccades.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("entree", help="Vidéo source à recadrer")
    parser.add_argument("sortie", help="Chemin du fichier vidéo recadré à produire")
    parser.add_argument("--largeur", type=int, default=LARGEUR_PAR_DEFAUT, help="Largeur de sortie (pixels)")
    parser.add_argument("--hauteur", type=int, default=HAUTEUR_PAR_DEFAUT, help="Hauteur de sortie (pixels)")
    parser.add_argument("--smoothing", type=int, default=SMOOTHING_PAR_DEFAUT,
                         help="Largeur (en frames) de la moyenne mobile de lissage de la trajectoire du visage")
    parser.add_argument("--sample-every", type=int, default=SAMPLE_EVERY_PAR_DEFAUT,
                         help="Ne détecter le visage qu'une frame sur N (plus rapide ; la position est "
                              "maintenue entre deux échantillons puis lissée)")
    parser.add_argument("--confidence", type=float, default=CONFIDENCE_PAR_DEFAUT,
                         help="Confiance minimale (0-1) pour qu'une détection de visage soit prise en compte")
    args = parser.parse_args()

    try:
        recadrer_intelligent(
            args.entree, args.sortie,
            largeur=args.largeur, hauteur=args.hauteur,
            smoothing=args.smoothing, sample_every=args.sample_every, confidence=args.confidence,
        )
    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
