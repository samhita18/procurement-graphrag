"""Generated SAP-style procurement data: vendors, materials, contracts, purchase orders and scores, plus a contract PDF each.

Everything here is made up with a fixed seed. No real company, order or contract is behind it, and any likeness of a name
is accidental. Vendors differ in hidden reliability, so delivery and quality rates have real structure to find.
"""
import random
from datetime import date, timedelta

TODAY = date(2026, 12, 1)          # "active" and "expired" are decided against this fixed day
N_VENDORS, N_MATERIALS, N_CONTRACTS, N_ORDERS = 50, 200, 150, 25_000

NAMES = """Vexholm Tarnquist Brelloway Ostrivane Kaldermoor Quillaby Zephrane Dunmarrow Fennowick Gravelle Hexterra Ilvermont Jorvanth
Kestrelby Lumevara Mossgarde Nordavik Orrinshaw Pellamont Querrow Ravensholt Silverquay Thornebeck Umbraline Valdessa Wrenfield Xantheria
Yarrowmere Zindelbrook Ashcombra Birkendale Corvanta Drevanis Eldermarch Falkenrath Glimmeroy Harrowgale Isenvale Juniperra Kolvetti
Larkstead Merrowind Nevarland Oakenshire Pravantis Rookhaven Stellamar Tollivane Underbryn Voltaryn""".split()
PLACES = [("Germany", "Hamburg", "GmbH", "EUR"), ("India", "Pune", "Pvt Ltd", "INR"), ("United States", "Dayton", "Inc.", "USD"),
          ("Italy", "Bergamo", "S.r.l.", "EUR"), ("Japan", "Nagoya", "K.K.", "JPY"), ("United Kingdom", "Leeds", "Ltd", "GBP")]
CATEGORIES = {
    "Fasteners": ["hex bolt", "lock nut", "threaded rod", "washer set", "rivet pack"],
    "Electrical": ["power cable", "circuit breaker", "terminal block", "relay", "fuse holder"],
    "Metals": ["steel sheet", "aluminium bar", "copper strip", "brass tube", "steel plate"],
    "Chemicals": ["cutting fluid", "epoxy resin", "degreaser", "sealant", "coolant"],
    "Safety": ["safety gloves", "face shield", "ear defenders", "fire blanket", "harness"],
    "Electronics": ["control board", "pressure sensor", "display module", "power supply", "encoder"],
    "Mechanical": ["ball bearing", "gearbox", "drive belt", "shaft coupling", "hydraulic pump"],
    "Packaging": ["pallet wrap", "carton", "foam insert", "steel strapping", "crate"]}
CLAUSES = ["late_penalty", "liability_cap", "insurance", "audit", "termination", "exclusivity", "warranty"]


