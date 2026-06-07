"""Transcripteur Audio — serveur Flask.

Fonctionnalités :
- Transcription audio via Whisper (faster-whisper).
- Diarisation (identification des locuteurs) optionnelle.
- Chat de clarification sur la transcription avant génération du rapport.
- Génération de compte rendu via Ollama.
- Export PDF du compte rendu.
"""

import io
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request, send_file, stream_with_context
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

BASE = Path(__file__).parent
WHISPER_DIR = BASE / "whisper_models"
SETTINGS_FILE = BASE / "transcripteur_settings.json"
WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v2", "large-v3"]
AUDIO_EXTS = {
    ".mp3", ".wav", ".ogg", ".m4a", ".flac",
    ".opus", ".mp4", ".webm", ".mkv", ".aac",
}

_DEFAULTS = {
    "llm_model": "gemma4:e4b",
    "whisper_model": "small",
    "whisper_language": "fr",
}


def _charger_parametres():
    """Charge les paramètres sauvegardés et les fusionne avec les valeurs par défaut."""
    try:
        return {**_DEFAULTS, **json.loads(SETTINGS_FILE.read_text("utf-8"))}
    except Exception:
        return _DEFAULTS.copy()


_parametres = _charger_parametres()


def cfg(cle):
    """Retourne la valeur d'un paramètre, avec repli sur la valeur par défaut."""
    return _parametres.get(cle, _DEFAULTS.get(cle))


def _configurer_ffmpeg():
    """Ajoute le binaire ffmpeg d'imageio au PATH pour le décodage audio."""
    try:
        import imageio_ffmpeg
        ffmpeg_dir = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe())
        if ffmpeg_dir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = ffmpeg_dir + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass


def _ollama_actif():
    """Retourne True si l'API Ollama répond."""
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/", timeout=2)
        return True
    except Exception:
        return False


