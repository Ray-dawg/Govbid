"""Deadlines, notifications and post-submission tracking (Phase 8, W18).

Everything here is READ-and-TELL, never act:

  * ``notify``    the inbox. Every notification is kept; whether it also leaves the system is decided
                  by the owner's settings, dry-run and the kill switch (``deliver``).
  * ``events``    works out WHAT to tell a person from the state of the database (level-triggered: it
                  can be run any number of times and tells each thing once).
  * ``deadlines`` reminders as a closing time approaches, for bids still in progress.
  * ``outcomes``  what happened to a bid after it was submitted. A person records a win or a loss;
                  the system only records facts (the buyer cancelled; an award notice names this
                  solicitation) and never decides what they mean.
  * ``intel``     advisory competitive intelligence from the AwardIntelAgent, shown to a person and
                  read by nothing else.
  * ``sweep``     one pass of all of the above, run by the worker.

Nothing in this package can approve, advance, submit, price or change a setting.
"""
