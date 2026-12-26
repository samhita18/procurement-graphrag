"""Builds the contract register: the structured facts a procurement system would hold about each contract.

Source: CUAD v1 (The Atticus Project, CC BY 4.0). Only the facts below go into the register. What a clause says,
and whether a contract has a certain clause, stays out on purpose: that has to be read from the contract text.
"""
import csv
import json
import re
import unicodedata
from datetime import date

GOODS = {"Supply", "Manufacturing", "Distributor", "Reseller"}
SERVICES = {"Service", "Maintenance", "Outsourcing", "Transportation", "Hosting", "Consulting"}
FOLDERS = {"Consulting Agreements": "Consulting"}

SUFFIX = re.compile(r"\b(incorporated|inc|corporation|corp|company|co|limited|ltd|llc|l l c|lp|l p|llp|plc|gmbh|ag|sa|s a|nv|bv|pte|pty)\b")


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.translate({ord(a): b for a, b in zip("“”„‘’–—", "\"\"\"''--")})
    return re.sub(r"\s+", " ", text).strip()


def company_key(name: str) -> str:
    """'Acme, Inc.' and 'ACME Inc' are the same company."""
    key = re.sub(r"[^a-z0-9& ]", " ", re.sub(r"\([^)]*\)", " ", name.lower()).replace(".", ""))
    return re.sub(r"\s+", " ", SUFFIX.sub(" ", key)).strip()


NOT_A_NAME = {"customer", "consultant", "and consultant", "supplier", "distributor", "party", "parties", "you"}
HAS_SUFFIX = r"(?:Inc|Incorporated|Corp|Corporation|Company|Co|Ltd|Limited|LLC|L\.L\.C|LP|L\.P|Bank|N\.A)\.?"


def parse_parties(text: str) -> list[tuple[str, str]]:
    """'A Inc. ("Supplier"); B LLC ("Buyer", "B")' -> [('A Inc.', 'Supplier'), ('B LLC', 'Buyer')]"""
    parties, seen = [], set()
    for part in clean(text).split(";"):
        roles = [clean(r).lower().strip(" ,.").removeprefix("the ") for r in re.findall(r'"([^"]+)"', part)]
        role = next((r.title() for r in roles if r in ROLES), "")
        name = re.split(r"\(\s*(?:\"|each|collectively|together|individually|as|the)|\"", part, flags=re.I)[0]
        name = re.sub(r"\s+(and|&) (its|their|certain) (affiliates|subsidiaries).*$", "", name, flags=re.I)
        if re.match(r"\s*(individually|collectively|each|together)\b", name, re.I):
            continue
        # "A, Inc. and B, Inc." is two companies; "Smith and Sons" is one
        for piece in re.split(rf"(?<=[A-Za-z.])\s+and\s+(?=.*\b{HAS_SUFFIX}\s*$)", name) if re.search(rf"\b{HAS_SUFFIX}\s+and\s", name) else [name]:
            piece = clean(re.sub(r"^\s*(and|between|by)\s+", "", piece, flags=re.I)).strip(" ,-")
            key = company_key(piece)
            piece = re.sub(r"\s*\((hereinafter|jointly|singularly|publ).*$", "", piece, flags=re.I).strip(" ,-(")
            key = company_key(piece)
            joined = [k for k in seen if k in key]   # "A and B" repeated after A and B were both listed
            if (len(key) < 2 or key in NOT_A_NAME or key in seen or len(joined) > 1
                    or re.search(r"\b(referred|hereinafter|collectively|the seller|the buyer)\b", piece, re.I)):
                continue
            seen.add(key)
            parties.append((piece, role))
    return parties


ROLES = {"supplier", "buyer", "seller", "purchaser", "customer", "client", "vendor", "distributor", "reseller",
         "manufacturer", "provider", "service provider", "contractor", "consultant", "company", "licensor", "licensee",
         "carrier", "shipper", "transporter", "owner", "operator", "agent", "principal", "host", "administrator"}