def _ollama_modeles():
    """Retourne la liste des modèles Ollama disponibles localement."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as resp:
            payload = json.loads(resp.read())
            return sorted(item["name"] for item in payload.get("models", []))
    except Exception:
        return []


def _sse(type_evt, msg):
    """Construit une ligne SSE standard."""
    return f"data: {json.dumps({'type': type_evt, 'msg': msg})}\n\n"


def _reponse_stream(generateur):
    """Encapsule un générateur dans une réponse Flask SSE."""
    response = Response(stream_with_context(generateur), mimetype="text/event-stream")
    response.headers.update({"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    return response


# Expressions régulières pour nettoyer le langage oral.
_MOTS_REMPLISSAGE = re.compile(
    r"\b(e+uh?|h+m+|h+n+|mh+|bah?|ben+|bon+|pff+|ah+|oh+|eh+|"
    r"voil[aà]|hein|quoi|du coup|genre|ouais?|nan+|ok+ay?|okay)\b[,.]?\s*",
    re.IGNORECASE,
)
_REPETITIONS = re.compile(r"\b(\w{2,})\s+(\1\s*){1,}", re.IGNORECASE)
_COUPURES = re.compile("\\b(\\w+)\\s*[,—–-]\\s*\\1\\b", re.IGNORECASE)


def _nettoyer_segment(texte):
    """Normalise un texte oral en texte écrit plus propre."""
    texte = _REPETITIONS.sub(r"\1 ", texte)
    texte = _MOTS_REMPLISSAGE.sub(" ", texte)
    texte = _COUPURES.sub(r"\1", texte)
    texte = re.sub(r"\s+", " ", texte).strip()
    if texte and texte[0].islower():
        texte = texte[0].upper() + texte[1:]
    return texte


def _extraire_caracteristiques(y, sr, debut, fin):
    """Calcule un vecteur de caractéristiques acoustiques pour un segment."""
    try:
        import librosa
        import numpy as np

        gauche = max(0.0, float(debut) - 0.18)
        droite = max(gauche + 0.4, float(fin) + 0.18)
        a = int(gauche * sr)
        b = int(droite * sr)
        chunk = y[a:b]
        if len(chunk) < int(sr * 0.45):
            return None

        mfcc = librosa.feature.mfcc(y=chunk, sr=sr, n_mfcc=18)
        delta = librosa.feature.delta(mfcc)
        zcr = librosa.feature.zero_crossing_rate(y=chunk)
        centroid = librosa.feature.spectral_centroid(y=chunk, sr=sr)
        rolloff = librosa.feature.spectral_rolloff(y=chunk, sr=sr)

        return np.concatenate([
            mfcc.mean(axis=1), mfcc.std(axis=1),
            delta.mean(axis=1), delta.std(axis=1),
            [float(zcr.mean()), float(zcr.std())],
            [float(centroid.mean()), float(centroid.std())],
            [float(rolloff.mean()), float(rolloff.std())],
        ])
    except Exception:
        return None


def _estimer_nb_locuteurs(X, n_indice=0):
    """Estime le nombre de locuteurs à partir des caractéristiques acoustiques."""
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.metrics import silhouette_score

    n = len(X)
    if n < 4:
        return 1
    if n_indice >= 2:
        return max(2, min(int(n_indice), n))

    meilleur_n = 1
    meilleur_score = -1.0

    for k in range(2, min(6, n) + 1):
        etiquettes = AgglomerativeClustering(n_clusters=k, linkage="ward").fit_predict(X)
        comptes = {}
        for e in etiquettes:
            comptes[int(e)] = comptes.get(int(e), 0) + 1

        # Ignorer les clusters trop petits (instables).
        if min(comptes.values()) < 2:
            continue

        score = silhouette_score(X, etiquettes)
        if score > meilleur_score:
            meilleur_score = score
            meilleur_n = k

    return 1 if meilleur_score < 0.10 else meilleur_n


def _lisser_etiquettes(etiquettes_brutes):
    """Réduit les changements de locuteur parasites par lissage temporel."""
    labels = list(etiquettes_brutes)
    if len(labels) < 3:
        return labels

    for i in range(1, len(labels) - 1):
        if labels[i - 1] == labels[i + 1] != labels[i]:
            labels[i] = labels[i - 1]

    for i in range(2, len(labels) - 2):
        if labels[i - 2] == labels[i - 1] == labels[i + 1] == labels[i + 2] != labels[i]:
            labels[i] = labels[i - 1]

    return labels


def _normaliser_etiquettes(etiquettes_brutes):
    """Remplace les IDs de clusters par des lettres stables (A, B, C…) selon l'ordre d'apparition."""
    correspondance = {}
    prochain = 0
    resultat = []

    for brut in etiquettes_brutes:
        if brut not in correspondance:
            correspondance[brut] = chr(65 + prochain)
            prochain += 1
        resultat.append(correspondance[brut])

    return resultat


def _diariser(chemin_audio, segments, n_indice=0):
    """Attribue une étiquette de locuteur à chaque segment ; retourne None si impossible."""
    try:
        import librosa
        import numpy as np
        from sklearn.cluster import AgglomerativeClustering
        from sklearn.preprocessing import StandardScaler

        y, sr = librosa.load(str(chemin_audio), sr=16000, mono=True)

        caracteristiques = []
        indices_valides = []
        for i, seg in enumerate(segments):
            feat = _extraire_caracteristiques(y, sr, seg.start, seg.end)
            if feat is None:
                continue
            caracteristiques.append(feat)
            indices_valides.append(i)

        if len(indices_valides) < 2:
            return None

        X = StandardScaler().fit_transform(np.array(caracteristiques))
        n_locuteurs = _estimer_nb_locuteurs(X, n_indice)
        if n_locuteurs <= 1:
            return None

        bruts = AgglomerativeClustering(n_clusters=n_locuteurs, linkage="ward").fit_predict(X)
        bruts = _lisser_etiquettes(bruts.tolist())
        etiquettes_stables = _normaliser_etiquettes(bruts)

        labels = ["?"] * len(segments)
        for j, idx in enumerate(indices_valides):
            labels[idx] = etiquettes_stables[j]

        connus = [l for l in labels if l != "?"]
        if connus:
            repli = max(set(connus), key=connus.count)
            labels = [l if l != "?" else repli for l in labels]

        return labels
    except Exception:
        return None


def _formater_transcription(segments, labels):
    """Compose la transcription lisible avec les étiquettes [Personne X] optionnelles."""
    lignes = []
    locuteur_courant = None

    for i, seg in enumerate(segments):
        texte = _nettoyer_segment(seg.text.strip())
        if not texte:
            continue

        if labels:
            loc = f"[Personne {labels[i]}]"
            if loc != locuteur_courant:
                locuteur_courant = loc
                lignes.append(loc)

        lignes.append(texte)

    return "\n".join(lignes).strip()


def _appliquer_noms_locuteurs(texte, noms_locuteurs):
    """Remplace les étiquettes génériques par les noms fournis par l'utilisateur."""
    if not noms_locuteurs:
        return texte

    resultat = texte
    for etiquette, nom in noms_locuteurs.items():
        etiq = (etiquette or "").strip().upper()
        nom_propre = (nom or "").strip()
        if etiq and nom_propre:
            resultat = resultat.replace(f"[Personne {etiq}]", f"[{nom_propre}]")

    return resultat


