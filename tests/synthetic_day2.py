"""SYNTHETIC Day 2 test data. Every company, person, article and LLM response here is invented for testing.

Nothing in this module describes real events. `python -m tests.synthetic_day2` writes
    tests/fixtures/day2/ingestion.json      (Day 1 format, includes clean_text)
    tests/fixtures/day2/llm_script.json     (scripted LLM replies, for `extract --mock-llm`)
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.deduplication.url_normalizer import normalize_url
from app.models.article import Article
from app.models.story import StoryCluster

NOW = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)


def _dt(hours_ago: float | None):
    return None if hours_ago is None else NOW - timedelta(hours=hours_ago)


def art(source: str, host: str, path: str, title: str, text: str, hours_ago: float | None, text_source: str = "full_article") -> Article:
    url = f"https://{host}/{path}"
    norm = normalize_url(url)
    return Article(article_id=hashlib.sha1(norm.encode()).hexdigest()[:12], title=title, url=url, normalized_url=norm,
                   published_at=_dt(hours_ago), source_name=source, clean_text=text,
                   text_source=text_source if text else "none")


def cluster(title: str, arts: list[Article]) -> StoryCluster:
    cid = "c_" + hashlib.sha1("|".join(sorted(a.normalized_url for a in arts)).encode()).hexdigest()[:10]
    return StoryCluster(cluster_id=cid, canonical_title=title, articles=arts, source_urls=sorted(a.url for a in arts),
                        source_names=sorted({a.source_name for a in arts}), n_articles=len(arts),
                        matching_method="singleton" if len(arts) == 1 else "title_fuzzy",
                        similarity_score=None if len(arts) == 1 else 88.0, reason="synthetic fixture")


MERIDIAN_A = (
    "Meridian Robotics, a Boston startup building warehouse automation software, said on Tuesday that it has raised $12 million in a Series A round led by Northwind Ventures.\n"
    "Harbor Capital also participated in the round, according to a company statement.\n"
    "Founded in 2024 by two former logistics engineers, Meridian says its platform reduces picking errors in early customer deployments.\n"
    "The company plans to use the new capital to double its engineering team and expand pilots with three national logistics providers over the next two quarters.")
MERIDIAN_B = (
    "Warehouse automation startup Meridian Robotics closed a $12 million Series A round, the Boston company announced this week.\n"
    "Northwind Ventures led the financing, with participation from Harbor Capital, and Meridian said it will hire across engineering and sales.\n"
    "The startup sells software that coordinates picking robots inside distribution centers and says early pilots cut errors. It declined to share revenue.")
MERIDIAN_C = (
    "Meridian Robotics has closed a $12 million Series A round, the company said. Northwind Ventures led the round and Harbor Capital joined.\n"
    "The Boston-based startup builds warehouse automation software and plans to grow its engineering team over the next two quarters.\n"
    "Meridian was founded in 2024 and is working with logistics providers on pilots of its picking-error reduction platform.")
BETA = (
    "Beta Labs has appointed Priya Raman, previously a vice president of engineering at Google Cloud, as its new chief technology officer, the company confirmed on Monday.\n"
    "Raman will lead a 60-person platform organization and oversee the rollout of the company's inference infrastructure.\n"
    "In a statement, chief executive Tom Alvarez said the hire reflects a push to professionalize engineering ahead of a planned fundraising round next year.")
GAMMA = (
    "Gamma Systems is hiring across engineering and go-to-market as the seed-stage company prepares for its public launch early next year, according to a post on its careers page.\n"
    "Open roles include a founding backend engineer, a developer advocate and a head of sales, with compensation advertised between $140,000 and $190,000 plus equity.\n"
    "The ten-person team works from Berlin and Lisbon and says it will sponsor visas for senior candidates who want to relocate to either city.")
ORBIT = (
    "Orbit Freight builds route-optimization software for regional trucking fleets. The Austin company's platform ingests dispatch and telematics data to cut empty miles.\n"
    "Orbit says fleets using the product reduced deadhead miles by 11 percent in a 90-day pilot.\n"
    "Regional carriers, which operate on thin margins, have been slow to adopt such tools, according to industry analysts.")
PIXEL = (
    "Pixel Forge, a Lisbon game-tools startup, has raised $8 million in seed funding led by Harbor Capital, the company said on Wednesday.\n"
    "The money will fund the launch of its asset-pipeline product for small studios. Pixel Forge was founded in 2025.")
SPORTS = ("City FC beat Rovers 3-1 on Saturday in front of a sold-out crowd. The winning goal came in the 78th minute after a long spell of pressure.\n"
          "The manager praised the squad's discipline and said the team would now focus on the cup quarter-final next month, with several players returning from injury.")
RIVET = (
    "Rivet AI has closed a $5 million pre-seed round, according to a post on the company's blog. The round was led by Quartz Angels.\n"
    "Rivet AI builds tooling for evaluating language-model applications and says it has twelve paying design partners.")
QUARTZ = (
    "Quartz Health has named Dana Okafor as its head of product, the company said on Thursday.\n"
    "Okafor joins from a Series B analytics startup; Quartz did not disclose her previous title. She starts in January and will report to the chief executive.")
BROKEN = ("Lumen Data announced a new data-catalog product aimed at mid-size companies on Tuesday, saying it connects to common warehouses.\n"
          "The company, based in Toronto, described the launch as the first step in a broader platform strategy and will host a webinar next week.")
AUTH = ("Vexta Pay is expanding its payments platform to three new markets, the company said on Monday, adding local currency support for merchants.\n"
        "The Singapore startup says the expansion follows strong demand from small online retailers and will be supported by a new regional team.")
LOWREL = ("Acme Furniture opened a new showroom downtown on Friday, featuring a range of sofas and dining tables from regional makers.\n"
          "The retailer says it plans seasonal discounts through the end of the month and extended opening hours on weekends for shoppers.")
ZEPHYR_1 = ("Zephyr Bio, a Cambridge biotech tools startup, said it raised $20 million in a Series A round led by Orchard Partners.\n"
            "The company develops instruments for sequencing single cells and plans to expand its manufacturing capacity during the coming year.")
ZEPHYR_2 = ("Zephyr Bio has secured $25 million in Series A funding led by Orchard Partners, according to a regulatory filing seen by Beta News.\n"
            "The Cambridge company makes single-cell sequencing instruments and told investors it will add manufacturing capacity.")


def build_clusters() -> dict[str, StoryCluster]:
    c = {}
    a1 = art("Alpha Tech", "alpha-tech.example.com", "news/meridian-series-a?utm_source=rss", "Meridian Robotics raises $12M Series A", MERIDIAN_A, 20)
    a2 = art("Gamma Wire", "gammawire.example.net", "wire/meridian-series-a", "Meridian Robotics raises $12M Series A", MERIDIAN_A, 19)  # verbatim syndicated copy
    a3 = art("Beta News", "beta-news.example.org", "2026/12/meridian-closes-series-a", "Meridian Robotics closes $12 million Series A", MERIDIAN_B, 18)
    c["meridian"] = cluster("Meridian Robotics raises $12M Series A", [a1, a2, a3])
    c["meridian_dup"] = cluster("Meridian Robotics lands Series A funding", [art("Delta Daily", "deltadaily.example.com", "tech/meridian-round", "Meridian Robotics lands Series A funding", MERIDIAN_C, 15)])
    c["beta"] = cluster("Beta Labs hires former Google VP as CTO", [
        art("Alpha Tech", "alpha-tech.example.com", "news/beta-labs-cto", "Beta Labs hires former Google VP as CTO", BETA, 30),
        art("Delta Daily", "deltadaily.example.com", "tech/beta-labs-new-cto", "Beta Labs names Priya Raman CTO", BETA.replace("confirmed on Monday", "said on Monday"), 29)])
    c["gamma"] = cluster("Gamma Systems is hiring as it nears launch", [art("Beta News", "beta-news.example.org", "2026/12/gamma-hiring", "Gamma Systems is hiring as it nears launch", GAMMA, 50)])
    c["orbit"] = cluster("Orbit Freight cuts empty miles for regional fleets", [art("Delta Daily", "deltadaily.example.com", "tech/orbit-freight", "Orbit Freight cuts empty miles for regional fleets", ORBIT, 8)])
    c["pixel"] = cluster("Pixel Forge raises $8M seed", [art("Alpha Tech", "alpha-tech.example.com", "news/pixel-forge-seed", "Pixel Forge raises $8M seed", PIXEL, 6)])
    c["sports"] = cluster("City FC beat Rovers 3-1", [art("Metro Sport", "metrosport.example.com", "football/city-rovers", "City FC beat Rovers 3-1", SPORTS, 40)])
    c["rivet"] = cluster("Rivet AI closes pre-seed round", [art("Beta News", "beta-news.example.org", "2026/12/rivet-pre-seed", "Rivet AI closes pre-seed round", RIVET, None)])
    c["quartz"] = cluster("Quartz Health names head of product", [art("Alpha Tech", "alpha-tech.example.com", "news/quartz-head-of-product", "Quartz Health names head of product", QUARTZ, 12)])
    c["broken"] = cluster("Lumen Data launches data catalog", [art("Delta Daily", "deltadaily.example.com", "tech/lumen-catalog", "Lumen Data launches data catalog", BROKEN, 10)])
    c["auth"] = cluster("Vexta Pay expands to three markets", [art("Alpha Tech", "alpha-tech.example.com", "news/vexta-expands", "Vexta Pay expands to three markets", AUTH, 9)])
    c["empty"] = cluster("Delta Bio spins out from university lab", [art("Beta News", "beta-news.example.org", "news/delta-bio", "Delta Bio spins out from university lab", "", 7, "none")])
    c["lowrel"] = cluster("Acme Furniture opens downtown showroom", [art("Metro Sport", "metrosport.example.com", "lifestyle/acme-furniture", "Acme Furniture opens downtown showroom", LOWREL, 14)])
    c["zephyr1"] = cluster("Zephyr Bio raises $20M Series A", [art("Alpha Tech", "alpha-tech.example.com", "news/zephyr-20m", "Zephyr Bio raises $20M Series A", ZEPHYR_1, 22)])
    c["zephyr2"] = cluster("Zephyr Bio secures $25M Series A", [art("Delta Daily", "deltadaily.example.com", "tech/zephyr-25m", "Zephyr Bio secures $25M Series A", ZEPHYR_2, 21)])
    return c


def _urls(cl: StoryCluster) -> list[str]:
    return [a.url for a in cl.articles]


def build_script(c: dict[str, StoryCluster]) -> dict[str, list[dict]]:
    """Scripted LLM replies. Includes deliberately WRONG output (hallucinations, malformed JSON, errors)."""
    m, mu = c["meridian"], c["meridian"].articles
    q_amount = "raised $12 million in a Series A round led by Northwind Ventures"
    s = {}
    s[m.cluster_id] = [{"json": {
        "category": "fundraising", "relevance": "high", "relevance_reason": "Series A announcement by a startup",
        "headline": "Meridian Robotics raises $12M Series A led by Northwind Ventures",
        "source_urls": [mu[0].url, mu[2].url], "company": "Meridian Robotics", "round": "Series A", "amount": "$12M",
        "investors": ["Northwind Ventures", "Harbor Capital"],
        "summary": "Meridian Robotics raised $12 million in a Series A round led by Northwind Ventures.",
        "evidence": [{"field": "amount", "quote": q_amount, "source_url": mu[0].url},
                     {"field": "summary", "quote": q_amount, "source_url": mu[0].url},
                     {"field": "investors", "quote": "Northwind Ventures led the financing, with participation from Harbor Capital", "source_url": mu[2].url}],
        "uncertain_claims": []}}]
    md = c["meridian_dup"]
    s[md.cluster_id] = [{"json": {
        "category": "fundraising", "relevance": "high", "headline": "Meridian Robotics lands $12M Series A", "source_urls": _urls(md),
        "company": "Meridian Robotics", "round": "Series A", "amount": "$12 million", "investors": ["Northwind Ventures", "Harbor Capital"],
        "summary": "Meridian Robotics has closed a $12 million Series A round.",
        "evidence": [{"field": "summary", "quote": "Meridian Robotics has closed a $12 million Series A round", "source_url": _urls(md)[0]}]}}]
    b = c["beta"]
    s[b.cluster_id] = [
        {"error": "transient", "code": "llm_http_503"},  # retried, then succeeds
        {"json": {"category": "talent_move", "relevance": "high", "headline": "Beta Labs appoints Priya Raman as chief technology officer",
                  "source_urls": [_urls(b)[0]], "person": "Priya Raman", "previous_role": "Vice President of Engineering at Google Cloud",
                  "new_role": "CTO", "summary": "Beta Labs appointed Priya Raman as its new chief technology officer.",
                  "evidence": [{"field": "summary", "quote": "has appointed Priya Raman, previously a vice president of engineering at Google Cloud, as its new chief technology officer",
                                "source_url": _urls(b)[0]}]}}]
    g = c["gamma"]
    s[g.cluster_id] = [{"json": {"category": "startup_hiring", "relevance": "high", "headline": "Gamma Systems is hiring ahead of launch",
                                 "source_urls": _urls(g), "company": "Gamma Systems", "stage": "seed-stage",
                                 "notable_roles": ["founding backend engineer", "developer advocate", "head of sales"],
                                 "apply_or_source_url": _urls(g)[0]}}]
    o = c["orbit"]
    s[o.cluster_id] = [{"json": {
        "category": "company_spotlight", "relevance": "medium", "headline": "Orbit Freight targets empty miles for regional fleets",
        "source_urls": _urls(o), "company": "Orbit Freight", "what_they_do": "builds route-optimization software for regional trucking fleets",
        "why_it_matters": "Regional carriers operate on thin margins and have been slow to adopt such tools.",
        "evidence": [{"field": "what_they_do", "quote": "builds route-optimization software for regional trucking fleets", "source_url": _urls(o)[0]},
                     {"field": "why_it_matters", "quote": "Regional carriers, which operate on thin margins, have been slow to adopt such tools", "source_url": _urls(o)[0]}]}}]
    p = c["pixel"]
    s[p.cluster_id] = [{"json": {  # HALLUCINATED: wrong amount/round, invented investor, invented city, fabricated quote
        "category": "fundraising", "relevance": "high", "headline": "Pixel Forge lands $18M Series A", "source_urls": _urls(p),
        "company": "Pixel Forge", "round": "Series A", "amount": "$18M", "investors": ["Harbor Capital", "Zenith Partners"],
        "summary": "Pixel Forge raised $18 million and will open an office in Tokyo.",
        "evidence": [{"field": "summary", "quote": "raised $18 million in Series A funding and will open an office in Tokyo", "source_url": _urls(p)[0]}]}}]
    sp = c["sports"]
    s[sp.cluster_id] = [{"json": {"category": "off_topic", "relevance": "none", "relevance_reason": "football match report", "source_urls": []}}]
    r = c["rivet"]
    s[r.cluster_id] = [{"json": {"category": "fundraising", "relevance": "high", "headline": "Rivet AI closes $5M pre-seed", "source_urls": _urls(r),
                                 "company": "Rivet AI", "round": "pre-seed", "amount": "$5 million", "investors": ["Quartz Angels"], "summary": None,
                                 "evidence": [{"field": "amount", "quote": "closed a $5 million pre-seed round", "source_url": _urls(r)[0]}]}}]
    qz = c["quartz"]
    s[qz.cluster_id] = [
        {"text": "Sure! Here is the data: {category: talent_move, person: Dana Okafor"},  # malformed -> repair prompt
        {"json": {"category": "talent_move", "relevance": "medium", "headline": "Quartz Health names Dana Okafor head of product",
                  "source_urls": _urls(qz), "person": "Dana Okafor", "previous_role": "unknown", "new_role": "head of product",
                  "summary": "Quartz Health named Dana Okafor as its head of product.",
                  "evidence": [{"field": "summary", "quote": "Quartz Health has named Dana Okafor as its head of product", "source_url": _urls(qz)[0]}],
                  "uncertain_claims": ["Previous title was not disclosed."]}}]
    s[c["broken"].cluster_id] = [{"text": "not json at all"}, {"text": "{\"category\": \"fundraising\", \"relevance\": \"high\"}"}]  # repair also fails schema
    s[c["auth"].cluster_id] = [{"error": "permanent", "code": "llm_http_401"}]
    s[c["lowrel"].cluster_id] = [{"json": {"category": "company_spotlight", "relevance": "low", "source_urls": _urls(c["lowrel"]),
                                           "company": "Acme Furniture", "what_they_do": "opened a new showroom downtown"}}]
    for key, amt in (("zephyr1", "$20 million"), ("zephyr2", "$25 million")):
        z = c[key]
        s[z.cluster_id] = [{"json": {"category": "fundraising", "relevance": "high", "headline": f"Zephyr Bio raises {amt} Series A", "source_urls": _urls(z),
                                     "company": "Zephyr Bio", "round": "Series A", "amount": amt, "investors": ["Orchard Partners"]}}]
    return s


def ingestion_json(c: dict[str, StoryCluster]) -> dict:
    return {"_note": "SYNTHETIC test data. All companies, people and articles are invented.",
            "run": {"run_id": "synthetic-day1-run"}, "clusters": [cl.model_dump(mode="json") for cl in c.values()], "blocked_merges": []}


if __name__ == "__main__":
    out = Path(__file__).parent / "fixtures" / "day2"
    out.mkdir(parents=True, exist_ok=True)
    cl = build_clusters()
    (out / "ingestion.json").write_text(json.dumps(ingestion_json(cl), indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "llm_script.json").write_text(json.dumps(build_script(cl), indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote fixtures to {out}")
