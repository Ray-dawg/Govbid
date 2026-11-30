# Classification report

How well the rules decide how a tender is submitted, measured on real tenders from the CanadaBuys open-tender feed of 2026-11-28 that a person labelled by reading each notice. The rules run on the notice text alone, as if every document had been read; in production a DIRECT label also needs every document read. The number that must be zero is the count of tenders called DIRECT that are not: a wrong DIRECT would send a bid to the wrong place.

Labels are one reader's judgement and have not been confirmed by the owner.

## Development set

45 notices chosen to cover every label and the lookalikes that nearly caused a wrong DIRECT. The rules were written and corrected while looking at this feed, so these figures are optimistic.

**Tenders the rules called DIRECT that are not: 0** (of 45).

| truth \ rules | DIRECT | ARIBA | CONNECT_BRU | OTHER | UNKNOWN |
|---|---|---|---|---|---|
| **DIRECT** | 7 | 0 | 0 | 0 | 1 |
| **ARIBA** | 0 | 6 | 0 | 0 | 0 |
| **CONNECT_BRU** | 0 | 0 | 6 | 0 | 0 |
| **OTHER** | 0 | 0 | 0 | 6 | 0 |
| **UNKNOWN** | 0 | 0 | 0 | 0 | 19 |

| label | tenders | called by rules | correct | precision | recall |
|---|---|---|---|---|---|
| DIRECT | 8 | 7 | 7 | 100% | 88% |
| ARIBA | 6 | 6 | 6 | 100% | 100% |
| CONNECT_BRU | 6 | 6 | 6 | 100% | 100% |
| OTHER | 6 | 6 | 6 | 100% | 100% |
| UNKNOWN | 19 | 20 | 19 | 95% | 100% |

Disagreements (1):

* `cb-879-68591199`: a person said **DIRECT**, the rules said **UNKNOWN** (safe: not DIRECT). *(by design: two addresses: the system sends it to a person by design, so this is a deliberate recall miss)* Basis: Bid submission by email is permitted. Please email two named addresses.

## Blind holdout

40 notices drawn at random (seed 424242) from the notices that mention submission at all, excluding the development set and Ariba-address notices, and labelled BEFORE the classifier was run on them (see `holdout_labels.json`). Their first result is the honest estimate; any later change to the rules is a change made after seeing them.

**Tenders the rules called DIRECT that are not: 0** (of 40).

| truth \ rules | DIRECT | ARIBA | CONNECT_BRU | OTHER | UNKNOWN |
|---|---|---|---|---|---|
| **DIRECT** | 4 | 0 | 0 | 0 | 1 |
| **ARIBA** | 0 | 1 | 0 | 0 | 0 |
| **CONNECT_BRU** | 0 | 0 | 1 | 0 | 0 |
| **OTHER** | 0 | 0 | 0 | 8 | 0 |
| **UNKNOWN** | 0 | 0 | 0 | 0 | 25 |

| label | tenders | called by rules | correct | precision | recall |
|---|---|---|---|---|---|
| DIRECT | 5 | 4 | 4 | 100% | 80% |
| ARIBA | 1 | 1 | 1 | 100% | 100% |
| CONNECT_BRU | 1 | 1 | 1 | 100% | 100% |
| OTHER | 8 | 8 | 8 | 100% | 100% |
| UNKNOWN | 25 | 26 | 25 | 96% | 100% |

Disagreements (1):

* `cb-488-48678041`: a person said **DIRECT**, the rules said **UNKNOWN** (safe: not DIRECT). *(by design: two addresses: the system sends it to a person by design)* Basis: Bid submission by email is permitted. Please email two named addresses.

## What this does and does not show

* The rules say UNKNOWN or a third party whenever they are unsure; UNKNOWN goes to a person.
* These are small sets, and most notices say nothing about submission at all, so the percentages describe these sets, not the whole feed.
* A DIRECT label is not enough for the autonomous path: every document must also have been read, and the notice must be an ordinary request for proposal in English.