def _numerotes(texte):
    """Préfixe chaque ligne du texte avec son numéro [L1], [L2]…"""
    return "\n".join(f"[L{i+1}] {l}" for i, l in enumerate(texte.split("\n")))


def _construire_prompt_chat(transcription, message, historique, noms_locuteurs):
    """Construit le prompt pour le chat de clarification de transcription."""
    transcription_nommee = _appliquer_noms_locuteurs(transcription, noms_locuteurs)
    transcription_numerotee = _numerotes(transcription_nommee)

    lignes_historique = []
    for tour in (historique or [])[-12:]:
        role = (tour.get("role") or "user").strip().lower()
        label = "Utilisateur" if role == "user" else "Assistant"
        contenu = (tour.get("content") or "").strip()
        if contenu:
            lignes_historique.append(f"{label}: {contenu}")

    bloc_historique = "\n".join(lignes_historique) if lignes_historique else "(aucun)"

    return f"""Tu es un assistant de clarification de transcription en français.

Règles absolues :
- Répondre UNIQUEMENT à partir de la transcription fournie, jamais d'invention.
- Citer TOUJOURS le ou les numéros de ligne [L12] pour prouver chaque affirmation.
- Si l'information est absente ou ambiguë dans la transcription, le dire clairement.
- Utiliser les noms des locuteurs quand ils sont disponibles.
- Réponse concise, directe, en français.

Transcription numérotée :
{transcription_numerotee}

Historique de conversation :
{bloc_historique}

Question :
{message}

Réponse (avec citations [LX]) :"""


