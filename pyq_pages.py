"""Generate previous-year question (PYQ) pages from the assam-exam-pyq dataset.

Pages built:
  /question-papers/                      hub of all papers, grouped by exam
  /question-papers/<paper-slug>/         one full paper: every question, options, answer, explanation
  /questions/                            hub of topic pages
  /questions/<topic-slug>/               every question on one topic, across all exams
  /questions/<exam>/<topic-slug>/        curated practice guides with worked solutions

Competitors mostly host scanned PDFs. These pages are text, so every question is indexable.

The hand-checked papers are read from dataset/ in a local checkout of github.com/axomrank/assam-exam-pyq
(default ../assam-exam-pyq; CI checks it out into ./pyq-data).
"""
import collections
import csv
import html
import itertools
import json
import re
import shutil
from pathlib import Path

EXAMS = {
    # dataset code: (display name, url slug, short name for titles)
    "ADRE": ("ADRE (Assam Direct Recruitment Exam)", "adre", "ADRE"),
    "APSC-CCE-Prelims": ("APSC CCE Prelims", "apsc-cce-prelims", "APSC CCE Prelims"),
    "Assam-Police-SI": ("Assam Police SI", "assam-police-si", "Assam Police SI"),
    "Assam-Police-Constable": ("Assam Police Constable", "assam-police-constable", "Assam Police Constable"),
    "TET": ("Assam TET", "assam-tet", "Assam TET"),
    "DME": ("DME Assam", "dme-assam", "DME Assam"),
}
EXAM_ORDER = list(EXAMS)
# Dataset exam codes that share a blog exam (the dataset split HS TET from TET on 29 Nov 2026;
# the Higher Secondary papers keep their assam-tet-2021-paper-* URLs).
EXAM_ALIASES = {"HS-TET": "TET"}

ANSWER_SOURCE = {
    "official_final_key": "Official final answer key",
    "official_provisional_key": "Official provisional answer key",
    "worked_solution": "Worked solution by AxomRank (no official key was published)",
    "editorial_solution": "Editorially revised practice question (the original had a defect)",
}

MIN_TOPIC_QUESTIONS = 12
GITHUB = "https://github.com/axomrank/assam-exam-pyq"
FEATURED = [
    ("saraighat-mughal-commander", "Who commanded the Mughal army at Saraighat?",
     "Ram Singh of Amber commanded the Mughal expedition. Aurangzeb sent him, and Lachit Borphukan led the Ahom forces.",
     "adre-2024-grade-3-driver-question-paper", "102", "battle-of-saraighat"),
    ("brahmaputra-south-bank-dikhow", "Which bank of the Brahmaputra does Dikhow join?",
     "Dikhow joins the Brahmaputra from the south. The Assam Water Resources Department includes Dikhow in its south-bank list.",
     "adre-2022-grade-3-graduate-question-paper", "44", "rivers-of-assam"),
    ("sankardeva-ankiya-nat", "What is Sankardeva’s one-act play form called?",
     "The form is Ankiya Nat. The Barpeta district administration describes Ankiya Geet as songs composed for the plays.",
     "adre-2022-grade-4-class-8-question-paper", "48", "sankardeva-and-sattras"),
]


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def topic_slug(subject, topic):
    """assam-history, number-system ... (generic topic names keep their subject prefix)."""
    return slugify(subject + "-" + topic) if topic in ("Miscellaneous",) else slugify(topic)


def paper_slug(p):
    """adre-2024-grade-iii-hsslc-question-paper, apsc-cce-prelims-2023-gs-i-question-paper ..."""
    code = p["paper_code"]
    code = re.sub(r"^G3-P\d-", "grade-3-", code)
    code = re.sub(r"^G4-P\d-", "grade-4-", code)
    code = re.sub(r"^G3-", "grade-3-", code)
    code = code.replace("Degree", "graduate").replace("ClassVIII", "class-8").replace("NonTechnical", "non-technical")
    if p["exam"].startswith("Assam-Police"):
        code = ""  # one paper per exam: assam-police-si-2025-question-paper
    return "-".join(x for x in (EXAMS[p['exam']][1], p['year'], slugify(code), "question-paper") if x)


