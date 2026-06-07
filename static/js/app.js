"use strict";

// ── État global ───────────────────────────────────────────────────────────────
let fichierAudio = null;
let compteRenduTexte = "";
let modelleLlmActif = "";
let historiqueChat = [];   // [{role:"user"|"assistant", content:"..."}]

const $ = id => document.getElementById(id);

// ── Initialisation ────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
    configurerTheme();
    configurerZoneDepot();
    configurerBoutons();
    configurerGouttiereNumeros();
    chargerParametres();
});

// ── Numéros de ligne ──────────────────────────────────────────────────────────
function configurerGouttiereNumeros() {
    const area = $("transcriptArea");
    const gutter = $("lineGutter");
    area.addEventListener("input", mettreAJourLignes);
    area.addEventListener("scroll", () => { gutter.scrollTop = area.scrollTop; });
    mettreAJourLignes();
}

function mettreAJourLignes() {
    const area = $("transcriptArea");
    const gutter = $("lineGutter");
    if (!area || !gutter) return;
    const nb = (area.value || "").split("\n").length;
    gutter.textContent = Array.from({ length: nb }, (_, i) => i + 1).join("\n");
    // Maintenir la synchro de scroll
    gutter.scrollTop = area.scrollTop;
}

// ── Thème clair / sombre ──────────────────────────────────────────────────────
function configurerTheme() {
    const sauvegarde = localStorage.getItem("transcriptions-theme");
    const prefereSombre = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    appliquerTheme(sauvegarde || (prefereSombre ? "dark" : "light"));
    $("btnTheme").addEventListener("click", basculerTheme);
}

function appliquerTheme(mode) {
    const estSombre = mode === "dark";
    document.body.classList.toggle("dark-mode", estSombre);
    localStorage.setItem("transcriptions-theme", estSombre ? "dark" : "light");
    const btn = $("btnTheme");
    if (btn) {
        btn.textContent = estSombre ? "☼" : "◐";
        btn.title = estSombre ? "Mode clair" : "Mode sombre";
        btn.setAttribute("aria-label", estSombre ? "Basculer en mode clair" : "Basculer en mode sombre");
    }
}

function basculerTheme() {
    appliquerTheme(document.body.classList.contains("dark-mode") ? "light" : "dark");
}

// ── Zone de dépôt de fichier ──────────────────────────────────────────────────
function configurerZoneDepot() {
    const zone = $("dropZone");
    const input = $("fileInput");
    zone.addEventListener("click", () => input.click());
    zone.addEventListener("dragover", e => { e.preventDefault(); zone.classList.add("drag-over"); });
    zone.addEventListener("dragleave", () => zone.classList.remove("drag-over"));
    zone.addEventListener("drop", e => {
        e.preventDefault();
        zone.classList.remove("drag-over");
        if (e.dataTransfer.files[0]) definirFichier(e.dataTransfer.files[0]);
    });
    input.addEventListener("change", () => { if (input.files[0]) definirFichier(input.files[0]); });
}

function definirFichier(fichier) {
    fichierAudio = fichier;
    $("fileName").textContent = fichier.name;
    $("fileSize").textContent = formaterTaille(fichier.size);
    $("fileInfo").classList.remove("hidden");
    $("dropZone").classList.add("hidden");
    $("btnTranscribe").disabled = false;
}

function effacerFichier() {
    fichierAudio = null;
    $("fileInfo").classList.add("hidden");
    $("dropZone").classList.remove("hidden");
    $("btnTranscribe").disabled = true;
    $("fileInput").value = "";
}

function formaterTaille(octets) {
    return octets < 1048576
        ? (octets / 1024).toFixed(0) + " Ko"
        : (octets / 1048576).toFixed(1) + " Mo";
}

