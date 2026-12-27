/* Angular wordmark drawn on a 20-unit grid. */
const GLYPHS: [string, number][] = [
  ["M0 0L6 20L12 0", 12],                         // V
  ["M0 13.5H10V7H0V20H10", 10],                   // e
  ["M0 20V7H8", 8],                               // r
  ["M1 8V20M1 1V1.6", 2],                         // i
  ["M12 0H0V10H12V20H0", 12],                     // S
  ["M0 0V20M0 7H10V20", 10],                      // h
  ["M1 8V20M1 1V1.6", 2],                         // i
  ["M9 0H2V20M0 7.5H8", 9],                       // f
  ["M2 2V20H9M0 7.5H8", 9],                       // t
];

export function Mark({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="square">
      <path d="M2 7V2h5M22 17v5h-5" />
      <path d="M6 7l6 11 6-11" />
    </svg>
  );
}

export function Wordmark({ height = 14 }: { height?: number }) {
  let x = 0;
  const parts = GLYPHS.map(([d, w], i) => {
    const el = <path key={i} d={d} transform={`translate(${x} 0)`} />;
    x += w + 5;
    return el;
  });
  const width = x - 5;
  return (
    <svg height={height} viewBox={`-2 -2 ${width + 4} 24`} role="img" aria-label="VeriShift" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="square">
      {parts}
    </svg>
  );
}