def paper_name(p):
    """Human name used in titles, e.g. 'ADRE 2024 Grade III (HSSLC) paper'."""
    short = EXAMS[p["exam"]][2]
    t = p["paper_title"]
    if p["exam"] == "ADRE":
        grade = "Grade III" if p["paper_code"].startswith("G3") else "Grade IV"
        level = {"HSSLC": "HSSLC", "Degree": "Graduate", "Driver": "Driver", "HSLC": "HSLC",
                 "ClassVIII": "Class VIII"}[p["paper_code"].split("-")[-1]]
        return f"{short} {p['year']} {grade} {level}"
    if p["exam"] == "APSC-CCE-Prelims":
        return f"{short} {p['year']} {p['paper_code'].replace('-', ' ')}"
    if p["exam"] == "TET":
        if p["year"] == "2021" and p["paper_code"] in {"Paper-I", "Paper-II"}:
            label = "Paper I" if p["paper_code"] == "Paper-I" else "Paper II (Commerce)"
            return f"Assam Higher Secondary TET {p['year']} {label}"
        return f"{short} {p['year']} {p['paper_code'].replace('-', ' ')}"
    if p["exam"] == "DME":
        return f"{short} {p['year']} Grade III {'Technical' if 'Technical' == p['paper_code'].split('-')[-1] else 'Non-Technical'}"
    return f"{short} {p['year']}"


def text(s):
    return html.escape(s or "").replace("\n", "<br>")


def answer_letters(a):
    return [x.strip() for x in (a or "").split(",") if x.strip()]


def load(pyq_dir):
    """Read the hand-checked papers (records with checked: true) from dataset/ in an assam-exam-pyq checkout."""
    pyq = Path(pyq_dir)
    meta = pyq / "pipeline" / "checked_bank" / "papers.json"
    if not meta.exists():
        return None
    catalog, rows = [], []
    flag = lambda v: "1" if v else "0"
    for m in json.loads(meta.read_text(encoding="utf-8")):
        d = f'dataset/exams/{m["exam"]}/{m["cycle"]}'
        catalog.append(dict(exam=m["exam"], year=int(m["cycle"]), paper_code=m["paper"], paper_title=m["title"], questions=m["questions"],
                            note=m.get("note"), missing_q_nos=m.get("missing_q_nos") or [], source_pdf=f'{d}/papers/{m["paper"]}.pdf'))
        for q in json.loads((pyq / d / "questions" / f'{m["paper"]}.json').read_text(encoding="utf-8")):
            if not q.get("checked"):
                continue
            o = q.get("options") or {}
            rows.append({"id": q["id"], "exam": q["exam"], "year": str(q["cycle"]), "paper_code": q["paper"], "q_no": str(q["q_no"]),
                         "paper_title": m["title"], "conducting_body": m.get("conducting_body") or "", "booklet_set": m.get("booklet_set") or "",
                         "source_pdf": f'{d}/papers/{m["paper"]}.pdf',
                         "context": q.get("context") or "", "question": q.get("question") or "",
                         **{f"option_{k.lower()}": o.get(k) or "" for k in "ABCD"},
                         "answer": q.get("answer") or "", "answer_note": q.get("answer_note") or "", "answer_source": q.get("answer_source") or "",
                         "images": "|".join(f"{d}/{i}" for i in q.get("images") or []),
                         "subject": q.get("subject") or "", "topic": q.get("topic") or "", "subtopic": q.get("subtopic") or "",
                         "needs_review": flag(q.get("needs_review")), "classification_needs_review": flag(q.get("classification_needs_review")),
                         "editorially_revised": flag(q.get("editorially_revised")), "revision_note": q.get("revision_note") or ""})
    for r in rows:
        r["exam"] = EXAM_ALIASES.get(r["exam"], r["exam"])
    catalog = [dict(c, exam=EXAM_ALIASES.get(c["exam"], c["exam"])) for c in catalog]
    by_paper = collections.defaultdict(list)
    for r in rows:
        by_paper[(r["exam"], str(r["year"]), r["paper_code"])].append(r)
    for qs in by_paper.values():
        qs.sort(key=lambda r: int(r["q_no"]))
    papers = []
    for c in catalog:
        key = (c["exam"], str(c["year"]), c["paper_code"])
        if key in by_paper and c["exam"] in EXAMS:
            c = dict(c, year=str(c["year"]))
            c["slug"] = paper_slug(c)
            c["name"] = paper_name(c)
            if c["name"].startswith("Assam Higher Secondary TET"):
                c["paper_title"] = c["name"]
            c["qs"] = by_paper[key]
            papers.append(c)
    papers.sort(key=lambda p: (EXAM_ORDER.index(p["exam"]), -int(p["year"]), p["paper_code"]))
    return pyq, papers, rows


def topic_reference(base, subject, topic, published_topics, *, bold=False):
    slug = topic_slug(subject, topic)
    label = html.escape(topic)
    if bold:
        label = f"<strong>{label}</strong>"
    if slug in published_topics:
        return f'<a href="{base}/questions/{slug}/">{label}</a>'
    return label


