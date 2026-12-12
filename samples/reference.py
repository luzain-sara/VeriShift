
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import sys

CENT = Decimal("0.01")
PENALTY_AMOUNT = Decimal("500.00")


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def process_record(line):
    parts = line.strip().split("|")

    loan_id = parts[0].strip() if parts else ""

    try:
        if len(parts) != 4:
            raise ValueError("Expected four fields")

        loan_id = parts[0].strip()
        if not loan_id or len(loan_id) > 10:
            raise ValueError("Invalid loan ID")

        balance = Decimal(parts[1].strip())
        rate = Decimal(parts[2].strip())
        days = Decimal(parts[3].strip())

        if not all(x.is_finite() for x in (balance, rate, days)):
            raise ValueError("Non-finite numeric value")

        if balance < 0 or balance > Decimal("999999999.99"):
            raise ValueError("Invalid balance")

        if rate < 0 or rate > 100:
            raise ValueError("Invalid interest rate")

        if days < 0 or days > 9999 or days != days.to_integral_value():
            raise ValueError("Invalid overdue days")

        interest = Decimal("0.00")
        penalty = Decimal("0.00")

        if balance > 0:
            interest = money(balance * rate / Decimal("100"))

            if days > 30:
                penalty = PENALTY_AMOUNT

        total = money(balance + interest + penalty)
        total = total % Decimal("1000000000.00")

        return (
            f"RESULT|{loan_id}|SUCCESS|"
            f"{interest:.2f}|{penalty:.2f}|{total:.2f}"
        )

    except (ValueError, InvalidOperation):
        return f"RESULT|{loan_id}|REJECTED|0.00|0.00|0.00"



def main():
    count = 0

    for raw_line in sys.stdin:
        print("ENTER RECORD: ID|BALANCE|RATE|DAYS")

        line = raw_line.rstrip("\r\n")

        if line.rstrip(" ") == "END":
            break

        print(process_record(line))
        count += 1

    print("BATCH_COMPLETE")
    print(f"RECORDS_PROCESSED|{count:04d}")


if __name__ == "__main__":
    main()