def parse_date(text: str) -> str:
    """'5/8/14' -> '2014-05-08'. Two-digit years from 90 are 19xx. Anything unclear becomes ''."""
    match = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\s*", text or "")
    if not match:
        return ""
    month, day, year = map(int, match.groups())
    if year < 100:
        year += 1900 if year >= 90 else 2000
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


WORDS = {"one": 1, "two": 2, "three": 3, "six": 6, "twelve": 12}


def notice_days(text: str) -> int | None:
    match = re.search(r"(\d+|one|two|three|six|twelve)\s*(day|week|month|year)", (text or "").lower())
    if not match:
        return None
    number = WORDS.get(match[1]) or int(match[1])
    return number * {"day": 1, "week": 7, "month": 30, "year": 365}[match[2]]


def governing_law(text: str) -> str:
    text = clean(text).strip(" .")
    return "" if not text or len(text) > 40 or ";" in text else text


# The clause types used for text questions, with the wording a buyer would use. Labels come from CUAD's lawyers.
CLAUSES = {
    "Cap On Liability": "limit how much a party can be made to pay if something goes wrong",
    "Termination For Convenience": "let a party end the contract without giving a reason",
    "Audit Rights": "give a party the right to audit the other's records or facilities",
    "Insurance": "require a party to carry insurance",
    "Exclusivity": "commit a party to deal exclusively with the other",
    "Minimum Commitment": "require a minimum order or purchase amount",
    "Liquidated Damages": "set fixed damages or a termination fee for a breach or early exit",
    "Warranty Duration": "state how long a product or service warranty lasts",
    "Change Of Control": "give a party rights if the other is sold or changes control",
    "Uncapped Liability": "leave some liabilities without any limit",
}


def build(master_csv, cuad_json, folders: dict) -> tuple[list[dict], dict, dict]:
    """Returns the register, the contract texts and the clause labels, each keyed by contract_id."""
    squash = lambda s: re.sub(r"\W", "", s.lower().removesuffix(".pdf"))  # noqa: E731
    texts = {squash(d["title"]): d["paragraphs"][0] for d in cuad_json["data"]}
    kinds = {squash(name): FOLDERS.get(folder, folder) for name, folder in folders.items()}
    with open(master_csv, encoding="utf-8-sig", newline="") as f:
        source = sorted(csv.DictReader(f), key=lambda r: r["Filename"])

    names, register, contract_texts, labels = {}, [], {}, {}
    for row in source:
        key = squash(row["Filename"])
        kind = kinds.get(key)
        parties = parse_parties(row["Parties-Answer"])
        if kind not in GOODS | SERVICES or key not in texts or len(parties) < 2:
            continue
        # one spelling per company across all contracts
        parties = [(names.setdefault(company_key(n), n), role) for n, role in parties]
        contract_id = f"C{len(register) + 1:03d}"
        expiry = row["Expiration Date-Answer"].strip()
        register.append({
            "contract_id": contract_id,
            "title": f"{kind} agreement: {parties[0][0]} / {parties[1][0]}",
            "type": kind, "kind": "Goods" if kind in GOODS else "Services",
            "agreement_date": parse_date(row["Agreement Date-Answer"]),
            "effective_date": parse_date(row["Effective Date-Answer"]),
            "expiration_date": parse_date(expiry), "perpetual": int(expiry.lower() == "perpetual"),
            "renewal_term": clean(row["Renewal Term-Answer"]).lower(),
            "notice_days": notice_days(row["Notice Period To Terminate Renewal- Answer"]),
            "governing_law": governing_law(row["Governing Law-Answer"]),
            "parties": [{"name": n, "role": r} for n, r in parties],
            "source_file": row["Filename"],
        })
        contract_texts[contract_id] = texts[key]["context"]
        spans = {}
        for qa in texts[key]["qas"]:
            clause = next((c for c in CLAUSES if qa["id"].lower().endswith("__" + c.lower())), None)
            if clause:
                spans[clause] = [[a["answer_start"], a["answer_start"] + len(a["text"])] for a in qa["answers"]]
        # keep a label only where CUAD's two files agree with each other
        labels[contract_id] = {c: s for c, s in spans.items() if (row[f"{c}-Answer"].strip() == "Yes") == bool(s)}
    return register, contract_texts, labels
