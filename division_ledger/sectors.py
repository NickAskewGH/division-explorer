"""Assess each division against the complete Companies House industry vocabulary."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from .storage import Archive

SIC_URL = "https://assets.publishing.service.gov.uk/media/5a7f8639e5274a2e87db65e1/SIC07_CH_condensed_list_en.csv"
ONS_URL = "https://onsdigital.github.io/dp-classification-tools/standard-industrial-classification/data/sicDB.js"
MODEL = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/"
RULES = Path(__file__).with_name("sector_rules.tsv")
VERSION = "sic07-minilm-v1"
PROCEDURE = re.compile(
    r"^(?:adjournment(?: of (?:the )?(?:house|debate))?|business of the house|closure|standing order(?:s)?|allocation of time|orders? of the day|motion to sit in private|election of (?:the )?speaker|recess dates|sitting(?:s)? of the house)[. :–—-]*$",
    re.IGNORECASE,
)
GENERIC = re.compile(
    r"^(?:division|question|amendment|clause|new clause|schedule|committee|resolution|unknown|untitled|motion|the house divided|unnamed|tellers|no title|[\W\d])(?:[\W\d]+)?$",
    re.IGNORECASE,
)


def clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", text)).split())


def passages(text: str) -> list[str]:
    words = text.split()
    if len(words) <= 75:
        return [text]
    return [" ".join(words[i : i + 75]) for i in range(0, len(words) - 12, 63)]


class Encoder:
    def __init__(self, archive: Archive) -> None:
        self.cache = archive.root / "sic-vectors.sqlite3"
        with closing(sqlite3.connect(self.cache, timeout=120)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS embedding(key BLOB PRIMARY KEY,vector BLOB NOT NULL) WITHOUT ROWID"
            )
        self.tokenizer = Tokenizer.from_file(
            str(archive.fetch(MODEL + "tokenizer.json"))
        )
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        options.inter_op_num_threads = 1
        self.runtime = ort.InferenceSession(
            str(archive.fetch(MODEL + "onnx/model_quint8_avx2.onnx")),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )

    def encode(self, texts: list[str]) -> np.ndarray:
        prefix = (MODEL + "quint8-avx2 mean-pooling max-length-128 v1\n").encode()
        keys = [hashlib.sha256(prefix + text.encode()).digest() for text in texts]
        vectors: dict[bytes, np.ndarray] = {}
        with closing(sqlite3.connect(self.cache, timeout=120)) as db:
            for i in range(0, len(keys), 500):
                group = keys[i : i + 500]
                marks = ",".join("?" for _ in group)
                for key, raw in db.execute(
                    f"SELECT key,vector FROM embedding WHERE key IN ({marks})", group
                ):
                    vectors[key] = np.frombuffer(raw, dtype="<f4")
            missing = {
                key: text
                for key, text in zip(keys, texts, strict=True)
                if key not in vectors
            }
            # Group similar lengths so short bill titles do not get padded to the length of a motion.
            ordered = sorted(missing, key=lambda k: len(missing[k]))
            if ordered:
                encoded = self._infer([missing[k] for k in ordered])
                vectors.update(zip(ordered, encoded, strict=True))
                with db:
                    db.executemany(
                        "INSERT OR IGNORE INTO embedding VALUES(?,?)",
                        (
                            (k, vectors[k].astype("<f4", copy=False).tobytes())
                            for k in ordered
                        ),
                    )
        return np.stack([vectors[k] for k in keys])

    def _infer(self, texts: list[str]) -> np.ndarray:
        pieces = []
        for start in range(0, len(texts), 32):
            tokens = self.tokenizer.encode_batch(texts[start : start + 32])
            ids = np.asarray([token.ids for token in tokens], dtype=np.int64)
            mask = np.asarray(
                [token.attention_mask for token in tokens], dtype=np.int64
            )
            out = self.runtime.run(
                None,
                {
                    "input_ids": ids,
                    "attention_mask": mask,
                    "token_type_ids": np.zeros_like(ids),
                },
            )[0]
            if not isinstance(out, np.ndarray) or out.ndim != 3:
                raise ValueError(
                    "The SIC language model returned unexpected token embeddings."
                )
            pooled = (out * mask[:, :, None]).sum(axis=1) / np.maximum(
                mask.sum(axis=1, keepdims=True), 1
            )
            pieces.append(
                (
                    pooled
                    / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)
                ).astype(np.float32)
            )
        return np.vstack(pieces)


def taxonomy(
    archive: Archive, *, refresh: bool
) -> tuple[dict[str, str], dict[str, str]]:
    with archive.fetch(SIC_URL, refresh=refresh).open(encoding="utf-8-sig") as f:
        labels = {row["SIC Code"]: row["Description"] for row in csv.DictReader(f)}
    if not all(re.fullmatch(r"\d{5}", c) for c in labels) or len(labels) < 700:
        raise ValueError("Companies House SIC catalogue failed validation")
    hierarchy = archive.fetch(ONS_URL, refresh=refresh).read_text(
        encoding="cp1252", errors="replace"
    )
    notes = ons_activities(hierarchy)
    descriptions = {}
    for code, label in labels.items():
        details = notes.get(code) or notes.get(code[:4] + "x") or ""
        descriptions[code] = (label + ". " + details[:750]) if details else label
    return labels, descriptions


def ons_activities(script: str) -> dict[str, str]:
    string = r'"(?:\\.|[^"\\])*"'
    properties = re.compile(
        r"\b(detail|includes)\s*:\s*("
        + string
        + r"|\[\s*"
        + string
        + r"(?:\s*,\s*"
        + string
        + r")*\s*\])"
    )
    notes = {}
    for key, obj in re.findall(
        r'SICmeta\["[A-Z]([\dx]{5})"\]\s*=\s*\{([^\n]*)\}', script
    ):
        positive = []
        for prop, value in properties.findall(obj):
            decoded = json.loads(value)
            if prop == "includes":
                positive.extend(decoded)
            else:
                positive.append(
                    re.split(
                        r"(?:this (?:class|subclass|group|division) excludes|exclusions?:)",
                        decoded,
                        flags=re.IGNORECASE,
                    )[0]
                )
        if positive:
            notes[key] = clean(" ".join(positive))
    return notes


def vocabulary(labels: dict[str, str]) -> list[tuple[re.Pattern, list[str]]]:
    rules = []
    for line in RULES.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        text, prefixes = line.split("\t")
        codes = [code for code in labels if code.startswith(tuple(prefixes.split()))]
        rules.append((re.compile(r"\b(?:" + text + r")\b", re.IGNORECASE), codes))
    return rules


def ingest(db: sqlite3.Connection, archive: Archive, *, daily: bool) -> None:
    labels, descriptions = taxonomy(archive, refresh=daily)
    rules = vocabulary(labels)
    revision = (
        VERSION
        + "-"
        + hashlib.sha256((repr(descriptions) + RULES.read_text()).encode()).hexdigest()[
            :12
        ]
    )
    with db:
        db.executemany("INSERT OR REPLACE INTO sic VALUES(?,?)", labels.items())
    evidence: dict[str, list[str]] = {}
    if db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='division_motion_evidence'"
    ).fetchone():
        for (
            key,
            passage,
        ) in db.execute("""SELECT division_id,text FROM division_motion_evidence
            GROUP BY division_id,text ORDER BY division_id,max(kind='debate_heading') DESC,length(text) DESC,text"""):
            evidence.setdefault(key, []).append(clean(passage))
    divisions = "SELECT id,title,coalesce(motion,'') FROM division"
    sources = [("division_sic", "sic_review", "division_id", divisions, evidence)]
    if db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='historical_evidence'"
    ).fetchone():
        # A recorded question can say only "Main Question, as amended" while a
        # corroborating Hansard report names the bill or industry in its heading.
        for key, title, motion in db.execute("""
            SELECT DISTINCT division_id,title,motion FROM historical_evidence
            WHERE division_id<>'' ORDER BY division_id,title,motion"""):
            for part in (title, motion):
                if part:
                    evidence.setdefault(key, []).append(clean(part))
        with db:
            db.execute("""INSERT OR IGNORE INTO historical_report(source_url,locator)
                SELECT source_url,locator FROM historical_evidence WHERE division_id=''""")
        sources.append(
            (
                "report_sic",
                "report_sic_review",
                "report_id",
                """
            SELECT r.id,coalesce(e.title,''),coalesce(e.motion,'') FROM historical_report r
            JOIN historical_evidence e USING(source_url,locator) WHERE e.division_id=''""",
                {},
            )
        )
    model = None
    for table, reviews, key_column, records, extra in sources:
        old = {
            k: (h, v)
            for k, h, v in db.execute(
                f"SELECT {key_column},input_hash,method FROM {reviews}"
            )
        }
        work = pending(db.execute(records), extra, old, revision)
        if not work:
            continue
        if model is None:
            encoder = Encoder(archive)
            model = (
                encoder,
                encoder.encode(list(labels.values())),
                encoder.encode(list(descriptions.values())),
            )
        assess(
            db,
            table,
            reviews,
            key_column,
            work,
            revision,
            labels,
            rules,
            *model,
        )


def pending(
    records: Iterable[tuple], evidence: dict, old: dict, revision: str
) -> list[tuple]:
    work = []
    for key, title, motion in records:
        body = clean(motion)
        subject = clean(title)
        text = " ".join(dict.fromkeys(s for s in (subject, body) if s))
        for passage in evidence.get(key, []):
            if passage and passage not in text:
                text += " " + passage
        chunks = passages(text)
        signature = text if len(chunks) == 1 else "overlapping passages v1\n" + text
        h = hashlib.sha256(signature.encode()).hexdigest()
        if old.get(key) != (h, revision):
            work.append((key, subject, text, h))
    return work


def assess(
    db: sqlite3.Connection,
    table: str,
    reviews: str,
    key_column: str,
    work: list[tuple],
    revision: str,
    labels: dict[str, str],
    rules: list,
    encoder: Encoder,
    label_vectors: np.ndarray,
    detail_vectors: np.ndarray,
) -> None:
    codes = list(labels)
    print(
        f"Industry assessment ({table}): {len(work):,} subjects × {len(codes)} SIC codes",
        flush=True,
    )
    # Repeated bill titles and procedural votes are common in the historic series.
    cached: dict[str, dict[str, tuple[str, str]]] = {}
    for start in range(0, len(work), 128):
        batch = work[start : start + 128]
        infer = []
        records = []
        assessments = []
        for key, subject, text, h in batch:
            if PROCEDURE.fullmatch(subject) and (text == subject or len(text) < 80):
                assessments.append((key, h, revision, "Procedural"))
            elif len(re.findall(r"[A-Za-z]{3,}", text)) < 2 or GENERIC.fullmatch(
                text.strip()
            ):
                assessments.append((key, h, revision, "Insufficient subject text"))
            else:
                infer.append((key, subject, text, h))
        unique = list(
            dict.fromkeys(text for _, _, text, _ in infer if text not in cached)
        )
        if unique:
            # Score every passage of a long motion and keep the strongest evidence for each code.
            windows = {text: passages(text) for text in unique}
            parts = list(
                dict.fromkeys(part for window in windows.values() for part in window)
            )
            vectors = encoder.encode(parts)
            similarities = dict(
                zip(
                    parts,
                    np.maximum(vectors @ label_vectors.T, vectors @ detail_vectors.T),
                    strict=True,
                )
            )
            for text, window in windows.items():
                values = np.stack([similarities[part] for part in window])
                scores = values.max(axis=0)
                matched = {}
                for pattern, industry in rules:
                    match = pattern.search(text)
                    if match:
                        for code in industry:
                            matched[code] = ("Sector rule", match.group())
                for idx in np.flatnonzero(scores >= 0.49):
                    code = codes[idx]
                    matched.setdefault(
                        code,
                        (
                            "Semantic candidate",
                            f"Similarity {scores[idx]:.2f} to {labels[code]} · {window[int(values[:, idx].argmax())][:140]}",
                        ),
                    )
                cached[text] = matched
        for key, _, text, h in infer:
            matches = cached[text]
            records.extend(
                (key, code, reason, method)
                for code, (method, reason) in matches.items()
            )
            assessments.append(
                (key, h, revision, "Candidates" if matches else "No match found")
            )
        with db:
            db.executemany(
                f"DELETE FROM {table} WHERE {key_column}=?",
                [(key,) for key, _, _, _ in batch],
            )
            db.executemany(f"INSERT INTO {table} VALUES(?,?,?,?)", records)
            db.executemany(
                f"INSERT OR REPLACE INTO {reviews} VALUES(?,?,?,?)", assessments
            )
        if start and start % 12800 == 0:
            print(f"Industry assessment: {start:,}/{len(work):,}", flush=True)
