"""Add words to data/vocab.json from Open English WordNet.

Run by a developer (not at runtime) after adding words to NEW below:

    # Open English WordNet, LMF XML (CC BY 4.0):
    # https://github.com/globalwordnet/english-wordnet/releases
    python script/build_vocab.py path/to/english-wordnet-2024.xml.gz

Each word's part of speech, definition and example come unchanged from
WordNet, using the word's most common sense for that part of speech (the
first one WordNet lists). Words already in vocab.json are kept as they are.
A word WordNet doesn't have, or whose example doesn't use the word, gets no
example (or is skipped when it has no entry at all).
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
VOCAB = ROOT / "custom_components/tiny_press/data/vocab.json"
POS = {"n": "noun", "v": "verb", "a": "adjective", "s": "adjective"}

# Hard, SAT-style words: word -> part of speech (n, v, a).
NEW = {
    "aberration": "n",
    "abhor": "v",
    "abject": "a",
    "abridge": "v",
    "accolade": "n",
    "acquiesce": "v",
    "acumen": "n",
    "adamant": "a",
    "admonish": "v",
    "adroit": "a",
    "adulation": "n",
    "adversity": "n",
    "aesthetic": "a",
    "affable": "a",
    "alleviate": "v",
    "aloof": "a",
    "altruism": "n",
    "ambiguous": "a",
    "ambivalent": "a",
    "amiable": "a",
    "amicable": "a",
    "amorphous": "a",
    "anecdote": "n",
    "animosity": "n",
    "antagonize": "v",
    "apprehensive": "a",
    "arbitrary": "a",
    "archaic": "a",
    "articulate": "a",
    "ascertain": "v",
    "aspire": "v",
    "astute": "a",
    "augment": "v",
    "auspicious": "a",
    "authentic": "a",
    "aversion": "n",
    "beguile": "v",
    "benign": "a",
    "bequeath": "v",
    "berate": "v",
    "blithe": "a",
    "boisterous": "a",
    "brevity": "n",
    "brusque": "a",
    "buoyant": "a",
    "cacophonous": "a",
    "callous": "a",
    "camaraderie": "n",
    "censure": "v",
    "chronicle": "n",
    "clemency": "n",
    "coalesce": "v",
    "coerce": "v",
    "cognizant": "a",
    "coherent": "a",
    "collaborate": "v",
    "commend": "v",
    "compelling": "a",
    "compliant": "a",
    "conciliatory": "a",
    "concur": "v",
    "conducive": "a",
    "confound": "v",
    "conjecture": "n",
    "conscientious": "a",
    "consensus": "n",
    "contemplate": "v",
    "convivial": "a",
    "cordial": "a",
    "covert": "a",
    "cryptic": "a",
    "culpable": "a",
    "cynical": "a",
    "daunting": "a",
    "debacle": "n",
    "decadent": "a",
    "decipher": "v",
    "defer": "v",
    "deft": "a",
    "delineate": "v",
    "denounce": "v",
    "deplete": "v",
    "despondent": "a",
    "deter": "v",
    "devious": "a",
    "dexterity": "n",
    "digress": "v",
    "dilapidated": "a",
    "dilemma": "n",
    "discord": "n",
    "disdain": "n",
    "disseminate": "v",
    "divergent": "a",
    "docile": "a",
    "dubious": "a",
    "duplicity": "n",
    "ebullient": "a",
    "edify": "v",
    "elated": "a",
    "elicit": "v",
    "embellish": "v",
    "eminent": "a",
    "empathy": "n",
    "empirical": "a",
    "encumber": "v",
    "endorse": "v",
    "engender": "v",
    "enhance": "v",
    "entice": "v",
    "enumerate": "v",
    "epitome": "n",
    "eradicate": "v",
    "euphoria": "n",
    "evanescent": "a",
    "exasperate": "v",
    "exhort": "v",
    "exorbitant": "a",
    "expedite": "v",
    "explicit": "a",
    "exuberant": "a",
    "fabricate": "v",
    "facilitate": "v",
    "feasible": "a",
    "fervor": "n",
    "fickle": "a",
    "flagrant": "a",
    "flamboyant": "a",
    "foster": "v",
    "frivolous": "a",
    "furtive": "a",
    "futile": "a",
    "galvanize": "v",
    "gratuitous": "a",
    "gullible": "a",
    "haughty": "a",
    "heed": "v",
    "hinder": "v",
    "hypothetical": "a",
    "immutable": "a",
    "impartial": "a",
    "impeccable": "a",
    "imperative": "a",
    "impervious": "a",
    "impudent": "a",
    "inadvertent": "a",
    "incessant": "a",
    "incite": "v",
    "indifferent": "a",
    "indignant": "a",
    "industrious": "a",
    "inept": "a",
    "inevitable": "a",
    "infallible": "a",
    "inherent": "a",
    "innate": "a",
    "innovative": "a",
    "insatiable": "a",
    "insolent": "a",
    "integrity": "n",
    "intrigue": "v",
    "intuitive": "a",
    "invigorate": "v",
    "jovial": "a",
    "judicious": "a",
    "lament": "v",
    "latent": "a",
    "lavish": "a",
    "lenient": "a",
    "listless": "a",
    "lofty": "a",
    "lucrative": "a",
    "luminous": "a",
    "melancholy": "n",
    "mercurial": "a",
    "methodical": "a",
    "mirth": "n",
    "misnomer": "n",
    "momentous": "a",
    "morose": "a",
    "myriad": "a",
    "naive": "a",
    "nostalgia": "n",
    "notorious": "a",
    "novice": "n",
    "nuance": "n",
    "oblivious": "a",
    "obscure": "a",
    "ominous": "a",
    "onerous": "a",
    "optimist": "n",
    "ornate": "a",
    "palpable": "a",
    "partisan": "n",
    "patronize": "v",
    "penchant": "n",
    "pensive": "a",
    "perceptive": "a",
    "peripheral": "a",
    "persevere": "v",
    "pertinent": "a",
    "petulant": "a",
    "philanthropy": "n",
    "pivotal": "a",
    "placid": "a",
    "plethora": "n",
    "poignant": "a",
    "potent": "a",
    "pragmatism": "n",
    "precarious": "a",
    "preclude": "v",
    "predecessor": "n",
    "prerogative": "n",
    "prevalent": "a",
    "pristine": "a",
    "proclivity": "n",
    "procrastinate": "v",
    "proficient": "a",
    "proponent": "n",
    "prudent": "a",
    "quandary": "n",
    "quell": "v",
    "rapport": "n",
    "rebuke": "v",
    "reconcile": "v",
    "rectify": "v",
    "rejuvenate": "v",
    "relinquish": "v",
    "remorse": "n",
    "renovate": "v",
    "renown": "n",
    "replenish": "v",
    "reprieve": "n",
    "rescind": "v",
    "resolute": "a",
    "retract": "v",
    "revere": "v",
    "rhetoric": "n",
    "robust": "a",
    "rudimentary": "a",
    "ruminate": "v",
    "salient": "a",
    "satiate": "v",
    "scrutinize": "v",
    "solace": "n",
    "solitude": "n",
    "somber": "a",
    "sparse": "a",
    "speculate": "v",
    "spontaneous": "a",
    "stagnant": "a",
    "steadfast": "a",
    "stringent": "a",
    "subtle": "a",
    "succinct": "a",
    "supplant": "v",
    "tangible": "a",
    "temperate": "a",
    "tentative": "a",
    "thrive": "v",
    "tranquil": "a",
    "trivial": "a",
    "turbulent": "a",
    "unprecedented": "a",
    "uphold": "v",
    "valor": "n",
    "venerable": "a",
    "verify": "v",
    "versatile": "a",
    "viable": "a",
    "vigilant": "a",
    "vindictive": "a",
    "vivacious": "a",
    "volatile": "a",
    "wane": "v",
    "wistful": "a",
}


# A sense other than the first, picked by a phrase in its definition.
SENSE = {
    "novice": "new to a field",
    "patronize": "treat condescendingly",
    "eradicate": "destroy completely",
    "potent": "having great influence",
}
# Examples on these topics are left out (the slip is for the whole family).
DARK = (
    "death",
    "dead",
    "die",
    "kill",
    "murder",
    "war",
    "blood",
    "gun",
    "cia",
    "god",
    "religion",
    "drunk",
)


def load(path: str) -> dict[tuple[str, str], tuple[str, str | None]]:
    """(lemma, pos) -> (definition, example), first sense unless SENSE says."""
    with gzip.open(path, "rb") as fh:
        root = ET.parse(fh).getroot()
    synsets = {}
    for syn in root.iter("Synset"):
        definition = syn.find("Definition")
        examples = [e.text for e in syn.findall("Example") if e.text]
        synsets[syn.get("id")] = (
            definition.text if definition is not None else "",
            examples,
        )
    out: dict[tuple[str, str], tuple[str, str | None]] = {}
    for entry in root.iter("LexicalEntry"):
        lemma = entry.find("Lemma")
        word, pos = lemma.get("writtenForm"), POS.get(lemma.get("partOfSpeech"))
        if not pos or (word, pos) in out:
            continue
        senses = entry.findall("Sense")
        if not senses:
            continue
        chosen = senses[0]
        if word in SENSE:
            chosen = next(
                (s for s in senses if SENSE[word] in synsets[s.get("synset")][0]),
                None,
            )
            if chosen is None:
                continue
        definition, examples = synsets[chosen.get("synset")]
        example = next(
            (
                e.strip().strip('"')
                for e in examples
                if word in e.lower() and not any(d in e.lower().split() for d in DARK)
            ),
            None,
        )
        out[(word, pos)] = (definition, example)
    return out


def main() -> None:
    """Append the new words with their WordNet definitions."""
    wordnet = load(sys.argv[1])
    vocab = json.loads(VOCAB.read_text(encoding="utf-8"))
    have = {item["word"] for item in vocab}
    added, missing = 0, []
    for word, pos in NEW.items():
        if word in have:
            continue
        found = wordnet.get((word, POS[pos]))
        if not found or not found[0]:
            missing.append(word)
            continue
        definition, example = found
        item = {"word": word, "pos": POS[pos], "definition": definition}
        if example and len(example) < 120:
            item["example"] = example
        vocab.append(item)
        added += 1
    vocab.sort(key=lambda item: item["word"])
    VOCAB.write_text(
        json.dumps(vocab, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"added {added}, total {len(vocab)}, not found: {missing}")


if __name__ == "__main__":
    main()