// ── Boutons ───────────────────────────────────────────────────────────────────
function configurerBoutons() {
    $("btnClearFile").addEventListener("click", effacerFichier);
    $("btnTranscribe").addEventListener("click", lancerTranscription);
    $("btnGenerate").addEventListener("click", lancerCompteRendu);
    $("btnRegenerate").addEventListener("click", lancerCompteRendu);
    $("btnCopy").addEventListener("click", copierResultat);
    $("btnExportPdf").addEventListener("click", exporterPdf);
    $("btnSettings").addEventListener("click", ouvrirParametres);
    $("btnCancelSettings").addEventListener("click", fermerParametres);
    $("btnSaveSettings").addEventListener("click", sauvegarderParametres);
    $("btnRefreshOllama").addEventListener("click", rafraichirOllama);
    $("btnDlModel").addEventListener("click", telechargerModele);
    $("btnSendChat").addEventListener("click", envoyerChat);
    $("btnClearChat").addEventListener("click", viderChat);
    $("btnFixTranscript").addEventListener("click", corrigerTranscription);
    $("btnDetectSpeakers").addEventListener("click", detecterLocuteurs);
    $("btnApplySpeakers").addEventListener("click", appliquerLocuteurs);
    $("btnCloseSpeakers").addEventListener("click", () => $("speakerDetectPanel").classList.add("hidden"));
    $("dlModelInput").addEventListener("keydown", e => { if (e.key === "Enter") telechargerModele(); });
    $("chatInput").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) envoyerChat(); });
    $("settingsOverlay").addEventListener("click", e => {
        if (e.target === $("settingsOverlay")) fermerParametres();
    });
    document.querySelectorAll(".btn-suggestion").forEach(btn => {
        btn.addEventListener("click", () => { $("dlModelInput").value = btn.dataset.model; });
    });
}

// ── Transcription ─────────────────────────────────────────────────────────────
async function lancerTranscription() {
    if (!fichierAudio) return;

    $("btnTranscribe").disabled = true;
    $("spinnerTranscribe").classList.remove("hidden");
    $("progressWrap").classList.remove("hidden");
    $("progressBar").classList.add("indeterminate");
    $("progressFill").style.width = "0%";
    $("progressPct").textContent = "0%";
    $("statusMsg").style.color = "";
    afficherStatut("Envoi du fichier…");
    verrouillerCarte("cardTranscript");
    verrouillerCarte("cardChat");
    verrouillerCarte("cardResult");
    $("btnDetectSpeakers").disabled = true;
    $("speakerDetectPanel").classList.add("hidden");
    $("transcriptArea").value = "";
    mettreAJourLignes();
    $("transcriptMeta").classList.add("hidden");
    $("speakerPanel").classList.add("hidden");
    $("resultArea").innerHTML = '<div class="result-placeholder">Le compte rendu apparaîtra ici…</div>';
    $("resultActions").classList.add("hidden");
    compteRenduTexte = "";
    historiqueChat = [];
    viderChat();

    const form = new FormData();
    form.append("audio", fichierAudio);
    form.append("whisper_model", $("selectWhisperModel").value);
    form.append("n_speakers", $("selectSpeakers").value);

    try {
        const resp = await fetch("/api/transcribe", { method: "POST", body: form });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Erreur serveur");
        }

        let termine = false;
        await lireSSE(resp, ev => {
            if (ev.type === "status") {
                afficherStatut(ev.msg);
            } else if (ev.type === "progress") {
                const p = JSON.parse(ev.msg);
                if ($("progressBar").classList.contains("indeterminate")) {
                    // Première valeur : bascule en mode déterminé sans animation
                    $("progressBar").classList.remove("indeterminate");
                    // Forcer le reflow pour appliquer transform:translateX(0) !important
                    void $("progressFill").offsetWidth;
                }
                $("progressFill").style.width = p.pct + "%";
                $("progressPct").textContent = p.pct + "%";
                afficherStatut(`Transcription… ${p.pct}%`);
            } else if (ev.type === "done") {
                termine = true;
                $("progressFill").style.width = "100%";
                $("progressPct").textContent = "100%";
                finaliserTranscription(JSON.parse(ev.msg));
            } else if (ev.type === "error") {
                termine = true;
                throw new Error(ev.msg);
            }
        });

        if (!termine) afficherStatut("Transcription terminée.");
    } catch (err) {
        afficherStatut("⚠ " + err.message);
        $("statusMsg").style.color = "var(--red)";
        afficherToast("Erreur : " + err.message, "error");
    } finally {
        $("btnTranscribe").disabled = false;
        $("spinnerTranscribe").classList.add("hidden");
        $("progressBar").classList.remove("indeterminate");
        $("progressWrap").classList.add("hidden");
    }
}

