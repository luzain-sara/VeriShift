"""Candidate for ACCTPOST.cbl. Hand-written (with Claude), NOT produced by the Engine's Gemini translation."""
import re
import sys
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

CENT = Decimal("0.01")
NUMBER = re.compile(r" *[+-]?(\d+(\.\d*)?|\.\d+) *")


def main():
    balance, savings, count = Decimal("1000.00"), Decimal("0.00"), 0
    for raw in sys.stdin:
        line = raw.rstrip("\r\n").rstrip(" ")
        if line == "END":
            break
        fields = (line.split("|") + ["", ""])[:2]
        kind = fields[0][:1] or " "
        fee, status = Decimal("0.00"), "OK"
        amount = None
        if NUMBER.fullmatch(fields[1][:20].ljust(20)):
            amount = Decimal(fields[1].strip()).quantize(CENT, rounding=ROUND_DOWN)
        if amount is None or amount <= 0 or amount > Decimal("100000.00"):
            status = "BAD-AMOUNT"
        elif kind == "D":
            balance += amount
        elif kind == "W":
            if amount > Decimal("500.00"):
                fee = (amount * Decimal("1.25") / 100).quantize(CENT, rounding=ROUND_HALF_UP)
            if amount + fee > balance:
                status, fee = "NO-FUNDS", Decimal("0.00")
            else:
                balance -= amount + fee
        elif kind == "T":
            if amount > balance:
                status = "NO-FUNDS"
            else:
                balance -= amount
                savings += amount
        else:
            status = "BAD-TYPE"
        print(f"RESULT|{kind}|{status}|{fee:.2f}|{balance:.2f}|{savings:.2f}")
        count += 1
    print(f"TRANSACTIONS|{count:04d}")


if __name__ == "__main__":
    main()
