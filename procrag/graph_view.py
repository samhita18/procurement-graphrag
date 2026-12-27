"""The clickable graph picture and the vendor profile, both read live from Neo4j."""
import json

COLOURS = {"Vendor": "#2563eb", "SAPVendor": "#64748b", "SupplyContract": "#d97706", "Material": "#059669", "RecommendationScore": "#9333ea"}
NAMES = {"Vendor": "Vendor", "SAPVendor": "SAP record", "SupplyContract": "Contract", "Material": "Material", "RecommendationScore": "Score"}

NEIGHBOURHOOD = """
MATCH (v:Vendor {vendor_id: $id})
OPTIONAL MATCH (v)-[:HAS_SAP_RECORD]->(r:SAPVendor)
WITH v, collect(r) AS records
OPTIONAL MATCH (v)-[:HAS_CONTRACT]->(c:SupplyContract)-[:COVERS]->(m:Material)
OPTIONAL MATCH (s:RecommendationScore)-[:SCORED_FOR]->(c)
OPTIONAL MATCH (m)<-[:COVERS]-(oc:SupplyContract)<-[:HAS_CONTRACT]-(o:Vendor) WHERE o <> v
RETURN properties(v) AS vendor, [r IN records | properties(r)] AS records, properties(c) AS contract, properties(m) AS material, properties(s) AS score,
       collect(DISTINCT CASE WHEN o IS NULL THEN null ELSE {vendor_id: o.vendor_id, name: o.name, contract: properties(oc)} END) AS others"""

PROFILE = """
MATCH (v:Vendor {vendor_id: $id})
OPTIONAL MATCH (v)-[:FULFILLED]->(p:PurchaseOrder)
RETURN v.name AS name, v.city AS city, v.country AS country, v.preferred AS preferred, v.status AS status, count(p) AS orders, sum(p.total_value_eur) AS spend,
       CASE WHEN count(p) = 0 THEN null ELSE 100.0 * sum(CASE WHEN p.on_time = 'Y' THEN 1 ELSE 0 END) / count(p) END AS on_time,
       CASE WHEN count(p) = 0 THEN null ELSE 100.0 * sum(CASE WHEN p.quality_incident = 'Y' THEN 1 ELSE 0 END) / count(p) END AS incidents"""

CONTRACTS = """
MATCH (v:Vendor {vendor_id: $id})-[:HAS_CONTRACT]->(c:SupplyContract)-[:COVERS]->(m:Material)
OPTIONAL MATCH (s:RecommendationScore)-[:SCORED_FOR]->(c)
OPTIONAL MATCH (c)<-[:UNDER_CONTRACT]-(p:PurchaseOrder)
WITH c, m, s, count(p) AS orders, sum(CASE WHEN p.on_time = 'Y' THEN 1 ELSE 0 END) AS good
RETURN c.contract_id AS contract, m.name AS material, m.criticality AS criticality, c.status AS status, c.end_date AS ends, c.sla_delivery_pct AS promised,
       CASE WHEN orders = 0 THEN null ELSE round(100.0 * good / orders, 1) END AS achieved, s.score AS score, s.label AS label ORDER BY contract"""


def fetch(store, query: str, **params) -> list[dict]:
    from neo4j import READ_ACCESS
    with store.driver.session(default_access_mode=READ_ACCESS) as s:
        return s.execute_read(lambda tx: [r.data() for r in tx.run(query, **params)])


def picture(store, vendor_id: str) -> tuple[list[dict], list[dict]]:
    """Nodes and edges around one vendor: its record, contracts, materials, scores, and who else supplies the same materials."""
    nodes, edges = {}, {}

    def node(label, key, name, props):
        nodes.setdefault(key, {"id": key, "label": name, "group": label, "props": {k: v for k, v in props.items() if v is not None}})

    def edge(a, b, name):
        edges.setdefault((a, b), {"from": a, "to": b, "label": name})

    for row in fetch(store, NEIGHBOURHOOD, id=vendor_id):
        node("Vendor", vendor_id, row["vendor"]["name"], row["vendor"])
        for r in row["records"]:
            node("SAPVendor", r["lifnr"], r["lifnr"], r)
            edge(vendor_id, r["lifnr"], "HAS_SAP_RECORD")
        if not row["contract"]:
            continue
        contract, material = row["contract"]["contract_id"], row["material"]["material_id"]
        node("SupplyContract", contract, contract, row["contract"])
        node("Material", material, row["material"]["name"], row["material"])
        edge(vendor_id, contract, "HAS_CONTRACT")
        edge(contract, material, "COVERS")
        if row["score"]:
            node("RecommendationScore", row["score"]["score_id"], f"{row['score']['score']}", row["score"])
            edge(row["score"]["score_id"], contract, "SCORED_FOR")
        for o in row["others"]:
            node("Vendor", o["vendor_id"], o["name"], {"vendor_id": o["vendor_id"], "name": o["name"]})
            node("SupplyContract", o["contract"]["contract_id"], o["contract"]["contract_id"], o["contract"])
            edge(o["vendor_id"], o["contract"]["contract_id"], "HAS_CONTRACT")
            edge(o["contract"]["contract_id"], material, "COVERS")
    return list(nodes.values()), list(edges.values())


