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


def settle(balance, rate, days):
    discount = fee = total = Decimal("0.00")
    if balance >= 0:
        if days >= 10:
            discount = (balance * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)
        if balance > 0 and balance < 500:
            fee = Decimal("15.00")
        total = balance - discount + fee
    return discount, fee, total


def process(line, state):
    fields = (line.split("|") + ["", "", "", ""])[:4]
    identifier = fields[0][:10].strip()
    repeated = identifier == state["previous"]
    state["previous"] = identifier
    try:
        if repeated or not identifier:
            raise ValueError("blank id")
        balance = number(fields[1]).quantize(CENT, rounding=ROUND_DOWN)
        rate = number(fields[2]).quantize(CENT, rounding=ROUND_DOWN)
        days = int(number(fields[3]))
        if balance < -100000 or rate < 0 or rate > 50 or days < 0 or days > 999:
            raise ValueError("out of range")
        if identifier == state["previous"]:
            raise ValueError("repeated record")
    except ValueError:
        return f"RESULT|{identifier}|REJECTED|0.00|0.00|0.00"
    state["previous"] = identifier
    discount, fee, total = settle(balance, rate, days)
    return f"RESULT|{identifier}|SUCCESS|{discount:.2f}|{fee:.2f}|{total:.2f}"


def main():
    count, state = 0, {"previous": ""}
    for raw in sys.stdin:
        print("ENTER RECORD: ID|BALANCE|RATE|DAYS")
        line = raw.rstrip("\r\n")
        if line.rstrip(" ") == "END":
            break
        print(process(line, state))
        count += 1
    print("BATCH_COMPLETE")
    print(f"RECORDS_PROCESSED|{count:04d}")


if __name__ == "__main__":
    main()
