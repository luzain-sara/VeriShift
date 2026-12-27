import cobolRaw from "./loan_processing.cob?raw";
import { behaviourKey, type Profile } from "../engine/sim";

export const COBOL = cobolRaw.replace(/\r\n/g, "\n");

export const PY_V1 = `from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import sys

CENT = Decimal("0.01")
PENALTY_AMOUNT = Decimal("500.00")


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def process_record(line):
    parts = line.strip().split("|")
    loan_id = parts[0].strip() if parts else ""

    try:
        # R-001  input record validation
        if len(parts) != 4:
            raise ValueError("Expected four fields")
        if not loan_id or len(loan_id) > 10:
            raise ValueError("Invalid loan ID")

        balance = Decimal(parts[1].strip())
        rate = Decimal(parts[2].strip())
        days = Decimal(parts[3].strip())

        if not all(x.is_finite() for x in (balance, rate, days)):
            raise ValueError("Non-finite numeric value")

        # R-002  numeric range validation
        if balance < 0 or balance > Decimal("999999999.99"):
            raise ValueError("Invalid balance")
        if rate < 0 or rate > 100:
            raise ValueError("Invalid interest rate")
        if days < 0 or days > 9999 or days != days.to_integral_value():
            raise ValueError("Invalid overdue days")

        interest = Decimal("0.00")
        penalty = Decimal("0.00")

        if balance > 0:
            # R-003  interest calculation
            interest = money(balance * rate / Decimal("100"))

            # R-004  overdue penalty
            if days > 30:
                penalty = PENALTY_AMOUNT

        # R-005  total due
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
    # R-006  batch processing until END
    for raw_line in sys.stdin:
        print("ENTER RECORD: ID|BALANCE|RATE|DAYS")
        line = raw_line.rstrip("\\r\\n")
        if line.rstrip(" ") == "END":
            break
        print(process_record(line))
        count += 1

    print("BATCH_COMPLETE")
    print(f"RECORDS_PROCESSED|{count:04d}")


if __name__ == "__main__":
    main()
`;

export const PY_V2 = PY_V1
  .replace("InvalidOperation, ROUND_HALF_UP", "InvalidOperation, ROUND_DOWN, ROUND_HALF_UP")
  .replace(`def process_record(line):`, `def stored(value, unit):
    # COBOL COMPUTE without ROUNDED truncates to the PIC scale
    return value.quantize(unit, rounding=ROUND_DOWN)


def process_record(line):`)
  .replace(`            raise ValueError("Non-finite numeric value")
`, `            raise ValueError("Non-finite numeric value")

        balance = stored(balance, CENT)
        rate = stored(rate, CENT)
        days = stored(days, Decimal("1"))
`)
  .replace(" or days != days.to_integral_value()", "");

export const PROFILES: Record<string, Profile> = {
  [behaviourKey(PY_V1)]: { truncate: false },
  [behaviourKey(PY_V2)]: { truncate: true },
};

export interface Rule {
  id: string; name: string; description: string; condition: string; expected: string;
  boundaries: string[]; cobol: [number, number][]; contract: string;
}

export const RULES: Rule[] = [
  { id: "R-001", name: "Input record validation", description: "Each record needs a non-empty loan ID and numeric balance, rate and overdue days.", condition: "Loan ID is non-empty and all three fields pass TEST-NUMVAL.", expected: "Reject records with a missing ID or a non-numeric field.", boundaries: ["Empty loan ID", "Missing fields", "Non-numeric balance", "Non-numeric rate", "Non-numeric days"], cobol: [[64, 78]], contract: "assert result.status == 'REJECTED' if not (loan_id and all_numeric) else True" },
  { id: "R-002", name: "Numeric range validation", description: "Balance, rate and overdue days must be inside the permitted ranges.", condition: "balance >= 0, 0 <= rate <= 100, days >= 0", expected: "Reject negative balances, rates or days, and rates above 100.", boundaries: ["Balance = 0", "Balance < 0", "Rate = 0", "Rate = 100", "Rate > 100", "Days < 0"], cobol: [[80, 96]], contract: "assert rejected == (balance < 0 or rate < 0 or rate > 100 or days < 0)" },
  { id: "R-003", name: "Interest calculation", description: "Interest is balance times rate divided by 100, rounded to cents.", condition: "Outstanding balance > 0", expected: "interest = round_half_up(balance * rate / 100, 2). Zero balance gives zero.", boundaries: ["Zero balance", "Zero rate", "Fractional cent", "Rate = 100"], cobol: [[113, 115]], contract: "assert interest == half_up(balance * rate / 100)" },
  { id: "R-004", name: "Overdue penalty", description: "A fixed 500.00 penalty applies to a positive balance more than 30 days overdue.", condition: "balance > 0 and days > 30", expected: "penalty = 500.00 when days exceed 30, otherwise 0.00.", boundaries: ["29 days", "30 days", "31 days", "Zero balance over 30 days"], cobol: [[117, 119]], contract: "assert penalty == (500.00 if balance > 0 and days > 30 else 0.00)" },
  { id: "R-005", name: "Total due", description: "Total due is balance plus interest plus penalty.", condition: "Record passes validation", expected: "total = balance + interest + penalty, two decimal places.", boundaries: ["Zero balance", "No penalty", "Penalty applied"], cobol: [[122, 123]], contract: "assert total == balance + interest + penalty" },
  { id: "R-006", name: "Batch processing", description: "Process records until END and count each one.", condition: "Input line is not END", expected: "Count every record, then print BATCH_COMPLETE.", boundaries: ["Single record", "Multiple records", "Rejected record", "END marker"], cobol: [[34, 44], [106, 106]], contract: "assert records_processed == len(records_before('END'))" },
];

