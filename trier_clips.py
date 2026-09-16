"""
Étape 4 (optionnelle) : trie les clips candidats du dossier `clips/` du plus
"prometteur" au moins prometteur pour TikTok / YouTube Shorts, à partir de
signaux locaux qui corrèlent avec la rétention sur ces plateformes :

  - force du "hook" dans les 3 premières secondes (le spectateur — et
    l'algorithme, qui se base sur la rétention — zappe vite si le début est mou)
  - nombre de pics de réaction dans le clip (plusieurs pics = plusieurs
    moments qui retiennent l'attention, pas juste un cri isolé suivi de vide)
  - dynamique globale (écart entre le calme et le pic = effet de surprise)
  - durée proche de la fourchette idéale Shorts/TikTok (~15-45s)
  - (optionnel, plus lent, avec --transcrire) mots-clés de réaction repérés
    dans la transcription Whisper (rire, exclamation, surprise...)

Important : il n'existe pas d'API publique pour interroger le vrai algorithme
TikTok/YouTube (il est propriétaire et change en permanence). Ce script est un
proxy heuristique local basé sur des signaux connus de bon sens (hook, rythme,
durée) pour te faire gagner du temps de tri — pas une garantie de viralité.

Ce que ça produit :
  - `tri_clips.md` : rapport classé du meilleur au moins bon, avec le score et
    pourquoi.
  - `clips_tries/` : les mêmes clips que `clips/`, en lien direct (pas de copie
    physique, donc pas d'espace disque en plus), renommés avec un préfixe de
    rang (001, 002...) pour qu'ils apparaissent déjà triés quand tu les
    importes dans CapCut.

Usage :
    python trier_clips.py
    python trier_clips.py clips --transcrire
    python trier_clips.py "clip fini" --dossier-tries clips_fini_tries
"""

import argparse
import glob
import os
import shutil
import sys

from detecter_highlights import _duree_video, _mesurer_volume_par_fenetre
from utils import ErreurPipeline, verifier_ffmpeg

FENETRE_ANALYSE_S = 0.5
MARGE_SOUS_PIC_DB = 6.0
ESPACEMENT_SOUS_PIC_S = 2.0
DUREE_HOOK_S = 3.0

MOTS_CLES_REACTION = [
    "wtf", "putain", "oh mon dieu", "oh my god", "quoi", "non mais",
    "n'importe quoi", "genre", "attends", "attend", "regarde", "regardez",
    "incroyable", "énorme", "enorme", "hallucine", "hallucinant", "dingue",
    "fou", "grave", "mort de rire", "mdr", "lol", "sérieux", "serieux",
    "j'y crois pas", "j'y crois pas", "impossible", "ah ouais", "ohhh",
]


def _sous_pics(points, moyenne_db, marge_db=MARGE_SOUS_PIC_DB, espacement_min_s=ESPACEMENT_SOUS_PIC_S):
    """Compte les pics locaux nettement au-dessus de la moyenne du clip (= relances/réactions)."""
    seuil = moyenne_db + marge_db
    candidats = [(t, db) for t, db in points if db >= seuil]
    candidats.sort(key=lambda item: item[1], reverse=True)

    gardes = []
    for temps, _db in candidats:
        if all(abs(temps - t_existant) >= espacement_min_s for t_existant in gardes):
            gardes.append(temps)
    return sorted(gardes)


def analyser_clip(chemin_clip, fenetre_s=FENETRE_ANALYSE_S):
    """Mesure la durée et les caractéristiques audio d'un clip (pic, moyenne, hook, pics secondaires)."""
    duree = _duree_video(chemin_clip)
    points = _mesurer_volume_par_fenetre(chemin_clip, fenetre_s)
    valeurs = [db for _, db in points]

    pic_db = max(valeurs)
    moyenne_db = sum(valeurs) / len(valeurs)
    valeurs_hook = [db for t, db in points if t <= DUREE_HOOK_S]
    hook_db = max(valeurs_hook) if valeurs_hook else moyenne_db
    nb_pics = len(_sous_pics(points, moyenne_db))

    return {
        "duree": duree,
        "pic_db": pic_db,
        "moyenne_db": moyenne_db,
        "hook_db": hook_db,
        "dynamique": pic_db - moyenne_db,
        "nb_pics": nb_pics,
    }


def _normaliser(valeur, mini, maxi):
    if maxi <= mini:
        return 0.0
    return max(0.0, min(1.0, (valeur - mini) / (maxi - mini)))