def _construire_prompt_rapport(transcription, instructions, contexte_chat, noms_locuteurs):
    """Construit le prompt de génération du compte rendu avec les clarifications du chat."""
    transcription_nommee = _appliquer_noms_locuteurs(transcription, noms_locuteurs)
    a_locuteurs = "[Personne " in transcription or bool(noms_locuteurs)

    extra = ""
    if instructions:
        extra += f"\n\nINSTRUCTIONS SUPPLÉMENTAIRES : {instructions}"
    if contexte_chat:
        extra += f"\n\nCLARIFICATIONS UTILISATEUR À PRENDRE EN COMPTE :\n{contexte_chat}"

    section_participants = "## Participants\n(liste des locuteurs identifiés)\n" if a_locuteurs else ""
    ligne_locuteurs = (
        "- Les locuteurs sont identifiés. Utiliser leurs noms si disponibles."
        if a_locuteurs
        else "- Locuteur unique ou non identifié."
    )

    return f"""Tu es expert en rédaction de comptes rendus professionnels en français.

CONTEXTE :
- Transcription générée automatiquement par reconnaissance vocale.
- Peut contenir répétitions, faux départs et mots de remplissage.
{ligne_locuteurs}

CONSIGNES :
- Reformuler en style écrit professionnel.
- Ignorer les mots de remplissage.
- Restituer fidèlement sans inventer de faits.
- Si des locuteurs sont identifiés, mentionner leurs contributions.
- Rédiger exclusivement en français professionnel.{extra}

FORMAT (Markdown) :
# Compte rendu
{section_participants}## Résumé exécutif
## Points abordés
## Décisions prises
## Actions à mener
## Conclusion

TRANSCRIPTION :
{transcription_nommee}

COMPTE RENDU :"""


def _stream_ollama(prompt, nom_modele):
    """Diffuse les tokens générés par Ollama via SSE."""
    try:
        corps = json.dumps({"model": nom_modele, "prompt": prompt, "stream": True}).encode()
        requete = urllib.request.Request(
            "http://127.0.0.1:11434/api/generate",
            data=corps,
            headers={"Content-Type": "application/json"},
        )

        with urllib.request.urlopen(requete, timeout=300) as resp:
            for ligne in resp:
                try:
                    chunk = json.loads(ligne.decode())
                except Exception:
                    continue

                if chunk.get("response"):
                    yield f"data: {json.dumps({'type': 'token', 'text': chunk['response']})}\n\n"
                if chunk.get("done"):
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"
                    return
    except urllib.error.URLError:
        yield f"data: {json.dumps({'type': 'error', 'msg': 'Connexion Ollama perdue.'})}\n\n"
    except Exception as err:
        yield f"data: {json.dumps({'type': 'error', 'msg': str(err)})}\n\n"


@app.route("/")
def index():
    """Page principale de l'application."""
    return render_template("index.html")


@app.route("/api/settings", methods=["GET"])
def obtenir_parametres():
    """Retourne les paramètres actuels du backend."""
    return jsonify({cle: cfg(cle) for cle in _DEFAULTS})


@app.route("/api/settings", methods=["POST"])
def sauvegarder_parametres():
    """Persiste les paramètres sélectionnés dans le fichier JSON local."""
    global _parametres
    data = request.get_json(silent=True) or {}
    _parametres = {**_parametres, **{k: v for k, v in data.items() if k in _DEFAULTS}}
    SETTINGS_FILE.write_text(json.dumps(_parametres, indent=2, ensure_ascii=False), "utf-8")
    return jsonify({"ok": True})


@app.route("/api/models")
def obtenir_modeles():
    """Retourne les modèles disponibles et l'état d'Ollama."""
    return jsonify({
        "llm_models": _ollama_modeles(),
        "whisper_models": WHISPER_MODELS,
        "ollama_ok": _ollama_actif(),
    })


@app.route("/api/ollama/pull", methods=["POST"])
def telecharger_modele():
    """Télécharge un modèle Ollama et diffuse la progression via SSE."""
    data = request.get_json(silent=True) or {}
    modele = data.get("model", "").strip()
    if not modele:
        return jsonify({"error": "Nom de modèle requis."}), 400
    if not _ollama_actif():
        return jsonify({"error": "Ollama non disponible."}), 503

    def stream():
        try:
            corps = json.dumps({"name": modele}).encode()
            req = urllib.request.Request(
                "http://127.0.0.1:11434/api/pull",
                data=corps,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=3600) as resp:
                for ligne in resp:
                    try:
                        chunk = json.loads(ligne.decode())
                        statut = chunk.get("status", "")
                        total = chunk.get("total", 0)
                        fait = chunk.get("completed", 0)
                        pct = int(fait / total * 100) if total else 0
                        yield _sse("progress", json.dumps({"status": statut, "pct": pct}))
                        if statut == "success":
                            yield _sse("done", modele)
                            return
                    except Exception:
                        continue
        except Exception as err:
            yield _sse("error", str(err))

    return _reponse_stream(stream())


