"""Tests for hooks/review_render.py — one per acceptance criterion of
`review-assist-report-features.md`, `review-assist-1-overview.md`,
`review-assist-2-verified-findings.md` and `review-assist-4-rereview.md`.

Run from the plugin dir:
    python3 -m unittest discover -s hooks/tests
"""
from __future__ import annotations

import io
import json
import pathlib
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from html.parser import HTMLParser

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import review_render as rr  # noqa: E402

PROJECT = "https://gitlab.com/g/p"
HEAD = "b42a189ab013f999c696a3bb6e5e3b278f9f734f"
REF_PATH = "apps/api/src/khub/routes/reference.py"
# sha1 hex of REF_PATH, a worked literal (not recomputed in the test).
REF_SHA1 = "505d25f9d62077ea05e16ade3573d92e44ff4c32"


def review(**overrides) -> dict:
    base = {
        "mr": {"title": "MR title", "web_url": f"{PROJECT}/-/merge_requests/8", "iid": 8,
               "author": "wasim", "ticket": "SK-6355", "source": "feat", "target": "develop",
               "base_sha": "f7508cd", "head_sha": HEAD, "review_guide": None, "transcript_saved": True},
        "links": {"project_url": PROJECT, "head_sha": HEAD},
        "verdict": {"summary": "Approve after changes.", "before_merge": ["fix A"], "decide_now": []},
        "intent": {"text": "Add reference data.", "gaps": []},
        "change_map": [],
        "findings": [],
        "tests": {"findings": [], "uncovered": ["304 ordering"]},
        "not_checked": ["security"],
    }
    base.update(overrides)
    return base


def finding(fid="F1", **kw) -> dict:
    f = {"id": fid, "source": "code-review", "severity": "major", "title": "Title " + fid,
         "file": {"path": REF_PATH, "line": 25, "in_diff": True}, "summary": "what",
         "failure_or_rule": "fails", "draft_comment": "", "decision": None, "reason": None}
    f.update(kw)
    return f


class NavParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_nav, self.nav_hrefs, self.h2_ids = False, [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav":
            self.in_nav = True
        elif tag == "a" and self.in_nav:
            self.nav_hrefs.append(a.get("href"))
        elif tag == "h2" and a.get("id"):
            self.h2_ids.append(a["id"])

    def handle_endtag(self, tag):
        if tag == "nav":
            self.in_nav = False


def options_of(page: str, select_id: str) -> list:
    sel = re.search(rf'<select id="{select_id}">(.*?)</select>', page, re.S).group(1)
    return re.findall(r'<option value="[^"]*">([^<]*)</option>', sel)


class HappyPath(unittest.TestCase):
    def test_intent_text_then_three_collapsed_groups_in_order(self):
        groups = [
            {"group": "Schema", "risk": "must_read", "why": "defines the tables",
             "files": [{"path": "a.py", "in_diff": True}, {"path": "b.py", "in_diff": True}]},
            {"group": "Logic", "risk": "careful", "why": "the rules", "files": [{"path": "c.py", "in_diff": True}]},
            {"group": "Docs", "risk": "skim", "why": "generated", "files": []},
        ]
        page = rr.render(review(intent={"text": "The intent sentence.", "gaps": []}, change_map=groups))
        section = page[page.index('<h2 id="intent">'):page.index('<h2 id="findings">')]
        pos = [section.index(t) for t in ("The intent sentence.", "Schema", "Logic", "Docs")]
        self.assertEqual(pos, sorted(pos))
        self.assertEqual(section.count('<details class="group"'), 3)
        self.assertNotIn("<details open", section)
        for label, title, count, why, file in (
            ("must read", "Schema", "2 files", "defines the tables", "a.py"),
            ("careful", "Logic", "1 file<", "the rules", "c.py"),
            ("skim", "Docs", "0 files", "generated", ""),
        ):
            group = section[section.index(title) - 200:section.index(title) + 600]
            for needle in (label, count, why, file):
                self.assertIn(needle, group)

    def test_in_diff_ref_links_to_mr_diff_line_anchor(self):
        page = rr.render(review(findings=[finding()]))
        self.assertIn(
            f'<a class="ref" href="{PROJECT}/-/merge_requests/8/diffs#{REF_SHA1}_25_25" '
            f'target="_blank" rel="noopener">{REF_PATH}:25</a>', page)

    def test_out_of_diff_ref_links_to_blob_at_head_sha(self):
        page = rr.render(review(findings=[finding(file={"path": REF_PATH, "line": 25, "in_diff": False})]))
        self.assertIn(f'href="{PROJECT}/-/blob/{HEAD}/{REF_PATH}#L25"', page)

    def test_sticky_nav_links_exactly_the_present_sections(self):
        page = rr.render(review())
        p = NavParser()
        p.feed(page)
        self.assertEqual(p.nav_hrefs, ["#verdict", "#intent", "#findings", "#tests", "#not_checked"])
        self.assertEqual(["#" + i for i in p.h2_ids], p.nav_hrefs)
        self.assertRegex(page, r"nav\.toc\s*\{[^}]*position:\s*sticky")

    def test_one_diagram_renders_figure_caption_and_loads_mermaid_once(self):
        page = rr.render(review(diagrams=[{"title": "Request path", "explains": "why 304 comes last",
                                           "mermaid": "sequenceDiagram\n  A->>B: x"}]))
        self.assertIn("<figure", page)
        self.assertIn("why 304 comes last", page)
        self.assertIn('<pre class="mermaid">sequenceDiagram\n  A-&gt;&gt;B: x</pre>', page)
        self.assertIn('href="#diagrams">Diagrams</a>', page)
        self.assertEqual(page.count('<script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js">'), 1)

    def test_findings_carry_data_attributes_and_filter_bar(self):
        page = rr.render(review(findings=[
            finding("F1", source="code-review", severity="major"),
            finding("F2", source="standards", severity="minor"),
            finding("F3", source="intent", severity="nit"),
        ]))
        for fid, sev, src in (("F1", "major", "code-review"), ("F2", "minor", "standards"), ("F3", "nit", "intent")):
            self.assertIn(f'<details class="finding" id="f-{fid}" data-sev="{sev}" data-source="{src}">', page)
        self.assertEqual(options_of(page, "sevf"), ["all", "major", "minor", "nit"])
        self.assertEqual(options_of(page, "srcf"), ["all", "code-review", "standards", "intent"])
        self.assertIn('<input id="q" type="search"', page)
        self.assertIn('id="count"', page)
        self.assertIn("' of ' + items.length + ' shown'", page)
        self.assertIn('id="expand">Expand all</button>', page)

    def test_draft_comment_in_pre_with_copy_button_targeting_it(self):
        page = rr.render(review(findings=[finding("F1", draft_comment="Please rename this.")]))
        self.assertIn('<button type="button" class="copy" data-target="dc-F1">Copy</button>', page)
        self.assertIn(f'<pre id="dc-F1">{REF_PATH}:25\nPlease rename this.</pre>', page)


class EdgeCases(unittest.TestCase):
    def test_empty_diagrams_means_no_heading_nav_link_or_script(self):
        page = rr.render(review(diagrams=[]))
        self.assertNotIn('<h2 id="diagrams">', page)
        self.assertNotIn('href="#diagrams"', page)
        self.assertNotIn("mermaid.min.js", page)

    def test_group_with_zero_files_renders_zero_files(self):
        page = rr.render(review(change_map=[{"group": "Empty", "risk": "skim", "why": "w", "files": []}]))
        self.assertIn("Empty", page)
        self.assertIn("0 files", page)

    def test_annotated_path_links_clean_path_and_keeps_annotation_in_label(self):
        ref = {"path": "src/new.py (renamed from src/old.py)", "line": 3, "in_diff": False}
        page = rr.render(review(findings=[finding(file=ref)]))
        self.assertIn(f'href="{PROJECT}/-/blob/{HEAD}/src/new.py#L3"', page)
        self.assertIn(">src/new.py (renamed from src/old.py):3</a>", page)

    def test_slash_in_finding_id_becomes_dash_and_hash_opens_it(self):
        page = rr.render(review(findings=[finding("adr/F4")]))
        self.assertIn('id="f-adr-F4"', page)
        self.assertIn("location.hash", page)
        self.assertIn("t.tagName === 'DETAILS') { t.open = true", page)

    def test_dark_mode_tokens_defined_for_both_themes_with_body_background(self):
        page = rr.render(review())
        self.assertIn('@media (prefers-color-scheme: dark) { :root:not([data-theme="light"])', page)
        self.assertIn(':root[data-theme="dark"]', page)
        self.assertRegex(page, r"body\s*\{[^}]*background:var\(--bg\)")


class ErrorHandling(unittest.TestCase):
    def test_missing_required_key_exits_2_naming_it(self):
        bad = review()
        del bad["change_map"]
        with tempfile.TemporaryDirectory() as d:
            src = pathlib.Path(d) / "review.json"
            src.write_text(json.dumps(bad))
            err = io.StringIO()
            with redirect_stderr(err):
                code = rr.main([str(src)])
        self.assertEqual(code, 2)
        lines = err.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("change_map", lines[0])

    def test_finding_with_empty_path_shows_no_file(self):
        page = rr.render(review(findings=[finding(file={"path": "", "line": None, "in_diff": False})]))
        self.assertIn("no file", page)
        self.assertNotIn('<a class="ref"', page)

    def test_no_links_renders_plain_code_and_notes_it_in_not_checked(self):
        r = review(findings=[finding()])
        del r["links"]
        page = rr.render(r)
        self.assertIn(f'<code class="ref">{REF_PATH}:25</code>', page)
        self.assertNotIn('<a class="ref"', page)
        section = page[page.index('<h2 id="not_checked">'):]
        self.assertIn("file links disabled: no project URL", section)


class DiagramLint(unittest.TestCase):
    def test_unquoted_bracket_in_label_warns_naming_the_node(self):
        d = {"title": "rules", "mermaid": "flowchart TD\n  a[ok label] --> code{lookup _map[KEY]}\n  q[\"quoted (fine)\"]"}
        warnings = rr.mermaid_warnings(d)
        self.assertEqual(len(warnings), 1)
        self.assertIn("node 'code'", warnings[0])

    def test_clean_diagram_has_no_warnings(self):
        d = {"title": "ok", "mermaid": "sequenceDiagram\n  A->>B: x\n  B-->>A: y (z)"}
        self.assertEqual(rr.mermaid_warnings(d), [])


OVERVIEW = {
    "kind": "po_followup",
    "before": "Seven persons merged into one",
    "why": [{"source": "comment", "date": "2026-11-18", "quote": "Persons without full name must be omitted"}],
    "how": "Re-asks the model once, then omits.",
}


def overview_slice(page: str) -> str:
    return page[page.index('<h2 id="overview">'):page.index('<h2 id="intent">')]


def figure_slice(page: str) -> str:
    return page[page.index("<figure"):page.index("</figure>")]


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.headers, self.rows, self._cell, self._in_tbody = [], [], None, False

    def handle_starttag(self, tag, attrs):
        if tag == "tbody":
            self._in_tbody = True
        elif tag == "tr" and self._in_tbody:
            self.rows.append([])
        elif tag in ("th", "td"):
            self._cell = ""

    def handle_data(self, data):
        if self._cell is not None:
            self._cell += data

    def handle_endtag(self, tag):
        if tag == "th":
            self.headers.append(self._cell)
            self._cell = None
        elif tag == "td":
            self.rows[-1].append(self._cell)
            self._cell = None
        elif tag == "tbody":
            self._in_tbody = False


class Overview(unittest.TestCase):
    def test_overview_section_sits_between_verdict_and_intent(self):
        page = rr.render(review(overview=OVERVIEW))
        p = NavParser()
        p.feed(page)
        self.assertEqual(p.h2_ids[:3], ["verdict", "overview", "intent"])
        section = overview_slice(page)
        for needle in ("PO follow-up", "Seven persons merged into one",
                       "Persons without full name must be omitted", "2026-11-18",
                       "Re-asks the model once, then omits."):
            self.assertIn(needle, section)

    def test_nav_lists_overview_second(self):
        p = NavParser()
        p.feed(rr.render(review(overview=OVERVIEW)))
        self.assertEqual(p.nav_hrefs[:2], ["#verdict", "#overview"])

    def test_sections_start_with_verdict_then_overview(self):
        self.assertEqual(rr.sections(review(overview=OVERVIEW))[:2], ["verdict", "overview"])

    def test_prompt_rules_render_as_rule_change_aims_to_table(self):
        rule = {"rule": "Schriftführer is Member only if not a board member under § 26 BGB",
                "change": "changed", "aims_to": "Stop labelling every Schriftführer as Member"}
        page = rr.render(review(overview={**OVERVIEW, "prompt_rules": [rule]}))
        t = TableParser()
        t.feed(overview_slice(page))
        self.assertEqual(t.headers, ["Rule", "Change", "Aims to"])
        self.assertEqual(t.rows, [["Schriftführer is Member only if not a board member under § 26 BGB",
                                   "changed", "Stop labelling every Schriftführer as Member"]])

    def test_no_overview_means_no_section_or_nav_link(self):
        page = rr.render(review())
        self.assertNotIn('id="overview"', page)
        self.assertNotIn("#overview", page)
        p = NavParser()
        p.feed(page)
        self.assertEqual(p.nav_hrefs, ["#verdict", "#intent", "#findings", "#tests", "#not_checked"])

    def test_empty_why_omits_why_part_keeps_before_and_how(self):
        section = overview_slice(rr.render(review(overview={**OVERVIEW, "why": []})))
        self.assertNotIn("<h3>Why</h3>", section)
        self.assertIn("Seven persons merged into one", section)
        self.assertIn("Re-asks the model once, then omits.", section)

    def test_unknown_kind_shows_raw_value_escaped(self):
        section = overview_slice(rr.render(review(overview={**OVERVIEW, "kind": "unknown_value<x>"})))
        self.assertIn("unknown_value&lt;x&gt;", section)
        self.assertNotIn("unknown_value<x>", section)


class BeforeAfterDiagrams(unittest.TestCase):
    def test_diagram_with_before_shows_before_then_after_blocks(self):
        d = {"title": "Highlighting", "explains": "x",
             "before": 'flowchart LR\n a["old"]', "mermaid": 'flowchart LR\n a["new"]'}
        fig = figure_slice(rr.render(review(diagrams=[d])))
        self.assertEqual(fig.count('<pre class="mermaid">'), 2)
        pos = [fig.index(t) for t in ("Before", "a[&quot;old&quot;]", "After", "a[&quot;new&quot;]")]
        self.assertEqual(pos, sorted(pos))

    def test_diagram_without_before_renders_single_block_unchanged(self):
        page = rr.render(review(diagrams=[{"title": "T", "explains": "E", "mermaid": "flowchart LR\n a"}]))
        self.assertIn('<figure class="diagram"><figcaption><b>T</b> E</figcaption>'
                      '<div class="mwrap"><pre class="mermaid">flowchart LR\n a</pre></div></figure>', page)
        self.assertNotIn("mcap", figure_slice(page))

    def test_unquoted_bracket_in_before_label_warns(self):
        d = {"title": "t", "before": "flowchart TD\n  code{lookup _map[KEY]}",
             "mermaid": 'flowchart TD\n  a["ok"]'}
        warnings = rr.mermaid_warnings(d)
        self.assertEqual(len(warnings), 1)
        self.assertIn("node 'code'", warnings[0])



def flist_slice(page: str) -> str:
    start = page.index('<div id="flist">')
    return page[start:page.index("<h2", start)]


def also_slice(page: str) -> str:
    flist = flist_slice(page)
    return flist[flist.index('<details class="also">'):]


def summary_of(page: str, fid: str) -> str:
    start = page.index(f'id="f-{fid}"')
    return page[start:page.index("</summary>", start)]


class VerifiedFindings(unittest.TestCase):
    def three(self):
        return [finding("F1", severity="major", verified="reproduced"),
                finding("F2", severity="minor", verified="traced"),
                finding("F3", severity="nit", group="also_noticed")]

    def test_shown_findings_carry_verified_badges(self):
        page = rr.render(review(findings=self.three()))
        self.assertIn('<span class="pill vb">reproduced</span>', summary_of(page, "F1"))
        self.assertIn('<span class="pill vb">traced</span>', summary_of(page, "F2"))

    def test_also_noticed_finding_only_inside_closed_also_block(self):
        page = rr.render(review(findings=self.three()))
        self.assertEqual(page.count('id="f-F3"'), 1)
        also = also_slice(page)
        self.assertIn('id="f-F3"', also)
        self.assertNotIn('id="f-F1"', also)
        self.assertNotIn('id="f-F2"', also)
        self.assertTrue(also.startswith('<details class="also"><summary>Also noticed (1)</summary>'))

    def test_counter_counts_findings_in_both_groups(self):
        shown = [finding(f"S{i}", verified="traced") for i in range(2)]
        also = [finding(f"A{i}", severity="nit", group="also_noticed") for i in range(9)]
        page = rr.render(review(findings=shown + also))
        self.assertEqual(flist_slice(page).count('<details class="finding"'), 11)
        self.assertIn('id="count">11 findings<', page)
        self.assertIn("nit", options_of(page, "sevf"))
        self.assertIn("'#flist .finding'", page)
        self.assertIn('<details class="also">', flist_slice(page))

    def test_no_also_block_without_also_noticed_findings(self):
        page = rr.render(review(findings=self.three()[:2]))
        self.assertNotIn('class="also"', page)
        self.assertNotIn("Also noticed", page)

    def test_finding_without_verified_or_group_is_shown_without_badge(self):
        page = rr.render(review(findings=[finding()]))
        self.assertIn('id="f-F1"', page)
        self.assertNotIn('class="pill vb"', page)
        self.assertNotIn('class="also"', page)

    def test_hypothesis_badge_on_shown_finding(self):
        page = rr.render(review(findings=[finding(verified="hypothesis", group="shown")]))
        self.assertIn('<span class="pill vb">hypothesis</span>', summary_of(page, "F1"))
        self.assertNotIn('class="also"', page)

    def test_unknown_group_is_treated_as_shown(self):
        page = rr.render(review(findings=[finding(group="something_else")]))
        self.assertIn('id="f-F1"', page)
        self.assertNotIn('class="also"', page)



X_SHA1 = "693750b1ee9c4c5fe337ab033d873ebe9a0b9162"


def round_(n, cite="Move _ordered to a neutral module", **thread) -> dict:
    t = {"cite": cite, "file": {"path": "src/x.py", "line": 10, "in_diff": True}, "status": "addressed",
         "author_reply": "Done", "new_issues": [], "side_effects": []}
    t.update(thread)
    return {"n": n, "base_sha": "aaa", "head_sha": "bbb", "date": "2026-11-28", "threads": [t]}


def rereview_slice(page: str) -> str:
    start = page.index('<h2 id="rereview">')
    return page[start:page.index("<h2", start + 1)]


class ReReview(unittest.TestCase):
    def test_rereview_section_follows_verdict_with_round_cite_link_status_reply(self):
        page = rr.render(review(rounds=[round_(2)]))
        p = NavParser()
        p.feed(page)
        self.assertEqual(p.h2_ids[:2], ["verdict", "rereview"])
        section = rereview_slice(page)
        for needle in ("Round 2", "Move _ordered to a neutral module",
                       f'href="{PROJECT}/-/merge_requests/8/diffs#{X_SHA1}_10_10"',
                       ">src/x.py:10</a>", ">addressed<", "Done"):
            self.assertIn(needle, section)

    def test_sections_list_rereview_after_verdict(self):
        self.assertEqual(rr.sections(review(rounds=[round_(2)]))[:2], ["verdict", "rereview"])

    def test_latest_round_open_first_earlier_rounds_collapsed(self):
        section = rereview_slice(rr.render(review(rounds=[round_(2), round_(3, cite="Second")])))
        self.assertLess(section.index("Round 3"), section.index("Round 2"))
        details = section[section.index('<details class="round">'):]
        self.assertIn("Round 2", details)
        self.assertNotIn("Round 3", details)
        self.assertNotIn("<details open", section)
        self.assertNotIn("<details", section[:section.index("Round 3")])

    def test_partly_thread_lists_its_new_issue(self):
        section = rereview_slice(rr.render(review(rounds=[round_(2, status="partly", new_issues=["Now drops the tax ID"])])))
        self.assertIn(">partly<", section)
        self.assertIn("Now drops the tax ID", section)

    def test_no_rounds_means_no_rereview_section(self):
        for r in (review(), review(rounds=[])):
            page = rr.render(r)
            self.assertNotIn('id="rereview"', page)
            self.assertNotIn("#rereview", page)

    def test_thread_without_file_shows_no_file(self):
        section = rereview_slice(rr.render(review(rounds=[round_(2, file=None)])))
        self.assertIn("no file", section)

    def test_unknown_thread_status_shows_raw_value_escaped(self):
        section = rereview_slice(rr.render(review(rounds=[round_(2, status="weird<x>")])))
        self.assertIn("weird&lt;x&gt;", section)
        self.assertNotIn("weird<x>", section)


if __name__ == "__main__":
    unittest.main()