function finaliserTranscription(r) {
    // Reconstitue la transcription depuis les segments avec étiquettes locuteurs
    if (Array.isArray(r.segments) && r.segments.length) {
        let texte = "";
        let locuteurCourant = null;
        for (const seg of r.segments) {
            const txt = (seg.text || "").trim();
            if (!txt) continue;
            if (seg.speaker) {
                const tag = `[Personne ${seg.speaker}]`;
                if (tag !== locuteurCourant) {
                    locuteurCourant = tag;
                    texte += (texte ? "\n" : "") + tag + "\n";
                }
            }
            texte += txt + "\n";
        }
        $("transcriptArea").value = texte.trim();
    } else {
        $("transcriptArea").value = r.transcript || "";
    }

    // Métadonnées
    $("transcriptMeta").classList.remove("hidden");
    $("metaLang").textContent = "Langue : " + (r.language || "?").toUpperCase();
    if (r.duration) {
        const m = Math.floor(r.duration / 60);
        const s = Math.round(r.duration % 60);
        $("metaDuration").textContent = `Durée : ${m}m${String(s).padStart(2, "0")}s`;
    }
    const mots = ($("transcriptArea").value.match(/\S+/g) || []).length;
    $("metaWords").textContent = mots + " mots";

    const elLocuteurs = $("metaSpeakers");
    if (r.speakers > 1) {
        elLocuteurs.textContent = r.speakers + " locuteurs";
        elLocuteurs.classList.remove("hidden");
    } else {
        elLocuteurs.classList.add("hidden");
    }

    // Panneau de nommage des locuteurs
    const panel = $("speakerPanel");
    const grille = $("speakerGrid");
    if (r.speaker_labels && r.speaker_labels.length > 0) {
        grille.innerHTML = r.speaker_labels.map(label => `
            <div class="speaker-item">
                <div class="speaker-item-label">Personne ${label}</div>
                <input type="text" class="speaker-item-input" data-label="${label}"
                       placeholder="Nom (optionnel)" autocomplete="off" />
            </div>`).join("");
        panel.classList.remove("hidden");
    } else {
        panel.classList.add("hidden");
    }

    mettreAJourLignes();
    deverrouillerCarte("cardTranscript");
    deverrouillerCarte("cardChat");
    $("btnGenerate").disabled = false;
    $("btnDetectSpeakers").disabled = false;
    afficherToast("Transcription terminée !", "success");
}

function afficherStatut(msg) {
    const el = $("statusMsg");
    el.classList.remove("hidden");
    el.innerHTML = `<span class="status-dot"></span> ${msg}`;
}

// ── Chat de clarification ─────────────────────────────────────────────────────
async function envoyerChat() {
    const transcription = $("transcriptArea").value.trim();
    if (!transcription) { afficherToast("La transcription est vide.", "error"); return; }

    const message = $("chatInput").value.trim();
    if (!message) return;

    const nomsLocuteurs = construireNomLocuteurs();

    ajouterMessageChat("user", message);
    historiqueChat.push({ role: "user", content: message });
    $("chatInput").value = "";

    $("btnSendChat").disabled = true;
    $("spinnerChat").classList.remove("hidden");

    const divAssistant = ajouterMessageChat("assistant", "");
    const contenuEl = divAssistant.querySelector(".chat-content");
    contenuEl.innerHTML = '<span class="streaming-cursor"></span>';

    let reponseComplete = "";

    try {
        const resp = await fetch("/api/transcript-chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                transcript: transcription,
                message,
                history: historiqueChat.slice(0, -1),
                speaker_map: nomsLocuteurs,
            }),
        });

        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Erreur serveur");
        }

        await lireSSE(resp, ev => {
            if (ev.type === "token") {
                reponseComplete += ev.text;
                contenuEl.textContent = reponseComplete;
                $("chatBox").scrollTop = $("chatBox").scrollHeight;
            } else if (ev.type === "done") {
                historiqueChat.push({ role: "assistant", content: reponseComplete });
                contenuEl.textContent = reponseComplete;
            } else if (ev.type === "error") {
                throw new Error(ev.msg);
            }
        });
    } catch (err) {
        contenuEl.textContent = "Erreur : " + err.message;
        afficherToast("Erreur : " + err.message, "error");
    } finally {
        $("btnSendChat").disabled = false;
        $("spinnerChat").classList.add("hidden");
    }
}