@app.route("/api/transcribe", methods=["POST"])
def transcrire():
    """Transcrit le fichier audio reçu et identifie les locuteurs si demandé."""
    if "audio" not in request.files or not request.files["audio"].filename:
        return jsonify({"error": "Aucun fichier audio reçu."}), 400

    fichier = request.files["audio"]
    ext = Path(fichier.filename).suffix.lower()
    if ext not in AUDIO_EXTS:
        return jsonify({"error": f"Format non supporté : {ext}"}), 400

    taille_modele = request.form.get("whisper_model", cfg("whisper_model"))
    langue = cfg("whisper_language") if cfg("whisper_language") != "auto" else None
    n_loc = int(request.form.get("n_speakers", 0) or 0)

    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    chemin_tmp = Path(tmp.name)
    fichier.save(chemin_tmp)
    tmp.close()

    def stream():
        try:
            yield _sse("status", "Initialisation...")
            _configurer_ffmpeg()
            yield _sse("status", f"Chargement du modèle Whisper « {taille_modele} »...")

            from faster_whisper import WhisperModel

            WHISPER_DIR.mkdir(exist_ok=True)
            modele = WhisperModel(
                taille_modele, device="cpu", compute_type="int8",
                download_root=str(WHISPER_DIR),
            )

            yield _sse("status", "Transcription en cours...")
            gen_seg, info = modele.transcribe(
                str(chemin_tmp),
                language=langue,
                beam_size=5,
                vad_filter=True,
                condition_on_previous_text=True,
                word_timestamps=False,
            )

            tous_segments = []
            dernier_progres = time.time()
            for seg in gen_seg:
                tous_segments.append(seg)
                # Émet un pourcentage réel basé sur la position temporelle du segment
                if info.duration > 0 and time.time() - dernier_progres >= 0.4:
                    dernier_progres = time.time()
                    pct = min(98, int(seg.end / info.duration * 100))
                    yield _sse("progress", json.dumps({"pct": pct}))

            if not tous_segments:
                yield _sse("error", "Aucun segment audio détecté. Vérifiez le fichier.")
                return

            labels = None
            n_detectes = 1
            if n_loc != 1:
                yield _sse("status", "Analyse des locuteurs...")
                labels = _diariser(chemin_tmp, tous_segments, n_loc)
                if labels:
                    n_detectes = len(set(l for l in labels if l != "?"))

            transcription = _formater_transcription(tous_segments, labels)
            etiquettes = sorted(set(labels)) if labels else []

            segments_payload = []
            for i, seg in enumerate(tous_segments):
                try:
                    texte_seg = _nettoyer_segment(seg.text.strip())
                except Exception:
                    texte_seg = (getattr(seg, "text", "") or "").strip()
                segments_payload.append({
                    "start": float(getattr(seg, "start", 0.0)),
                    "end": float(getattr(seg, "end", 0.0)),
                    "text": texte_seg,
                    "speaker": (labels[i] if labels and i < len(labels) else None),
                })

            yield _sse("done", json.dumps({
                "transcript": transcription,
                "language": info.language,
                "duration": round(info.duration, 1),
                "speakers": n_detectes,
                "speaker_labels": etiquettes,
                "segments": segments_payload,
            }))
        except Exception as err:
            yield _sse("error", str(err))
        finally:
            chemin_tmp.unlink(missing_ok=True)

    return _reponse_stream(stream())


