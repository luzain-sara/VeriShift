"""Seeded defect for the held-out evaluation. See defects.json."""
import re
import sys
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

CENT = Decimal("0.01")
NUMBER = re.compile(r" *[+-]?(\d+(\.\d*)?|\.\d+) *")


def number(text):
    if not NUMBER.fullmatch(text):
        raise ValueError("not numeric")
    return Decimal(text.strip())


def price(balance, rate, days):
    interest = (balance * rate / 100).quantize(CENT, rounding=ROUND_DOWN)
    penalty = Decimal("0.00")
    if balance == 0:
        penalty = Decimal("0.00")
    elif days <= 15:
        penalty = Decimal("0.00")
    elif days <= 30:
        penalty = Decimal("100.00")
    elif days <= 90:
        penalty = Decimal("250.00")
    else:
        penalty = (balance * CENT * 2).quantize(CENT, rounding=ROUND_HALF_UP)
        penalty = min(penalty, Decimal("1000.00"))
    return interest, penalty, balance + interest + penalty


def process(line):
    fields = (line.split("|") + ["", "", "", ""])[:4]
    identifier = fields[0][:10].strip()
    try:
        if not identifier:
            raise ValueError("blank id")
        balance = number(fields[1]).quantize(CENT, rounding=ROUND_DOWN)
        rate = number(fields[2]).quantize(CENT, rounding=ROUND_DOWN)
        days = int(number(fields[3]))
        if balance < 0 or rate < 0 or rate > 36 or days < 0 or days > 3650:
            raise ValueError("out of range")
    except ValueError:
        return f"RESULT|{identifier}|REJECTED|0.00|0.00|0.00"
    interest, penalty, total = price(balance, rate, days)
    return f"RESULT|{identifier}|SUCCESS|{interest:.2f}|{penalty:.2f}|{total:.2f}"


def main():
    count = 0
    for raw in sys.stdin:
        print("ENTER RECORD: ID|BALANCE|RATE|DAYS")
        line = raw.rstrip("\r\n")
        if line.rstrip(" ") == "END":
            break
        result = process(line)
        print(result)
        count += "|REJECTED|" not in result
    print("BATCH_COMPLETE")
    print(f"RECORDS_PROCESSED|{count:04d}")


if __name__ == "__main__":
    main()