function ajouterMessageChat(role, texte) {
    $("chatEmpty").classList.add("hidden");
    const div = document.createElement("div");
    div.className = `chat-msg chat-${role}`;
    div.innerHTML = `<div class="chat-role">${role === "user" ? "Vous" : "Assistant"}</div><div class="chat-content">${texte}</div>`;
    $("chatBox").appendChild(div);
    $("chatBox").scrollTop = $("chatBox").scrollHeight;
    return div;
}

function viderChat() {
    historiqueChat = [];
    $("chatBox").innerHTML = '<div class="chat-empty" id="chatEmpty">Aucune question pour le moment.</div>';
}

// Analyse l'instruction et extrait {de, vers} pour un remplacement direct
function parserInstructionCorrection(instruction) {
    const norm = instruction
        .replace(/[«»“”„‟]/g, '"')
        .replace(/[‘’‚‛]/g, "'");

    const patterns = [
        /(?:remplace[rz]?|change[rz]?|corriger?|modifier?)\s+["']?(.+?)["']?\s+(?:par|en|avec)\s+["']?(.+?)["']?\s*$/i,
        /["'](.+?)["']\s*(?:[→]|->)\s*["']?(.+?)["']?\s*$/i,
        /["'](.+?)["']\s+(?:par|en)\s+["']?(.+?)["']?\s*$/i,
    ];

    for (const pat of patterns) {
        const m = norm.match(pat);
        if (m) {
            const de = m[1].trim().replace(/^["']|["']$/g, "");
            const vers = m[2].trim().replace(/^["']|["']$/g, "");
            if (de && vers && de !== vers) return { de, vers };
        }
    }
    return null;
}

async function corrigerTranscription() {
    const transcription = $("transcriptArea").value;
    if (!transcription.trim()) { afficherToast("La transcription est vide.", "error"); return; }

    const instruction = $("chatInput").value.trim();
    if (!instruction) {
        afficherToast("Ex : Remplace « Sasha » par « Alexandre »", "error");
        return;
    }

    // ── Remplacement exact côté client (instantané, sans LLM) ─────────────────
    const parsed = parserInstructionCorrection(instruction);
    if (parsed) {
        const escaped = parsed.de.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const regex = new RegExp(escaped, "gi");
        const nb = (transcription.match(regex) || []).length;

        if (nb === 0) {
            afficherToast(`« ${parsed.de} » introuvable dans la transcription.`, "error");
            return;
        }

        $("chatInput").value = "";
        $("transcriptArea").value = transcription.replace(regex, parsed.vers);
        mettreAJourLignes();

        ajouterMessageChat("user", `✏ ${instruction}`);
        const msg = ajouterMessageChat("assistant", "");
        msg.querySelector(".chat-content").innerHTML =
            `<em style="color:var(--green)">✓ ${nb} occurrence(s) de « ${parsed.de} » → « ${parsed.vers} ».</em>`;
        historiqueChat.push({ role: "user", content: instruction });
        historiqueChat.push({ role: "assistant", content: `${nb} occurrence(s) → « ${parsed.vers} ».` });
        afficherToast(`${nb} correction(s) appliquée(s) !`, "success");
        return;
    }

    // ── Fallback LLM pour instructions complexes ──────────────────────────────
    const ancienTexte = transcription;
    $("chatInput").value = "";
    $("btnFixTranscript").disabled = true;
    $("btnSendChat").disabled = true;
    $("spinnerFix").classList.remove("hidden");

    ajouterMessageChat("user", `✏ Correction : ${instruction}`);
    historiqueChat.push({ role: "user", content: `Correction : ${instruction}` });

    const divAssistant = ajouterMessageChat("assistant", "");
    const contenuEl = divAssistant.querySelector(".chat-content");
    contenuEl.innerHTML = '<em style="color:var(--txt-dim)">Correction en cours<span class="streaming-cursor"></span></em>';

    $("transcriptArea").value = "";
    let texteCorrige = "";

    try {
        const resp = await fetch("/api/corriger-transcription", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ transcript: ancienTexte, instruction }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Erreur serveur");
        }
        await lireSSE(resp, ev => {
            if (ev.type === "token") {
                texteCorrige += ev.text;
                $("transcriptArea").value = texteCorrige;
            } else if (ev.type === "done") {
                mettreAJourLignes();
                contenuEl.innerHTML = `<em style="color:var(--green)">✓ Correction appliquée.</em>`;
                historiqueChat.push({ role: "assistant", content: "Correction appliquée." });
                afficherToast("Transcription corrigée !", "success");
            } else if (ev.type === "error") {
                throw new Error(ev.msg);
            }
        });
    } catch (err) {
        $("transcriptArea").value = ancienTexte;
        mettreAJourLignes();
        contenuEl.innerHTML = `<span style="color:var(--red)">Erreur : ${err.message}</span>`;
        afficherToast("Erreur : " + err.message, "error");
    } finally {
        $("btnFixTranscript").disabled = false;
        $("btnSendChat").disabled = false;
        $("spinnerFix").classList.add("hidden");
    }
}

function construireNomLocuteurs() {
    const map = {};
    document.querySelectorAll(".speaker-item-input").forEach(input => {
        const label = input.dataset.label;
        const nom = input.value.trim();
        if (label && nom) map[label] = nom;
    });
    return map;
}

// ── Détection des locuteurs par l'IA ─────────────────────────────────────────
async function detecterLocuteurs() {
    const transcription = $("transcriptArea").value.trim();
    if (!transcription) { afficherToast("La transcription est vide.", "error"); return; }

    $("btnDetectSpeakers").disabled = true;
    $("spinnerDetect").classList.remove("hidden");
    $("speakerDetectPanel").classList.remove("hidden");
    $("speakerDetectArea").value = "";
    $("speakerDetectArea").placeholder = "Analyse en cours…";

    let texteAnnote = "";

    try {
        const resp = await fetch("/api/detecter-locuteurs", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ transcript: transcription }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Erreur serveur");
        }
        await lireSSE(resp, ev => {
            if (ev.type === "token") {
                texteAnnote += ev.text;
                $("speakerDetectArea").value = texteAnnote;
            } else if (ev.type === "done") {
                $("speakerDetectArea").placeholder = "";
                afficherToast("Locuteurs détectés ! Vérifiez et cliquez sur « Appliquer ».", "success");
            } else if (ev.type === "error") {
                throw new Error(ev.msg);
            }
        });
    } catch (err) {
        $("speakerDetectArea").value = "";
        $("speakerDetectArea").placeholder = "Erreur : " + err.message;
        afficherToast("Erreur : " + err.message, "error");
    } finally {
        $("btnDetectSpeakers").disabled = false;
        $("spinnerDetect").classList.add("hidden");
    }
}

function appliquerLocuteurs() {
    const annotee = $("speakerDetectArea").value.trim();
    if (!annotee) return;
    $("transcriptArea").value = annotee;
    mettreAJourLignes();
    $("speakerDetectPanel").classList.add("hidden");
    afficherToast("Transcription mise à jour avec les locuteurs.", "success");
}

// ── Compte rendu ──────────────────────────────────────────────────────────────
async function lancerCompteRendu() {
    const transcription = $("transcriptArea").value.trim();
    if (!transcription) { afficherToast("La transcription est vide.", "error"); return; }

    const nomsLocuteurs = construireNomLocuteurs();
    const contexteChat = historiqueChat
        .map(t => `${t.role === "user" ? "Utilisateur" : "Assistant"} : ${t.content}`)
        .join("\n");

    $("btnGenerate").disabled = true;
    $("btnRegenerate").disabled = true;
    $("spinnerGenerate").classList.remove("hidden");
    deverrouillerCarte("cardResult");
    $("genProgressWrap").classList.remove("hidden");
    $("resultArea").innerHTML = "";
    $("resultActions").classList.add("hidden");
    compteRenduTexte = "";

    try {
        const resp = await fetch("/api/compte-rendu", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                transcript: transcription,
                instructions: $("instructionsInput").value.trim(),
                speaker_map: nomsLocuteurs,
                chat_context: contexteChat,
            }),
        });

        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Erreur serveur");
        }

        let texteComplet = "";
        await lireSSE(resp, ev => {
            if (ev.type === "token") {
                texteComplet += ev.text;
                $("genProgressWrap").classList.add("hidden");
                $("resultArea").innerHTML =
                    '<div class="md-body">' + renduMd(texteComplet) + '<span class="streaming-cursor"></span></div>';
            } else if (ev.type === "done") {
                compteRenduTexte = texteComplet;
                $("resultArea").innerHTML = '<div class="md-body">' + renduMd(texteComplet) + "</div>";
                $("resultActions").classList.remove("hidden");
                afficherToast("Compte rendu généré !", "success");
            } else if (ev.type === "error") {
                throw new Error(ev.msg);
            }
        });
    } catch (err) {
        $("resultArea").innerHTML =
            `<div class="result-placeholder" style="color:var(--red)">${err.message}</div>`;
        afficherToast("Erreur : " + err.message, "error");
    } finally {
        $("btnGenerate").disabled = false;
        $("btnRegenerate").disabled = false;
        $("spinnerGenerate").classList.add("hidden");
        $("genProgressWrap").classList.add("hidden");
    }
}

// ── Lecteur SSE (fonctionne avec les réponses POST en streaming) ──────────────
async function lireSSE(resp, surEvenement) {
    const lecteur = resp.body.getReader();
    const decodeur = new TextDecoder();
    let tampon = "";

    while (true) {
        const { done, value } = await lecteur.read();
        if (done) break;
        tampon += decodeur.decode(value, { stream: true });
        const lignes = tampon.split("\n");
        tampon = lignes.pop();
        for (const ligne of lignes) {
            if (!ligne.startsWith("data: ")) continue;
            let ev;
            try { ev = JSON.parse(ligne.slice(6)); } catch { continue; }
            surEvenement(ev);
        }
    }
}

// ── Rendu Markdown ────────────────────────────────────────────────────────────
function renduMd(texte) {
    const echapper = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    const inline = s => echapper(s)
        .replace(/\*\*\*(.+?)\*\*\*/g, "<strong><em>$1</em></strong>")
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*(.+?)\*/g, "<em>$1</em>")
        .replace(/`(.+?)`/g, "<code>$1</code>")
        .replace(/\[Personne ([A-Z])\]/g, '<span class="speaker-tag">Personne $1</span>');

    let html = "";
    let dansUl = false;
    let dansOl = false;

    const fermerListe = () => {
        if (dansUl) { html += "</ul>"; dansUl = false; }
        if (dansOl) { html += "</ol>"; dansOl = false; }
    };

    for (const brut of texte.split("\n")) {
        const ligne = brut.trimEnd();
        if (/^### /.test(ligne)) {
            fermerListe();
            html += `<h3>${inline(ligne.slice(4))}</h3>`;
        } else if (/^## /.test(ligne)) {
            fermerListe();
            html += `<h2>${inline(ligne.slice(3))}</h2>`;
        } else if (/^# /.test(ligne)) {
            fermerListe();
            html += `<h1>${inline(ligne.slice(2))}</h1>`;
        } else if (/^\d+\. /.test(ligne)) {
            if (dansUl) { html += "</ul>"; dansUl = false; }
            if (!dansOl) { html += "<ol>"; dansOl = true; }
            html += `<li>${inline(ligne.replace(/^\d+\. /, ""))}</li>`;
        } else if (/^[-*] /.test(ligne)) {
            if (dansOl) { html += "</ol>"; dansOl = false; }
            if (!dansUl) { html += "<ul>"; dansUl = true; }
            html += `<li>${inline(ligne.slice(2))}</li>`;
        } else if (ligne === "") {
            fermerListe();
            html += "<br>";
        } else {
            fermerListe();
            html += `<p>${inline(ligne)}</p>`;
        }
    }
    fermerListe();
    return html;
}

