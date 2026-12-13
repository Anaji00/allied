"""SYNTHETIC request and vendor-quote samples for the demo seed and the tests. Everything here is made up: the customer, the vendor, the people, the part numbers and the figures. None of it is real data."""
CUSTOMER = "Demo Mining Supply Co"
VENDOR = "Redwood Kilns Ltd"

# (a) an email with a PDF attached: the PDF's text lists the items
RFQ_EMAIL_WITH_PDF = {
    "subject": "RFQ: ceramic wear liners",
    "body": "Hello, please quote the attached list. Thanks, Pat Buyer",
    "attachments": [{"name": "request.pdf", "text": "REQUEST FOR QUOTATION\nItem 1 - 20 x Alumina wear liner tile 6in x 6in x 1in\nItem 2 - 4 x Ceramic lined elbow 6in 90 degree\nItem 3 - 2 x Flanged spool piece 12in x 36in\nDelivery: 8 weeks\n"}],
}
# (b) an email with only an inquiry: nothing to read
RFQ_BARE_INQUIRY = {
    "subject": "Wear parts for our mill",
    "body": "Hi, can you help us with some wear parts for our mill? It keeps eating liners. Let me know what you need from us. Thanks, Pat",
    "attachments": [],
}
# (c) drawings plus a plain explanation: the drawings are files (not read here), the words say what is wanted
RFQ_DRAWINGS_WITH_EXPLANATION = {
    "subject": "Drawings for the new chute",
    "body": "Attached are the drawings DMS-CHUTE-01 and DMS-CHUTE-02. We need the chute fabricated in 3/8in plate with a replaceable ceramic liner. Five sets please.",
    "attachments": [{"name": "DMS-CHUTE-01.dwg", "text": ""}, {"name": "DMS-CHUTE-02.dwg", "text": ""}],
}
# a vendor's quotation as pasted text (fake numbers)
VENDOR_QUOTE_TEXT = (f"Quotation from {VENDOR}\n1  Alumina wear liner tile 6in x 6in x 1in   20   $14.50   $290.00\n2  Ceramic lined elbow 6in 90 degree   4   $310.00   $1,240.00\n"
                     "Total $1,530.00\nFreight $200.00\nLead time 6 weeks\n")
