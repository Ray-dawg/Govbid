"""Should we bid? (Phase 5, W8 + W9)

* ``facts``       what a tender says about clearances, set-asides, certifications, value, insurance,
                  forms and bid validity, each with its verbatim quotation
* ``criteria``    mandatory (M) and rated (R) criteria read out of the documents by rules
* ``hardstops``   the deterministic decision table: NO_BID / NEEDS_INPUT / PROCEED
* ``extractor``   the typed, quote-verified model stage of requirement extraction
* ``service``     gather, decide, store, and keep the human queue in step

The hard stops are code, not model judgement. A model is only ever consulted after every hard stop has
passed, and nothing it says can undo one.
"""

NO_BID = "NO_BID"
NEEDS_INPUT = "NEEDS_INPUT"
PROCEED = "PROCEED"
VERDICTS = (NO_BID, NEEDS_INPUT, PROCEED)
