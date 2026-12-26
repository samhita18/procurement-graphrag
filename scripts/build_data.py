"""Downloads CUAD v1 and writes data/register.json, data/labels.json and data/contracts/*.txt."""
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from procrag.register import build  # noqa: E402

BASE = "https://huggingface.co/datasets/theatticusproject/cuad/resolve/main/CUAD_v1/"
TREE = "https://huggingface.co/api/datasets/theatticusproject/cuad/tree/main/CUAD_v1/full_contract_pdf?recursive=true&limit=1000"


def download(name: str) -> Path:
    target = ROOT / "data" / "raw" / name
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        print("downloading", name)
        part = target.with_suffix(".part")
        urllib.request.urlretrieve(BASE + name, part)
        part.replace(target)
    return target


def main():
    data = ROOT / "data"
    master, cuad = download("master_clauses.csv"), download("CUAD_v1.json")
    with urllib.request.urlopen(TREE) as reply:
        paths = [f["path"].split("/") for f in json.load(reply) if f["type"] == "file"]
    folders = {p[-1]: p[-2] for p in paths}
    register, texts, labels = build(master, json.loads(cuad.read_text(encoding="utf-8")), folders)
    (data / "contracts").mkdir(exist_ok=True)
    for contract_id, text in texts.items():
        (data / "contracts" / f"{contract_id}.txt").write_text(text, encoding="utf-8", newline="")
    (data / "register.json").write_text(json.dumps(register, indent=1, ensure_ascii=False), encoding="utf-8")
    (data / "labels.json").write_text(json.dumps(labels), encoding="utf-8")
    print(f"{len(register)} contracts, {sum(len(t.split()) for t in texts.values()):,} words")


if __name__ == "__main__":
    main()