def question_html(r, base, *, img_base, paper_link=None, published_topics=(), show_answer=False):
    opts = []
    letters = answer_letters(r["answer"])
    for L in "abcd":
        v = r.get(f"option_{L}", "")
        if v:
            opts.append(f'<li><span class="ol">{L.upper()}.</span><span>{text(v)}</span></li>')
    imgs = "".join(
        f'<img src="{img_base}/{html.escape(p.split("exams/", 1)[-1])}" alt="Figure for question {r["q_no"]}" loading="lazy">'
        for p in r["images"].split("|") if p
    )
    if r["answer"] == "ALL":
        ans = "All options are accepted"
    elif letters:
        parts = []
        for L in letters:
            v = r.get(f"option_{L.lower()}", "")
            parts.append(f"({L}) {text(v)}" if v else f"({L})")
        ans = " · ".join(parts)
    else:
        ans = "No single answer could be confirmed"
    explanation = r.get("editorial_explanation")
    if explanation:
        note = f'<p class="why"><strong>Worked solution.</strong> {text(explanation)}</p>'
    else:
        note = f'<p class="why">{text(r["answer_note"])}</p>' if r["answer_note"] else ""
    src = ANSWER_SOURCE.get(r["answer_source"], r["answer_source"])
    rev = f'<p class="flag">{text(r["revision_note"].split(".")[0])}.</p>' if r["editorially_revised"] == "1" else ""
    where = []
    if paper_link:
        where.append(paper_link)
    if not paper_link and r["topic"]:
        where.append(topic_reference(base, r["subject"], r["topic"], published_topics))
    else:
        where.append(html.escape(r["subject"]))
    ctx = f'<p class="ctx">{text(r["context"])}</p>' if r["context"] else ""
    return f"""<li class="q" id="q{r['q_no']}" value="{r['q_no']}">
  {ctx}<p class="qt">{text(r['question'])}</p>{imgs}
  <ol class="opts">{''.join(opts)}</ol>
  <details{' open' if show_answer else ''}><summary><span class="answer-closed">Show answer</span><span class="answer-open">Hide answer</span></summary><p class="ans"><strong>Answer:</strong> {ans}</p>{note}{rev}<p class="src">{html.escape(src)}</p></details>
  <p class="qmeta">{' · '.join(where)}</p>
</li>"""


def practice_items(questions, paper_by_key, base, img_base, *, show_answers=False):
    items = []
    for r in questions:
        paper = paper_by_key[(r["exam"], str(r["year"]), r["paper_code"])]
        link = f'<a href="{base}/question-papers/{paper["slug"]}/#q{r["q_no"]}">{html.escape(paper["name"])}, Q{r["q_no"]}</a>'
        items.append(question_html(r, base, img_base=img_base, paper_link=link, show_answer=show_answers)
                     .replace(f'id="q{r["q_no"]}" value="{r["q_no"]}"', ""))
    return "".join(items)


def reviewed_questions(entries, eligible_rows, label):
    """Resolve curated IDs and reject changes that would invalidate their explanations."""
    reviewed = {}
    for entry in entries:
        question_id = entry["id"]
        row = eligible_rows.get(question_id)
        answer = entry["answer"]
        if (question_id in reviewed or row is None or answer not in "ABCD" or len(answer) != 1
                or row["answer_source"] != "official_final_key" or row["answer"] != answer
                or not row[f"option_{answer.lower()}"] or not row["question"].strip()
                or any(row[field] != "0" for field in ("needs_review", "classification_needs_review", "editorially_revised"))
                or not entry["explanation"].strip()):
            raise ValueError(f"{label}: invalid reviewed question {question_id}")
        reviewed[question_id] = {**row, "editorial_explanation": entry["explanation"]}
    return reviewed


def guide_links(guides, base, heading):
    if not guides:
        return ""
    links = "".join(f'<li><a href="{base}/{g["path"]}/">{html.escape(g["title"])}</a></li>' for g in guides)
    return f'<h2>{heading}</h2><ul>{links}</ul>'