def html(nodes: list[dict], edges: list[dict], centre: str) -> str:
    data = json.dumps({"nodes": nodes, "edges": edges, "centre": centre, "colours": COLOURS, "names": NAMES}).replace("<", "\\u003c")
    return PAGE.replace("__DATA__", data)


PAGE = """
<style>
body{margin:0;font:14px system-ui,sans-serif;color:#1e293b}#wrap{display:flex;height:560px;border:1px solid #cbd5e1;border-radius:8px;overflow:hidden;background:#fff}
#net{flex:1;min-width:0}#side{width:250px;border-left:1px solid #cbd5e1;padding:12px;overflow:auto;background:#f8fafc}
#side h4{margin:0 0 6px}#side dl{margin:0}#side dt{color:#475569;font-size:12px;margin-top:6px}#side dd{margin:0;overflow-wrap:anywhere}
.key{display:flex;flex-wrap:wrap;gap:4px 12px;margin:0 0 8px}.key i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px}
</style>
<div class="key" id="key"></div><div id="wrap"><div id="net"></div><div id="side"><p>Click a node to see its details and connections.</p></div></div>
<script src="https://cdn.jsdelivr.net/npm/vis-network@9.1.9/standalone/umd/vis-network.min.js"></script>
<script type="application/json" id="d">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('d').textContent),el=(t,x)=>{const e=document.createElement(t);e.textContent=x;return e};
for(const g in D.names){const s=el('span','');const i=el('i','');i.style.background=D.colours[g];s.append(i,D.names[g]);document.getElementById('key').append(s)}
const base=n=>({id:n.id,label:n.label,color:D.colours[n.group],shape:'dot',size:n.id===D.centre?26:n.group==='Vendor'?18:13,font:{size:13,color:'#1e293b'}});
const nodes=new vis.DataSet(D.nodes.map(base)),edges=new vis.DataSet(D.edges.map((e,i)=>({id:i,from:e.from,to:e.to,arrows:'to',color:{color:'#94a3b8'}})));
const net=new vis.Network(document.getElementById('net'),{nodes,edges},{layout:{randomSeed:4},physics:{barnesHut:{springLength:110},stabilization:{iterations:300}},interaction:{hover:true}});
const fit=()=>{net.setSize('100%','100%');net.redraw();net.fit()};
net.once('stabilizationIterationsDone',()=>{net.setOptions({physics:false});fit()});
let seen=0;new ResizeObserver(e=>{const w=e[0].contentRect.width;if(w&&w!==seen){seen=w;fit()}}).observe(document.getElementById('net'));   // drawn while its tab was hidden
function pick(id){const near=new Set(id?[id,...net.getConnectedNodes(id)]:D.nodes.map(n=>n.id));
 nodes.update(D.nodes.map(n=>({id:n.id,opacity:near.has(n.id)?1:.15,font:{size:13,color:near.has(n.id)?'#1e293b':'#cbd5e1'}})));
 edges.update(D.edges.map((e,i)=>({id:i,label:id&&(e.from===id||e.to===id)?e.label:'',color:{color:!id||e.from===id||e.to===id?'#94a3b8':'#e2e8f0'},font:{size:10,color:'#475569'}})));
 const side=document.getElementById('side');side.replaceChildren();if(!id){side.append(el('p','Click a node to see its details and connections.'));return}
 const n=D.nodes.find(n=>n.id===id),dl=el('dl','');for(const k in n.props)dl.append(el('dt',k.replaceAll('_',' ')),el('dd',String(n.props[k])));side.append(el('h4',D.names[n.group]+': '+n.label),dl)}
net.on('click',e=>pick(e.nodes[0]));
</script>"""