// ── Copier & PDF ──────────────────────────────────────────────────────────────
function copierResultat() {
    if (!compteRenduTexte) return;
    navigator.clipboard.writeText(compteRenduTexte)
        .then(() => afficherToast("Copié !", "success"))
        .catch(() => afficherToast("Impossible de copier.", "error"));
}

async function exporterPdf() {
    if (!compteRenduTexte) return;
    $("btnExportPdf").disabled = true;
    $("spinnerPdf").classList.remove("hidden");
    try {
        const resp = await fetch("/api/export-pdf", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                content: compteRenduTexte,
                title: "Compte rendu",
                filename: "compte_rendu_" + new Date().toISOString().slice(0, 10),
            }),
        });
        if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).error || "Erreur PDF");
        const a = document.createElement("a");
        a.href = URL.createObjectURL(await resp.blob());
        a.download = "compte_rendu_" + new Date().toISOString().slice(0, 10) + ".pdf";
        a.click();
        URL.revokeObjectURL(a.href);
        afficherToast("PDF téléchargé !", "success");
    } catch (err) {
        afficherToast("Erreur PDF : " + err.message, "error");
    } finally {
        $("btnExportPdf").disabled = false;
        $("spinnerPdf").classList.add("hidden");
    }
}

// ── Paramètres ────────────────────────────────────────────────────────────────
async function chargerParametres() {
    try {
        const [rParam, rModeles] = await Promise.all([fetch("/api/settings"), fetch("/api/models")]);
        const parametres = await rParam.json();
        const modeles = await rModeles.json();

        $("settingLanguage").value = parametres.whisper_language || "fr";
        if (parametres.whisper_model) $("selectWhisperModel").value = parametres.whisper_model;

        modelleLlmActif = parametres.llm_model || "";
        afficherPucesModeles(modeles.llm_models || [], modelleLlmActif);
        mettreAJourStatutOllama(modeles.ollama_ok);
    } catch { /* le serveur peut ne pas être encore prêt */ }
}

