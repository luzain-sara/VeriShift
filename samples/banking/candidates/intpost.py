"""Candidate for INTPOST.cbl. Hand-written (with Claude), NOT produced by the Engine's Gemini translation."""
import re
import sys
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

CENT = Decimal("0.01")
NUMBER = re.compile(r" *[+-]?(\d+(\.\d*)?|\.\d+) *")


def main():
    total = Decimal("0.00")
    for raw in sys.stdin:
        line = raw.rstrip("\r\n").rstrip(" ")
        if line == "END":
            break
        fields = (line.split("|") + ["", ""])[:2]
        if not (NUMBER.fullmatch(fields[0][:20].ljust(20)) and NUMBER.fullmatch(fields[1][:10].ljust(10))):
            print("RESULT|BAD-INPUT|0.00")
            continue
        balance = Decimal(fields[0].strip()).quantize(CENT, rounding=ROUND_DOWN)
        days = int(Decimal(fields[1].strip()))
        interest = Decimal("0.00")
        if balance > 0 and 0 < days <= 366:
            interest = (balance * Decimal("3.65") * days / 36500).quantize(CENT, rounding=ROUND_HALF_UP)
        total += interest
        print(f"RESULT|OK|{interest:.2f}")
    print(f"TOTAL|{total:.2f}")


if __name__ == "__main__":
    main()