export type Origin = "initial" | "heldout" | "generated";
export interface Case { id: string; origin: Origin; record: string; rules: string[]; note: string }

const c = (id: string, origin: Origin, record: string, rules: string, note: string): Case =>
  ({ id, origin, record, rules: rules.split(" "), note });

export const SUITE: Case[] = [
  c("T-001", "initial", "L001|10000.00|5.00|10", "R-001 R-002 R-003 R-005 R-006", "Ordinary account"),
  c("T-002", "initial", "L002|20000.00|6.00|20", "R-003 R-005", "Ordinary account"),
  c("T-003", "initial", "L003|15000.00|4.50|40", "R-004 R-005", "Overdue, penalty applies"),
  c("T-004", "initial", "L004|5000.00|8.00|15", "R-003", "Ordinary account"),
  c("T-005", "initial", "L005|25000.00|7.50|60", "R-004", "Long overdue"),
  c("T-006", "initial", "L006|8000.00|5.25|5", "R-003", "Two-decimal rate"),
  c("T-007", "initial", "L007|0.00|5.00|45", "R-003 R-004", "Zero balance, overdue"),
  c("T-008", "initial", "L008|-100.00|5.00|10", "R-002", "Negative balance"),
  c("T-009", "initial", "L009|12000.00|101.00|10", "R-002", "Rate above 100"),
  c("T-010", "initial", "|500.00|5.00|5", "R-001", "Missing loan ID"),
  c("H-001", "heldout", "L011|10000.00|5.255|10", "R-003 R-005", "Three-decimal rate"),
  c("H-002", "heldout", "L012|4000.00|3.00|10.5", "R-002 R-003", "Fractional days"),
];

export const GENERATED: (Case & { target: string })[] = [
  { ...c("G-001", "generated", "L101|1000.00|5.00|30", "R-004", "Exactly 30 days overdue"), target: "M1" },
  { ...c("G-002", "generated", "L102|1000.00|100.00|5", "R-002", "Rate exactly 100"), target: "M3" },
  { ...c("G-003", "generated", "L103|1000.10|5.00|5", "R-003", "Half-cent interest"), target: "M6" },
];

export const UNCOVERED = [
  { status: "unsupported" as const, id: "U-001", rule: "R-001", title: "Input longer than PIC X(120)", note: "The prototype harness has no way to model record truncation, so no verdict is given." },
  { status: "untested" as const, id: "N-001", rule: "R-001", title: "Loan ID longer than 10 characters", note: "COBOL truncates to PIC X(10); the candidate rejects. No case exercises this yet." },
  { status: "untested" as const, id: "N-002", rule: "R-002", title: "Days above 9999", note: "PIC S9(4) drops high-order digits; the candidate rejects. No case exercises this yet." },
];

export const MUTANTS = [
  { id: "M1", operator: "Boundary", rule: "R-004", find: "if days > 30", from: "days > 30", to: "days >= 30", apply: { penaltyInclusive: true } },
  { id: "M2", operator: "Boundary", rule: "R-003", find: "if balance > 0", from: "balance > 0", to: "balance >= 0", apply: { balanceInclusive: true } },
  { id: "M3", operator: "Boundary", rule: "R-002", find: "rate > 100", from: "rate > 100", to: "rate >= 100", apply: { rateInclusive: true } },
  { id: "M4", operator: "Arithmetic", rule: "R-003", find: 'rate / Decimal("100")', from: "/ 100", to: "* 100", apply: { multiply: true } },
  { id: "M5", operator: "Constant", rule: "R-004", find: "PENALTY_AMOUNT = ", from: "500.00", to: "50.00", apply: { penalty: 5000n } },
  { id: "M6", operator: "Rounding", rule: "R-003", find: "return value.quantize", from: "ROUND_HALF_UP", to: "ROUND_DOWN", apply: { roundDown: true } },
  { id: "M7", operator: "Guard removal", rule: "R-002", find: "if balance < 0 or", from: "balance < 0 or", to: "(removed)", apply: { dropNegative: true } },
];

export interface SourceFile { path: string; group: "original" | "modern" | "tests" | "evidence"; lang: "cobol" | "python" | "json"; text: string }

export const LEGACY: SourceFile[] = [
  { path: "original/cbl/loan_processing.cob", group: "original", lang: "cobol", text: COBOL },
  { path: "original/cbl/STMTGEN.cbl", group: "original", lang: "cobol", text: `IDENTIFICATION DIVISION.
PROGRAM-ID. STMTGEN.
DATA DIVISION.
WORKING-STORAGE SECTION.
    COPY LOANREC.
    COPY RATETAB.
PROCEDURE DIVISION.
    CALL "DATEUTIL" USING WS-RUN-DATE
    DISPLAY "STATEMENT|" LR-LOAN-ID
    STOP RUN.
` },
  { path: "original/cbl/DATEUTIL.cbl", group: "original", lang: "cobol", text: `IDENTIFICATION DIVISION.
PROGRAM-ID. DATEUTIL.
DATA DIVISION.
LINKAGE SECTION.
01 LK-DATE            PIC 9(8).
PROCEDURE DIVISION USING LK-DATE.
    ACCEPT LK-DATE FROM DATE YYYYMMDD
    GOBACK.
` },
  { path: "original/cpy/LOANREC.cpy", group: "original", lang: "cobol", text: `01 LOAN-RECORD.
   05 LR-LOAN-ID      PIC X(10).
   05 LR-BALANCE      PIC S9(9)V99.
   05 WS-RUN-DATE     PIC 9(8).
` },
  { path: "original/cpy/RATETAB.cpy", group: "original", lang: "cobol", text: `01 RATE-TABLE.
   05 RT-ENTRY OCCURS 12 TIMES.
      10 RT-RATE      PIC 9(3)V99.
` },
];
