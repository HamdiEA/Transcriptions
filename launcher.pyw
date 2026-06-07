"""Lanceur graphique du Transcripteur Audio.

Fonctionnalités :
- Vérifie les bibliothèques Python requises et installe celles manquantes.
- Vérifie la disponibilité d'Ollama ; l'installe et le démarre si nécessaire.
- Lance le serveur Flask (app.py).
- Active le bouton « Démarrer l'application » uniquement quand tout est prêt.
"""

import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import ttk

BASE = Path(__file__).parent
URL_APP = "http://127.0.0.1:5000"
URL_OLLAMA = "http://127.0.0.1:11434/"

MODULES_REQUIS = {
    "flask": "flask",
    "flask_cors": "flask-cors",
    "faster_whisper": "faster-whisper",
    "imageio_ffmpeg": "imageio-ffmpeg",
    "librosa": "librosa",
    "sklearn": "scikit-learn",
    "reportlab": "reportlab",
}


def _port_ouvert(port):
    """Retourne True si localhost:port accepte les connexions."""
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _ollama_actif():
    """Retourne True si le point d'accès HTTP d'Ollama répond."""
    try:
        urllib.request.urlopen(URL_OLLAMA, timeout=2)
        return True
    except Exception:
        return False


def _trouver_ollama():
    """Cherche l'exécutable Ollama dans le PATH et les emplacements courants."""
    trouve = shutil.which("ollama")
    if trouve:
        return trouve

    candidats = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe",
        Path(os.environ.get("USERPROFILE", "")) / "AppData/Local/Programs/Ollama/ollama.exe",
        Path("C:/Program Files/Ollama/ollama.exe"),
    ]
    for candidat in candidats:
        if candidat.exists():
            return str(candidat)
    return ""