def generate(seed: int = 7) -> dict[str, list[dict]]:
    rng = random.Random(seed)
    vendors, sap, hidden = [], [], {}
    for i, name in enumerate(NAMES[:N_VENDORS], 1):
        country, city, form, currency = rng.choice(PLACES)
        vendor_id, terms = f"V{i:03d}", rng.choice([30, 45, 60, 90])
        hidden[vendor_id] = (rng.uniform(0.70, 0.98), rng.uniform(0.005, 0.08))      # on time, quality incident
        vendors.append(dict(vendor_id=vendor_id, name=f"{name} {form}", country=country, city=city, preferred="Y" if rng.random() < 0.3 else "N",
                            status="Active" if rng.random() < 0.92 else "Blocked", payment_terms_days=terms, currency=currency))
        sap.append(dict(lifnr=f"{100000 + i:010d}", vendor_id=vendor_id, ktokk=rng.choice(["KRED", "LIEF"]), bukrs=rng.choice(["1000", "2000", "3000"]),
                        zterm=f"Z{terms:03d}", inco1=rng.choice(["DAP", "DDP", "FCA", "EXW"])))
    materials = []
    for i in range(1, N_MATERIALS + 1):
        category = rng.choice(list(CATEGORIES))
        materials.append(dict(material_id=f"MAT{i:04d}", name=f"{rng.choice(CATEGORIES[category]).capitalize()} {rng.choice('ABCDEFGH')}{rng.randint(10, 99)}",
                              category=category, criticality=rng.choices(["Critical", "High", "Medium", "Low"], [15, 25, 35, 25])[0],
                              plant=rng.choice(["Chennai", "Pune", "Hosur"]), lead_time_days=rng.randint(7, 60)))
    contracts, terms = [], {}
    pairs = set()
    while len(contracts) < N_CONTRACTS:
        vendor, material = rng.choice(vendors), rng.choice(materials)
        if (vendor["vendor_id"], material["material_id"]) in pairs:
            continue
        pairs.add((vendor["vendor_id"], material["material_id"]))
        start = date(2022, 1, 1) + timedelta(days=rng.randrange(0, 1500))
        end = start + timedelta(days=365 * rng.randint(1, 4))
        contract_id = f"MSA{len(contracts) + 1:03d}"
        status = "Expired" if end < TODAY else "Terminated" if rng.random() < 0.06 else "Active"
        contracts.append(dict(contract_id=contract_id, vendor_id=vendor["vendor_id"], material_id=material["material_id"],
                              title=f"Supply agreement: {vendor['name']} / {material['name']}", status=status,
                              start_date=start.isoformat(), end_date=end.isoformat(), unit_price_eur=round(rng.uniform(2, 400), 2),
                              min_order_qty=rng.choice([10, 25, 50, 100, 250]), sla_delivery_pct=rng.choice([85, 88, 90, 92, 95, 97]),
                              renewal_notice_days=rng.choice([30, 60, 90, 120])))
        terms[contract_id] = {
            "late_penalty": rng.choice([0.5, 1, 1.5, 2]) if rng.random() < 0.5 else None,        # % of order value a week
            "liability_cap": rng.choice([50, 100, 150, 200]) if rng.random() < 0.6 else None,     # % of yearly fees
            "insurance": rng.choice([1, 2, 5]) if rng.random() < 0.5 else None,                   # million euros
            "audit": True if rng.random() < 0.45 else None,
            "termination": rng.choice([30, 60, 90]) if rng.random() < 0.4 else None,              # days' notice
            "exclusivity": True if rng.random() < 0.25 else None,
            "warranty": rng.choice([12, 18, 24, 36]) if rng.random() < 0.7 else None}             # months
    orders, spans = [], []
    for c in contracts:
        first, last = date.fromisoformat(c["start_date"]), min(date.fromisoformat(c["end_date"]), TODAY)
        spans.append((c, first, (last - first).days))
    lead = {m["material_id"]: m["lead_time_days"] for m in materials}
    for i in range(1, N_ORDERS + 1):
        c, first, days = rng.choice(spans)
        on_time, incident = hidden[c["vendor_id"]]
        late = rng.random() > on_time
        quantity = c["min_order_qty"] * rng.randint(1, 8)
        planned = lead[c["material_id"]]
        orders.append(dict(po_id=f"PO{i:06d}", contract_id=c["contract_id"], vendor_id=c["vendor_id"], material_id=c["material_id"],
                           po_date=(first + timedelta(days=rng.randrange(0, max(days, 1)))).isoformat(), quantity=quantity,
                           total_value_eur=round(quantity * c["unit_price_eur"], 2), lead_days=planned + (rng.randint(1, 21) if late else -rng.randint(0, min(5, planned - 1))),
                           on_time="N" if late else "Y", quality_incident="Y" if rng.random() < incident else "N"))
    return dict(vendors=vendors, sap_vendors=sap, materials=materials, contracts=contracts, purchase_orders=orders,
                scores=_scores(contracts, orders), terms=[dict(contract_id=k, **v) for k, v in terms.items()])


