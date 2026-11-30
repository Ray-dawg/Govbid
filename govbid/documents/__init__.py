"""Tender documents (Phase 4, W7): download, store, parse.

* ``storage``  content-addressed originals on local disk (object storage is a swap of this module)
* ``robots``   an RFC 9309 robots.txt matcher: what this client may fetch
* ``fetch``    polite, verified download of attachments from the fixed hosts, robots honoured
* ``parse``    PDF / DOCX / XLSX / ZIP / HTML / text to plain text, with OCR for scanned pages
* ``language`` English / French / bilingual detection
* ``service``  prepare a tender: fetch, parse and store its documents, then classify it

Tender documents are untrusted input. Nothing here executes, renders or follows anything inside
them: they are read as bytes, converted to text, and the text is only ever treated as data.
"""
