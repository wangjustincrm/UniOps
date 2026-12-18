"""The gallery's sample document (demo_app/samples.py, phase 2 gap 9): built from made-up data by the base's PDF layout,
for any signed-in person; nobody signed in gets nothing."""
import re

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def test_a_signed_in_person_opens_the_sample_pdf_and_nobody_else_does(http):
    r = await http.get("/samples/document.pdf", headers=as_("nia"))            # no key at all: still a person
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == 'inline; filename="sample-document.pdf"'
    assert r.content.startswith(b"%PDF-") and len(re.findall(rb"/Type /Page[^s]", r.content)) >= 2
    assert re.search(rb"/BaseFont /[A-Z]{6}\+WenQuanYiZenHei", r.content)      # the CJK text in the embedded font
    assert (await http.get("/samples/document.pdf")).status_code == 401         # deny: not signed in
