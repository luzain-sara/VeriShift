/* SIMULATION ONLY. A small TypeScript model of the two loan programs, so every
   number shown in the prototype is derived from the same test cases instead of
   typed in by hand. Nothing here runs COBOL or Python. */

export interface Profile {
  truncate: boolean;                 // COBOL V99 / S9(4) truncation on input
  penaltyInclusive?: boolean;        // mutant: days >= 30
  balanceInclusive?: boolean;        // mutant: balance >= 0
  rateInclusive?: boolean;           // mutant: rate >= 100
  multiply?: boolean;                // mutant: * 100 instead of / 100
  penalty?: bigint;                  // mutant: changed constant (cents)
  roundDown?: boolean;               // mutant: ROUND_DOWN
  dropNegative?: boolean;            // mutant: negative-balance guard removed
}

const S = 1_000_000n;                // six decimal places
const CENT = S / 100n;

function parse(t: string): bigint | null {
  const m = /^\s*([+-])?(\d+)(?:\.(\d*))?\s*$/.exec(t);
  if (!m) return null;
  const v = BigInt(m[2]) * S + BigInt((m[3] ?? "").padEnd(6, "0").slice(0, 6));
  return m[1] === "-" ? -v : v;
}

const fmt = (cents: bigint) => `${cents / 100n}.${String(cents % 100n).padStart(2, "0")}`;
const trunc = (v: bigint, unit: bigint) => (v / unit) * unit;

export function runRecord(record: string, p: Profile): string {
  const parts = record.split("|");
  const id = (parts[0] ?? "").trim();
  const reject = `RESULT|${id}|REJECTED|0.00|0.00|0.00`;
  let balance = parse(parts[1] ?? ""), rate = parse(parts[2] ?? ""), days = parse(parts[3] ?? "");
  if (!id || parts.length !== 4 || balance === null || rate === null || days === null) return reject;
  if (p.truncate) { balance = trunc(balance, CENT); rate = trunc(rate, CENT); days = trunc(days, S); }
  else if (days % S !== 0n) return reject;
  if ((!p.dropNegative && balance < 0n) || rate < 0n || days < 0n) return reject;
  if (p.rateInclusive ? rate >= 100n * S : rate > 100n * S) return reject;

  let interest = 0n, penalty = 0n;    // cents
  if (p.balanceInclusive ? balance >= 0n : balance > 0n) {
    const num = p.multiply ? balance * rate * 100n * 100n : balance * rate;      // interest in cents = num / den
    const den = S * S;
    interest = p.roundDown ? num / den : (num + den / 2n) / den;
    if (p.penaltyInclusive ? days >= 30n * S : days > 30n * S) penalty = p.penalty ?? 50_000n;
  }
  const totalMicro = balance + (interest + penalty) * CENT;
  const total = totalMicro < 0n ? 0n : (totalMicro + CENT / 2n) / CENT;
  return `RESULT|${id}|SUCCESS|${fmt(interest)}|${fmt(penalty)}|${fmt(total % 100_000_000_000n)}`;
}

/* FNV-1a. Used as a candidate identity in the prototype (the real engine uses SHA-256). */
export function fingerprint(text: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 0x01000193);
  return (h >>> 0).toString(16).padStart(8, "0");
}

/* Comments and blank lines do not change behaviour, so a cosmetically edited
   known candidate can still be "re-verified". Anything else cannot. */
export const behaviourKey = (src: string) =>
  fingerprint(src.split("\n").map((l) => l.replace(/\s*#.*$/, "").trimEnd()).filter(Boolean).join("\n"));
