"""Extract a candidate total for review, never infer it from line items or tax."""

import re
import unicodedata
from decimal import Decimal

from qtrade_agent.employees.models import InvalidEmployee

# Electronic invoices often put the uppercase total and 小写 on separate lines.
_TOTAL = re.compile(
    r"(?:价税合计|(?<![不未])含税(?:总额|金额)|发票总额|\(?小写\)?)"
    r"\s*:?\s*(?:\(小写\)\s*)?(?:人民币\s*)?¥?\s*"
    r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]{1,2})?"
    r"(?![0-9.,%a-zA-Z]|\s+[.0-9])"
)


def invoice_amount(text: str) -> str | None:
    """One file represents one invoice. Ambiguous or unsupported amounts need review."""
    text = " ".join(unicodedata.normalize("NFKC", text).split())
    # Join spaced Chinese labels, but keep adjacent numeric columns separate.
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    totals = list(_TOTAL.finditer(text))
    if len(totals) != 1 or text.count("价税合计") > 1:
        return None
    units, fraction = totals[0].groups()
    units = units.replace(",", "")
    if len(units) > 10:
        return None
    return format(Decimal(units + (fraction or "")), ".2f")


def reconcile(data: dict[str, str], field: str, widget: str, amounts: list[str]) -> dict[str, str]:
    """Set file-derived fields only. The submitted claim is never a scan result."""
    details = ", ".join(amounts)
    total = sum(Decimal(value) for value in amounts)
    facts = {
        "发票张数": str(len(amounts)),
        "发票金额明细": details,
        "发票合计": f"{total:.2f}",
    }
    claim_fields = ("申报金额", "报销金额")
    if field not in claim_fields:
        data[field] = details if widget == "invoice" else facts["发票合计"]
    claim = next((k for k in claim_fields if k in data), None)
    if claim:
        value = data[claim].strip()
        if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value):
            raise InvalidEmployee(f"请提供单笔{claim}，最多两位小数")
        requested = Decimal(value)
        difference = requested - total
        facts.update(
            {
                "申报金额": f"{requested:.2f}",
                "票据差额": f"{difference:.2f}",
                "发票核对": (
                    f"发票不足 {difference:.2f} 元，请补票或调整申报金额"
                    if difference > 0
                    else f"申报金额低于发票合计 {-difference:.2f} 元，请核实是否部分报销"
                    if difference < 0
                    else "与申报金额一致"
                ),
            }
        )
    return facts