def _scores(contracts, orders):
    """A weighted formula over each contract's own orders, 0 to 100. It stands in for a model's score; nothing is trained."""
    seen = {c["contract_id"]: [0, 0, 0] for c in contracts}
    for o in orders:
        s = seen[o["contract_id"]]
        s[0] += 1; s[1] += o["on_time"] == "Y"; s[2] += o["quality_incident"] == "Y"
    rows = []
    for i, c in enumerate(contracts, 1):
        n, ok, bad = seen[c["contract_id"]]
        delivery, quality = 100 * ok / n, max(0.0, 100 - 1000 * bad / n)
        score = round(0.6 * delivery + 0.4 * quality, 1)
        rows.append(dict(score_id=f"S{i:03d}", contract_id=c["contract_id"], vendor_id=c["vendor_id"], material_id=c["material_id"], score=score,
                         delivery_score=round(delivery, 1), quality_score=round(quality, 1),
                         label="Preferred" if score >= 80 else "Acceptable" if score >= 68 else "Not recommended"))
    return rows


# ------------------------------------------------------------------ contract wording

WORDING = {
    "late_penalty": [
        "If a delivery arrives after the confirmed date, the Supplier shall credit the Buyer {v}% of the value of the delayed order for each full week of delay, up to a maximum of ten weeks.",
        "Delay damages. For every completed week by which a shipment is overdue, the Buyer may deduct {v}% of the price of the goods concerned from the invoice.",
        "Should the Supplier miss an agreed delivery date, a reduction of {v}% of the order price applies per week until the goods are received."],
    "liability_cap": [
        "Except for wilful misconduct, the total liability of either party in a contract year shall not exceed {v}% of the fees paid in that year.",
        "The aggregate responsibility of each party for all claims, on whatever legal ground, is limited to {v}% of the annual contract value.",
        "Neither party can be held to pay more than {v}% of the amounts invoiced during the twelve months before the event giving rise to the claim."],
    "insurance": [
        "The Supplier shall maintain public and product liability insurance of at least EUR {v} million per occurrence and provide a certificate on request.",
        "During the term the Supplier keeps in force a liability policy with a minimum cover of EUR {v} million, issued by a recognised insurer.",
        "Cover: the Supplier must be insured against product and third-party claims for no less than EUR {v} million and prove this once a year."],
    "audit": [
        "On ten working days' notice the Buyer may inspect the Supplier's production sites and the records that relate to the goods.",
        "The Buyer, or an auditor it appoints, is entitled to examine the Supplier's books, quality files and premises once per calendar year.",
        "Records and facilities connected with this agreement shall be open to review by the Buyer during normal business hours."],
    "termination": [
        "Either party may end this agreement at any time, without giving a reason, by {v} days' written notice.",
        "The Buyer may withdraw from the agreement for convenience with {v} days' prior notice in writing.",
        "No cause is needed to terminate: a written notice of {v} days by either side is sufficient."],
    "exclusivity": [
        "For the goods listed in the annex the Buyer shall purchase its entire requirement from the Supplier during the term.",
        "The Supplier shall be the sole source of the goods for the Buyer's plants, and the Buyer will not order them elsewhere.",
        "While this agreement is in force neither party will buy or sell the listed goods with third parties in the territory."],
    "warranty": [
        "The Supplier warrants that the goods are free of defects in material and workmanship for {v} months from delivery.",
        "Goods that prove faulty within {v} months of receipt will be repaired or replaced at the Supplier's expense.",
        "A guarantee period of {v} months, starting on the day of acceptance, applies to all goods."]}
# what a contract says instead when it has no such term; some of it looks alike on purpose
WITHOUT = {
    "late_penalty": ["Delivery dates are planning dates. The Supplier will inform the Buyer promptly of any expected delay, and the parties will agree a new date.", ""],
    "liability_cap": ["Each party is liable to the other under the applicable statutory rules, without limitation in amount.", ""],
    "insurance": ["Risk in the goods passes to the Buyer on delivery. Each party bears the cost of insuring its own property.", ""],
    "audit": ["The Supplier will answer reasonable questions from the Buyer about the origin of the goods.", ""],
    "termination": ["This agreement may be ended before its expiry only for a serious breach that is not remedied within thirty days.", ""],
    "exclusivity": ["Nothing in this agreement obliges the Buyer to order exclusively from the Supplier.", ""],
    "warranty": ["The goods shall conform to the agreed specification at the time of delivery.", ""]}