function afficherPucesModeles(modeles, actif) {
    const conteneur = $("modelChips");
    if (!modeles.length) {
        conteneur.innerHTML = '<span class="chip-empty">Aucun modèle installé — téléchargez-en un ci-dessous.</span>';
        return;
    }
    conteneur.innerHTML = modeles.map(m =>
        `<button class="model-chip${m === actif ? " active" : ""}" data-model="${m}">${m}</button>`
    ).join("");
    conteneur.querySelectorAll(".model-chip").forEach(chip => {
        chip.addEventListener("click", () => {
            conteneur.querySelectorAll(".model-chip").forEach(c => c.classList.remove("active"));
            chip.classList.add("active");
            modelleLlmActif = chip.dataset.model;
            $("activeModelNote").textContent = `Modèle actif : ${modelleLlmActif}`;
        });
    });
    $("activeModelNote").textContent = actif
        ? `Modèle actif : ${actif}`
        : "Cliquez sur un modèle pour le sélectionner.";
}

function mettreAJourStatutOllama(ok) {
    const point = $("ollamaDot");
    const label = $("ollamaLabel");
    point.className = "ollama-dot " + (ok ? "ok" : "err");
    label.textContent = ok ? "Ollama — en ligne" : "Ollama — hors ligne (requis pour le compte rendu)";
}

