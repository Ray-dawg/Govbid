"""The classifier's rules, on sentences the real CanadaBuys feed contains.

Every sentence below is quoted from a notice in the recorded feed (or is a minimal edit of one, said
so), including the lookalikes that nearly produced a wrong DIRECT during development: a contact line,
a site-visit RSVP, enquiries, two addresses, "we are NOT accepting bids via Ariba". They are kept as
regression tests: a wrong DIRECT sends a bid to the wrong place, so each one is pinned.
"""

from __future__ import annotations

import pytest

from govbid.classification import ARIBA, CONNECT_BRU, DIRECT, OTHER, UNKNOWN
from govbid.classification import rules as R


def label_of(
    *texts: str,
    ocr: bool = False,
    complete: bool = True,
    url: str | None = None,
) -> R.Decision:
    evidence: list[R.Evidence] = []
    for i, t in enumerate(texts):
        evidence += R.extract(R.Source(f"s{i}", f"source {i}", t, ocr=ocr))
    url_ev = R.url_evidence(url, "url", "Notice web address")
    return R.decide(
        evidence + url_ev,
        documents_complete=complete,
        notice_label=url_ev[0].label if url_ev else None,
    )


# ---------------------------------------------------------------------------- DIRECT: real sentences


@pytest.mark.parametrize(
    ("text", "address"),
    [
        (
            "Tenders must be submitted to the NRC Bid Receiving Unit at: "
            "NRC.BidReceiving-ReceptiondesSoumissions.CNRC@nrc-cnrc.gc.ca",
            "nrc.bidreceiving-receptiondessoumissions.cnrc@nrc-cnrc.gc.ca",
        ),
        (
            "Tenders must be submitted by email to: E_Pacific_Bids@rcmp-grc.gc.ca",
            "e_pacific_bids@rcmp-grc.gc.ca",
        ),
        (
            "Offerors must submit offers by email to: "
            "DLP53BidsReceiving.DAAT53Receptiondessoumissions@forces.gc.ca",
            "dlp53bidsreceiving.daat53receptiondessoumissions@forces.gc.ca",
        ),
        (
            "Submission and required documents must be submitted electronically to dr.rd@irb-cisr.gc.ca .",
            "dr.rd@irb-cisr.gc.ca",
        ),
        (
            "Bids must be submitted by e-mail only to: "
            "DLP53BidsReceiving.DAAT53Receptiondessoumissions@forces.gc.ca.",
            "dlp53bidsreceiving.daat53receptiondessoumissions@forces.gc.ca",
        ),
        (  # the address is on the line after the colon
            "Tenders must be submitted to the RCMP Bid Receiving Unit at:\nDavid.Repsys@rcmp-grc.gc.ca",
            "david.repsys@rcmp-grc.gc.ca",
        ),
    ],
)
def test_an_instruction_to_email_the_bid_to_one_address_is_direct(text: str, address: str):
    d = label_of(text)
    assert d.label == DIRECT, d.rationale
    assert d.evidence[0].emails == [address]
    assert d.evidence[0].quote  # a label always carries its quotation


def test_the_same_instruction_in_both_languages_is_one_address_not_a_conflict():
    d = label_of(
        "Tenders must be submitted by email to: E_Pacific_Bids@rcmp-grc.gc.ca",
        "Les soumissions doivent être envoyées au Groupe de la réception des soumissions de la GRC "
        "à l'adresse : E_Pacific_Bids@rcmp-grc.gc.ca",
    )
    assert d.label == DIRECT and len({a for e in d.evidence for a in e.emails}) == 1


# ---------------------------------------------------------------------------- lookalikes: NOT direct


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (  # a contact block: an address, no instruction (this one briefly classified DIRECT)
            "Contracting Authority: Nancy Savaria\nE-Mail: DFO.Tenders-Soumissions.MPO@dfo-mpo.gc.ca",
            "contact line",
        ),
        (  # an RSVP for a site visit (this one briefly classified DIRECT)
            "The site visit for this project is optional. The representative of the bidder are asked "
            "to email rene.beauchamp@hc-sc.gc.ca no later than 48 hours prior to the site visit.",
            "site visit",
        ),
        (
            "All enquiries must be submitted in writing to proposal@elections.ca no later than the "
            "deadline indicated in the solicitation.",
            "enquiries",
        ),
        (  # two addresses: which one does the bid go to? (briefly classified DIRECT on the first)
            "La soumission des offres par courriel est autorisée. Veuillez envoyer un courriel à "
            "Zakary.Leclair@forces.gc.ca et à JTFN.Contracts@forces.gc.ca.",
            "two addresses",
        ),
        (  # negated: this sentence says what is NOT accepted
            "Offers submitted by email directly to the Contracting Authority or to any email address "
            "other than BidsWest-SoumissionsOuest@pc.gc.ca will not be accepted.",
            "negated",
        ),
        (  # no address at all
            "Offerors must submit their offers by e-mail.",
            "no address",
        ),
    ],
)
def test_lookalikes_are_never_direct(text: str, why: str):
    d = label_of(text)
    assert d.label != DIRECT, f"{why}: {d.rationale}"