def _score_duree(duree, optimum=22.0, tolerance=60.0):
    """Score max à `optimum` secondes, décroît de part et d'autre (fourchette idéale Shorts/TikTok)."""
    if duree <= 0:
        return 0.0
    if duree <= optimum:
        ratio = duree / optimum
    else:
        ratio = max(0.0, 1 - (duree - optimum) / tolerance)
    return max(0.0, min(1.0, ratio)) * 20


def _score_hook(hook_db):
    return _normaliser(hook_db, -40, -10) * 25


def _score_pics(nb_pics):
    return _normaliser(nb_pics, 0, 10) * 20


def _score_dynamique(dynamique):
    return _normaliser(dynamique, 2, 20) * 25


def _score_mots_cles(texte):
    """Bonus (0-10) si des mots-clés de réaction apparaissent dans la transcription, surtout en début de clip."""
    if not texte:
        return 0.0
    texte_l = texte.lower()
    debut_l = texte_l[:200]

    hits = sum(1 for mot in MOTS_CLES_REACTION if mot in texte_l)
    hit_debut = any(mot in debut_l for mot in MOTS_CLES_REACTION)

    score = min(hits, 3) * 2.0
    if hit_debut:
        score += 4.0
    return min(score, 10.0)


def calculer_score(stats, texte=None):
    """Score composite 0-100 (0-90 sur l'audio/la durée, +0-10 de bonus mots-clés si transcription dispo)."""
    detail = {
        "duree": round(_score_duree(stats["duree"]), 1),
        "hook": round(_score_hook(stats["hook_db"]), 1),
        "pics": round(_score_pics(stats["nb_pics"]), 1),
        "dynamique": round(_score_dynamique(stats["dynamique"]), 1),
        "mots_cles": round(_score_mots_cles(texte), 1),
    }
    total = round(min(100.0, sum(detail.values())), 1)
    return total, detail


def _palier(score):
    if score >= 70:
        return "🔥 Top"
    if score >= 50:
        return "✅ Bon"
    if score >= 30:
        return "🤷 Moyen"
    return "💤 Faible"


def _notes(stats, detail):
    notes = []
    if detail["hook"] >= 20:
        notes.append("hook fort dès les 3 premières secondes")
    elif detail["hook"] <= 8:
        notes.append("début plutôt calme (hook faible)")

    if stats["nb_pics"] >= 3:
        notes.append(f"{stats['nb_pics']} pics de réaction")
    elif stats["nb_pics"] <= 1:
        notes.append("peu de relance après le pic principal")

    if detail["dynamique"] >= 18:
        notes.append("gros contraste calme/pic (effet de surprise)")

    if detail["duree"] <= 8:
        notes.append("durée éloignée de la fourchette idéale (~15-45s)")

    if detail["mots_cles"] >= 4:
        notes.append("mots-clés de réaction repérés dans la transcription")

    return ", ".join(notes) if notes else "-"


def _lister_clips(dossier):
    tous = sorted(glob.glob(os.path.join(dossier, "*.mp4")))
    # Les fichiers "- Copie" sont des doublons manuels (mêmes clips), on les ignore pour le tri.
    return [c for c in tous if " - Copie" not in os.path.basename(c)]


def trier_clips(dossier="clips", rapport="tri_clips.md", dossier_tries="clips_tries",
                 transcrire=False, modele_whisper="small", langue="fr", top=0):
    verifier_ffmpeg()
    clips = _lister_clips(dossier)
    if not clips:
        print(f"[!] Aucun clip .mp4 trouvé dans '{dossier}'.")
        return []

    modele = None
    resultats = []

    for i, chemin in enumerate(clips, start=1):
        nom = os.path.basename(chemin)
        print(f"[i] Analyse {i}/{len(clips)} : {nom}")
        try:
            stats = analyser_clip(chemin)
        except ErreurPipeline as e:
            print(f"[!] {nom} ignoré : {e}")
            continue

        texte = None
        chemin_txt = os.path.splitext(chemin)[0] + ".txt"
        if os.path.exists(chemin_txt):
            with open(chemin_txt, "r", encoding="utf-8") as f:
                texte = f.read().strip() or None
        elif transcrire:
            from transcrire_clip import _charger_modele, transcrire as _transcrire_fn
            if modele is None:
                modele = _charger_modele(modele_whisper)
            texte = _transcrire_fn(chemin, modele, langue)
            with open(chemin_txt, "w", encoding="utf-8") as f:
                f.write(texte)

        score, detail = calculer_score(stats, texte)
        resultats.append({
            "chemin": chemin,
            "nom": nom,
            "stats": stats,
            "detail": detail,
            "texte": texte,
            "score": score,
        })

    resultats.sort(key=lambda r: r["score"], reverse=True)

    if not resultats:
        print("[!] Aucun clip n'a pu être analysé.")
        return []

    _ecrire_rapport(resultats, rapport)
    print(f"[i] Rapport de tri enregistré dans {rapport}")

    if dossier_tries:
        a_lier = resultats[:top] if top else resultats
        _creer_dossier_tries(a_lier, dossier_tries)
        print(f"[i] Clips triés (liens, rang en préfixe) dans '{dossier_tries}/'")

    print(f"\n[OK] {len(resultats)} clip(s) trié(s). Meilleur clip : {resultats[0]['nom']} "
          f"(score {resultats[0]['score']}/100).")
    return resultats