async function rafraichirOllama() {
    $("btnRefreshOllama").disabled = true;
    $("iconRefresh").classList.add("hidden");
    $("spinnerRefresh").classList.remove("hidden");
    $("ollamaLabel").textContent = "Ollama — vérification…";
    $("ollamaDot").className = "ollama-dot";
    try {
        const r = await fetch("/api/models");
        const d = await r.json();
        afficherPucesModeles(d.llm_models || [], modelleLlmActif);
        mettreAJourStatutOllama(d.ollama_ok);
    } catch {
        mettreAJourStatutOllama(false);
    } finally {
        $("btnRefreshOllama").disabled = false;
        $("iconRefresh").classList.remove("hidden");
        $("spinnerRefresh").classList.add("hidden");
    }
}

async function telechargerModele() {
    const modele = $("dlModelInput").value.trim();
    if (!modele) { afficherToast("Entrez un nom de modèle.", "error"); return; }

    $("btnDlModel").disabled = true;
    $("dlProgress").classList.remove("hidden");
    $("dlFill").style.width = "0%";
    $("dlStatus").textContent = "Connexion à Ollama…";

    try {
        const resp = await fetch("/api/ollama/pull", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model: modele }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Erreur serveur");
        }
        await lireSSE(resp, ev => {
            if (ev.type === "progress") {
                const p = JSON.parse(ev.msg);
                $("dlFill").style.width = p.pct + "%";
                $("dlStatus").textContent = p.status + (p.pct ? ` — ${p.pct}%` : "");
            } else if (ev.type === "done") {
                $("dlFill").style.width = "100%";
                $("dlStatus").textContent = "Téléchargement terminé !";
                $("dlModelInput").value = "";
                modelleLlmActif = ev.msg;
                setTimeout(() => rafraichirOllama(), 500);
                afficherToast(`Modèle « ${ev.msg} » installé !`, "success");
            } else if (ev.type === "error") {
                throw new Error(ev.msg);
            }
        });
    } catch (err) {
        $("dlStatus").textContent = "Erreur : " + err.message;
        afficherToast("Erreur : " + err.message, "error");
    } finally {
        $("btnDlModel").disabled = false;
    }
}

