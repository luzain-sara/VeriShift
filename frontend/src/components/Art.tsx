/** Self-contained product artwork; no image/CDN requests or randomized layout. */
export function Logo({ size = 31 }: { size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 30 30" aria-hidden="true">
    <path fill="#c9a9ff" d="M0 0h9v9H0zM20 20h9v9h-9z" />
    <path fill="#e8d9ff" d="M10 0h9v9h-9z" />
    <path fill="#7100ed" d="M20 0h9v9h-9zM10 10h9v9h-9zM0 20h9v9H0z" />
  </svg>;
}

type Voxel = { x: number; y: number; z: number; accent: boolean };
const project = (x: number, y: number, z: number) => [254 + (x - y) * 22, 240 + (x + y) * 10 - z * 28];
const polygon = (...points: number[][]) => points.map(p => p.join(",")).join(" ");

export function HeroArt() {
  const voxels: Voxel[] = [];
  for (let x = 0; x < 6; x++) for (let y = 0; y < 6; y++) for (let z = 0; z < 7; z++) {
    voxels.push({ x, y, z, accent: false });
  }
  const accents = [[0,4,6],[0,4,7],[0,3,6],[-1,4,4],[-2,4,4],[-2,4,3],
    [5,0,6],[5,0,7],[5,1,6],[6,0,3],[6,0,2],[6,1,2],[3,5,-1],[3,4,-1],[2,5,-1]];
  accents.forEach(([x,y,z]) => {
    const existing = voxels.find(v => v.x === x && v.y === y && v.z === z);
    if (existing) existing.accent = true;
    else voxels.push({x,y,z,accent:true});
  });
  const occupied = new Set(voxels.map(v => `${v.x},${v.y},${v.z}`));
  const has = (x: number,y: number,z: number) => occupied.has(`${x},${y},${z}`);
  voxels.sort((a,b) => (a.x+a.y)-(b.x+b.y) || a.z-b.z);
  return <svg viewBox="0 0 490 400" role="img" aria-label="Dimensional voxel structure representing code transformation">
    <defs>
      <radialGradient id="grid-fade"><stop offset="0" stopColor="#fff" /><stop offset="1" stopColor="#fff" stopOpacity="0" /></radialGradient>
      <mask id="grid-mask"><rect width="490" height="400" fill="url(#grid-fade)" /></mask>
      <linearGradient id="voxel-light" x2="1" y2="1"><stop stopColor="#d4baff" /><stop offset="1" stopColor="#8b3aff" /></linearGradient>
      <filter id="voxel-shadow" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="11" /></filter>
    </defs>
    <ellipse cx="267" cy="346" rx="120" ry="17" fill="#604585" opacity=".10" filter="url(#voxel-shadow)" />
    <g stroke="#d4d0e0" strokeWidth=".7" mask="url(#grid-mask)">
      {Array.from({length:23},(_,i) => <path key={i} d={`M${34+i*19} 55V375 M34 ${40+i*16}H465`} />)}
    </g>
    <g fill="#53258a" opacity=".65">{Array.from({length:11},(_,x) => Array.from({length:7},(_,y) =>
      <circle key={`${x}-${y}`} cx={58+x*37} cy={34+y*43} r=".9" />))}</g>
    <g stroke="#bab6c3" strokeWidth=".5" strokeLinejoin="round">
      {voxels.map(({x,y,z,accent}) => {
        const top = accent ? "#c9a5ff" : (x+y)%4===0 ? "#e8e6ee" : "#faf9fd";
        const core = z<5 && ((x>=1 && x<=4) || (y>=1 && y<=4)) && !((x+2*y+z)%7===0);
        const left = accent ? "#a260f4" : core ? (x+z)%3===0 ? "#343239" : "#1e1c23" : z>=3 ? "#efedf5" : "#c3c0ca";
        const right = accent ? "#bb87ff" : core ? (y+z)%3===0 ? "#45424a" : "#302d35" : z>=3 ? "#dedbe6" : "#aaa7b2";
        return <g key={`${x},${y},${z}`}>
          {!has(x+1,y,z) && <polygon points={polygon(project(x+1,y,z),project(x+1,y+1,z),project(x+1,y+1,z+1),project(x+1,y,z+1))} fill={right} />}
          {!has(x,y+1,z) && <polygon points={polygon(project(x,y+1,z),project(x+1,y+1,z),project(x+1,y+1,z+1),project(x,y+1,z+1))} fill={left} />}
          {!has(x,y,z+1) && <polygon points={polygon(project(x,y,z+1),project(x+1,y,z+1),project(x+1,y+1,z+1),project(x,y+1,z+1))} fill={top} />}
        </g>;
      })}
    </g>
    <path d="M35 55V34H57 M430 34h22v22 M452 349v22h-22 M57 371H35v-22" fill="none" stroke="#5b5567" strokeWidth="1.3" />
  </svg>;
}