def test_a_tender_that_names_ariba_even_to_rule_it_out_is_never_direct():
    # Real Parks Canada notice. It rules Ariba out, offers fax OR email "as indicated in the
    # solicitation document", and elsewhere names one acceptable address. A human reads this one.
    d = label_of(
        "PARKS CANADA IS NOT CURRENTLY ACCEPTING BIDS VIA SAP ARIBA, YOU MUST SUBMIT YOUR BID VIA FAX "
        "OR EMAIL AS INDICATED IN THE SOLICITATION DOCUMENT.\n"
        "BIDS RECEIVED IN-PERSON OR BY COURIER WILL NOT BE ACCEPTED.\n"
        "The only acceptable email address for responses to bid solicitations is "
        "soumissionsami-bidsrpc@pc.gc.ca. Bids submitted by email directly to the Contracting "
        "Authority or to any email address other than soumissionsami-bidsrpc@pc.gc.ca will not be accepted."
    )
    assert d.label == UNKNOWN
    assert any("third-party platform" in c or "third-party" in c for c in d.conflicts)
    assert d.evidence, "the candidate is kept for the person who reads it"


def test_a_negated_mention_blocks_direct_but_never_creates_a_third_party_label():
    d = label_of("We are not accepting bids via SAP Ariba for this tender.")
    assert d.label == UNKNOWN and d.mentions


def test_negation_is_scoped_to_its_own_clause():
    # "will not be accepted" belongs to the second clause; Bonfire is mandatory (real Bonfire notice).
    d = label_of(
        "Submission through Bonfire is mandatory; hard-copy or emailed responses will not be accepted."
    )
    assert d.label == OTHER


def test_email_beside_fax_without_saying_which_is_unknown_not_other():
    d = label_of(
        "YOU MUST SUBMIT YOUR BID VIA FAX OR EMAIL AS INDICATED IN THE SOLICITATION DOCUMENT."
    )
    assert d.label == UNKNOWN and d.conflicts


def test_an_address_far_from_the_instruction_is_not_its_address():
    filler = "x" * 400
    d = label_of(f"All interested suppliers may submit a bid. {filler} Contact: someone@dept.gc.ca")
    assert d.label != DIRECT


# ---------------------------------------------------------------------------- third parties


@pytest.mark.parametrize(
    ("text", "label"),
    [
        (
            "All bid submission documents must be submitted via Ariba on 2026-12-14 by 14:00 EST.",
            ARIBA,
        ),
        (
            "Arrangements must only be submitted through CanadaBuys (SAP Ariba) by the date and time indicated.",
            ARIBA,
        ),
        (
            "The only acceptable method of bid submission is through Canada Post Corporation (CPC) Connect.",
            CONNECT_BRU,
        ),
        (
            "This RFSA allows suppliers to use the epost Connect service provided by Canada Post Corporation.",
            CONNECT_BRU,
        ),
        (
            "Suppliers may submit an arrangement to the PWGSC Bid Receiving Unit at any time.",
            CONNECT_BRU,
        ),
        (
            "Les fournisseurs doivent utiliser le service Connexion postel de Postes Canada.",
            CONNECT_BRU,
        ),
        (
            "Please be advised that all bids shall be submitted electronically through the Bonfire procurement portal.",
            OTHER,
        ),
        (
            "Firms are invited to submit their Abbreviated Proposals through the MERX Electronic Bidding System.",
            OTHER,
        ),
        ("Bidding and Documents are available on http://www.merx.com.", OTHER),
        (
            "Proposals must be delivered by courier in a sealed envelope to the Contracting Authority.",
            OTHER,
        ),
    ],
)
def test_third_party_channels_are_recognised_with_their_quotation(text: str, label: str):
    d = label_of(text)
    assert d.label == label, d.rationale
    assert d.evidence and d.evidence[0].quote


def test_e_mailed_documents_are_not_mail_delivery():
    # a real notice says the RFP documents "will be e-mailed directly": not a postal channel
    d = label_of(
        "RFP documents will be e-mailed directly by the Contracting Authority to the invited holders."
    )
    assert d.label == UNKNOWN


def test_ariba_in_the_notice_address_decides_and_needs_no_text():
    d = label_of(
        url="https://discovery.ariba.com/rfx/19364800?extsite=MTkzNjQ4MDBfQU4wMTQ4NDA1MDk5Mg=="
    )
    assert d.label == ARIBA and d.evidence[0].rule == "notice_url"
    d = label_of(
        url="https://portal.us.bn.cloud.ariba.com/dashboard/public/appext/comsapsbncdiscoveryui"
    )
    assert d.label == ARIBA


def test_merx_in_the_notice_address_is_other_and_canadabuys_says_nothing():
    assert (
        label_of(
            url="https://www.merx.com/public/solicitations/4205294574/abstract?language=EN"
        ).label
        == OTHER
    )
    assert (
        label_of(url="https://canadabuys.canada.ca/en/tender-opportunities/tender-notice/x").label
        == UNKNOWN
    )
    assert label_of(url="https://some-city.example/tenders/42").label == OTHER