HEADINGS = dict(late_penalty="Delivery", liability_cap="Liability", insurance="Risk and cover", audit="Records and cooperation",
                termination="Term and end of the agreement", exclusivity="Supply relationship", warranty="Quality of the goods")
FILLER = [
    ("Orders", "The Buyer places orders in writing or through its purchasing system. An order becomes binding when the Supplier confirms it, or when two working days have passed without objection. Quantities below the agreed minimum may be refused. Changes to a confirmed order need the consent of both sides, and extra cost caused by a change is agreed before the work starts."),
    ("Prices and payment", "Prices are net of value added tax and include standard packaging. Invoices are sent electronically and state the order number, the material number and the quantity delivered. The Buyer may withhold payment for goods that are disputed in good faith, but pays the undisputed part on time. Price reviews take place once a year and follow the published index for the main raw material."),
    ("Packaging and transport", "Goods are packed so that they withstand normal transport and storage. Each package carries a label with the material number, the batch and the production date. Hazardous goods are marked under the rules in force. Returnable containers remain the property of the party that supplied them and are sent back empty and clean."),
    ("Confidentiality", "Each party keeps commercial and technical information of the other confidential, uses it only to perform this agreement, and returns or destroys it on request. This duty continues for three years after the agreement ends. It does not cover information that is public or was already known without a duty of secrecy."),
    ("Force majeure", "A party that cannot perform because of an event outside its control, such as natural disaster, war, strike or an official order, is released from its duties for as long as the event lasts. It informs the other party without delay and takes reasonable steps to limit the effects."),
    ("Changes to the goods", "The Supplier announces changes of material, process or production site at least ninety days ahead and sends samples where the change can affect form, fit or function. The Buyer releases the change in writing before goods from the changed process are shipped."),
    ("General provisions", "Changes to this agreement are valid only in writing. If a provision is invalid, the rest stays in force. Neither party may transfer the agreement without the consent of the other. Disputes are first discussed by the managers responsible for the business; if no solution is found within sixty days, the courts at the Buyer's seat decide.")]


def contract_text(contract: dict, terms: dict, vendor: dict, material: dict) -> str:
    """The wording follows the terms exactly, with a different phrasing and order from contract to contract."""
    rng = random.Random(contract["contract_id"])
    sections = list(FILLER)
    for clause in CLAUSES:
        value = terms[clause]
        said = rng.choice(WORDING[clause]).format(v=value) if value is not None else rng.choice(WITHOUT[clause])
        if said:
            sections.append((HEADINGS[clause], said))
    rng.shuffle(sections)
    head = (f"MASTER SUPPLY AGREEMENT {contract['contract_id']}\n\nThis agreement is made between {vendor['name']}, {vendor['city']}, {vendor['country']} "
            f"(the \"Supplier\") and the Buyer. It covers the supply of {material['name']} (material {material['material_id']}). "
            f"It starts on {contract['start_date']} and runs until {contract['end_date']}.")
    return head + "".join(f"\n\n{n}. {title}\n{body}" for n, (title, body) in enumerate(sections, 1))


def write_pdf(path, text: str) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    styles = getSampleStyleSheet()
    parts = []
    for i, block in enumerate(text.split("\n\n")):
        title, _, body = block.partition("\n")
        if i == 0:
            parts.append(Paragraph(title, styles["Title"]))
        elif body:
            parts += [Paragraph(title, styles["Heading3"]), Paragraph(body, styles["BodyText"])]
        else:
            parts.append(Paragraph(title, styles["BodyText"]))
    SimpleDocTemplate(str(path), pagesize=A4, invariant=1).build(parts)


def read_pdf(path) -> str:
    from pypdf import PdfReader
    return " ".join(" ".join(page.extract_text() for page in PdfReader(path).pages).split())