def render_guide(guide, site, page, out, urls, paper_by_key, paper_downloads):
    base = site["base_url"]
    canonical = f"{base}/{guide['path']}/"
    parent = f"{base}/questions/{guide['topic_slug']}/"
    questions = guide["reviewed"]
    img_base = f"{base}/pyq-img"
    counts = collections.Counter((q["exam"], q["year"], q["paper_code"]) for q in questions)
    coverage = []
    for key, n in sorted(counts.items()):
        paper = paper_by_key[key]
        slug = paper["slug"]
        key_url = html.escape(paper_downloads[slug]["key"]["url"])
        coverage.append(f'<tr><td><a href="{base}/question-papers/{slug}/">{html.escape(paper["name"])}</a></td>'
                        f'<td>{n}</td><td><a href="{key_url}" aria-label="{html.escape(paper["name"])} final key PDF">PDF</a></td></tr>')
    methods = "".join(f'<li>{text(item)}</li>' for item in guide["methods"])
    faq = "".join(f'<h3>{text(q)}</h3><p>{text(a)}</p>' for q, a in guide["faq"])
    title = guide["title"]
    body = f'''<article class="post wrap pyq">
  <nav class="crumbs" aria-label="Breadcrumb"><a href="{base}/">Blog</a> › <a href="{base}/questions/">Questions by topic</a> › <a href="{parent}">{text(guide["topic"])}</a></nav>
  <h1>{text(title)}</h1>
  <p class="dek">{text(guide["intro"])}</p>
  <p class="jump-link"><a href="#practice">Jump to the practice questions</a></p>
  <div class="prose"><h2>How to approach these questions</h2><ul>{methods}</ul></div>
  <h2>Worked examples</h2>
  <ol class="qs">{practice_items(questions[:2], paper_by_key, base, img_base, show_answers=True)}</ol>
  <h2 id="practice">Try the remaining {len(questions) - 2} questions</h2>
  <ol class="qs" start="3">{practice_items(questions[2:], paper_by_key, base, img_base)}</ol>
  <div class="prose">
  <h2>Paper coverage</h2>
  <p>This set contains {len(questions)} selected questions. The answer choices follow the SLRC final keys. AxomRank wrote the worked explanations.</p>
  <table><thead><tr><th>Paper</th><th>Questions in this set</th><th>Final key</th></tr></thead><tbody>{''.join(coverage)}</tbody></table>
  <h2>Frequently asked questions</h2>{faq}
  <h2>Sources</h2><p>See the paper and final-key links above and the <a href="{GITHUB}">AxomRank previous-year question dataset</a>. Use the <a href="{base}/{EXAMS[guide["exam"]][1]}/">exam preparation hub</a> to find more papers.</p>
  </div>
</article>'''
    jsonld = [
        {"@context": "https://schema.org", "@type": "LearningResource", "name": title,
         "description": guide["description"], "url": canonical, "inLanguage": "en-IN",
         "learningResourceType": "Practice questions", "isAccessibleForFree": True,
         "numberOfQuestions": len(questions), "teaches": guide["topic"], "dateModified": guide["updated"]},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Questions by topic", "item": f"{base}/questions/"},
            {"@type": "ListItem", "position": 2, "name": guide["topic"], "item": parent},
            {"@type": "ListItem", "position": 3, "name": title, "item": canonical}]},
        {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in guide["faq"]]},
    ]
    d = out / guide["path"]
    d.mkdir(parents=True, exist_ok=False)
    (d / "index.html").write_text(page(site, title=f"{title} | AxomRank", description=guide["description"],
                                      canonical=canonical, body=body, jsonld=jsonld, og_type="article"), encoding="utf-8")
    urls.append((canonical, guide["updated"]))


