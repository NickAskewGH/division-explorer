"""Present the published register fields and preserve historical paragraph breaks."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []

    def handle_data(self, data):
        self.text.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {"br", "p", "li", "item", "div"}:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag in {"p", "li", "item", "div"}:
            self.text.append("\n")


LABEL = re.compile(
    r"(?P<label>Name of (?:the )?(?:donor|sponsor|company|organisation|employer|payer)|"
    r"(?:Registered |Public )?Address(?: of (?:the )?(?:donor|sponsor|company|organisation|employer|payer))?|"
    r"Amount (?:of donation(?: or nature and value if donation in kind)?|and nature of gift|of donation or loan)|"
    r"(?:Nature and value|Nature|Value) of (?:the )?(?:gift|donation|benefit)(?: and any financial benefit)?|"
    r"Donor status|Status of donor|Date(?:s)? (?:of (?:receipt|acceptance|visit|payment)|received|accepted)|"
    r"(?:Destination|Purpose|Duration) of visit|Company (?:name|number|registration number)|"
    r"Payment (?:type|description|amount)|Hours(?: worked)?|Payer|Employer|Remuneration|"
    r"Role|Purpose|Destination|Amount|Value|Payment|Donor)\s*:\s*",
    re.IGNORECASE,
)

LABELS = {
    "DonorName": "Donor",
    "DonorPublicAddress": "Donor address",
    "DonorStatus": "Donor status",
    "DonorCompanyName": "Company name",
    "DonorCompanyIdentifier": "Company identifier",
    "DonorCompanyIdentifierSource": "Identifier source",
    "PayerName": "Payer",
    "PayerPublicAddress": "Payer address",
    "OrganisationName": "Organisation",
    "ReceivedDate": "Date received",
    "AcceptedDate": "Date accepted",
    "Description": "Description",
    "PaymentDescription": "Payment description",
    "Value": "Value",
    "StartDate": "Start date",
    "EndDate": "End date",
    "AroseOn": "Interest arose on",
    "Appg": "All-Party Parliamentary Group",
    "HasSoughtAcobaAdvice": "Sought ACOBA advice",
}
FIRST = (
    "DonorName",
    "DonorPublicAddress",
    "PayerName",
    "PayerPublicAddress",
    "Employer",
    "OrganisationName",
    "DonorCompanyName",
    "DonorCompanyIdentifier",
    "Value",
    "PaymentDescription",
    "Purpose",
    "Description",
)


def source_fields(description: str, raw_json: str | None) -> list[dict]:
    raw = json.loads(raw_json) if raw_json else {}
    official = raw.get("fields", {})
    if official:
        result = [{"label": "", "value": description}] if description else []
        for key in dict.fromkeys((*FIRST, *official)):
            value = (official.get(key) or "").strip()
            if (
                not value
                or value == description
                or key
                in {
                    "ID",
                    "Parent Interest ID",
                    "MNIS ID",
                    "Member",
                    "Summary",
                    "Category",
                    "Registered",
                    "Published",
                    "Link",
                }
                or key.startswith("Updated_")
            ):
                continue
            if key == "DonorCompanyName" and value == official.get("DonorName"):
                continue
            if repeated := re.fullmatch(
                r"(Donors|VisitLocations)_([A-Za-z]+)_(\d+)", key
            ):
                group, field, index = repeated.groups()
                head = "Donor" if group == "Donors" else "Location"
                friendly = {
                    "PublicAddress": "address",
                    "Name": "name",
                    "Value": "value",
                }.get(field)
                label = f"{head} {index} · {friendly or _words(field).lower()}"
            else:
                label = LABELS.get(key) or _words(key)
            if key == "Value" or re.fullmatch(r"Donors_Value_\d+", key):
                try:
                    value = f"£{Decimal(value):,.2f}"
                except InvalidOperation:
                    pass
            result.append(
                {
                    "label": label,
                    "value": {"True": "Yes", "False": "No"}.get(value, value),
                }
            )
        return result

    blocks = (
        raw.get("items")
        or raw.get("paragraphs")
        or ([raw["entry_html"]] if raw.get("entry_html") else [])
    )
    if blocks and all(isinstance(b, str) for b in blocks):
        parser = Paragraphs()
        parser.feed("\n".join(blocks))
        parser.close()
        text = "".join(parser.text).strip() or description
    else:
        text = description
    result = []
    for line in re.sub(
        r"\s*(\((?:Registered|Updated)\b)", r"\n\1", text, flags=re.IGNORECASE
    ).splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        matches = list(LABEL.finditer(line))
        preface = line[: matches[0].start()].strip() if matches else line
        if preface:
            if result and result[-1]["label"] and not result[-1]["value"]:
                result[-1]["value"] = preface
            else:
                result.append({"label": "", "value": preface})
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
            result.append(
                {"label": match["label"], "value": line[match.end() : end].strip()}
            )
    return result


def _words(key: str) -> str:
    separated = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key.replace("_", " "))
    return separated[:1].upper() + separated[1:].lower()