def _installer_ollama(journal):
    """Télécharge et installe Ollama silencieusement sous Windows."""
    chemin_installeur = Path(tempfile.gettempdir()) / "OllamaSetup.exe"
    journal("  Téléchargement du programme d'installation Ollama...", "warn")
    try:
        urllib.request.urlretrieve("https://ollama.com/download/OllamaSetup.exe", str(chemin_installeur))
    except Exception as err:
        return False, f"Échec du téléchargement : {err}"

    journal("  Installation d'Ollama...", "warn")
    try:
        resultat = subprocess.run(
            [str(chemin_installeur), "/VERYSILENT", "/NORESTART"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            capture_output=True,
            timeout=900,
            check=False,
        )
        if resultat.returncode != 0:
            return False, f"Code de sortie de l'installateur : {resultat.returncode}"
        return True, "Ollama installé"
    except Exception as err:
        return False, f"Échec de l'installation : {err}"
    finally:
        chemin_installeur.unlink(missing_ok=True)


def _assurer_ollama(journal):
    """Vérifie qu'Ollama est installé et en cours d'exécution."""
    if _ollama_actif():
        return True, "Ollama déjà en cours d'exécution"

    exe = _trouver_ollama()
    if not exe:
        journal("  Ollama introuvable, installation en cours...", "warn")
        ok, msg = _installer_ollama(journal)
        if not ok:
            return False, msg
        exe = _trouver_ollama()
        if not exe:
            return False, "Ollama installé mais l'exécutable est introuvable"

    journal("  Démarrage du service Ollama...", "warn")
    try:
        subprocess.Popen(
            [exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as err:
        return False, f"Impossible de démarrer Ollama : {err}"

    for _ in range(25):
        if _ollama_actif():
            return True, "Ollama est en cours d'exécution"
        time.sleep(1)
    return False, "Ollama n'a pas répondu dans les délais"


def _verifier_dependances(journal):
    """Installe les dépendances Python manquantes pour l'application."""
    manquants = [
        pkg for module, pkg in MODULES_REQUIS.items()
        if importlib.util.find_spec(module) is None
    ]

    if not manquants:
        return True, "Tous les paquets requis sont installés"

    uniques = sorted(set(manquants))
    journal(f"  Installation de {len(uniques)} paquet(s) manquant(s)...", "warn")
    commande = [sys.executable, "-m", "pip", "install", *uniques, "--disable-pip-version-check"]
    resultat = subprocess.run(commande, capture_output=True, text=True, check=False)

    if resultat.returncode != 0:
        fin = "\n".join((resultat.stderr or "").splitlines()[-6:])
        for ligne in fin.splitlines():
            if ligne.strip():
                journal("  " + ligne.strip(), "err")
        return False, "Échec de l'installation des dépendances Python"

    return True, f"Installé : {', '.join(uniques)}"


class Lanceur:
    """Fenêtre Tkinter et flux de configuration du lanceur."""

    BG = "#0d0d0f"
    BG2 = "#141418"
    ACC = "#7c6af7"
    GRN = "#5ad4a0"
    YLW = "#c9a227"
    RED = "#f25f5c"
    TXT = "#e8e8f0"
    DIM = "#888899"

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Transcripteur Audio")
        self.root.geometry("520x390")
        self.root.resizable(False, False)
        self.root.configure(bg=self.BG)
        self.root.protocol("WM_DELETE_WINDOW", self.arreter)

        self.processus_api = None
        self.configuration_ok = False
        self._valeur_progression = 0.0
        self._construire_interface()

    def _construire_interface(self):
        """Crée les widgets du lanceur."""
        entete = tk.Frame(self.root, bg=self.BG2)
        entete.pack(fill="x")
        tk.Label(
            entete, text="Transcripteur Audio",
            bg=self.BG2, fg=self.ACC,
            font=("Segoe UI", 14, "bold"),
        ).pack(side="left", padx=16, pady=12)
        tk.Label(
            entete, text="Lanceur local",
            bg=self.BG2, fg=self.TXT,
            font=("Segoe UI", 12),
        ).pack(side="left", pady=12)

        self.label_statut = tk.Label(
            self.root, text="Préparation en cours...",
            bg=self.BG, fg=self.DIM,
            anchor="w", font=("Segoe UI", 9),
        )
        self.label_statut.pack(fill="x", padx=14, pady=(10, 4))

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "RAG.Horizontal.TProgressbar",
            troughcolor=self.BG2, bordercolor=self.BG2,
            background=self.ACC, lightcolor=self.ACC, darkcolor=self.ACC,
        )

        cadre_pb = tk.Frame(self.root, bg=self.BG)
        cadre_pb.pack(fill="x", padx=14)

        self.barre = ttk.Progressbar(
            cadre_pb, mode="determinate", maximum=100,
            length=470, style="RAG.Horizontal.TProgressbar",
        )
        self.barre.pack(side="left", fill="x", expand=True)
        self.pourcent = tk.Label(
            cadre_pb, text="0%",
            bg=self.BG, fg=self.DIM,
            font=("Segoe UI", 9), width=5, anchor="e",
        )
        self.pourcent.pack(side="left", padx=(8, 0))

        contenu = tk.Frame(self.root, bg=self.BG)
        contenu.pack(fill="both", expand=True, padx=14, pady=(8, 8))

        self.journal = tk.Text(
            contenu, bg=self.BG, fg=self.DIM,
            insertbackground=self.TXT, relief="flat", borderwidth=0,
            font=("Consolas", 9), height=14, wrap="word", state="disabled",
        )
        self.journal.pack(fill="both", expand=True)
        self.journal.tag_configure("ok", foreground=self.GRN)
        self.journal.tag_configure("warn", foreground=self.YLW)
        self.journal.tag_configure("err", foreground=self.RED)
        self.journal.tag_configure("head", foreground=self.TXT, font=("Consolas", 9, "bold"))

        bas = tk.Frame(self.root, bg=self.BG2, pady=8)
        bas.pack(fill="x", side="bottom")

        self.btn_demarrer = tk.Button(
            bas, text="Démarrer l'application",
            bg=self.ACC, fg="white",
            activebackground=self.ACC, activeforeground="white",
            relief="flat", state="disabled",
            padx=14, pady=5,
            font=("Segoe UI", 9, "bold"),
            command=self.ouvrir_app,
        )
        self.btn_demarrer.pack(side="left", padx=(12, 6))

        tk.Button(
            bas, text="Arrêter",
            bg=self.BG, fg=self.DIM,
            activebackground=self.BG2, activeforeground="#ffffff",
            relief="flat", padx=12, pady=5,
            font=("Segoe UI", 9),
            command=self.arreter,
        ).pack(side="left")

        tk.Label(
            bas, text=URL_APP,
            bg=self.BG2, fg=self.DIM,
            font=("Segoe UI", 8),
        ).pack(side="right", padx=14)

    def _ecrire_journal(self, message, tag=""):
        """Ajoute une ligne dans le journal (thread-safe)."""
        def _ecrire():
            self.journal.configure(state="normal")
            self.journal.insert("end", message + "\n", tag)
            self.journal.see("end")
            self.journal.configure(state="disabled")
        self.root.after(0, _ecrire)

    def _definir_statut(self, texte):
        """Met à jour le message de statut en haut de la fenêtre."""
        self.root.after(0, lambda: self.label_statut.config(text=texte))

    def _definir_progression(self, valeur):
        """Met à jour la barre de progression."""
        self._valeur_progression = max(0.0, min(100.0, float(valeur)))

        def _ecrire():
            self.barre.config(value=self._valeur_progression)
            self.pourcent.config(text=f"{int(self._valeur_progression)}%")

        self.root.after(0, _ecrire)

    def _demarrer_serveur(self):
        """Démarre le serveur Flask si ce n'est pas déjà fait."""
        if _port_ouvert(5000):
            return True, "Serveur API déjà en cours d'exécution"

        try:
            self.processus_api = subprocess.Popen(
                [sys.executable, "app.py"],
                cwd=str(BASE),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as err:
            return False, f"Impossible de démarrer le serveur API : {err}"

        for _ in range(30):
            if _port_ouvert(5000):
                return True, "Serveur prêt"
            if self.processus_api and self.processus_api.poll() is not None:
                return False, "Le processus du serveur API s'est arrêté de façon inattendue"
            time.sleep(0.4)
        return False, "Le serveur API n'a pas démarré dans les délais"

    def _executer_configuration(self):
        """Exécute l'ensemble du flux de configuration."""
        self._ecrire_journal("[ 1/3 ] Vérification des dépendances Python...", "head")
        ok, msg = _verifier_dependances(self._ecrire_journal)
        self._ecrire_journal(("  OK  " if ok else "  KO  ") + msg, "ok" if ok else "err")
        self._definir_progression(34)
        if not ok:
            self._definir_statut("Échec de la configuration. Consultez les journaux.")
            return

        self._ecrire_journal("[ 2/3 ] Vérification d'Ollama...", "head")
        ok, msg = _assurer_ollama(self._ecrire_journal)
        self._ecrire_journal(("  OK  " if ok else "  KO  ") + msg, "ok" if ok else "err")
        self._definir_progression(67)
        if not ok:
            self._definir_statut("Échec de la configuration. Consultez les journaux.")
            return

        self._ecrire_journal("[ 3/3 ] Démarrage du serveur API...", "head")
        ok, msg = self._demarrer_serveur()
        self._ecrire_journal(("  OK  " if ok else "  KO  ") + msg, "ok" if ok else "err")
        self._definir_progression(100)
        if not ok:
            self._definir_statut("Échec de la configuration. Consultez les journaux.")
            return

        self.configuration_ok = True
        self._definir_statut("Configuration terminée. Cliquez sur « Démarrer l'application ».")
        self.root.after(0, lambda: self.btn_demarrer.config(state="normal"))

    def ouvrir_app(self):
        """Ouvre l'application dans le navigateur par défaut."""
        if self.configuration_ok:
            webbrowser.open(URL_APP)

    def arreter(self):
        """Arrête le lanceur et le serveur API s'il a été démarré par ce lanceur."""
        if self.processus_api and self.processus_api.poll() is None:
            try:
                self.processus_api.terminate()
            except Exception:
                pass
        self.root.destroy()

    def lancer(self):
        """Lance la fenêtre du lanceur et le thread de configuration en arrière-plan."""
        threading.Thread(target=self._executer_configuration, daemon=True).start()
        self.root.mainloop()


if __name__ == "__main__":
    os.chdir(BASE)
    Lanceur().lancer()