def build(site, page, out, urls, utm, pyq_data, posts, paper_downloads, editorial):
    pyq, papers, rows = pyq_data
    base = site["base_url"]
    img_base = f"{base}/pyq-img"
    paper_by_key = {(p["exam"], p["year"], p["paper_code"]): p for p in papers}
    topics = collections.defaultdict(list)
    for r in rows:
        if r["topic"] and (r["exam"], str(r["year"]), r["paper_code"]) in paper_by_key:
            topics[(r["subject"], r["topic"])].append(r)
    published_topics = {topic_slug(s, t) for (s, t), qs in topics.items() if len(qs) >= MIN_TOPIC_QUESTIONS}
    guides = []
    for guide in editorial["guides"]:
        if guide.get("draft") or not any(p["exam"] == guide["exam"] for p in papers):
            continue
        subject, topic = guide["subject"], guide["topic"]
        slug = topic_slug(subject, topic)
        path = f"questions/{EXAMS[guide['exam']][1]}/{slug}"
        eligible = {q["id"]: q for q in topics[subject, topic] if q["exam"] == guide["exam"]}
        selected = list(reviewed_questions(guide["questions"], eligible, path).values())
        stems = {re.sub(r"\W+", " ", f"{q['context']} {q['question']}".casefold()).strip() for q in selected}
        if slug not in published_topics or len(stems) != len(selected) or len(selected) < 12 or len({
                (q["year"], q["paper_code"]) for q in selected}) < 2:
            raise ValueError(f"{path}: expected at least 12 distinct reviewed questions across two or more papers")
        guides.append({**guide, "path": path, "topic_slug": slug, "reviewed": selected})

    # Copy only the figures the pages use.
    for r in rows:
        for p in r["images"].split("|"):
            if p:
                dst = out / "pyq-img" / p.split("exams/", 1)[-1]
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(pyq / p, dst)

    # ---- one page per paper ----
    for p in papers:
        qs = p["qs"]
        upgrade = editorial["paper_solutions"].get(p["slug"])
        worked = ""
        if upgrade:
            examples = reviewed_questions(upgrade["questions"], {q["id"]: q for q in qs}, p["slug"])
            qs = [examples.get(q["id"], q) for q in qs]
            jump = " · ".join(f'<a href="#q{q["q_no"]}">Q{q["q_no"]}</a>' for q in examples.values())
            worked = f'<aside class="note"><p><strong>Worked solutions</strong></p><p>Open “Show answer” at {jump} to see how AxomRank worked through the final-key answer.</p></aside>'
        n = len(qs)
        canonical = f"{base}/question-papers/{p['slug']}/"
        sources = collections.Counter(r["answer_source"] for r in qs)
        src_lines = "".join(f"<li>{ANSWER_SOURCE.get(k, k)}: {v} questions</li>" for k, v in sources.most_common())
        subj = collections.Counter(r["subject"] for r in qs)
        subj_rows = "".join(
            f"<tr><td>{html.escape(s)}</td><td>{c}</td><td>{round(100 * c / n)}%</td></tr>" for s, c in subj.most_common())
        has_official = any(k.startswith("official") for k in sources)
        key_word = "official answer key" if has_official else "answers and explanations"
        title = f"{p['name']} Question Paper with Answers ({n} Questions)"
        desc = (f"{n} available questions from the {p['name']} paper, with {key_word}, "
                f"subject-wise breakdown and free practice. Conducted by {qs[0]['conducting_body'] or 'the board'}.")[:160]
        if upgrade:
            title = f"{p['name']} Question Paper, Final Key and Solutions"
            desc = f"Download the {p['name']} booklet and its final key. Practise {n} questions online with worked solutions for selected questions."
        coverage = f'<aside class="note"><p>{html.escape(p["note"])}</p></aside>' if p.get("note") else ""
        app_cta = utm(site["app_url"] + "/", p["slug"], "cta")
        others = [o for o in papers if o["exam"] == p["exam"] and o is not p]
        related = "".join(f'<li><a href="{base}/question-papers/{o["slug"]}/">{html.escape(o["name"])} paper</a></li>' for o in others)
        qlist = "".join(question_html(r, base, img_base=img_base, published_topics=published_topics) for r in qs)
        download = paper_downloads.get(p["slug"])
        pdf = download["url"] if download else f"{GITHUB}/blob/main/{p['source_pdf']}"
        pdf_label = "Download question paper PDF" if download else "View question paper PDF"
        pdf_key = (f' · <a href="{download["key"]["url"]}">Download answer key PDF</a>'
                   if download and "key" in download else "")
        faq = [
            (f"How many questions are available for {p['name']}?",
             f"This page has {n} questions. The most common subject here is {subj.most_common(1)[0][0]} with {subj.most_common(1)[0][1]} questions."),
            (f"Where do the answers for the {p['name']} paper come from?",
             "; ".join(f"{ANSWER_SOURCE.get(k, k)} for {v} questions" for k, v in sources.most_common()) + "."),
            (f"Can I download the original {p['name']} question paper PDF?",
             "Yes. Use the PDF link on this page to open the archived booklet."),
        ]
        if upgrade:
            numbers = ", ".join(q["q_no"] for q in examples.values())
            faq.append(("Which questions have worked solutions?",
                        f"Open Show answer at questions {numbers} to read the worked explanations alongside the SLRC final-key choices."))
        faq_html = "".join(f"<h3>{html.escape(q)}</h3><p>{html.escape(a)}</p>" for q, a in faq)
        body = f"""<article class="post wrap pyq">
  <nav class="crumbs" aria-label="Breadcrumb"><a href="{base}/">Blog</a> › <a href="{base}/question-papers/">Question papers</a> › <a href="{base}/question-papers/#{EXAMS[p['exam']][1]}">{html.escape(EXAMS[p['exam']][2])}</a></nav>
  <h1>{html.escape(title)}</h1>
  <p class="dek">{html.escape(p['paper_title'])}. Practise the available questions below and tap <em>Show answer</em> to check each response.</p>
  <p class="jump-link"><a href="{pdf}">{pdf_label}</a>{pdf_key} · <a href="#questions">Jump to the questions</a></p>
  {coverage}
  {worked}
  <div class="prose">
  <h2>About this paper</h2>
  <table><tbody>
    <tr><th>Exam</th><td>{html.escape(EXAMS[p['exam']][0])}</td></tr>
    <tr><th>Year</th><td>{p['year']}</td></tr>
    <tr><th>Conducted by</th><td>{html.escape(qs[0]['conducting_body'] or '-')}</td></tr>
    <tr><th>Questions</th><td>{n}</td></tr>
  </tbody></table>
  <h3>Where the answers come from</h3>
  <ul>{src_lines}</ul>
  <h2>Subject-wise questions</h2>
  <table><thead><tr><th>Subject</th><th>Questions</th><th>Share</th></tr></thead><tbody>{subj_rows}</tbody></table>
  </div>
  <aside class="cta"><p><strong>Want a timed test instead?</strong> Practise these questions with spaced review in the free AxomRank app. It works offline, and you don't need a login to start.</p><a class="btn" href="{app_cta}">Practise free on AxomRank</a></aside>
  <h2 id="questions">{n} questions with answers</h2>
  <ol class="qs">{qlist}</ol>
  <div class="prose">
  <h2>Frequently asked questions</h2>{faq_html}
  {'<h2>More ' + html.escape(EXAMS[p['exam']][2]) + ' papers</h2><ul>' + related + '</ul>' if related else ''}
  <h2>Sources and corrections</h2>
  <p>Questions are taken from the original booklet and are part of the open <a href="{GITHUB}">AxomRank PYQ dataset</a>. Spotted a mistake? See <a href="{base}/about/">how to report a correction</a>.</p>
  </div>
</article>"""
        jsonld = [
            {"@context": "https://schema.org", "@type": "LearningResource",
             "name": title, "description": desc, "url": canonical, "inLanguage": "en-IN",
             "learningResourceType": "Previous year question paper", "educationalLevel": EXAMS[p["exam"]][0],
             "isAccessibleForFree": True, "numberOfQuestions": n,
             "provider": {"@type": "Organization", "name": "AxomRank", "url": site["app_url"]}},
            {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Blog", "item": f"{base}/"},
                {"@type": "ListItem", "position": 2, "name": "Question papers", "item": f"{base}/question-papers/"},
                {"@type": "ListItem", "position": 3, "name": p["name"], "item": canonical}]},
            {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]},
        ]
        if upgrade:
            jsonld[0]["dateModified"] = upgrade["updated"]
        d = out / "question-papers" / p["slug"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page(site, title=f"{title} | AxomRank", description=desc, canonical=canonical,
                                           body=body, jsonld=jsonld, og_type="article"), encoding="utf-8")
        urls.append((canonical, upgrade["updated"] if upgrade else None))

    # ---- papers hub ----
    sections = []
    exam_links = []
    for ex in EXAM_ORDER:
        ps = [p for p in papers if p["exam"] == ex]
        if not ps:
            continue
        items = "".join(
            f'<article class="card"><p class="meta">{len(p["qs"])} questions</p>'
            f'<h3><a href="{base}/question-papers/{p["slug"]}/">{html.escape(p["name"])} question paper</a></h3>'
            f'<p>{html.escape(p["paper_title"])}</p></article>' for p in ps)
        name, slug, _ = EXAMS[ex]
        sections.append(f'<h2 id="{slug}" class="sect">{html.escape(name)}</h2>{items}')
        exam_links.append(f'<li><a href="#{slug}">{html.escape(name)}</a></li>')
    total = sum(len(p["qs"]) for p in papers)
    body = f"""<section class="hero wrap"><h1>Assam exam previous year question papers with answers</h1>
<p class="dek">{total:,} questions from {len(papers)} booklets across ADRE, APSC CCE Prelims, Assam Police, Assam TET and DME. Read the available questions with their answers and sources.</p>
<p class="jump-link"><a href="{base}/paper-downloads/">Download original paper PDFs</a> · <a href="{base}/questions/">Browse questions by topic</a></p>
<details class="toc"><summary>Find papers by exam</summary><ul>{''.join(exam_links)}</ul></details></section>
<section class="wrap list">{''.join(sections)}</section>"""
    canonical = f"{base}/question-papers/"
    (out / "question-papers" / "index.html").write_text(page(
        site, title="Assam Exam Previous Year Question Papers with Answers (ADRE, APSC, TET, Police) | AxomRank",
        description=f"{len(papers)} Assam recruitment exam papers with {total:,} questions and answers as text: ADRE 2022 and 2024, APSC CCE Prelims 2023 to 2025, Assam Police 2025, Assam TET.",
        canonical=canonical, body=body,
        jsonld=[{"@context": "https://schema.org", "@type": "CollectionPage", "name": "Assam exam question papers", "url": canonical}]),
        encoding="utf-8")
    urls.append((canonical, None))

    post_by_slug = {post["slug"]: post for post in posts}
    paper_by_slug = {p["slug"]: p for p in papers}
    featured_links = collections.defaultdict(list)
    for slug, title, explanation, paper_slug, number, guide in FEATURED:
        paper = paper_by_slug.get(paper_slug)
        guide_post = post_by_slug.get(guide)
        if not paper or not guide_post:
            continue
        source = next((r for r in paper["qs"] if r["q_no"] == number), None)
        if not source:
            continue
        canonical = f"{base}/question/{slug}/"
        related = topic_slug(source["subject"], source["topic"])
        featured_links[related].append(f'<li><a href="{canonical}">{html.escape(title)}</a></li>')
        body = f'''<article class="post wrap pyq">
  <nav class="crumbs" aria-label="Breadcrumb"><a href="{base}/questions/">Questions by topic</a></nav>
  <h1>{html.escape(title)}</h1>
  <p class="dek">{html.escape(explanation)}</p>
  <h2>Try the original exam question</h2>
  <ol class="qs">{practice_items([source], paper_by_key, base, img_base)}</ol>
  <p class="jump-link"><a href="{base}/{guide_post['path']}/">{html.escape(guide_post['title'])}</a></p>
</article>'''
        folder = out / "question" / slug
        folder.mkdir(parents=True)
        (folder / "index.html").write_text(page(
            site, title=f"{title} | AxomRank", description=explanation, canonical=canonical, body=body,
            jsonld=[{"@context": "https://schema.org", "@type": "LearningResource", "name": title,
                     "description": explanation, "url": canonical, "isAccessibleForFree": True}]),
            encoding="utf-8")
        urls.append((canonical, None))

    culture = collections.defaultdict(list)
    for (_, topic), qs in topics.items():
        if topic == "Assam Culture":
            for r in qs:
                culture[r["exam"]].append(r)
    mixed_culture = (r for group in itertools.zip_longest(*culture.values()) for r in group if r)
    culture_sample = list(itertools.islice(mixed_culture, 50))
    culture_url = ""
    if len(culture_sample) == 50:
        culture_url = f"{base}/assam-gk/culture-questions/"
        title = "50 Assam culture questions from previous-year papers"
        description = "Practise a mixed set of 50 Assam culture questions from past recruitment papers, with answer sources and links to the original booklets."
        body = f'''<article class="post wrap pyq">
  <nav class="crumbs" aria-label="Breadcrumb"><a href="{base}/assam-gk/">Assam GK</a> › <a href="{base}/questions/assam-culture/">Assam culture</a></nav>
  <h1>{title}</h1><p class="dek">{description}</p>
  <ol class="qs">{practice_items(culture_sample, paper_by_key, base, img_base)}</ol>
</article>'''
        folder = out / "assam-gk" / "culture-questions"
        folder.mkdir(parents=True)
        (folder / "index.html").write_text(page(
            site, title=f"{title} | AxomRank", description=description, canonical=culture_url, body=body,
            jsonld=[{"@context": "https://schema.org", "@type": "LearningResource", "name": title,
                     "url": culture_url, "isAccessibleForFree": True, "numberOfQuestions": 50}]),
            encoding="utf-8")
        urls.append((culture_url, None))

    # ---- topic pages ----
    topic_cards = collections.defaultdict(list)
    for (subject, topic), qs in sorted(topics.items(), key=lambda kv: -len(kv[1])):
        if len(qs) < MIN_TOPIC_QUESTIONS:
            continue
        slug = topic_slug(subject, topic)
        exams_in = sorted({EXAMS[r["exam"]][2] for r in qs}, key=lambda e: [v[2] for v in EXAMS.values()].index(e))
        exam_list = ", ".join(exams_in)
        n = len(qs)
        title = f"{topic} Questions from Assam Exams: {n} Previous Year MCQs with Answers"
        desc = f"{n} real {topic.lower()} questions asked in {exam_list} papers, with answers and explanations. Free practice for Assam govt exams."[:160]
        canonical = f"{base}/questions/{slug}/"
        qs_sorted = sorted(qs, key=lambda r: (EXAM_ORDER.index(r["exam"]), -int(r["year"]), r["paper_code"], int(r["q_no"])))
        sub = collections.Counter(r["subtopic"] for r in qs if r["subtopic"])
        sub_rows = "".join(f"<tr><td>{html.escape(s)}</td><td>{c}</td></tr>" for s, c in sub.most_common(15))
        ex_rows = "".join(f"<tr><td>{html.escape(e)}</td><td>{c}</td></tr>" for e, c in collections.Counter(EXAMS[r['exam']][2] for r in qs).most_common())
        focused = ""
        if featured_links[slug]:
            focused = f'<h2>Questions to review</h2><ul>{"".join(featured_links[slug])}</ul>'
        culture_link = f'<li><a href="{culture_url}">Practise a set of 50 Assam culture questions</a></li>' if topic == "Assam Culture" and culture_url else ""
        body = f"""<article class="post wrap pyq">
  <nav class="crumbs" aria-label="Breadcrumb"><a href="{base}/">Blog</a> › <a href="{base}/questions/">Questions by topic</a> › {html.escape(subject)}</nav>
  <h1>{html.escape(title)}</h1>
  <p class="dek">Every {html.escape(topic.lower())} question from {len({(r['exam'], r['year'], r['paper_code']) for r in qs})} real Assam recruitment papers, in one place. Use it to see which facts come up again and again.</p>
  <p class="jump-link"><a href="#questions">Jump to the questions</a></p>
  <div class="prose">
  {focused}
  {f'<ul>{culture_link}</ul>' if culture_link else ''}
  {guide_links([g for g in guides if g['topic_slug'] == slug], base, 'Exam-specific practice')}
  <h2>Where these questions were asked</h2>
  <table><thead><tr><th>Exam</th><th>Questions</th></tr></thead><tbody>{ex_rows}</tbody></table>
  {'<h2>Most-asked subtopics</h2><table><thead><tr><th>Subtopic</th><th>Questions</th></tr></thead><tbody>' + sub_rows + '</tbody></table>' if sub_rows else ''}
  </div>
  <aside class="cta"><p><strong>Learn this topic properly.</strong> AxomRank has free bilingual lessons with spaced review. It works offline, and you don't need a login to start.</p><a class="btn" href="{utm(site['app_url'] + '/', 'topic-' + slug, 'cta')}">Open the free lessons</a></aside>
  <h2 id="questions">All {n} questions</h2>
  <ol class="qs">{practice_items(qs_sorted, paper_by_key, base, img_base)}</ol>
  <div class="prose"><h2>Sources and corrections</h2><p>From the open <a href="{GITHUB}">AxomRank PYQ dataset</a>. Each question links back to its paper. See <a href="{base}/about/">how to report a correction</a>.</p></div>
</article>"""
        jsonld = [
            {"@context": "https://schema.org", "@type": "LearningResource", "name": title, "description": desc,
             "url": canonical, "inLanguage": "en-IN", "learningResourceType": "Practice questions",
             "isAccessibleForFree": True, "numberOfQuestions": n, "teaches": topic},
            {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Blog", "item": f"{base}/"},
                {"@type": "ListItem", "position": 2, "name": "Questions by topic", "item": f"{base}/questions/"},
                {"@type": "ListItem", "position": 3, "name": topic, "item": canonical}]},
        ]
        d = out / "questions" / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page(site, title=f"{title} | AxomRank", description=desc, canonical=canonical,
                                           body=body, jsonld=jsonld, og_type="article"), encoding="utf-8")
        urls.append((canonical, None))
        topic_cards[subject].append((topic, slug, n, exam_list))

    for guide in guides:
        render_guide(guide, site, page, out, urls, paper_by_key, paper_downloads)

    sections = []
    subject_links = []
    for subject in sorted(topic_cards, key=lambda s: -sum(t[2] for t in topic_cards[s])):
        cards = "".join(
            f'<article class="card"><p class="meta">{n} questions</p><h3><a href="{base}/questions/{slug}/">{html.escape(t)} questions</a></h3><p>Asked in {html.escape(ex)}</p></article>'
            for t, slug, n, ex in topic_cards[subject])
        slug = slugify(subject)
        sections.append(f'<h2 id="{slug}" class="sect">{html.escape(subject)}</h2>{cards}')
        subject_links.append(f'<li><a href="#{slug}">{html.escape(subject)}</a></li>')
    canonical = f"{base}/questions/"
    body = f"""<section class="hero wrap"><h1>Assam exam questions by topic</h1>
<p class="dek">Real previous-year questions grouped by topic across ADRE, APSC, Assam Police, TET and DME papers. Start with the topics that carry the most marks.</p>
<p class="jump-link"><a href="{base}/question-papers/">Browse full question papers</a></p>
{guide_links(guides, base, 'Worked practice guides')}
<details class="toc"><summary>Find topics by subject</summary><ul>{''.join(subject_links)}</ul></details></section>
<section class="wrap list">{''.join(sections)}</section>"""
    (out / "questions").mkdir(exist_ok=True)
    (out / "questions" / "index.html").write_text(page(
        site, title="Assam Exam Questions by Topic: Previous Year MCQs with Answers | AxomRank",
        description="Practise questions by topic from ADRE, APSC, Assam Police and TET papers. Browse Assam history, geography, maths and reasoning, with answer sources.",
        canonical=canonical, body=body,
        jsonld=[{"@context": "https://schema.org", "@type": "CollectionPage", "name": "Assam exam questions by topic", "url": canonical}]),
        encoding="utf-8")
    urls.append((canonical, None))
    n_topics = sum(len(v) for v in topic_cards.values())
    print(f"built {len(papers)} question-paper pages, {n_topics} topic pages and {len(guides)} worked practice guides")
    return papers, published_topics, guides
