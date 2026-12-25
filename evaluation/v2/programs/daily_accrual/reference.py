"""Python reference for program.cbl. Original work; the COBOL execution is the oracle."""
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
    interest = (balance * rate * days / 36500).quantize(CENT, rounding=ROUND_HALF_UP)
    penalty = Decimal("0.00")
    if days > 45 and interest > 0:
        penalty = (interest * Decimal("0.10")).quantize(CENT, rounding=ROUND_HALF_UP)
        penalty = max(penalty, Decimal("25.00"))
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
        if balance < 0 or rate < 0 or rate > 100 or days < 0 or days > 366:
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
        print(process(line))
        count += 1
    print("BATCH_COMPLETE")
    print(f"RECORDS_PROCESSED|{count:04d}")


if __name__ == "__main__":
    main()