@app.route("/api/transcript-chat", methods=["POST"])
def chat_transcription():
    """Chat sur la transcription pour clarifier le contenu avant le compte rendu."""
    data = request.get_json(silent=True) or {}
    transcription = (data.get("transcript") or "").strip()
    message = (data.get("message") or "").strip()
    historique = data.get("history") or []
    noms = data.get("speaker_map") or {}

    if not transcription:
        return jsonify({"error": "Transcription vide."}), 400
    if not message:
        return jsonify({"error": "Message vide."}), 400
    if not _ollama_actif():
        return jsonify({"error": "Ollama n'est pas démarré."}), 503

    llm = cfg("llm_model")
    if llm not in _ollama_modeles():
        return jsonify({"error": f"Le modèle « {llm} » n'est pas téléchargé."}), 422

    prompt = _construire_prompt_chat(transcription, message, historique, noms)
    return _reponse_stream(_stream_ollama(prompt, llm))


@app.route("/api/compte-rendu", methods=["POST"])
def compte_rendu():
    """Génère le compte rendu final à partir de la transcription et des clarifications."""
    data = request.get_json(silent=True) or {}
    transcription = (data.get("transcript") or "").strip()
    if not transcription:
        return jsonify({"error": "Transcription vide."}), 400

    if not _ollama_actif():
        return jsonify({
            "error": "Ollama n'est pas démarré. Relancez via Lancer.cmd ou démarrez Ollama."
        }), 503

    llm = cfg("llm_model")
    if llm not in _ollama_modeles():
        return jsonify({
            "error": f"Le modèle « {llm} » n'est pas téléchargé. Téléchargez-le dans les Paramètres."
        }), 422

    prompt = _construire_prompt_rapport(
        transcription=transcription,
        instructions=(data.get("instructions") or "").strip(),
        contexte_chat=(data.get("chat_context") or "").strip(),
        noms_locuteurs=(data.get("speaker_map") or {}),
    )
    return _reponse_stream(_stream_ollama(prompt, llm))


@app.route("/api/corriger-transcription", methods=["POST"])
def corriger_transcription():
    """Applique une correction ciblée à la transcription (ex : renommer un locuteur)."""
    data = request.get_json(silent=True) or {}
    transcription = (data.get("transcript") or "").strip()
    instruction = (data.get("instruction") or "").strip()

    if not transcription:
        return jsonify({"error": "Transcription vide."}), 400
    if not instruction:
        return jsonify({"error": "Instruction vide."}), 400
    if not _ollama_actif():
        return jsonify({"error": "Ollama n'est pas démarré."}), 503

    llm = cfg("llm_model")
    if llm not in _ollama_modeles():
        return jsonify({"error": f"Le modèle « {llm} » n'est pas téléchargé."}), 422

    prompt = f"""Tu es un correcteur de transcription automatique.

INSTRUCTION DE CORRECTION : {instruction}

RÈGLES ABSOLUES :
- Applique UNIQUEMENT la correction demandée.
- Ne modifie RIEN d'autre dans la transcription.
- Retourne UNIQUEMENT la transcription corrigée, sans aucun texte supplémentaire.
- Ne commence PAS ta réponse par "Voici", "La transcription", ou toute autre phrase introductive.
- Conserve exactement la mise en forme, les retours à la ligne et les étiquettes [Personne X].

TRANSCRIPTION :
{transcription}

TRANSCRIPTION CORRIGÉE :"""

    return _reponse_stream(_stream_ollama(prompt, llm))


