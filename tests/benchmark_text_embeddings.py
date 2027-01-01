"""Compare MiniLM on ONNX Runtime with the PyTorch reference.

Needs RESEEN_MODELS (ONNX files) and TORCH_MODEL (sentence-transformers folder):
.venv/Scripts/python.exe tests/benchmark_text_embeddings.py
Every backend runs in its own process so memory and load time are its own.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))

TOPICS = [
    ("facture d'électricité à payer avant le 15 mars", "electricity bill due before March 15"),
    ("recette de tarte aux pommes avec cannelle", "apple pie recipe with cinnamon"),
    ("réserver un vol Paris Montréal en juillet", "book a flight from Paris to Montreal in July"),
    ("erreur de connexion à la base PostgreSQL", "PostgreSQL database connection refused error"),
    ("entraînement course à pied pour semi-marathon", "running plan for a half marathon"),
    ("comparatif de casques à réduction de bruit", "noise cancelling headphones comparison"),
    ("contrat de location d'un appartement à Lyon", "apartment lease agreement in Lyon"),
    ("animation CSS d'un menu déroulant", "CSS animation for a dropdown menu"),
    ("tutoriel Blender pour modéliser une chaise", "Blender tutorial modelling a chair"),
    ("compte rendu de la réunion marketing", "marketing meeting notes"),
    ("symptômes de la grippe et traitement", "flu symptoms and treatment"),
    ("cours de l'action et marchés financiers", "stock price and financial markets"),
    ("migration vers React 19 et hooks", "migrating to React 19 hooks"),
    ("jardinage : planter des tomates au balcon", "gardening: growing tomatoes on a balcony"),
    ("histoire de la Révolution française", "history of the French Revolution"),
    ("configurer un routeur Wi-Fi maison", "set up a home Wi-Fi router"),
    ("bande-annonce d'un film de science-fiction", "science fiction movie trailer"),
    ("offre d'emploi développeur Python", "Python developer job offer"),
    ("cartographie des sentiers de randonnée", "hiking trail map"),
    ("apprendre l'espagnol avec des podcasts", "learn Spanish with podcasts"),
]
SHAPES = [
    "App: chrome\nWindow: {t} - Google Chrome\nURL: https://example.com/{i}\nTags: web\n\n{t}. {f}",
    "App: Code\nWindow: notes_{i}.py\nURL: \nTags: code\n\ndef task_{i}():\n    '''{t}'''\n    return {i}",
    "{t} | {i} résultats — 12:4{d} ✓ Accueil Paramètres Déconnexion {f}",
    "{t}\n" + "{f} " * 14,                     # beyond the 256-token limit
    "{f} RE: {t} ??? l|1I0O ~~ OCR br0ken t3xt",
]
FILLERS = [
    "Le projet avance bien, il reste trois points à valider avec l'équipe avant vendredi.",
    "Click here to continue reading the full article, accept cookies and subscribe.",
    "Température 21 °C, humidité 40 %, prochaine mise à jour dans dix minutes.",
    "The quarterly report shows growth in every region except northern Europe.",
]


def corpus():
    documents = []
    for i, pair in enumerate(TOPICS):
        for language, topic in enumerate(pair):
            for j, shape in enumerate(SHAPES):
                documents.append(shape.format(t=topic, i=i * 10 + j, d=j,
                                              f=FILLERS[(i + j + language) % len(FILLERS)]))
    queries = [text for pair in TOPICS for text in pair]
    queries += ["où ai-je vu ce comparatif audio", "python error yesterday", "voyage été",
                "santé", "something about plants", "logement", "cuisine dessert", "sport"]
    return [d[:2000] for d in documents], queries


def worker(kind, output):
    import psutil
    process = psutil.Process()
    documents, queries = corpus()
    base = process.memory_info().rss
    start = time.perf_counter()
    if kind == "torch":
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(os.environ["TORCH_MODEL"], local_files_only=True, device="cpu")
        import torch
        torch.set_num_threads(4)
    else:
        import model_store
        from onnx_text import OnnxTextModel
        model = OnnxTextModel(model_store.find(model_store.TEXT_MODEL, model_store.TEXT_FILES), kind)
    model.encode("warm up", convert_to_numpy=True)
    load = time.perf_counter() - start
    single = []
    for text in documents[:60]:
        start = time.perf_counter()
        model.encode(text, convert_to_numpy=True)
        single.append(time.perf_counter() - start)
    start = time.perf_counter()
    vectors = model.encode(documents, convert_to_numpy=True, batch_size=8)
    batch = time.perf_counter() - start
    np.savez(output, d=vectors, q=model.encode(queries, convert_to_numpy=True))
    print(json.dumps({"backend": kind, "load_s": round(load, 2),
                      "single_ms_median": round(float(np.median(single)) * 1000, 1),
                      "single_ms_p95": round(float(np.percentile(single, 95)) * 1000, 1),
                      "batch_docs_s": round(len(documents) / batch, 1),
                      "ram_added_mb": round((process.memory_info().rss - base) / 2**20),
                      "peak_mb": round(process.memory_info().peak_wset / 2**20)}))


def compare(reference, candidate):
    cosine = np.concatenate([(reference[k] * candidate[k]).sum(1) for k in "dq"])
    left = reference["q"] @ reference["d"].T
    # Documents are encoded before queries in production: old vectors, new query.
    result = {"cos_min": round(float(cosine.min()), 7), "cos_mean": round(float(cosine.mean()), 7)}
    for name, right in (("both_new", candidate["q"] @ candidate["d"].T),
                        ("new_query_on_stored_vectors", candidate["q"] @ reference["d"].T)):
        top = [(np.argsort(-a)[:10], np.argsort(-b)[:10]) for a, b in zip(left, right)]
        ranks = [np.corrcoef(a.argsort().argsort(), b.argsort().argsort())[0, 1]
                 for a, b in zip(left, right)]
        result[name] = {
            "top10_overlap": round(float(np.mean([len(set(a) & set(b)) / 10 for a, b in top])), 4),
            "top10_same_order": round(float(np.mean([(a == b).all() for a, b in top])), 4),
            "spearman_min": round(float(min(ranks)), 6),
        }
    return result


def main():
    if len(sys.argv) == 3:
        return worker(sys.argv[1], sys.argv[2])
    with tempfile.TemporaryDirectory() as temp:
        env = {**os.environ, "RESEEN_DATA": temp, "HF_HUB_OFFLINE": "1"}
        saved = {}
        for kind in ("torch", "onnx/model.onnx", "onnx/model_quint8_avx2.onnx"):
            path = Path(temp) / (Path(kind).stem + ".npz")
            subprocess.run([sys.executable, __file__, kind, str(path)], env=env, check=True)
            with np.load(path) as data:
                saved[kind] = {key: data[key] for key in "dq"}
        for kind in list(saved)[1:]:
            print(kind, json.dumps(compare(saved["torch"], saved[kind]), indent=1))


if __name__ == "__main__":
    main()
