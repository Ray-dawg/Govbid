"""How is this tender submitted? (Phase 4, W6)

* ``rules``    deterministic evidence extraction and the decision table (always first)
* ``llm``      a narrow, verified second stage for tenders the rules found no statement about
* ``service``  gather the sources, decide, store, and raise the human-queue items
* ``handoff``  the package a person needs to submit a tender the system will not

Labels: ``DIRECT`` (the bid is sent by email to a stated address), ``ARIBA`` (SAP Ariba),
``CONNECT_BRU`` (Canada Post epost Connect / a Bid Receiving Unit), ``OTHER`` (another portal,
CanadaBuys itself, post, courier, hand, fax) and ``UNKNOWN``. Only ``DIRECT`` can ever be eligible
for the autonomous path, and only with every document read.
"""

DIRECT = "DIRECT"
ARIBA = "ARIBA"
CONNECT_BRU = "CONNECT_BRU"
OTHER = "OTHER"
UNKNOWN = "UNKNOWN"
LABELS = (DIRECT, ARIBA, CONNECT_BRU, OTHER, UNKNOWN)
THIRD_PARTY = (ARIBA, CONNECT_BRU, OTHER)
