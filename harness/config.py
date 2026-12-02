"""Per-archive configuration.

Everything archive-specific lives in config/<archive>/ as data, never in the
engine code:

  layout.json          where the records are, which field holds the text
  places.tsv           alias -> canonical place, country, kind (country|city)
  entities.tsv         institution alias -> canonical name
  verbs.tsv            movement verb families (regex alternations)
  ids.tsv              object-reference ID families (regex)
  object_types.tsv     object nouns by family
  patterns.tsv         exclusions / batch refs / receiver nouns / owner triggers
  grammar.json         prepositions, windows, thresholds
  owner_stopwords.txt  words and stems that are never owner names
"""

import json
import os
import re


def _rows(path, ncols):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= ncols:
                out.append(parts[:ncols])
    return out


PLURAL = r"(?:s|e|es|en|n|er|ern)?"
WORD_L = r"(?<![A-Za-zÄÖÜäöüß])"
WORD_R = r"(?![A-Za-zÄÖÜäöüß])"


class Config:
    def __init__(self, root, archive):
        d = os.path.join(root, "config", archive)
        if not os.path.isdir(d):
            raise SystemExit(f"no config for archive '{archive}' in {d}")
        self.archive = archive
        self.root = root
        self.dir = d
        self.layout = json.load(open(os.path.join(d, "layout.json"), encoding="utf-8"))
        self.grammar = json.load(open(os.path.join(d, "grammar.json"), encoding="utf-8"))

        # places: matched case-insensitively (headings/addresses are ALL CAPS)
        self.places = {}
        for alias, canonical, country, kind in _rows(os.path.join(d, "places.tsv"), 4):
            self.places[alias.lower()] = {"alias": alias, "canonical": canonical,
                                          "country": country, "kind": kind}
        aliases = sorted(self.places, key=len, reverse=True)
        self.place_rx = re.compile(
            r"\b(" + "|".join(re.escape(a) for a in aliases) + r")\b", re.I)

        self.entities = {}
        for alias, canonical in _rows(os.path.join(d, "entities.tsv"), 2):
            self.entities[alias.lower()] = canonical
        ent = sorted(self.entities, key=len, reverse=True)
        self.entity_rx = re.compile(
            r"\b(" + "|".join(re.escape(a) for a in ent) + r")\b", re.I)

        self.verbs = [(fam, re.compile(pat, re.I))
                      for fam, pat in _rows(os.path.join(d, "verbs.tsv"), 2)]
        self.ids = [(fam, re.compile(pat))
                    for fam, pat in _rows(os.path.join(d, "ids.tsv"), 2)]

        self.object_rx = []
        for fam, term in _rows(os.path.join(d, "object_types.tsv"), 2):
            self.object_rx.append((fam, term, re.compile(
                WORD_L + re.escape(term) + PLURAL + WORD_R, re.I)))

        self.patterns = {}
        self.pattern_src = {}
        for kind, name, pat in _rows(os.path.join(d, "patterns.tsv"), 3):
            self.patterns.setdefault(kind, []).append((name, re.compile(pat, re.I)))
            self.pattern_src.setdefault(kind, []).append((name, pat))

        self.stopwords, self.stems = set(), []
        with open(os.path.join(d, "owner_stopwords.txt"), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("stem:"):
                    self.stems.append(line[5:].lower())
                else:
                    self.stopwords.add(line)

        # grammar helpers
        g = self.grammar
        self.dest_prep_rx = re.compile(
            r"\b(" + "|".join(re.escape(p) for p in g["dest_preps"]) + r")\b", re.I)
        self.origin_prep_rx = re.compile(
            r"(?:" + "|".join(re.escape(p) for p in g["origin_preps"]) + r")\s*$", re.I)
        self.conj_rx = re.compile(
            r"^[\s,]*(?:" + "|".join(g["conjunctions"]) + r")?[\s,]*$", re.I)
        self.batch_rx = re.compile(
            next(p for n, p in self.pattern_src.get("batch", [])), re.I)
        self.receiver_rx = re.compile(
            r"\b(" + next(p for n, p in self.pattern_src.get("receiver", [])) + r")\b", re.I)
        self.owner_trigger_rx = re.compile(
            next(p for n, p in self.pattern_src.get("owner_trigger", []))[0], re.I)
        self.exclusions = self.patterns.get("exclusion", [])
        self.date_rx = re.compile(
            r"\b\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}\b|\b\d{1,2}/\d{1,2}/(?:19)?\d{2}\b")

    def place(self, alias):
        return self.places.get(alias.lower())

    def country_of(self, value):
        p = self.places.get(value.lower())
        return p["country"] if p else value

    def countries(self, values):
        return sorted({self.country_of(v) for v in values})