@app.route("/api/detecter-locuteurs", methods=["POST"])
def detecter_locuteurs():
    """Analyse la transcription avec le LLM pour identifier et étiqueter les locuteurs."""
    data = request.get_json(silent=True) or {}
    transcription = (data.get("transcript") or "").strip()

    if not transcription:
        return jsonify({"error": "Transcription vide."}), 400
    if not _ollama_actif():
        return jsonify({"error": "Ollama n'est pas démarré."}), 503

    llm = cfg("llm_model")
    if llm not in _ollama_modeles():
        return jsonify({"error": f"Le modèle « {llm} » n'est pas téléchargé."}), 422

    prompt = f"""Analyse cette transcription et identifie les différents locuteurs.

RÈGLES ABSOLUES :
- Attribue les étiquettes [Personne A], [Personne B], [Personne C]… par ordre d'apparition dans la conversation.
- Place l'étiquette [Personne X] sur sa propre ligne, juste avant chaque prise de parole de ce locuteur.
- Ne répète l'étiquette que quand le locuteur change.
- S'il n'y a qu'un seul locuteur, place [Personne A] une seule fois au début.
- Base-toi sur : alternance questions/réponses, style d'expression, transitions de sujet, indices contextuels.
- Ne modifie RIEN d'autre dans le texte de la transcription.
- Retourne UNIQUEMENT la transcription annotée. Aucune explication, aucune note.

TRANSCRIPTION :
{transcription}

TRANSCRIPTION ANNOTÉE :"""

    return _reponse_stream(_stream_ollama(prompt, llm))


def _inline_md(texte):
    """Convertit la syntaxe markdown inline en balises ReportLab."""
    texte = texte.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    texte = re.sub(r"\*\*\*(.+?)\*\*\*", r"<b><i>\1</i></b>", texte)
    texte = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", texte)
    texte = re.sub(r"\*(.+?)\*", r"<i>\1</i>", texte)
    texte = re.sub(r"`(.+?)`", lambda m: f"<font name='Courier'>{m.group(1)}</font>", texte)
    return texte


def _md_vers_story(contenu, styles):
    """Convertit le contenu markdown en éléments ReportLab (flowables)."""
    from reportlab.lib.colors import HexColor
    from reportlab.platypus import HRFlowable, Paragraph, Spacer

    story = []
    tampon_puces = []

    def vider_puces():
        if not tampon_puces:
            return
        for item in tampon_puces:
            story.append(Paragraph(f"• {_inline_md(item)}", styles["bullet"]))
            story.append(Spacer(1, 2))
        story.append(Spacer(1, 4))
        tampon_puces.clear()

    for brut in contenu.splitlines():
        ligne = brut.strip()
        if not ligne:
            vider_puces()
            story.append(Spacer(1, 6))
        elif ligne.startswith("# ") and not ligne.startswith("## "):
            vider_puces()
            story.append(Paragraph(_inline_md(ligne[2:]), styles["h1"]))
            story.append(Spacer(1, 8))
        elif ligne.startswith("## ") and not ligne.startswith("### "):
            vider_puces()
            story.append(Spacer(1, 6))
            story.append(Paragraph(_inline_md(ligne[3:]), styles["h2"]))
            story.append(HRFlowable(width="100%", thickness=0.4, color=HexColor("#e0e0e0"), spaceAfter=4))
        elif ligne.startswith("### "):
            vider_puces()
            story.append(Paragraph(_inline_md(ligne[4:]), styles["h3"]))
            story.append(Spacer(1, 4))
        elif re.match(r"^[-*] |^\d+\. ", ligne):
            tampon_puces.append(re.sub(r"^[-*] |^\d+\. ", "", ligne))
        else:
            vider_puces()
            story.append(Paragraph(_inline_md(ligne), styles["body"]))
            story.append(Spacer(1, 4))

    vider_puces()
    return story