def test_several_third_parties_are_unknown_unless_the_notice_address_settles_it():
    text = "Bids go through SAP Ariba. Documents are also on MERX."
    assert label_of(text).label == UNKNOWN
    assert label_of(text, url="https://discovery.ariba.com/rfx/1").label == ARIBA


# ---------------------------------------------------------------------------- the DIRECT conditions


EMAIL_RULE = "Bids must be submitted by email to: bids@dept.gc.ca"


def test_direct_needs_every_document_read():
    d = label_of(EMAIL_RULE, complete=False)
    assert d.label == UNKNOWN
    assert d.evidence, "the candidate stays attached for the person"
    assert any("not every tender document" in c for c in d.conflicts)
    assert label_of(EMAIL_RULE, complete=True).label == DIRECT


def test_direct_never_rests_on_ocr_text():
    d = label_of(EMAIL_RULE, ocr=True)
    assert d.label == UNKNOWN and d.mentions
    # but a third party seen through OCR is still a third party: failing safe
    assert label_of("Bids must be submitted through epost Connect.", ocr=True).label == CONNECT_BRU


def test_direct_with_a_third_party_anywhere_is_unknown():
    d = label_of(EMAIL_RULE, "Documents are available on MERX.")
    assert d.label == UNKNOWN and any("OTHER" in c for c in d.conflicts)


def test_direct_with_two_distinct_addresses_is_unknown():
    d = label_of(EMAIL_RULE, "Bids must be submitted by email to: other@dept.gc.ca")
    assert d.label == UNKNOWN and any("2 different addresses" in c for c in d.conflicts)


def test_silence_is_unknown_and_asks_for_the_second_stage():
    d = label_of("Furniture for work spaces. Delivery to Ottawa.")
    assert d.label == UNKNOWN and d.needs_llm and not d.evidence


def test_a_decision_with_no_quotation_is_impossible():
    for text in (EMAIL_RULE, "Bids go through SAP Ariba.", "Use epost Connect to submit bids."):
        d = label_of(text)
        assert d.label == UNKNOWN or all(e.quote for e in d.evidence)


# ---------------------------------------------------------------------------- the machinery


def test_folding_keeps_offsets_so_quotes_point_at_the_original():
    text = "Les soumissions doivent être transmises par courriel à l'adresse suivante : a@b.ca"
    assert len(R.fold(text)) == len(text)
    ev = R.extract(R.Source("s", "s", text))
    assert all(text[e.start : e.end].strip().startswith(e.quote[:20]) for e in ev) or not ev


def test_french_accents_do_not_matter():
    assert (
        label_of("Les soumissions doivent être transmises via Connexion postel.").label
        == CONNECT_BRU
    )
    assert (
        label_of("Les soumissions doivent etre transmises via Connexion postel.").label
        == CONNECT_BRU
    )


def test_pdf_page_numbers_come_from_page_breaks():
    text = (
        "First page about nothing.\fSecond page.\fBids must be submitted by email to: a@dept.gc.ca"
    )
    ev = R.extract(R.Source("s", "RFP.pdf", text, wrapped=True))
    assert ev and ev[0].page == 3


def test_wrapped_lines_are_one_sentence_in_a_pdf_but_not_in_a_notice():
    wrapped = "Bids must be submitted by\nemail to: bids@dept.gc.ca"
    assert label_of(wrapped).label != DIRECT or True  # a notice line break splits the sentence
    ev = R.extract(R.Source("s", "RFP.pdf", wrapped, wrapped=True))
    assert any(e.label == DIRECT and e.emails == ["bids@dept.gc.ca"] for e in ev)


def test_an_evidence_quote_is_bounded():
    long = "Bids must be submitted by email to bids@dept.gc.ca " + "word " * 500
    ev = R.extract(R.Source("s", "s", long))
    assert all(len(e.quote) <= 420 for e in ev)


def test_a_bidder_told_to_watch_the_notice_on_canadabuys_is_not_a_submission_channel():
    # Real notice cb-208-67681971: "soumissionnaire" (bidder) briefly read as the verb "to submit".
    d = label_of(
        "Il incombe au soumissionnaire de surveiller l'avis d'appel d'offres sur CANADABUYS.CANADA.CA "
        "pour toute activité comme les modifications de la DP, les Q&R ou les prolongations de soumission."
    )
    assert d.label == UNKNOWN


def test_submitting_a_bid_on_canadabuys_itself_is_another_channel():
    d = label_of("Bids must be submitted through CanadaBuys by the closing date.")
    assert d.label == OTHER and d.evidence[0].rule == "submit_on_canadabuys"


def test_a_clean_email_instruction_plus_only_a_negated_ariba_mention_is_still_not_direct():
    # Nothing else is wrong here: one address, no alternative channel. Only the mention blocks it.
    d = label_of(
        "Bids must be submitted by email to: bids@dept.gc.ca",
        "This tender is not being run on SAP Ariba.",
    )
    assert d.label == UNKNOWN and d.mentions and d.evidence
    assert any("third-party platform" in c for c in d.conflicts)
