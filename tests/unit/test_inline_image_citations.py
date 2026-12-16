"""The images a formatted text cites (#1373): only sources with the shape of the image route."""

from uuid import UUID

from skeleton.files.inline_images import cited_images

ORG = UUID("aaaaaaaa-1111-4111-8111-bbbbbbbbbbbb")
IMAGE = UUID("22222222-2222-4222-8222-222222222222")
OTHER = UUID("33333333-3333-4333-8333-333333333333")


def test_citations_keep_order_and_drop_repeats_and_other_sources():
    text = (
        f"![a](/o/{ORG}/images/{IMAGE}/) e ![b](/o/{ORG}/images/{OTHER}/)\n\n"
        f"![de novo](/o/{ORG}/images/{IMAGE}/) ![fora](https://exemplo.test/x.png) ![d](data:image/png;base64,AA==)"
        f"\n\n[link](/o/{ORG}/images/{OTHER}/) `![code](/o/{ORG}/images/{OTHER}/)`"
    )
    assert cited_images(text) == [(ORG, IMAGE), (ORG, OTHER)]


def test_no_citation_in_plain_or_malformed_text():
    assert cited_images("") == []
    assert cited_images("sem imagem") == []
    assert cited_images(f"![x](/o/{ORG}/images/not-a-uuid/)") == []
    assert cited_images(f"![x](/o/{str(ORG).upper()}/images/{IMAGE}/)") == []