@app.route("/api/export-pdf", methods=["POST"])
def exporter_pdf():
    """Exporte le compte rendu en PDF stylisé."""
    data = request.get_json(silent=True) or {}
    contenu = (data.get("content") or "").strip()
    titre = data.get("title", "Compte rendu")
    nom_fichier = re.sub(r"[^\w-]", "_", data.get("filename", "compte_rendu"))

    if not contenu:
        return jsonify({"error": "Contenu vide."}), 400

    try:
        from reportlab.lib.colors import HexColor, white
        from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle as PS
        from reportlab.lib.units import cm
        from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        largeur, hauteur = A4
        buf = io.BytesIO()
        couleur_acc = HexColor("#4f46e5")
        couleur_sombre = HexColor("#1a1a2e")
        couleur_texte = HexColor("#222233")
        couleur_gris = HexColor("#888888")

        def entete_pied_page(canvas, doc):
            """Dessine l'en-tête et le pied de page sur chaque page PDF."""
            canvas.saveState()
            canvas.setFillColor(couleur_sombre)
            canvas.rect(0, hauteur - 1.4 * cm, largeur, 1.4 * cm, fill=1, stroke=0)
            canvas.setFont("Helvetica-Bold", 9)
            canvas.setFillColor(white)
            canvas.drawString(2 * cm, hauteur - 0.95 * cm, titre[:80])
            canvas.setFillColor(couleur_gris)
            canvas.setFont("Helvetica", 8)
            canvas.drawString(2 * cm, 0.8 * cm, f"Page {doc.page}")
            canvas.drawRightString(largeur - 2 * cm, 0.8 * cm, time.strftime("%d/%m/%Y"))
            canvas.restoreState()

        styles = {
            "h1": PS("h1", fontName="Helvetica-Bold", fontSize=18, textColor=couleur_sombre, leading=22, spaceAfter=4),
            "h2": PS("h2", fontName="Helvetica-Bold", fontSize=13, textColor=couleur_acc, leading=16, spaceBefore=8, spaceAfter=2),
            "h3": PS("h3", fontName="Helvetica-Bold", fontSize=11, textColor=couleur_texte, leading=14, spaceBefore=6, spaceAfter=2),
            "body": PS("body", fontName="Helvetica", fontSize=10, textColor=couleur_texte, leading=15, alignment=TA_JUSTIFY),
            "bullet": PS("bullet", fontName="Helvetica", fontSize=10, textColor=couleur_texte, leading=14),
            "meta": PS("meta", fontName="Helvetica", fontSize=9, textColor=couleur_gris, alignment=TA_CENTER),
            "banner": PS("banner", fontName="Helvetica-Bold", fontSize=20, textColor=white, leading=24, alignment=TA_CENTER),
        }

        doc = SimpleDocTemplate(
            buf, pagesize=A4,
            rightMargin=2.2 * cm, leftMargin=2.2 * cm,
            topMargin=2.4 * cm, bottomMargin=1.8 * cm,
            title=titre,
        )

        banniere = Table(
            [[Paragraph(f"<b>{titre}</b>", styles["banner"])]],
            colWidths=[largeur - 4.4 * cm],
        )
        banniere.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), couleur_sombre),
            ("TOPPADDING", (0, 0), (-1, -1), 18),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 18),
            ("LEFTPADDING", (0, 0), (-1, -1), 16),
            ("RIGHTPADDING", (0, 0), (-1, -1), 16),
        ]))

        story = [
            Spacer(1, 1.2 * cm),
            banniere,
            Spacer(1, 0.4 * cm),
            Paragraph(f"Généré le : <b>{time.strftime('%d/%m/%Y à %H:%M')}</b>", styles["meta"]),
            Spacer(1, 0.3 * cm),
            HRFlowable(width="100%", thickness=1, color=couleur_acc, spaceAfter=16),
        ]
        story.extend(_md_vers_story(contenu, styles))

        doc.build(story, onFirstPage=entete_pied_page, onLaterPages=entete_pied_page)
        buf.seek(0)
        return send_file(
            buf, mimetype="application/pdf",
            as_attachment=True, download_name=nom_fichier + ".pdf",
        )
    except Exception as err:
        return jsonify({"error": str(err)}), 500


if __name__ == "__main__":
    _configurer_ffmpeg()
    WHISPER_DIR.mkdir(exist_ok=True)
    app.run(debug=True, port=5000, threaded=True)
