# this code was adapted from NLP seminar - 
# in Visual studio, ChatGPT (CODEX) was used as the coding agent to debug errors relatedt to Python versioning.
# MODIFICATIONS IMPLEMENTED BY CHATGPT (CODEX):
# THREE-WORD ANALOGY PREDICTION inspired by the paper: Mikolov et al., "Distributed Representations of Words and Phrases and their Compositionality" (2013): https://arxiv.org/pdf/1310.4546
# 4 word vector analogy checks
# 2 word cosine similarity checks
# Two-word midpoint search (:middle A B) - uses the average of the two unit word vectors and ranks by cosine similarity.
# Alternative midpoint ranking reverted: the user reported no difference in results.


import argparse
import logging
from pathlib import Path
import zipfile

import gensim


class ZipCorpus:
    def __init__(self, input_file):
        self.input_file = input_file

    def __iter__(self):
        with zipfile.ZipFile(self.input_file) as archive:
            for entry in archive.infolist():
                if entry.is_dir() or entry.filename.lower().endswith(".pdf"):
                    continue
                with archive.open(entry) as file:
                    text = file.read().decode("utf-8", errors="replace")
                tokens = gensim.utils.simple_preprocess(text)
                if tokens:
                    yield tokens


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    parser = argparse.ArgumentParser(
        description="Train a Word2Vec model from a ZIP-compressed text corpus."
    )
    parser.add_argument(
        "input_file",
        nargs="?",
        default=r"C:\Users\elmak\Documents\GitHub\Introduction-to-MultiAgent-Systems\Unit-6\dataset\OpinRankDataset.zip",
        help="Path to the OpinRank .zip corpus file",
    )
    parser.add_argument(
        "--retrain", action="store_true", help="Retrain and replace the saved model"
    )
    args = parser.parse_args()

    model_path = Path(args.input_file).with_suffix(".word2vec.model")
    if model_path.exists() and not args.retrain:
        print(f"Loading saved model from {model_path}...", flush=True)
        model = gensim.models.Word2Vec.load(str(model_path))
    else:
        print(f"Reading {args.input_file} and training Word2Vec (10 epochs)...", flush=True)
        model = gensim.models.Word2Vec(
            sentences=ZipCorpus(args.input_file),
            vector_size=150,
            window=10,
            min_count=2,
            workers=10,
            epochs=10,
        )
        model.save(str(model_path))
        print(f"Saved trained model to {model_path}.")
    print(f"Model ready with {len(model.wv)} words.")
    print("Query options:")
    print("  polite                 -> top 6 similar words")
    print("  polite friendly        -> cosine similarity")
    print("  :middle polite friendly -> top 6 words nearest their vector midpoint")
    print("  king queen man         -> predict the fourth analogy word using B - A + C")
    print("  king queen man woman   -> check A:B :: C:D using B - A + C")
    print("  :quit                  -> exit")

    while True:
        try:
            word = input(
                "\nEnter 1, 2, 3, or 4 words, :middle A B, or :quit: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if word == ":quit":
            break
        if not word:
            continue
        words = word.split()
        midpoint_query = words[0] == ":middle"
        if midpoint_query:
            if len(words) != 3:
                print("Usage: :middle word1 word2")
                continue
            words = words[1:]
        if len(words) not in (1, 2, 3, 4):
            print("Please enter 1 or 2 words, or an analogy in A B C or A B C D order.")
            continue
        missing = [item for item in words if item not in model.wv]
        if missing:
            print(f"Not in the trained vocabulary: {', '.join(missing)}")
            continue
        if midpoint_query:
            a, b = words
            midpoint = (
                model.wv.get_vector(a, norm=True)
                + model.wv.get_vector(b, norm=True)
            ) / 2
            if not midpoint.any():
                print("These words produce a zero midpoint; similarity is undefined.")
                continue
            # Passing word names excludes the two input words from the results.
            candidates = model.wv.most_similar(positive=[a, b], topn=6)
            if not candidates:
                print("No other words are available in the trained vocabulary.")
                continue
            print(f"Closest midpoint word between {a!r} and {b!r}: {candidates[0][0]}")
            print("Top 6 words nearest the midpoint (cosine similarity):")
            for candidate, score in candidates:
                print(f"  {candidate:<20} {score:.4f}")
            continue
        if len(words) == 2:
            score = model.wv.similarity(words[0], words[1])
            print(f"Cosine similarity between {words[0]!r} and {words[1]!r}: {score:.4f}")
            continue
        if len(words) in (3, 4):
            a, b, c = words[:3]
            target = (
                model.wv.get_vector(b, norm=True)
                - model.wv.get_vector(a, norm=True)
                + model.wv.get_vector(c, norm=True)
            )
            if not target.any():
                print("This analogy produces a zero vector; similarity is undefined.")
                continue
            if len(words) == 4:
                d = words[3]
                score = float(gensim.matutils.unitvec(target).dot(model.wv.get_vector(d, norm=True)))
                print(f"Analogy: {a} : {b} :: {c} : {d}")
                print(f"Cosine similarity of {b} - {a} + {c} with {d}: {score:.4f}")
            else:
                print(f"Analogy: {a} : {b} :: {c} : ?")
            print("Top 6 predicted words for the fourth position:")
            for similar_word, similarity in model.wv.most_similar(
                positive=[b, c], negative=[a], topn=6
            ):
                print(f"  {similar_word:<20} {similarity:.4f}")
            continue
        word = words[0]
        if word in model.wv:
            print(f"Words most similar to {word!r}:")
            for similar_word, score in model.wv.most_similar(positive=[word], topn=6):
                print(f"  {similar_word:<20} {score:.4f}")
        else:
            print(f"{word!r} is not in the trained vocabulary.")

if __name__ == "__main__":
    main()
