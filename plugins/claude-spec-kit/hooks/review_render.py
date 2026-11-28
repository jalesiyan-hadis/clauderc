#!/usr/bin/env python3
"""Render review-assist's `review.json` into a self-contained `review.html`.

The review-assist skill writes the structured review (`review.json`); this
script owns the markup, CSS and JS of the page, so every review gets the same
navigation and comprehension features instead of hand-written HTML that drifts
between reviews:

  * Verdict first, then an optional Re-review (latest round open, earlier
    rounds collapsed), then an optional Overview (kind, before, why, how, prompt
    rules), then "Intent & reading order" with one collapsed `<details>` per
    change-map group (risk pill, title, file count, why, files);
  * every file ref is a link into the MR on GitLab (diff anchor when the file
    is in the diff, blob at the head SHA otherwise, plain text without links);
  * a sticky section nav with one link per section that exists;
  * findings filterable by severity, source and text, with a counter, an
    "Expand all" button, a verified badge, a copyable draft comment and a
    decision slot each; also-noticed findings sit in one collapsed block;
  * Mermaid diagrams, Before/After side by side when a diagram has `before`,
    loading the library only when a diagram exists.

Usage:
    python3 review_render.py <RETRO>/review.json [-o <RETRO>/review.html]

Exit 2 with one line on stderr when `review.json` is unreadable or misses a
required key (`mr`, `verdict`, `intent`, `change_map`, `findings`,
`not_checked`). On success it prints the output path and the `sections:` line
the skill copies into `retro.md`.

Shape of `review.json` (FileRef = {"path", "line"?, "old_line"?, "in_diff"}):

  mr:        {title, web_url, iid, author, ticket, source, target, base_sha,
              head_sha, review_guide, transcript_saved}
  links:     {project_url, head_sha}            optional; without it no links
  verdict:   {summary, before_merge: [..], decide_now: [..]}
  rounds:    [{n, base_sha, head_sha, date, threads: [{cite, file: FileRef|null,
              status: addressed|partly|not_addressed, author_reply|null,
              new_issues: [..], side_effects: [..]}]}]
                                                 optional; appended in order,
                                                 rendered latest first
  overview:  {kind: prompt_bug|new_extraction|po_followup|other, before,
              why: [{source: ticket|comment, date|null, quote}], how,
              prompt_rules?: [{rule, change: added|changed|removed, aims_to}]}
                                                 optional
  intent:    {text, gaps: [{kind: missing|unstated, cite, file: FileRef|null}]}
  change_map:[{group, risk: must_read|careful|skim, why, files: [FileRef]}]
  diagrams:  [{title, explains, mermaid, before?}] optional
  extra_sections: [{id, title, html, after?}]   optional, pre-rendered HTML
  findings:  [{id, source, severity, title, file: FileRef, summary,
              failure_or_rule, draft_comment, decision, reason,
              verified?: reproduced|traced|hypothesis,
              group?: shown|also_noticed}]   also_noticed → one collapsed block
  tests:     {findings: [id..], uncovered: [..]} optional
  not_checked: [..]
  method:    "..."                               optional

Stdlib only, no network at render time.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import pathlib
import re
import sys
from typing import Optional

REQUIRED_KEYS = ("mr", "verdict", "intent", "change_map", "findings", "not_checked")
MERMAID_SRC = "https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"
RISK = {
    "must_read": ("must read", "r-must"),
    "careful": ("careful", "r-care"),
    "skim": ("skim", "r-skim"),
}
SEVERITY_ORDER = ("blocker", "major", "minor", "nit", "praise")
GAP_LABEL = {"missing": "Stated but missing", "unstated": "Done but unstated"}
DECISION_LABEL = {"accept": "accepted", "reject": "rejected", "edit": "edited"}
THREAD_STATUS = {
    "addressed": ("addressed", "ok"),
    "partly": ("partly", "warn"),
    "not_addressed": ("not addressed", "bad"),
}
KIND_LABEL = {
    "prompt_bug": "Prompt bug",
    "new_extraction": "New extraction",
    "po_followup": "PO follow-up",
    "other": "Other",
}
_ANNOTATION = re.compile(r"\s*\(.*\)\s*$")
_ID_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")


def esc(value) -> str:
    """HTML-escape any value (None → empty string)."""
    return html.escape("" if value is None else str(value), quote=True)


def slug(value) -> str:
    """An id-safe version of ``value`` (`adr/F4` → `adr-F4`)."""
    return _ID_UNSAFE.sub("-", str(value)).strip("-") or "x"


def missing_keys(review: dict) -> list:
    """Required top-level keys absent from ``review``, in REQUIRED_KEYS order."""
    return [k for k in REQUIRED_KEYS if k not in review]


def links_for(review: dict) -> Optional[dict]:
    """The link context for file_link(), or None when no project URL is known."""
    links = review.get("links") or {}
    project_url = str(links.get("project_url") or "").rstrip("/")
    if not project_url:
        return None
    iid = (review.get("mr") or {}).get("iid")
    return {
        "project_url": project_url,
        "head_sha": str(links.get("head_sha") or ""),
        "mr_url": f"{project_url}/-/merge_requests/{iid}" if iid else "",
    }


def file_link(ref: Optional[dict], links: Optional[dict]) -> str:
    """``ref`` as an `<a>` into GitLab, a `<code>` without links, or "no file".

    In-diff refs anchor the MR diff view by GitLab's scheme (SHA1 of the path,
    `_<old>_<new>` for a line; old defaults to new). Other refs point at the
    blob at `head_sha`. A trailing `(…)` annotation is dropped from the URL
    and kept in the label.
    """
    raw = str((ref or {}).get("path") or "").strip()
    if not raw:
        return '<span class="muted nofile">no file</span>'
    line = (ref or {}).get("line")
    label = f"{raw}:{line}" if line else raw
    plain = f'<code class="ref">{esc(label)}</code>'
    if not links:
        return plain
    clean = _ANNOTATION.sub("", raw).strip()
    if ref.get("in_diff") and links.get("mr_url"):
        anchor = hashlib.sha1(clean.encode("utf-8")).hexdigest()
        if line:
            anchor += f"_{ref.get('old_line') or line}_{line}"
        href = f"{links['mr_url']}/diffs#{anchor}"
    elif links.get("head_sha"):
        href = f"{links['project_url']}/-/blob/{links['head_sha']}/{clean}"
        if line:
            href += f"#L{line}"
    else:
        return plain
    return f'<a class="ref" href="{esc(href)}" target="_blank" rel="noopener">{esc(label)}</a>'


# --------------------------------------------------------------------------- sections

def _header(mr: dict, links: Optional[dict]) -> str:
    def short(sha):
        return esc(str(sha or "")[:10]) or "?"

    web = mr.get("web_url") or (links or {}).get("mr_url") or ""
    mr_label = f"!{esc(mr.get('iid'))}" if mr.get("iid") else "merge request"
    mr_html = (
        f'<a href="{esc(web)}" target="_blank" rel="noopener">{mr_label}</a>' if web else mr_label
    )
    ticket = esc(mr.get("ticket")) or "none found"
    guide = esc(mr.get("review_guide")) or "none"
    transcript = "yes" if mr.get("transcript_saved") else "no"
    return (
        f"<h1>{esc(mr.get('title')) or 'Merge request review'}</h1>\n"
        '<p class="muted">Prepared for the human reviewer. Nothing has been posted to GitLab '
        "or Jira; draft comments are yours to copy, edit or discard.</p>\n"
        '<div class="meta">\n'
        f"<div><b>Merge request</b>{mr_html}</div>\n"
        f"<div><b>Author</b>{esc(mr.get('author')) or '?'}</div>\n"
        f"<div><b>Ticket</b>{ticket}</div>\n"
        f"<div><b>Branches</b><code>{esc(mr.get('source'))}</code> → <code>{esc(mr.get('target'))}</code></div>\n"
        f"<div><b>Range</b><code>{short(mr.get('base_sha'))} … {short(mr.get('head_sha'))}</code></div>\n"
        f"<div><b>Review guide</b>{guide}</div>\n"
        f"<div><b>Transcript saved</b>{transcript}</div>\n"
        "</div>\n"
    )


def _verdict(verdict: dict, findings: list) -> str:
    counts = {}
    for f in findings:
        sev = str(f.get("severity") or "unrated")
        counts[sev] = counts.get(sev, 0) + 1
    tiles = [f'<div class="tile"><b>{len(findings)}</b><span>findings</span></div>']
    for sev in _severities_present(findings):
        tiles.append(f'<div class="tile"><b>{counts[sev]}</b><span>{esc(sev)}</span></div>')
    out = [f'<div class="verdict-box"><p>{esc(verdict.get("summary"))}</p></div>']
    out.append('<div class="tiles">' + "".join(tiles) + "</div>")
    for key, title in (("before_merge", "Ask for before merge"), ("decide_now", "Decide now, cheaper than later")):
        items = verdict.get(key) or []
        if items:
            out.append(f"<h3>{title}</h3>\n<ol class=\"plain\">" + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ol>")
    return "\n".join(out)


def _thread(t: dict, links: Optional[dict]) -> str:
    label, cls = THREAD_STATUS.get(str(t.get("status")), (str(t.get("status") or "unrated"), "info"))
    out = [f'<li><span class="pill {cls}">{esc(label)}</span> {esc(t.get("cite"))} '
           f'<span class="fref">{file_link(t.get("file"), links)}</span>']
    extra = []
    if t.get("author_reply"):
        extra.append(f"<li>Author reply: {esc(t.get('author_reply'))}</li>")
    extra += [f"<li>New issue: {esc(i)}</li>" for i in t.get("new_issues") or []]
    extra += [f"<li>Side effect: {esc(s)}</li>" for s in t.get("side_effects") or []]
    if extra:
        out.append('<ul class="plain">' + "".join(extra) + "</ul>")
    return "".join(out) + "</li>"


def _rounds(rounds: list, links: Optional[dict]) -> str:
    def threads(r):
        items = "".join(_thread(t, links) for t in r.get("threads") or [])
        return f'<ul class="plain">{items}</ul>' if items else '<p class="muted">No threads.</p>'

    def short(sha):
        return esc(str(sha or "")[:10]) or "?"

    latest, *earlier = list(reversed(rounds))
    out = [
        f"<h3>Round {esc(latest.get('n'))}</h3>",
        f'<p class="muted">{esc(latest.get("date"))} · <code>{short(latest.get("base_sha"))} … {short(latest.get("head_sha"))}</code></p>',
        threads(latest),
    ]
    for r in earlier:
        out.append(
            f'<details class="round"><summary>Round {esc(r.get("n"))} · {esc(r.get("date"))}</summary>'
            f'<div class="fbody">{threads(r)}</div></details>'
        )
    return "\n".join(out)


def _overview(overview: dict) -> str:
    kind = overview.get("kind")
    out = []
    if kind:
        out.append(f'<p><span class="pill kind">{esc(KIND_LABEL.get(str(kind), kind))}</span></p>')
    out.append(f"<h3>Before</h3>\n<p>{esc(overview.get('before'))}</p>")
    why = overview.get("why") or []
    if why:
        out.append('<h3>Why</h3>\n<ul class="plain">')
        for w in why:
            tag = " · ".join(esc(x) for x in (w.get("source"), w.get("date")) if x)
            out.append(f'<li><span class="tag">{tag}</span> <q>{esc(w.get("quote"))}</q></li>')
        out.append("</ul>")
    out.append(f"<h3>How</h3>\n<p>{esc(overview.get('how'))}</p>")
    rules = overview.get("prompt_rules") or []
    if rules:
        rows = "".join(
            f"<tr><td>{esc(r.get('rule'))}</td><td>{esc(r.get('change'))}</td><td>{esc(r.get('aims_to'))}</td></tr>"
            for r in rules
        )
        out.append(
            '<h3>Prompt rules</h3>\n<div class="twrap"><table><thead><tr><th>Rule</th><th>Change</th>'
            f"<th>Aims to</th></tr></thead><tbody>{rows}</tbody></table></div>"
        )
    return "\n".join(out)


def _intent(intent: dict, change_map: list, links: Optional[dict]) -> str:
    out = [f"<p>{esc(intent.get('text'))}</p>"]
    gaps = intent.get("gaps") or []
    if gaps:
        out.append("<h3>Intent gaps</h3>\n<ul class=\"plain\">")
        for g in gaps:
            label = GAP_LABEL.get(str(g.get("kind")), esc(g.get("kind")))
            where = file_link(g.get("file"), links) if g.get("file") else '<span class="muted">absent</span>'
            out.append(f'<li><span class="tag">{esc(label)}</span> {esc(g.get("cite"))} <span class="fref">{where}</span></li>')
        out.append("</ul>")
    else:
        out.append('<p class="muted">No intent gaps found.</p>')
    out.append("<h3>Reading order</h3>")
    if not change_map:
        out.append('<p class="muted">No change-map groups.</p>')
    for n, g in enumerate(change_map, start=1):
        label, cls = RISK.get(str(g.get("risk")), (str(g.get("risk") or "untagged"), "r-care"))
        files = g.get("files") or []
        count = f"{len(files)} file" + ("" if len(files) == 1 else "s")
        items = "".join(f"<li>{file_link(f, links)}</li>" for f in files)
        out.append(
            f'<details class="group" id="g-{n}"><summary><span class="pill {cls}">{esc(label)}</span>'
            f'<span class="ftitle">{esc(g.get("group"))}</span><span class="muted">{count}</span></summary>'
            f'<div class="fbody"><p>{esc(g.get("why"))}</p><ul class="files">{items}</ul></div></details>'
        )
    return "\n".join(out)


def _diagrams(diagrams: list) -> str:
    out = []
    def block(src) -> str:
        return f'<div class="mwrap"><pre class="mermaid">{esc(src)}</pre></div>'

    for d in diagrams:
        body = block(d.get("mermaid"))
        if d.get("before"):
            body = (
                f'<div class="mcols"><div><div class="mcap">Before</div>{block(d.get("before"))}</div>'
                f'<div><div class="mcap">After</div>{body}</div></div>'
            )
        out.append(
            f'<figure class="diagram"><figcaption><b>{esc(d.get("title"))}</b> {esc(d.get("explains"))}</figcaption>'
            f"{body}</figure>"
        )
    return "\n".join(out)


def _severities_present(findings: list) -> list:
    present = {str(f.get("severity") or "unrated") for f in findings}
    ordered = [s for s in SEVERITY_ORDER if s in present]
    return ordered + sorted(present - set(SEVERITY_ORDER))


def _sources_present(findings: list) -> list:
    seen = []
    for f in findings:
        src = str(f.get("source") or "unknown")
        if src not in seen:
            seen.append(src)
    return seen


def _select(sel_id: str, label: str, values: list) -> str:
    opts = '<option value="">all</option>' + "".join(
        f'<option value="{esc(v)}">{esc(v)}</option>' for v in values
    )
    return f'<label>{label} <select id="{sel_id}">{opts}</select></label>'


def _finding(f: dict, links: Optional[dict]) -> str:
    fid = slug(f.get("id"))
    sev = str(f.get("severity") or "unrated")
    src = str(f.get("source") or "unknown")
    ref = file_link(f.get("file"), links)
    badge = f'<span class="pill vb">{esc(f.get("verified"))}</span>' if f.get("verified") else ""
    decision = f.get("decision")
    if decision in DECISION_LABEL:
        reason = f" — {esc(f.get('reason'))}" if f.get("reason") else ""
        decision_html = f'<p class="decision d-{esc(decision)}"><b>Decision: {DECISION_LABEL[decision]}</b>{reason}</p>'
    else:
        decision_html = '<p class="decision d-pending"><b>Decision: pending</b></p>'
    draft_html = ""
    if f.get("draft_comment"):
        path = (f.get("file") or {}).get("path") or ""
        line = (f.get("file") or {}).get("line")
        loc = f"{path}:{line}" if path and line else path
        draft_html = (
            '<div class="draft"><div class="draft-head"><span>Draft comment</span>'
            f'<button type="button" class="copy" data-target="dc-{fid}">Copy</button></div>'
            f'<pre id="dc-{fid}">{esc(loc)}\n{esc(f.get("draft_comment"))}</pre></div>'
        )
    return (
        f'<details class="finding" id="f-{fid}" data-sev="{esc(sev)}" data-source="{esc(src)}">'
        f'<summary><span class="pill sev-{esc(sev)}">{esc(sev)}</span><span class="tag">{esc(src)}</span>{badge}'
        f'<span class="ftitle">{esc(f.get("title"))}</span><span class="fref">{ref}</span></summary>'
        '<div class="fbody">'
        f'<p><b>What</b> {esc(f.get("summary"))}</p>'
        f'<p><b>Failure scenario / rule</b> {esc(f.get("failure_or_rule"))}</p>'
        f"{draft_html}{decision_html}"
        f'<p class="muted">id {esc(f.get("id"))}</p>'
        "</div></details>"
    )


def _findings(findings: list, links: Optional[dict]) -> str:
    bar = (
        '<div class="filters">'
        + _select("sevf", "Severity", _severities_present(findings))
        + _select("srcf", "Source", _sources_present(findings))
        + '<label>Search <input id="q" type="search" placeholder="file, word…"></label>'
        + '<button type="button" class="copy" id="expand">Expand all</button>'
        + f'<span class="muted" id="count">{len(findings)} findings</span>'
        + "</div>"
    )
    also = [f for f in findings if f.get("group") == "also_noticed"]
    shown = [f for f in findings if f.get("group") != "also_noticed"]
    body = "\n".join(_finding(f, links) for f in shown)
    if also:
        body += (
            f'\n<details class="also"><summary>Also noticed ({len(also)})</summary>\n'
            + "\n".join(_finding(f, links) for f in also)
            + "\n</details>"
        )
    body = body.strip() or '<p class="muted">No findings.</p>'
    return bar + '\n<div id="flist">\n' + body + "\n</div>"


def _drafts(findings: list) -> str:
    out = []
    for f in findings:
        if f.get("decision") not in ("accept", "edit") or not f.get("draft_comment"):
            continue
        fid = slug(f.get("id"))
        path = (f.get("file") or {}).get("path") or ""
        line = (f.get("file") or {}).get("line")
        loc = f"{path}:{line}" if path and line else path
        out.append(
            '<div class="draft"><div class="draft-head">'
            f'<span>[{esc(f.get("severity"))}] {esc(f.get("title"))}</span>'
            f'<button type="button" class="copy" data-target="dd-{fid}">Copy</button></div>'
            f'<pre id="dd-{fid}">{esc(loc)}\n{esc(f.get("draft_comment"))}</pre></div>'
        )
    return "\n".join(out)


def _tests(tests: dict, findings: list) -> str:
    titles = {str(f.get("id")): f for f in findings}
    out = []
    ids = tests.get("findings") or []
    if ids:
        out.append("<h3>Test-rule findings</h3>\n<ul class=\"plain\">")
        for i in ids:
            f = titles.get(str(i))
            text = esc(f.get("title")) if f else esc(i)
            out.append(f'<li><a href="#f-{slug(i)}">{text}</a></li>')
        out.append("</ul>")
    uncovered = tests.get("uncovered") or []
    out.append("<h3>Behaviours no test covers</h3>")
    if uncovered:
        out.append('<ul class="plain">' + "".join(f"<li>{esc(u)}</li>" for u in uncovered) + "</ul>")
    else:
        out.append('<p class="muted">None identified.</p>')
    return "\n".join(out)


def _not_checked(items: list, change_map: list, links: Optional[dict]) -> str:
    lis = [f"<li>{esc(i)}</li>" for i in items]
    if links is None:
        lis.append("<li>file links disabled: no project URL</li>")
    must = [
        f'<a href="#g-{n}">{esc(g.get("group"))}</a>'
        for n, g in enumerate(change_map, start=1)
        if g.get("risk") == "must_read"
    ]
    out = ['<ul class="nc">' + "".join(lis) + "</ul>"]
    if must:
        out.append("<p>Read these <b>must read</b> groups yourself regardless: " + ", ".join(must) + ".</p>")
    return "\n".join(out)


def _ordered_sections(review: dict, links: Optional[dict]) -> list:
    """[(id, title, body_html)] in page order, only sections with content."""
    findings = review["findings"] or []
    diagrams = review.get("diagrams") or []
    drafts = _drafts(findings)
    builtins = [
        ("verdict", "Verdict", _verdict(review["verdict"] or {}, findings)),
        ("rereview", "Re-review", _rounds(review["rounds"], links) if review.get("rounds") else ""),
        ("overview", "Overview", _overview(review["overview"]) if review.get("overview") else ""),
        ("intent", "Intent & reading order", _intent(review["intent"] or {}, review["change_map"] or [], links)),
        ("diagrams", "Diagrams", _diagrams(diagrams) if diagrams else ""),
        ("findings", "Findings", _findings(findings, links)),
        ("drafts", "Draft comments", drafts),
        ("tests", "Tests", _tests(review["tests"], findings) if review.get("tests") is not None else ""),
        ("not_checked", "Not checked by AI", _not_checked(review["not_checked"] or [], review["change_map"] or [], links)),
        ("method", "Method", f"<p>{esc(review['method'])}</p>" if review.get("method") else ""),
    ]
    extras: dict = {}
    default_anchor = "diagrams" if diagrams else "intent"
    known = {sid for sid, _, body in builtins if body}
    for x in review.get("extra_sections") or []:
        anchor = x.get("after") if x.get("after") in known else default_anchor
        extras.setdefault(anchor, []).append((slug(x.get("id") or x.get("title")), str(x.get("title") or ""), str(x.get("html") or "")))
    out = []
    for sid, title, body in builtins:
        if body:
            out.append((sid, title, body))
        out.extend(extras.get(sid, []))
    return out


def sections(review: dict) -> list:
    """Section ids present on the page, in order (for `retro.md`'s `sections:`)."""
    return [sid for sid, _, _ in _ordered_sections(review, links_for(review))]


_MERMAID_NODE = re.compile(r"[A-Za-z0-9_]+([\[\{\(])")
_MERMAID_CLOSE = {"[": "]", "{": "}", "(": ")"}


def mermaid_warnings(diagram: dict) -> list:
    """Node labels Mermaid cannot parse unquoted (brackets, parens, `;` inside).

    A heuristic, not a parser: it flags `id[text]`, `id{text}` and `id(text)`
    whose text holds another bracket, parenthesis or semicolon and is not a
    quoted string. Wrapping the label in quotes (`id["text"]`) fixes it.
    """
    out = []
    for key, where in (("before", " (before)"), ("mermaid", "")):
        for line in str(diagram.get(key) or "").splitlines():
            bare = re.sub(r'"[^"]*"', '""', line)
            for m in _MERMAID_NODE.finditer(bare):
                rest = bare[m.end():]
                idx = rest.find(_MERMAID_CLOSE[m.group(1)])
                inner = rest[:idx] if idx >= 0 else rest
                if any(c in inner for c in "[]{}();"):
                    node = bare[m.start():m.end() - 1]
                    out.append(
                        f"diagram {diagram.get('title')!r}{where}: node {node!r} has brackets, parentheses or ';' "
                        "in an unquoted label; write it as " + node + '["..."]'
                    )
                    break
    return out


# --------------------------------------------------------------------------- page

CSS = """
:root {
  --bg:#f6f7f5; --bg2:#ffffff; --fg:#1d2420; --muted:#5d6862; --line:#d9ded9;
  --accent:#0f6e64; --accent-soft:#dcefeb;
  --blocker:#8f1d1d; --major:#b4541a; --minor:#8a6d0b; --nit:#4e5a66; --praise:#2a6f3a;
  --ok:#2a6f3a; --warn:#b4541a; --bad:#8f1d1d; --info:#3a5f8a;
  --sans:system-ui,-apple-system,"Segoe UI",sans-serif; --mono:ui-monospace,Menlo,Consolas,monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#141917; --bg2:#1c2320; --fg:#e6ebe8; --muted:#9aa7a0; --line:#2e3834; --accent:#5fc3b5; --accent-soft:#1f3a36; --blocker:#ff8080; --major:#f0a06a; --minor:#e3c45a; --nit:#aab4bd; --praise:#7fd092; --ok:#7fd092; --warn:#f0a06a; --bad:#ff8080; --info:#8db6e0; color-scheme:dark } }
:root[data-theme="dark"] { --bg:#141917; --bg2:#1c2320; --fg:#e6ebe8; --muted:#9aa7a0; --line:#2e3834; --accent:#5fc3b5; --accent-soft:#1f3a36; --blocker:#ff8080; --major:#f0a06a; --minor:#e3c45a; --nit:#aab4bd; --praise:#7fd092; --ok:#7fd092; --warn:#f0a06a; --bad:#ff8080; --info:#8db6e0; color-scheme:dark }
* { box-sizing:border-box; }
body { background:var(--bg); color:var(--fg); font-family:var(--sans); font-size:15px; line-height:1.55; margin:0; }
.wrap { max-width:1080px; margin:0 auto; padding:24px 16px 64px; overflow-wrap:anywhere; }
h1 { font-size:1.8rem; line-height:1.15; margin:0 0 6px; }
h2 { font-size:1.4rem; margin:48px 0 12px; padding-top:8px; border-top:1px solid var(--line); }
h3 { font-size:1.05rem; margin:22px 0 8px; }
p { margin:0 0 10px; max-width:76ch; }
a { color:var(--accent); }
code, pre { font-family:var(--mono); font-size:0.86em; }
pre { white-space:pre-wrap; word-break:break-word; margin:0; }
.muted { color:var(--muted); font-size:0.9em; }
.meta { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:6px 24px; font-size:0.92em; margin:14px 0 0; padding:12px 0; border-top:1px solid var(--line); border-bottom:1px solid var(--line); }
.meta div b { color:var(--muted); font-weight:500; display:block; font-size:0.8em; text-transform:uppercase; letter-spacing:.04em; }
nav.toc { position: sticky; top:0; background:var(--bg); z-index:2; display:flex; flex-wrap:wrap; gap:4px 14px; padding:8px 0; border-bottom:1px solid var(--line); font-size:0.9em; margin-bottom:8px; }
nav.toc a { text-decoration:none; color:var(--fg); }
nav.toc a:hover { color:var(--accent); }
.verdict-box { background:var(--accent-soft); border-left:4px solid var(--accent); padding:14px 16px; margin:18px 0; }
.verdict-box p { max-width:none; margin:0; }
.tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(110px,1fr)); gap:10px; margin:14px 0; }
.tile { background:var(--bg2); border:1px solid var(--line); padding:10px 12px; }
.tile b { display:block; font-size:1.5rem; font-variant-numeric:tabular-nums; line-height:1.1; }
.tile span { color:var(--muted); font-size:0.82em; }
.pill { display:inline-block; font-size:0.72em; font-weight:600; text-transform:uppercase; letter-spacing:.04em; padding:2px 7px; border-radius:3px; border:1px solid currentColor; line-height:1.5; white-space:nowrap; }
.sev-blocker{color:var(--blocker)} .sev-major{color:var(--major)} .sev-minor{color:var(--minor)} .sev-nit{color:var(--nit)} .sev-praise{color:var(--praise)}
.r-must{color:var(--bad)} .r-care{color:var(--warn)} .r-skim{color:var(--ok)}
.ok{color:var(--ok)} .warn{color:var(--warn)} .bad{color:var(--bad)} .info{color:var(--info)}
.tag { color:var(--muted); font-size:0.8em; text-transform:uppercase; letter-spacing:.04em; }
details { border:1px solid var(--line); background:var(--bg2); margin:0 0 6px; }
details summary { cursor:pointer; padding:9px 12px; display:flex; flex-wrap:wrap; align-items:center; gap:8px; list-style:none; }
details summary::-webkit-details-marker { display:none; }
details summary::before { content:"\\25B8"; color:var(--muted); font-size:0.8em; }
details[open] summary::before { content:"\\25BE"; }
details summary:focus-visible { outline:2px solid var(--accent); outline-offset:-2px; }
.fbody { padding:4px 14px 12px 30px; border-top:1px solid var(--line); }
.fbody p { max-width:none; }
.ftitle { font-weight:500; flex:1 1 300px; min-width:0; }
.fref, .ref { font-family:var(--mono); font-size:0.8em; }
.vb { color:var(--info); }
details.also { background:var(--bg); }
details.also > summary { color:var(--muted); }
details.also > .finding { margin:0 8px 6px; }
.decision { font-size:0.93em; border-left:3px solid var(--line); padding:4px 10px; }
.d-accept, .d-edit { border-color:var(--ok); } .d-reject { border-color:var(--muted); }
.draft { border:1px dashed var(--line); margin:10px 0; }
.draft-head { display:flex; justify-content:space-between; align-items:center; gap:8px; padding:4px 10px; font-size:0.8em; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); border-bottom:1px dashed var(--line); }
.draft pre { padding:8px 10px; font-size:0.84em; }
button.copy { font:inherit; font-size:0.9em; background:var(--bg); color:var(--fg); border:1px solid var(--line); padding:2px 10px; cursor:pointer; }
button.copy:hover { border-color:var(--accent); color:var(--accent); }
button.copy:focus-visible { outline:2px solid var(--accent); }
.filters { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin:10px 0 14px; font-size:0.9em; }
.filters select, .filters input { font:inherit; background:var(--bg2); color:var(--fg); border:1px solid var(--line); padding:4px 8px; max-width:100%; }
table { border-collapse:collapse; width:100%; font-size:0.9em; }
th, td { text-align:left; vertical-align:top; padding:7px 8px; border-bottom:1px solid var(--line); }
th { color:var(--muted); font-weight:500; font-size:0.85em; text-transform:uppercase; letter-spacing:.04em; }
.twrap, .mwrap { overflow-x:auto; }
.diagram { margin:18px 0; background:var(--bg2); border:1px solid var(--line); padding:10px 12px; }
.diagram figcaption { margin-bottom:8px; }
.mcols { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
.mcols > div { min-width:0; }
.mcap { color:var(--muted); font-size:0.8em; text-transform:uppercase; letter-spacing:.04em; margin-bottom:4px; }
@media (max-width:640px) { .mcols { grid-template-columns:1fr; } }
.kind { color:var(--info); }
ul.files { columns:2; column-gap:24px; padding-left:18px; font-size:0.9em; }
@media (max-width:640px) { ul.files { columns:1; } }
ul.nc li, ul.plain li, ol.plain li { margin-bottom:6px; }
"""

JS = """
(function () {
  var sev = document.getElementById('sevf'), src = document.getElementById('srcf'), q = document.getElementById('q'), count = document.getElementById('count');
  var items = Array.prototype.slice.call(document.querySelectorAll('#flist .finding'));
  function apply() {
    var s = sev.value, l = src.value, t = q.value.toLowerCase(), n = 0;
    items.forEach(function (el) {
      var ok = (!s || el.dataset.sev === s) && (!l || el.dataset.source === l) && (!t || el.textContent.toLowerCase().indexOf(t) >= 0);
      el.hidden = !ok; if (ok) n++;
    });
    count.textContent = n + ' of ' + items.length + ' shown';
  }
  if (sev && src && q && count) {
    [sev, src].forEach(function (x) { x.addEventListener('change', apply); });
    q.addEventListener('input', apply);
    apply();
  }
  var expanded = false, expand = document.getElementById('expand');
  if (expand) expand.addEventListener('click', function () {
    expanded = !expanded;
    items.forEach(function (el) { if (!el.hidden) el.open = expanded; });
    this.textContent = expanded ? 'Collapse all' : 'Expand all';
  });
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest('button.copy[data-target]'); if (!b) return;
    var pre = document.getElementById(b.dataset.target); if (!pre) return;
    var text = pre.textContent;
    function done(ok) { b.textContent = ok ? 'Copied' : 'Select and copy'; setTimeout(function () { b.textContent = 'Copy'; }, 1500); }
    function selectText(el) { var r = document.createRange(); r.selectNodeContents(el); var s = window.getSelection(); s.removeAllRanges(); s.addRange(r); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }, function () { selectText(pre); done(false); });
    } else { selectText(pre); done(false); }
  });
  function openHash() {
    if (!location.hash) return;
    var t = document.getElementById(location.hash.slice(1));
    if (t && t.tagName === 'DETAILS') { t.open = true; t.scrollIntoView(); }
  }
  openHash();
  window.addEventListener('hashchange', openHash);
})();
"""


def render(review: dict) -> str:
    """The whole page as an HTML string. Raises ValueError on a missing required key."""
    missing = missing_keys(review)
    if missing:
        raise ValueError("missing required key: " + ", ".join(missing))
    links = links_for(review)
    mr = review["mr"] or {}
    parts = _ordered_sections(review, links)
    nav = '<nav class="toc" aria-label="Sections">' + "".join(
        f'<a href="#{esc(sid)}">{esc(title)}</a>' for sid, title, _ in parts
    ) + "</nav>"
    body = "\n".join(f'<h2 id="{esc(sid)}">{esc(title)}</h2>\n{html_}' for sid, title, html_ in parts)
    mermaid = (
        f'<script src="{MERMAID_SRC}"></script>\n'
        "<script>mermaid.initialize({startOnLoad:true, theme: window.matchMedia"
        "('(prefers-color-scheme: dark)').matches ? 'dark' : 'default'});</script>\n"
        if review.get("diagrams")
        else ""
    )
    title = esc(mr.get("title")) or "Merge request review"
    return (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{title}</title>\n<style>{CSS}</style>\n</head>\n<body>\n"
        '<div class="wrap">\n'
        + _header(mr, links)
        + nav
        + "\n"
        + body
        + "\n</div>\n"
        + mermaid
        + f"<script>{JS}</script>\n</body>\n</html>\n"
    )


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Render review-assist's review.json to review.html")
    parser.add_argument("review_json", help="path to review.json")
    parser.add_argument("-o", "--output", help="output path (default: review.html next to the input)")
    ns = parser.parse_args(argv)
    src = pathlib.Path(ns.review_json)
    try:
        review = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"review_render: cannot read {src}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(review, dict):
        print(f"review_render: {src} must hold a JSON object", file=sys.stderr)
        return 2
    missing = missing_keys(review)
    if missing:
        print(f"review_render: {src} missing required key: {', '.join(missing)}", file=sys.stderr)
        return 2
    out = pathlib.Path(ns.output) if ns.output else src.with_name("review.html")
    out.write_text(render(review), encoding="utf-8")
    for d in review.get("diagrams") or []:
        for w in mermaid_warnings(d):
            print(f"review_render: warning: {w}", file=sys.stderr)
    print(f"wrote {out}")
    print("sections: [" + ", ".join(sections(review)) + "]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