def _ecrire_rapport(resultats, chemin_rapport):
    lignes = [
        "# Tri des clips par potentiel Shorts/TikTok\n",
        "Classement heuristique local (pas l'algorithme réel des plateformes — voir "
        "l'en-tête de `trier_clips.py`). Utilise ce classement pour prioriser ton montage "
        "dans CapCut, pas comme une vérité absolue.\n",
        "| Rang | Score | Palier | Clip | Durée | Notes |",
        "|---:|---:|:--|:--|---:|:--|",
    ]
    for rang, r in enumerate(resultats, start=1):
        duree = f"{r['stats']['duree']:.0f}s"
        notes = _notes(r["stats"], r["detail"])
        lignes.append(f"| {rang} | {r['score']} | {_palier(r['score'])} | `{r['nom']}` | {duree} | {notes} |")

    lignes.append("")
    lignes.append("## Détail par clip\n")
    for rang, r in enumerate(resultats, start=1):
        lignes.append(f"### {rang}. {r['nom']} — {r['score']}/100 {_palier(r['score'])}")
        d = r["detail"]
        lignes.append(
            f"- Détail score : durée {d['duree']}/20, hook {d['hook']}/25, "
            f"pics de réaction {d['pics']}/20, dynamique {d['dynamique']}/25, "
            f"mots-clés {d['mots_cles']}/10"
        )
        if r["texte"]:
            extrait = r["texte"][:200] + ("..." if len(r["texte"]) > 200 else "")
            lignes.append(f"- Transcription : {extrait}")
        lignes.append("")

    with open(chemin_rapport, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes))


def _creer_dossier_tries(resultats, dossier_tries):
    os.makedirs(dossier_tries, exist_ok=True)
    for rang, r in enumerate(resultats, start=1):
        score_int = int(round(r["score"]))
        nom_lien = f"{rang:03d}_score{score_int:02d}_{r['nom']}"
        chemin_lien = os.path.join(dossier_tries, nom_lien)
        if os.path.exists(chemin_lien):
            continue
        try:
            os.link(r["chemin"], chemin_lien)
        except OSError:
            shutil.copy2(r["chemin"], chemin_lien)


def main():
    parser = argparse.ArgumentParser(
        description="Trie les clips d'un dossier par potentiel Shorts/TikTok (heuristique locale).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("dossier", nargs="?", default="clips", help="Dossier contenant les clips .mp4 à trier")
    parser.add_argument("--rapport", default="tri_clips.md", help="Fichier Markdown de sortie du classement")
    parser.add_argument("--dossier-tries", default="clips_tries",
                         help="Dossier de liens triés prêts à importer dans CapCut (vide pour désactiver)")
    parser.add_argument("--top", type=int, default=0,
                         help="Ne créer des liens que pour les N meilleurs clips (0 = tous)")
    parser.add_argument("--transcrire", action="store_true",
                         help="Transcrit chaque clip avec Whisper pour un bonus mots-clés (plus lent, ~10-20s/clip en CPU)")
    parser.add_argument("--modele", default="small", help="Taille du modèle Whisper si --transcrire (tiny, base, small...)")
    parser.add_argument("--langue", default="fr", help="Code langue pour la transcription si --transcrire")
    args = parser.parse_args()

    try:
        trier_clips(
            dossier=args.dossier,
            rapport=args.rapport,
            dossier_tries=args.dossier_tries or None,
            transcrire=args.transcrire,
            modele_whisper=args.modele,
            langue=args.langue,
            top=args.top,
        )
    except ErreurPipeline as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