function ouvrirParametres() {
    chargerParametres();
    $("settingsOverlay").classList.remove("hidden");
}

function fermerParametres() {
    $("settingsOverlay").classList.add("hidden");
}

async function sauvegarderParametres() {
    $("btnSaveSettings").disabled = true;
    $("spinnerSave").classList.remove("hidden");
    try {
        await fetch("/api/settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                llm_model: modelleLlmActif,
                whisper_language: $("settingLanguage").value,
                whisper_model: $("selectWhisperModel").value,
            }),
        });
        afficherToast("Paramètres enregistrés.", "success");
        fermerParametres();
    } catch {
        afficherToast("Impossible de contacter le serveur.", "error");
    } finally {
        $("btnSaveSettings").disabled = false;
        $("spinnerSave").classList.add("hidden");
    }
}

// ── Gestion des cartes (étapes) ───────────────────────────────────────────────
function verrouillerCarte(id) {
    const c = $(id);
    c.classList.add("card-locked");
    c.classList.remove("unlocked");
}

function deverrouillerCarte(id) {
    const c = $(id);
    c.classList.remove("card-locked");
    c.classList.add("unlocked");
}

// ── Notification toast ────────────────────────────────────────────────────────
let _minuteurToast = null;

function afficherToast(msg, type = "") {
    const t = $("toast");
    t.textContent = msg;
    t.className = "toast" + (type ? " " + type : "");
    t.classList.remove("hidden");
    clearTimeout(_minuteurToast);
    _minuteurToast = setTimeout(() => t.classList.add("hidden"), 3500);
}
